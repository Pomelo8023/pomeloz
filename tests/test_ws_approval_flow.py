"""WebSocket 级审批链路回归测试。

为什么单独有这一组：审批是整套产品最核心的一条路（AI 改文件/跑命令必然经过它），
但以前 tests/ 里只有 REST 层 pending_confirms 的断言，没有任何一条用例真的
从 WS 发消息 → 走到 confirm_callback → 再回 tool_confirm_response。
2024-12 那个 `_confirm_locked` 里把 current_agent 写成 agent 的 NameError
（新对话第一条消息必现，确认框永远弹不出来）就是因此一直绿的。

这里用假 backend 顶掉真实模型，只测协议和状态流转。
"""
import asyncio
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend import main as main_mod
from backend.api import ws as ws_mod
from backend.config.settings import settings


class FakeAgent:
    """只做一件事：按剧本调 confirm_callback，把结果当事件吐出来。"""

    def __init__(self, confirm_callback, rounds, task_id="fake-task"):
        self.confirm_callback = confirm_callback
        self.rounds = rounds              # 每轮一个 (tool_name, tool_args)
        self.answers = []
        self.cancelled = False
        self.project_path = None
        self.task = SimpleNamespace(id=task_id, status="running")

    def cancel(self):
        self.cancelled = True

    def resume(self):
        pass

    async def run(self, content, task_id=None, deep_thinking=False,
                  web_search_enabled=False, images=None):
        yield {"type": "task_start", "task_id": self.task.id}
        for tool_name, tool_args in self.rounds:
            ok = await self.confirm_callback(tool_name, tool_args, f"想执行 {tool_name}")
            self.answers.append(ok)
            yield {"type": "tool_result", "tool": tool_name, "ok": ok,
                   "result": "已执行" if ok else "被拒绝"}

    def last(self):
        return self.answers[-1] if self.answers else None


@pytest.fixture
def make_ws(monkeypatch):
    """造一个把 create_backend 换成假实现的 WS 连接。"""
    created: list[FakeAgent] = []
    rounds_box = {"rounds": []}

    def fake_create_backend(project_path=None, confirm_callback=None, **kw):
        agent = FakeAgent(confirm_callback, rounds_box["rounds"])
        created.append(agent)
        return agent

    monkeypatch.setattr(ws_mod, "create_backend", fake_create_backend)
    client = TestClient(main_mod.app)

    def _open(client_id, rounds):
        rounds_box["rounds"] = rounds
        url = f"/ws?client_id={client_id}&token={settings.api_token}"
        return client.websocket_connect(url), created

    return _open


def _collect_until(ws, want, limit=25):
    """读到出现 want 类型为止，返回按顺序收下的事件。"""
    events = []
    for _ in range(limit):
        ev = ws.receive_json()
        events.append(ev)
        if ev.get("type") == want:
            return events, ev
        if ev.get("type") == "agent_finished":
            break
    return events, None


def test_new_conversation_shows_confirm_dialog(make_ws):
    """没有 task_id（每个新对话的第一条消息）时，确认框必须能弹出来。

    这就是那个 NameError 的复现路径：task_id 为空 → 以前会去求值
    getattr(getattr(agent, ...))，而作用域里只有 current_agent。
    """
    conn, created = make_ws("t-new-chat", [("write_file", {"path": "a.txt"})])
    with conn as ws:
        assert ws.receive_json()["type"] == "connected"
        ws.send_json({"type": "user_message", "content": "改一下 a.txt"})  # 故意不带 task_id

        events, confirm = _collect_until(ws, "tool_confirm")
        types = [e.get("type") for e in events]
        assert confirm is not None, f"确认框没弹出，收到的事件: {types}"
        assert confirm["tool_name"] == "write_file"
        assert confirm.get("request_id"), "确认请求必须带 request_id，否则答复对不上"

        ws.send_json({"type": "tool_confirm_response",
                      "request_id": confirm["request_id"],
                      "confirmed": True})

        events2, finished = _collect_until(ws, "agent_finished")
        assert any(e.get("type") == "tool_result" and e.get("ok") is True for e in events2), \
            f"用户点了允许，工具结果却不是成功: {[e.get('type') for e in events2]}"
        assert finished is not None
        assert created[0].answers == [True], "确认结果没有回传给 Agent"


def test_reject_propagates_to_agent(make_ws):
    """点拒绝 → Agent 收到 False → 工具结果标成拒绝。"""
    conn, created = make_ws("t-reject", [("run_shell", {"command": "del /s /q x"})])
    with conn as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": "删掉它"})

        _, confirm = _collect_until(ws, "tool_confirm")
        assert confirm is not None

        ws.send_json({"type": "tool_confirm_response",
                      "request_id": confirm["request_id"],
                      "confirmed": False})
        events, _ = _collect_until(ws, "agent_finished")
        assert any(e.get("type") == "tool_result" and e.get("ok") is False for e in events)
        assert created[0].answers == [False]


