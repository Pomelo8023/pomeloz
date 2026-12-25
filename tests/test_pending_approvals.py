"""待审批列表：GET /api/approvals/pending（审批 + 选项提问）"""
import time
from types import SimpleNamespace

from fastapi.testclient import TestClient

from backend import main as main_mod
from backend.api.ws import manager, task_center
from backend.config.settings import settings

client = TestClient(main_mod.app)
H = {"X-PomeloZ-Token": settings.api_token}


def test_pending_approvals_empty():
    manager.pending_confirms.clear()
    r = client.get("/api/approvals/pending", headers=H)
    assert r.status_code == 200
    assert r.json() == {"approvals": [], "count": 0}


def test_pending_approvals_lists_waiting_task():
    manager.pending_confirms.clear()
    manager.remember_confirm("phone", {
        "request_id": "r1",
        "task_id": "t-123",
        "tool_name": "run_command",
        "description": "执行 npm run build",
        "since": time.time() - 12,
    })
    try:
        d = client.get("/api/approvals/pending", headers=H).json()
        assert d["count"] == 1
        a = d["approvals"][0]
        assert a["kind"] == "approval"
        assert a["task_id"] == "t-123"
        assert a["tool_name"] == "run_command"
        assert a["waited_seconds"] >= 11
    finally:
        manager.pending_confirms.clear()


def test_pending_approvals_includes_waiting_question():
    manager.pending_confirms.clear()
    task_center.running["q-task"] = SimpleNamespace(
        task_id="q-task",
        pending_question={
            "request_id": "q-1",
            "task_id": "q-task",
            "question": "你想吃哪种水果？",
            "since": time.time() - 8,
        },
    )
    try:
        d = client.get("/api/approvals/pending", headers=H).json()
        assert d["count"] == 1
        q = d["approvals"][0]
        assert q["kind"] == "question"
        assert q["task_id"] == "q-task"
        assert q["tool_name"] == "ask_user"
        assert q["description"] == "你想吃哪种水果？"
        assert q["request_id"] == "q-1"
        assert q["waited_seconds"] >= 7
    finally:
        task_center.running.pop("q-task", None)


def test_pending_approvals_requires_token():
    assert client.get("/api/approvals/pending").status_code == 401
