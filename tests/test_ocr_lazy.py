"""OCR 懒加载回归：纯文字任务（无图片）不应初始化 OCR 引擎。"""
import asyncio

from backend.agent import ocr as ocr_mod
from backend.agent.main_agent import MainAgent


def test_append_ocr_text_skips_engine_when_no_image(monkeypatch):
    calls = {"n": 0}

    def spy():
        calls["n"] += 1
        return False

    monkeypatch.setattr(ocr_mod, "is_available", spy)

    class _T:
        pass

    t = _T()
    t._append_ocr_text = MainAgent._append_ocr_text.__get__(t, _T)
    msgs = [{"role": "user", "content": "写一个待办工具"}, {"role": "assistant", "content": "好的"}]
    assert asyncio.run(t._append_ocr_text(msgs)) == 0
    assert calls["n"] == 0