"""
导出 / 下载模块

手机上点一下就能把项目源码或打包好的工程下载到手机里，不用再经过微信转发。

三个能力：
1. /api/export/stats    预览：文件数、代码行数、体积（前端先展示给用户）
2. /api/export/download?format=md   合成一份 Markdown（可直接喂给别的 AI 审查）
3. /api/export/download?format=zip  打包成 zip（完整工程包）

所有扫描都限制在项目根目录内，跳过依赖、构建产物、二进制和超大文件。
"""
from __future__ import annotations

import io
import os
import time
import zipfile
from pathlib import Path
from typing import Iterable, Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse, Response

router = APIRouter()

# 项目根目录（本文件在 backend/api/ 下）
PROJECT_ROOT = Path(__file__).resolve().parents[2]

# 永远不打包的目录（精确名）
EXCLUDE_DIRS = {
    ".git", ".venv", "venv", "env", "node_modules", "dist", "dist-ssr", "build",
    "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", "target",
    ".idea", ".vscode", "certs", "backups", "backup", ".cache", "tmp", "temp",
    ".testdata",
}

# 目录名前缀（.venv_broken_20261028 / backup_20261015 这类历史残留）
EXCLUDE_DIR_PREFIXES = (".venv", "venv_broken", "venv_old", "backup_", "build_", "dist_old")

# 不打包的文件（密钥、数据库、日志、锁文件、二进制）
EXCLUDE_SUFFIXES = {
    ".pyc", ".pyo", ".pyd", ".so", ".dll", ".exe", ".bin", ".db", ".sqlite", ".sqlite3",
    ".log", ".zip", ".7z", ".rar", ".gz", ".tar", ".png", ".jpg", ".jpeg", ".gif",
    ".webp", ".ico", ".svg", ".mp4", ".mp3", ".wav", ".woff", ".woff2", ".ttf",
    ".pem", ".key", ".pfx", ".spec", ".lock", ".map",
}
EXCLUDE_NAMES = {
    "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "backend_out.txt",
    "backend_err.txt", ".DS_Store", "Thumbs.db",
}
# .env 只放行示例文件
def _is_secret_env(name: str) -> bool:
    return name.startswith(".env") and not name.endswith(".example")

MAX_FILE_BYTES = 400 * 1024        # 单文件上限 400KB
MAX_TOTAL_FILES = 3000             # 文件数上限
MAX_MD_BYTES = 12 * 1024 * 1024    # Markdown 上限 12MB
MAX_ZIP_BYTES = 60 * 1024 * 1024   # zip 上限 60MB

LANG_BY_SUFFIX = {
    ".py": "python", ".ts": "ts", ".tsx": "tsx", ".js": "js", ".vue": "vue",
    ".json": "json", ".md": "markdown", ".css": "css", ".html": "html",
    ".toml": "toml", ".yaml": "yaml", ".yml": "yaml", ".rs": "rust",
    ".bat": "bat", ".sh": "bash", ".sql": "sql", ".txt": "text",
}

# 三种范围：前端 / 后端 / 完整工程
SCOPES = {
    "frontend": {
        "label": "前端源码",
        "roots": ["src", "index.html", "package.json", "vite.config.ts", "tsconfig.json",
                  "src-tauri/src", "src-tauri/Cargo.toml", "src-tauri/tauri.conf.json"],
        "suffixes": {".ts", ".tsx", ".js", ".vue", ".css", ".html", ".json", ".rs", ".toml"},
    },
    "backend": {
        "label": "后端源码",
        "roots": ["backend", "launcher.py", "backend_entry.py", "requirements.txt", "start.bat"],
        "suffixes": {".py", ".txt", ".bat", ".json", ".sql", ".md"},
    },
    "all": {
        "label": "完整工程",
        "roots": ["."],
        "suffixes": None,  # 不限后缀，靠排除规则
    },
}


