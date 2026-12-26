"""跨轮交付物追踪、代码接线扫描、汇报事实核对与 APK 验收。

设计原则：
- 所有硬门禁都给出「有证据的判断」，不把猜的当结论。
- 单测可直接调用本模块纯函数；不依赖全局 Agent 状态。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
import zlib
from pathlib import Path
from typing import Optional

# ---------------------------------------------------------------------------
# ① 静态逻辑接线检查：抓「函数写了但从来没调用」（本次 spawnEnemy 事故的根因）
# ---------------------------------------------------------------------------
_FUNC_DECL_RE = re.compile(
    r"(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\("
)
_ARROW_DECL_RE = re.compile(
    r"(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:\([^)\n]*\)|[A-Za-z_$][\w$]*)\s*=>"
)
_SCRIPT_BLOCK_RE = re.compile(r"<script\b([^>]*)>([\s\S]*?)</script>", re.I)

# 常见框架/生命周期入口、HTML 内联回调或导出模式，不作为「死函数」强拦
_IGNORE_FUNC_NAMES = {
    "main", "init", "onload", "onready", "setup", "create", "startGame",
}


def _strip_js_comments(code: str) -> str:
    """去掉 // 与 /* */ 注释，保留字符串字面量（HTML onclick / window['x'] 等引用也算引用）。"""
    out: list[str] = []
    i, n = 0, len(code)
    state = "code"  # code | sq | dq | tpl | line | block
    while i < n:
        ch = code[i]
        nxt = code[i + 1] if i + 1 < n else ""
        if state == "code":
            if ch == "/" and nxt == "/":
                state = "line"
                i += 2
                continue
            if ch == "/" and nxt == "*":
                state = "block"
                i += 2
                continue
            if ch == "'":
                state = "sq"
            elif ch == '"':
                state = "dq"
            elif ch == "`":
                state = "tpl"
            out.append(ch)
            i += 1
        elif state == "line":
            if ch == "\n":
                out.append("\n")
                state = "code"
            i += 1
        elif state == "block":
            if ch == "*" and nxt == "/":
                state = "code"
                i += 2
            else:
                if ch == "\n":
                    out.append("\n")
                i += 1
        else:  # sq / dq / tpl
            if ch == "\\":
                out.append(ch)
                if i + 1 < n:
                    out.append(code[i + 1])
                i += 2
                continue
            quote = {"sq": "'", "dq": '"', "tpl": "`"}[state]
            if ch == quote:
                state = "code"
            out.append(ch)
            i += 1
    return "".join(out)


def extract_inline_scripts(html: str) -> str:
    parts: list[str] = []
    for m in _SCRIPT_BLOCK_RE.finditer(html):
        attrs = m.group(1) or ""
        if re.search(r"\bsrc\s*=", attrs, re.I):
            continue
        if re.search(r"\btype\s*=\s*['\"](?:application/(?:json|ld\+json)|importmap)", attrs, re.I):
            continue
        parts.append(m.group(2))
    return "\n".join(parts)


def scan_js_uncalled_functions(html_or_js: str, is_html: bool = True) -> list[dict]:
    """返回「定义了但非注释代码里只出现 1 次（即定义处）」的具名函数列表。

    刻意保守：
    - 字符串字面量里的名字（如 window["foo"]、工具注册表）视为已引用，避免误杀；
    - 全 HTML 文本中出现 `onclick="foo()"` 之类内联属性引用也视为已引用；
    - 排除 main/init 等常见由外部加载机制触发的入口名。
    """
    raw_script = extract_inline_scripts(html_or_js) if is_html else html_or_js
    if not raw_script.strip():
        return []
    code = _strip_js_comments(raw_script)
    # HTML 属性里的内联事件（onclick="start()"）算引用
    html_outside_scripts = _SCRIPT_BLOCK_RE.sub(" ", html_or_js) if is_html else ""
    names: list[str] = []
    for m in _FUNC_DECL_RE.finditer(code):
        names.append(m.group(1))
    for m in _ARROW_DECL_RE.finditer(code):
        names.append(m.group(1))

    found: list[dict] = []
    seen: set[str] = set()
    for name in names:
        if name in seen or name in _IGNORE_FUNC_NAMES:
            continue
        seen.add(name)
        refs = len(re.findall(r"(?<![\w$])" + re.escape(name) + r"(?![\w$])", code))
        if refs > 1:
            continue
        if html_outside_scripts and re.search(
            r"(?<![\w$])" + re.escape(name) + r"\s*\(", html_outside_scripts
        ):
            continue
        pos = code.find("function " + name)
        if pos < 0:
            m_arrow = re.search(r"\b" + re.escape(name) + r"\s*=", code)
            pos = m_arrow.start() if m_arrow else 0
        line_no = raw_script[:pos].count("\n") + 1
        found.append({"name": name, "refs": refs, "line": line_no})
    return found


def format_wiring_warnings(items: list[dict]) -> str:
    if not items:
        return ""
    lines = [
        "逻辑接线警告（以下函数已定义但全文从未被调用，若是核心玩法/功能函数，多半是漏接了调用或忘了挂定时器/事件）："
    ]
    for it in items[:6]:
        lines.append(f"  - 函数 {it['name']}()（脚本内约第 {it['line']} 行）：引用次数仅 {it['refs']} 次（定义处本身）")
    lines.append("请确认是漏接了调用，还是死代码；若确实有意保留请在汇报里说明理由，不要直接当作已完成交付。")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# ① Java / WebView 原生壳常见运行时雷区扫描（javac 编译查不出这类 NPE）
