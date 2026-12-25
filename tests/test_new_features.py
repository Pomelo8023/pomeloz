"""本轮新增能力测试：任务级文件回滚、诊断接口、模型路由透明化。"""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend import main as main_mod
from backend.agent import checkpoints as ck
from backend.agent import trace as trace_mod
from backend.config.settings import settings
from backend.safety.whitelist import safety_manager

client = TestClient(main_mod.app)
H = {"X-PomeloZ-Token": settings.api_token}


def R(coro):
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    return loop.run_until_complete(coro)


def _setup_dirs(tmp_path, monkeypatch):
    monkeypatch.setattr(ck, "CKPT_DIR", tmp_path / "ckpt")
    monkeypatch.setattr(trace_mod, "TRACE_DIR", tmp_path / "traces")
    monkeypatch.setattr(safety_manager, "project_roots", [tmp_path.resolve()])
    monkeypatch.setattr(settings, "data_dir", tmp_path)


def test_shell_direct_disk_changes_tracked_and_rollback(tmp_path, monkeypatch):
    from backend.tools import shell as shell_mod

    _setup_dirs(tmp_path, monkeypatch)
    work = tmp_path / "work"
    work.mkdir()
    a = work / "a.txt"
    a.write_text("old\n", encoding="utf-8")
    empty = work / "empty.txt"
    empty.write_text("", encoding="utf-8")

    async def fake_exec(command, timeout=60, project_path=None):
        # 模拟 shell 直接改盘：改已有文件、填充空文件、建新文件、删文件
        a.write_text("changed by shell\n", encoding="utf-8")
        empty.write_text("now filled\n", encoding="utf-8")
        (work / "created_by_shell.py").write_text("print(1)\n", encoding="utf-8")
        return "done"

    monkeypatch.setattr(shell_mod, "_run_shell_exec", fake_exec)
    ck.set_current_task("task-shell-rb")
    try:
        assert R(shell_mod.run_shell('python -c "print(1)"', project_path=work)) == "done"
        info = ck.rollback_info("task-shell-rb")
        assert info["available"] is True
        assert info["by_shell"] == 3
        assert info["modified"] == 2 and info["created"] == 1

        res = ck.rollback_task("task-shell-rb")
        assert res["ok"] is True
        assert res["restored"] == 2 and res["deleted"] == 1
        assert a.read_text(encoding="utf-8") == "old\n"
        assert empty.read_text(encoding="utf-8") == ""
        assert not (work / "created_by_shell.py").exists()

        # 回滚后继续用 shell 改文件 = 开启新一轮基线，仍可再次回滚
        async def fake_exec2(command, timeout=60, project_path=None):
            a.write_text("second round\n", encoding="utf-8")
            return "done2"

        monkeypatch.setattr(shell_mod, "_run_shell_exec", fake_exec2)
        assert R(shell_mod.run_shell('python -c "print(2)"', project_path=work)) == "done2"
        info2 = ck.rollback_info("task-shell-rb")
        assert info2["available"] is True and info2["by_shell"] == 1
        res2 = ck.rollback_task("task-shell-rb")
        assert res2["ok"] is True and res2["restored"] == 1
        assert a.read_text(encoding="utf-8") == "old\n"
    finally:
        ck.set_current_task(None)


def test_file_tools_record_created_and_modified_rollback(tmp_path, monkeypatch):
    from backend.tools.file_ops import edit_file, write_file

    _setup_dirs(tmp_path, monkeypatch)
    work = tmp_path / "work"
    work.mkdir()
    existing = work / "demo.py"
    existing.write_text("a = 1\n", encoding="utf-8")
    created = work / "new_file.py"
    ck.set_current_task("task-rb-tools")
    try:
        assert "已写入" in R(write_file(str(created), "x = 1\n"))
        assert "已写入" in R(write_file(str(existing), "a = 2\n"))
        assert "已替换" in R(edit_file(str(existing), "a = 2", "a = 3"))

        info = ck.rollback_info("task-rb-tools")
        assert info["available"] is True
        assert info["modified"] == 1 and info["created"] == 1

        res = ck.rollback_task("task-rb-tools")
        assert res["ok"] is True
        assert res["restored"] == 1 and res["deleted"] == 1
        assert existing.read_text(encoding="utf-8") == "a = 1\n"
        assert not created.exists()

        # 已回滚过，不能重复执行
        assert ck.rollback_task("task-rb-tools")["ok"] is False
        assert ck.rollback_info("task-rb-tools")["available"] is False

        # 回滚后继续修改 = 开启新一轮基线
        assert "已替换" in R(edit_file(str(existing), "a = 1", "a = 9"))
        info2 = ck.rollback_info("task-rb-tools")
        assert info2["available"] is True and info2["modified"] == 1
        res2 = ck.rollback_task("task-rb-tools")
        assert res2["ok"] is True
        assert existing.read_text(encoding="utf-8") == "a = 1\n"
    finally:
        ck.set_current_task(None)


