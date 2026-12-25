"""参考寻源（search_references）—— 创作类任务动手前先找同类开源参考。

为什么要有它：
- 做游戏 / 应用 / 工具 / 网页等「从零创作」任务，先看 2~4 个同类开源项目，能直接站到别人肩膀上：
  单选 1 个协议干净、能读懂的当「基座改造」，或多选 2~3 个「取长补短」只借玩法与设计，再自己实现。
- 只查代码托管站（GitHub 搜索接口），不去碰下载站 / 破解站，避免版权与安全风险。

硬约束：
- 排序分数完全由本地规则算出（协议、语言、体量、活跃度、星标），可单测、不依赖模型；
- 网络失败 / 限流一律转成可读说明返回（ReferenceSearchError → 文案），绝不抛异常：
  门禁把「调用过 search_references」当作已完成寻源尝试，断网时照样能走从零实现，不卡死任务。
"""
from __future__ import annotations

import logging
import os
import time
from typing import Optional
from urllib.parse import urlparse

import httpx

logger = logging.getLogger(__name__)

_GITHUB_SEARCH_URL = "https://api.github.com/search/repositories"
_ALLOWED_HOSTS = {"api.github.com", "github.com"}
# 未配置 GITHUB_TOKEN 时 GitHub 搜索接口只给约 10 次/分钟；这里留 1 次余量做本机节流，
# 超了就立刻返回可读的「限流」说明，不再白打请求（门禁仍把这次调用算作已寻源）。
_LOCAL_MIN_INTERVAL_WINDOW = 60.0
_LOCAL_MAX_CALLS_PER_WINDOW = 9
_recent_call_ts: list[float] = []

# 协议分档：ok 可借用代码；copyleft 只能参考或同协议开源；none 只看思路
_PERMISSIVE_LICENSES = {
    "MIT", "APACHE-2.0", "BSD-2-CLAUSE", "BSD-3-CLAUSE", "BSD-3-CLAUSE-CLEAR",
    "ISC", "0BSD", "UNLICENSE", "CC0-1.0", "ZLIB", "BSL-1.0", "ARTISTIC-2.0",
}
_COPYLEFT_HINTS = ("GPL", "AGPL", "LGPL", "EUPL", "CDDL", "MPL-2.0", "OSL-3.0")
_WEB_LANGS = {"HTML", "CSS", "JavaScript", "TypeScript", "Vue", "Svelte", "Astro"}
_WEB_TOPICS = {"html5", "canvas", "phaser", "pixi", "pixi.js", "webgl", "threejs", "three.js",
               "browser-game", "javascript-game", "html5-game", "vanilla-js"}

_KIND_HINTS = {
    "game": "game",
    "app": "app",
    "tool": "tool",
    "web": "web html",
    "any": "",
}


class ReferenceSearchError(Exception):
    """寻源失败（网络/限流/接口异常），文案直接给用户/模型看。"""


def _license_info(spdx_raw: Optional[str]) -> tuple[str, str, int]:
    """返回 (档位, 人话说明, 加分)。"""
    spdx = (spdx_raw or "").strip().upper()
    if spdx in ("NOASSERTION", "NONE", "UNKNOWN", ""):
        return "none", "❌ 未声明协议：只看思路，禁止复制代码", 2
    if spdx in _PERMISSIVE_LICENSES:
        return "ok", f"✅ {spdx}：可借用代码并改造（保留版权声明与许可文本）", 34
    if any(h in spdx for h in _COPYLEFT_HINTS):
        return "copyleft", f"⚠️ {spdx}：传染性协议，只能参考思路，或成品同样开源同协议", 16
    return "none", f"❓ {spdx}（非标准/需自行核对）：默认只看思路，不复制代码", 4


def _build_hint(language: str, topics: set[str]) -> tuple[str, int]:
    lang = (language or "").strip()
    low_topics = {str(t or "").strip().lower() for t in (topics or set())}
    # 只有语言本身就是 Web 系，或语言未知但 topics 明确是网页技术时，才算「Web 可直接试玩打包」；
    # Java/C++ 游戏仓库常带 game/canvas 这类 topics，不能误判成网页项目。
    if lang in _WEB_LANGS or (not lang and bool(low_topics & _WEB_TOPICS)):
        return "Web 前端：可直接 web_smoke_check 试玩 + build_web_apk 打包", 20
    if lang == "Python":
        return "Python：可当原型/算法参考（run_script 可运行），打包需另配工具", 8
    if lang in ("Java", "Kotlin"):
        return "Java/Kotlin：通常需 JDK / Android SDK 构建链，改造成本中等偏高", 4
    if lang in ("C#", "C++", "C", "Rust", "Go", "Swift", "Dart", "Lua", "GDScript"):
        return f"{lang}：需对应引擎/编译器（如 Unity/.NET、Gradle 等），先确认基线能构建再改", 2
    return "其他/未知语言：先读 README 确认构建方式，再决定是否当参考", 4


