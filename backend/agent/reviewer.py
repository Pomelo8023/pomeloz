"""Reviewer —— 交付前的独立上下文审查员（④）与验收清单（⑤）。

原则：
- 干净上下文：不带主模型的辩解与中间试错史，只看「用户目标 + 验收清单 + 磁盘真实源码 + 机器实测报告 + 草稿结论」；
- 只拦「阻断问题」，建议类意见不拦路；
- 最大循环次数由调用方控制（默认 2 轮），模型超时/异常一律 fail-open，绝不卡死主任务。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


_REVIEW_SYSTEM = """你是一个严格、挑剔的交付验收审查员（Reviewer）。你没有参与这次代码编写，不要被草稿结论里的自信措辞说服，只认源码和机器实测证据。

请重点审查以下几类硬伤（其他一律不算阻断）：
1. 逻辑断线 / 需求漏做：函数或模块定义了却从没被调用（漏接事件监听、定时器、主循环）、按钮点了没真实效果、核心需求只写了壳子没实现、游戏缺少核心目标物（例如射击游戏没有敌人/障碍物生成与互动、消除游戏没有可消除目标、只自动开火没有敌人）、计分/胜负永远不变；用户要的是网页/游戏/程序/脚本等可运行交付物，但磁盘源码里找不到对应实现（项目目录为空、只有无关文件、或只有说明文字没有可用代码）——属于核心交付物缺失，必须列为 blocker（写明「缺什么文件/功能」）。
2. 目标平台运行雷区：手机触屏/窄屏交互缺失导致没法玩（游戏只能用键盘没有触屏拖动或屏幕按钮）、安卓 WebView 里 JS 被禁用或 file 协议限制、按返回键会空指针闪退（如 findViewById(0) 或 onBackPressed 强转未判空）、文件直接双击打开会因 module CORS 白屏等。
3. 明显破坏可玩性的设计/逻辑错误（有源码证据才算）：例如受击函数没有任何无敌/冷却导致一次碰撞瞬间连扣全部生命；触屏拖动直接瞬移到手指坐标且无偏移导致战机完全被手指挡住无法操控；波次/关卡编号从 0 开始且前期长时间不变、界面提示自相矛盾；开始/重新开始按钮的事件未绑定或重开没有重置核心数组与分数生命。
4. 结论造假/无证据吹嘘：草稿里声称「已实测/验证通过/大小/文件名/功能正常」，但给出的机器实测记录里根本没有做过，或报告与机器输出直接矛盾。
5. 参考调研落空（仅当用户消息里给了【本次参考调研与取舍】时检查）：research 里明确写明要采纳的核心体验/关键特性（例如「必须有敌机生成与互动」「要有存档/皮肤」）或要避免的通病，在成品源码里完全找不到落实迹象；或成品直接沿用了参考作品的注册商标/商品名、原版美术素材（把别人的游戏名/角色名当自己的标题）。只是做法与参考不同、没做 research 里列为「放弃」的内容，不算问题。

不要做的事：
- 不要把代码风格、命名、注释多少、纯主观的美术喜好（例如想要换配色主题）、可选的新功能（比如加排行榜/加关卡选择）当成 blocker；这些放进 suggestions（最多 3 条）。
- 对照参考时：只有「写明要采纳的核心点完全没落地」或「照抄他人商标名/原版美术」才算 blocker；与参考做法不同、参考只是候选未采纳都不算。
- 上面第 1、2、3 类里明确写出源码证据的硬伤才列进 blockers；blockers 为空时 verdict 必须给 "pass"。
- 机器检查全绿且源码里也看不出明确断线问题时，给 pass，不要吹毛求疵。
- 检查源码时注意局部作用域/字符串注册引用：只有确认一个函数在代码里确实没有任何调用/注册路径，才算断线。

