"""
主 Agent - ReAct 循环 + 事件溯源 + 任务状态持久化
参考 Meta Muse Code 的事件日志设计：每个动作执行前先写入事件日志
"""
import asyncio
import json
import hashlib
import itertools
import logging
import re
import os
import re as _re
import threading
import time
import uuid
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Optional, Callable, AsyncGenerator, Awaitable

from backend.agent.harness import BaseHarness, harness_registry
from backend.llm.registry import registry
from backend.memory.store import memory_store
from backend.llm.resilient_client import ResilientChatClient
from backend.config.settings import settings

# 需要用户确认的写操作工具；只读工具自动放行；shell 由 shell.needs_confirmation 动态判断
CONFIRM_REQUIRED_TOOLS = {"write_file", "edit_file", "batch_edit"}
READONLY_TOOLS = {"read_file", "list_dir", "search_files", "git_status", "git_diff",
                  "send_file_to_user", "run_checks", "web_smoke_check", "read_image_text", "apk_verify"}
# 代码编排沙箱里会越过逐条审批的副作用工具（详见 _approve_tool 3.5）
_SANDBOX_SIDE_EFFECTS = ("run_shell", "run_tests", "write_file", "edit_file", "batch_edit")
# 任务 JSON 的读-改-写锁：agent 每步落盘、重命名接口、删除接口都可能同时动同一个文件
_TASK_FILE_LOCK = threading.RLock()
# 已被用户删除的任务墓碑：取消异步收尾时 agent 可能还会尝试落盘，不能让已删对话复活
_DELETED_TASK_IDS: set[str] = set()

# confirm_callback: async (tool_name, tool_args, description) -> bool
ConfirmCallback = Callable[[str, dict, str], Awaitable[bool]]
# question_callback: async (question_payload) -> answer_payload
QuestionCallback = Callable[[dict], Awaitable[dict]]

logger = logging.getLogger(__name__)

# 模型爱说「我来找一下…」然后就不动了。用这几个开头识别「话说了但活没干」。
_FOLLOWUP_HINTS = ("我来", "我先", "让我", "我看看", "我看一下", "我查", "我找", "先看",
                   "看一下", "查一下", "找一下", "定位一下", "读一下")


def _current_guard_safe():
    try:
        from backend.agent.discipline import current_guard
        return current_guard()
    except Exception:
        return None


def _user_prompt_text(task) -> str:
    """用户真说过的话（不含系统注入的推动消息）。"""
    parts = []
    for m in getattr(task, "messages", []):
        if m.get("role") != "user":
            continue
        c = (m.get("content") or "").strip()
        if not c or c.startswith("（系统）"):
            continue
        parts.append(c)
    return "\n".join(parts)


_REFUSE_PREFIXES = ("拒绝写入", "拒绝", "已拒绝", "被拒绝")
_FAIL_PREFIXES = ("错误", "Error", "ERROR", "Traceback", "失败", "工具不存在", "参数错误",
                  "未找到", "命令执行失败", "超时")


def tool_outcome(result) -> dict:
    """把「工具跑完了」和「这件事成了」分开：被纪律拦下/报错不能显示成『完成』。"""
    if isinstance(result, dict):
        if result.get("denied"):
            return {"ok": False, "refused": True}
        if result.get("ok") is False or result.get("error"):
            return {"ok": False, "refused": False}
        return {"ok": True, "refused": False}
    text = (str(result or "")).lstrip()
    if text.startswith(_REFUSE_PREFIXES):
        return {"ok": False, "refused": True}
    if text.startswith(_FAIL_PREFIXES):
        return {"ok": False, "refused": False}
    return {"ok": True, "refused": False}


_CLAIM_RE = _re.compile(r"(?:用户|你)[^。，,\n]{0,6}(?:明确)?要求")
_FEATURE_WORDS = ("加", "新增", "添加", "支持", "实现", "做一个", "扩展", "重构", "new", "add")


def _asks_for_feature(user_text: str) -> bool:
    """用户这次有没有要求加功能？没有的话，新加函数就算越界。"""
    t = (user_text or "").lower()
    return any(w in t for w in _FEATURE_WORDS)


_ACTION_WORDS = (
    "修改", "改一下", "改代码", "改成", "改掉", "修复", "修一下", "修 bug", "修bug",
    "实现", "新增", "添加", "加上", "删除", "删掉", "创建", "新建", "写一个", "写个",
    "安装", "运行", "执行", "跑一下", "测试", "构建", "编译", "打包", "部署",
    "重构", "优化", "排查", "检查一下", "提交", "git ", "回滚", "替换", "重命名",
)


def _task_requires_action(user_text: str) -> bool:
    """用户这次是不是要动手改电脑/跑命令。
    纯问答、画图、解释概念（如「svg」「画一下架构图」）不需要先调工具，
    别拿「你还没动手就交卷」把它推回去重答一遍——那会多出几段重复气泡。"""
    t = (user_text or "").lower()
    return any(w in t for w in _ACTION_WORDS)


_EDIT_WORDS = (
    "修改", "改一下", "改代码", "改成", "改掉", "修复", "修一下", "修 bug", "修bug",
    "实现", "编写", "新增", "添加", "删除", "删掉", "创建", "新建", "写一个", "写个",
    "帮我写", "重构", "优化一下", "替换", "重命名", "fix", "implement", "refactor",
)


_WRAP_UP_TOOL_WHITELIST = {
    "list_dir", "build_web_apk", "web_smoke_check", "apk_verify",
    "send_file_to_user", "final_answer", "edit_file", "update_task_plan",
}

# 「从零创作类任务」：做游戏/网页/应用/工具等新东西。这类任务必须先 调研 → update_task_plan → 再动手。
_CREATION_VERBS = r"(?:做|写|开发|创建|实现|设计|制作|生成|搭建|克隆|复刻|仿写|编)"
_CREATION_OBJS = (
    "游戏", "网页", "页面", "网站", "应用", "app", "apk", "安卓", "小游戏", "程序", "工具",
    "软件", "系统", "demo", "原型", "插件", "脚本", "动画", "模拟器", "html", "小程序",
    "界面", "看板", "机器人", "计算器", "播放器", "编辑器", "助手", "坦克大战", "贪吃蛇",
    "飞机大战", "打砖块", "跑酷", "塔防", "消消乐", "扫雷", "数独",
    # 「做一个滑雪大冒险」「写个记账本」这类只说作品名/品类、不带「游戏/工具」字样的说法
    "大冒险", "冒险", "滑雪", "赛车", "拼图", "围棋", "五子棋", "象棋", "斗地主", "俄罗斯方块",
    "连连看", "台球", "投篮", "弹球", "单词", "记事本", "记账本", "记账", "待办", "便签", "笔记",
    "日历", "闹钟", "计时器", "相册", "投票", "问卷", "抽奖", "转盘", "爬虫", "下载器", "转换器",
    "生成器", "可视化", "数据看板", "图表", "小工具",
)
_CREATION_RE = _re.compile(
    "(?:"
    + _CREATION_VERBS + r"(?:一个|一款|一张|一套|一份|个|款|套|份|张|下)?\s*[^的\s，。,.!?！？]{0,6}?"
    + "(?:" + "|".join(_CREATION_OBJS) + ")"
    # 「做一个像滑雪大冒险那样的游戏」：带「像…那样」的仿作说法
    + "|" + _CREATION_VERBS + r"(?:一个|一款)?像[^，。,.!?！？的\s]{1,14}(?:那样|一样)?的?(?:"
    + "|".join(_CREATION_OBJS) + ")"
    + ")",
    _re.I,
)
# 要求「先调研 → 列清单 → 再动手」的创作类任务判定；命中这些词的算维修/审查，不算创作
_CREATION_EXCLUDE = (
    "修复", "修一下", "改一下", "改代码", "改 bug", "改bug", "排查", "审查", "体检", "重构",
    "有什么问题", "有问题吗", "报错", "审计", "检查一遍", "全面检查",
)
# 只在创作动词之前出现才算「在优化旧东西」的词（如「优化一下做游戏的软件」），出现在后面的不算（如「做一个游戏，画面要优化」）
_CREATION_EXCLUDE_BEFORE = ("优化", "修改", "改造", "改进", "重构", "完善", "调整", "增强")
_CREATION_QUESTION_WORDS = ("怎么", "如何", "为什么", "是不是", "能否", "有没有", "行不行", "哪里", "哪些")
_CREATION_REQUEST_MARKERS = ("帮我", "帮忙", "请", "给我", "我想", "我要", "想要", "能不能", "可以", "麻烦", "来", "再")
# 列任务清单之前应该先做过的「调研类」工具（看项目现状 / 搜参考资料 / 寻源）
_RESEARCH_TOOLS = {"list_dir", "read_file", "search_files", "glob_files", "web_search", "search_references", "find_symbol"}
# 创作类任务动手前必须做过的「寻源」尝试（search_references 失败/断网也计入，避免离线卡死）
_REFERENCE_TOOLS = {"search_references", "web_search"}
# 需要「先列清单」门禁的动手类工具
_PLAN_GATED_TOOLS = {"write_file", "edit_file", "batch_edit", "build_web_apk"}
_PLAN_TOOL_NAME = "update_task_plan"
_PLAN_STATUS_MAP = {
    "todo": "todo", "pending": "todo", "未开始": "todo", "待办": "todo", "未完成": "todo", "": "todo",
    "doing": "doing", "in_progress": "doing", "in-progress": "doing", "进行中": "doing", "在做": "doing",
    "done": "done", "completed": "done", "complete": "done", "finished": "done", "完成": "done", "已完成": "done", "✅": "done",
}


def _is_creation_task(text: str) -> bool:
    """用户是不是要从零做一个新东西（游戏/网页/应用/工具…）。
    只认「动词 + 新产物」的写法：「做个游戏」「写一个网页」算；「修复飞机大战的 bug」「他做的游戏有问题吗」不算。"""
    t = (text or "").lower()
    if not t.strip():
        return False
    # 维修/审查类意图优先：哪怕句子里带了「做游戏」字样（如「修复做游戏的软件」）也不当创作任务
    if any(k in t for k in _CREATION_EXCLUDE):
        return False
    m = _CREATION_RE.search(t)
    if not m:
        return False
    before = t[:m.start()]
    if any(k in before for k in _CREATION_EXCLUDE_BEFORE):
        return False
    # 像「这个做游戏软件怎么优化」这种拿「做XX」当名词的提问句：句里有疑问词、动词前又没有请求口吻 → 不算创作
    if (any(q in t for q in _CREATION_QUESTION_WORDS) and m.start() > 0
            and not any(p in before for p in _CREATION_REQUEST_MARKERS)):
        return False
    return True


def _normalize_plan_items(raw) -> list[dict]:
    """把模型传的 tasks 规整成 [{"title": str, "status": "todo|doing|done"}]，最多 12 条。"""
    items: list[dict] = []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            raw = [x for x in raw.splitlines() if x.strip()]
    if isinstance(raw, dict):
        raw = raw.get("tasks") or raw.get("items") or []
    if not isinstance(raw, list):
        return items
    for it in raw:
        if isinstance(it, str):
            title, st = it, ""
        elif isinstance(it, dict):
            title = str(it.get("title") or it.get("task") or it.get("name") or it.get("content") or "").strip()
            st = str(it.get("status") or it.get("state") or "").strip().lower()
        else:
            continue
        title = " ".join(title.split())[:160]
        if not title:
            continue
        status = _PLAN_STATUS_MAP.get(st, "todo")
        items.append({"title": title, "status": status})
        if len(items) >= 12:
            break
    return items


def _format_plan(plan: dict) -> str:
    """把任务清单渲染成给人/模型看的文字。"""
    items = (plan or {}).get("items") or []
    done = sum(1 for x in items if x.get("status") == "done")
    icon = {"done": "✅", "doing": "🔄", "todo": "⬜"}
    lines = [f"任务清单（已完成 {done}/{len(items)}）："]
    for i, x in enumerate(items, 1):
        lines.append(f"{i}. {icon.get(x.get('status'), '⬜')} {x.get('title', '')}")
    if plan.get("research"):
        lines.append("调研记录：" + str(plan["research"])[:600])
    return "\n".join(lines)


def _wrap_up_tools_filter(tools: list, active: bool) -> list:
    """收尾交付小回合只保留收尾类工具，机械拦住反复 read_file 通读代码耗尽收尾步数。"""
    if not active or not tools:
        return tools or []
    out = []
    for t in tools:
        name = (t.get("function") or {}).get("name") if isinstance(t, dict) else ""
        if name in _WRAP_UP_TOOL_WHITELIST:
            out.append(t)
    return out


def _summarize_real_actions(messages: list, max_items: int = 14) -> str:
    """从历史消息汇总真实执行过的工具统计、最近关键动作与已发文件，供兜底总结如实引用。"""
    from collections import Counter
    counts = Counter()
    highlights = []
    sent_files = []
    tc_name_by_id = {}
    for mm in messages or []:
        if not isinstance(mm, dict):
            continue
        if mm.get("role") == "assistant":
            for tc in (mm.get("tool_calls") or []):
                fn = (tc.get("function") or {}).get("name") or ""
                tc_name_by_id[tc.get("id")] = (fn, (tc.get("function") or {}).get("arguments") or "")
        elif mm.get("role") == "tool":
            tid = mm.get("tool_call_id")
            fn, args = tc_name_by_id.get(tid, ("", ""))
            if not fn or mm.get("ok") is False or mm.get("denied"):
                continue
            counts[fn] += 1
            astr = str(args).replace("\n", " ")[:120]
            if fn in ("write_file", "edit_file", "batch_edit", "build_web_apk", "web_smoke_check", "apk_verify", "send_file_to_user"):
                highlights.append(f"{fn}({astr})")
            if fn == "send_file_to_user":
                try:
                    jd = json.loads(mm.get("content") or "{}")
                    for f in jd.get("files") or []:
                        if f.get("name") and f["name"] not in sent_files:
                            sent_files.append(f["name"])
                except Exception:
                    pass
    if not counts:
        return "（本次历史里暂无成功工具执行记录）"
    top = "、".join(f"{k}×{v}" for k, v in counts.most_common(12))
    tail = "；".join(highlights[-max_items:]) or "见历史记录"
    sent = f"已成功发送给用户的文件：{', '.join(sent_files)}。" if sent_files else "尚未成功发送任何文件给用户。"
    return f"真实成功工具调用统计：{top}\n最近关键写/验/发动作：{tail}\n{sent}"


def _seed_activity_counts(messages: list) -> tuple[int, int]:
    """从历史消息统计已成功执行的工作工具数与文件写入次数（断点续跑不归零）。"""
    work_tools = 0
    edited_files = 0
    try:
        msgs = messages or []
        ok_tc_ids = {
            mm.get("tool_call_id") for mm in msgs
            if isinstance(mm, dict) and mm.get("role") == "tool" and mm.get("ok", True) and not mm.get("denied")
        }
        has_ids = bool(ok_tc_ids)
        for mm in msgs:
            if not (isinstance(mm, dict) and mm.get("role") == "assistant"):
                continue
            for tc in (mm.get("tool_calls") or []):
                if not isinstance(tc, dict):
                    continue
                if has_ids and tc.get("id") not in ok_tc_ids:
                    continue
                fn = str((tc.get("function") or {}).get("name") or tc.get("name") or "")
                if not fn:
                    continue
                if fn not in ("final_answer", "save_note"):
                    work_tools += 1
                if fn in ("edit_file", "write_file", "batch_edit"):
                    edited_files += 1
    except Exception:
        return 0, 0
    return work_tools, edited_files


def _task_requires_edit(user_text: str) -> bool:
    """用户这次是不是要求真的改动/新建代码文件（而不只是排查、解释或跑命令）。"""
    t = (user_text or "").lower()
    return any(w in t for w in _EDIT_WORDS)


_DELIVERABLE_RE = _re.compile(
    r"(?<![\w/\\])((?:[\w.\-]+[\\/])*[\w.\-]+\.(?:html?|css|js|mjs|cjs|jsx|ts|tsx|vue|py|md|"
    r"json|ya?ml|toml|txt|sh|ps1|sql|go|rs|java|cpp|cs|rb|php|apk|aab|keystore|jks|zip|jar|exe))",
    _re.I,
)


_DELETE_CTX_RE = _re.compile(r"(删除|删掉|移除|清理|去掉|清空|删了|已删)")
_DELETE_AFTER_RE = _re.compile(
    r"^(?:"
    r"\s*[，,：:（(【\[]?\s*已(?:经)?(?:删除|删掉?|移除|清理)"
    r"|\s*(?:删除了?|删掉了?|移除掉?|清理掉?|去掉)"
    r")(?=$|[，,。；;！!？?）)】\]]|\s*(?:后|并|然后|再))"
)
# 删除意图只在同一分句内生效：不能因为前一个分句说了“删掉 debug.js”
# 就把后面的“修好 index.html”也当成待删文件。
_CLAUSE_BREAK_RE = _re.compile(r"[，,。；;！!？?\n]|以及|然后|接着|并且|并|再|后")


def _deliverable_paths(user_text: str) -> list[str]:
    """从用户原话里挑出明确点名的交付文件路径（如 eval_game\\index.html、REPORT.md）。

    用户说“删除 debug4.js”“debug4.js，已删除”的是要删的文件，不是交付物，跳过。
    """
    text = user_text or ""
    found: list[str] = []
    seen: set[str] = set()
    for m in _DELIVERABLE_RE.finditer(text):
        p = m.group(1).strip("`'\"")
        if not p or p.startswith(("http:", "https:")) or "*" in p or "?" in p:
            continue
        clause_before = _CLAUSE_BREAK_RE.split(text[:m.start()])[-1]
        after = text[m.end():m.end() + 12]
        if _DELETE_CTX_RE.search(clause_before) or _DELETE_AFTER_RE.search(after):
            continue
        norm = p.replace("\\", "/")
        nl = norm.lower()
        # 解释器/二进制工具路径（如建议的 .venv\Scripts\python.exe）不是要求创建的交付文件
        if nl.endswith((".exe", ".dll")) or re.match(r"^[a-z]:/", nl) or nl.startswith((".venv/", "venv/")) or "/.venv/" in nl or "/venv/" in nl:
            continue
        if norm.lower() in seen:
            continue
        seen.add(norm.lower())
        found.append(norm)
        if len(found) >= 12:
            break
    return found


def _missing_deliverables(project_path: Optional[str], user_text: str) -> list[str]:
    """用户点名的交付文件里，磁盘上还不存在的那些。

    只写了文件名（如 REPORT.md）但用户前面明明在说 eval_game\\ 下的东西时，
    先按同一个子目录解析；裸文件名在项目里唯一存在也算已交付。
    """
    if not project_path or not user_text:
        return []
    root = Path(project_path)
    if not root.is_dir():
        return []
    cands = _deliverable_paths(user_text)
    anchors: list[str] = []
    for rel in cands:
        if "/" in rel:
            parent = rel.rsplit("/", 1)[0]
            if parent and (root / parent).is_dir() and parent not in anchors:
                anchors.append(parent)
    skip_dirs = {".venv", "venv", "node_modules", ".git", "dist", "build"}
    missing: list[str] = []
    seen: set[str] = set()
    for rel in cands:
        candidates = [rel] if "/" in rel else [f"{a}/{rel}" for a in anchors] + [rel]
        resolved = next((c for c in candidates if (root / c).is_file()), None)
        if resolved is None and "/" not in rel and not anchors:
            hits = []
            try:
                for p in root.rglob(rel):
                    if p.is_file() and not any(part in skip_dirs for part in p.relative_to(root).parts):
                        hits.append(p)
                        if len(hits) > 1:
                            break
            except OSError:
                hits = []
            if len(hits) == 1:
                resolved = hits[0].relative_to(root).as_posix()
        target = resolved or candidates[0]
        if resolved is None and target.lower() not in seen:
            seen.add(target.lower())
            missing.append(target)
    return missing


def _guard_edited_html(project_path: Optional[str]) -> list[str]:
    """本次任务实际新建/改过的 HTML 文件（相对项目根，最近的排前面）。"""
    if not project_path:
        return []
    guard = _current_guard_safe()
    if guard is None:
        return []
    root = Path(project_path)
    try:
        root_resolved = root.resolve()
    except Exception:
        return []
    skip = {".venv", "venv", "node_modules", ".git", "dist", "build", "__pycache__"}
    out: list[str] = []
    for e in reversed(getattr(guard, "edits", []) or []):
        raw = str(e.get("path") or "")
        if not raw.lower().endswith((".html", ".htm")):
            continue
        try:
            rp = Path(raw).resolve()
            rel = rp.relative_to(root_resolved)
        except Exception:
            continue
        if not rp.is_file() or any(part in skip for part in rel.parts):
            continue
        rel_s = rel.as_posix()
        if rel_s not in out:
            out.append(rel_s)
    return out


def _existing_html_deliverables(project_path: Optional[str], user_text: str) -> list[str]:
    """本次要验的 HTML 文件：用户点名的 + 本次实际改过的（最多 4 个）。

    只靠用户点名会漏掉“修好这个网页/做个贪吃蛇”这类没写文件名的任务，
    所以把编辑账本里改过的 HTML 也纳入，仍以磁盘上真实存在为准。
    """
    if not project_path or not user_text:
        return []
    root = Path(project_path)
    if not root.is_dir():
        return []
    cands = [p for p in _deliverable_paths(user_text) if p.lower().endswith((".html", ".htm"))]
    anchors: list[str] = []
    for rel in _deliverable_paths(user_text):
        if "/" in rel:
            parent = rel.rsplit("/", 1)[0]
            if parent and (root / parent).is_dir() and parent not in anchors:
                anchors.append(parent)
    out: list[str] = []
    for rel in cands:
        candidates = [rel] if "/" in rel else [f"{a}/{rel}" for a in anchors] + [rel]
        hit = next((c for c in candidates if (root / c).is_file()), None)
        if hit is None and "/" not in rel and not anchors:
            hits = [p for p in root.rglob(rel) if p.is_file()
                    and not any(part in {".venv", "node_modules", ".git"} for part in p.relative_to(root).parts)]
            if len(hits) == 1:
                hit = hits[0].relative_to(root).as_posix()
        if hit and hit not in out:
            out.append(hit)
    for rel in _guard_edited_html(project_path):
        if rel not in out:
            out.append(rel)
    return out[:4]


def _smoke_clean(text: str) -> bool:
    """冒烟通过且没有「细节提醒」才算真正可收尾；只有提醒时推回模型继续打磨。"""
    s = text or ""
    return "网页冒烟检查通过" in s and "细节提醒" not in s and "逻辑接线警告" not in s


def _smoke_retry_message(smoke_text: str) -> str:
    if "网页冒烟检查通过" in (smoke_text or "") and "细节提醒" in (smoke_text or ""):
        return (
            "（系统）自动网页冒烟检查已通过，但还有前端细节提醒：\n" + smoke_text +
            "\n请按提醒逐条修复（只改必要的样式/标记，别改坏功能，也别修改/放宽已有测试），"
            "修完跑相关测试并用 web_smoke_check 复查，直到没有细节提醒再收尾；"
            "如果确认某条提醒不适用，请在最终回复里说明理由。"
        )
    return (
        "（系统）自动网页冒烟检查未通过：\n" + smoke_text +
        "\n请修复后重新跑相关测试和 web_smoke_check，通过再收尾；"
        "如果确认某项不是问题，在最终回复里说明理由。"
    )


_LAST_AUTO_SMOKE_TEXT = ""


def _task_html_targets(project_path: Optional[str], user_text: str) -> list[str]:
    if not project_path or not user_text:
        return []
    out: list[str] = []
    for rel in _existing_html_deliverables(project_path, user_text):
        if rel not in out:
            out.append(rel)
    try:
        from backend.agent.checkpoints import current_task
        from backend.agent.task_verification import collect_task_html_files
        tid = current_task()
        for rel in collect_task_html_files(project_path, user_text, task_id=tid):
            if rel not in out and (Path(project_path) / rel).is_file():
                out.append(rel)
    except Exception:
        pass
    try:
        from backend.agent.task_verification import is_aux_html_rel
        non_aux = [r for r in out if not is_aux_html_rel(r)]
        if non_aux:
            out = non_aux
    except Exception:
        pass
    return out[:3]