def _recency_points(pushed_at: str, now_ts: float) -> int:
    if not pushed_at:
        return 0
    try:
        ts = time.mktime(time.strptime(pushed_at[:10], "%Y-%m-%d"))
    except Exception:
        return 0
    days = (now_ts - ts) / 86400.0
    if days <= 365:
        return 10
    if days <= 730:
        return 5
    return 0


def score_reference(raw: dict, now_ts: Optional[float] = None) -> dict:
    """把 GitHub 仓库条目规整成候选并打分（0~100，纯本地规则，可复现）。"""
    now = time.time() if now_ts is None else now_ts
    lic_raw = raw.get("license") if isinstance(raw.get("license"), dict) else {}
    spdx = str(lic_raw.get("spdx_id") or "")
    lic_verdict, lic_note, lic_pts = _license_info(spdx)

    language = str(raw.get("language") or "")
    topics_raw = raw.get("topics") if isinstance(raw.get("topics"), list) else []
    topics = {str(t).strip().lower() for t in topics_raw if str(t).strip()}
    build_hint, build_pts = _build_hint(language, topics)

    try:
        size_kb = int(raw.get("size") or 0)
    except Exception:
        size_kb = 0
    if 40 <= size_kb <= 3000:
        size_pts, size_note = 14, ""
    elif size_kb < 40:
        size_pts, size_note = 6, "体量很小，参考价值有限"
    elif size_kb <= 8000:
        size_pts, size_note = 8, "体量中等偏大"
    else:
        size_pts, size_note = 2, "体量大，改造成本高"

    try:
        stars = int(raw.get("stargazers_count") or 0)
    except Exception:
        stars = 0
    if stars >= 500:
        star_pts = 12
    elif stars >= 50:
        star_pts = 9
    elif stars >= 5:
        star_pts = 6
    elif stars >= 1:
        star_pts = 3
    else:
        star_pts = 0

    rec_pts = _recency_points(str(raw.get("pushed_at") or ""), now)
    archived = bool(raw.get("archived"))
    fork = bool(raw.get("fork"))
    desc = str(raw.get("description") or "").strip()

    score = lic_pts + build_pts + size_pts + star_pts + rec_pts
    score += (2 if desc else 0) - (6 if archived else 0) - (6 if fork else 0)
    score = max(0, min(100, score))

    reasons: list[str] = []
    if lic_verdict == "ok":
        reasons.append("协议干净")
    elif lic_verdict == "copyleft":
        reasons.append("传染性协议")
    else:
        reasons.append("无协议/非标准")
    if build_pts >= 20:
        reasons.append("Web 可直接试玩打包")
    if star_pts >= 9:
        reasons.append(f"⭐{stars}")
    if rec_pts >= 10:
        reasons.append("近一年活跃")
    if size_note:
        reasons.append(size_note)
    if archived:
        reasons.append("已归档")
    if fork:
        reasons.append("fork 仓库")

    return {
        "full_name": str(raw.get("full_name") or "").strip(),
        "html_url": str(raw.get("html_url") or "").strip(),
        "description": desc[:200],
        "stars": stars,
        "language": language or "未知",
        "spdx": spdx or "无",
        "license_verdict": lic_verdict,
        "license_note": lic_note,
        "size_kb": size_kb,
        "pushed_at": str(raw.get("pushed_at") or "")[:10],
        "build_hint": build_hint,
        "score": score,
        "reasons": reasons,
    }


def _check_host(url: str) -> str:
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        host = ""
    if host not in _ALLOWED_HOSTS:
        raise ReferenceSearchError(f"只允许查询代码托管站（GitHub），拒绝访问其他来源：{host or url[:60]}")
    return url