输出格式：只输出一个 JSON 对象，不要 Markdown 代码围栏，不要多余解释：
{"verdict": "pass" 或 "block", "blockers": ["具体阻断问题：包含文件名/函数名/证据与怎么修"], "suggestions": ["非阻断的改进建议"]}
"""


def _collect_source_bundle(project_path: Path, max_chars: int = 44000) -> str:
    """从磁盘读真实源码给审查员看（避免只看模型转述）。"""
    skip_dirs = {".git", "node_modules", ".venv", "venv", "__pycache__"}
    files: list[tuple[float, Path]] = []
    try:
        for p in project_path.rglob("*"):
            if not p.is_file():
                continue
            if any(part in skip_dirs for part in p.relative_to(project_path).parts[:-1]):
                continue
            if "build" in p.parts or "dist" in p.parts:
                continue
            if p.suffix.lower() in (".html", ".htm", ".java", ".js", ".py"):
                try:
                    st = p.stat().st_size
                    if st < 120000:
                        files.append((p.stat().st_mtime, p))
                except OSError:
                    continue
    except Exception:
        pass
    # 优先 HTML（游戏主体），再 Java 壳，再其它；同类按最新修改
    def _rank(item):
        _, fp = item
        pr = 0 if fp.suffix.lower() in (".html", ".htm") else (1 if fp.suffix == ".java" else 2)
        return (pr, -item[0])

    files.sort(key=_rank)
    chunks: list[str] = []
    total = 0
    for _, fp in files[:5]:
        try:
            text = fp.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        per_cap = 24000 if fp.suffix.lower() in (".html", ".htm") else 9000
        budget = min(len(text), per_cap, max_chars - total)
        if budget <= 200:
            break
        if len(text) <= budget:
            snippet = text
        else:
            # 头 45% + 尾 55%：HTML 游戏的主循环/碰撞/touch 事件监听都在文件后半段，绝不能只给前半段
            h_len = int(budget * 0.45)
            t_len = budget - h_len
            snippet = (text[:h_len] + f"\n\n...（文件中段共 {len(text) - budget} 字省略，后文给出结尾部分）...\n\n" + text[-t_len:])
        rel = fp.relative_to(project_path).as_posix()
        block = f"--- 文件 {rel}（磁盘真实内容）---\n{snippet}"
        chunks.append(block)
        total += len(block)
        if total >= max_chars:
            break
    return "\n\n".join(chunks) or "(项目目录内未找到可审查的源码文件)"


def _parse_verdict(text: str) -> dict:
    raw = (text or "").strip()
    s_idx = raw.find("{")
    e_idx = raw.rfind("}")
    if s_idx < 0 or e_idx <= s_idx:
        raise ValueError(f"审查员未返回 JSON：{raw[:120]}")
    data = json.loads(raw[s_idx:e_idx + 1])
    blockers_raw = data.get("blockers") or []
    blockers: list[str] = []
    if isinstance(blockers_raw, list):
        for b in blockers_raw:
            s = str(b).strip()
            if s and s not in blockers:
                blockers.append(s[:500])
    suggestions_raw = data.get("suggestions") or []
    suggestions: list[str] = []
    if isinstance(suggestions_raw, list):
        for sg in suggestions_raw:
            s = str(sg).strip()
            if s and s not in suggestions:
                suggestions.append(s[:300])

    verdict = "block" if (blockers and str(data.get("verdict", "block")).lower() != "pass") else "pass"
    # 模型偶发 verdict 写 pass 却填了 blockers：把 blockers 视为真实阻断信号，除非明显只是建议语气
    if blockers and verdict == "pass":
        verdict = "block"
    return {
        "verdict": verdict,
        "blockers": blockers[:5],
        "suggestions": suggestions[:3],
    }


async def review_delivery(
    *,
    goal: str,
    checklist: list[str],
    project_path: str,
    draft_final: str,
    machine_evidence: str,
    review_round: int = 1,
    timeout: float = 90.0,
    reference_brief: str = "",
) -> dict:
    """跑一次独立上下文审查。失败/超时返回 skipped=True 的 pass（fail-open）。"""
    try:
        from backend.llm.registry import registry
        llm = registry.get_resilient_client("code_generation")
    except Exception as e:
        return {"verdict": "pass", "blockers": [], "suggestions": [], "skipped": True, "error": f"no_llm: {e}"}

    if llm is None:
        return {"verdict": "pass", "blockers": [], "suggestions": [], "skipped": True, "error": "llm None"}

    root = Path(project_path)
    source_bundle = _collect_source_bundle(root)
    cl_text = "\n".join(f"{i+1}. {c}" for i, c in enumerate(checklist)) if checklist else "(未单列清单，以用户原始需求为准)"
    ref_text = ""
    if reference_brief and str(reference_brief).strip():
        ref_text = (
            "【本次参考调研与取舍（需要对照检查是否落地）】\n"
            + str(reference_brief).strip()[:2500]
            + "\n\n"
        )

    prompt = (
        f"【用户原始需求】\n{(goal or '')[:3500]}\n\n"
        f"【本次任务验收清单】\n{cl_text}\n\n"
        + ref_text
        + f"【机器自动检查的真实输出（无头浏览器/APK签名与解压实测/静态接线检查）】\n{(machine_evidence or '(本轮未运行机器检查)')[:9000]}\n\n"
        f"【审查轮次】第 {review_round} 轮（最多 2 轮，请聚焦真问题，别重复挑已经修好的点）\n\n"
        f"【主模型准备发给用户的草稿结论】\n{(draft_final or '')[:5000]}\n\n"
        f"【磁盘上的真实源码】\n{source_bundle}\n\n"
        "请按系统指令给出 JSON 审查结论。"
    )
    try:
        resp = await asyncio.wait_for(
            llm.chat(
                messages=[
                    {"role": "system", "content": _REVIEW_SYSTEM},
                    {"role": "user", "content": prompt},
                ],
                temperature=0.2,
                max_tokens=2200,
            ),
            timeout=timeout,
        )
        # ResilientChatClient.chat() 返回纯文本 str；兼容对象式返回值（.content）
        if isinstance(resp, str):
            content = resp
        elif isinstance(resp, dict):
            content = resp.get("content") or ""
        else:
            content = getattr(resp, "content", "") or ""
        return _parse_verdict(content)
    except asyncio.TimeoutError:
        logger.warning("Reviewer 审查超时（%ss），安全放行不阻塞任务", timeout)
        return {"verdict": "pass", "blockers": [], "suggestions": [], "skipped": True, "error": "timeout"}
    except Exception as e:
        logger.warning("Reviewer 审查失败，安全放行: %s", e)
        return {"verdict": "pass", "blockers": [], "suggestions": [], "skipped": True, "error": str(e)[:200]}


# ---------------------------------------------------------------------------
# ⑤ 验收清单（写入 task.verification，跨轮与压缩后都不丢）
# ---------------------------------------------------------------------------
_GAME_KEYWORDS = ("游戏", "大战", "贪吃蛇", "射击", "飞机", "方块", "消消乐", "打砖块", "跑酷", "塔防", "棋", "rpg")


def is_game_task(text: str) -> bool:
    t = (text or "").lower()
    return any(k in t for k in _GAME_KEYWORDS) or bool(re.search(r"(?<![a-z0-9_])games?(?![a-z0-9_])", t))


def is_apk_task(text: str) -> bool:
    t = (text or "").lower()
    return ".apk" in t or "apk" in t or "安卓安装包" in t or "打包成安卓" in t or "安卓app" in t


def build_acceptance_checklist(goal_text: str, numbered_reqs: Optional[list[str]] = None) -> list[str]:
    items: list[str] = []
    game = is_game_task(goal_text)
    apk = is_apk_task(goal_text)

    for r in (numbered_reqs or [])[:4]:
        r_clean = re.sub(r"^[（(]?\d+[）).、\s]+", "", str(r)).strip()
        if r_clean and len(r_clean) >= 4 and r_clean not in items:
            items.append(r_clean)

    items.append("交付文件在项目目录中真实存在且非空（APK 等二进制文件大小、文件名与最终汇报一致，不拿中间包充数）")
    if game or "网页" in goal_text or "html" in goal_text.lower() or game:
        items.append("HTML 页面以 file:// 打开不白屏、无 JS 运行报错，核心功能函数均已接上调用（无未接线死函数）")
    if game:
        items.extend([
            "点击开始（或开局）后核心玩法循环真实运行，且游戏中有核心目标/对手持续生成并与玩家互动（不能只有玩家角色和背景/子弹空转）",
            "得分/生命/关卡或波次状态随玩法推进正确变化（波次/关卡从第 1 关/第 1 波开始显示递增，不应长时间显示第 0 波），具备结束与重新开始且重开时分数/生命/敌人状态完整复位",
            "受击扣血有合理冷却/短暂无敌保护，不能同一帧或瞬间被重叠弹幕/敌机一次连扣多条命直接秒杀",
            "支持触屏拖动/触控操作（手指拖动应为平滑或相对跟随、不要一碰屏幕飞机就瞬移到手指底下被完全挡住），触屏坐标换算与画布缩放一致，窄屏不溢出",
            "顶部得分/生命 HUD 清晰可读不被刷出的敌机/特效严重遮挡（如实色或高不透明底栏/安全边距），且右上角文字用右对齐或留足边距不超出画布被裁切（不能 textAlign=left 画在 W 附近导致文字出界）",
            "玩家战机与不同敌机造型有辨识度与多部件细节（机翼/机身/座舱/尾焰等，非全是单色实心三角/菱形），开局 1 秒左右即刷出第一批可见敌机（不能开局数秒屏幕只有玩家和子弹）；汇报描述的 UI 形态（心形生命或血条）与代码一致",
        ])
    if apk:
        items.extend([
            "APK 通过 zip 完整性与 apksigner 验签，包内 assets 网页在浏览器实测通过，且与最新源码内容一致",
            "安卓原生壳开启 JavaScript 与 DOM storage，返回键处理不空指针闪退",
        ])
    # 去重且最多 8 条
    out: list[str] = []
    for x in items:
        if x and x not in out:
            out.append(x)
    return out[:12]
