"""send_file_to_user —— 把文件"发"给用户，手机端在对话里点一下就能下载。

设计要点：
1. 工具本身只管「登记 + 复制到 outbox」，返回一段结构化 JSON；
2. 前端解析这段 JSON 渲染下载卡片，不依赖工具名之外的约定；
3. 复制一份到 outbox（而不是直接暴露原路径），好处是：
   - 用户拿到的就是"当时那一版"文件，之后 AI 再改原文件也不会串；
   - 下载链接用 token，不把本地绝对路径暴露到 URL 里。
"""
import json
import os
import shutil
import time
import uuid
from pathlib import Path
from typing import Optional

MAX_BYTES = 100 * 1024 * 1024  # 单文件 100MB
KEEP_SECONDS = 7 * 24 * 3600  # outbox 保留 7 天


def _human_size(n: int) -> str:
    if n < 1024:
        return f"{n}B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f}KB"
    if n < 1024 * 1024 * 1024:
        return f"{n / 1024 / 1024:.2f}MB"
    return f"{n / 1024 / 1024 / 1024:.2f}GB"


def _outbox_dir() -> Path:
    from backend.config.settings import settings
    d = Path(settings.data_dir) / "outbox"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _cleanup(d: Path):
    now = time.time()
    for f in d.iterdir():
        try:
            if f.is_file() and now - f.stat().st_mtime > KEEP_SECONDS:
                f.unlink()
        except Exception:
            pass


def _fail(msg: str) -> str:
    return json.dumps({"type": "file_delivery", "files": [], "error": msg,
                       "message": f"发送失败：{msg}"}, ensure_ascii=False)


async def send_file_to_user(path: str = "", note: str = "", project_path=None) -> str:
    """把指定文件发到对话里，用户可在手机上直接下载。

    path: 文件路径，相对路径按当前项目目录解析
    note: 可选的一句说明，会显示在下载卡片上（比如"这是刚改好的导出模块"）
    """
    if not path or not str(path).strip():
        return _fail("缺少 path 参数，请传入要发送的文件路径")

    raw = Path(str(path).strip().strip('"').strip("'")).expanduser()
    if not raw.is_absolute() and project_path:
        raw = Path(project_path) / raw
    try:
        p = raw.resolve()
    except Exception as e:
        return _fail(f"路径无法解析: {e}")

    auto_corrected = ""
    if not p.exists() and project_path:
        # 手滑多打了个字母/目录名拼错（如 _spikes 写成 _spike 或反过来）时，按文件名在项目内找一次
        proj = Path(project_path).resolve()
        target_name = raw.name.lower()
        matches: list[Path] = []
        for dirpath, dirnames, filenames in os.walk(proj):
            dirnames[:] = [x for x in dirnames if x not in ("node_modules", ".git", ".venv", "venv", "__pycache__")]
            for fn in filenames:
                if fn.lower() == target_name:
                    matches.append(Path(dirpath) / fn)
        if matches:
            best = max(matches, key=lambda x: x.stat().st_mtime if x.exists() else 0).resolve()
            auto_corrected = str(p)
            p = best

    if not p.exists():
        return _fail(f"文件不存在: {p}")
    if p.is_dir():
        return _fail(f"{p.name} 是目录，不是文件。要发整个目录请在「设置 → 导出下载」里导出，或把目录压成 zip 再发")

    # 和 read_file 用同一套目录白名单。以前这里没有任何边界：
    # 任何绝对路径（含 ~/.ssh 之类的私人文件）都能被复制进下载区并留 7 天。
    try:
        from backend.safety.whitelist import safety_manager
        if not safety_manager.is_path_allowed(p, Path(project_path) if project_path else None):
            return _fail(f"路径 {p} 不在允许的目录内，不能发送。"
                         f"需要的话先在「设置 → 安全 → 允许的目录」里加进来。")
    except Exception as e:
        return _fail(f"安全检查失败，已拒绝发送: {e}")

    try:
        size = p.stat().st_size
    except Exception as e:
        return _fail(f"读取文件信息失败: {e}")
    if size > MAX_BYTES:
        return _fail(f"文件 {_human_size(size)} 超过 100MB 上限，请压缩后再发")

    d = _outbox_dir()
    _cleanup(d)
    token = uuid.uuid4().hex[:16]
    suffix = p.suffix[:12]
    stored = d / f"{token}{suffix}"
    try:
        shutil.copy2(str(p), str(stored))
    except Exception as e:
        return _fail(f"复制文件到发送区失败: {e}")

    meta = {
        "token": token,
        "name": p.name,
        "size": size,
        "source": str(p),
        "note": (note or "").strip(),
        "created": time.time(),
    }
    try:
        (d / f"{token}.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass

    item = {
        "name": p.name,
        "size": _human_size(size),
        "bytes": size,
        "ext": p.suffix.lower().lstrip("."),
        "url": f"/api/files/download?token={token}",
        "note": meta["note"],
    }
    msg = f"已把 {p.name}（{_human_size(size)}）发到对话里，用户可以直接点卡片下载到手机。"
    if auto_corrected:
        msg += f"（原填写的路径不存在，已自动纠正为 {p}）"
    return json.dumps({
        "type": "file_delivery",
        "files": [item],
        "message": msg,
    }, ensure_ascii=False)


def resolve_token(token: str) -> Optional[tuple[Path, dict]]:
    """token -> (实际文件, meta)，供下载接口使用；超过 KEEP_SECONDS 的投递视为过期。"""
    if not token or not token.isascii() or not token.isalnum() or len(token) > 64:
        return None
    d = _outbox_dir()
    meta_file = d / f"{token}.json"
    if not meta_file.exists():
        return None
    try:
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
        created = float(meta.get("created") or 0)
        if created and (time.time() - created) > KEEP_SECONDS:
            return None
    except Exception:
        return None
    for cand in d.glob(f"{token}.*"):
        if cand.suffix != ".json" and cand.is_file():
            return cand, meta
    return None


# ---- 工具 schema ----
def schema() -> dict:
    return {
        "type": "function",
        "function": {
            "name": "send_file_to_user",
            "description": (
                "把文件直接发给用户，用户会在对话里看到一张下载卡片，点一下就能下载到手机。"
                "用户说「把文件发我」「我要这个文件」「下载给我」「发到我手机上」时用它；"
                "改完文件后如果用户本来就是为了拿到文件，也主动发一次。"
                "只能发单个文件，不能发目录。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "要发送的文件路径，相对路径按当前项目目录解析"},
                    "note": {"type": "string", "description": "可选，一句话说明这个文件是什么，显示在下载卡片上"},
                },
                "required": ["path"],
            },
        },
    }


send_file_to_user.schema = schema
