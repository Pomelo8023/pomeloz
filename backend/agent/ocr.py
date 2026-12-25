"""本地 OCR：让没有视觉能力的模型也能「看」截图。

背景：用户主力模型是纯文本的，手机却天天发截图（报错、界面、聊天记录）。
等到模型报 "does not support image input" 再说人话太晚了，这里直接在本地
把图上的文字抠出来，拼成带排版的纯文本喂给模型。

实现选择：
- rapidocr_onnxruntime：pip 装一次，模型自带，离线和中文都稳，单张 1080P
  截图 0.5s 左右；不依赖系统装 tesseract。
- 引擎按需初始化（第一次识别才加载，省启动时间），识别放线程池里跑，
  不阻塞事件循环。
- 结果按 (路径, mtime, 大小) 缓存，同一张图反复发不会重复算。
"""
import asyncio
import logging
import re
import threading
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

MAX_CHARS = 4000          # 单图最多回这么多字，再多对模型也没意义
_cache: dict[tuple, str] = {}
_lock = threading.Lock()
_engine = None
_engine_error: Optional[str] = None


def _get_engine():
    global _engine, _engine_error
    if _engine is not None or _engine_error is not None:
        return _engine
    with _lock:
        if _engine is None and _engine_error is None:
            try:
                from rapidocr_onnxruntime import RapidOCR
                _engine = RapidOCR()
                logger.info("本地 OCR 引擎已就绪（rapidocr）")
            except Exception as e:  # 没装 / 模型损坏
                _engine_error = str(e)
                logger.warning(f"本地 OCR 不可用: {e}")
    return _engine


def is_available() -> bool:
    return _get_engine() is not None


def _group_lines(result) -> list[str]:
    """把检测框按行聚合：同一行的框先按 x 排序，再拼成一行文本。"""
    items = []
    for box, text, score in result or []:
        try:
            ys = [pt[1] for pt in box]
            xs = [pt[0] for pt in box]
            items.append((sum(ys) / len(ys), min(xs), str(text), float(score)))
        except Exception:
            continue
    if not items:
        return []
    items.sort(key=lambda t: (t[0], t[1]))

    lines: list[list] = []
    for y, x, text, score in items:
        if lines and abs(y - lines[-1][0]) <= 9:  # 同一行的容差
            lines[-1][1].append((x, text))
        else:
            lines.append([y, [(x, text)]])
    out = []
    for _, parts in lines:
        parts.sort(key=lambda p: p[0])
        out.append(" ".join(p[1] for p in parts).strip())
    return [ln for ln in out if ln]


def image_to_text(path: Path | str, max_chars: int = MAX_CHARS) -> str:
    """同步识别一张图，失败返回空串（调用方自己兜底）。"""
    p = Path(path)
    if not p.is_file():
        return ""
    try:
        key = (str(p.resolve()), p.stat().st_mtime, p.stat().st_size)
    except OSError:
        return ""
    if key in _cache:
        return _cache[key]

    engine = _get_engine()
    if engine is None:
        return ""
    try:
        result, _ = engine(str(p))
    except Exception as e:
        logger.warning(f"OCR 失败 {p.name}: {e}")
        return ""
    text = "\n".join(_group_lines(result))
    if len(text) > max_chars:
        text = text[:max_chars] + f"\n…（已截断，原长 {len(text)} 字）"
    _cache[key] = text
    if len(_cache) > 200:
        _cache.clear()
    return text


async def image_to_text_async(path: Path | str) -> str:
    return await asyncio.to_thread(image_to_text, path)


def bytes_to_text(raw: bytes, max_chars: int = MAX_CHARS) -> str:
    """直接识别内存里的图片字节（消息里的 data URL 用得上，不用回盘找文件）。"""
    if not raw:
        return ""
    import hashlib
    key = ("bytes", hashlib.sha1(raw).hexdigest())
    if key in _cache:
        return _cache[key]
    engine = _get_engine()
    if engine is None:
        return ""
    try:
        result, _ = engine(raw)
    except Exception as e:
        logger.warning(f"OCR(bytes) 失败: {e}")
        return ""
    text = "\n".join(_group_lines(result))
    if len(text) > max_chars:
        text = text[:max_chars] + f"\n…（已截断，原长 {len(text)} 字）"
    _cache[key] = text
    if len(_cache) > 200:
        _cache.clear()
    return text


async def bytes_to_text_async(raw: bytes) -> str:
    return await asyncio.to_thread(bytes_to_text, raw)


def data_url_to_bytes(data_url: str) -> bytes:
    import base64
    m = re.match(r"^data:image/[a-z0-9.+-]+;base64,(.+)$", data_url or "", re.I | re.S)
    if not m:
        return b""
    try:
        return base64.b64decode(m.group(1), validate=False)
    except Exception:
        return b""

