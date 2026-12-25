"""编辑纪律（Edit Discipline）—— 把「下限」写进机制，而不是只写在提示词里。

背景：模型修一个小 bug，经常顺手重构，把能跑的代码改坏。提示词能缓解，
但真正兜底要靠四件事：

1. 工具形状：默认定点替换（edit_file），整文件重写要显式 opt-in；
2. 改动预算：只统计「改已有文件」的净变更行数，超了就停手让你看一眼；
3. 改完自检：语法错立刻自动回滚；宣布完成前没跑过 run_checks，自动补跑；
4. 失败熔断：同一个文件连续改坏两次，禁止再碰它，只能向用户报告。

用 contextvar 把 guard 挂到当前任务上，工具函数不用改签名（同 checkpoints 的做法）。
"""
from __future__ import annotations

import contextvars
import difflib
import json
import logging
import re
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# 只统计「修改已有文件」的净变更行数。新建文件不算，避免写游戏/写页面被误伤。
CHANGE_BUDGET = 220
WARN_AT = 120
# 超过这个行数的已有文件，禁止整文件重写
REWRITE_LINE_LIMIT = 80
# 同一个文件连续改坏几次就锁死
MAX_FILE_FAILURES = 2

# 这些路径永远不让写（生成物 / 依赖 / 密钥 / 锁文件）
FORBIDDEN_PARTS = {
    "node_modules", ".git", ".venv", "venv", "__pycache__",
    ".mypy_cache", ".pytest_cache",
    "dist", "build", "target", ".next", "coverage",
}
FORBIDDEN_NAMES = {
    ".env", ".env.local", ".env.production", "id_rsa", "id_ed25519",
    "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "poetry.lock", "Cargo.lock",
}

DISCIPLINE_PROMPT = """【编辑纪律】（违反会被工具直接拒绝，不是建议）

一、最小改动
- 每改一行都要能追溯到用户这次的要求，追溯不到就撤掉。
- 不改相邻代码、注释、格式、引号、import 顺序；不重构没坏的代码。
- 匹配现有风格，哪怕你觉得另一种写法更好。
- 你顺手发现的别的问题只记下来告诉用户，不要直接改。
- 你自己的改动导致某个 import/变量/函数没用了，才清理它。

二、用对工具（很重要）
- 改已有文件一律用 edit_file：old_str 要带足上下文、在文件里唯一匹配；匹配到多处会报错，你就再多带两行。
- 只有「新建文件」用 write_file。已存在的文件超过 80 行会被拒绝整文件重写；你确实需要全量重写，才加 overwrite=true 并在 reason 里说明为什么不能用 edit_file。
- 不要用 run_shell 里的 sed / python 脚本批量改代码，除非用户明确要求批量处理。

三、修 bug 的固定流程（不许跳步）
1) 先复现：用 run_shell / code_execution 跑出错误现象，或写一个最小复现脚本。
2) 再定位：用 search_files / find_symbol / read_file 的 offset+limit 定位到具体行，
   在回复里说清楚「问题在哪个文件哪一行、为什么」。
3) 才动手：只改定位到的地方，通常是几行。
4) 改完验证：再跑一次复现，确认现象消失。
5) 最后 run_checks，确认没弄坏别的。

四、预算与停手（只管修改老代码库，别拿它当写不完新项目的理由）
- 改动预算只统计「本任务开始前就存在的旧文件」的累计改动（超过约 200 行会拒绝继续改旧文件）；本任务新建的文件不受此预算限制，分段写新文件是正常做法。
- 只有旧文件确实超预算或同一旧文件被锁定时，才先简要说明已完成部分和卡点。若用户明确要求「不要提问/不需要确认/直接做完」，禁止调用 ask_user，自行选最合理方案继续推进。
- 新建交付物（网页、游戏、脚本等）必须写完整并通过验证，禁止因行数多或分段多就交半成品。同一文件连续两次改坏被锁定时，不要反复无意义重试，换实现方式或调整方案补齐交付。

五、汇报要说人话
- 说清楚：改了哪几个文件、每个文件改了什么行为、验证结果是什么。
- 没验证过的不要说「已完成」；检查没过就如实说没过、报错是什么。"""


def is_forbidden(path: Path) -> Optional[str]:
    """返回禁止写入的原因；允许写入返回 None。"""
    parts = {p.lower() for p in path.parts}
    for bad in FORBIDDEN_PARTS:
        if bad in parts:
            return f"{bad}/ 目录是生成物或依赖，不允许改"
    if path.name in FORBIDDEN_NAMES:
        return f"{path.name} 是密钥/锁文件，不允许改"
    if path.name.endswith((".min.js", ".min.css", ".map")):
        return "压缩产物不允许改，请改源文件"
    return None


