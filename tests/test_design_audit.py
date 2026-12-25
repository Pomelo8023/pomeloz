"""设计检查回归：对话项目锁定、删除运行中任务、上传图片清理、目录浏览/导出安全"""
import asyncio
import json
import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


def _client():
    from backend.config.settings import settings
    headers = {"X-PomeloZ-Token": settings.api_token} if settings.api_token else {}
    return TestClient(__import__("backend.main", fromlist=["app"]).app, headers=headers)


def test_existing_task_project_path_is_locked(tmp_path, monkeypatch):
    """续聊已有对话时，即使前端传错项目路径，也必须沿用对话自己的项目"""
    from backend.agent.main_agent import MainAgent
    from backend.api import ws

    monkeypatch.setattr(ws.settings, "data_dir", tmp_path, raising=False)
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    (tasks / "task-lock.json").write_text(json.dumps({
        "id": "task-lock", "title": "t", "status": "completed", "progress": 100,
        "current_step": "", "messages": [], "events": [], "project_path": r"C:\work\ProjectA",
    }), encoding="utf-8")

    captured = {}

    async def fake_submit(**kwargs):
        captured.update(kwargs)
        return None, "stop-here"

    monkeypatch.setattr(ws.task_center, "submit", fake_submit)
    res = asyncio.run(ws.handle_user_message("c1", {
        "task_id": "task-lock", "content": "继续", "project_path": r"C:\work\ProjectB",
    }))
    assert res["ok"] is False
    assert str(captured["project_path"]) == r"C:\work\ProjectA"
    assert MainAgent  # 保持导入用于 monkeypatch 环境


def test_delete_task_cancels_running_and_cleans_only_its_uploads(tmp_path, monkeypatch):
    """删除对话：取消运行中任务；只清理该对话引用过且无人再用的图片"""
    from backend.api import rest as rest_mod
    from backend.api import ws

    monkeypatch.setattr(rest_mod.settings, "data_dir", tmp_path, raising=False)
    monkeypatch.setattr(ws.settings, "data_dir", tmp_path, raising=False)

    tasks = tmp_path / "tasks"
    tasks.mkdir()
    (tasks / "t-del.json").write_text(json.dumps({
        "id": "t-del", "title": "删我", "status": "running", "progress": 10,
        "current_step": "", "messages": [
            {"role": "user", "content": "看图", "images": ["pomeloz://uploads/mine.png"]},
        ], "events": [], "project_path": None,
    }), encoding="utf-8")
    (tasks / "t-other.json").write_text(json.dumps({
        "id": "t-other", "title": "留着", "status": "completed", "progress": 100,
        "current_step": "", "messages": [
            {"role": "user", "content": "看图", "images": ["pomeloz://uploads/other.png"]},
        ], "events": [], "project_path": None,
    }), encoding="utf-8")
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    old = time.time() - 3 * 86400
    for name in ("mine.png", "other.png", "stray.png"):
        f = uploads / name
        f.write_bytes(b"x")
        os.utime(f, (old, old))

    cancelled = []

    async def fake_cancel(task_id):
        cancelled.append(task_id)
        return True

    monkeypatch.setattr(ws.task_center, "cancel_task_by_id", fake_cancel, raising=False)

    r = _client().delete("/api/tasks/t-del")
    assert r.status_code == 200
    assert cancelled == ["t-del"]
    assert not (tasks / "t-del.json").exists()
    assert not (uploads / "mine.png").exists()      # 被删对话自己的图 → 清掉
    assert (uploads / "other.png").exists()        # 别的对话在用 → 留着
    assert (uploads / "stray.png").exists()        # 不属于被删对话的孤图 → 不能误删


def test_deleted_task_tombstone_blocks_resurrection(tmp_path, monkeypatch):
    """已删除任务的异步收尾即使再落盘，也不能把对话写回来"""
    from backend.agent.main_agent import MainAgent, TaskState
    from backend.config.settings import settings

    monkeypatch.setattr(settings, "data_dir", tmp_path, raising=False)
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    tid = f"del-{time.time_ns()}"
    (tasks / f"{tid}.json").write_text("{}", encoding="utf-8")
    agent = MainAgent(harness_name="universal")
    agent.task = TaskState(id=tid, title="x", status="running", progress=0, current_step="")
    assert MainAgent.delete_task_file(tid) is True
    agent._save_state(force=True)
    assert not (tasks / f"{tid}.json").exists()
    assert MainAgent.record_task_failure(tid, "boom") is None
    assert MainAgent.update_task_fields(tid, title="back") is None
    assert not (tasks / f"{tid}.json").exists()


def test_browse_and_new_folder_restricted_to_allowed_dirs(tmp_path, monkeypatch):
    from backend.api import rest as rest_mod
    from backend.safety.whitelist import safety_manager

    monkeypatch.setattr(safety_manager, "allowed_dirs", [tmp_path.resolve()])
    base = tmp_path / "proj"
    base.mkdir()
    client = _client()

    ok = client.get("/api/browse", params={"path": str(base)})
    assert ok.status_code == 200
    assert ok.json()["current"] == str(base.resolve())

    outside = client.get("/api/browse", params={"path": str(tmp_path.parent)})
    assert outside.status_code == 403

    bad_name = client.post("/api/browse/new_folder", json={"path": str(base), "name": "../evil"})
    assert bad_name.status_code == 400
    assert not (tmp_path / "evil").exists()

    outside_new = client.post("/api/browse/new_folder", json={"path": str(tmp_path.parent), "name": "evil"})
    assert outside_new.status_code == 403

    good = client.post("/api/browse/new_folder", json={"path": str(base), "name": "新目录"})
    assert good.status_code == 200
    assert Path(good.json()["path"]).is_dir()
    assert rest_mod  # 保持引用清晰


def test_export_rejects_project_outside_allowed_dirs(tmp_path, monkeypatch):
    from backend.safety.whitelist import safety_manager

    allowed = tmp_path / "allowed"
    allowed.mkdir()
    monkeypatch.setattr(safety_manager, "allowed_dirs", [allowed.resolve()])
    client = _client()
    r = client.get("/api/export/stats", params={"scope": "all", "project_path": str(tmp_path)})
    assert r.status_code == 403