def _queries_for(query: str, kind: str, tech: str) -> list[str]:
    """构造逐步退化的搜索语句（最多 4 条）：原句 → 去噪 → 取最靠前的关键词。

    真实模型常把一句话整段丢进来（「滑雪 滑雪大冒险 SkiFree 躲避障碍 计分 小游戏」），
    GitHub 搜索要求所有词都命中，整句基本必然 0 结果；所以没有结果时逐级退到短词再试。
    """
    q = " ".join(str(query or "").split())[:80]
    if not q:
        return []
    kind_hint = _KIND_HINTS.get((kind or "any").strip().lower(), "")
    tech_clean = " ".join(str(tech or "").split())[:30]
    out: list[str] = []

    def _add(*parts: str) -> None:
        seen: list[str] = []
        for p in parts:
            for tok in str(p or "").split():
                if tok not in seen:
                    seen.append(tok)
        s = " ".join(seen).strip()
        if s and s not in out:
            out.append(s)

    _add(q, kind_hint, tech_clean)
    # 第二条：去掉「帮我/做/一个/游戏」这类噪声词后的短词，提高中文查询召回
    noise = ("小游戏", "游戏", "帮我", "帮忙", "一个", "一款", "做", "写", "的")
    stripped = q
    for w in noise:
        stripped = stripped.replace(w, " ")
    stripped = " ".join(stripped.split())
    game_hint = "html5" if kind_hint == "game" else ""
    if stripped and stripped != q and len(stripped) >= 2:
        _add(stripped, game_hint, tech_clean)
    # 第三、四条：退到最靠前的两个关键词 + 类型词（实测「滑雪 game」「滑雪大冒险 game」都有召回；
    # 再叠 tech 如 html5 反而因为要求三词全中而 0 结果，所以这里的兜底不带 tech）
    tokens = [t for t in stripped.replace("，", " ").replace(",", " ").split() if len(t) >= 2]
    for tok in tokens[:2]:
        _add(tok, kind_hint)
    return out[:4]