# ---------------------------------------------------------------------------
def scan_java_webview_risks(java_text: str) -> tuple[list[str], list[str]]:
    blockers: list[str] = []
    warnings: list[str] = []
    if not java_text.strip():
        return blockers, warnings

    # findViewById(0) / findViewById(-1)：Android 默认 View.NO_ID = -1，0 也不会命中未设 id 的根布局
    if re.search(r"findViewById\s*\(\s*(?:0|-1)\s*\)", java_text):
        blockers.append(
            "代码里使用了 findViewById(0)（或 findViewById(-1)）：根布局没有 setId(...) 时它恒返回 null，"
            "后续直接 .getChildAt()/强转调用会触发 NullPointerException，手机按返回键就会闪退"
        )
    # onBackPressed 内直接对 findViewById 结果强转取 childAt 而不判空
    m_back = re.search(r"onBackPressed\s*\(\s*\)\s*\{([\s\S]*?)\n\s{0,8}\}", java_text)
    back_body = m_back.group(1) if m_back else ""
    if back_body and "findViewById" in back_body and ("getChildAt" in back_body) and ("setId(" not in java_text):
        blockers.append(
            "onBackPressed() 里通过 findViewById(...) 强转取子 View，但布局从未 setId(...)，"
            "findViewById 会返回 null 导致按返回键崩溃"
        )
    if ("class MainActivity" in java_text or "extends Activity" in java_text) and "WebView" in java_text:
        if "loadUrl(" in java_text and "setJavaScriptEnabled(true)" not in java_text.replace(" ", ""):
            blockers.append("WebView 加载网页但未调用 setJavaScriptEnabled(true)，游戏/网页 JS 根本不会执行")
        if "onBackPressed" in java_text and "!= null" not in back_body and "wv != null" not in back_body and "webView != null" not in back_body:
            if re.search(r"\b(wv|webView)\s*\.", back_body):
                warnings.append("onBackPressed() 里直接调用 WebView 成员方法而未判空，建议加上 null 检查")
        if "setDomStorageEnabled(true)" not in java_text.replace(" ", "") and "localStorage" in java_text:
            warnings.append("WebView 使用 localStorage 但未开启 setDomStorageEnabled(true)")
    return blockers, warnings


# ---------------------------------------------------------------------------
# 跨轮交付物收集（利用任务级 rollback 账本覆盖 shell 创建/复制的文件）
# ---------------------------------------------------------------------------
_SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".gradle", ".idea"}
_SKIP_HTML_DIRS = _SKIP_DIRS | {"build", "dist", "target", "out"}
_APK_INTERMEDIATE_NAMES = {
    "base.apk", "aligned.apk", "signed.apk", "unsigned.apk", "unaligned.apk",
    "app-aligned.apk", "app-unsigned.apk",
}


def _iter_files_safe(root: Path, max_dirs: int = 4000):
    count = 0
    try:
        stack = [root]
        while stack:
            d = stack.pop()
            count += 1
            if count > max_dirs:
                return
            try:
                for child in d.iterdir():
                    try:
                        if child.is_dir():
                            if child.name.lower() not in _SKIP_DIRS:
                                stack.append(child)
                        elif child.is_file():
                            yield child
                    except OSError:
                        continue
            except OSError:
                continue
    except Exception:
        return


def is_aux_html_rel(rel: str) -> bool:
    """判断是否为 agent 临时自测页（verify_*.html / test_*.html 等），避免自动冒烟拿测试页当游戏本体。"""
    name = Path(str(rel)).name.lower()
    stem = Path(name).stem
    return stem.startswith(("test_", "verify_", "smoke_", "tmp_", "temp_")) or name in ("test.html", "verify.html", "smoke.html")


_SCRIPT_SRC_RE = re.compile(r"<script\b[^>]*?\bsrc\s*=\s*[\"\']([^\"\']+)[\"\']", re.I)
_LINK_HREF_RE = re.compile(r"<link\b[^>]*?\bhref\s*=\s*[\"\']([^\"\']+)[\"\']", re.I)


def find_external_local_assets(html_text: str) -> list[str]:
    """返回 HTML 引用的本地外部 JS/CSS 相对路径（忽略 http(s)/data/blob 等远程或内联引用）。"""
    refs: list[str] = []
    for m in list(_SCRIPT_SRC_RE.finditer(html_text or "")) + list(_LINK_HREF_RE.finditer(html_text or "")):
        u = (m.group(1) or "").strip()
        low = u.lower()
        if not u or low.startswith(("http://", "https://", "//", "data:", "blob:", "about:", "javascript:")):
            continue
        clean = u.split("?", 1)[0].split("#", 1)[0]
        if clean and clean not in refs:
            refs.append(clean)
    return refs


def standalone_html_issues(project_path: str, html_rels: list[str]) -> list[str]:
    """游戏等单 HTML 交付场景：若 HTML 外链本地 game.js/style.css，单独发到手机双击会黑屏。"""
    root = Path(project_path).resolve()
    issues: list[str] = []
    for rel in (html_rels or [])[:3]:
        p = (root / rel).resolve()
        try:
            p.relative_to(root)
            txt = p.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        refs = find_external_local_assets(txt)
        if refs:
            missing = [r for r in refs if not (p.parent / r).is_file()]
            extra = f"（其中 {', '.join(missing)} 在项目里都不存在）" if missing else ""
            issues.append(
                f"HTML `{rel}` 仍通过外链引用本地文件 {', '.join(refs)}{extra}："
                "用户收到单个 HTML 文件到手机上双击打开时，旁边的 JS/CSS 不会一起发过去，会直接黑屏或裸奔。"
                "请把这些外部 JS/CSS 的内容全部内联合并进这一个 HTML 的 <script>/<style> 标签中（删掉本地 src/href 引用），"
                "改完先用 `web_smoke_check(path=...)` 自测，再重新调用 `build_web_apk` 同步 APK 内嵌网页。"
            )
    return issues