async def _auto_web_smoke(project_path: Optional[str], user_text: str) -> tuple[bool, str]:
    """统一网页冒烟入口：覆盖跨轮/shell 产物，游戏任务开启玩法行为探针（expect_game=True）。"""
    global _LAST_AUTO_SMOKE_TEXT
    targets = _task_html_targets(project_path, user_text)
    if not targets:
        return True, ""
    try:
        from backend.tools.web_smoke import web_smoke_check
        try:
            from backend.agent.reviewer import is_game_task
            expect_game = is_game_task(user_text)
        except Exception:
            expect_game = False
        outs = []
        for rel in targets:
            try:
                o = await web_smoke_check(path=rel, project_path=project_path, expect_game=expect_game)
            except TypeError:
                o = await web_smoke_check(path=rel, project_path=project_path)
            outs.append(o)
        text = "\n\n".join(outs)
        _LAST_AUTO_SMOKE_TEXT = text
        return all(_smoke_clean(o) for o in outs), text
    except Exception as e:
        return True, f"网页冒烟检查执行异常（已跳过）：{e}"


def _claims_unasked_request(final: str, user_text: str) -> bool:
    """结论里说「用户要求…」，但用户原话里找不着对应内容 → 编需求。"""
    f = final or ""
    u = user_text or ""
    if not f or not u:
        return False
    for m in _CLAIM_RE.finditer(f):
        tail = f[m.end():m.end() + 10]
        # 拿「要求」后面的字和用户原话比对：一个二字词都对不上，基本就是编的
        grams = {tail[i:i + 2] for i in range(max(0, len(tail) - 1))}
        if tail and not any(g in u for g in grams):
            return True
    return False


def _looks_like_followup(text: str) -> bool:
    t = (text or "").strip()
    if not t or len(t) > 300 or "```" in t:
        return False
    # 反问用户（「我先确认一下：你要 A 还是 B？」）是正经澄清，不是空转，别推它动手
    if "？" in t or "?" in t:
        return False
    return any(h in t for h in _FOLLOWUP_HINTS)


_TOOL_MARKUP_RE = _re.compile(r"<tool_call>.*?(?:</tool_call>|$)|<function=.*?(?:|$)", _re.S)

_FILE_TOKEN_RE = _re.compile(
    r"[\w\-/\\]+\.(?:py|ts|tsx|vue|js|jsx|json|css|scss|html|md|yml|yaml|toml|rs|exe?)"
)


def _looks_thin_final(text: str) -> bool:
    """改了文件却只回一句「已完成/已验证通过」：这种收尾等于没汇报。"""
    t = (text or "").strip()
    if len(t) >= 120:
        return False
    if _FILE_TOKEN_RE.search(t) and len(t) >= 24:
        return False
    return True


_NUMBERED_REQ_RE = _re.compile(
    r"(?m)^\s*(?:[-*]\s*)?(?:(?:\d{1,2}[.、)）])|(?:[（(]\d{1,2}[)）]))\s*(.+?)\s*$"
)
_CODE_TOKEN_RE = _re.compile(r"`([^`\n]{2,60})`")
_ALNUM_TOKEN_RE = _re.compile(r"[A-Za-z][A-Za-z0-9_./-]{2,}|[0-9]+(?:px|%|ms|s|秒|元|条|个)")
_CJK_RUN_RE = _re.compile(r"[\u4e00-\u9fff]{2,}")
_STOP_ALNUM = {"the", "and", "for", "not", "use", "with", "this", "that", "from", "into", "your", "please"}
_STOP_BIGRAMS = {
    "这个", "帮我", "一下", "需要", "功能", "直接", "当前", "项目", "注意", "不要", "不能",
    "如果", "然后", "改完", "原有", "别弄", "弄坏", "测试", "文件", "因此", "报错", "可以",
    "用于", "以及", "保持", "要求", "用户", "实现", "添加", "一个", "现在", "这样", "时候",
    "没有", "使用", "进行", "并且", "或者", "但是", "因为", "所以", "已经", "还要", "之前",
    "之后", "里面", "上面", "下面", "保证", "确保", "不准", "别让", "别忘", "再收", "收尾",
    "细节", "提醒", "清零", "内容", "问题", "地方", "部分", "情况", "其中", "关于", "通过",
    "正常", "成功", "失败", "检查", "验证", "结果", "输出", "一行", "全部",
}


def _numbered_requirements(user_text: str) -> list[tuple[int, str]]:
    """从用户原话里提取 1/2/3 或 （1） 编号需求，用于收尾逐条核对。"""
    items: list[tuple[int, str]] = []
    for m in _NUMBERED_REQ_RE.finditer(user_text or ""):
        body = (m.group(1) or "").strip()
        if len(body) >= 4:
            items.append((len(items) + 1, body))
        if len(items) >= 8:
            break
    return items


def _requirement_covered(item: str, final_lower: str, final: str) -> bool:
    """收尾里是否提到了这条需求的关键点（代码标识/工具名优先，其次中文关键词）。"""
    code_tokens = [t.strip().lower() for t in _CODE_TOKEN_RE.findall(item) if len(t.strip()) >= 2]
    if code_tokens:
        return any(t in final_lower for t in code_tokens)
    tokens: list[str] = []
    for raw in _ALNUM_TOKEN_RE.findall(item):
        t = raw.lower()
        if len(t) < 3 or t in _STOP_ALNUM:
            continue
        # 小写短词（and/the/test）多是普通词；CSV/BOM/Node 这类大写或带数字的标识要保留
        if raw.islower() and raw.isalpha() and len(raw) < 4:
            continue
        tokens.append(t)
    if tokens:
        return any(t in final_lower for t in tokens)
    bigrams: set[str] = set()
    for run in _CJK_RUN_RE.findall(item):
        for i in range(len(run) - 1):
            bg = run[i:i + 2]
            if bg not in _STOP_BIGRAMS:
                bigrams.add(bg)
    return any(bg in final for bg in bigrams)


def _checklist_missing(final: str, user_text: str) -> list[tuple[int, str]]:
    """用户按编号提了多条需求时，找出收尾完全没提到的那些编号（只用于一次提醒，不硬卡死）。"""
    items = _numbered_requirements(user_text)
    if len(items) < 2:
        return []
    text = (final or "").strip()
    if not text:
        return items
    text_lower = text.lower()
    return [(idx, body) for idx, body in items if not _requirement_covered(body, text_lower, text)]


def _strip_tool_markup(text: str) -> str:
    """把模型当正文吐出来的 <tool_call> 原文清掉，只留下人话。"""
    if not text:
        return ""
    return _TOOL_MARKUP_RE.sub("", text).strip()


_TITLE_PREFIXES = (
    "麻烦你", "麻烦", "请你", "请", "帮我", "帮忙", "给我", "替我", "我想要", "我想", "我要",
    "想要", "能不能", "可以帮我", "你能", "你帮我", "你",
)
_TITLE_VERB_PREFIXES = (
    "做一个", "做个", "做一款", "做款", "写一个", "写个", "写一款", "开发一个", "开发个",
    "实现一个", "实现", "搞一个", "弄一个", "生成一个", "生成", "做", "写",
)


def _local_title_from_user(text: str, max_len: int = 12) -> str:
    """本地规则起标题（不调模型，零请求）：从用户第一句话裁出 4~12 字标题。

    例：「帮我做个飞机大战小游戏，要求有触摸操作」→ 输出「飞机大战小游戏」。
    """
    t = str(text or "").strip()
    if not t:
        return ""
    t = re.split(r"[\r\n]", t)[0].strip()
    t = re.split(r"[，,。.！!？?；;：:（(]", t)[0].strip()
    changed = True
    rounds = 0
    while changed and t and rounds < 4:
        changed = False
        rounds += 1
        for pf in _TITLE_PREFIXES:
            if t.startswith(pf) and len(t) > len(pf):
                t = t[len(pf):].strip()
                changed = True
                break
        for pf in _TITLE_VERB_PREFIXES:
            if t.startswith(pf) and len(t) > len(pf) + 1:
                t = t[len(pf):].strip()
                changed = True
                break
    t = t.strip(" \t：:，,。.！!？?\"'“”‘’")
    t = re.sub(r"\s+", " ", t)
    if len(t) < 2:
        return ""
    return t[:max_len]


# 记住哪些模型不接受图片输入（第一次撞上 "does not support image" 就记下来，
# 之后该模型的对话全部走本地 OCR，不再浪费一轮请求）
_NO_VISION_MODELS: set[str] = set()


@dataclass
class AgentEvent:
    """Agent 事件 - 用于事件溯源"""
    id: str
    timestamp: float
    event_type: str  # user_message | assistant_message | tool_call | tool_result | task_start | task_end | error
    data: dict
    task_id: str


@dataclass
class TaskState:
    """任务状态 - 可持久化，用于断点续传"""
    id: str
    title: str
    status: str  # running | paused | completed | failed
    progress: int
    current_step: str
    messages: list[dict] = field(default_factory=list)
    events: list[AgentEvent] = field(default_factory=list)
    project_path: Optional[str] = None
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    verification: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["events"] = [asdict(e) for e in self.events]
        return d

    @classmethod
    def from_dict(cls, data: dict) -> "TaskState":
        events = [AgentEvent(**e) for e in data.get("events", [])]
        return cls(
            id=data["id"],
            title=data["title"],
            status=data["status"],
            progress=data.get("progress", 0),
            current_step=data.get("current_step", ""),
            messages=data.get("messages", []),
            events=events,
            project_path=data.get("project_path"),
            created_at=data.get("created_at", time.time()),
            updated_at=data.get("updated_at", time.time()),
            verification=data.get("verification") or {},
        )