async def _github_get(query: str, per_page: int = 8, timeout: float = 12.0) -> list[dict]:
    """请求 GitHub 仓库搜索接口。测试里 monkeypatch 这一层即可（不连外网）。"""
    _check_host(_GITHUB_SEARCH_URL)
    now = time.time()
    while _recent_call_ts and now - _recent_call_ts[0] > _LOCAL_MIN_INTERVAL_WINDOW:
        _recent_call_ts.pop(0)
    if len(_recent_call_ts) >= _LOCAL_MAX_CALLS_PER_WINDOW:
        raise ReferenceSearchError(
            "GitHub 搜索接口限流/拒绝（本机 1 分钟内已查询 "
            f"{len(_recent_call_ts)} 次，未配置 GITHUB_TOKEN 时每小时约 60 次）；稍等 1 分钟再寻源，或直接降级从零实现"
        )
    _recent_call_ts.append(now)
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "PomeloZ-reference-search",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    token = (os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    params = {"q": query, "sort": "stars", "order": "desc", "per_page": max(1, min(30, per_page))}
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            resp = await client.get(_GITHUB_SEARCH_URL, params=params, headers=headers)
    except Exception as e:  # 超时/断网/DNS 等
        raise ReferenceSearchError(f"网络不可用（{type(e).__name__}）") from e
    if resp.status_code == 200:
        try:
            data = resp.json()
        except Exception as e:
            raise ReferenceSearchError("GitHub 返回了无法解析的内容") from e
        items = data.get("items") if isinstance(data, dict) else []
        return [x for x in (items or []) if isinstance(x, dict)]
    if resp.status_code in (403, 429):
        raise ReferenceSearchError(
            f"GitHub 搜索接口限流/拒绝（HTTP {resp.status_code}；未配置 GITHUB_TOKEN 时每分钟约 10 次、每小时 60 次）")
    raise ReferenceSearchError(f"GitHub 搜索接口返回 HTTP {resp.status_code}")


async def find_references(query: str, kind: str = "any", tech: str = "", max_results: int = 4,
                          now_ts: Optional[float] = None) -> tuple[list[dict], str]:
    """寻源主流程：返回 (按适配分排序的候选列表, 错误说明)。失败不抛异常。"""
    try:
        limit = max(1, min(6, int(max_results)))
    except Exception:
        limit = 4
    queries = _queries_for(query, kind, tech)
    if not queries:
        return [], "缺少 query：请写玩法/功能关键词（例如「飞机大战 射击」「记账本」）"

    merged: dict[str, dict] = {}
    errors: list[str] = []
    for i, q in enumerate(queries):
        try:
            raw_items = await _github_get(q, per_page=max(8, limit * 2))
        except ReferenceSearchError as e:
            errors.append(str(e))
            # 已经被限流/拒绝了就别再拿后面的退化查询去撞墙，省额度、早返回
            if any(k in str(e) for k in ("限流", "403", "429")):
                break
            continue
        except Exception as e:  # 兜底：任何异常都不能让门禁卡死
            logger.warning("search_references 异常: %s", e)
            errors.append(f"寻源异常（{type(e).__name__}）")
            continue
        for raw in raw_items:
            item = score_reference(raw, now_ts=now_ts)
            name = item["full_name"]
            if not name:
                continue
            if name not in merged or item["score"] > merged[name]["score"]:
                merged[name] = item
        if merged:
            break  # 第一条查询有结果就不打第二条，省限流额度

    items = sorted(merged.values(), key=lambda x: (-x["score"], -x["stars"], x["full_name"]))[:limit]
    err = ""
    if not items:
        why = errors[0] if errors else f"没有搜到与「{query}」相近的开源仓库"
        err = why
    return items, err


def format_references(items: list[dict], query: str, error: str = "") -> str:
    """把候选渲染成模型可读文本（含使用规则）。"""
    if not items:
        return (
            f"寻源未找到可用参考（query=「{query[:60]}」）：{error or '无结果'}。\n"
            "降级做法：改用 web_search 查一下玩法/设计要点，或直接在 update_task_plan 的 research 里写明"
            "「参考来源：无合适开源参考（原因：…），走从零实现」后继续；不要卡在这里反复重试。"
        )
    lines = [f"寻源结果（来源：GitHub 开源仓库；query=「{query[:60]}」；共 {len(items)} 个候选，按适配度排序）："]
    for i, it in enumerate(items, 1):
        reason = ("；".join(it.get("reasons") or []))[:80]
        lines.append(
            f"{i}. [{it['score']}分] {it['full_name']}  ⭐{it['stars']} · {it['language']} · {it['license_note']} · "
            f"{it['size_kb']}KB · 最近更新 {it['pushed_at'] or '未知'}\n"
            f"   {it['html_url']}\n"
            f"   可构建提示：{it['build_hint']}\n"
            f"   简介：{it['description'] or '(无描述)'}\n"
            f"   得分理由：{reason or '—'}"
        )
    lines.extend([
        "",
        "【怎么用这些参考】",
        "- 单源改造：挑 1 个协议 ✅（MIT/Apache/BSD 等）且体量读得动的当「基座」，先原样跑通基线再动手改；",
        "- 多源取长：挑 2~3 个参考只抽「玩法/特性/交互」优点写成自己的清单，再自己实现，不整段拷贝代码；",
        "- 红线：⚠️ 传染性协议（GPL 等）只能参考思路或成品同协议开源；❌ 无协议只看思路、禁止复制代码；"
        "不用原作品的商标名、原版美术与关卡数据，成品要原创命名与素材；",
        "- 选完把结论写进 update_task_plan 的 research：参考来源(名字+链接+协议) / 采纳了谁的什么优点 / 放弃了什么 / 选基座还是从零；"
        "都不合适就写「无合适参考（原因：…），走从零实现」。",
    ])
    return "\n".join(lines)


async def search_references(query: str = "", kind: str = "any", tech: str = "", max_results: int = 4,
                            **kw) -> str:
    """（直接调用版本，无任务上下文）寻源并返回可读文本。"""
    items, err = await find_references(query, kind=kind, tech=tech, max_results=max_results)
    return format_references(items, query, err)


search_references.schema = lambda: {"type": "function", "function": {
    "name": "search_references",
    "description": (
        "参考寻源：按玩法/品类关键词在 GitHub 开源仓库里找 2~4 个同类参考（返回协议判定、适配分、语言体量、可构建提示）。"
        "做游戏/应用/工具/网页等创作任务动手前先调用一次；选中参考或决定从零后把「参考来源/采纳点/放弃点」写进 "
        "update_task_plan 的 research。搜不到或断网会返回说明，同样算已尝试，可继续走从零实现。"
    ),
    "parameters": {"type": "object", "properties": {
        "query": {"type": "string", "description": "玩法/功能关键词，中文英文都可以，如「飞机大战 射击」「记账本」「滑雪大冒险」"},
        "kind": {"type": "string", "enum": ["game", "app", "tool", "web", "any"],
                 "description": "类型：game 游戏 / app 应用 / tool 工具 / web 网页 / any 不限（默认 any）"},
        "tech": {"type": "string", "description": "可选：技术栈偏好，如 javascript / python / html5"},
        "max_results": {"type": "integer", "description": "返回候选数量 1~6，默认 4"},
    }, "required": ["query"]}}}