def collect_task_html_files(
    project_path: str,
    user_text: str,
    task_id: Optional[str] = None,
    extra_html_paths: Optional[list[str]] = None,
) -> list[str]:
    """跨轮收集需要网页冒烟的 HTML：用户点名 + 编辑账本 + 跨轮任务回滚账本（含 shell 产物）。"""
    root = Path(project_path).resolve()
    from backend.agent.main_agent import _deliverable_paths

    candidates: list[Path] = []
    # 1) 用户消息里点名的 .html
    for rel in _deliverable_paths(user_text):
        if rel.lower().endswith((".html", ".htm")):
            p = (root / rel)
            if p.is_file():
                candidates.append(p.resolve())
            else:
                # 按文件名在工程内找同名
                for f in _iter_files_safe(root):
                    if f.name.lower() == Path(rel).name.lower() and not _has_skip_part(f, root, _SKIP_HTML_DIRS):
                        candidates.append(f.resolve())

    # 2) 当前轮 guard 改动 + 跨轮 rollback 账本（覆盖 shell Copy-Item / 脚本生成的 HTML）
    paths_from_ledger: list[Path] = []
    for ep in (extra_html_paths or []):
        ep_p = Path(ep)
        p = ep_p if ep_p.is_absolute() else (root / ep_p)
        paths_from_ledger.append(p)
    if task_id:
        try:
            from backend.agent.checkpoints import rollback_info
            info = rollback_info(str(task_id))
            for item in info.get("files") or []:
                if item.get("status") == "ok" and str(item.get("path", "")).lower().endswith((".html", ".htm")):
                    paths_from_ledger.append(Path(item["path"]))
        except Exception:
            pass
    for p in paths_from_ledger:
        try:
            rp = p.resolve()
            if rp.is_file() and root in (rp, *rp.parents) and not _has_skip_part(rp, root, _SKIP_HTML_DIRS):
                candidates.append(rp)
        except Exception:
            continue

    # 3) 兜底：如果账本为空但工程里最近新建过 html（比如 agent 用 PowerShell 写文件但没走 shell 快照），按用户任务是否交付网页判断
    out: list[str] = []
    for p in sorted(candidates, key=lambda x: x.stat().st_mtime if x.exists() else 0, reverse=True):
        try:
            rel = p.relative_to(root).as_posix()
        except ValueError:
            continue
        if rel not in out:
            out.append(rel)
    non_aux = [r for r in out if not is_aux_html_rel(r)]
    if non_aux:
        out = non_aux
    return out[:8]


def _has_skip_part(p: Path, root: Path, skip_set: set[str]) -> bool:
    try:
        parts = p.relative_to(root).parts[:-1]
    except ValueError:
        return True
    return any(part.lower() in {s.lower() for s in skip_set} for part in parts)


def collect_task_apk_files(
    project_path: str,
    user_text: str,
    task_id: Optional[str] = None,
) -> list[str]:
    """跨轮收集本任务产出或点名的最终 APK（排除 base/aligned/unsigned 等中间包与 build 目录垃圾）。"""
    root = Path(project_path).resolve()
    from backend.agent.main_agent import _deliverable_paths

    explicit: list[Path] = []
    named_lower: set[str] = set()
    for rel in _deliverable_paths(user_text):
        if rel.lower().endswith((".apk", ".aab")):
            named_lower.add(Path(rel).name.lower())
            p = root / rel
            if p.is_file():
                explicit.append(p.resolve())
    # 用户点名了名字但不在根路径：全盘按文件名找
    for name in named_lower:
        for f in _iter_files_safe(root):
            if f.name.lower() == name and not _has_skip_part(f, root, _SKIP_DIRS):
                explicit.append(f.resolve())

    ledger_paths: list[Path] = []
    if task_id:
        try:
            from backend.agent.checkpoints import rollback_info
            info = rollback_info(str(task_id))
            for item in info.get("files") or []:
                if item.get("status") == "ok" and str(item.get("path", "")).lower().endswith(".apk"):
                    ledger_paths.append(Path(item["path"]))
        except Exception:
            pass

    candidates: dict[str, Path] = {}
    for p in explicit:
        if p.is_file():
            candidates[str(p.resolve())] = p.resolve()
    # build_web_apk / 手工脚本直接写盘的 APK 不进 rollback 账本：必须扫全工程兜底（排除中间包与暂存目录）
    scanned_apks: list[Path] = []
    try:
        for f in _iter_files_safe(root):
            try:
                if f.suffix.lower() != ".apk" or not f.is_file():
                    continue
                if f.name.lower() in _APK_INTERMEDIATE_NAMES or f.name.lower() in ("combined.apk", "app-aligned.apk"):
                    continue
                if _has_skip_part(f, root, _SKIP_DIRS) or any(p.startswith(".") and p not in (".",) for p in f.relative_to(root).parts[:-1]):
                    continue
                if f.stat().st_size >= 4096:
                    scanned_apks.append(f.resolve())
            except Exception:
                continue
    except Exception:
        pass

    for p in list(ledger_paths) + scanned_apks:
        try:
            rp = p.resolve()
            if not rp.is_file():
                continue
            if rp.name.lower() in _APK_INTERMEDIATE_NAMES:
                continue
            if _has_skip_part(rp, root, _SKIP_DIRS):
                continue
            # build 目录里的 22 字节同名坏包等中间残留，只有大于 4KB 且不在深度 build 中间层才纳入
            if any(part.lower() in ("build", "dist") for part in rp.relative_to(root).parts[:-1]):
                if rp.stat().st_size < 20000:
                    continue
            candidates[str(rp)] = rp
        except Exception:
            continue

    ordered = sorted(
        candidates.values(),
        key=lambda x: (0 if x.name.lower() in named_lower else 1, -x.stat().st_mtime),
    )
    out: list[str] = []
    for p in ordered:
        rel = p.relative_to(root).as_posix()
        if rel not in out:
            out.append(rel)
    return out[:4]


def fingerprint_files(project_path: str, rel_paths: list[str]) -> str:
    root = Path(project_path).resolve()
    h = hashlib.sha256()
    for rel in sorted(set(rel_paths)):
        p = (root / rel).resolve()
        try:
            data = p.read_bytes()
            h.update(rel.encode("utf-8"))
            h.update(b":")
            h.update(str(len(data)).encode("ascii"))
            h.update(b":")
            h.update(hashlib.sha1(data).digest())
        except Exception:
            h.update((rel + ":missing").encode("utf-8"))
    return h.hexdigest()[:24]