def _walk_files(base: Path, suffixes: Optional[set[str]]) -> Iterable[Path]:
    """带目录剪枝的遍历。用 os.walk 而不是 rglob：
    rglob 会钻进 node_modules/.venv 再逐个过滤，几十万文件要十几秒；
    这里在进入目录前就剪掉，几百毫秒完成。"""
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [
            d for d in dirnames
            if d not in EXCLUDE_DIRS and not d.startswith(EXCLUDE_DIR_PREFIXES)
        ]
        for name in filenames:
            p = Path(dirpath) / name
            if name in EXCLUDE_NAMES or _is_secret_env(name):
                continue
            if p.suffix.lower() in EXCLUDE_SUFFIXES:
                continue
            if suffixes is not None and p.suffix.lower() not in suffixes:
                continue
            yield p


def _iter_files(root: Path, includes: Iterable[Path], suffixes: Optional[set[str]]) -> Iterable[tuple[Path, Path]]:
    """遍历白名单路径，产出 (绝对路径, 相对项目根路径)"""
    seen: set[Path] = set()
    for inc in includes:
        if not inc.exists():
            continue
        candidates: Iterable[Path] = [inc] if inc.is_file() else _walk_files(inc, suffixes)
        for p in candidates:
            try:
                if not p.is_file():
                    continue
                rel = p.relative_to(root)
            except (ValueError, OSError):
                continue
            if p in seen:
                continue
            seen.add(p)

            if any(part in EXCLUDE_DIRS or part.startswith(EXCLUDE_DIR_PREFIXES)
                   for part in rel.parts[:-1]):
                continue
            if p.name in EXCLUDE_NAMES or _is_secret_env(p.name):
                continue
            if p.suffix.lower() in EXCLUDE_SUFFIXES:
                continue
            if suffixes is not None and p.suffix.lower() not in suffixes:
                continue
            try:
                if p.stat().st_size > MAX_FILE_BYTES:
                    continue
            except OSError:
                continue
            yield p, rel


