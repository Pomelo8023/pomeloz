"""Reviewer 返回值类型回归：ResilientChatClient.chat() 返回纯文本 str。

历史 bug：review_delivery 用 getattr(resp, "content", "") 取内容，对 str 永远得空串，
导致审查员每次都报「未返回 JSON」被 fail-open 跳过（实测 05_game 任务日志可见）。
"""
import asyncio

from backend.agent import reviewer as rv_mod


class _StrClient:
    """与真实 ResilientChatClient.chat 一致：返回 str。"""

    async def chat(self, messages, **kwargs):
        return '```json\n{"verdict": "block", "blockers": ["缺少重新开始按钮"], "suggestions": ["加音效"]}\n```'


class _ObjClient:
    """兼容对象式返回值（.content）。"""

    class _R:
        content = '{"verdict": "pass", "blockers": [], "suggestions": []}'

    async def chat(self, messages, **kwargs):
        return self._R()


class _DictClient:
    async def chat(self, messages, **kwargs):
        return {"content": '{"verdict": "block", "blockers": ["计分未实现"]}'}


def _patch(monkeypatch, client):
    class FakeRegistry:
        @staticmethod
        def get_resilient_client(*a, **k):
            return client

    monkeypatch.setattr("backend.llm.registry.registry", FakeRegistry(), raising=False)


def test_reviewer_accepts_plain_string_return(monkeypatch, tmp_path):
    (tmp_path / "demo.py").write_text("print('hi')\n", encoding="utf-8")
    _patch(monkeypatch, _StrClient())
    res = asyncio.run(
        rv_mod.review_delivery(goal="g", checklist=[], project_path=str(tmp_path), draft_final="d", machine_evidence="m")
    )
    assert res.get("skipped") is not True
    assert res["verdict"] == "block"
    assert res["blockers"] == ["缺少重新开始按钮"]


def test_reviewer_still_accepts_object_and_dict(monkeypatch, tmp_path):
    (tmp_path / "demo.py").write_text("print('hi')\n", encoding="utf-8")
    _patch(monkeypatch, _ObjClient())
    res = asyncio.run(
        rv_mod.review_delivery(goal="g", checklist=[], project_path=str(tmp_path), draft_final="d", machine_evidence="m")
    )
    assert res["verdict"] == "pass" and res.get("skipped") is not True

    _patch(monkeypatch, _DictClient())
    res2 = asyncio.run(
        rv_mod.review_delivery(goal="g", checklist=[], project_path=str(tmp_path), draft_final="d", machine_evidence="m")
    )
    assert res2["verdict"] == "block" and res2["blockers"] == ["计分未实现"]