# ---------------------------------------------------------------------------
# ③ 汇报真实性核对：不许编造文件名、不许瞎写文件大小
# ---------------------------------------------------------------------------
_BINARY_FILE_RE = re.compile(r"[A-Za-z0-9_\u4e00-\u9fa5().-]+\.(?:apk|aab|keystore|jks)\b", re.I)
_SIZE_CLAIM_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(KB|MB|GB|B|kb|mb)\b")
_PLACEHOLDER_NAMES = {"app.apk", "example.apk", "game.apk", "output.apk", "myapp.apk", "xxx.apk"}


def check_report_facts(final_text: str, project_path: str) -> list[str]:
    problems: list[str] = []
    if not final_text or not final_text.strip():
        return problems
    root = Path(project_path).resolve()

    all_files_by_name: dict[str, list[Path]] = {}
    for f in _iter_files_safe(root, max_dirs=6000):
        all_files_by_name.setdefault(f.name.lower(), []).append(f)

    mentioned: list[tuple[str, Path]] = []
    seen_names: set[str] = set()
    for m in _BINARY_FILE_RE.finditer(final_text):
        name = m.group(0).strip()
        key = name.lower()
        if key in seen_names or "xxx" in key or "example" in key:
            continue
        seen_names.add(key)
        p = root / name
        if p.is_file():
            mentioned.append((name, p.resolve()))
            continue
        matches = [f for f in all_files_by_name.get(key, []) if f.is_file()]
        if matches:
            best = max(matches, key=lambda x: x.stat().st_mtime)
            mentioned.append((name, best))
        elif key.endswith((".keystore", ".jks")) and key not in ("debug.keystore",) and not key.startswith(("your", "xxx", "example")) and "你的" not in key:
            ctx_start = max(0, m.start() - 14)
            prefix = final_text[ctx_start:m.start()]
            if any(neg in prefix for neg in ("不存在", "找不到", "没有生成", "例如", "比如")):
                continue
            problems.append(f"交付汇报里提到的密钥库文件「{name}」在项目目录里实际不存在（不能凭印象写文件名）")
        elif key.endswith((".apk", ".aab")) and key not in _PLACEHOLDER_NAMES:
            # 排除反例句（如“找不到 xxx.apk”）；只对打包交付场景里的确定文件名报错
            ctx_start = max(0, m.start() - 14)
            prefix = final_text[ctx_start:m.start()]
            if any(neg in prefix for neg in ("不存在", "找不到", "没有生成", "例如", "比如")):
                continue
            problems.append(f"交付汇报里提到的文件「{name}」在项目目录里实际不存在（不能凭印象写文件名）")

    # 对真实存在的 APK，核对同一行里写的 KB/MB 大小
    lines = final_text.splitlines()
    for name, p in mentioned:
        if not name.lower().endswith((".apk", ".aab")):
            continue
        actual = p.stat().st_size
        for line in lines:
            if name.lower() not in line.lower():
                continue
            for sm in _SIZE_CLAIM_RE.finditer(line):
                val = float(sm.group(1))
                unit = sm.group(2).lower()
                if unit == "kb":
                    claim_bytes = val * 1024
                elif unit == "mb":
                    claim_bytes = val * 1024 * 1024
                elif unit == "gb":
                    claim_bytes = val * 1024 * 1024 * 1024
                else:
                    claim_bytes = val
                tol = max(claim_bytes * 0.15, 1536)  # 15% 或 1.5KB 容差
                if abs(claim_bytes - actual) > tol:
                    real_kb = actual / 1024
                    problems.append(
                        f"交付汇报里写 {name} 大小为 {sm.group(0)}，与磁盘实际大小 {real_kb:.1f}KB（{actual} 字节）不符"
                    )
    # 去重保序
    out: list[str] = []
    for x in problems:
        if x not in out:
            out.append(x)
    return out[:8]


# ---------------------------------------------------------------------------
# 工具链定位（Android SDK / build-tools / Java / apksigner）
# ---------------------------------------------------------------------------
def find_android_sdk() -> Optional[Path]:
    for env_key in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        v = os.environ.get(env_key)
        if v and (Path(v) / "build-tools").is_dir():
            return Path(v)
    local_app = os.environ.get("LOCALAPPDATA")
    cands = []
    if local_app:
        cands.append(Path(local_app) / "Android" / "Sdk")
    cands.extend([Path("C:/Android/Sdk"), Path.home() / "AppData/Local/Android/Sdk"])
    for c in cands:
        if (c / "build-tools").is_dir():
            return c
    return None


def find_build_tools() -> dict:
    sdk = find_android_sdk()
    info: dict = {"sdk": sdk, "build_tools": None, "android_jar": None, "java": None, "javac": None, "keytool": None}
    if sdk and (sdk / "build-tools").is_dir():
        bts = [d for d in (sdk / "build-tools").iterdir() if d.is_dir()]
        if bts:
            bts.sort(key=lambda d: [int(x) if x.isdigit() else 0 for x in re.split(r"[.-]", d.name)], reverse=True)
            info["build_tools"] = bts[0]
    if sdk and (sdk / "platforms").is_dir():
        plats = []
        for d in (sdk / "platforms").iterdir():
            jar = d / "android.jar"
            if d.is_dir() and jar.is_file():
                m = re.search(r"(\d+)$", d.name)
                plats.append((int(m.group(1)) if m else 0, jar))
        if plats:
            plats.sort(key=lambda x: x[0], reverse=True)
            # target jar 优先 34（兼容性稳），没有就用最新
            target_34 = [jar for lv, jar in plats if lv == 34]
            info["android_jar"] = target_34[0] if target_34 else plats[0][1]

    # Java 三件套：从真实 java.exe 反推 JAVA_HOME，避免拿 Android SDK 目录当 JAVA_HOME
    java_exe = None
    jh = os.environ.get("JAVA_HOME")
    if jh and (Path(jh) / "bin" / ("java.exe" if sys.platform == "win32" else "java")).is_file():
        java_exe = Path(jh) / "bin" / ("java.exe" if sys.platform == "win32" else "java")
    if java_exe is None:
        which_java = shutil.which("java")
        if which_java:
            java_exe = Path(which_java).resolve()
    if java_exe:
        jbin = java_exe.parent
        info["java"] = java_exe
        for name in ("javac", "keytool"):
            cand = jbin / (name + (".exe" if sys.platform == "win32" else ""))
            if cand.is_file():
                info[name] = cand
    return info