def test_allow_session_stops_asking(make_ws):
    """勾了「本次都允许」之后，同一条规则第二次不再弹框。"""
    rounds = [("write_file", {"path": "a.txt"}), ("write_file", {"path": "b.txt"})]
    conn, created = make_ws("t-session", rounds)
    with conn as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": "改两个文件"})

        _, confirm = _collect_until(ws, "tool_confirm")
        assert confirm is not None
        ws.send_json({"type": "tool_confirm_response",
                      "request_id": confirm["request_id"],
                      "confirmed": True,
                      "allow_session": True})

        events, _ = _collect_until(ws, "agent_finished")
        types = [e.get("type") for e in events]
        assert "tool_confirm" not in types, f"第二次同规则又弹框了: {types}"
        assert "tool_auto_allowed" in types, f"没有自动放行事件: {types}"
        assert created[0].answers == [True, True]


def test_session_rules_survive_rounds_but_not_conversations(make_ws):
    """「本次都允许」活到整个对话结束，但绝不漏给别的对话。

    以前这里断言"任务结束就清"——那正是用户抱怨的根源：一轮任务里往往只用到
    第一条同类命令，规则一清，下一轮又要问一遍「本次都允许」。
    """
    ws_mod.SESSION_ALLOW.clear()
    ws_mod.SESSION_ALLOW_UNTIL.clear()
    conn, _ = make_ws("t-keep", [("write_file", {"path": "a.txt"})])
    with conn as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": "改一下 a.txt"})
        _, confirm = _collect_until(ws, "tool_confirm")
        assert confirm is not None
        ws.send_json({"type": "tool_confirm_response",
                      "request_id": confirm["request_id"],
                      "confirmed": True,
                      "allow_session": True})
        _collect_until(ws, "agent_finished")

    key = ("fake-task", "tool:write_file")
    assert key in ws_mod.SESSION_ALLOW, "同一对话的下一轮应该还生效"
    # 规则按 task_id 隔离：另一个对话拿不到这份放行
    assert ws_mod.session_rule_active("another-task", "tool:write_file") is False
    ws_mod.clear_session_rules("fake-task")


def test_task_survives_disconnect_and_approval_resumes_on_new_ws(monkeypatch):
    """切后台/断网导致 WS 断开后，任务不能停；重连后旧任务审批还要能弹出来并继续。

    TestClient 每个 websocket 会话各自一个临时事件循环，关闭时会把后台 task 一起收掉，
    没法模拟真实断线重连；这里起一个真实的 uvicorn 线程来测。
    """
    import json
    import socket
    import threading
    import time

    import uvicorn
    from websockets.sync.client import connect as ws_connect

    created: list[FakeAgent] = []
    rounds = [("write_file", {"path": "a.txt"})]

    def fake_create_backend(project_path=None, confirm_callback=None, **kw):
        agent = FakeAgent(confirm_callback, rounds)
        created.append(agent)
        return agent

    monkeypatch.setattr(ws_mod, "create_backend", fake_create_backend)

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    config = uvicorn.Config(main_mod.app, host="127.0.0.1", port=port,
                            log_level="warning", lifespan="off")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 5
    while not server.started:
        if time.time() > deadline:
            raise AssertionError("测试用 uvicorn 没启动起来")
        time.sleep(0.02)

    url = f"ws://127.0.0.1:{port}/ws?client_id=t-reconnect-real&token={settings.api_token}"
    try:
        with ws_connect(url) as ws1:
            # 可能先收到 connected，也可能先收到别的事件：读到 connected 即可
            for _ in range(5):
                if json.loads(ws1.recv(timeout=5)).get("type") == "connected":
                    break
            ws1.send(json.dumps({"type": "user_message", "content": "改一下 a.txt"}))
            confirm = None
            for _ in range(20):
                ev = json.loads(ws1.recv(timeout=5))
                if ev.get("type") == "tool_confirm":
                    confirm = ev
                    break
            assert confirm is not None, "确认框没弹出来"

        # 连接已断开：给服务端一点时间处理 disconnect，再确认任务没有被取消
        time.sleep(0.2)
        assert created and created[0].cancelled is False, "断开连接不应取消任务"

        with ws_connect(url) as ws2:
            resumed = None
            for _ in range(10):
                ev = json.loads(ws2.recv(timeout=5))
                if ev.get("type") == "tool_confirm":
                    resumed = ev
                    break
            assert resumed is not None, "重连后没有补发旧任务的待审批"
            assert resumed.get("resumed") is True
            assert resumed["request_id"] == confirm["request_id"]
            assert resumed.get("task_id") == confirm.get("task_id")
            ws2.send(json.dumps({
                "type": "tool_confirm_response",
                "request_id": resumed["request_id"],
                "tool_name": "write_file",
                "confirmed": True,
            }))
            finished = False
            results = []
            for _ in range(30):
                ev = json.loads(ws2.recv(timeout=5))
                if ev.get("type") == "tool_result":
                    results.append(ev)
                if ev.get("type") == "agent_finished":
                    finished = True
                    break
            assert finished, "重连后旧任务没有继续跑完"
            assert any(e.get("ok") is True for e in results)
            assert created[0].answers == [True]
    finally:
        server.should_exit = True
        thread.join(timeout=5)
