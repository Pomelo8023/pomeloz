"""可靠发送：POST /api/tasks/{id}/messages"""
from types import SimpleNamespace

from fastapi.testclient import TestClient

from backend import main as main_mod
from backend.api import ws as ws_mod
from backend.config.settings import settings

client = TestClient(main_mod.app)
H = {"X-PomeloZ-Token": settings.api_token}


def _clear_msg_cache():
    ws_mod._MESSAGE_ACKS.clear()
    ws_mod._MESSAGE_ACK_ORDER.clear()


def test_send_message_ack_and_idempotent(monkeypatch):
    _clear_msg_cache()
    calls = []

    async def fake_submit(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(task_id=kwargs["requested_task_id"], state="running"), None

    monkeypatch.setattr(ws_mod.task_center, "submit", fake_submit)
    body = {
        "content": "你好",
        "message_id": "m-123",
        "client_id": "phone-1",
    }
    r1 = client.post("/api/tasks/http-msg-1/messages", json=body, headers=H)
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["ok"] is True
    assert d1["status"] == "accepted"
    assert d1["task_id"] == "http-msg-1"
    assert d1["message_id"] == "m-123"
    assert d1.get("duplicate") is not True

    # 同一条消息重试（网络超时后重发）：返回同一确认，不重复创建任务
    r2 = client.post("/api/tasks/http-msg-1/messages", json=body, headers=H)
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["duplicate"] is True
    assert d2["task_id"] == "http-msg-1"
    assert len(calls) == 1


def test_send_message_conflict_returns_409(monkeypatch):
    _clear_msg_cache()

    async def fake_submit(**kwargs):
        return None, "这个对话还在执行上一条任务，等它完成或取消后再继续。"

    monkeypatch.setattr(ws_mod.task_center, "submit", fake_submit)
    r = client.post(
        "/api/tasks/http-msg-2/messages",
        json={"content": "继续", "message_id": "m-conflict", "client_id": "phone-1"},
        headers=H,
    )
    assert r.status_code == 409
    assert "还在执行" in r.json()["detail"]


def test_send_message_empty_rejected():
    _clear_msg_cache()
    r = client.post(
        "/api/tasks/http-msg-3/messages",
        json={"content": "   ", "message_id": "m-empty", "client_id": "phone-1"},
        headers=H,
    )
    assert r.status_code == 409
    assert "空" in r.json()["detail"]


def test_send_message_requires_auth():
    _clear_msg_cache()
    r = client.post("/api/tasks/http-msg-4/messages", json={"content": "hi"})
    assert r.status_code == 401