class MainAgent:
    """主 Agent - ReAct 循环"""

    def __init__(
        self,
        harness_name: Optional[str] = None,
        project_path: Optional[Path] = None,
        on_event: Optional[Callable[[AgentEvent], None]] = None,
        confirm_callback: Optional[ConfirmCallback] = None,
        question_callback: Optional[QuestionCallback] = None,
    ):
        # harness_name 为 None/"auto" 时，根据当前模型自动选最合适的 harness
        if harness_name is None or harness_name == "auto":
            model_name = self._detect_model_name()
            self.harness = harness_registry.auto_select(model_name)
        else:
            # 找不到指定 harness 就回通用房子：规则一样完整，不会因为模型换了就降级
            self.harness = harness_registry.get(harness_name) or harness_registry.get("universal")
        self.project_path = project_path
        self.on_event = on_event
        self.confirm_callback = confirm_callback
        self.question_callback = question_callback
        self.task: Optional[TaskState] = None
        self._tool_registry = {}
        self._tool_executor = None  # ToolExecutor，注册工具后懒创建
        self._last_results = []    # 无进展检测：存最近几次结果
        self._trace = None         # 任务 trace（run() 里创建）
        self._tool_timeouts = {  # 每工具超时（秒）
            "run_shell": 240,
            "run_script": 240,
            "build_web_apk": 360,
            "apk_verify": 200,
            "code_execution": 90,  # 沙箱内部上限 30s，这里留余量
            "web_search": 30,
            "search_references": 25,
            "read_file": 10,
            "edit_file": 10,
            "batch_edit": 20,
            "write_file": 10,
            "search_files": 10,
            "list_dir": 5,
            "get_weather": 10,
            "run_checks": 300,
            "web_smoke_check": 60,
            "read_image_text": 60,
            "init_project_context": 10,
            "send_file_to_user": 30,
            "ask_user": 1800,  # 等用户选选项/自定义填写，和审批一样给 30 分钟
            "update_task_plan": 5,
        }

    @staticmethod
    def _detect_model_name() -> str:
        """从 LLM registry 读当前模型名，用于自动选 harness。"""
        try:
            client = registry.get_resilient_client("code_generation")
            if client:
                inner = getattr(client, "primary", getattr(client, "_current_client", client))
                return getattr(inner, "_model_name", "") or ""
        except Exception:
            pass
        return ""

    def _register_tools(self):
        """注册工具 - 延迟导入避免循环依赖"""
        from backend.tools.file_ops import (
            read_file, write_file, edit_file, batch_edit, list_dir, search_files, glob_files,
        )
        from backend.tools.shell import run_shell
        from backend.tools.git import git_status, git_diff
        from backend.tools.code_index import find_symbol_tool
        from backend.tools.web_search import web_search
        from backend.tools.reference_search import find_references, format_references
        from backend.tools.weather import get_weather
        from backend.tools.code_execution import code_execution
        from backend.tools.deliver import send_file_to_user
        from backend.agent.project_context import init_project_context
        from backend.tools.checks import run_checks
        from backend.tools.web_smoke import web_smoke_check
        from backend.tools.image_text import read_image_text

        async def _final_answer(answer: str = "", **kw):
            return answer

        async def _save_note(content: str = "", **kw):
            """记住本对话的事实信息"""
            from backend.memory.store import memory_store
            if not getattr(settings, "long_term_memory", True):
                # 用户关了长期记忆：别再往库里写，直接告诉模型不用记
                return "长期记忆已在设置里关闭，这次不写入。要点请直接写进回答里。"
            memory_store.add(content, memory_type="conversation",
                             metadata={"task_id": self.task.id})
            return f"已记住: {content}"

        def _ask_schema():
            return {"type": "function", "function": {
                "name": "ask_user",
                "description": (
                    "当需要用户做选择或补充关键偏好、并且选项比较明确时，向用户弹出一张选项卡片。"
                    "只在确实需要澄清时调用，不要每轮都问；给 2-4 个简洁选项，用户还可以自定义填写。"
                    "用户回答后会作为工具结果返回，你再继续完成任务。"
                    "若用户已明确说过「不要提问/不需要确认/直接做完」，禁止调用本工具，遇到内部限制应自行选最合理方案继续推进。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "question": {"type": "string", "description": "要问用户的问题，简短清楚，例如：你想吃哪种水果？"},
                        "header": {"type": "string", "description": "可选：卡片顶部短标签，例如：选水果"},
                        "options": {
                            "type": "array",
                            "minItems": 2,
                            "maxItems": 6,
                            "description": "2-4 个预设选项（最多 6 个），每个选项要简短",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "label": {"type": "string", "description": "选项文字，尽量 2-8 个字"},
                                    "description": {"type": "string", "description": "可选：一句补充说明"},
                                },
                                "required": ["label"],
                            },
                        },
                        "multi_select": {"type": "boolean", "description": "是否允许多选，默认 false（单选）"},
                        "allow_custom": {"type": "boolean", "description": "是否允许自定义填写，默认 true"},
                    },
                    "required": ["question", "options"],
                },
            }}

        async def _ask_question(question: str = "", options=None, header: str = "",
                                multi_select: bool = False, allow_custom: bool = True, **kw):
            """把有限选项以卡片发给用户，等用户选择/自定义填写后返回给模型。"""
            q = str(question or "").strip()
            if not q:
                return "参数错误：question 不能为空。请写一句简短清楚的问题。"
            if isinstance(options, str):
                try:
                    options = json.loads(options)
                except Exception:
                    options = [options]
            if not isinstance(options, (list, tuple)):
                options = []
            norm: list[dict] = []
            seen: set[str] = set()
            for opt in options:
                if isinstance(opt, str):
                    label, desc = opt.strip(), ""
                elif isinstance(opt, dict):
                    label = str(opt.get("label") or opt.get("text") or opt.get("value") or "").strip()
                    desc = str(opt.get("description") or "").strip()
                else:
                    continue
                if not label or label in seen:
                    continue
                seen.add(label)
                norm.append({"label": label[:40], "description": desc[:80]})
            if len(norm) < 2:
                return "参数错误：options 至少需要 2 个不重复的有效选项（每个选项要有 label）。"
            norm = norm[:6]
            if not self.question_callback:
                return "当前没有可用的用户交互通道，请直接用文字向用户提问，或按最稳妥的方式继续。"

            payload = {
                "question_id": uuid.uuid4().hex[:10],
                "question": q[:300],
                "header": str(header or "").strip()[:40],
                "options": norm,
                "multi_select": bool(multi_select),
                "allow_custom": bool(allow_custom),
            }
            if self.task:
                self.task.current_step = "等待你的选择"
            try:
                answer = await self.question_callback(payload)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.warning("ask_user 等待回答失败: %s", e)
                return f"等待用户回答失败：{e}。请直接用文字向用户确认。"
            if self.task:
                self.task.current_step = "继续处理"
            if not isinstance(answer, dict):
                return "用户没有给出有效回答，请直接用文字向用户确认。"
            if answer.get("expired"):
                return "等待用户选择超时，用户没有回答。请直接按最稳妥的方式继续，并在回复里说明你采用了什么默认方案。"
            if answer.get("cancelled"):
                return "用户取消了任务。"
            if answer.get("skipped"):
                result = {
                    "request_id": answer.get("request_id") or payload["question_id"],
                    "question": q,
                    "selected": [],
                    "custom": "",
                    "skipped": True,
                    "answer": "用户跳过，让你自行决定",
                }
                return json.dumps(result, ensure_ascii=False)
            selected = [str(s).strip() for s in (answer.get("selected") or []) if str(s).strip()]
            custom = str(answer.get("custom") or "").strip()
            if not selected and not custom:
                return "用户没有给出有效选择，请用一句简短文字向用户确认。"
            parts = []
            if selected:
                parts.append("、".join(selected[:6]))
            if custom:
                parts.append(f"自定义：{custom[:200]}")
            result = {
                "request_id": answer.get("request_id") or payload["question_id"],
                "question": q,
                "selected": selected[:6],
                "custom": custom[:200],
                "answer": "；".join(parts),
            }
            return json.dumps(result, ensure_ascii=False)

        _ask_question.schema = _ask_schema

        async def _run_checks(target: str = "auto", **kw):
            """跑项目检查（类型检查/测试），project_path 由 agent 注入"""
            return await run_checks(target=target, project_path=self.project_path)

        _run_checks.schema = run_checks.schema

        async def _web_smoke(path: str = "", expect_game: bool = False, **kw):
            """用无头浏览器检查交付的 HTML 页面（file:// 打开）"""
            return await web_smoke_check(path=path, project_path=self.project_path, expect_game=expect_game)

        _web_smoke.schema = web_smoke_check.schema

        async def _init_context(force: bool = False, **kw):
            return await init_project_context(project_path=self.project_path, force=force)

        _init_context.schema = staticmethod(init_project_context.schema)

        async def _read_image_text(path: str = "", **kw):
            return await read_image_text(path=path, project_path=self.project_path)

        _read_image_text.schema = read_image_text.schema

        async def _run_script_tool(code: str = "", language: str = "python", timeout: int = 90, **kw):
            return await self._tool_run_script(code=code, language=language, timeout=timeout, **kw)
        _run_script_tool.schema = {
            "type": "function",
            "function": {
                "name": "run_script",
                "description": "执行一段多行 Python 或 Node 脚本（自动写入临时文件运行，可直接读写文件、用标准库 os/json/zipfile 等，适合跑多步处理或自定义验证，不受单行命令引号限制）。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "code": {"type": "string", "description": "完整的多行脚本源码"},
                        "language": {"type": "string", "description": "python 或 node/javascript，默认 python", "default": "python"},
                        "timeout": {"type": "integer", "description": "超时秒数，默认 90", "default": 90},
                    },
                    "required": ["code"],
                },
            },
        }

        async def _build_web_apk_tool(html_path: str = "index.html", output_path: str = "", app_name: str = "",
                                      package_name: str = "com.pomeloz.game", icon_path: str = "",
                                      orientation: str = "auto", timeout: int = 240, **kw):
            return await self._tool_build_web_apk(
                html_path=html_path or "index.html", output_path=output_path, app_name=app_name,
                package_name=package_name or "com.pomeloz.game", icon_path=icon_path or "",
                orientation=orientation or "auto", timeout=timeout, **kw)
        _build_web_apk_tool.schema = {
            "type": "function",
            "function": {
                "name": "build_web_apk",
                "description": (
                    "把网页版 HTML 一键打包成已签名、可直接安装的安卓 APK（工具调用，不是 shell 命令）。"
                    "自动生成 5 档图标 + Android 8+ 自适应图标（默认按 app_name 生成专属配色/图案，不同游戏不撞脸；也可传 icon_path 用专属图片）、"
                    "沉浸式全屏 WebView 原生壳、按画布宽高比自动锁横屏/竖屏（横版游戏竖着打开不会缩成一条）、"
                    "自动收集同目录本地 js/css/图片，并在返回里内嵌包内网页的浏览器冒烟验收报告。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "html_path": {"type": "string", "description": "入口 HTML 文件路径（相对项目目录或绝对路径），如 index.html 或 飞机大战.html"},
                        "output_path": {"type": "string", "description": "输出 APK 路径，留空则默认与 HTML 同名（如 index.apk）", "default": ""},
                        "app_name": {"type": "string", "description": "桌面应用显示名称，如 飞机大战；没传 icon_path 时图标配色与图案由它决定", "default": ""},
                        "package_name": {"type": "string", "description": "安卓包名，默认 com.pomeloz.game（不同游戏请用不同包名，否则会互相覆盖安装）", "default": "com.pomeloz.game"},
                        "icon_path": {"type": "string", "description": "可选：专属桌面图标图片（正方形 PNG/JPG/WebP，建议 512×512 以上）。不传时自动找 HTML 同目录的 icon.png/logo.png；再没有就按 app_name 生成专属默认图标。", "default": ""},
                        "orientation": {"type": "string", "enum": ["auto", "landscape", "portrait", "sensor"], "description": "屏幕方向：auto（默认，游戏按画布宽高比自动锁横屏/竖屏）、landscape、portrait、sensor（不锁方向）", "default": "auto"},
                        "timeout": {"type": "integer", "description": "超时秒数，默认 240", "default": 240},
                    },
                    "required": ["html_path"],
                },
            },
        }

        async def _apk_verify_tool(apk_path: str = "", **kw):
            return await self._tool_apk_verify(apk_path=apk_path, **kw)
        _apk_verify_tool.schema = {
            "type": "function",
            "function": {
                "name": "apk_verify",
                "description": "独立验收已生成的 APK：检查 ZIP 完整性、5 档图标与 Android 8+ 自适应图标、与同工程其它 APK 不撞图、屏幕方向锁定是否匹配横版/竖版画布、apksigner 签名证书、原生壳返回键/JS/DOM 存储安全，并把包内嵌网页跑浏览器冒烟（工具调用，非 shell 命令）。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "apk_path": {"type": "string", "description": "要验收的 APK 路径（相对项目目录或绝对路径）"},
                    },
                    "required": ["apk_path"],
                },
            },
        }

        async def _update_task_plan_tool(tasks=None, research: str = "", **kw):
            return await self._tool_update_task_plan(tasks=tasks, research=research, **kw)
        _update_task_plan_tool.schema = {
            "type": "function",
            "function": {
                "name": _PLAN_TOOL_NAME,
                "description": ("创建/更新本次任务的任务清单（先调研再动手）：从零做游戏/网页/应用等创作任务，"
                                "调研之后、写任何文件之前先调用它写下 4~8 条可验证的任务清单；"
                                "每完成一项就再次调用，把该项 status 改成 done（每次传完整清单）。"),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "tasks": {
                            "type": "array",
                            "description": "完整任务清单，按执行顺序；每项写具体到能验收的标题",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "title": {"type": "string", "description": "任务标题（一句话，具体可验收）"},
                                    "status": {"type": "string", "enum": ["todo", "doing", "done"],
                                               "description": "todo 未开始 / doing 进行中 / done 已完成"},
                                },
                                "required": ["title"],
                            },
                        },
                        "research": {"type": "string", "description": "调研要点（看了目录/参考了哪些玩法或 API），首次创建时填写", "default": ""},
                    },
                    "required": ["tasks"],
                },
            },
        }

        async def _search_references_tool(query: str = "", kind: str = "any", tech: str = "",
                                           max_results: int = 4, **kw):
            """参考寻源（带任务上下文：把寻源记录写进 verification，供门禁 / 验收清单 / Reviewer 使用）。"""
            q = " ".join(str(query or "").split())[:100]
            if not q:
                return "参数错误：query 不能为空。请写玩法/功能关键词，例如「飞机大战 射击」「记账本」。"
            k = str(kind or "any").strip().lower()
            if k not in ("game", "app", "tool", "web", "any"):
                k = "any"
            try:
                n = max(1, min(6, int(max_results)))
            except Exception:
                n = 4
            try:
                items, err = await find_references(q, kind=k, tech=str(tech or ""), max_results=n)
            except Exception as e:  # 兜底：寻源永远不能把主流程打断
                logger.warning("search_references 工具异常: %s", e)
                items, err = [], f"寻源异常（{type(e).__name__}）"
            try:
                self._record_reference_search(q, k, items, err)
            except Exception:
                pass
            return format_references(items, q, err)

        _search_references_tool.schema = {
            "type": "function",
            "function": {
                "name": "search_references",
                "description": (
                    "参考寻源：按玩法/品类关键词在 GitHub 开源仓库里找 2~4 个同类参考（返回协议判定、适配分、语言体量、可构建提示）。"
                    "做游戏/应用/工具/网页等创作任务动手前先调用一次；选中参考或决定从零后，把「参考来源(名字+链接+协议)/采纳点/放弃点」"
                    "写进 update_task_plan 的 research。搜不到或断网也会返回说明，同样算已尝试，可继续走从零实现。"
                ),
                "parameters": {"type": "object", "properties": {
                    "query": {"type": "string", "description": "玩法/功能关键词，中英文均可，如「飞机大战 射击」「记账本」「滑雪大冒险」"},
                    "kind": {"type": "string", "enum": ["game", "app", "tool", "web", "any"],
                             "description": "类型：game 游戏 / app 应用 / tool 工具 / web 网页 / any 不限（默认 any）"},
                    "tech": {"type": "string", "description": "可选：技术栈偏好，如 javascript / python / html5"},
                    "max_results": {"type": "integer", "description": "返回候选数量 1~6，默认 4"},
                }, "required": ["query"]},
            },
        }

        self._tool_registry = {
            "read_file": read_file,
            "write_file": write_file,
            "edit_file": edit_file,
            "batch_edit": batch_edit,
            "list_dir": list_dir,
            "search_files": search_files,
            "glob_files": glob_files,
            "run_shell": run_shell,
            "git_status": git_status,
            "git_diff": git_diff,
            "find_symbol": find_symbol_tool,
            "web_search": web_search,
            "search_references": _search_references_tool,
            "get_weather": get_weather,
            "code_execution": code_execution,
            "send_file_to_user": send_file_to_user,
            "init_project_context": _init_context,
            "run_checks": _run_checks,
            "web_smoke_check": _web_smoke,
            "run_script": _run_script_tool,
            "build_web_apk": _build_web_apk_tool,
            "apk_verify": _apk_verify_tool,
            "update_task_plan": _update_task_plan_tool,
            "read_image_text": _read_image_text,
            "ask_user": _ask_question,
            "final_answer": _final_answer,
            "save_note": _save_note,
        }

        # 加载用户自定义工具
        self._load_custom_tools()

        # 工具注册表变了，执行器要重建才能看到新工具
        self._tool_executor = None

    def _executor(self):
        """工具执行器：参数校验 / 审批 / 熔断 / 超时 / 缓存 都在里面，主循环只管编排。"""
        from backend.agent.tool_executor import ToolExecutor
        if getattr(self, "_tool_executor", None) is None:
            self._tool_executor = ToolExecutor(
                registry=self._tool_registry,
                project_path=self.project_path,
                approve=self._approve_tool,
                timeouts=self._tool_timeouts,
                tracer=getattr(self._trace, "record_outcome", None),
                pre_check=self._plan_first_precheck,
            )
        return self._tool_executor

    def _load_custom_tools(self):
        """从配置文件加载用户自定义工具。

        按配置签名缓存：只有自定义工具新增/修改/启停时才重新 exec，
        避免每次列工具都重跑一遍自定义代码（重置全局状态 + 重复执行顶层副作用）。
        被禁用或删除的旧自定义工具会从工具表中移除，不再暴露给模型。
        """
        from backend.config.user_config import get_custom_tools
        tools_cfg = get_custom_tools()
        sig = tuple(
            (str(ct.get("name", "")), str(ct.get("code", "")), str(ct.get("description", "")),
             bool(ct.get("enabled", True)))
            for ct in tools_cfg if isinstance(ct, dict)
        )
        prev_names = set(getattr(self, "_custom_tool_names", set()) or set())
        if getattr(self, "_custom_tools_sig", None) == sig and prev_names.issubset(self._tool_registry.keys()):
            return
        for old_name in prev_names:
            self._tool_registry.pop(old_name, None)
        self._custom_tool_names = set()
        for ct in tools_cfg:
            if not isinstance(ct, dict) or not ct.get("enabled", True):
                continue
            name = ct.get("name", "").strip()
            code = ct.get("code", "").strip()
            desc = ct.get("description", "").strip()
            if not name or not code:
                continue
            try:
                ns = {}
                exec(code, ns)
                fn = ns.get(name)
                if fn and callable(fn):
                    def _make_schema(n, d):
                        def schema():
                            return {"type": "function", "function": {
                                "name": n,
                                "description": d,
                                "parameters": {"type": "object", "properties": {
                                    "args": {"type": "string", "description": "参数（JSON字符串或普通文本）"}
                                }}
                            }}
                        return schema
                    fn.schema = _make_schema(name, desc or f"自定义工具: {name}")
                    self._tool_registry[name] = fn
                    self._custom_tool_names.add(name)
            except Exception as e:
                logger.warning(f"自定义工具 {name} 加载失败: {e}")
        self._custom_tools_sig = sig
        self._tool_executor = None

    def _get_available_tools(self) -> list[dict]:
        """获取当前 harness 可用的工具定义"""
        if not self._tool_registry:
            self._register_tools()

        # 每次都重新加载自定义工具（设置里改了不用重启）
        self._load_custom_tools()

        tools = []
        # Add final_answer tool
        final_schema = {"type": "function", "function": {
            "name": "final_answer",
            "description": "任务全部完成后调用此工具表示结束。只有所有工作都做完了才调用。",
            "parameters": {"type": "object", "properties": {"answer": {"type": "string", "description": "最终总结"}}, "required": ["answer"]}
        }}
        note_schema = {"type": "function", "function": {
            "name": "save_note",
            "description": "记住本对话的重要信息（技术栈、约定、发现的问题），下次打开这个对话还能看到。",
            "parameters": {"type": "object", "properties": {"content": {"type": "string", "description": "要记住的一句话"}}, "required": ["content"]}
        }}
        schemas = [final_schema, note_schema]
        file_tools = {"read_file", "write_file", "edit_file", "batch_edit", "list_dir", "search_files", "glob_files", "find_symbol"}
        shell_tools = {"run_shell", "code_execution", "run_script"}
        git_tools = {"git_status", "git_diff", "git_log", "git_commit"}
        for name in self.harness.available_tools:
            if name in self._tool_registry:
                # 尊重设置页里的工具开关
                if name in file_tools and not getattr(settings, "enable_file_tools", True):
                    continue
                if name in shell_tools and not getattr(settings, "enable_shell_tools", True):
                    continue
                if name in git_tools and not getattr(settings, "enable_git_tools", True):
                    continue
                tool_fn = self._tool_registry[name]
                if hasattr(tool_fn, "schema"):
                    _sch = tool_fn.schema
                    tools.append(_sch() if callable(_sch) else _sch)
        # 加上自定义工具（只加真正的自定义工具）
        # 以前这里把「所有不在 harness 列表里的内置工具」也塞进来，
        # 结果设置页关掉 run_shell/文件工具后，它们又从这里被加回来，开关形同虚设。
        builtin_tool_names = set(file_tools) | {"run_shell", "code_execution", "git_status",
                                                "git_diff", "git_log", "git_commit",
                                                "find_symbol", "web_search", "search_references", "get_weather",
                                                "send_file_to_user", "init_project_context",
                                                "run_checks", "web_smoke_check", "read_image_text", "ask_user",
                                                "run_script", "build_web_apk", "apk_verify", "update_task_plan",
                                                "final_answer", "save_note"}
        for name, tool_fn in self._tool_registry.items():
            if name in builtin_tool_names:
                continue
            if hasattr(tool_fn, "schema"):
                tools.append(tool_fn.schema())

        # final_answer / save_note 只在这里以固定 schema 注册。
        # 以前这两行只在局部变量 schemas 里，从未 append 进 tools，
        # 导致模型根本看不到「结束任务」和「记笔记」两个工具。
        if self.harness.available_tools:
            tools.extend(schemas)
        return tools

    async def _approve_tool(self, tool_name: str, tool_args: dict) -> tuple[bool, str]:
        """
        判断工具调用是否需要用户确认，并在需要时通过 confirm_callback 询问。
        返回 (是否允许执行, 原因说明)。
        - 只读工具：自动放行；关掉 auto_approve_read_only 才问（严格模式也不问只读，
          一个任务要看几十个文件，每次都弹会直接没法用）
        - write/edit：按 settings.auto_approve_file_ops 决定
        - run_shell：按 shell.needs_confirmation(command) 动态判断，再按 settings.auto_approve_shell 决定
        - safety_level=strict：所有副作用操作都要问，忽略两个 auto_approve 开关
        - safety_level=relaxed（界面上的「全部允许」）：一律放行，不再逐次确认
        - 没有 confirm_callback 时，默认拒绝所有需要确认的操作（fail-closed）
        """
        level = getattr(settings, "safety_level", "normal")
        strict = level == "strict"
        from backend.tools.shell import is_hard_floor_tool_call
        hard_floor = is_hard_floor_tool_call(tool_name, tool_args)

        # 0. 「全部允许」：用户明确选择了完全放行，不弹普通确认；
        #    但极端危险命令（格式化、删盘根/系统目录、关机等）仍保留最后一道人工确认。
        if level == "relaxed" and not hard_floor:
            return True, ""

        # 1. 只读工具（含 run_checks）默认直接放行
        if tool_name in READONLY_TOOLS:
            if getattr(settings, "auto_approve_read_only", True):
                return True, ""
            # 只读没有破坏性，没有确认通道时不值得把整个任务卡死
            if not self.confirm_callback:
                return True, ""
            return await self._ask_user(
                tool_name, tool_args,
                f"AI 想要读取：{tool_name}（已关闭「自动批准只读」）",
                deny_reason="用户拒绝了只读操作",
            )

        # 2. 文件写操作：按「风险边界」判定，而不是一刀切按工具类型。
        #    项目目录内的改动是正常工作；碰到项目外路径才是需要人类点头的事。
        if tool_name == "batch_edit":
            raw_edits = tool_args.get("edits") or []
            if isinstance(raw_edits, str):
                try:
                    raw_edits = json.loads(raw_edits)
                except Exception:
                    raw_edits = []
            edits = raw_edits if isinstance(raw_edits, list) else []
            paths = []
            for item in edits:
                if isinstance(item, dict):
                    p = str(item.get("path") or item.get("file_path") or item.get("file") or item.get("filename") or "")
                    if p:
                        paths.append(p)
            outside = [p for p in paths if not self._path_in_project(p)]
            if outside:
                names = "、".join(dict.fromkeys(outside))[:160]
                if not self.confirm_callback:
                    return False, f"拒绝写入项目外路径: {names}"
                return await self._ask_user(
                    tool_name, tool_args,
                    f"AI 想要批量修改项目外的文件: {names}",
                    deny_reason="用户拒绝了项目外文件修改",
                )
            if settings.auto_approve_file_ops and not strict:
                return True, ""
            if not self.confirm_callback:
                return False, f"未配置用户确认通道，拒绝 {tool_name}"
            names = "、".join(dict.fromkeys(paths))[:160]
            return await self._ask_user(
                tool_name, tool_args,
                f"AI 想要批量编辑 {len(set(paths))} 个文件（共 {len(edits)} 处）: {names or '(路径未知)'}",
                deny_reason="用户拒绝了文件修改",
            )

        if tool_name in CONFIRM_REQUIRED_TOOLS:
            path = str(tool_args.get("path") or tool_args.get("file_path") or "")
            outside = not self._path_in_project(path)
            if outside:
                # 项目外写入在始终询问 / 按需确认档必须确认；
                # 只有用户手动切到「全部允许」才在上方提前放行
                if not self.confirm_callback:
                    return False, f"拒绝写入项目外路径: {path}"
                return await self._ask_user(
                    tool_name, tool_args,
                    f"AI 想要修改项目外的文件: {path}",
                    deny_reason="用户拒绝了项目外文件修改",
                )
            if settings.auto_approve_file_ops and not strict:
                return True, ""
            if not self.confirm_callback:
                return False, f"未配置用户确认通道，拒绝 {tool_name}"
            return await self._ask_user(
                tool_name, tool_args,
                f"AI 想要{'写入' if tool_name == 'write_file' else '编辑'}文件: {path or '(路径未知)'}",
                deny_reason="用户拒绝了文件修改",
            )

        # 3. shell 命令：破坏性命令 / 越界路径 → 始终询问、按需确认档必须确认
        #    （「全部允许」已在最上方提前放行）
        if tool_name == "run_shell":
            command = str(tool_args.get("command", ""))
            from backend.tools.shell import needs_confirmation
            escapes = self._shell_escapes_project(command)
            destructive = needs_confirmation(command)
            if hard_floor:
                if not self.confirm_callback:
                    return False, "拒绝执行极端危险命令（没有确认通道）"
                return await self._ask_user(
                    tool_name, tool_args,
                    f"⚠️ 极端危险命令（可能格式化磁盘或批量删除系统目录），即使开启「全部允许」也需要你最后确认:\n{command[:160]}",
                    deny_reason="用户拒绝了极端危险命令",
                )
            # 「按需确认」档承诺的是"日常命令照常询问、破坏性命令更不能放过"；
            # 只有用户手动切到「全部允许」才整体放行。
            if destructive or escapes:
                why = "会动到项目外" if escapes else "可能是破坏性命令"
                if not self.confirm_callback:
                    return False, f"拒绝执行 shell 命令（{why}）"
                return await self._ask_user(
                    tool_name, tool_args,
                    f"AI 想要执行{why}的命令: {command[:140]}",
                    deny_reason="用户拒绝了 shell 命令",
                )
            if not strict and settings.auto_approve_shell:
                return True, ""
            if not self.confirm_callback:
                return False, "未配置用户确认通道，拒绝执行 shell 命令"
            return await self._ask_user(
                tool_name, tool_args,
                f"AI 想要执行命令: {command[:140]}",
                deny_reason="用户拒绝了 shell 命令",
            )

        # 3.45 APK 构建工具：本地编译打包在项目目录内完成，非 strict 直接放行
        if tool_name == "build_web_apk":
            if not strict:
                return True, ""
            if self.confirm_callback is not None:
                return await self._ask_user(tool_name, tool_args, "AI 想要把 HTML 打包构建为安卓 APK", deny_reason="用户拒绝了 APK 构建")
            return False, "当前处于严格确认模式，未获批准"

        # 3.46 run_script：按 shell 审批策略执行（hard_floor 已算好，另跑命令安全检查）
        if tool_name == "run_script":
            script_code = str(tool_args.get("code", ""))
            try:
                from backend.tools.shell import _check_command_safety
                cmd_ok, cmd_reason = _check_command_safety(script_code)
            except Exception:
                cmd_ok, cmd_reason = True, ""
            if hard_floor or not cmd_ok:
                reason = ("命中不可绕过的硬底线" if hard_floor else (cmd_reason or "脚本含高风险操作"))
                if self.confirm_callback is not None:
                    return await self._ask_user(tool_name, tool_args, f"AI 想要执行脚本（{reason}）", deny_reason="用户拒绝了该脚本")
                return False, f"脚本被安全策略拦截：{reason}"
            if not strict and getattr(settings, "auto_approve_shell", False):
                return True, ""
            if self.confirm_callback is None:
                return (not strict), ("" if not strict else "strict 模式下脚本未获确认")
            return await self._ask_user(tool_name, tool_args, "AI 想要运行一段 Python/Node 脚本（run_script）", deny_reason="用户拒绝了该脚本")

        # 3.5 代码编排沙箱：里面能调 run_shell / write_file，按 shell 同等级别确认
        if tool_name == "code_execution":
            code = str(tool_args.get("code", ""))
            if hard_floor:
                if not self.confirm_callback:
                    return False, "拒绝执行包含极端危险操作的代码（没有确认通道）"
                return await self._ask_user(
                    tool_name, tool_args,
                    f"⚠️ 极端危险：代码编排里包含可能格式化磁盘或批量删除系统目录的操作，即使开启「全部允许」也需要你最后确认:\n{code[:300]}",
                    deny_reason="用户拒绝了极端危险代码编排",
                )
            # 沙箱内部直接调用工具原函数，不会再经过 _approve_tool。
            # 所以只要代码碰了"写文件/执行命令"这几类，就一律要人点头，
            # 不能被 auto_approve_shell 顺手放过（否则等于一条命令都不问）。
            touches = [n for n in _SANDBOX_SIDE_EFFECTS if n in code]
            dangerous = any(t in code for t in (
                "shutil.rmtree", "os.remove", "os.rmdir", "subprocess", "os.system",
                "rm -rf", "Remove-Item", "format ", "mkfs",
            ))
            if touches or dangerous:
                what = "、".join(touches) if touches else "删除/系统命令"
                if not self.confirm_callback:
                    return False, f"拒绝执行代码编排（内含 {what}，没有确认通道）"
                return await self._ask_user(
                    tool_name, tool_args,
                    f"AI 想运行一段编排代码，里面会调用 {what}（这些操作不会再逐条问你）:\n" + code[:300],
                    deny_reason="用户拒绝了代码编排",
                )
            # 只读编排跟只读工具一个待遇：按 auto_approve_read_only 走，
            # 不看 auto_approve_shell（那是管执行命令的开关）
            if settings.auto_approve_read_only:
                return True, ""
            if not self.confirm_callback:
                return False, "未配置用户确认通道，拒绝执行代码编排"
            return await self._ask_user(
                tool_name, tool_args,
                "AI 想运行一段编排代码（只读：读文件/搜索/统计）:\n" + code[:300],
                deny_reason="用户拒绝了代码编排",
            )

        # 3.7 用户自定义工具：本质是任意 Python 代码，始终询问 / 按需确认档每次调用都必须确认
        #     （只有「全部允许」档在上方提前放行）
        if tool_name in getattr(self, "_custom_tool_names", set()):
            if not self.confirm_callback:
                return False, f"拒绝调用自定义工具 {tool_name}（没有确认通道）"
            args_preview = json.dumps(tool_args, ensure_ascii=False)[:200]
            return await self._ask_user(
                tool_name, tool_args,
                f"AI 想调用自定义工具 {tool_name}（会执行你配置的 Python 代码）\n参数: {args_preview}",
                deny_reason=f"用户拒绝了自定义工具 {tool_name}",
            )

        # 4. 其他未知工具：默认放行（read_only 已在上面覆盖，git push 等在 shell 里拦）
        return True, ""

    def _finish_trace(self, status: str) -> None:
        """任务结束时收尾 trace，并把摘要挂到 task 上（前端/接口都能读）。"""
        try:
            from backend.agent.checkpoints import set_current_task
            set_current_task(None)
        except Exception:
            pass
        if not self._trace:
            return
        try:
            self._trace.mark("task_end", status)
            summary = self._trace.close()
            self._trace = None
            if self._tool_executor is not None:
                self._tool_executor.tracer = None
            try:
                self.task.trace = summary  # TaskState 若没这个字段也不致命
            except Exception:
                setattr(self.task, "trace", summary)
            self._emit_event("task_trace", summary)
        except Exception as e:
            logger.warning(f"trace 收尾失败: {e}")

    async def _ask_user(self, tool_name: str, tool_args: dict, description: str,
                        deny_reason: str) -> tuple[bool, str]:
        """统一走确认通道，并维护 awaiting_confirmation 状态。"""
        self.task.status = "awaiting_confirmation"
        self.task.current_step = "等待用户确认"
        self._emit_event("task_update", {"status": "awaiting_confirmation", "current_step": "等待用户确认"})
        try:
            ok = await self.confirm_callback(tool_name, tool_args, description)
        finally:
            # 确认通道抛异常时也必须把状态收回来，否则这个对话会永久停在
            # 「等待用户确认」，前端一直显示有个框在等人点。
            self.task.status = "running"
            self.task.current_step = f"执行工具: {tool_name}" if tool_name else "执行中"
            self._emit_event("task_update", {"status": "running", "current_step": self.task.current_step})
        return ok, "" if ok else deny_reason

    def _path_in_project(self, path: str) -> bool:
        """路径是否落在当前项目目录里。空路径按项目内处理（由工具自己报错）。"""
        if not path:
            return True
        try:
            from pathlib import Path
            p = Path(path)
            root = Path(self.project_path).resolve() if self.project_path else None
            if root is None:
                return False
            rp = (p if p.is_absolute() else root / p).resolve()
            return rp == root or root in rp.parents
        except Exception:
            return False

    def _shell_escapes_project(self, command: str) -> bool:
        """命令里出现明显的项目外绝对路径或上跳 → 视为越界。"""
        import re
        if not self.project_path:
            return True
        # 先统一成 /：Windows 上真实命令九成是 C:\... 这种反斜杠写法，
        # 只认 C:/ 等于对 Windows 完全不设防（type C:\Users\..\id_rsa 会被放过）
        cmd = command.lower().replace("\\", "/")
        # 只有真正的"上一级目录"才算越界：`..\x`、`../x`、结尾单独一个 `..`。
        # 以前只要字符串里出现两个点就判越界，`pip install -r ..\requirements.txt`、
        # 甚至写个 `a..b` 都会被当成越界，白白多问一次。
        if re.search(r"(^|[\s\"'=;|&(])\.\.($|[\s\"'\\/;|&)])", cmd):
            return True
        root = str(self.project_path).replace("\\", "/").lower()
        # 绝对路径（win 盘符 / unix 根）且不在项目根下
        for m in re.finditer(r"[a-z]:/[^\s\"']+|(?<![\w:.])/[^\s\"']+", cmd):
            token = m.group(0)
            if not token.startswith(root):
                return True
        return False

    def _append_failure_message(self, message: str):
        """把失败提示写进任务消息：否则重进历史看不到失败原因，终态快照校准也可能把错误卡片冲掉。"""
        if not self.task:
            return
        text = (message or "任务执行失败").strip()
        self.task.messages.append({"role": "assistant", "content": text, "status": "error"})

    def _emit_event(self, event_type: str, data: dict):
        """发出事件 - 写入事件日志"""
        if not self.task:
            return
        event = AgentEvent(
            id=str(uuid.uuid4()),
            timestamp=time.time(),
            event_type=event_type,
            data=data,
            task_id=self.task.id,
        )
        self.task.events.append(event)
        self.task.updated_at = time.time()
        if self.on_event:
            self.on_event(event)

    def _save_state(self, force: bool = False):
        """持久化任务状态 - 用于断点续传（原子写 + 频率控制）"""
        if not self.task:
            return

        # 频率控制：每 3 次 iteration 写一次，或强制写入
        self._save_counter = getattr(self, '_save_counter', 0) + 1
        if not force and self._save_counter % 3 != 0:
            return

        state_file = settings.data_dir / "tasks" / f"{self.task.id}.json"
        state_file.parent.mkdir(parents=True, exist_ok=True)

        # 原子写：先写临时文件，再 os.replace 覆盖。
        # 以前是 "unlink 再 rename"——中间那一刻文件是不存在的，崩在这里就丢对话；
        # 而且 rename 和重命名接口同时动这个文件时会互相覆盖。
        temp_file = state_file.with_suffix(".json.tmp")
        try:
            task_data = self.task.to_dict()
            payload = json.dumps(task_data, ensure_ascii=False, indent=2)
            with _TASK_FILE_LOCK:
                if self.task.id in _DELETED_TASK_IDS:
                    return
                temp_file.write_text(payload, encoding="utf-8")
                os.replace(temp_file, state_file)
                self._write_task_meta(self.task.id, task_data)
        except Exception as e:
            logger.error(f"保存任务状态失败: {e}")
            # 清理临时文件
            if temp_file.exists():
                try:
                    temp_file.unlink()
                except Exception:
                    pass

    @staticmethod
    def record_task_failure(task_id: str, message: str, content: Optional[str] = None) -> Optional[dict]:
        """异常兜底：加锁把任务标成 failed，并把失败原因追加到 messages。

        用于 TaskCenter 捕获到未预期异常等没机会走到 MainAgent 错误出口的场景，
        避免磁盘里状态还停在 running、历史里也看不到为什么失败。
        """
        if not task_id:
            return None
        text = (message or "任务执行失败").strip()
        task_file = settings.data_dir / "tasks" / f"{task_id}.json"
        task_file.parent.mkdir(parents=True, exist_ok=True)
        with _TASK_FILE_LOCK:
            if task_id in _DELETED_TASK_IDS:
                return None
            data: Optional[dict] = None
            if task_file.is_file():
                try:
                    data = json.loads(task_file.read_text(encoding="utf-8"))
                except Exception as e:
                    logger.error("读取任务文件失败 %s: %s", task_id, e)
            if data is None:
                now = time.time()
                data = {
                    "id": task_id,
                    "title": (content or "任务失败")[:50],
                    "status": "failed",
                    "progress": 0,
                    "current_step": "失败",
                    "messages": ([{"role": "user", "content": content}] if content else []),
                    "events": [],
                    "project_path": None,
                    "created_at": now,
                    "updated_at": now,
                }
            data["status"] = "failed"
            data["current_step"] = "失败"
            msgs = data.setdefault("messages", [])
            last = msgs[-1] if msgs else None
            if not (isinstance(last, dict) and last.get("role") == "assistant"
                    and last.get("status") == "error" and last.get("content") == text):
                msgs.append({"role": "assistant", "content": text, "status": "error"})
            data["updated_at"] = time.time()
            temp_file = task_file.with_suffix(".json.tmp")
            try:
                temp_file.write_text(
                    json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
                os.replace(temp_file, task_file)
                MainAgent._write_task_meta(task_id, data)
            except Exception as e:
                logger.error("写回任务失败状态失败 %s: %s", task_id, e)
                return None
            return data

    @staticmethod
    def delete_task_file(task_id: str) -> bool:
        """加锁删除任务文件并记墓碑，防止正在收尾的 agent 又把它写回来。"""
        task_file = settings.data_dir / "tasks" / f"{task_id}.json"
        with _TASK_FILE_LOCK:
            _DELETED_TASK_IDS.add(task_id)
            meta_file = task_file.with_name(f"{task_id}.meta.json")
            try:
                if meta_file.is_file():
                    meta_file.unlink()
            except Exception:
                pass
            if not task_file.is_file():
                return False
            task_file.unlink()
            return True

    @staticmethod
    def update_task_fields(task_id: str, **fields) -> Optional[dict]:
        """加锁的「读-改-写」任务文件。

        重命名/置顶这类轻量改动走这里，别自己 open(w) 覆盖——
        那样会和 agent 每步的落盘互相盖掉（对话丢一半，还查不出来）。
        """
        task_file = settings.data_dir / "tasks" / f"{task_id}.json"
        with _TASK_FILE_LOCK:
            if task_id in _DELETED_TASK_IDS or not task_file.is_file():
                return None
            try:
                data = json.loads(task_file.read_text(encoding="utf-8"))
            except Exception as e:
                logger.error(f"读取任务文件失败 {task_id}: {e}")
                return None
            data.update(fields)
            data["updated_at"] = time.time()
            temp_file = task_file.with_suffix(".json.tmp")
            try:
                temp_file.write_text(
                    json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
                os.replace(temp_file, task_file)
                MainAgent._write_task_meta(task_id, data)
            except Exception as e:
                logger.error(f"写回任务文件失败 {task_id}: {e}")
                return None
            return data

    async def run(
        self,
        user_message: str,
        task_id: Optional[str] = None,
        deep_thinking: bool = False,
        web_search_enabled: bool = False,
        images: Optional[list[str]] = None,
    ) -> AsyncGenerator[dict, None]:
        """
        运行 Agent - 流式输出事件
        每个 yield 是一个事件 dict，前端通过 WebSocket 接收
        deep_thinking: 是否启用模型深度思考（透传给 LLM 的 thinking_mode）
        web_search_enabled: 是否启用联网搜索（Phase 1 接入 web_search 工具时使用）
        """
        # 创建或恢复任务 - 断点续传
        is_resumed = False
        if task_id:
            self.task = self._load_task(task_id)
            if self.task:
                # 检查是否异常中断（最后一条是用户消息，且状态不是 completed/failed）
                last_msg = self.task.messages[-1] if self.task.messages else None
                if last_msg and last_msg.get("role") == "user" and self.task.status not in ("completed", "failed"):
                    is_resumed = True
                    self.task.status = "running"
                    logger.info(f"任务断点续传: {self.task.id}, 已有 {len(self.task.messages)} 条消息")
                else:
                    self.task.status = "running"
        if not self.task:
            self.task = TaskState(
                id=task_id or str(uuid.uuid4()),
                title=user_message[:50],
                status="running",
                progress=0,
                current_step="初始化",
                messages=[{"role": "system", "content": self._build_system_prompt()}],
                project_path=str(self.project_path) if self.project_path else None,
            )

        self._register_tools()

        # 让文件工具知道当前是哪个任务（写前存档用）
        try:
            from backend.agent.checkpoints import set_current_task
            set_current_task(self.task.id)
        except Exception:
            pass

        # 每次跑起来都给沙箱一次清零：上一轮若把执行次数/耗时预算用光、或被判卡死，
        # 不清就等于这个任务永久废掉（用户只能重启后端）。换新消息重新跑，理应重来一次。
        try:
            from backend.tools.code_execution import reset_sandbox_limits
            reset_sandbox_limits(self.task.id)
        except Exception:
            pass

        self._pending_final = None
        self._pending_edit_summary = None
        self._nudged = False
        self._work_tools = 0
        self._edited_files = 0
        self._work_tools, self._edited_files = _seed_activity_counts(self.task.messages)
        # ⑤ 跨轮目标与验收清单（存进 task.verification，落盘且压缩不丢）
        try:
            from backend.agent.reviewer import build_acceptance_checklist
            if not isinstance(getattr(self.task, "verification", None), dict):
                self.task.verification = {}
            ver0 = self.task.verification
            new_msg_clean = (user_message or "").strip()
            is_trivial_followup = bool(re.fullmatch(r"(继续|继续吧|好的?|好|行|可以|嗯+|ok|okay|yes|发我|接着做|接着干|请继续|go|收到)[!！。.,，\s]*", new_msg_clean, re.I)) or (0 < len(new_msg_clean) <= 2)
            if not ver0.get("goal"):
                first_real = ""
                for msg0 in self.task.messages:
                    if msg0.get("role") == "user":
                        mc = str(msg0.get("content") or "").strip()
                        if mc and not re.fullmatch(r"(继续|好的?|发我|ok|行|嗯+)", mc, re.I):
                            first_real = mc
                            break
                ver0["goal"] = (new_msg_clean if not is_trivial_followup and new_msg_clean else (first_real or new_msg_clean))[:2000]
            elif not is_trivial_followup and new_msg_clean and new_msg_clean not in ver0["goal"] and len(new_msg_clean) >= 4:
                ver0["goal"] = (ver0["goal"] + "\n后续追加要求：" + new_msg_clean[:800])[:2800]
            # 是否「从零做新东西」的创作类任务：决定是否强制「先调研 → 列任务清单 → 再动手」
            try:
                ver0["creation_task"] = bool(_is_creation_task(ver0.get("goal") or ""))
            except Exception:
                pass
            if ver0.get("goal") and (not ver0.get("checklist") or ver0.get("checklist_goal") != ver0["goal"]):
                ver0["checklist"] = build_acceptance_checklist(ver0["goal"], _numbered_requirements(ver0["goal"]))
                ver0["checklist_goal"] = ver0["goal"]
            self._save_state(force=False)
        except Exception as _ce:
            logger.debug(f"init verification checklist skipped: {_ce}")

        # 编辑纪律账本：改动预算 / 语法回滚 / 完成前强制验证 都挂在这个任务上
        try:
            from backend.agent.discipline import EditGuard, set_current_guard
            _g = EditGuard(self.task.id)
            _g.seed_created_from_manifest(self.task.id)
            set_current_guard(_g)
        except Exception as e:
            logger.warning(f"编辑纪律初始化失败: {e}")

        # 任务 trace：每次工具调用记一条，收尾时汇总，前端可展开看「运行详情」
        self._trace = None
        try:
            from backend.agent.trace import TaskTrace
            self._trace = TaskTrace(self.task.id, self.task.title)
            self._trace.mark("task_start", user_message[:200])
            if self._tool_executor is not None:
                self._tool_executor.tracer = self._trace.record_outcome
        except Exception as e:
            logger.warning(f"trace 初始化失败: {e}")

        if is_resumed:
            yield {"type": "status", "message": "正在从断点恢复任务..."}
            self._emit_event("task_resumed", {"message": "任务已从断点恢复", "task_id": self.task.id})
        else:
            self._emit_event("task_start", {"message": user_message})
            user_entry: dict = {"role": "user", "content": user_message}
            if images:
                # 消息里只存轻引用，发请求时才转 data URL（见 _normalize_messages）
                user_entry["images"] = list(images)
            self.task.messages.append(user_entry)
        self._save_state(force=True)

        # 把 task_id 推给前端。前端用它作为 currentChatId，后续消息带着同一个 task_id 回来，
        # run() 会从磁盘加载历史 messages，多轮对话不再每轮都是全新 Agent。
        yield {
            "type": "task_start",
            "task_id": self.task.id,
            "title": self.task.title,
            "status": self.task.status,
        }

        # 获取 LLM 客户端
        llm = registry.get_resilient_client("code_generation")
        if not llm:
            hint = "没有可用的模型，请在设置中配置 API Key"
            self._append_failure_message(hint)
            self.task.status = "failed"
            self.task.current_step = "失败"
            self._finish_trace("failed")
            self._save_state(force=True)
            yield {"type": "error", "message": hint}
            return

        # 重试事件队列
        retry_queue = asyncio.Queue()
        async def _on_retry(attempt, max_attempts, delay_s, reason):
            await retry_queue.put({"type": "retrying", "attempt": attempt, "max": max_attempts, "delay": delay_s, "reason": reason})
        llm.on_retry = _on_retry

        # 模型路由透明化：让前端/运行详情知道这次实际用哪个模型、降级链和原因（不含密钥）
        try:
            route = registry.describe_route("code_generation", llm)
            if self._trace:
                self._trace.mark("model_route", json.dumps(route, ensure_ascii=False), limit=2000)
            yield {"type": "model_route", "task_id": self.task.id, "route": route}
        except Exception as e:
            logger.debug(f"记录模型路由失败: {e}")

        def _trace_model_call(ok: bool, started: float, error: str = "", retry: int = 0, usage=None):
            try:
                if not self._trace:
                    return
                provider = llm.active_provider_name() if hasattr(llm, "active_provider_name") else ""
                model = llm.active_model_name() if hasattr(llm, "active_model_name") else self._detect_model_name()
                fallback = bool(getattr(llm, "fallback_used", False))
                self._trace.record_model(stream_round, provider, model, time.time() - started,
                                         ok=ok, error=error, usage=usage or {},
                                         fallback=fallback, retry=retry)
            except Exception as e:
                logger.debug(f"记录模型调用失败: {e}")

        tools = self._get_available_tools()
        # 如果没开联网搜索，去掉web_search工具
        if not web_search_enabled:
            tools = [t for t in tools if t.get("function", {}).get("name") != "web_search"]

        # 动态 max_iterations：短小的纯问答少给几轮，其余交给 harness 配置
        user_msg = (user_message or "").strip()
        simple_prefixes = ("你好", "hi", "hello", "谢谢", "在吗", "你是谁", "介绍一下你自己")
        is_simple = (
            len(user_msg) <= 20
            and not any(k in user_msg for k in ("文件", "代码", "目录", "安装", "运行", "修复", "改成", "删除", "创建"))
            and (user_msg.lower().startswith(simple_prefixes) or user_msg.endswith(("？", "?")) and len(user_msg) <= 15)
        )
        max_iters = 6 if is_simple else self.harness.max_iterations
        logger.info(f"max_iterations={max_iters} (simple={is_simple})")

        # 任务总超时保护：优先用配置里的 task_timeout
        task_start_time = time.time()
        task_timeout_seconds = min(int(getattr(settings, "task_timeout", 3600) or 3600), 14400)

        # 记录工具调用历史，防止重复调用同一工具死循环
        tool_call_history = []

        # ReAct 循环
        # stream_round：这是第几"段"回答。手机走 relay，弱网/切后台会丢流式帧，
        # 前端靠这个编号判断"这段文字该接在上一条后面，还是该另起一条"，
        # 并用每帧都带的 full_text 自愈——没有编号就只能猜，猜错就把两段答案粘一起。
        stream_round = 0
        base_max_iters = int(max_iters)
        wrap_up_used = False
        for iteration in itertools.count(1):
            if iteration > max_iters:
                ver_ext = self.task.verification if isinstance(getattr(self.task, "verification", None), dict) else {}
                ext_n = int(ver_ext.get("budget_extensions", 0) or 0)
                recent_tool_turns = sum(
                    1 for mm in self.task.messages[-14:]
                    if mm.get("role") == "assistant" and mm.get("tool_calls")
                )
                can_extend = (
                    not wrap_up_used and ext_n < 2 and recent_tool_turns >= 1 and base_max_iters > 6
                    and not (task_timeout_seconds > 0 and (time.time() - task_start_time) >= task_timeout_seconds)
                )
                if can_extend:
                    max_iters += 24
                    ver_ext["budget_extensions"] = ext_n + 1
                    self.task.verification = ver_ext
                    self._save_state(force=True)
                    yield {"type": "status", "message": f"任务仍在推进中，已自动追加 24 步预算（第 {ext_n + 1}/2 次），无需手动发「继续」"}
                else:
                    # 步数预算耗尽时，不直接掐断工具去写总结：给一次最多 8 步的「收尾交付小回合」，
                    # 让模型把磁盘上已有的产物做完验证、打包并用 send_file_to_user 发出去。
                    can_wrap = (
                        not wrap_up_used and base_max_iters > 6
                        and not (task_timeout_seconds > 0 and (time.time() - task_start_time) >= task_timeout_seconds)
                    )
                    if can_wrap:
                        wrap_up_used = True
                        max_iters += 8
                        self.task.messages.append({
                            "role": "user",
                            "content": (
                                "（系统）主执行步数预算已用完，现在进入收尾交付阶段（仅剩最多 8 步，之后将强制总结）。\n"
                                "禁止开发新功能或大规模重写代码。请立即基于工作目录里已经存在的文件做收尾：\n"
                                "1) 先 list_dir 看已有产物；若已有 HTML 但还没用标准工具打出可安装 APK，直接调 `build_web_apk` 一键打包（不要手写编译脚本）；\n"
                                "2) 用 `web_smoke_check` / `apk_verify(apk_path=...)` 或项目测试做最小必要验证（已做过的验证不要重复刷）；\n"
                                "3) 必须调用 `send_file_to_user` 把用户要求的最终交付文件（如 APK 和 HTML）逐个真实发出去；\n"
                                "4) 调 `final_answer` 结束，汇报里只写做过的事和真实存在的文件，未完成项如实说明。"
                            ),
                        })
                        yield {"type": "status", "message": "主预算已用完，正在做收尾交付（验证并发送已有产物）…"}
                    else:
                        break
            in_wrap_up = bool(wrap_up_used and iteration > max_iters - 8)
            turn_tools = _wrap_up_tools_filter(tools, in_wrap_up)
            stream_round += 1
            leaked_call = False
            # 上一轮的“已验证待发答案”不能跨轮保留：如果上一轮被后续闸门打回继续改，
            # 下一轮模型只调工具就会把旧答案当最终回复发出去并提前结束任务。
            self._pending_final = None
            self._pending_edit_summary = None
            # 任务总超时检查
            elapsed = time.time() - task_start_time
            if elapsed > task_timeout_seconds:
                logger.warning(f"任务总超时 ({elapsed:.0f}s > {task_timeout_seconds}s)，暂停并保留进度")
                yield {"type": "status", "message": f"本次执行已达 {elapsed:.0f} 秒时限，正在汇总当前进展并暂停（未全部完成，可发「继续」接着做）…"}
                self.task.messages.append({
                    "role": "system",
                    "content": "任务执行时间已到，但任务未必已全部完成。请立即用中文如实汇报：已完成什么、产出了哪些文件、哪些还没做完、下一步怎么做；不要声称已全部完成，也不要再调用工具。"
                })
                try:
                    resp = await llm.chat_with_tools(
                        self._normalize_messages(self.task.messages), tools=None, temperature=self.harness.temperature)
                    final_content = resp.get("content") or ""
                    if final_content:
                        self.task.messages.append({"role": "assistant", "content": final_content})
                        stream_round += 1
                        yield {"type": "message_chunk", "round": stream_round, "content": final_content, "full_text": final_content}
                except Exception:
                    pass
                timeout_note = "\n\n⏸ **任务因达到执行时限暂停（尚未确认全部完成）**。回复「继续」即可接着往下做，已完成进度与验收清单已保留。"
                self.task.messages.append({"role": "assistant", "content": timeout_note})
                stream_round += 1
                yield {"type": "message_chunk", "round": stream_round, "content": timeout_note, "full_text": timeout_note}
                self.task.status = "completed"
                self.task.progress = min(95, int(self.task.progress or 50))
                self.task.current_step = "未完成（执行时限暂停，可发「继续」接着做）"
                self._save_state(force=True)
                yield {"type": "task_update", "task_id": self.task.id, "progress": self.task.progress, "current_step": self.task.current_step, "status": "completed"}
                return

            self.task.current_step = f"思考中 (第 {iteration+1} 步)"
            self.task.progress = min(90, int((iteration / max_iters) * 100))
            self._emit_event("task_update", {
                "progress": self.task.progress,
                "current_step": self.task.current_step,
            })
            yield {"type": "task_update", "task_id": self.task.id,
                   "progress": self.task.progress, "current_step": self.task.current_step,
                   "status": self.task.status}

            # 每3轮重复关键规则（防止模型忘记）
            if iteration > 0 and iteration % 3 == 0:
                self.task.messages.append({"role": "system",
                    "content": (
                        "提醒：1) 全部交付物完成并验证后再调 final_answer 结束 "
                        "2) 不要只给分析或建议就收工，没改完就继续动手 "
                        "3) 小改动直接改，别通读无关代码 4) 全程用简体中文回复"
                    )})

            self._repair_orphan_tool_calls()
            self._repair_orphan_tool_calls()
            llm_messages = await self._maybe_compact(48000, 16, llm)

            # 已知不吃图的模型：直接把图片换成 OCR 文字，别拿 400 换答案
            model_id = self._detect_model_name()
            if settings.ocr_fallback and (model_id or "") in _NO_VISION_MODELS:
                n_img = await self._images_to_text(llm_messages)
                if n_img:
                    yield {"type": "status",
                           "message": "当前模型不支持看图，已改用本地 OCR 读取截图里的文字"}

            # 调用模型 —— 重试只在这一层做（OpenAICompatClient 只在密钥池内换 key，
            # ResilientChatClient 只在主备 provider 之间切一次，都不再内部重试，
            # 避免以前 3×3×6 层叠放大成十几次空打）。
            #   · 网络抖动/超时：最多 3 次短退避（1s→2s→4s）
            #   · 429 限流：服务端给了恢复时间且等待 ≤45s 才等；否则不空发请求，直接保存进度并告知何时可「继续」
            #   · 401/403 Key 无效：不重试，立即提示改 Key
            content = ""
            tool_calls = []
            model_retry_count = 0
            max_model_retries = 3
            rate_retry_count = 0
            max_rate_retries = 2          # 429 仅在等待很短（≤45s）时才等，最多 2 次
            RATE_MAX_WAIT = 45.0
            ocr_tried = False

            while model_retry_count < max_model_retries:
                attempt_started = time.time()
                try:
                    if hasattr(llm, 'chat_with_tools_stream'):
                        import asyncio as _aio
                        queue: _aio.Queue = _aio.Queue()
                        reasoning_queue: _aio.Queue = _aio.Queue()
                        done_flag = _aio.Event()
                        def _on_token(tok): queue.put_nowait(tok)
                        def _on_reasoning(tok): reasoning_queue.put_nowait(tok)
                        async def _call():
                            try:
                                resp = await llm.chat_with_tools_stream(
                                    llm_messages, tools=turn_tools if turn_tools else None,
                                    temperature=self.harness.temperature,
                                    thinking_mode=deep_thinking, on_token=_on_token, on_reasoning=_on_reasoning)
                                return resp
                            finally:
                                done_flag.set()
                        call_task = _aio.create_task(_call())
                        accumulated = ""
                        # 合帧：以前每个 token 都是一条 WS 消息（一段 2000 字回答 = 2000 帧，
                        # 手机弱网直接卡死，重连补发队列还会把碎片全部重放）。
                        # 现在按「时间 50ms 或 48 字符」成批发出，帧数降到 1/15 左右。
                        text_buf: list[str] = []
                        think_buf: list[str] = []
                        # 模型有时不走 tool_calls 字段，而是把 <tool_call> 原文当正文吐出来。
                        # 这种标记不该出现在聊天里（解析器会自己处理），所以流出时从这里掐掉。
                        visible = ""
                        suppress_stream = False
                        held = ""  # 可能是标记前半个字的尾巴，先压着不发给前端
                        last_text_flush = time.time()
                        last_think_flush = time.time()
                        TEXT_INTERVAL, TEXT_CHARS = 0.05, 48
                        THINK_INTERVAL, THINK_CHARS = 0.10, 160

                        def _take(buf: list[str]) -> str:
                            if not buf:
                                return ""
                            s = "".join(buf)
                            buf.clear()
                            return s

                        while True:
                            # 优先消费思考
                            try:
                                while True:
                                    r = reasoning_queue.get_nowait()
                                    if r is None: break
                                    think_buf.append(r)
                            except _aio.QueueEmpty:
                                pass
                            try:
                                while True:
                                    t = queue.get_nowait()
                                    if t is None: break
                                    text_buf.append(t)
                                    accumulated += t
                            except _aio.QueueEmpty:
                                pass

                            finished = done_flag.is_set() and queue.empty() and reasoning_queue.empty()
                            now = time.time()

                            if think_buf and (finished or now - last_think_flush >= THINK_INTERVAL
                                              or sum(len(x) for x in think_buf) >= THINK_CHARS):
                                chunk = _take(think_buf)
                                last_think_flush = now
                                yield {"type": "thinking_chunk", "content": chunk}

                            if text_buf and (finished or now - last_text_flush >= TEXT_INTERVAL
                                             or sum(len(x) for x in text_buf) >= TEXT_CHARS):
                                chunk = _take(text_buf)
                                last_text_flush = now
                                if not suppress_stream:
                                    chunk = held + chunk
                                    held = ""
                                    cut = [i for i in (chunk.find("<tool_call"), chunk.find("<function="))
                                           if i != -1]
                                    if cut:
                                        suppress_stream = True
                                        chunk = chunk[:min(cut)]
                                    else:
                                        # 标记是逐 token 流出来的，尾巴可能是 "<tool_ca"，
                                        # 先扣住 12 个字符，下一批拼上再判断，避免漏个 "<" 到屏幕上。
                                        keep = min(len(chunk), 12)
                                        held, chunk = chunk[-keep:], chunk[:-keep]
                                    visible += chunk
                                    if chunk:
                                        yield {"type": "message_chunk", "round": stream_round, "content": chunk,
                                               "full_text": visible}
                                if finished and held and not suppress_stream:
                                    visible += held
                                    yield {"type": "message_chunk", "round": stream_round, "content": held, "full_text": visible}
                                    held = ""

                            if finished:
                                break
                            await _aio.sleep(0.02)
                        response = await call_task
                        raw_content = response.get("content") or ""
                        content = _strip_tool_markup(raw_content)
                        tool_calls = response.get("tool_calls", [])
                        self._last_finish_reason = response.get("finish_reason", "")
                        leaked_call = bool(_re.search(r"<function=|<tool_call", raw_content)) and not tool_calls
                    else:
                        response = await llm.chat_with_tools(
                            llm_messages, tools=turn_tools if turn_tools else None,
                            temperature=self.harness.temperature, thinking_mode=deep_thinking)
                        content = _strip_tool_markup(response.get("content") or "")
                        tool_calls = response.get("tool_calls", [])
                        self._last_finish_reason = response.get("finish_reason", "")
                        leaked_call = bool(_re.search(r"<function=|<tool_call", response.get("content") or "")) and not tool_calls
                        if content:
                            yield {"type": "message_chunk", "round": stream_round, "content": content + "\n\n", "full_text": content + "\n\n"}
                    _trace_model_call(True, attempt_started, retry=model_retry_count,
                                      usage=(response.get("usage") if isinstance(response, dict) else None))
                    break  # 成功，跳出重试循环
                except Exception as e:
                    err_l = str(e).lower()
                    from backend.llm.errors import classify_llm_error, format_resume_time
                    einfo = classify_llm_error(e)
                    is_rate_limit = bool(einfo.get("rate_limit"))
                    is_auth_error = bool(einfo.get("auth")) and not is_rate_limit

                    # ---------------------------------------------------------- 鉴权失败
                    if is_auth_error:
                        logger.warning(f"模型鉴权失败（Key 无效/无权限），不重试: {e}")
                        _trace_model_call(False, attempt_started, error=str(e), retry=0)
                        hint = "API Key 无效（401/403），请在「设置 → 模型配置」里检查 Key 是否正确。任务进度已保存，改好后回复「继续」即可从断点接着做。"
                        self._append_failure_message(hint)
                        self.task.status = "failed"
                        self.task.current_step = "失败（API Key 无效）"
                        self._finish_trace("auth_failed")
                        self._save_state(force=True)
                        yield {"type": "error", "message": hint}
                        return

                    # ---------------------------------------------------------- 429 限流
                    if is_rate_limit:
                        wait_need = einfo.get("retry_after")
                        resume_at = einfo.get("resume_at")
                        if wait_need is None:
                            # 服务端没给恢复时间：只做很短的退避
                            wait_need = 5.0 * (2 ** rate_retry_count)
                        wait_need = float(wait_need)
                        if wait_need <= RATE_MAX_WAIT and rate_retry_count < max_rate_retries:
                            rate_retry_count += 1
                            wait_s = max(1.0, min(wait_need + 1.0, 60.0))
                            logger.warning(f"模型接口限流，等待 {wait_s:.0f}s 后重试（第 {rate_retry_count}/{max_rate_retries} 次）: {e}")
                            _trace_model_call(False, attempt_started, error=str(e), retry=rate_retry_count)
                            yield {"type": "status",
                                   "message": f"接口限流（429），按服务端提示等待 {wait_s:.0f} 秒后重试（{rate_retry_count}/{max_rate_retries}）…"}
                            await asyncio.sleep(wait_s)
                            continue
                        # 要等太久或短暂重试已用尽：不空发请求，保存进度并告知恢复时间
                        logger.warning(f"模型接口限流，需等待 {wait_need:.0f}s（超过 {RATE_MAX_WAIT:.0f}s），暂停任务: {e}")
                        _trace_model_call(False, attempt_started, error=str(e), retry=rate_retry_count)
                        self._save_state(force=True)
                        when = format_resume_time(resume_at) if resume_at else ""
                        if when:
                            hint = (f"模型接口限流（429）：服务端提示约 {when} 恢复额度。任务进度已保存，"
                                    f"没有继续空发请求；到 {when} 后回复「继续」即可从断点接着做。")
                        else:
                            hint = "模型接口限流（429）：服务端暂时拒绝请求且未给出恢复时间。任务进度已保存，请过几分钟回复「继续」从断点接着做。"
                        self._append_failure_message(hint)
                        self.task.status = "failed"
                        self.task.current_step = f"限流暂停（约 {when} 后可继续）" if when else "限流暂停（稍后回复「继续」）"
                        self._finish_trace("rate_limited")
                        self._save_state(force=True)
                        yield {"type": "error", "message": hint}
                        return

                    # ---------------------------------------------------- 网络抖动/超时等
                    model_retry_count += 1
                    logger.warning(f"模型调用失败 (第 {model_retry_count}/{max_model_retries} 次): {e}")
                    _trace_model_call(False, attempt_started, error=str(e), retry=model_retry_count)

                    # 图片不被支持：换成本地 OCR 文字再试一次（不算重试次数）
                    if (not ocr_tried and settings.ocr_fallback and model_id
                            and any(k in err_l for k in ("image", "vision", "multimodal"))):
                        ocr_tried = True
                        _NO_VISION_MODELS.add(model_id)
                        n_img = await self._images_to_text(llm_messages)
                        if n_img:
                            model_retry_count -= 1
                            yield {"type": "status",
                                   "message": "这个模型不支持看图，已用本地 OCR 把截图读成文字，重试中…"}
                            continue

                    if model_retry_count < max_model_retries:
                        # 指数退避：1s → 2s → 4s
                        backoff = min(2 ** (model_retry_count - 1), 30)
                        yield {"type": "status", "message": f"连接中断，{backoff}秒后重试 ({model_retry_count}/{max_model_retries})..."}
                        await asyncio.sleep(backoff)
                    else:
                        # 所有重试都失败了
                        err = err_l
                        if "image" in err or "vision" in err or "multimodal" in err:
                            hint = "当前模型不支持图片输入，请到「设置 → 模型配置」换一个支持视觉的模型再发图"
                        elif "timeout" in err or "timed out" in err:
                            hint = "模型响应超时，网络可能不稳定，请稍后重试"
                        else:
                            hint = f"模型调用失败，已重试 {max_model_retries} 次: {str(e)[:150]}"
                        self._append_failure_message(hint)
                        self.task.status = "failed"
                        self.task.current_step = "失败"
                        self._finish_trace("failed")
                        self._save_state(force=True)
                        yield {"type": "error", "message": hint}
                        return

            # 如果没有工具调用，追加到上一条assistant消息（避免历史记录碎片化）
            if not tool_calls and content:
                last = self.task.messages[-1] if self.task.messages else None
                if last and last.get("role") == "assistant" and not last.get("tool_calls") and last.get("content"):
                    last["content"] = (last["content"] or "") + content
                else:
                    self.task.messages.append({"role": "assistant", "content": content})
                self._emit_event("assistant_message", {"content": content})

            # 只说不做：模型回了一句「我来找一下…」却没调任何工具，就准备收工。
            # 这不是完成任务，是空转。给它一次机会把话变成动作，再空转才放它走。
            if not tool_calls and content and not getattr(self, "_nudged", False):
                if _looks_like_followup(content) and not any(
                    m.get("tool_calls") for m in self.task.messages
                ):
                    self._nudged = True
                    self.task.messages.append({
                        "role": "user",
                        "content": "（系统）你上一句说要动手，但一个工具都没调用。现在就调用工具继续做，不要只说不做。",
                    })
                    yield {"type": "status", "message": "它只说不做，推它一把继续干活…"}
                    continue

            # 把工具调用写成了正文、参数名还不对，解析器没认出来：不当结束，让它重来一次
            if leaked_call and not getattr(self, "_leak_nudged", False):
                self._leak_nudged = True
                self.task.messages.append({
                    "role": "system",
                    "content": "你刚才把工具调用写进了正文，格式不对，解析器没认出来。"
                               "请改用 final_answer 工具提交结论，参数名是 answer（不是 text）。",
                })
                yield {"type": "status", "message": "刚才的收尾格式不对，让它按工具格式重发…"}
                continue

            # 模型没调工具、直接用一段正文收尾，也必须过和 final_answer 一样的闸门：
# 用户要求改/写代码，却只读文件或跑命令、一个文件都没改时，不能当任务完成。
            if (not tool_calls and self._edited_files == 0
                    and not getattr(self, "_edit_expected_nudged", False)
                    and _task_requires_edit(_user_prompt_text(self.task))):
                self._edit_expected_nudged = True
                self.task.messages.append({
                    "role": "user",
                    "content": "（系统）用户要求修改/实现代码，但你到现在只查看了文件或跑了命令，"
                               "还没有改动任何文件。不要只交分析或建议：请继续定位并实际修改、验证。"
                               "如果确实不需要改，用一句话说明理由后再结束。",
                })
                yield {"type": "status", "message": "还没改代码就要收尾，先让它动手修…"}
                continue

            if not tool_calls and not getattr(self, "_deliverables_nudged", False):
                missing_files = _missing_deliverables(self.project_path, _user_prompt_text(self.task))
                if missing_files:
                    self._deliverables_nudged = True
                    self.task.messages.append({
                        "role": "user",
                        "content": f"（系统）用户点名的交付文件还缺：{', '.join(missing_files)}。"
                                   "请先补齐；如果其中某项只是参考、不需要创建，"
                                   "请在最终回复里明确说明后再结束。",
                    })
                    yield {"type": "status", "message": "还缺交付文件，先让它补齐…"}
                    continue

            # 纯文字收尾（没调 final_answer）也必须过“改完自动验证”闸门，
            # 否则模型改完代码直接吐一段正文就能绕过检查收工。
            if not tool_calls:
                try:
                    from backend.agent.discipline import current_guard
                    plain_guard = current_guard()
                except Exception:
                    plain_guard = None
                if plain_guard is not None and plain_guard.needs_verify():
                    from backend.tools.checks import run_checks as _run_checks_tool
                    yield {"type": "status", "message": "改过代码但还没验证，先自动跑一遍检查…"}
                    check_text = await _run_checks_tool(target="auto", project_path=self.project_path)
                    no_check = "没找到可运行的检查" in check_text
                    passed = no_check or "检查全部通过" in check_text
                    plain_guard.note_verified(passed, check_text[:400])
                    yield {"type": "tool_result", "tool": "run_checks", "result": check_text,
                           "call_id": "auto_verify", "elapsed": 0, "denied": False}
                    if not passed:
                        self.task.messages.append({
                            "role": "user",
                            "content": "（系统）系统自动跑的检查没过，不能收尾。\n\n" + check_text +
                                       "\n\n只改报错指向的地方（edit_file 定点改），不要整文件重写；"
                                       "改完再跑一次 run_checks。修不动就如实说明卡在哪。",
                        })
                        yield {"type": "status", "message": "自动检查没过，先让它修…"}
                        continue
                    if no_check:
                        self.task.messages.append({
                            "role": "user",
                            "content": "（系统）系统自动检查：这个项目里没有可识别的检查目标，不能替你验证。\n\n"
                                       "请把「怎么验证的、输出是什么」补进回复，然后结束。",
                        })
                        yield {"type": "status", "message": "没有可运行的检查，让它说明验证方式…"}
                        continue

            if not tool_calls:
                g_ok, g_push, g_app, g_events = await self._run_delivery_gates(_user_prompt_text(self.task), content or "")
                for ge in g_events:
                    yield ge
                if not g_ok:
                    self.task.messages.append({"role": "user", "content": g_push})
                    yield {"type": "status", "message": "交付前验收未通过，继续修复中…"}
                    continue
                if g_app and (content or "").strip():
                    self.task.messages.append({"role": "assistant", "content": g_app.strip()})
                    yield {"type": "message_chunk", "round": stream_round + 1, "content": g_app, "full_text": g_app}

            # 交付了 HTML 网页/小游戏：收尾前自动用无头浏览器双击打开验证，别把空白页交给用户
            if (not tool_calls and not getattr(self, "_web_smoke_ok", False)
                    and getattr(self, "_web_smoke_tries", 0) < 2
                    and _task_html_targets(self.project_path, _user_prompt_text(self.task))):
                self._web_smoke_tries = getattr(self, "_web_smoke_tries", 0) + 1
                smoke_ok, smoke_text = await _auto_web_smoke(self.project_path, _user_prompt_text(self.task))
                yield {"type": "tool_result", "tool": "web_smoke_check", "result": smoke_text,
                       "call_id": "auto_web_smoke", "elapsed": 0, "denied": False}
                if smoke_ok:
                    self._web_smoke_ok = True
                else:
                    self.task.messages.append({
                        "role": "user",
                        "content": _smoke_retry_message(smoke_text),
                    })
                    yield {"type": "status", "message": (
                        "网页细节还有提醒，先让它修…"
                        if "网页冒烟检查通过" in smoke_text and "细节提醒" in smoke_text
                        else "网页冒烟检查没过，先让它修…"
                    )}
                    continue

            # 如果没有工具调用，任务结束
            if not tool_calls:
                self.task.status = "completed"
                self.task.progress = 100
                self.task.current_step = "完成"
                self._emit_event("task_end", {"status": "completed"})
                await self._auto_commit()
                await self._auto_extract_memory()
                self._finish_trace("completed")
                self._save_state(force=True)
                yield {"type": "task_update", "task_id": self.task.id, "progress": 100, "current_step": "完成", "status": "completed"}
                return

            # 执行工具调用（LoopGuard已在_run_one内拦截重复调用）

            self.task.messages.append({
                "role": "assistant",
                "content": content if content else None,
                "tool_calls": tool_calls,
            })

            # 如果模型没说话但要调用工具，自动补一句中文说明（不靠模型自觉）
            if not content.strip() and tool_calls:
                tool_desc_map = {
                    "read_file": "读取文件",
                    "write_file": "写入文件",
                    "edit_file": "编辑文件",
                    "batch_edit": "批量编辑文件",
                    "list_dir": "查看目录结构",
                    "search_files": "搜索文件",
                    "glob_files": "查找文件",
                    "run_shell": "执行命令",
                    "git_status": "查看 git 状态",
                    "git_diff": "查看 git 改动",
                    "find_symbol": "查找代码符号",
                    "web_search": "联网搜索",
        "search_references": "参考寻源",
                    "get_weather": "查询天气",
                    "send_file_to_user": "把文件发给你",
                    "final_answer": "给出结论",
                    "save_note": "记下要点",
                    "update_task_plan": "更新任务清单",
                }

                def _shell_hint(cmd: str) -> str:
                    """从 shell 命令提取简短意图"""
                    c = cmd.strip()
                    if c.startswith("ls ") or c == "ls":
                        return "列出目录内容"
                    if c.startswith("cat ") or c.startswith("type "):
                        return f"查看文件 {c.split()[-1][:40]}"
                    if c.startswith("grep ") or c.startswith("findstr "):
                        return "搜索文件内容"
                    if c.startswith("cd "):
                        return "切换目录"
                    if c.startswith("python ") or c.startswith("python3 "):
                        return "运行 Python 脚本"
                    if c.startswith("git "):
                        return f"git {c.split()[1] if len(c.split())>1 else ''}".strip()
                    return c[:50]

                # 遍历所有工具，生成简短描述列表
                descs = []
                for tc in tool_calls:
                    tn = tc.get("function", {}).get("name", "")
                    ta_str = tc.get("function", {}).get("arguments", "{}")
                    try:
                        ta = json.loads(ta_str)
                    except Exception:
                        ta = {}

                    # ask_user 自己会推选项卡片，不需要再配一句“我来向你确认一下”
                    if tn == "ask_user":
                        continue
                    base = tool_desc_map.get(tn, tn)
                    if tn == "run_shell":
                        cmd = ta.get("command", "")
                        if cmd:
                            base += f"({_shell_hint(cmd)})"
                    elif tn in ("read_file", "write_file", "edit_file"):
                        p = ta.get("path", "")
                        if not p and tn == "read_file":
                            _ps = ta.get("paths")
                            if isinstance(_ps, list) and _ps:
                                p = str(_ps[0])
                                if len(_ps) > 1:
                                    base += f" 等 {len(_ps)} 个文件"
                            elif isinstance(_ps, str) and _ps.strip():
                                p = _ps.split(",")[0].strip()
                        if p:
                            base += f": {p.split('/')[-1].split(chr(92))[-1][:40]}"
                    elif tn == "batch_edit":
                        es = ta.get("edits") if isinstance(ta.get("edits"), list) else []
                        paths = [str(e.get("path", "")) for e in es if isinstance(e, dict) and e.get("path")]
                        if paths:
                            base += f": {len(paths)} 处（{'、'.join(dict.fromkeys(paths))[:80]}）"
                    elif tn in ("search_files", "glob_files"):
                        p = ta.get("pattern", ta.get("query", ""))
                        if p:
                            base += f": {str(p)[:40]}"
                    descs.append(base)

                auto_text = ""
                if descs:
                    if len(descs) == 1:
                        auto_text = f"我来{descs[0]}。\n\n"
                    else:
                        items = "；".join(descs)
                        auto_text = f"我来同时处理 {len(descs)} 件事：{items}。\n\n"

                # 检查上一条 assistant 消息是否已经说了同样的内容，避免重复
                prev = self.task.messages[-1] if self.task.messages else None
                if prev and prev.get("role") == "assistant" and prev.get("content") == auto_text:
                    auto_text = ""  # 重复了，不发

                if auto_text:
                    content = auto_text
                    self.task.messages[-1]["content"] = auto_text
                    yield {"type": "message_chunk", "round": stream_round, "content": auto_text, "full_text": auto_text}

            # 先发送所有 tool_call 事件
            parsed_calls = []
            malformed = []  # 解析失败的调用
            for tc in tool_calls:
                tn = tc.get("function", {}).get("name", "")
                ta_str = tc.get("function", {}).get("arguments", "{}")
                try:
                    ta = json.loads(ta_str)
                except json.JSONDecodeError:
                    malformed.append((tn, ta_str))
                    ta = {}
                cid = tc.get("id") or f"tool_{len(self.task.messages)}_{tn}"
                parsed_calls.append({"name": tn, "args": ta, "call_id": cid, "tool_call_id": cid})
                self.task.current_step = f"执行工具: {tn}"
                # 提取文件路径（用于前端渲染文件卡片）
                file_path = ""
                if tn in ("write_file", "edit_file", "read_file"):
                    file_path = ta.get("path", "")
                    if not file_path and tn == "read_file":
                        _ps = ta.get("paths")
                        if isinstance(_ps, list) and _ps:
                            file_path = str(_ps[0])
                        elif isinstance(_ps, str) and _ps.strip():
                            file_path = _ps.split(",")[0].strip()
                elif tn == "batch_edit":
                    _be = ta.get("edits") if isinstance(ta.get("edits"), list) else []
                    file_path = (_be[0].get("path", "") if _be and isinstance(_be[0], dict) else "")
                # ask_user 用独立的选项卡片展示，不推普通工具卡片，避免界面重复
                if tn != "ask_user":
                    yield {"type": "tool_call", "tool": tn, "args": ta, "call_id": cid, "file_path": file_path}

            # 输出自纠错：参数JSON解析失败，把错误喂回去让模型重试
            if malformed:
                raw_map = {tn: raw for tn, raw in malformed}
                finish_info = response.get("finish_reason", "") if isinstance(locals().get("response"), dict) else ""
                len_hint = ("；检测到 finish_reason=length，参数是被输出长度上限截断的" if finish_info == "length" else "")
                for pc in parsed_calls:
                    if pc["name"] in raw_map:
                        raw = raw_map[pc["name"]]
                        msg_txt = (
                            f"本次 {pc['name']} 工具参数 JSON 解析失败，未执行{len_hint}。原始开头：{raw[:120]}\n"
                            "请重新发起合法 JSON 调用。若是因为写入 HTML 等文件内容过长导致截断，必须分段写入："
                            "先用 write_file 写前半部分骨架并以 <!--NEXT--> 注释占位，再多次用 edit_file 把 <!--NEXT--> 替换为「下一批代码 + <!--NEXT-->」，"
                            "每批新增内容控制在 8000 字符以内，最后一批去掉 <!--NEXT-->。不要一次性写入超大 content。"
                        )
                        self.task.messages.append({
                            "role": "tool", "tool_call_id": pc["call_id"], "content": msg_txt, "ok": False,
                        })
                        yield {"type": "tool_result", "tool": pc["name"], "result": msg_txt,
                               "call_id": pc["call_id"], "elapsed": 0, "denied": False, "ok": False}
                    else:
                        # 同一 assistant 里合法的兄弟调用也不执行，统一给占位 tool 回复保证配对干净
                        self.task.messages.append({
                            "role": "tool", "tool_call_id": pc["call_id"],
                            "content": "（同批次存在 JSON 格式错误的工具调用，本次未执行，请拆开后单独重新调用。）", "ok": False,
                        })
                continue

            # 并行执行所有工具 —— 校验/审批/熔断/超时/缓存都在 ToolExecutor 里
            outcomes = await self._executor().run_many(parsed_calls)
            results = [
                {"name": o.name, "args": o.args, "call_id": o.call_id, "tool_call_id": o.tool_call_id,
                 "result": o.result, "full_result": o.full_result, "elapsed": o.elapsed,
                 "denied": o.denied, "error_kind": o.error_kind}
                for o in outcomes
            ]

            # 改过文件后，之前拿到的网页冒烟“通过”就作废：得按最终文件重新验一次。
            # 同一批里既改文件又跑冒烟时也以“改过”为准，不信旧页面的结果。
            web_edited_now = any(
                o.name in ("edit_file", "write_file", "batch_edit")
                and (o.result or "").startswith(("已替换", "已写入"))
                for o in outcomes
            )
            if web_edited_now:
                self._web_smoke_ok = False
                self._web_smoke_tries = 0

            # 完成前强制验证：这次任务改过代码、却没跑过检查，不许直接 final_answer。
            # 这是「下限」的最后一道闸——很多翻车都是「改完就汇报完成」。
            try:
                from backend.agent.discipline import current_guard
                guard = current_guard()
            except Exception:
                guard = None
            if guard is not None:
                # 模型自己跑过 run_checks 并通过，就算验证过了，别在 final_answer 时再跑一遍
                for r in outcomes:
                    if r.name == "run_checks" and "检查全部通过" in (r.result or ""):
                        guard.note_verified(True, r.result[:400])
                        break
                for r in outcomes:
                    if (r.name == "web_smoke_check" and not web_edited_now
                            and "网页冒烟检查通过" in (r.result or "")):
                        if guard is not None:
                            # 真浏览器冒烟已通过也算验证完成，避免 final_answer 时再跑一次
                            # 找不到检查目标的 run_checks 把答案拦回重写。
                            guard.note_verified(True, r.result[:400])
                        # 只有没有细节提醒才算真正可收尾；有提醒时不置 _web_smoke_ok，
                        # 让下面收尾前的自动冒烟把它推回继续打磨（最多拦 2 次，不会死循环）。
                        if _smoke_clean(r.result or ""):
                            self._web_smoke_ok = True
                        break

            gate_blocked = False
            # 改动记录改成结构化数据挂到最终回答上（前端渲染成可展开的小状态框），
            # 不再拼进回答正文，免得用户看到一段「（本次改动记录：…）」的怪文字。
            edit_summary = (
                guard.summary_data() if guard is not None
                else {"changed": False, "total_edits": 0, "changed_lines": 0, "files": [], "blocked": []}
            )
            if guard is not None and any(r["name"] == "final_answer" for r in results):
                if guard.needs_verify():
                    from backend.tools.checks import run_checks as _run_checks_tool
                    yield {"type": "status", "message": "改过代码但还没验证，先自动跑一遍检查…"}
                    check_text = await _run_checks_tool(target="auto", project_path=self.project_path)
                    # 「项目里没有可识别的检查」不等于「检查没过」：
                    # 卡在这里会逼模型反复重试，反而更容易乱改。这种情况下放行，但要求它说清验证方式。
                    no_check = "没找到可运行的检查" in check_text
                    passed = no_check or "检查全部通过" in check_text
                    guard.note_verified(passed, check_text[:400])
                    yield {"type": "tool_result", "tool": "run_checks", "result": check_text,
                           "call_id": "auto_verify", "elapsed": 0, "denied": False}
                    for r in results:
                        if r["name"] == "final_answer":
                            if no_check:
                                # 没有可用的检查：放行，但要它把验证方式写进结论
                                gate_blocked = True
                                r["result"] = (
                                    "系统自动检查：这个项目里没有可识别的检查目标，不能替你验证。\n\n"
                                    "请把「怎么验证的、输出是什么」补进结论，然后结束。"
                                )
                            elif passed:
                                # 检查通过直接收尾：以前这里返回「还不能结束」，导致模型再调一次
                                # final_answer，用户会看到两遍几乎一样的总结。
                                self._pending_final = (
                                    (r.get("result") or "").strip()
                                    + "\n\n---\n自动验证：改动后系统跑了一遍检查，全部通过。"
                                )
                                self._pending_edit_summary = edit_summary
                                r["result"] = "（已验证通过，任务结束）"
                            else:
                                gate_blocked = True
                                r["result"] = (
                                    "还不能结束：系统自动跑的检查没过。\n\n" + check_text
                                    + "\n\n只改报错指向的地方（edit_file 定点改），不要整文件重写；"
                                      "改完再跑一次 run_checks。修不动就如实说明卡在哪。"
                                )

            # 无进展检测：连续2轮结果相同就停
            result_sig = json.dumps([r["result"][:200] for r in results])
            self._last_results.append(result_sig)
            if len(self._last_results) >= 2 and self._last_results[-1] == self._last_results[-2]:
                # 被拦下的调用也必须回工具结果，否则前端的工具卡片会永远停在「运行中」，
                # 对话历史里还会留下没有响应的孤儿 tool_call。
                for res in results:
                    _skip_msg = "（连续两次调用结果相同，没有进展，这次调用已跳过）"
                    self.task.messages.append({
                        "role": "tool",
                        "tool_call_id": res["tool_call_id"],
                        "content": _skip_msg,
                        "ok": False,
                    })
                    if res["name"] != "ask_user":
                        yield {"type": "tool_result", "tool": res["name"], "result": _skip_msg,
                               "call_id": res["call_id"], "elapsed": 0, "denied": False, "ok": False}
                self.task.messages.append({"role": "system",
                    "content": (
                        "上一轮工具调用与再上一轮结果完全相同，重复的那次已跳过。"
                        "不要原样重试同一个调用；请换一种工具或参数，或基于已有结果继续完成用户要求的剩余步骤。"
                        "只有确认全部交付物都已完成时，才给最终回答。"
                    )})
                yield {"type": "status", "message": "检测到重复调用，已跳过这一次…"}
                continue

            # 重复调用已由 ToolExecutor 的 LoopGuard 拦截（同工具同参数第 3 次直接返回提示），
            # 这里不再重复判断，避免同一件事有两套逻辑互相打架。

            for res in results:
                if res["name"] not in ("final_answer", "save_note"):
                    self._work_tools += 1
                if res["name"] in ("edit_file", "write_file", "batch_edit"):
                    _r = res.get("result")
                    if not isinstance(_r, dict) or _r.get("ok", True):
                        self._edited_files += 1
                _outcome = tool_outcome(res["result"])
                _denied = bool(res.get("denied")) or bool(_outcome.get("refused"))
                _tool_entry = {
                    "role": "tool",
                    "tool_call_id": res["tool_call_id"],
                    "content": res["result"],
                    "ok": bool(_outcome.get("ok")) and not _denied,
                }
                if _denied:
                    _tool_entry["denied"] = True
                self.task.messages.append(_tool_entry)
                if res["name"] != "ask_user":
                    yield {"type": "tool_result", "tool": res["name"], "result": res["result"],
                           "call_id": res["call_id"], "elapsed": res["elapsed"],
                           "denied": res.get("denied", False),
                           **tool_outcome(res["result"])}

            # 每步落盘（checkpoint）：任务中途断网/断电/关电脑，重进能从这里续上
            self._save_state(force=True)

            # final_answer 本来就是终点：答案被接受就当场收尾，不再让模型多跑一轮。
            # 多跑一轮的副作用很实在：同一条结论会发两遍，模型有时还把 <tool_call> 原文当正文吐出来。
            final_res = next((r for r in results if r["name"] == "final_answer"), None)
            if final_res is not None and not gate_blocked:
                # 一个工具都没用过就要交卷：只有"这次确实要动手（改/跑/装…）"或者答案明显
                # 是敷衍的一句时才推它；纯问答/画图已经给出完整答案就直接收，别再重答一遍。
                _final_preview = (
                    getattr(self, "_pending_final", None)
                    or final_res.get("result") or ""
                ).strip()
                if (self._work_tools == 0 and not getattr(self, "_empty_final_nudged", False)
                        and (_task_requires_action(_user_prompt_text(self.task))
                             or len(_final_preview) < 60)):
                    self._empty_final_nudged = True
                    self.task.messages.append({
                        "role": "user",
                        "content": "（系统）你还没查看或改动任何东西就交卷了。"
                                   "如果这个任务要读代码、改代码，先调用工具动手；"
                                   "如果只是回答问题，就再调一次 final_answer 把答案说完整。",
                    })
                    yield {"type": "status", "message": "还没动手就要交卷，先让它干活…"}
                    continue
                # 要求改/写代码，却只读文件或跑命令、一个文件都没改就交卷：
                # 典型翻车是「跑完测试全绿 / 分析完原因」就把任务当完成，实际没动手修。
                if (self._edited_files == 0 and not getattr(self, "_edit_expected_nudged", False)
                        and _task_requires_edit(_user_prompt_text(self.task))):
                    self._edit_expected_nudged = True
                    self.task.messages.append({
                        "role": "user",
                        "content": "（系统）用户要求修改/实现代码，但你到现在只查看了文件或跑了命令，"
                                   "还没有改动任何文件。不要只交分析或建议：请继续定位并实际修改、验证。"
                                   "如果确实不需要改，用一句话说明理由后再结束。",
                    })
                    yield {"type": "status", "message": "还没改代码就要交卷，先让它动手修…"}
                    continue
                if not getattr(self, "_deliverables_nudged", False):
                    missing_files = _missing_deliverables(self.project_path, _user_prompt_text(self.task))
                    if missing_files:
                        self._deliverables_nudged = True
                        self.task.messages.append({
                            "role": "user",
                            "content": f"（系统）用户点名的交付文件还缺：{', '.join(missing_files)}。"
                                       "请先补齐；如果其中某项只是参考、不需要创建，"
                                       "请在最终回复里明确说明后再结束。",
                        })
                        yield {"type": "status", "message": "还缺交付文件，先让它补齐…"}
                        continue
                if (not getattr(self, "_web_smoke_ok", False)
                        and getattr(self, "_web_smoke_tries", 0) < 2
                        and _task_html_targets(self.project_path, _user_prompt_text(self.task))):
                    self._web_smoke_tries = getattr(self, "_web_smoke_tries", 0) + 1
                    smoke_ok, smoke_text = await _auto_web_smoke(self.project_path, _user_prompt_text(self.task))
                    yield {"type": "tool_result", "tool": "web_smoke_check", "result": smoke_text,
                           "call_id": "auto_web_smoke", "elapsed": 0, "denied": False}
                    if smoke_ok:
                        self._web_smoke_ok = True
                    else:
                        self.task.messages.append({
                            "role": "user",
                            "content": _smoke_retry_message(smoke_text),
                        })
                        yield {"type": "status", "message": (
                            "网页细节还有提醒，先让它修…"
                            if "网页冒烟检查通过" in smoke_text and "细节提醒" in smoke_text
                            else "网页冒烟检查没过，先让它修…"
                        )}
                        continue
                # 改了文件但收尾只有一句「已验证通过」：用户看不到终端，这条等于没汇报。
                if (self._edited_files > 0 and not getattr(self, "_thin_final_nudged", False)
                        and _looks_thin_final(_final_preview)):
                    self._thin_final_nudged = True
                    self.task.messages.append({
                        "role": "user",
                        "content": "（系统）你改了文件，但收尾那句太省了，用户看不见终端。"
                                   "再调一次 final_answer，按「结论一句 → 改了哪个文件、哪几行 → "
                                   "怎么验证的（贴关键输出）」写清楚。",
                    })
                    yield {"type": "status", "message": "收尾太省，让它把改动和验证说清楚…"}
                    continue
                # 用户按 1/2/3 提了多条需求，收尾却只汇报最后改的一项：按编号逐条核对一次
                _missing_reqs = _checklist_missing(_final_preview, _user_prompt_text(self.task))
                if (_missing_reqs and self._edited_files > 0
                        and not getattr(self, "_checklist_nudged", False)):
                    self._checklist_nudged = True
                    _miss_text = "；".join(
                        f"第 {idx} 项「{body[:48]}{'…' if len(body) > 48 else ''}」"
                        for idx, body in _missing_reqs
                    )
                    self.task.messages.append({
                        "role": "user",
                        "content": "（系统）用户是按编号提的多条需求，但你的收尾没有覆盖："
                                   + _miss_text + "。不要只汇报最后改的一项。"
                                   "请再调一次 final_answer，按用户编号逐条对照写清「做了什么、改哪个文件、"
                                   "怎么验证的」；如果某项确实不适用或没改，也请明确写明理由。",
                    })
                    yield {"type": "status", "message": "收尾漏了编号需求，让它逐条补全…"}
                    continue
                # 结论里写「用户要求…」但用户根本没说过：这是编需求，比改错代码更坏
                _ft = _final_preview
                if not getattr(self, "_claim_nudged", False) and _claims_unasked_request(
                        _ft, _user_prompt_text(self.task)):
                    self._claim_nudged = True
                    self.task.messages.append({
                        "role": "user",
                        "content": "（系统）你在结论里说「用户要求」，但用户的消息里没有这句话。"
                                   "不要替我编需求：把你真正做的改动照实写，或者撤回没被要求的部分。",
                    })
                    yield {"type": "status", "message": "结论里有编造的需求，让它改回来…"}
                    continue
                # 没被要求却新加了函数/功能：先自检一次，别顺手扩需求
                guard = _current_guard_safe()
                if (guard is not None and guard.new_symbols
                        and not getattr(self, "_newfeature_nudged", False)
                        and not _asks_for_feature(_user_prompt_text(self.task))):
                    self._newfeature_nudged = True
                    self.task.messages.append({
                        "role": "user",
                        "content": "（系统）你新增了函数：" + "、".join(guard.new_symbols[:5])
                                   + "。用户这次没有要求加功能。核对一下：它在需求内吗？"
                                   "不在就撤回，只留修好问题所必需的那几行；在就把理由写进结论。",
                    })
                    yield {"type": "status", "message": "发现顺手加功能，让它确认需求范围…"}
                    continue
                g_ok, g_push, g_app, g_events = await self._run_delivery_gates(_user_prompt_text(self.task), _final_preview)
                for ge in g_events:
                    yield ge
                if not g_ok:
                    self.task.messages.append({"role": "user", "content": g_push})
                    yield {"type": "status", "message": "交付前验收/审查未通过，让它修完再交…"}
                    continue
                if g_app:
                    base_pending = getattr(self, "_pending_final", None) or final_res.get("result") or ""
                    self._pending_final = base_pending.rstrip() + g_app
                final_text = (
                    getattr(self, "_pending_final", None)
                    or final_res.get("result") or ""
                ).strip()
                self._pending_final = None
                self._pending_edit_summary = None
                if final_text:
                    self.task.messages.append({"role": "assistant", "content": final_text,
                                               "edit_summary": edit_summary})
                    self._emit_event("assistant_message", {"content": final_text, "edit_summary": edit_summary})
                    # 正式回答必须另起一轮：同一轮里模型刚流过的可能是「我来给出结论」这类旁白，
                    # 复用同一个 round 会让前端把旁白气泡直接替换掉，出现答案先闪在工具卡片上方
                    # 再消失/重排的错觉。
                    stream_round += 1
                    yield {"type": "message_chunk", "round": stream_round, "content": final_text,
                           "full_text": final_text, "edit_summary": edit_summary}
                self.task.status = "completed"
                self.task.progress = 100
                self.task.current_step = "完成"
                self._emit_event("task_end", {"status": "completed"})
                await self._auto_commit()
                await self._auto_extract_memory()
                self._finish_trace("completed")
                self._save_state(force=True)
                yield {"type": "task_update", "task_id": self.task.id, "progress": 100,
                       "current_step": "完成", "status": "completed"}
                return

            # 门禁已放行：把答案作为最终回复发出去，不再多跑一轮模型
            if getattr(self, "_pending_final", None):
                final_text = self._pending_final
                self._pending_final = None
                pending_summary = getattr(self, "_pending_edit_summary", None)
                self._pending_edit_summary = None
                if final_text:
                    self.task.messages.append({"role": "assistant", "content": final_text,
                                               **({"edit_summary": pending_summary} if pending_summary else {})})
                    self._emit_event("assistant_message", {"content": final_text,
                                                           **({"edit_summary": pending_summary} if pending_summary else {})})
                    stream_round += 1
                    yield {"type": "message_chunk", "round": stream_round, "content": final_text,
                           "full_text": final_text,
                           **({"edit_summary": pending_summary} if pending_summary else {})}
                self.task.status = "completed"
                self.task.progress = 100
                self.task.current_step = "完成"
                self._emit_event("task_end", {"status": "completed"})
                await self._auto_commit()
                await self._auto_extract_memory()
                self._finish_trace("completed")
                self._save_state(force=True)
                yield {"type": "task_update", "task_id": self.task.id, "progress": 100,
                       "current_step": "完成", "status": "completed"}
                return

        # 超过最大迭代 - 强制让模型给总结
        try:
            llm = registry.get_resilient_client("code_generation")
            # 临时拼一条"停止调查"提示传给 LLM，不存进对话历史（避免前端显示成用户气泡）
            disk_listing = []
            try:
                if self.project_path and Path(self.project_path).is_dir():
                    skip_dirs = {".git", "node_modules", "__pycache__", ".venv", "apk_build", "build", "dist"}
                    for p in sorted(Path(self.project_path).rglob("*")):
                        if len(disk_listing) >= 40:
                            break
                        try:
                            if any(part in skip_dirs for part in p.relative_to(Path(self.project_path)).parts[:-1]):
                                continue
                            if p.is_file():
                                disk_listing.append(f"{p.relative_to(Path(self.project_path)).as_posix()} ({p.stat().st_size}B)")
                        except Exception:
                            continue
            except Exception:
                pass
            listing_text = "、".join(disk_listing) if disk_listing else "（当前目录为空）"
            ver_fb = self.task.verification if isinstance(getattr(self.task, "verification", None), dict) else {}
            goal_fb = str(ver_fb.get("goal") or "").strip()
            if not goal_fb:
                for _m0 in self.task.messages:
                    if isinstance(_m0, dict) and _m0.get("role") == "user" and not str(_m0.get("content") or "").startswith("（系统）"):
                        goal_fb = str(_m0.get("content") or "")[:1000]
                        break
            actions_fb = _summarize_real_actions(self.task.messages)
            base_sys = self.task.messages[0] if (self.task.messages and self.task.messages[0].get("role") == "system") else {"role": "system", "content": "你是编程助手。"}
            temp_messages = [
                base_sys,
                {
                    "role": "user",
                    "content": (
                        "当前步数预算暂时用完，请作为编程助手给用户做一份阶段总结。\n"
                        "【用户原始需求】\n" + (goal_fb or "（未记录）") + "\n\n"
                        "【系统记录的真实执行情况（以此为准，禁止否认）】\n" + actions_fb + "\n\n"
                        "【工作目录磁盘上实际存在的文件】\n" + listing_text + "\n\n"
                        "要求：用中文如实汇报已完成什么、产出了哪些真实文件、哪些验证做过（只能写上面记录里真实做过的），以及还差哪些收尾步骤（如未打包 APK 或未发送文件），"
                        "提示用户发「继续」即可接着完成。严禁声称“没收到需求/没有修改或测试过任何文件/目录为空”，严禁虚构验证或发送记录，也不要声称任务已全部完成。"
                    ),
                },
            ]
            resp = await llm.chat(temp_messages, temperature=0.3)
            final = resp if isinstance(resp, str) else (resp.get("content") or "")
            if final:
                self.task.messages.append({"role": "assistant", "content": final})
                stream_round += 1
                yield {"type": "message_chunk", "round": stream_round, "content": final, "full_text": final}
        except Exception as e:
            logger.warning(f"max_iter summary failed: {e}")
            err_msg = str(e)
            err_text = ("⚠️ API请求太频繁（429限流），请等几秒再试。"
                        if "429" in err_msg else f"⚠️ 任务执行遇到问题: {err_msg[:100]}")
            # 兜底提示也要落进任务消息里，否则结束时快照校准会把屏幕上这句话冲掉
            self.task.messages.append({"role": "assistant", "content": err_text})
            stream_round += 1
            yield {"type": "message_chunk", "round": stream_round, "content": err_text, "full_text": err_text}

        self.task.status = "completed"
        self.task.progress = 90
        ver_p = self.task.verification if isinstance(getattr(self.task, "verification", None), dict) else {}
        ver_p["partial"] = True
        self.task.verification = ver_p
        self.task.current_step = "未完成（达到步数上限暂停，可发「继续」接着做）"
        self._emit_event("task_end", {"status": "completed"})
        self._finish_trace("max_iterations")
        # 必须强制落盘：最终回答和未完成标记都要写进任务存档。
        max_note = "\n\n⏸ **本次执行达到步数上限暂停（尚未确认全部完成）**。回复「继续」即可接着往下做，无需重新描述需求。"
        self._save_state(force=True)
        # 先发终态，再做起标题/自动提交这些收尾杂事：LLM 起标题慢时不能把已经出来的
        # 最终回答继续挂在「执行中」。
        yield {"type": "message_chunk", "round": stream_round + 1, "content": max_note, "full_text": max_note}
        yield {"type": "task_update", "task_id": self.task.id, "progress": 100, "current_step": self.task.current_step, "status": "completed"}

        # 自动生成对话标题：改用本地规则（不调模型——省掉 1 次请求，也不怕限流/超时）
        if self.task and len(self.task.messages) >= 3:
            try:
                user_msg = next((m["content"] for m in reversed(self.task.messages) if m.get("role") == "user"), "")
                new_title = _local_title_from_user(str(user_msg or ""))
                if new_title and new_title != (self.task.title or ""):
                    self.task.title = new_title
                    self._save_state(force=True)
                    yield {"type": "task_update", "task_id": self.task.id, "title": new_title}
            except Exception:
                pass

        await self._auto_commit()


    def _estimate_tokens(self, messages):
        # 区分中英文估算：中文/全角符号约 1 token/字，英文与代码字符约 3.2 字符/token。
        # 旧实现直接 len(c)，读 1.5 万字符代码（实际约 4.7k token）就被误判超 1.5 万阈值，触发频繁失忆压缩。
        total = 0.0
        for m in messages:
            c = str(m.get("content", ""))
            cjk = sum(1 for ch in c if ord(ch) >= 0x2E80)
            total += cjk + (len(c) - cjk) / 3.2
            for tc in (m.get("tool_calls") or []):
                tcs = str(tc)
                tc_cjk = sum(1 for ch in tcs if ord(ch) >= 0x2E80)
                total += tc_cjk + (len(tcs) - tc_cjk) / 3.2
        return total

    def _repair_orphan_tool_calls(self):
        """保证每个带 tool_calls 的 assistant 消息后**紧跟着**它的全部 tool 回复。

        OpenAI / Agnes 网关强制要求 assistant(tool_calls) 与 tool 之间不能夹 system/user 消息，
        否则直接 400。这里按 tool_call_id 把后续游离的对应 tool 消息挪到紧邻位置，缺失的就地补齐。
        """
        msgs = self.task.messages
        by_tid = {}
        for m in msgs:
            if m.get("role") == "tool" and m.get("tool_call_id"):
                by_tid.setdefault(str(m.get("tool_call_id")), []).append(m)
        used_obj = set()
        new_list = []
        fixed = 0
        i = 0
        while i < len(msgs):
            m = msgs[i]
            if m.get("role") == "assistant" and m.get("tool_calls"):
                new_list.append(m)
                i += 1
                for tc in m["tool_calls"]:
                    tid = str(tc.get("id") or "")
                    # 也允许紧跟在它后面已正确配对的 tool 消息
                    cand = None
                    if tid and tid in by_tid:
                        for cm in by_tid[tid]:
                            if id(cm) not in used_obj:
                                cand = cm
                                break
                    if cand is not None:
                        used_obj.add(id(cand))
                        new_list.append(cand)
                    else:
                        new_list.append({
                            "role": "tool",
                            "tool_call_id": tid or f"orphan_{i}",
                            "content": "（该工具调用未获得执行结果，参数可能不完整或被中断。请基于已有信息重新发起合法调用。）",
                            "ok": False,
                        })
                        fixed += 1
                continue
            if m.get("role") == "tool" and id(m) in used_obj:
                i += 1
                continue
            new_list.append(m)
            i += 1
        self.task.messages[:] = new_list
        if fixed:
            logger.info(f"[孤儿修复] 补了 {fixed} 条缺失的 tool 消息")

    def _normalize_messages(self, msgs: list[dict]) -> list[dict]:
        """把内部消息格式转成 OpenAI 兼容格式。

        内部消息多了两个非标准字段（`images` 图片引用、可能残留的 `_id`），
        直接发给模型会 400；这里统一清洗，并把带图消息拼成多模态 content。
        图片只喂最近 2 条带图消息，更早的换成占位文字——否则每轮请求都要
        重传几 MB 的 base64，既慢又费钱。
        """
        from backend.agent.attachments import ref_to_data_url

        img_positions = [i for i, m in enumerate(msgs) if m.get("images")]
        keep = set(img_positions[-2:])

        out: list[dict] = []
        for i, m in enumerate(msgs):
            clean: dict = {"role": m.get("role", "user")}
            if m.get("content") is not None:
                clean["content"] = m.get("content")
            if m.get("tool_calls"):
                clean["tool_calls"] = m["tool_calls"]
            if m.get("tool_call_id"):
                clean["tool_call_id"] = m["tool_call_id"]
            if m.get("name"):
                clean["name"] = m["name"]

            refs = m.get("images") or []
            if refs:
                text = (m.get("content") or "").strip()
                ref_hint = "，".join(str(r) for r in refs[:4])
                parts: list[dict] = [{"type": "text",
                                      "text": (text or "请看下面的图片。")
                                              + f"\n（图片引用：{ref_hint}，需要时可调 read_image_text）"}]
                if i in keep:
                    added = 0
                    for r in refs[:4]:
                        url = ref_to_data_url(r)
                        if url:
                            parts.append({"type": "image_url", "image_url": {"url": url}})
                            added += 1
                    if added == 0:
                        parts.append({"type": "text", "text": "（图片读取失败，已丢失）"})
                else:
                    parts.append({"type": "text", "text": f"（此前发过 {len(refs)} 张图片，已省略）"})
                clean["content"] = parts

            out.append(clean)
        return out

    async def _append_ocr_text(self, msgs: list[dict]) -> int:
        """给每个图片块补一段「图上文字」，返回识别到的图片张数。

        为什么不只在模型不支持看图时才做：多数模型看图能力很弱（小字、代码、
        报错栈基本读不准），而 OCR 对这些恰恰是强项。图还是原图照发，
        文字作为参考一并给，模型自己取用。
        """
        # 纯文字任务不碰 OCR：引擎初始化要加载 onnx 模型（耗时+内存），无图时直接跳过
        has_image = any(
            isinstance(m.get("content"), list)
            and any(isinstance(p, dict) and p.get("type") == "image_url" for p in m["content"])
            for m in msgs
        )
        if not has_image:
            return 0

        from backend.agent import ocr

        if not ocr.is_available():
            return 0
        done = 0
        for m in msgs:
            content = m.get("content")
            if not isinstance(content, list):
                continue
            texts: list[str] = []
            for part in content:
                if not (isinstance(part, dict) and part.get("type") == "image_url"):
                    continue
                url = ((part.get("image_url") or {}).get("url")) or ""
                raw = ocr.data_url_to_bytes(url)
                if not raw:
                    continue
                txt = await ocr.bytes_to_text_async(raw)
                done += 1
                if txt:
                    texts.append(txt)
            if texts:
                content.append({
                    "type": "text",
                    "text": "【图片上的文字（本地 OCR 识别，可能有错字，可作参考）】\n" + "\n\n".join(texts),
                })
        return done

    async def _images_to_text(self, msgs: list[dict]) -> int:
        """把多模态图片换成「本地 OCR 出来的文字」，返回处理掉的图片张数。

        给没有视觉能力的模型用：文字模型拿到 image_url 会直接 400，
        但截图里的内容它其实需要——本地 OCR 就够用了。
        """
        from backend.agent import ocr

        replaced = 0
        for m in msgs:
            content = m.get("content")
            if not isinstance(content, list):
                continue
            new_parts: list[dict] = []
            for part in content:
                if not (isinstance(part, dict) and part.get("type") == "image_url"):
                    new_parts.append(part)
                    continue
                url = ((part.get("image_url") or {}).get("url")) or ""
                raw = ocr.data_url_to_bytes(url)
                text = await ocr.bytes_to_text_async(raw) if raw else ""
                replaced += 1
                if text:
                    new_parts.append({
                        "type": "text",
                        "text": "【这张图片上的文字（本地 OCR 识别，可能有错字）】\n" + text,
                    })
                else:
                    new_parts.append({
                        "type": "text",
                        "text": "（用户发了一张图片，但本地 OCR 没识别出文字；"
                                "需要细节可以调 read_image_text 再试）",
                    })
            # 只剩一个文本块时合并成纯字符串，兼容更挑剔的接口
            texts = [p.get("text", "") for p in new_parts if p.get("type") == "text"]
            if len(texts) == len(new_parts) == 1:
                m["content"] = texts[0]
            else:
                m["content"] = new_parts
        return replaced

    async def _maybe_compact(self, threshold, keep_recent, llm=None):
        """为「发给模型」准备一份压缩后的消息副本。

        注意：只压缩副本，绝不改写 self.task.messages —— 否则历史工具结果被永久截断，
        用户追问之前的内容时模型就再也答不对了。
        """
        import copy
        msgs = copy.deepcopy(self.task.messages)

        # 第一步：把带图片的用户消息转成多模态 content（只在副本上做）
        msgs = self._normalize_messages(msgs)
        if msgs and msgs[0].get('role') == 'system':
            try:
                msgs[0]["content"] = str(msgs[0].get("content") or "") + self._delivery_rules_block()
            except Exception:
                pass
        # 顺带把图上的文字一起给模型（本地 OCR，带缓存，重复调用几乎不花时间）
        if settings.ocr_fallback:
            try:
                await self._append_ocr_text(msgs)
            except Exception as e:
                logger.warning(f"OCR 附加失败（不影响主流程）: {e}")

        # 截断超大的 tool 结果（只影响本次发送）。
        # 最近 keep_recent 条是模型当前正在处理的内容，截成 500 字会让它看不到关键代码，
        # 只能反复读文件/换命令查——这里放宽到 12000 字；更早的历史才收紧到 1000 字。
        recent_start = max(0, len(msgs) - keep_recent)
        for idx, m in enumerate(msgs):
            if m.get("role") == "tool":
                c = m.get("content", "")
                limit = 12000 if idx >= recent_start else 1000
                if len(c) > limit:
                    m["content"] = c[:limit] + f"\n...(已截断，原长度 {len(c)} 字符)"
        total = self._estimate_tokens(msgs)
        if total < threshold:
            return msgs
        if len(msgs) <= keep_recent + 2:
            return msgs
        system = msgs[0] if msgs and msgs[0].get("role") == "system" else None
        body = msgs[1:] if system else msgs
        old = body[:-keep_recent]
        recent = body[-keep_recent:]

        summary = await self._summarize_history(old, llm)
        new = []
        if system:
            new.append(system)
        new.append({"role": "system", "content": summary})
        recent = list(recent)
        while recent and recent[0].get('role') == 'tool':
            recent.pop(0)
        # 收尾交付指令属于强约束，即使被挤出最近窗口也要原样钉在摘要后面，防止模型失忆去通读代码
        for _om in old:
            if _om.get("role") == "user" and str(_om.get("content") or "").startswith("（系统）主执行步数预算已用完"):
                new.append(_om)
        new.extend(recent)
        logger.info(f"[智能压缩] {len(msgs)} 条消息 -> {len(new)} 条（仅本次发送，历史保持完整）")
        return new

    def _transcript(self, messages: list[dict], per_msg: int = 400) -> str:
        """把历史消息拍成一段可读文本，喂给压缩模型。工具结果短一些。"""
        lines = []
        for m in messages:
            role = m.get("role", "")
            content = m.get("content", "")
            if isinstance(content, list):  # 多模态
                content = " ".join(str(p.get("text", "")) for p in content if isinstance(p, dict))
            content = str(content or "").strip().replace("\n", " ")
            if role == "tool":
                content = content[:600]
            else:
                content = content[:per_msg]
            if not content:
                continue
            name = ""
            for tc in (m.get("tool_calls") or []):
                name += f"[调用 {tc.get('function', {}).get('name', '')}] "
            lines.append(f"{role}{name}: {content}")
        return "\n".join(lines)

    async def _summarize_history(self, old: list[dict], llm=None) -> str:
        """生成长对话历史摘要。默认走本地关键词摘要（零请求）；settings.compact_llm_summary=True
        时才调模型做结构化摘要，模型失败也退回关键词摘要。结果按内容指纹缓存。"""
        transcript = self._transcript(old)
        # 指纹：长度 + 尾部内容，变了才重新总结，避免每轮都多烧一次调用
        key = (len(old), len(transcript), transcript[-400:])
        cache = getattr(self, "_compact_cache", None)
        if cache and cache[0] == key:
            return cache[1]

        summary = ""
        use_llm = bool(llm) and bool(getattr(settings, "compact_llm_summary", False))
        if use_llm and transcript.strip():
            prompt = (
                "把下面这段 AI 编程助手与用户的对话压缩成结构化摘要，供后续继续干活时参考。"
                "必须保留：\n"
                "1) 用户的真实目标与已确认的偏好；\n"
                "2) 关键事实：文件路径、命令、版本、接口、报错原文要点；\n"
                "3) 已完成的改动和它们的文件；\n"
                "4) 还没解决的问题、下一步计划；\n"
                "5) 用户明确拒绝或不想要的方案。\n"
                "删掉寒暄、重复解释、无关的工具输出。不要臆造没出现过的事实。600 字以内，用中文分条。\n\n"
                f"对话：\n{transcript[-12000:]}"
            )
            try:
                resp = await asyncio.wait_for(llm.chat([
                    {"role": "system", "content": "你是精确的技术对话压缩器，只输出摘要本身。"},
                    {"role": "user", "content": prompt},
                ], temperature=0.2), timeout=45)
                text = resp if isinstance(resp, str) else (resp.get("content") or "")
                text = (text or "").strip()
                if len(text) > 40:
                    summary = "【历史对话摘要（模型压缩，事实以此为准）】\n" + text
            except Exception as e:
                logger.warning(f"[智能压缩] 模型摘要失败，退回关键词摘要: {e}")

        if not summary:
            summary = self._keyword_summary(old)

        self._compact_cache = (key, summary)
        return summary

    def _keyword_summary(self, old: list[dict]) -> str:
        """本地关键词摘要（默认压缩方式，零请求）：用户请求 + 改过的文件 + 工具统计 + 最近进展。"""
        user_requests, key_analyses, important_results, files = [], [], [], []
        tool_counter: dict[str, int] = {}
        for m in old:
            role = m.get("role", "")
            content = str(m.get("content", "") or "")
            if role == "user":
                if (content and not content.startswith("提醒")
                        and not content.startswith("任务还没完成")
                        and not content.startswith("（系统）")):
                    user_requests.append(content[:200].replace("\n", " "))
            elif role == "assistant":
                if len(content) > 80:
                    key_analyses.append(content[:160].replace("\n", " "))
                for tc in (m.get("tool_calls") or []):
                    fn = tc.get("function", {}) or {}
                    name = fn.get("name", "unknown")
                    tool_counter[name] = tool_counter.get(name, 0) + 1
                    if name in ("write_file", "edit_file", "batch_edit"):
                        try:
                            ta = json.loads(fn.get("arguments") or "{}")
                        except Exception:
                            ta = {}
                        if not isinstance(ta, dict):
                            ta = {}
                        if name == "batch_edit":
                            for e in (ta.get("edits") or []):
                                if isinstance(e, dict) and e.get("path"):
                                    files.append(str(e["path"]))
                        elif ta.get("path"):
                            files.append(str(ta["path"]))
            elif role == "tool":
                if len(content) > 200 and any(kw in content for kw in ["def ", "class ", "import ", "function ", "```", "http"]):
                    important_results.append(content[:200].replace("\n", " "))

        parts = ["【历史对话摘要（本地摘要）】"]
        if user_requests:
            parts.append("用户请求: " + "; ".join(user_requests[-3:]))
        if files:
            uniq_files = list(dict.fromkeys(files))
            parts.append(f"已改动/新建文件（{len(uniq_files)} 个）: " + ", ".join(uniq_files[:14]))
        if tool_counter:
            tool_str = ", ".join([f"{k}×{v}" for k, v in sorted(tool_counter.items(), key=lambda x: -x[1])[:8]])
            parts.append(f"已执行工具: {tool_str} (共 {sum(tool_counter.values())} 次)")
        if key_analyses:
            parts.append("最近进展: " + "; ".join(key_analyses[-3:]))
        if important_results:
            parts.append("重要结果: " + "; ".join(important_results[-2:]))
        parts.append("（更早的细节已压缩；需要准确内容时用 read_file / search_files 重新查看，不要凭摘要猜测代码）")
        return "\n".join(parts)


    # ------------------------------------------------------------------
    # 交付门禁与自审（③跨轮账本+APK门禁+汇报防编造；④Reviewer；⑤验收清单）
    # ------------------------------------------------------------------
    async def _tool_run_script(self, code: str = "", language: str = "python", timeout: int = 90, **kw) -> str:
        from backend.tools.run_script import run_script
        return await run_script(code=code, language=language, timeout=timeout, project_path=self.project_path)

    async def _tool_build_web_apk(self, html_path: str = "", output_path: str = "", app_name: str = "",
                                  package_name: str = "com.pomeloz.game", icon_path: str = "",
                                  orientation: str = "auto", timeout: int = 240, **kw) -> str:
        from backend.tools.apk_builder import build_web_apk
        return await build_web_apk(html_path=html_path, output_path=output_path, app_name=app_name,
                                   package_name=package_name, project_path=self.project_path,
                                   icon_path=icon_path, orientation=orientation, timeout=timeout)

    async def _tool_apk_verify(self, apk_path: str = "", **kw) -> str:
        from backend.agent.task_verification import verify_apk
        if not apk_path:
            return "缺少参数 apk_path"
        p = Path(apk_path)
        if not p.is_absolute() and self.project_path:
            p = Path(self.project_path) / p
        return await verify_apk(str(p), self.project_path)

    # ---- 创作类任务：先调研（先寻源）→ 列任务清单 → 再动手 ----
    def _research_seen(self) -> bool:
        """本次任务里是否真的做过至少一步调研（寻源/联网搜索/看过目录或文件）。"""
        return self._seen_tool_call(_RESEARCH_TOOLS)

    def _reference_research_seen(self) -> bool:
        """是否做过「寻源」尝试（search_references 或 web_search；寻源失败/断网也算，避免离线卡死）。"""
        return self._seen_tool_call(_REFERENCE_TOOLS)

    def _seen_tool_call(self, names: set) -> bool:
        for m in getattr(self.task, "messages", []) or []:
            if not isinstance(m, dict) or m.get("role") != "assistant":
                continue
            for tc in (m.get("tool_calls") or []):
                fn = ((tc or {}).get("function") or {}).get("name") or ""
                if fn in names:
                    return True
        return False

    def _record_reference_search(self, query: str, kind: str, items: list, error: str = "") -> None:
        """把一次寻源结果合并写进 verification['references']（供调研门禁 / 验收清单 / Reviewer 使用）。"""
        if not isinstance(getattr(self.task, "verification", None), dict):
            self.task.verification = {}
        ver = self.task.verification
        old = ver.get("references") if isinstance(ver.get("references"), dict) else {}
        merged: dict[str, dict] = {}
        for c in (old.get("candidates") or []):
            if isinstance(c, dict) and c.get("name"):
                merged[str(c["name"])] = c
        for it in (items or []):
            name = str(it.get("full_name") or "").strip()
            if not name:
                continue
            merged[name] = {
                "name": name,
                "url": str(it.get("html_url") or ""),
                "score": int(it.get("score") or 0),
                "license": str(it.get("license_verdict") or "none"),
                "spdx": str(it.get("spdx") or "无"),
                "language": str(it.get("language") or "未知"),
            }
        history = list(old.get("history") or [])[-7:]
        history.append({"query": query, "kind": kind, "count": len(items or []), "ok": not error, "ts": time.time()})
        ver["references"] = {
            "attempted": True,
            "query": query,
            "kind": kind,
            "count": len(items or []),
            "ok": not error,
            "error": str(error or "")[:160],
            "candidates": list(merged.values())[-8:],
            "history": history,
        }
        try:
            self._save_state(force=False)
        except Exception:
            pass

    def _reference_brief(self, ver: dict) -> str:
        """整理「参考来源 + 调研取舍记录」，给 Reviewer 对照验收用；非创作任务返回空串。"""
        if not isinstance(ver, dict) or not ver.get("creation_task"):
            return ""
        plan = ver.get("task_plan") or {}
        research = str(plan.get("research") or "").strip()
        refs = ver.get("references") if isinstance(ver.get("references"), dict) else {}
        cands = refs.get("candidates") if isinstance(refs.get("candidates"), list) else []
        lines: list[str] = []
        if cands:
            lines.append("寻源候选（search_references 返回，供对照是否真的参考过）：")
            for c in cands[:6]:
                if isinstance(c, dict):
                    lines.append(f"- {c.get('name')} | {c.get('url')} | 协议:{c.get('spdx') or c.get('license')} | 适配分:{c.get('score')}")
        if research:
            lines.append("主模型写入的 research（参考来源/采纳点/放弃点/是否选基座）：" + research[:900])
        if not lines:
            return ""
        lines.append("（对照检查：research 里写明要采纳的核心点、以及要避开的参考通病是否已落实到成品；"
                     "不要求复刻参考，但成品不得沿用参考作品的商标名或原版美术素材。）")
        return "\n".join(lines)

    def _plan_first_precheck(self, name: str, args: dict) -> Optional[str]:
        """前置门禁：创作类任务还没用 update_task_plan 写清单前，写文件/打包一律拦下不执行。"""
        if name not in _PLAN_GATED_TOOLS:
            return None
        ver = getattr(self.task, "verification", None)
        if not isinstance(ver, dict) or not ver.get("creation_task"):
            return None
        if (ver.get("task_plan") or {}).get("items"):
            return None
        return (
            "⛔ 本次调用未执行：这是从零创作类任务，动手前还差「先寻源调研 → 列任务清单」两步。\n"
            "请按顺序做：\n"
            "1) 先调 search_references 寻源找 2~4 个同类开源参考（游戏/应用/工具/网页都要先寻源；"
            "断网或没结果它也会返回说明，同样算已尝试）；再用 list_dir 看项目目录现状、read_file 读已有相关文件；"
            "需要补具体玩法/API 时用 web_search 查 1~2 次；\n"
            f"2) 调用 {_PLAN_TOOL_NAME} 写下 4~8 条可验证的任务清单（status 先用 todo），research 写清："
            "参考来源(名字+链接+协议)/采纳了谁的什么优点/放弃了什么/选基座还是从零；\n"
            "3) 再重新调用刚才的工具开始实现；之后每完成一项就用 update_task_plan 把该项标成 done。"
        )

    async def _tool_update_task_plan(self, tasks=None, research: str = "", **kw) -> str:
        if not isinstance(getattr(self.task, "verification", None), dict):
            self.task.verification = {}
        ver = self.task.verification
        items = _normalize_plan_items(tasks)
        if len(items) < 2:
            return ("任务清单至少要有 2 条具体任务（建议 4~8 条）。请传 tasks=[{\"title\": \"...\", \"status\": \"todo\"}, ...]，"
                    "每条写清要做什么、怎么算做完。")
        old = ver.get("task_plan") or {}
        if not (old.get("items") or []) and ver.get("creation_task"):
            if not self._research_seen():
                return ("还没调研就先列清单了：请先做至少一步调研（list_dir 看项目目录、read_file 读相关文件，"
                        "或 web_search 查参考资料/玩法），把发现的要点写进 research，再调用 update_task_plan。")
            if not self._reference_research_seen():
                return ("还差「参考寻源」一步：创作类任务动手前先用 search_references 找 2~4 个同类开源参考"
                        "（如 query=\"滑雪大冒险\"、kind=\"game\"；找不到或网络不可用它也会返回说明，同样算已尝试），"
                        "再把「参考来源(名字+链接+协议) / 采纳了谁的什么优点 / 放弃了什么 / 选基座还是从零」写进 research，"
                        "然后重新调用 update_task_plan。")
            if not str(research or "").strip():
                return ("research 不能为空：把寻源与调研结论写进 research —— 参考来源(名字+链接+协议)、"
                        "采纳了谁的什么优点、放弃了什么、决定选基座改造还是从零实现（没有合适参考就写明原因），"
                        "再重新调用 update_task_plan。")
        research_text = str(research or "").strip() or str(old.get("research") or "")
        plan = {
            "items": items,
            "research": research_text[:1200],
            "updated_at": time.time(),
            "version": int(old.get("version", 0) or 0) + 1,
        }
        ver["task_plan"] = plan
        try:
            self._save_state(force=False)
        except Exception:
            pass
        text = _format_plan(plan)
        done = sum(1 for x in items if x["status"] == "done")
        if done == len(items):
            extra = ("\n清单已全部完成：接下来必须实际验证（网页/游戏跑 web_smoke_check，APK 跑 apk_verify），"
                     "改过 HTML 要重新 build_web_apk，最后 send_file_to_user 发送并 final_answer（汇报里加「参考与取舍」小节）。")
        else:
            nxt = next((x["title"] for x in items if x["status"] != "done"), "")
            extra = (f"\n还有 {len(items) - done} 项未完成，下一项：{nxt or '见清单'}。"
                     "完成后记得再调 update_task_plan 把该项标为 done（每次传完整清单）。")
        return text + extra

    def _delivery_rules_block(self) -> str:
        ver = getattr(self.task, "verification", None) or {}
        parts = [
            "\n\n【交付工作流与自审规则】",
            "1. 打包安卓 APK 直接发起工具调用 build_web_apk（html_path 填入口文件路径如 index.html；它是内置工具、不是 shell 命令，禁止在 run_shell 里执行它），它会自动生成多档图标、写好无返回键崩溃的原生壳、签名并自检；不要自己在 shell 里拼几十行 aapt2/d8/签名命令或写 .ps1 手工编译脚本。如果改了 HTML 游戏内容，APK 里的 assets 不会自动更新，必须重新调用 build_web_apk。游戏网页本身必须做成单文件自包含 HTML（JS/CSS 全部内联，不要用外链本地 game.js），否则单独把 HTML 发到手机双击会黑屏。",
            "2. 多行 Python/Node 验证或处理脚本用 run_script（直接传完整代码，支持 import os/zipfile/json/open 等标准库）；code_execution 只用于内存数据计算或调内置工具（沙箱内 open 禁用，import 仅支持部分安全库）。",
            "3. 游戏/网页交付前系统会自动做浏览器行为冒烟（点开始跑几秒、扫未调用函数）、APK 解包验收和独立 Reviewer 审查；被打回时请按列出的具体问题定点修改（edit_file），改完再调 final_answer。也可用 `apk_verify(apk_path=...)` 主动复核 APK；不要自己写 verify_*.html 测试页代替游戏（浏览器玩法验证直接用 web_smoke_check），确需临时验证脚本请用 run_script。",
            "4. 汇报里写的文件名、文件大小（KB/MB）、签名信息必须来自真实工具输出；没有真跑过的验证不要写「已实测通过」。用户只发「继续/好的/发我」是在承接原任务，不代表放弃原需求。",
        ]
        goal = str(ver.get("goal") or "").strip()
        if ver.get("creation_task"):
            plan = ver.get("task_plan") or {}
            if plan.get("items"):
                parts.append("\n【任务清单进度（每次更新后同步，全部 done 才算完成）】\n" + _format_plan(plan))
            else:
                parts.append(
                    "\n【创作流程：先寻源调研 → 列任务清单 → 再动手】\n"
                    "还没创建任务清单：先调 search_references 寻源找 2~4 个同类开源参考（断网/无结果也会返回说明，算已尝试），"
                    "再用 list_dir/read_file 看现状，必要时 web_search；然后调用 update_task_plan 写下 4~8 条可验证的任务清单，"
                    "research 写清参考来源/采纳点/放弃点/是否选基座；没列清单前写文件/打包会被系统直接拦下。")
            ref_block = self._reference_brief(ver)
            if ref_block:
                parts.append(
                    "\n【参考与取舍（寻源与调研记录，收尾时汇报里必须加「参考与取舍」小节；独立审查员会对照验收）】\n"
                    + ref_block)
        try:
            from backend.agent.reviewer import is_game_task
            _is_g = is_game_task(goal)
        except Exception:
            _is_g = False
        if _is_g:
            parts.append(
                "\n【手机游戏制作要点（开局就按此做好，别等自审打回再返工）】\n"
                "- 波次/关卡显示从第 1 波开始；开局 0.5~1 秒内就要在屏幕上方可见区域刷出第一批 3~4 架敌机（不能开局 3~5 秒屏幕里只有玩家飞机和子弹、看不到怪），随后持续刷出并随波次加速/加新机型；敌机从顶部 HUD 栏下方进入画面，顶部 HUD 用高不透明深色底栏保证数字始终清晰。\n"
                "- HUD 右上角文字（波次/最高分）必须用 ctx.textAlign='right' 且 x<=W-14（或统一左对齐排版），严禁 textAlign='left' 却画在 x≈W 的位置导致文字被右边缘裁掉；顶部血条宽度适中（不超过画布 1/3 宽）或画心形图标，不要横贯屏幕中央。汇报里描述的生命显示形态（心形还是血条）必须与代码实际绘制一致。\n"
                "- 玩家受击扣血后给约 1.2 秒无敌闪烁（或护盾抵伤），严禁一帧/瞬间连扣多条命被秒杀；受击要有明显红闪/震屏反馈。\n"
                "- 玩家战机与敌机都要有完整多部件矢量造型（机身轮廓+两侧机翼+座舱玻璃+喷口尾焰/炮管装饰），敌机至少 3~4 种明显不同造型与配色（如尖锐拦截机、双翼战斗机、宽体轰炸机、精英 Boss），不能只画单色实心三角形或菱形就完事；击毁有碎片爆炸粒子+冲击波环。\n"
                "- 每一帧 render 开头必须先清屏（ctx.clearRect(0,0,W,H) 或整屏不透明背景 fillRect），严禁不清屏直接画下一帧，否则满屏残影；ctx.save() 与 ctx.restore() 必须严格配对。系统冒烟会直接硬检测清屏帧占比和 save/restore 平衡。\n"
                "- 交付打包后必须用 send_file_to_user 把 APK 和 HTML 两个文件分别发给用户（只发 APK 不算完成，汇报说已发就必须真发）。\n"
                "- 交付前自己在无头浏览器里模拟触屏按住连续拖动 + 验证游戏结束弹层「再来一局」点击后分数/生命/敌人数组确实重置。\n"
            )
        cl = ver.get("checklist") or []
        if goal or cl:
            parts.append("\n【本任务目标与验收清单（跨轮有效）】")
            if goal:
                parts.append("原始目标：" + goal[:800])
            for i, c in enumerate(cl[:10], 1):
                parts.append(f"{i}. {c}")
        return "\n".join(parts)

    async def _run_delivery_gates(self, user_text: str, draft_final: str) -> tuple[bool, str, str, list[dict]]:
        events: list[dict] = []
        proj = self.project_path
        if not proj or not Path(proj).is_dir():
            return True, "", "", events
        from backend.agent.task_verification import (
            collect_task_html_files, collect_task_apk_files, fingerprint_files,
            verify_apk, check_report_facts, check_send_claims, standalone_html_issues,
        )
        from backend.tools.web_smoke import run_html_browser_smoke
        import inspect
        from backend.agent.reviewer import review_delivery, is_game_task, is_apk_task, build_acceptance_checklist

        if not isinstance(getattr(self.task, "verification", None), dict):
            self.task.verification = {}
        ver = self.task.verification
        goal = ver.get("goal") or user_text
        plan_pending_note = ""
        # —— 创作类任务：先调研 → 列任务清单 → 再动手；收尾时清单必须齐全且全部完成 ——
        if ver.get("creation_task"):
            plan = ver.get("task_plan") or {}
            p_items = plan.get("items") or []
            undone = [x for x in p_items if x.get("status") != "done"]
            plan_problem = ""
            if len(p_items) < 2:
                plan_problem = (
                    "（系统）交付前检查：这是从零创作类任务，但还没有任务清单（或不足 2 条）。"
                    "请先补做一步调研（list_dir/read_file 看现状，必要时 web_search），"
                    "再调用 update_task_plan 写下 4~8 条可验证的任务清单，然后逐项完成、验证并收尾。")
            elif undone:
                listing = "\n".join(f"- [{x.get('status')}] {x.get('title')}" for x in undone[:8])
                plan_problem = (
                    "（系统）交付前检查：任务清单里还有未完成项，不能当完成交付：\n" + listing +
                    "\n\n请把剩下各项真正做完；每完成一项就调用 update_task_plan 把该项 status 改成 done（每次传完整清单）。"
                    "确实不再需要的项从清单里删掉。全部 done 且验证通过后再 final_answer。")
            if plan_problem:
                pp = int(ver.get("plan_pushbacks", 0) or 0)
                if pp < 3 and int(ver.get("total_gate_pushbacks", 0) or 0) < 14:
                    ver["plan_pushbacks"] = pp + 1
                    ver["total_gate_pushbacks"] = int(ver.get("total_gate_pushbacks", 0) or 0) + 1
                    try:
                        self._save_state(force=False)
                    except Exception:
                        pass
                    events.append({"type": "status", "message": "任务清单还没全部完成，先打回让它按清单做完…"})
                    return False, plan_problem, "", events
                # 已达打回上限：放行但如实标注为部分完成
                plan_pending_note = ("\n\n⚠️ 任务清单仍有未完成项（已达重试上限，按部分完成交付）：\n"
                                     + ("\n".join(f"- [{x.get('status')}] {x.get('title')}" for x in (undone or p_items)[:5])
                                        or "- 尚未创建任务清单"))
                ver["partial"] = True
        guard = None
        guard_html: list[str] = []
        try:
            from backend.agent.discipline import current_guard
            guard = current_guard()
            guard_html = [str(e.get("path") or "") for e in (getattr(guard, "edits", []) or []) if e.get("path")]
        except Exception:
            pass

        html_rels = collect_task_html_files(proj, user_text, task_id=self.task.id, extra_html_paths=guard_html)
        proj_res = Path(proj).resolve()
        valid_html = [rel for rel in html_rels if (proj_res / rel).is_file()][:3]

        raw_apks = collect_task_apk_files(proj, user_text, task_id=self.task.id)
        valid_apks: list[str] = []
        for rel in raw_apks:
            try:
                p = (proj_res / rel).resolve()
                p.relative_to(proj_res)
                if p.is_file() and p.suffix.lower() == ".apk":
                    valid_apks.append(rel)
            except Exception:
                continue
        apk_rels = valid_apks[:2]

        expect_apk = is_apk_task(goal) or is_apk_task(user_text)
        expect_game = is_game_task(goal) or is_game_task(user_text)

        if not valid_html and not apk_rels and not expect_apk:
            return True, "", plan_pending_note, events

        fact_issues = check_report_facts(draft_final, proj)
        try:
            fact_issues = list(fact_issues or []) + check_send_claims(draft_final, getattr(self.task, "messages", []) or [])
        except Exception:
            pass
        if fact_issues:
            dh = hashlib.md5(draft_final.encode("utf-8", errors="ignore")).hexdigest()
            if ver.get("last_fact_hash") != dh and int(ver.get("fact_nudges", 0)) < 4 and int(ver.get("total_gate_pushbacks", 0)) < 12:
                ver["last_fact_hash"] = dh
                ver["fact_nudges"] = int(ver.get("fact_nudges", 0)) + 1
                ver["total_gate_pushbacks"] = int(ver.get("total_gate_pushbacks", 0)) + 1
                self._save_state(force=False)
                push = ("（系统）交付前自动核对磁盘发现你的汇报里有不实信息，请先用工具核实真实文件名与大小（不要凭记忆写），"
                        "修正汇报（或补齐缺失文件）后重新交：\n" + "\n".join(f"- {x}" for x in fact_issues))
                events.append({"type": "status", "message": "汇报里的文件名/大小和磁盘不一致，先核对…"})
                return False, push, "", events

        fp = fingerprint_files(proj, valid_html + apk_rels)
        if ver.get("passed_fp") and ver.get("passed_fp") == fp and not ver.get("partial"):
            return True, "", plan_pending_note, events

        m_tries = ver.setdefault("machine_tries", {})
        try_count = int(m_tries.get(fp, 0))
        machine_fail_msgs: list[str] = []
        machine_all_ok = True

        if ver.get("machine_fp") != fp or not ver.get("machine_ok", False):
            m_tries[fp] = try_count + 1
            need_html_smoke = bool(valid_html) and (
                expect_game or ".html" in (goal + user_text).lower()
                or int(getattr(self, "_edited_files", 0) or 0) > 0
                or bool(getattr(guard, "dirty", False)) or try_count > 0
            )
            if expect_game and valid_html:
                _sa_issues = standalone_html_issues(str(proj), valid_html)
                if _sa_issues:
                    machine_all_ok = False
                    machine_fail_msgs.extend(_sa_issues)
            evidence_chunks = []
            if globals().get("_LAST_AUTO_SMOKE_TEXT"):
                evidence_chunks.append("网页自动冒烟报告：\n" + str(globals().get("_LAST_AUTO_SMOKE_TEXT"))[:4000])
            if apk_rels:
                target_apk = apk_rels[0]
                events.append({"type": "status", "message": f"自动验收 APK {target_apk}（签名/解包内嵌网页/返回键壳）…"})
                try:
                    text_a = await verify_apk(str(Path(proj) / target_apk), str(proj), timeout=150)
                except Exception as e:
                    text_a = f"APK 验收执行异常：{e}"
                events.append({"type": "tool_result", "tool": "apk_verify", "result": text_a[:8000], "call_id": f"auto_apk_{int(time.time())}", "elapsed": 0, "denied": False})
                evidence_chunks.append(f"APK {target_apk} 验收输出：\n{text_a[:4500]}")
                if not text_a.startswith("APK 验收通过"):
                    machine_all_ok = False
                    machine_fail_msgs.append(f"APK {target_apk} 自动验收未通过：\n{text_a[:2500]}")
            elif expect_apk and not apk_rels:
                if int(getattr(self, "_edited_files", 0) or 0) > 0 or int(ver.get("apk_missing_nudges", 0)) < 2:
                    machine_all_ok = False
                    machine_fail_msgs.append("用户要求安卓 APK 安装包，但项目目录里还没有找到正式的最终 APK 文件（请用 build_web_apk 生成，或如实说明尚未完成）。")
                    ver["apk_missing_nudges"] = int(ver.get("apk_missing_nudges", 0)) + 1

            ver["machine_fp"] = fp
            ver["machine_ok"] = machine_all_ok
            ver["last_machine_evidence"] = "\n\n".join(evidence_chunks)[:9000]
            self._save_state(force=False)

        if machine_fail_msgs:
            ver["machine_ever_failed"] = True
            mp_key = f"machine_push_{fp}"
            mp_n = int(ver.get(mp_key, 0) or 0)
            if mp_n < 2 and int(ver.get("total_gate_pushbacks", 0) or 0) < 12:
                ver[mp_key] = mp_n + 1
                ver["total_gate_pushbacks"] = int(ver.get("total_gate_pushbacks", 0) or 0) + 1
                self._save_state(force=False)
                push = (
                    "（系统）交付前自动验收未通过，不能把有问题的产物当完成交付：\n\n"
                    + "\n\n".join(machine_fail_msgs[:3])
                    + "\n\n请针对以上问题实际修改源码（用 edit_file 定点修，不要删检查或绕过规则）。"
                      "如果是「函数未调用/逻辑接线警告」，必须把该函数接进主循环、定时器或事件监听里，并确认开局后玩法真正运转、有核心目标生成。"
                      "如果修改了 HTML 而交付物包含 APK，修完必须重新用 build_web_apk 打包 APK。"
                      "修好后再次收尾，系统会自动重新跑机器验收和独立审查。"
                )
                events.append({"type": "status", "message": f"机器验收发现 {len(machine_fail_msgs)} 项问题，打回让它修…"})
                return False, push, "", events
        unresolved = list(machine_fail_msgs)
        # 独立审查员只在「高价值交付」上调用，省请求：
        #   ① 创作类任务（游戏/APK/从零做的应用或网页）——质量收益最大；
        #   ② 或机器验收曾经失败过（刚被打回修过）——需要独立复核是否真的修好。
        # 普通小工具页且机器验收一次通过时，浏览器冒烟 + 接线检查已经够用，不再多花 1~3 次模型请求。
        _machine_ever_failed = bool(ver.get("machine_ever_failed"))
        _high_value = bool(expect_game or expect_apk or ver.get("creation_task"))
        do_review = (
            bool(getattr(settings, "deep_review", True))
            and (bool(apk_rels) or bool(valid_html))
            and not machine_fail_msgs
            and (_high_value or _machine_ever_failed)
        )
        review_suggestions: list[str] = []
        if do_review and ver.get("review_passed_fp") != fp:
            review_round = (int(ver.get("review_rounds_for_fp", 0)) + 1) if ver.get("review_fp") == fp else 1
            ver["review_fp"] = fp
            ver["review_rounds_for_fp"] = review_round
            self._save_state(force=False)
            events.append({"type": "status", "message": f"独立审查员核对源码与玩法逻辑（第 {min(review_round, 3)} 轮，最多打回 2 次）…"})
            checklist = list(ver.get("checklist") or build_acceptance_checklist(goal))
            reference_brief = ""
            if ver.get("creation_task"):
                reference_brief = self._reference_brief(ver)
                if reference_brief:
                    ref_item = "对照参考调研：research 里写明的核心参考特性/要避开的通病已落实到成品，且未沿用参考作品的商标名或原版美术"
                    if not any("对照参考" in str(c) for c in checklist):
                        checklist.append(ref_item)
            rv = await review_delivery(
                goal=goal, checklist=checklist, project_path=proj,
                draft_final=draft_final,
                machine_evidence=str(ver.get("last_machine_evidence") or ""),
                review_round=review_round, timeout=90.0,
                reference_brief=reference_brief,
            )
            if rv.get("skipped"):
                events.append({"type": "tool_result", "tool": "delivery_review", "result": f"独立审查跳过（{rv.get('error')}），不阻塞交付。", "call_id": f"review_{int(time.time())}", "elapsed": 0, "denied": False})
                ver["review_passed_fp"] = fp
                self._save_state(force=False)
            elif rv.get("verdict") == "block" and rv.get("blockers"):
                bl = [str(b) for b in rv["blockers"]][:5]
                rtext = "独立审查员发现阻断问题（第 %d 轮）：\n" % review_round + "\n".join(f"{i+1}. {b}" for i, b in enumerate(bl))
                events.append({"type": "tool_result", "tool": "delivery_review", "result": rtext, "call_id": f"review_{int(time.time())}", "elapsed": 0, "denied": False})
                if review_round <= 2 and int(ver.get("total_gate_pushbacks", 0)) < 12:
                    ver["total_gate_pushbacks"] = int(ver.get("total_gate_pushbacks", 0)) + 1
                    self._save_state(force=False)
                    push = ("（系统）独立审查员在交付前审查源码时发现了以下阻断问题（不要辩解，请实际修复）：\n"
                            + "\n".join(f"{i+1}. {b}" for i, b in enumerate(bl))
                            + "\n\n修复要求：\n- 用 edit_file 定点修改真实原因，不要删功能或绕过检查。\n"
                              "- 修完确认相关函数确实被调用、玩法能跑通。\n"
                              "- 如果改了 HTML 而交付物包含 APK，APK 内嵌的还是旧网页，必须重新用 build_web_apk 打包后再收尾！\n"
                              "- 全部改好后再次调用 final_answer，系统会自动重新验收。")
                    return False, push, "", events
                unresolved.extend(bl)
            else:
                rtext = "独立审查员审查通过。" + ("（非阻断建议：" + "；".join(rv.get("suggestions")[:3]) + "）" if rv.get("suggestions") else "")
                events.append({"type": "tool_result", "tool": "delivery_review", "result": rtext, "call_id": f"review_{int(time.time())}", "elapsed": 0, "denied": False})
                review_suggestions = rv.get("suggestions") or []
                ver["review_passed_fp"] = fp
                self._save_state(force=False)

        appendix = plan_pending_note
        if unresolved:
            appendix += "\n\n⚠️ **交付前自审仍未完全解决的问题（请留意，未算作全部验证通过）**：\n" + "\n".join(f"- {u.splitlines()[0][:180]}" for u in unresolved[:5])
            ver["partial"] = True
            ver["unresolved_items"] = unresolved[:5]
            self.task.current_step = "部分完成（有已知问题）"
            self._save_state(force=True)
        else:
            ver["partial"] = False
            ver["passed_fp"] = fp
            self._save_state(force=True)
            if review_suggestions:
                appendix += "\n\n*自审补充的可选优化建议（不影响本次交付使用）：*\n" + "\n".join(f"- {s}" for s in review_suggestions[:3])

        return True, "", appendix, events

    def _build_system_prompt(self) -> str:
        """构建系统提示词，注入本对话记忆和用户自定义提示词"""
        from backend.config.user_config import get_system_prompt
        base = self.harness.system_prompt
        chinese_rule = (
            "【语言硬约束】你必须全程使用简体中文回复，包括思考过程、进度说明、"
            "工具调用描述和最终回答。禁止整句英文。代码、命令、路径、专有名词可保留原文。"
        )
        parts = [chinese_rule, base]
        # 运行环境：模型经常在 Windows 上写 `cd /tmp/x || ...` 这种 Linux 命令，白白浪费一轮
        import os as _os
        if _os.name == "nt":
            parts.append(
                "# 运行环境\n"
                "你在 Windows 上，run_shell 用的是 PowerShell，工作目录已经是项目根目录。\n"
                "- 不要 cd；不要用 `&&`、`||`、`/tmp`、`2>/dev/null` 这类 Linux 写法\n"
                "- 跑测试直接写 `python -m pytest -q`，不要带任何目录切换\n"
            )

        # 编辑纪律：最小改动 / 定点替换 / 修 bug 流程 / 预算与停手。
        # 放在 AGENTS.md 前面，保证项目自己的规则可以覆盖它。
        try:
            from backend.agent.discipline import DISCIPLINE_PROMPT
            parts.append(DISCIPLINE_PROMPT)
        except Exception as e:
            logger.warning(f"注入编辑纪律失败: {e}")
        # 项目上下文（AGENTS.md）：让模型第一次就懂这个仓库怎么跑、哪里别碰
        # 设置页关掉「项目记忆」就不注入，省 token，也避免旧约定绑住这次任务。
        try:
            from backend.agent.project_context import load_project_context, find_context_files
            if self.project_path and getattr(settings, "project_memory", True):
                ctx = load_project_context(self.project_path)
                if ctx:
                    parts.append(ctx)
                elif not find_context_files(self.project_path):
                    parts.append(
                        "# 项目上下文\n这个项目还没有 AGENTS.md。如果任务里发现了重要的约定"
                        "（测试命令、目录禁忌、依赖版本），可以主动调用 init_project_context 生成一份，"
                        "生成后先跟用户说一声，让他补充。"
                    )
        except Exception as e:
            logger.warning(f"加载项目上下文失败: {e}")
        # 用户自定义系统提示词
        custom = get_system_prompt().strip()
        if custom:
            parts.append(f"\n\n# 用户自定义指令\n{custom}")
        # 本对话记忆（关掉「长期记忆」就不注入）
        try:
            if getattr(settings, "long_term_memory", True):
                mem = memory_store.get_all_for_prompt(task_id=self.task.id)
                if mem:
                    parts.append(f"\n{mem}")
        except Exception:
            pass
        return "\n".join(parts)

    async def _auto_commit(self):
        """任务完成后自动 git commit（默认关闭，需在设置里显式开启）。

        默认关闭的原因：`git add -A` 会把用户无关的改动（日志、密钥、node_modules）
        一起提交进他的仓库，属于越界行为。
        """
        if not getattr(settings, "auto_commit", False):
            return
        if not self.project_path:
            return
        try:
            import subprocess

            def _commit():
                r = subprocess.run(["git", "status", "--porcelain"], cwd=str(self.project_path),
                                   capture_output=True, text=True, timeout=5)
                if not r.stdout.strip():
                    return None
                subprocess.run(["git", "add", "-A"], cwd=str(self.project_path),
                               capture_output=True, timeout=10)
                msg = f"pomeloz: {self.task.title[:60]}" if self.task else "pomeloz: auto commit"
                subprocess.run(["git", "commit", "-m", msg], cwd=str(self.project_path),
                               capture_output=True, timeout=10)
                return msg

            msg = await asyncio.to_thread(_commit)
            if msg:
                logger.info("[auto-commit] done: %s", msg)
        except Exception:
            pass

    async def _auto_extract_memory(self):
        """任务结束后的记忆提取 - 让模型自己决定，不靠关键词猜"""
        # 模型已经通过 save_note 工具主动记忆重要信息，这里不再做粗糙的关键词提取
        pass

    def _load_task(self, task_id: str) -> Optional[TaskState]:
        """从磁盘加载任务状态 - 用于断点续传"""
        state_file = settings.data_dir / "tasks" / f"{task_id}.json"
        if state_file.exists():
            try:
                with open(state_file, "r", encoding="utf-8") as f:
                    return TaskState.from_dict(json.load(f))
            except Exception:
                return None
        return None

    def pause(self):
        """暂停任务"""
        if self.task:
            self.task.status = "paused"
            self._save_state()

    def resume(self):
        """继续任务"""
        if self.task and self.task.status == "paused":
            self.task.status = "running"
            self._save_state()

    def _close_unfinished_tool_calls(self):
        """取消时给还没返回结果的 tool_call 补一条「已取消」结果。

        否则磁盘里只留下带 tool_calls 的旁白 assistant，重进历史时既没有工具卡片，
        这段旁白还会被当成最终回答，操作栏又会跑到半截任务下面。
        """
        if not self.task:
            return
        msgs = self.task.messages
        answered = {
            (m.get("tool_call_id") or m.get("_id"))
            for m in msgs if m.get("role") == "tool"
        }
        for m in list(msgs):
            if m.get("role") != "assistant" or not m.get("tool_calls"):
                continue
            for tc in m["tool_calls"]:
                tid = tc.get("id") or tc.get("tool_call_id")
                if not tid or tid in answered:
                    continue
                name = tc.get("function", {}).get("name", "")
                msgs.append({
                    "role": "tool",
                    "tool_call_id": tid,
                    "content": "任务已取消，未完成这次提问。" if name == "ask_user"
                               else "任务已取消，这次工具调用没有执行完。",
                    "ok": False,
                    "cancelled": True,
                })
                answered.add(tid)

    def cancel(self):
        """标记任务已取消并落盘。

        取消信号由外层 asyncio.Task.cancel() 注入；就算生成器被立刻关掉，
        这里先把磁盘状态写对，历史列表/断线恢复时就不会一直挂着「进行中」。
        """
        self._cancelled = True
        if self.task:
            self.task.status = "cancelled"
            self.task.current_step = "已取消"
            self._close_unfinished_tool_calls()
            self._save_state(force=True)

    @staticmethod
    def reconcile_orphan_tasks() -> int:
        """启动时对账：进程已经没了，磁盘上却还写着 running 的任务，标成 interrupted。

        不这样做，手机历史里会永远挂着「进行中」，点进去却什么都不动。
        只改 status，不动 updated_at —— 不能让重启把历史顺序打乱。
        """
        tasks_dir = settings.data_dir / "tasks"
        if not tasks_dir.exists():
            return 0
        fixed = 0
        for f in tasks_dir.glob("*.json"):
            if f.name.endswith(".meta.json"):
                continue
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                continue
            if data.get("status") != "running":
                continue
            data["status"] = "interrupted"
            data["current_step"] = "进程已重启，任务中断"
            try:
                tmp = f.with_suffix(".json.tmp")
                tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
                tmp.replace(f)
                fixed += 1
            except Exception as e:
                logger.warning("对账任务 %s 失败: %s", f.name, e)
        return fixed

    @staticmethod
    def _task_summary(data: dict) -> dict:
        """任务摘要：历史列表只读这个，不把整份消息/事件流水都解析一遍。"""
        return {
            "id": data.get("id"),
            "title": data.get("title"),
            "status": data.get("status"),
            "progress": data.get("progress", 0),
            "created_at": data.get("created_at"),
            "updated_at": data.get("updated_at"),
            "project_path": data.get("project_path"),
        }

    @staticmethod
    def _write_task_meta(task_id: str, data: dict):
        """写任务摘要 sidecar，失败不影响主任务文件。调用方持锁或允许容错。"""
        try:
            tasks_dir = settings.data_dir / "tasks"
            tasks_dir.mkdir(parents=True, exist_ok=True)
            meta_file = tasks_dir / f"{task_id}.meta.json"
            tmp = tasks_dir / f"{task_id}.meta.json.tmp"
            tmp.write_text(
                json.dumps(MainAgent._task_summary(data), ensure_ascii=False),
                encoding="utf-8",
            )
            os.replace(tmp, meta_file)
        except Exception as e:
            logger.debug("写任务摘要失败 %s: %s", task_id, e)

    @staticmethod
    def list_tasks() -> list[dict]:
        """列出所有任务：优先读 meta sidecar，旧任务首次读取时自动补齐摘要。"""
        tasks_dir = settings.data_dir / "tasks"
        if not tasks_dir.exists():
            return []
        tasks = []
        for f in tasks_dir.glob("*.json"):
            if f.name.endswith(".meta.json"):
                continue
            try:
                task_mtime = f.stat().st_mtime
                meta_file = tasks_dir / f"{f.stem}.meta.json"
                summary = None
                if meta_file.is_file() and meta_file.stat().st_mtime >= task_mtime:
                    summary = json.loads(meta_file.read_text(encoding="utf-8"))
                if not isinstance(summary, dict) or not summary.get("id"):
                    with open(f, "r", encoding="utf-8") as fp:
                        data = json.load(fp)
                    summary = MainAgent._task_summary(data)
                    MainAgent._write_task_meta(f.stem, data)
                tasks.append(summary)
            except Exception:
                continue
        return sorted(tasks, key=lambda x: x.get("updated_at", 0), reverse=True)

    @staticmethod
    def load_task(task_id: str) -> dict | None:
        """加载单个任务的完整消息（静态方法，供 REST API 调用）"""
        tasks_dir = settings.data_dir / "tasks"
        task_file = tasks_dir / f"{task_id}.json"
        if not task_file.exists():
            return None
        try:
            with open(task_file, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return None