def test_rollback_endpoint_and_failed_retry_state(tmp_path, monkeypatch):
    _setup_dirs(tmp_path, monkeypatch)
    work = tmp_path / "work"
    work.mkdir()
    f = work / "app.py"
    f.write_text("old\n", encoding="utf-8")
    ck.set_current_task("task-rb-api")
    try:
        ck.checkpoint(f)
        f.write_text("new\n", encoding="utf-8")
    finally:
        ck.set_current_task(None)

    got = client.get("/api/tasks/task-rb-api/checkpoints", headers=H)
    assert got.status_code == 200
    data = got.json()
    assert data["rollback"]["available"] is True
    assert data["rollback"]["modified"] == 1

    r = client.post("/api/tasks/task-rb-api/rollback", headers=H)
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok" and body["restored"] == 1
    assert f.read_text(encoding="utf-8") == "old\n"

    # 第二次调用给出明确错误
    r2 = client.post("/api/tasks/task-rb-api/rollback", headers=H)
    assert r2.status_code == 400 and "已经回滚过" in r2.json()["detail"]


def test_rollback_partial_failure_keeps_retryable(tmp_path, monkeypatch):
    _setup_dirs(tmp_path, monkeypatch)
    work = tmp_path / "work"
    work.mkdir()
    f = work / "a.py"
    f.write_text("old", encoding="utf-8")
    ck.set_current_task("task-rb-fail")
    try:
        ck.checkpoint(f)
        f.write_text("new", encoding="utf-8")
        # 模拟备份文件丢失
        for p in (tmp_path / "ckpt" / "task-rb-fail" / "_rollback" / "files").iterdir():
            p.unlink()
        res = ck.rollback_task("task-rb-fail")
        assert res["ok"] is False and res["failed"]
        assert ck.rollback_info("task-rb-fail")["available"] is True
    finally:
        ck.set_current_task(None)


def test_trace_model_stats_and_diagnostics(tmp_path, monkeypatch):
    _setup_dirs(tmp_path, monkeypatch)
    tid = "task-diag-1"
    t = trace_mod.TaskTrace(tid, "诊断测试")
    t.mark("model_route", json.dumps({
        "mode": "hybrid", "target": "cloud",
        "primary": {"provider": "agnes", "model": "agnes-3.0-flash"},
        "fallbacks": [{"provider": "glm", "model": "glm-4-flash"}],
        "reason": "混合模式：归类为云端任务",
    }, ensure_ascii=False), limit=2000)
    t.record_model(1, "agnes", "agnes-3.0-flash", 1.25,
                   usage={"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120})
    t.record_model(2, "glm", "glm-4-flash", 0.5, ok=False, error="timeout", fallback=True)
    t.record_model(2, "glm", "glm-4-flash", 0.4,
                   usage={"prompt_tokens": 50, "completion_tokens": 10, "total_tokens": 60}, fallback=True)
    t.record_outcome(SimpleNamespace(
        name="edit_file", ok=False, elapsed=0.3, error_kind="permission", meta={},
        args={"path": "a.py", "old_string": "secret body should be truncated"},
        result="",
    ))
    summary = t.close()
    assert summary["model_calls"] == 3
    assert summary["model_failed"] == 1
    assert summary["model_fallbacks"] == 2
    assert summary["prompt_tokens"] == 150
    assert summary["completion_tokens"] == 30
    assert summary["total_tokens"] == 180
    assert summary["per_model"]["agnes/agnes-3.0-flash"] == 1

    r = client.get(f"/api/tasks/{tid}/trace", headers=H)
    assert r.status_code == 200
    entries = r.json()["entries"]
    assert any(e.get("model_call") for e in entries)
    assert any(e.get("mark") == "model_route" for e in entries)

    d = client.get(f"/api/tasks/{tid}/diagnostics", headers=H)
    assert d.status_code == 200
    diag = d.json()
    assert diag["app"]["name"] == "PomeloZ" and "version" in diag["app"]
    assert diag["task"]["id"] == tid
    assert diag["trace_summary"]["model_calls"] == 3
    assert diag["model_route"]["primary"]["provider"] == "agnes"
    assert len(diag["recent_model_calls"]) == 3
    assert diag["recent_errors"][0]["tool"] == "edit_file"
    assert diag["rollback"]["available"] is False
    raw = json.dumps(diag, ensure_ascii=False)
    assert "secret body" not in raw
    assert "messages" not in diag["task"]


def test_provider_route_api_hides_secrets():
    r = client.get("/api/providers/route?task_type=code_generation", headers=H)
    assert r.status_code == 200
    d = r.json()
    assert set(d.keys()) >= {"mode", "target", "primary", "fallbacks", "reason", "fallback_used"}
    assert set(d["primary"].keys()) == {"provider", "model"}
    for fb in d["fallbacks"]:
        assert set(fb.keys()) == {"provider", "model"}
    text = json.dumps(d, ensure_ascii=False).lower()
    assert "api_key" not in text and "apikey" not in text and "sk-" not in text


def test_load_trace_missing_returns_none(tmp_path, monkeypatch):
    monkeypatch.setattr(trace_mod, "TRACE_DIR", tmp_path / "none")
    assert trace_mod.load_trace("does-not-exist") is None
    r = client.get("/api/tasks/does-not-exist/trace", headers=H)
    assert r.status_code == 404