def _apksigner_cmd() -> Optional[list[str]]:
    bt = find_build_tools().get("build_tools")
    if not bt:
        return None
    bat = bt / ("apksigner.bat" if sys.platform == "win32" else "apksigner")
    if bat.is_file():
        return [str(bat)]
    return None


def java_subprocess_env() -> dict:
    """给 Java 工具统一 UTF-8 输出，消除 Windows GBK 导致的锟斤拷乱码。"""
    info = find_build_tools()
    env = dict(os.environ)
    if info.get("java"):
        jhome = str(Path(info["java"]).parent.parent)
        env["JAVA_HOME"] = jhome
        env["PATH"] = str(Path(info["java"]).parent) + os.pathsep + env.get("PATH", "")
    env["JAVA_TOOL_OPTIONS"] = "-Dfile.encoding=UTF-8 -Duser.language=en"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


async def _run_cmd(argv: list[str], cwd: Optional[Path] = None, timeout: int = 60) -> tuple[int, str]:
    try:
        proc = await asyncio.create_subprocess_exec(
            *[str(a) for a in argv],
            cwd=str(cwd) if cwd else None,
            env=java_subprocess_env(),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
    except Exception as e:
        return -1, f"启动命令失败: {e}"
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        try:
            proc.kill()
        except Exception:
            pass
        return -1, f"命令超时（{timeout}s）: {Path(str(argv[0])).name}"
    raw = out or b""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("gbk", errors="replace")
    # 去掉 JVM 的 JAVA_TOOL_OPTIONS 提示行，减少噪音
    text = "\n".join(
        ln for ln in text.splitlines()
        if not ln.startswith("Picked up JAVA_TOOL_OPTIONS")
    ).strip()
    return int(proc.returncode or 0), text


# ---------------------------------------------------------------------------
# APK 图标 / 自适应图标 / 屏幕方向 检查（真实事故：所有 APK 共用同一张写死的模板图撞脸、
# 无自适应图标被缩成小白圈小图、横版游戏没锁横屏竖着打开只占一条）
# ---------------------------------------------------------------------------
_PNG_SIG = b"\x89PNG\r\n\x1a\n"
_LEGACY_ICON_DENSITIES = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}
_ORIENTATION_ENUM = {
    0: "landscape", 1: "portrait", 2: "user", 3: "behind", 4: "sensor", 5: "nosensor",
    6: "sensorLandscape", 7: "sensorPortrait", 8: "reverseLandscape", 9: "reversePortrait",
    10: "fullSensor", 11: "userLandscape", 12: "userPortrait", 13: "fullUser", 14: "locked",
    -1: "unspecified",
}


def _png_size(data: bytes) -> Optional[tuple[int, int]]:
    if len(data) < 24 or data[:8] != _PNG_SIG or data[12:16] != b"IHDR":
        return None
    return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")


def _density_of_dir(entry: str) -> str:
    """res/mipmap-mdpi-v4/ic_launcher.png → mdpi。"""
    parts = entry.split("/")
    seg = parts[1] if len(parts) > 1 else ""
    bits = seg.split("-")
    return bits[1] if len(bits) > 1 else seg


