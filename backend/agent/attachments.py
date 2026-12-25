"""对话图片附件：手机截图上来的图，存盘 + 喂给模型时转 data URL。

为什么不直接把 base64 塞进 task.messages：
- 一张手机截图 base64 后 1~3MB，任务 JSON 每轮都会整体重写一次，
  几张图就能把 `.pomeloz/data/tasks/*.json` 撑到几十 MB；
- 所以消息里只存 `pomeloz://uploads/xxx.jpg` 这种轻引用，
  真正发请求时才在内存里转成 data URL（并且只转最近几条消息的图）。
"""
import base64
import binascii
import logging
import re
import time
import uuid
from collections import OrderedDict
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

REF_PREFIX = "pomeloz://uploads/"
MAX_IMAGE_BYTES = 8 * 1024 * 1024  # 单图 8MB（压缩后的截图远小于这个数）

_MIME_BY_EXT = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
}

# 已读过的图片字节缓存（LRU 上限 12 张），避免每轮请求重复读盘，也防止长跑内存无限膨胀
_DATA_URL_CACHE_MAX = 12
_data_url_cache: "OrderedDict[str, str]" = OrderedDict()


def uploads_dir() -> Path:
    from backend.config.settings import settings
    d = Path(settings.data_dir) / "uploads"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _split_data_url(data_url: str) -> Optional[tuple[str, bytes]]:
    m = re.match(r"^data:(image/[a-z0-9.+-]+);base64,(.+)$", data_url or "", re.I | re.S)
    if not m:
        return None
    mime = m.group(1).lower()
    try:
        raw = base64.b64decode(m.group(2), validate=False)
    except (binascii.Error, ValueError):
        return None
    return mime, raw


def save_upload(data_url: str, name: str = "") -> Optional[str]:
    """把一张 data URL 图片落盘，返回 pomeloz://uploads/<file> 引用。失败返回 None。"""
    parsed = _split_data_url(data_url)
    if not parsed:
        return None
    mime, raw = parsed
    if not raw or len(raw) > MAX_IMAGE_BYTES:
        logger.warning("图片为空或超过 8MB，已忽略")
        return None
    ext = ".png"
    for e, m in _MIME_BY_EXT.items():
        if m == mime:
            ext = e
            break
    fname = f"{int(time.time())}_{uuid.uuid4().hex[:8]}{ext}"
    try:
        d = uploads_dir()
        (d / fname).write_bytes(raw)
    except Exception as e:
        logger.error(f"保存图片失败: {e}")
        return None
    return f"{REF_PREFIX}{fname}"


def ref_to_path(ref: str) -> Optional[Path]:
    if not isinstance(ref, str) or not ref.startswith(REF_PREFIX):
        return None
    name = ref[len(REF_PREFIX):]
    safe = re.sub(r"[^A-Za-z0-9_.-]", "", name)
    if not safe:
        return None
    p = uploads_dir() / safe
    return p if p.is_file() else None


def ref_to_data_url(ref: str) -> Optional[str]:
    if ref in _data_url_cache:
        _data_url_cache.move_to_end(ref)
        return _data_url_cache[ref]
    p = ref_to_path(ref)
    if not p:
        return None
    mime = _MIME_BY_EXT.get(p.suffix.lower(), "image/png")
    try:
        b64 = base64.b64encode(p.read_bytes()).decode("ascii")
    except Exception:
        return None
    url = f"data:{mime};base64,{b64}"
    _data_url_cache[ref] = url
    _data_url_cache.move_to_end(ref)
    while len(_data_url_cache) > _DATA_URL_CACHE_MAX:
        _data_url_cache.popitem(last=False)
    return url
