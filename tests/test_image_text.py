"""图片 OCR 的单元测试：行聚合、字节输入、多模态消息降级成文字"""
import asyncio
import base64
import io
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.agent import ocr


def R(coro):
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    return loop.run_until_complete(coro)


def _make_png(text: str) -> bytes:
    """用 Pillow 画一张白底黑字的图，给 OCR 做真识别测试"""
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGB", (420, 120), "white")
    d = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=40) if hasattr(ImageFont, "load_default") else None
    try:
        d.text((20, 30), text, fill="black", font=font)
    except TypeError:  # 老版本 Pillow 不支持 size
        d.text((20, 30), text, fill="black")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def test_group_lines_merges_same_row():
    result = [
        ([[10, 10], [60, 10], [60, 30], [10, 30]], "Hello", "0.98"),
        ([[70, 11], [140, 11], [140, 31], [70, 31]], "World", "0.97"),
        ([[10, 60], [90, 60], [90, 80], [10, 80]], "second", "0.9"),
    ]
    lines = ocr._group_lines(result)
    assert lines == ["Hello World", "second"]


def test_group_lines_empty():
    assert ocr._group_lines([]) == []
    assert ocr._group_lines(None) == []


def test_data_url_to_bytes():
    raw = _make_png("PomeloZ")
    url = "data:image/png;base64," + base64.b64encode(raw).decode()
    assert ocr.data_url_to_bytes(url) == raw
    assert ocr.data_url_to_bytes("not-a-data-url") == b""
    assert ocr.data_url_to_bytes("") == b""


@pytest.mark.skipif(not ocr.is_available(), reason="本地没装 rapidocr")
def test_ocr_reads_text_from_bytes():
    raw = _make_png("PomeloZ 2026")
    text = ocr.bytes_to_text(raw)
    assert "Pomelo" in text or "PomeloZ" in text


@pytest.mark.skipif(not ocr.is_available(), reason="本地没装 rapidocr")
def test_ocr_reads_text_from_file(tmp_path):
    raw = _make_png("Hello OCR")
    p = tmp_path / "shot.png"
    p.write_bytes(raw)
    text = ocr.image_to_text(p)
    assert "OCR" in text or "Hello" in text
    # 同一张图第二次走缓存
    assert ocr.image_to_text(p) == text


def test_ocr_missing_file_returns_empty(tmp_path):
    assert ocr.image_to_text(tmp_path / "nope.png") == ""


def test_images_to_text_replaces_image_parts(monkeypatch):
    from backend.agent.main_agent import MainAgent

    async def fake_text(raw: bytes) -> str:
        return "ModuleNotFoundError: no module named 'pandas'"

    monkeypatch.setattr(ocr, "bytes_to_text_async", fake_text)

    msgs = [{
        "role": "user",
        "content": [
            {"type": "text", "text": "这个报错怎么修"},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
        ],
    }]
    agent = MainAgent.__new__(MainAgent)  # 不跑 __init__，只测这个方法
    n = R(MainAgent._images_to_text(agent, msgs))
    assert n == 1
    content = msgs[0]["content"]
    joined = content if isinstance(content, str) else "\n".join(p.get("text", "") for p in content)
    assert "pandas" in joined
    assert "image_url" not in str(msgs[0]["content"])


def test_images_to_text_keeps_plain_messages():
    from backend.agent.main_agent import MainAgent

    agent = MainAgent.__new__(MainAgent)
    msgs = [{"role": "user", "content": "纯文本消息"}]
    assert R(MainAgent._images_to_text(agent, msgs)) == 0
    assert msgs[0]["content"] == "纯文本消息"


def test_append_ocr_text_adds_hint(monkeypatch):
    from backend.agent.main_agent import MainAgent

    async def fake_text(raw: bytes) -> str:
        return "ModuleNotFoundError: no module named 'pandas'"

    monkeypatch.setattr(ocr, "is_available", lambda: True)
    monkeypatch.setattr(ocr, "bytes_to_text_async", fake_text)

    msgs = [{
        "role": "user",
        "content": [
            {"type": "text", "text": "这报错怎么修"},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
        ],
    }]
    agent = MainAgent.__new__(MainAgent)
    n = R(MainAgent._append_ocr_text(agent, msgs))
    assert n == 1
    joined = "\n".join(p.get("text", "") for p in msgs[0]["content"])
    assert "pandas" in joined
    # 原图块要保留（有视觉的模型还能用），只是多了一段文字
    assert any(p.get("type") == "image_url" for p in msgs[0]["content"])


def test_normalize_messages_carries_image_ref(monkeypatch):
    from backend.agent import attachments
    from backend.agent.main_agent import MainAgent

    monkeypatch.setattr(attachments, "ref_to_data_url", lambda r: "data:image/png;base64,AAAA")
    agent = MainAgent.__new__(MainAgent)
    msgs = [{"role": "user", "content": "看这张图", "images": ["pomeloz://uploads/a.png"]}]
    out = agent._normalize_messages(msgs)
    parts = out[0]["content"]
    texts = " ".join(p.get("text", "") for p in parts if p.get("type") == "text")
    # 模型要能拿到真实引用，否则会自己编一个路径去调工具
    assert "pomeloz://uploads/a.png" in texts
    assert any(p.get("type") == "image_url" for p in parts)

