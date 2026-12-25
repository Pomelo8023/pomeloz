"""对话消息分页接口：GET /api/tasks/{id}/messages"""
import json

from fastapi.testclient import TestClient

from backend import main as main_mod
from backend.api import rest as rest_mod
from backend.config.settings import settings

client = TestClient(main_mod.app)
H = {"X-PomeloZ-Token": settings.api_token}


def _fake_task(monkeypatch, tmp_path, count=25):
    tasks_dir = tmp_path / "tasks"
    tasks_dir.mkdir()
    task = {
        "id": "pagetest",
        "title": "分页",
        "status": "completed",
        "messages": [
            {"role": "user" if i % 2 == 0 else "assistant", "content": f"m{i}"} for i in range(count)
        ],
    }
    (tasks_dir / "pagetest.json").write_text(json.dumps(task, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(rest_mod.settings, "data_dir", tmp_path, raising=False)
    return task


def test_messages_tail_page(monkeypatch, tmp_path):
    _fake_task(monkeypatch, tmp_path)
    r = client.get("/api/tasks/pagetest/messages?limit=10", headers=H)
    assert r.status_code == 200
    d = r.json()
    assert d["total"] == 25
    assert d["start"] == 15 and d["end"] == 25
    assert len(d["messages"]) == 10
    assert d["messages"][-1]["content"] == "m24"
    assert d["has_more"] is True


def test_messages_before_cursor(monkeypatch, tmp_path):
    _fake_task(monkeypatch, tmp_path)
    d = client.get("/api/tasks/pagetest/messages?before=15&limit=10", headers=H).json()
    assert (d["start"], d["end"]) == (5, 15)
    assert d["messages"][0]["content"] == "m5"
    assert d["has_more"] is True

    d2 = client.get("/api/tasks/pagetest/messages?before=5&limit=10", headers=H).json()
    assert (d2["start"], d2["end"]) == (0, 5)
    assert d2["has_more"] is False


def test_messages_limit_capped(monkeypatch, tmp_path):
    _fake_task(monkeypatch, tmp_path)
    d = client.get("/api/tasks/pagetest/messages?limit=9999", headers=H).json()
    assert len(d["messages"]) == 25  # 上限 200，但只有 25 条


def test_messages_missing_task(monkeypatch, tmp_path):
    _fake_task(monkeypatch, tmp_path)
    assert client.get("/api/tasks/nope/messages", headers=H).status_code == 404


def test_messages_requires_token(monkeypatch, tmp_path):
    _fake_task(monkeypatch, tmp_path)
    assert client.get("/api/tasks/pagetest/messages").status_code == 401