def _read_text(p: Path) -> Optional[str]:
    try:
        raw = p.read_bytes()
    except OSError:
        return None
    if b"\x00" in raw[:2048]:
        return None  # 二进制
    for enc in ("utf-8", "utf-8-sig", "gbk"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _collect(scope: str, project_path: Optional[str]):
    """收集文件列表和统计信息"""
    if scope not in SCOPES:
        raise HTTPException(status_code=400, detail=f"不支持的 scope: {scope}")

    root = Path(project_path).expanduser().resolve() if project_path else PROJECT_ROOT
    if not root.exists() or not root.is_dir():
        raise HTTPException(status_code=400, detail="项目目录不存在")
    # 防止被配对端拿 project_path 指向整个磁盘/系统目录打包导出
    from backend.safety.whitelist import safety_manager
    if not safety_manager.is_path_allowed(root):
        raise HTTPException(status_code=403, detail="该目录不在允许范围内")

    conf = SCOPES[scope]
    includes = [root / r for r in conf["roots"]]

    files: list[tuple[Path, Path]] = []
    total_bytes = 0
    for p, rel in _iter_files(root, includes, conf["suffixes"]):
        try:
            size = p.stat().st_size
        except OSError:
            continue
        if len(files) >= MAX_TOTAL_FILES:
            break
        if total_bytes + size > MAX_ZIP_BYTES:
            break
        files.append((p, rel))
        total_bytes += size

    files.sort(key=lambda x: str(x[1]).lower())
    return root, files, total_bytes


def _count_lines_fast(p: Path) -> int:
    """二进制数换行符，比逐次 decode 快一个数量级（大项目统计不再卡几十秒）"""
    try:
        n = 0
        size = 0
        last = b""
        with p.open("rb") as f:
            while True:
                chunk = f.read(256 * 1024)
                if not chunk:
                    break
                n += chunk.count(b"\n")
                size += len(chunk)
                last = chunk[-1:]
        if size and last != b"\n":
            n += 1
        return n
    except OSError:
        return 0


def _looks_binary(p: Path) -> bool:
    try:
        with p.open("rb") as f:
            return b"\x00" in f.read(4096)
    except OSError:
        return True


def _stats(root: Path, files, total_bytes: int) -> dict:
    lines = 0
    counted = 0
    for p, _ in files:
        if _looks_binary(p):
            continue
        counted += 1
        lines += _count_lines_fast(p)
    return {
        "files": len(files),
        "text_files": counted,
        "lines": lines,
        "bytes": total_bytes,
        "size": _human(total_bytes),
        "root": str(root),
        "project_name": root.name,
    }


def _human(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f}{unit}" if unit == "B" else f"{n:.1f}{unit}"
        n /= 1024.0
    return f"{n:.1f}GB"


def _build_markdown(scope: str, root: Path, files, stats: dict) -> str:
    label = SCOPES[scope]["label"]
    ts = time.strftime("%Y-%m-%d %H:%M")
    out: list[str] = [
        f"# {stats['project_name']} · {label}",
        "",
        f"- 导出时间：{ts}",
        f"- 文件数量：{stats['files']}（文本 {stats['text_files']}）",
        f"- 代码行数：{stats['lines']}",
        f"- 总体积：{stats['size']}",
        "",
        "## 目录结构",
        "",
        "```",
    ]
    for _, rel in files:
        out.append(str(rel).replace("\\", "/"))
    out += ["```", "", "## 文件内容", ""]

    total = 0
    for p, rel in files:
        text = _read_text(p)
        if text is None:
            continue
        lang = LANG_BY_SUFFIX.get(p.suffix.lower(), "")
        n_lines = text.count("\n") + 1
        rel_str = str(rel).replace("\\", "/")
        block = f"### {rel_str}  ({n_lines} 行)\n\n```{lang}\n{text}\n```\n\n"
        total += len(block.encode("utf-8"))
        if total > MAX_MD_BYTES:
            out.append(f"> 已达 {_human(MAX_MD_BYTES)} 上限，后续文件未包含。请改用 zip 下载。\n")
            break
        out.append(block)

    return "".join(out)


@router.get("/export/scopes")
async def export_scopes():
    """可导出的范围列表"""
    return {"scopes": [{"key": k, "label": v["label"]} for k, v in SCOPES.items()]}


@router.get("/export/stats")
async def export_stats(scope: str = Query("all"), project_path: Optional[str] = None):
    """预览：文件数 / 行数 / 体积，前端先展示"""
    root, files, total_bytes = _collect(scope, project_path)
    return {"scope": scope, "label": SCOPES[scope]["label"], **_stats(root, files, total_bytes)}


@router.get("/export/download")
async def export_download(
    scope: str = Query("all"),
    format: str = Query("md", pattern="^(md|zip)$"),
    project_path: Optional[str] = None,
):
    """下载：md 文本合集 或 zip 工程包，直接作为附件返回（手机可存进文件）"""
    root, files, total_bytes = _collect(scope, project_path)
    if not files:
        raise HTTPException(status_code=404, detail="没有可导出的文件")

    stats = _stats(root, files, total_bytes)
    label = SCOPES[scope]["label"]
    stamp = time.strftime("%Y%m%d-%H%M")
    base = f"{stats['project_name']}-{scope}-{stamp}"

    if format == "md":
        md = _build_markdown(scope, root, files, stats)
        data = md.encode("utf-8")
        filename = f"{base}.md"
        return Response(
            content=data,
            media_type="text/markdown; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Content-Length": str(len(data)),
                "X-Export-Files": str(stats["files"]),
                "X-Export-Lines": str(stats["lines"]),
            },
        )

    # zip：写到临时文件，FileResponse 带 Content-Length，手机端能看到进度
    tmp_dir = Path(os.environ.get("TEMP") or "/tmp") / "pomeloz_export"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    zip_path = tmp_dir / f"{base}.zip"

    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for p, rel in files:
            try:
                zf.write(p, arcname=str(rel).replace("\\", "/"))
            except OSError:
                continue
        readme = (
            f"{stats['project_name']} · {label}\n"
            f"导出时间: {time.strftime('%Y-%m-%d %H:%M')}\n"
            f"文件数: {stats['files']}  行数: {stats['lines']}\n"
        )
        zf.writestr("导出说明.txt", readme)

    return FileResponse(
        path=str(zip_path),
        media_type="application/zip",
        filename=f"{base}.zip",
        headers={"X-Export-Files": str(stats["files"])},
        background=None,
    )
