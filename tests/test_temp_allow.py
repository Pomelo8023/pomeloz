"""本次对话临时放行 + 极端危险命令最后确认的回归测试。"""
import asyncio

import pytest
from fastapi.testclient import TestClient

from backend import main as main_mod
from backend.api.task_center import TaskCenter
from backend.api.ws import (
    ConnectionManager,
    clear_session_rules,
    set_task_temp_allow,
    task_temp_allow_active,
)
from backend.config.settings import settings

client = TestClient(main_mod.app)
H = {"X-PomeloZ-Token": settings.api_token}


class FakeActive:
    """只实现 TaskCenter._confirm_locked 需要的字段。"""

    def __init__(self, task_id="chat-temp"):
        self.task_id = task_id
        self.client_id = "client-temp"
        self.state = "running"
        self.confirm_lock = asyncio.Lock()
        self.confirm_event = asyncio.Event()
        self.confirm_result = {}
        self.pending_confirm = None


def test_temp_allow_api_toggle_and_rules_flag():
    tid = "api-temp-chat"
    clear_session_rules(tid)
    r = client.get(f"/api/approvals/rules?task_id={tid}", headers=H)
    assert r.status_code == 200 and r.json()["temp_allow"] is False

    r = client.post("/api/approvals/temp-allow", headers=H,
                    json={"task_id": tid, "enabled": True})
    assert r.status_code == 200 and r.json()["enabled"] is True
    assert task_temp_allow_active(tid) is True
    assert client.get(f"/api/approvals/rules?task_id={tid}", headers=H).json()["temp_allow"] is True

    r = client.post("/api/approvals/temp-allow", headers=H,
                    json={"task_id": tid, "enabled": False})
    assert r.status_code == 200 and r.json()["enabled"] is False
    assert task_temp_allow_active(tid) is False

    assert client.post("/api/approvals/temp-allow", headers=H,
                       json={"task_id": "", "enabled": True}).status_code == 400
    clear_session_rules(tid)


def test_temp_allow_auto_allows_normal_tools():
    tid = "tc-temp-normal"
    clear_session_rules(tid)
    set_task_temp_allow(tid, True)
    try:
        tc = TaskCenter(manager=ConnectionManager())
        active = FakeActive(tid)
        ok = asyncio.run(tc._confirm_locked(active, "write_file", {"path": "a.py"}, "写入 a.py"))
        assert ok is True
        sent = tc.manager.message_queues.get("client-temp", [])
        assert sent and sent[-1]["type"] == "tool_auto_allowed"
        assert sent[-1]["rule_label"] == "本次对话全部允许"
        assert active.pending_confirm is None
    finally:
        clear_session_rules(tid)


def test_temp_allow_still_asks_for_catastrophic_command():
    tid = "tc-temp-hard-floor"
    clear_session_rules(tid)
    set_task_temp_allow(tid, True)
    try:
        tc = TaskCenter(manager=ConnectionManager())
        active = FakeActive(tid)

        async def scenario():
            task = asyncio.create_task(tc._confirm_locked(
                active, "run_shell",
                {"command": "Remove-Item -Recurse -Force C:\\"},
                "极端危险命令",
            ))
            await asyncio.sleep(0.05)
            pending = active.pending_confirm
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            return pending

        pending = asyncio.run(scenario())
        assert pending is not None, "极端危险命令被临时放行自动通过了"
        assert pending["tool_name"] == "run_shell"
    finally:
        clear_session_rules(tid)


def test_clear_session_rules_also_clears_temp_allow():
    tid = "tc-temp-clear"
    set_task_temp_allow(tid, True)
    assert task_temp_allow_active(tid) is True
    clear_session_rules(tid)
    assert task_temp_allow_active(tid) is False


def test_temp_allow_scope_api_and_labels():
    tid = "api-temp-scope"
    clear_session_rules(tid)
    try:
        r = client.post("/api/approvals/temp-allow", headers=H,
                        json={"task_id": tid, "enabled": True, "scope": "file_ops"})
        assert r.status_code == 200 and r.json()["scope"] == "file_ops"
        rules = client.get(f"/api/approvals/rules?task_id={tid}", headers=H).json()
        assert rules["temp_allow"] is True and rules["temp_scope"] == "file_ops"
        assert "改文件" in rules["temp_label"]
        # 非法 scope 不应被静默接受成 one of the scopes
        bad = client.post("/api/approvals/temp-allow", headers=H,
                          json={"task_id": tid, "enabled": True, "scope": "bogus"})
        assert bad.status_code == 400
    finally:
        clear_session_rules(tid)


def test_temp_allow_file_ops_only_covers_in_project_writes(tmp_path):
    from backend.api.ws import task_temp_allow_scope
    tid = "tc-temp-file-ops"
    clear_session_rules(tid)
    set_task_temp_allow(tid, True, scope="file_ops")
    try:
        assert task_temp_allow_scope(tid) == "file_ops"
        tc = TaskCenter(manager=ConnectionManager())
        active = FakeActive(tid)
        active.project_path = str(tmp_path)
        inside = tmp_path / "a.py"
        ok = asyncio.run(tc._confirm_locked(active, "write_file", {"path": str(inside)}, "写入"))
        assert ok is True
        sent = tc.manager.message_queues["client-temp"]
        assert sent[-1]["rule"] == "temp:file_ops"
        assert sent[-1]["rule_label"] == "本对话仅允许改文件"

        outside = tmp_path.parent / "outside-file-ops-test.py"
        async def asks():
            task = asyncio.create_task(tc._confirm_locked(active, "write_file", {"path": str(outside)}, "写外面"))
            await asyncio.sleep(0.05)
            pending = active.pending_confirm
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            return pending
        assert asyncio.run(asks()) is not None, "file_ops 放行不应覆盖项目外写入"
    finally:
        clear_session_rules(tid)


def test_temp_allow_shell_only_covers_ordinary_commands(tmp_path):
    from backend.api.ws import task_temp_allow_scope
    tid = "tc-temp-shell"
    clear_session_rules(tid)
    set_task_temp_allow(tid, True, scope="shell")
    try:
        assert task_temp_allow_scope(tid) == "shell"
        tc = TaskCenter(manager=ConnectionManager())
        active = FakeActive(tid)
        active.project_path = str(tmp_path)
        ok = asyncio.run(tc._confirm_locked(active, "run_shell", {"command": "echo hi"}, "普通命令"))
        assert ok is True
        assert tc.manager.message_queues["client-temp"][-1]["rule"] == "temp:shell"

        # 文件写入不在 shell scope 的放行范围
        async def asks_write():
            task = asyncio.create_task(tc._confirm_locked(active, "write_file", {"path": str(tmp_path / "x.py")}, "写入"))
            await asyncio.sleep(0.05)
            pending = active.pending_confirm
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            return pending
        assert asyncio.run(asks_write()) is not None
    finally:
        clear_session_rules(tid)