def _build_meta_of(apk_dir: Path) -> dict:
    try:
        data = json.loads((apk_dir / ".pomeloz-build.json").read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _find_duplicate_icon_apk(apk_path: Path, root: Path, entry: str, icon_bytes: bytes) -> Optional[str]:
    """同工程里别的 APK 用了与当前 xxxhdpi 图标完全相同的字节 → 撞脸（不同应用共用同一张模板图）。"""
    my_pkg = str(_build_meta_of(apk_path.parent).get("package_name") or "")
    my_crc = zlib.crc32(icon_bytes) & 0xFFFFFFFF
    try:
        peers = [
            f for f in _iter_files_safe(root, max_dirs=2500)
            if f.suffix.lower() == ".apk" and f.resolve() != apk_path.resolve()
            and f.name.lower() not in _APK_INTERMEDIATE_NAMES
        ]
    except Exception:
        return None
    checked = 0
    for peer in peers:
        if checked >= 25:
            break
        checked += 1
        try:
            if peer.stat().st_size < 4096 or peer.stat().st_size > 120 * 1024 * 1024:
                continue
            peer_pkg = str(_build_meta_of(peer.parent).get("package_name") or "")
            if my_pkg and peer_pkg and peer_pkg == my_pkg:
                continue  # 同一个应用的重复产物（新旧版本），不算撞脸
            with zipfile.ZipFile(peer, "r") as pz:
                try:
                    info = pz.getinfo(entry)
                except KeyError:
                    continue
                if info.file_size != len(icon_bytes) or info.CRC != my_crc:
                    continue
                if pz.read(entry) != icon_bytes:
                    continue
            return peer.name
        except Exception:
            continue
    return None


def _aapt2_bin() -> Optional[Path]:
    bt = find_build_tools().get("build_tools")
    if not bt:
        return None
    cand = Path(bt) / ("aapt2.exe" if os.name == "nt" else "aapt2")
    return cand if cand.is_file() else None


async def _dump_screen_orientation(apk: Path) -> Optional[tuple[str, str]]:
    """用 aapt2 dump xmltree 读 AndroidManifest 的 (screenOrientation, package)；环境缺 aapt2 返回 None 跳过。"""
    aapt2 = _aapt2_bin()
    if not aapt2:
        return None
    rc, out = await _run_cmd(
        [str(aapt2), "dump", "xmltree", str(apk), "--file", "AndroidManifest.xml"],
        cwd=apk.parent, timeout=45,
    )
    if rc != 0 or not out:
        return None
    pkg_m = re.search(r'package="([^"]+)"', out)
    pkg = pkg_m.group(1) if pkg_m else ""
    # aapt2 34 输出形如：A: ...:screenOrientation(0x0101001e)=0 （部分版本会带 (type 0x12)0x0）
    m = re.search(
        r"screenOrientation\(0x[0-9a-fA-F]+\)\s*=\s*(?:\(type 0x[0-9a-fA-F]+\))?\s*(0x[0-9a-fA-F]+|-?\d+)",
        out,
    )
    if m:
        raw = m.group(1)
        try:
            val = int(raw, 16) if raw.lower().startswith("0x") else int(raw)
        except Exception:
            return None
        if val > 0x7FFFFFFF:
            val -= 0x100000000
        return _ORIENTATION_ENUM.get(val, str(val)), pkg
    m2 = re.search(r"screenOrientation\([^)]*\)=\"([A-Za-z]+)\"", out)
    if m2:
        return m2.group(1), pkg
    if "E: activity" in out or "activity" in out:
        return "unspecified", pkg
    return None


# ---------------------------------------------------------------------------
# APK 综合验收工具：zip 完整性 + 大小 + 签名 + 包内 HTML 真实浏览器冒烟 + Java 雷区
# ---------------------------------------------------------------------------
async def verify_apk(apk_path: str, project_path: Optional[str] = None, timeout: int = 120) -> str:
    from backend.tools.web_smoke import run_html_browser_smoke

    raw = Path(apk_path).expanduser()
    base = Path(project_path).resolve() if project_path else raw.resolve().parent
    p = raw if raw.is_absolute() else (base / raw)
    p = p.resolve()
    root = Path(project_path).resolve() if project_path else p.parent
    lines: list[str] = []
    failed: list[str] = []

    if not p.is_file():
        return f"APK 验收未通过：文件不存在 {p}"
    size = p.stat().st_size
    rel_disp = str(p)
    lines.append(f"文件：{p.name}，实际大小 {size / 1024:.1f}KB（{size} 字节），路径 {rel_disp}")
    if size < 4096:
        failed.append(f"APK 体积只有 {size} 字节（小于最小正常包 4KB），极可能是空压缩包或打包中间产物")

    bundled_html_text = ""
    if size >= 22:
        try:
            with zipfile.ZipFile(p, "r") as zf:
                bad = zf.testzip()
                names = zf.namelist()
                if bad:
                    failed.append(f"ZIP CRC 校验失败，损坏条目：{bad}")
                if "AndroidManifest.xml" not in names:
                    failed.append("压缩包内缺少 AndroidManifest.xml")
                if "classes.dex" not in names and "classes2.dex" not in names:
                    failed.append("压缩包内缺少 classes.dex（没有可执行代码）")
                assets_html = [
                    n for n in names
                    if n.startswith("assets/") and n.lower().endswith((".html", ".htm"))
                ]
                if not assets_html:
                    failed.append("压缩包 assets/ 目录下没有任何 HTML 文件")
                else:
                    lines.append(f"ZIP 结构有效，共 {len(names)} 个条目，内嵌网页：{', '.join(assets_html)}")

                # —— 桌面图标：5 档密度齐全且尺寸正确、PNG 合法；Android 8+ 自适应图标；不同 APK 不撞脸 ——
                icon_entries = [n for n in names if re.match(r"^res/mipmap-[^/]+/ic_launcher\.png$", n)]
                found_density: dict[str, tuple[int, int, int]] = {}
                for n in icon_entries:
                    try:
                        data = zf.read(n)
                    except Exception:
                        failed.append(f"桌面图标 {n} 读取失败")
                        continue
                    dens = _density_of_dir(n)
                    wh = _png_size(data)
                    if wh is None:
                        failed.append(f"桌面图标 {n} 不是合法 PNG（损坏或只是占位字节）")
                        continue
                    found_density[dens] = (wh[0], wh[1], len(data))
                bad_density: list[str] = []
                for dens, exp in _LEGACY_ICON_DENSITIES.items():
                    if dens not in found_density:
                        bad_density.append(f"缺 {dens}({exp}px)")
                    else:
                        w, h, sz = found_density[dens]
                        if w != exp or h != exp:
                            bad_density.append(f"{dens} 尺寸 {w}x{h}（应为 {exp}x{exp}）")
                        elif sz < 100:
                            bad_density.append(f"{dens} 图标仅 {sz} 字节（疑似空占位图）")
                if bad_density:
                    failed.append(
                        "桌面图标不合格：" + "；".join(bad_density)
                        + "。请用 build_web_apk 重新打包（会自动生成 5 档真实 PNG 图标），不要手敲 aapt2"
                    )
                elif found_density:
                    lines.append("桌面图标：5 档 PNG 齐全且尺寸正确（mdpi 48 / hdpi 72 / xhdpi 96 / xxhdpi 144 / xxxhdpi 192）")
                adaptive_entries = [
                    n for n in names if re.match(r"^res/mipmap-anydpi[^/]*/ic_launcher\.xml$", n)
                ]
                if not adaptive_entries:
                    failed.append(
                        "缺少 Android 8+ 自适应图标（res/mipmap-anydpi-v26/ic_launcher.xml）："
                        "没有它，手机桌面会把传统图标缩成白圈里的小图；请用 build_web_apk 重新打包"
                    )
                else:
                    lines.append("自适应图标：存在 mipmap-anydpi-v26/ic_launcher.xml（Android 8+ 桌面按系统遮罩正常显示）")
                    xxx_entry = next((n for n in icon_entries if "xxxhdpi" in _density_of_dir(n)), "")
                    if xxx_entry and not bad_density:
                        try:
                            icon_bytes = zf.read(xxx_entry)
                            dup = _find_duplicate_icon_apk(p, root, xxx_entry, icon_bytes)
                            if dup:
                                failed.append(
                                    f"桌面图标与同工程另一个 APK（{dup}）完全一致（不同应用撞脸）："
                                    "请用 build_web_apk 重新打包（会按应用名生成专属图标），或准备专属图标图片传 icon_path"
                                )
                            else:
                                lines.append(f"图标唯一性：同工程其它 APK 未发现相同图标（xxxhdpi 图标 {len(icon_bytes)} 字节）")
                        except Exception:
                            pass

                # 提取 assets/ 内网页到临时目录跑真实无头浏览器检查（不仅查压缩包结构）
                if assets_html and not bad:
                    with tempfile.TemporaryDirectory(prefix="pomeloz_apkcheck_") as td:
                        tmp = Path(td)
                        for n in names:
                            if n.startswith("assets/") and not n.endswith("/"):
                                rel_in_assets = Path(n[len("assets/"):]).name if ".." in n else n[len("assets/"):]
                                dest = tmp / rel_in_assets
                                dest.parent.mkdir(parents=True, exist_ok=True)
                                dest.write_bytes(zf.read(n))
                        # 防「改了工程网页却忘记重新打包 APK」：同名 HTML 字节不一致直接判失败
                        def _norm_nl(s: str) -> str:
                            return s.replace("\r\n", "\n").replace("\r", "\n")
                        all_html = [f for f in _iter_files_safe(root, max_dirs=6000) if f.suffix.lower() in (".html", ".htm")]
                        for n in assets_html[:3]:
                            rel_in_assets = n[len("assets/"):]
                            bundled_name = Path(rel_in_assets).name
                            same_name = [f for f in all_html if f.name.lower() == bundled_name.lower()]
                            comp_pool = same_name or all_html
                            if comp_pool:
                                bundled_txt = _norm_nl(zf.read(n).decode("utf-8", errors="replace"))
                                def _matches(f: Path) -> bool:
                                    try:
                                        return _norm_nl(f.read_text(encoding="utf-8", errors="replace")) == bundled_txt
                                    except Exception:
                                        return False
                                if not any(_matches(f) for f in comp_pool):
                                    comp0 = sorted(comp_pool, key=lambda f: f.stat().st_mtime, reverse=True)[0]
                                    failed.append(
                                        f"包内网页 assets/{rel_in_assets} 与工程里的 {comp0.name} 内容不一致"
                                        f"（很可能改完网页后没重新打包 APK，APK 里装的还是旧版游戏）"
                                    )
                        from backend.tools.web_smoke import looks_like_game
                        for n in assets_html[:3]:
                            rel_in_assets = n[len("assets/"):]
                            html_file = tmp / rel_in_assets
                            try:
                                htxt = html_file.read_text(encoding="utf-8", errors="replace")
                            except Exception:
                                htxt = ""
                            if not bundled_html_text:
                                bundled_html_text = htxt
                            # 自动识别小游戏（不再只认 canvas + 英文关键词）：是游戏就启用玩法活性检查，
                            # 模型打包时不用额外记住 expect_game 这个开关
                            is_game_html = looks_like_game(htxt)
                            ok, text = await run_html_browser_smoke(
                                html_file, root, timeout=60, expect_game=is_game_html
                            )
                            tag = "通过" if ok else "未通过"
                            _kind = "（按小游戏标准做玩法活性检查）" if is_game_html else ""
                            lines.append(f"包内网页 {n} 浏览器实测{tag}{_kind}：\n{text[:2400]}")
                            if not ok:
                                failed.append(f"包内网页 {n} 浏览器/逻辑接线检查未通过（详见上方报告）")
        except zipfile.BadZipFile:
            failed.append("文件不是合法的 ZIP/APK 格式")

    # 屏幕方向：读 AndroidManifest 的 screenOrientation；横版游戏没锁横屏直接判不合格
    orient_dump = await _dump_screen_orientation(p)
    if orient_dump is not None:
        apk_orientation, apk_pkg = orient_dump
        if apk_orientation in ("landscape", "portrait"):
            lines.append(f"屏幕方向：已锁定 {apk_orientation}")
        else:
            wide_canvas: Optional[tuple[int, int]] = None
            for m in re.finditer(r"canvas (\d+)x(\d+)", "\n".join(lines)):
                try:
                    cw, ch = int(m.group(1)), int(m.group(2))
                except Exception:
                    continue
                if ch > 0 and cw / ch >= 1.3:
                    wide_canvas = (cw, ch)
                    break
            if wide_canvas is None and bundled_html_text:
                try:
                    from backend.tools.apk_builder import _detect_canvas_ratio
                    r_ratio = _detect_canvas_ratio(bundled_html_text)
                    if r_ratio and r_ratio >= 1.3:
                        wide_canvas = (0, 0)
                except Exception:
                    pass
            meta_here = _build_meta_of(p.parent)
            explicit_sensor = (
                bool(apk_pkg) and str(meta_here.get("package_name") or "") == apk_pkg
                and str(meta_here.get("orientation") or "") == "unspecified"
            )
            if wide_canvas is not None and not explicit_sensor:
                failed.append(
                    "横版游戏 APK 没有锁定横屏（AndroidManifest 里没有 android:screenOrientation）："
                    "手机竖着打开只占屏幕一小条、上下大片黑边；请用 build_web_apk 重新打包（会自动检测横版画布并锁横屏）"
                )
            else:
                lines.append(f"屏幕方向：未锁定（{apk_orientation}，跟随系统旋转）")

    # 验签：apksigner verify（v1/v2/v3 全查）
    signer = _apksigner_cmd()
    if signer:
        rc, out = await _run_cmd(signer + ["verify", "--print-certs", str(p)], cwd=p.parent, timeout=60)
        if rc == 0:
            cert_lines = [ln for ln in out.splitlines() if "Signer #1 certificate SHA-256" in ln or "Signer #1 certificate DN" in ln]
            lines.append("apksigner 签名验证通过" + ("：" + "；".join(cert_lines[:2]) if cert_lines else ""))
        else:
            failed.append("apksigner verify 验签失败：" + out[-500:])
    else:
        failed.append("未找到 Android build-tools 的 apksigner，无法验证 APK 签名")

    # Java 壳雷区扫描：build_web_apk 打的包固定用它内置的 _JAVA_TEMPLATE，直接核对该模板；
    # 不把工程里无关的示例/旧版 .java 文件（如别的 demo 目录）算到这个 APK 头上。
    java_candidates: list[Path] = []
    use_builtin_template = (p.parent / ".pomeloz-build.json").is_file() or not project_path
    if use_builtin_template:
        try:
            from backend.tools.apk_builder import _JAVA_TEMPLATE
            b_t, w_t = scan_java_webview_risks(_JAVA_TEMPLATE)
            for b in b_t:
                failed.append(f"原生壳内置模板存在运行时风险：{b}")
            for w in w_t:
                lines.append(f"原生壳内置模板建议：{w}")
            lines.append("原生壳内置模板静态扫描：未使用 findViewById(0)，返回键带判空，JS/DOM 存储已开启")
        except Exception as _te:
            lines.append(f"原生壳模板扫描跳过：{_te}")
    else:
        try:
            for jf in _iter_files_safe(root, max_dirs=1500):
                if jf.suffix == ".java" and jf.stat().st_size < 60000:
                    java_candidates.append(jf)
        except Exception:
            pass
    java_hits = 0
    for jf in (java_candidates[:10] if not use_builtin_template else []):
        try:
            jt = jf.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        b_list, w_list = scan_java_webview_risks(jt)
        if b_list or w_list:
            try:
                jrel = jf.relative_to(root).as_posix()
            except ValueError:
                jrel = jf.name
            for b in b_list:
                failed.append(f"原生壳 {jrel} 存在运行时风险：{b}")
                java_hits += 1
            for w in w_list:
                lines.append(f"原生壳建议 {jrel}：{w}")
    if java_hits == 0 and java_candidates:
        lines.append("Java 壳源码雷区静态扫描：未发现 findViewById(0)/返回键空指针/WebView 未开 JS 等硬伤")

    if failed:
        head = f"APK 验收未通过：{p.name}（{size / 1024:.1f}KB）存在 {len(failed)} 项问题："
        body = "\n".join(f"  {i+1}. {f}" for i, f in enumerate(failed))
        return head + "\n" + body + "\n\n过程记录：\n" + "\n".join(lines)[:5000]
    return (
        f"APK 验收通过：{p.name}（实际 {size / 1024:.1f}KB / {size} 字节）"
        "——ZIP 结构完整、签名有效、包内 HTML 浏览器实测通过、Java 壳无已知崩溃雷区。\n"
        + "\n".join(lines)[:4000]
    )


# ---------------------------------------------------------------------------
# 工具 schema 包装
# ---------------------------------------------------------------------------
def _make_async_tool_schema(name: str, description: str, props: dict, required: list) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": props, "required": required},
        },
    }


