"""会话级"别再问"：规则归纳、放行、撤销

作用域是**整个对话**：一轮任务结束后规则继续有效，直到删对话 / 手动撤销 / 重启后端。
以前在每轮 agent 结束时 clear，用户点了「本次都允许」下一轮又被问，就是这个坑。
"""
import asyncio
import types

from fastapi.testclient import TestClient

from backend import main as main_mod
from backend.api import relay_client as rc
from backend.api import ws as ws_mod
from backend.config.settings import settings

client = TestClient(main_mod.app)
H = {"X-PomeloZ-Token": settings.api_token}


def test_confirm_rule_for_shell_uses_command_prefix():
    assert ws_mod.confirm_rule("run_command", {"command": "git add -A && git commit -m x"}) == "cmd:git add"
    assert ws_mod.confirm_rule("run_command", {"command": "npm run build"}) == "cmd:npm run build"
    # 参数不参与规则，同一个前缀不会因为换了参数又问一遍
    assert ws_mod.confirm_rule("run_command", {"command": "npm run build --silent"}) == "cmd:npm run build"


def test_confirm_rule_for_non_shell_tool():
    assert ws_mod.confirm_rule("write_file", {"path": "a.txt"}) == "tool:write_file"


def test_rule_label_is_readable():
    assert "git commit" in ws_mod.rule_label("cmd:git commit")
    assert "write_file" in ws_mod.rule_label("tool:write_file")


def test_rules_api_add_list_and_clear():
    ws_mod.SESSION_ALLOW.clear()
    ws_mod.SESSION_ALLOW.add(("t-1", "cmd:git commit"))
    d = client.get("/api/approvals/rules?task_id=t-1", headers=H).json()
    assert d["count"] == 1 and d["rules"][0]["rule"] == "cmd:git commit"

    r = client.delete("/api/approvals/rules?task_id=t-1", headers=H).json()
    assert r["removed"] == 1
    assert ws_mod.SESSION_ALLOW == set()


def test_clear_session_rules_on_task_end():
    ws_mod.SESSION_ALLOW.clear()
    ws_mod.SESSION_ALLOW.add(("t-2", "cmd:npm run build"))
    ws_mod.SESSION_ALLOW.add(("t-3", "cmd:git push"))
    ws_mod.clear_session_rules("t-2")
    assert ("t-2", "cmd:npm run build") not in ws_mod.SESSION_ALLOW
    assert ("t-3", "cmd:git push") in ws_mod.SESSION_ALLOW
    ws_mod.SESSION_ALLOW.clear()


def test_rule_survives_next_round_of_same_conversation():
    """同一对话的第二轮：规则还在（这正是用户抱怨“点了还在问”的地方）。"""
    ws_mod.SESSION_ALLOW.clear()
    ws_mod.remember_session_rule("t-round", "cmd:python", permanent=True)
    # 第二轮只是又跑了一次任务，没人调 clear → 规则必须仍然生效
    assert ws_mod.session_rule_active("t-round", "cmd:python") is True
    ws_mod.clear_session_rules("t-round")


def test_rule_does_not_leak_to_another_conversation():
    ws_mod.SESSION_ALLOW.clear()
    ws_mod.remember_session_rule("t-a", "cmd:python", permanent=True)
    assert ws_mod.session_rule_active("t-a", "cmd:python") is True
    assert ws_mod.session_rule_active("t-b", "cmd:python") is False
    ws_mod.clear_session_rules("t-a")


def test_rule_table_is_capped():
    """规则表不能无限长：超过上限淘汰最早的，但不会误删别的对话。"""
    ws_mod.SESSION_ALLOW.clear()
    ws_mod.SESSION_ALLOW_ORDER.clear()
    keep = "t-keep"
    ws_mod.remember_session_rule(keep, "tool:read_file", permanent=True)
    for i in range(ws_mod.MAX_RULES_PER_TASK + 5):
        ws_mod.remember_session_rule("t-many", f"cmd:c{i}", permanent=True)
    assert len(ws_mod.SESSION_ALLOW_ORDER["t-many"]) == ws_mod.MAX_RULES_PER_TASK
    assert ws_mod.session_rule_active("t-many", "cmd:c0") is False
    assert ws_mod.session_rule_active("t-many", f"cmd:c{ws_mod.MAX_RULES_PER_TASK + 4}") is True
    assert ws_mod.session_rule_active(keep, "tool:read_file") is True
    ws_mod.SESSION_ALLOW.clear()
    ws_mod.SESSION_ALLOW_ORDER.clear()