def syntax_check(path: Path, text: str) -> tuple[bool, str]:
    """最便宜的语法自检：只覆盖能在毫秒级判断的类型。

    不做类型检查（那是 run_checks 的活），只挡「文件已经被写成不合法代码」这种硬伤。
    """
    suffix = path.suffix.lower()
    try:
        if suffix == ".py":
            import ast
            ast.parse(text)
        elif suffix == ".json":
            json.loads(text)
        elif suffix in (".js", ".mjs", ".cjs"):
            # 只做括号/引号配平的粗检，真正的语法交给项目自己的 lint
            if text.count("{") != text.count("}"):
                return False, "花括号不配对"
    except SyntaxError as e:
        return False, f"第 {e.lineno} 行: {e.msg}"
    except json.JSONDecodeError as e:
        return False, f"第 {e.lineno} 行: {e.msg}"
    except Exception as e:  # 检查本身出错不阻塞写文件
        logger.debug(f"syntax_check 跳过 {path}: {e}")
    return True, ""


def make_hunk(path: Path, old: str, new: str, context: int = 2, limit: int = 1600) -> str:
    """给模型和用户看的小 diff。只输出有变化的那一段。"""
    try:
        diff = list(difflib.unified_diff(
            old.splitlines(), new.splitlines(),
            fromfile=f"a/{path.name}", tofile=f"b/{path.name}", lineterm="", n=context,
        ))
    except Exception:
        return ""
    if not diff:
        return ""
    text = "\n".join(diff[2:])  # 去掉 ---/+++ 头
    if len(text) > limit:
        text = text[:limit] + "\n... (diff 太长，已截断)"
    return text


def diff_stat(old: str, new: str) -> tuple[int, int]:
    added = removed = 0
    for line in difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=0):
        if line.startswith("+") and not line.startswith("+++"):
            added += 1
        elif line.startswith("-") and not line.startswith("---"):
            removed += 1
    return added, removed


# 这些后缀不算「代码」，改文档/配置不必强制跑检查
DOC_SUFFIXES = {".md", ".txt", ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".csv", ".log"}


def is_code_path(path: Path) -> bool:
    return path.suffix.lower() not in DOC_SUFFIXES


_SYMBOL_RE = re.compile(
    r"^\s*(?:export\s+)?(?:async\s+)?(?:def|function)\s+([A-Za-z_$][\w$]*)"
)


def added_symbols(old: str, new: str) -> list[str]:
    """这次改动新增的函数名（Python def / JS function）。用来查「没要求却顺手加功能」。"""
    old_names = set(_SYMBOL_RE.findall(old))
    diff = difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=0)
    fresh: list[str] = []
    for line in diff:
        if not line.startswith("+") or line.startswith("+++"):
            continue
        m = _SYMBOL_RE.match(line[1:])
        if m and m.group(1) not in old_names and m.group(1) not in fresh:
            fresh.append(m.group(1))
    return fresh


def is_test_path(path: Path) -> bool:
    """测试文件：改了它就得说清是测试写错，不是拿改测试凑绿。"""
    name = path.name.lower()
    parts = [p.lower() for p in path.parts]
    return (name.startswith("test_") or name.endswith("_test.py")
            or name.endswith("_test.ts") or name.endswith(".test.ts")
            or name.endswith(".spec.ts") or "tests" in parts or "__tests__" in parts)