async def apk_verify_tool(apk_path: str, project_path=None) -> str:
    """验收一个 APK 是否真的能装、里面网页是否真的能玩（而不是只看压缩包里有没有 8 个文件）。"""
    return await verify_apk(apk_path, str(project_path) if project_path else None)


apk_verify_tool.schema = _make_async_tool_schema(
    "apk_verify",
    (
        "验收 APK 交付物（交付 APK 前强烈建议主动调用，或系统会自动验收）：检查文件非空且 ZIP CRC 完整、"
        "5 档桌面图标齐全且尺寸正确、存在 Android 8+ 自适应图标、与同工程其它 APK 不撞图、屏幕方向锁定与横版游戏匹配、"
        "apksigner 签名有效、解压包内 HTML 用无头浏览器真实运行并检查 JS 逻辑接线（死函数/未调用函数）与手机竖屏/横屏画布占屏比、"
        "检查同工程 Java 壳的返回键空指针等雷区。apksigner 过≠游戏能玩，必须用这个检查游戏本身。"
    ),
    {"apk_path": {"type": "string", "description": "APK 文件路径（相对项目根目录或绝对路径）"}},
    ["apk_path"],
)


def check_send_claims(final_text: str, messages: list) -> list[str]:
    """核查汇报里声称「已发给用户」的 HTML/APK，是否真的调用过 send_file_to_user 发送成功。"""
    problems: list[str] = []
    if not final_text:
        return problems
    sent_exts: set[str] = set()
    tc_meta: dict[str, str] = {}
    for m in (messages or []):
        for tc in (m.get("tool_calls") or []) if isinstance(m, dict) else []:
            fn = (tc.get("function") or {}) if isinstance(tc, dict) else {}
            if fn.get("name") != "send_file_to_user":
                continue
            raw_args = fn.get("arguments") or ""
            path_val = ""
            try:
                obj = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})
                path_val = str(obj.get("path") or obj.get("file_path") or "")
            except Exception:
                mm = re.search(r'"path"\s*:\s*"([^"]+)"', str(raw_args))
                if mm:
                    path_val = mm.group(1)
            ext = Path(path_val.replace("\\", "/")).suffix.lower()
            if ext:
                tc_meta[str(tc.get("id") or "")] = ext
    for m in (messages or []):
        if isinstance(m, dict) and m.get("role") == "tool":
            tid = str(m.get("tool_call_id") or "")
            if tid in tc_meta:
                c = m.get("content")
                txt = c if isinstance(c, str) else json.dumps(c, ensure_ascii=False)
                if not any(bad in txt for bad in ("发送失败", "文件不存在", "未发送", "拒绝发送", "send_file_to_user 失败")):
                    sent_exts.add(tc_meta[tid])

    clauses = re.split(r"[。\n；;！!]", final_text)
    sent_re = re.compile(r"(已发|发出|发给你|发到你|发到我|发送给|一并发出|都已发|均已发|发过去了|发给用户)")
    for cl in clauses:
        if not sent_re.search(cl):
            continue
        cl_l = cl.lower()
        if "html" in cl_l and ".html" not in sent_exts:
            problems.append(
                "汇报里声称 HTML 已发给用户，但工具记录里没有成功调用 send_file_to_user 发送过 .html 文件"
                "（保存在项目目录里不等于发给用户）。请调用 send_file_to_user 把最终 HTML 发出去，或修改汇报如实说明仅保存在目录中。"
            )
        if ".apk" in cl_l and ".apk" not in sent_exts:
            problems.append(
                "汇报里声称 APK 已发给用户，但工具记录里没有成功调用 send_file_to_user 发送过 .apk 文件。"
                "请先调用 send_file_to_user 发送最终 APK 或修正汇报。"
            )
    # 去重保序
    out: list[str] = []
    for p in problems:
        if p not in out:
            out.append(p)
    return out