def _fake_agent(task_id: str):
    return types.SimpleNamespace(task=types.SimpleNamespace(id=task_id))


def test_relay_confirm_auto_allows_remembered_rule(monkeypatch):
    """手机走外网 relay 时，也要认同一套规则，不能换条链路就重新问。"""
    ws_mod.SESSION_ALLOW.clear()
    ws_mod.remember_session_rule("t-relay", "cmd:python", permanent=True)
    monkeypatch.setattr(rc, "_current_agent", _fake_agent("t-relay"))
    sent = []

    async def fake_send(ev):
        sent.append(ev)

    monkeypatch.setattr(rc, "send_to_phone", fake_send)
    ok = asyncio.run(rc._remote_confirm("run_shell", {"command": 'python -c "print(1)"'}, "执行命令"))
    assert ok is True
    assert sent and sent[0]["type"] == "tool_auto_allowed"
    ws_mod.clear_session_rules("t-relay")


def test_relay_confirm_allow_session_remembers_rule(monkeypatch):
    """relay 上点「本次都允许」，要把规则记下来，下一轮不再问。"""
    ws_mod.SESSION_ALLOW.clear()
    monkeypatch.setattr(rc, "_current_agent", _fake_agent("t-relay2"))
    sent = []

    async def fake_send(ev):
        sent.append(ev)
        pend = rc._pending_confirm
        if ev.get("type") == "tool_confirm" and pend:
            pend["holder"]["confirmed"] = True
            pend["holder"]["allow_session"] = True
            pend["event"].set()

    monkeypatch.setattr(rc, "send_to_phone", fake_send)
    ok = asyncio.run(rc._remote_confirm("run_shell", {"command": "npm run build"}, "执行命令"))
    assert ok is True
    assert ws_mod.session_rule_active("t-relay2", "cmd:npm run build") is True
    assert any(ev.get("type") == "tool_rule_added" for ev in sent)
    ws_mod.clear_session_rules("t-relay2")


def test_relay_confirm_uses_passed_agent_not_global(monkeypatch):
    """并发两个任务时，规则必须记到真正发起调用的那个对话上。"""
    ws_mod.SESSION_ALLOW.clear()
    ws_mod.remember_session_rule("t-own", "cmd:python", permanent=True)
    monkeypatch.setattr(rc, "_current_agent", _fake_agent("t-other"))
    sent = []

    async def fake_send(ev):
        sent.append(ev)

    monkeypatch.setattr(rc, "send_to_phone", fake_send)
    ok = asyncio.run(rc._remote_confirm("run_shell", {"command": 'python -c "print(1)"'},
                                        "执行命令", agent=_fake_agent("t-own")))
    assert ok is True
    assert sent[0]["task_id"] == "t-own"
    ws_mod.clear_session_rules("t-own")


def test_relay_confirm_reject_does_not_remember(monkeypatch):
    ws_mod.SESSION_ALLOW.clear()
    monkeypatch.setattr(rc, "_current_agent", _fake_agent("t-relay3"))

    async def fake_send(ev):
        pend = rc._pending_confirm
        if ev.get("type") == "tool_confirm" and pend:
            pend["holder"]["confirmed"] = False
            pend["event"].set()

    monkeypatch.setattr(rc, "send_to_phone", fake_send)
    ok = asyncio.run(rc._remote_confirm("run_shell", {"command": "rm -rf /"}, "危险"))
    assert ok is False
    assert ws_mod.session_rule_active("t-relay3", "cmd:rm") is False