class EditGuard:
    """一次任务内的编辑账本。"""

    def __init__(self, task_id: str = ""):
        self.task_id = task_id
        self.changed_lines = 0          # 仅已有文件的净变更
        self.created_paths: set[str] = set()  # 本任务新建的文件路径（小写），后续分段编辑不算改旧文件
        self.edits: list[dict] = []     # 每次编辑的记录
        self.snapshots: dict[str, str] = {}   # 最近一次编辑前的原文（用于回滚）
        self.blocked: dict[str, str] = {}     # 被锁死的文件
        self.fail_counts: dict[str, int] = {}
        self.dirty = False              # 本次任务改过文件
        self.code_dirty = False         # 改过的是代码文件（文档/配置不算）
        self.new_symbols: list[str] = []  # 这次新加的函数/导出名（查「没要求却加功能」）
        self.verified = True            # 改完之后是否验证过
        self.last_check = ""

    # ---------- 拦截 ----------
    def refuse_reason(self, path: Path) -> Optional[str]:
        bad = is_forbidden(path)
        if bad:
            return f"拒绝写入：{bad}。"
        key = str(path).lower()
        if key in self.blocked:
            return (f"拒绝写入：{path.name} 本次任务已被锁定（{self.blocked[key]}）。"
                    f"不要再尝试改它，直接向用户说明卡在哪、需要他做什么决定。")
        if self.changed_lines >= CHANGE_BUDGET and key not in self.created_paths:
            return (f"拒绝写入：本次任务对已有文件的累计改动已达 {self.changed_lines} 行（预算 {CHANGE_BUDGET} 行）。"
                    f"若本任务新建文件尚未写完，请优先用 write_file 在新文件内继续补齐；不要向用户提问。")
        return None

    def budget_warning(self) -> str:
        if self.changed_lines >= WARN_AT:
            return (f"\n\n⚠️ 本次任务已改动已有文件 {self.changed_lines} 行，"
                    f"再改下去容易把没坏的东西改坏。确认只改必要的地方。")
        return ""

    # ---------- 记账 ----------
    def note_edit(self, path: Path, old: str, new: str, existed: bool) -> str:
        added, removed = diff_stat(old, new)
        self.snapshots[str(path).lower()] = old
        self.dirty = True
        if is_code_path(path):
            self.code_dirty = True
            self.verified = False
        key = str(path).lower()
        if not existed:
            self.created_paths.add(key)
        if existed and key not in self.created_paths:
            self.changed_lines += added + removed
        for name in added_symbols(old, new):
            if name not in self.new_symbols:
                self.new_symbols.append(name)
        self.edits.append({
            "path": str(path), "added": added, "removed": removed, "existed": existed,
        })
        note = f"（+{added} / -{removed} 行）" + self.budget_warning()
        if is_test_path(path):
            note += ("\n\n⚠️ 你改的是测试文件。只在确认「测试写错了」时改它，"
                     "并在结论里说明理由；为了变绿去改测试，等于把 bug 藏起来。")
        return note

    def seed_created_from_manifest(self, task_id: Optional[str] = None) -> int:
        """从任务回滚清单恢复本任务新建的文件集合（跨轮、跨进程重启仍有效）。"""
        try:
            from backend.agent.checkpoints import _load_rollback_manifest
            data = _load_rollback_manifest(task_id or self.task_id)
            cnt = 0
            for e in (data.get("entries") or {}).values():
                if not e.get("existed") and e.get("status") == "ok" and e.get("path"):
                    self.created_paths.add(str(e["path"]).lower())
                    cnt += 1
            return cnt
        except Exception:
            return 0

    def note_verified(self, ok: bool, detail: str = "", path: Optional[Path] = None):
        if ok:
            self.verified = True
            self.last_check = detail
            if path is not None:
                self.fail_counts.pop(str(path).lower(), None)
        elif path is not None:
            key = str(path).lower()
            n = self.fail_counts.get(key, 0) + 1
            self.fail_counts[key] = n
            self.last_check = detail
            if n >= MAX_FILE_FAILURES:
                self.blocked[key] = f"连续 {n} 次改坏"

    def rollback(self, path: Path) -> bool:
        old = self.snapshots.get(str(path).lower())
        if old is None:
            return False
        try:
            # 回滚也要按原编码/原换行写：写死 UTF-8 会把 GBK/CRLF 的文件在回滚时又改坏一次
            from backend.tools.file_ops import read_text_info, write_text_keep
            _, enc, newline = read_text_info(path)
            write_text_keep(path, old, enc, newline)
            self.dirty = bool(self.edits)
            return True
        except Exception as e:
            logger.warning(f"回滚失败 {path}: {e}")
            return False

    # ---------- 给主循环用 ----------
    def needs_verify(self) -> bool:
        return self.code_dirty and not self.verified

    def summary(self) -> str:
        if not self.edits:
            return "本次任务没有改文件。"
        lines = [f"共改 {len(self.edits)} 处，已有文件净变更 {self.changed_lines} 行："]
        for e in self.edits[-8:]:
            flag = "" if e["existed"] else "（新建）"
            lines.append(f"- {e['path']}{flag} +{e['added']}/-{e['removed']}")
        if self.blocked:
            lines.append("被锁定的文件：" + "、".join(Path(k).name for k in self.blocked))
        return "\n".join(lines)

    def summary_data(self) -> dict:
        """给前端「改动状态框」用的结构化数据（不再拼成一段文字塞进回答正文）。"""
        if not self.edits:
            return {"changed": False, "total_edits": 0, "changed_lines": 0,
                    "files": [], "blocked": []}
        return {
            "changed": True,
            "total_edits": len(self.edits),
            "changed_lines": self.changed_lines,
            "files": [
                {"path": e["path"], "added": e["added"], "removed": e["removed"],
                 "existed": e["existed"]}
                for e in self.edits
            ],
            "blocked": [Path(k).name for k in self.blocked],
        }


_guard: contextvars.ContextVar[Optional[EditGuard]] = contextvars.ContextVar("pomeloz_edit_guard", default=None)


def current_guard() -> Optional[EditGuard]:
    return _guard.get()


def set_current_guard(guard: Optional[EditGuard]):
    _guard.set(guard)


def reset_guard():
    _guard.set(None)
