"""ask_user 选项卡片：工具、任务中心挂起/恢复、WebSocket 断线重连。"""
import asyncio
import json
import socket
import threading
import time
from types import SimpleNamespace

import uvicorn
from websockets.sync.client import connect as ws_connect

from backend import main as main_mod
from backend.agent.main_agent import MainAgent
from backend.api import ws as ws_mod
from backend.api.task_center import TaskCenter
from backend.config.settings import settings


async def _wait_until(pred, timeout=1.5):
    deadline = asyncio.get_event_loop().time() + timeout
    while not pred():
        if asyncio.get_event_loop().time() > deadline:
            raise AssertionError("等待条件超时")
        await asyncio.sleep(0.01)


def test_main_agent_ask_user_tool_returns_structured_answer(tmp_path):
    seen = []

    async def qcb(payload):
        seen.append(payload)
        if len(seen) == 1:
            return {"request_id": payload["question_id"], "selected": ["梨子"], "custom": ""}
        if len(seen) == 2:
            return {"request_id": payload["question_id"], "selected": [], "custom": "香蕉"}
        return {"request_id": payload["question_id"], "selected": [], "custom": "", "skipped": True}

    agent = MainAgent(harness_name="universal", project_path=tmp_path, question_callback=qcb)
    agent._register_tools()
    tool = agent._tool_registry["ask_user"]
    schema = tool.schema()["function"]
    assert schema["name"] == "ask_user"
    assert "options" in schema["parameters"]["properties"]

    async def scenario():
        raw = await tool(question="你想吃哪种水果？", header="选水果",
                         options=["苹果", {"label": "梨子", "description": "清甜多汁"}],
                         multi_select=False, allow_custom=True)
        data = json.loads(raw)
        assert data["answer"] == "梨子"
        assert data["selected"] == ["梨子"]
        assert seen[0]["options"][0] == {"label": "苹果", "description": ""}
        assert seen[0]["options"][1]["description"] == "清甜多汁"
        assert seen[0]["question_id"]

        raw2 = await tool(question="想吃什么？", options=[{"label": "苹果"}, {"label": "梨子"}])
        data2 = json.loads(raw2)
        assert data2["custom"] == "香蕉"
        assert data2["selected"] == []
        assert "香蕉" in data2["answer"]

        raw3 = await tool(question="选一个？", options=["苹果", "梨子"])
        data3 = json.loads(raw3)
        assert data3["skipped"] is True
        assert data3["selected"] == []
        assert "自行决定" in data3["answer"]

        bad = await tool(question="选一个", options=["只有一个"])
        assert "至少需要 2 个" in bad

    asyncio.run(scenario())


class FakeManager:
    def __init__(self):
        self.sent = []
        self.pending_confirms = {}
        self.seq_counters = {}

    async def send_message(self, client_id, message):
        self.sent.append((client_id, dict(message)))

    def remember_confirm(self, client_id, payload):
        self.pending_confirms[f"{client_id}:{payload.get('request_id', '')}"] = payload

    def forget_confirm(self, client_id, request_id=""):
        self.pending_confirms.pop(f"{client_id}:{request_id}", None)

    def events(self, task_id=None, typ=None):
        out = [m for _, m in self.sent]
        if task_id is not None:
            out = [m for m in out if m.get("task_id") == task_id]
        if typ is not None:
            out = [m for m in out if m.get("type") == typ]
        return out


class QuestionAgent:
    def __init__(self, question_callback):
        self.question_callback = question_callback
        self.answer = None
        self.cancelled = False
        self.task = SimpleNamespace(id=None, status="running")

    def cancel(self):
        self.cancelled = True

    async def run(self, content, task_id=None, deep_thinking=False,
                  web_search_enabled=False, images=None):
        self.task.id = task_id or "auto-q"
        yield {"type": "task_start", "task_id": self.task.id, "title": content}
        ans = await self.question_callback({
            "question_id": "q-test-1",
            "question": "你想吃哪种水果？",
            "header": "选水果",
            "options": [{"label": "苹果", "description": ""}, {"label": "梨子", "description": ""}],
            "multi_select": False,
            "allow_custom": True,
        })
        self.answer = ans
        text = f"你选了：{ans.get('selected') or ans.get('custom')}"
        yield {"type": "message_chunk", "task_id": self.task.id, "round": 1,
               "content": text, "full_text": text}
        self.task.status = "completed"
        yield {"type": "task_update", "task_id": self.task.id, "status": "completed"}


def test_task_center_pending_question_snapshot_and_answer(monkeypatch):
    monkeypatch.setattr(settings, "max_concurrent_tasks", 2)

    async def scenario():
        mgr = FakeManager()
        agents = []

        def factory(project_path=None, confirm_callback=None, question_callback=None):
            a = QuestionAgent(question_callback)
            agents.append(a)
            return a

        center = TaskCenter(manager=mgr, backend_factory=factory)
        active, err = await center.submit("phone", "task-q1", "想吃点水果")
        assert err is None
        await _wait_until(lambda: mgr.events("task-q1", "user_question"))
        ev = mgr.events("task-q1", "user_question")[0]
        assert ev["request_id"] == "q-test-1"
        assert ev["task_id"] == "task-q1"
        assert [o["label"] for o in ev["options"]] == ["苹果", "梨子"]

        snap = center.snapshot("task-q1")
        assert snap["active"] is True
        assert snap["pending_question"]["request_id"] == "q-test-1"
        assert snap["state"] == "waiting_question"

        ok = await center.answer_question("q-test-1", selected=["苹果"], custom="", task_id="task-q1")
        assert ok is True
        await _wait_until(lambda: mgr.events("task-q1", "agent_finished"))
        assert agents[0].answer["selected"] == ["苹果"]
        assert mgr.events("task-q1", "user_question_answered")[0]["selected"] == ["苹果"]
        assert mgr.events("task-q1", "message_chunk")[0]["full_text"] == "你选了：['苹果']"
        assert center.snapshot("task-q1") is None

        # 跳过：不选也不填，让模型自行决定
        active2, err2 = await center.submit("phone", "task-q2", "随便来点")
        assert err2 is None
        await _wait_until(lambda: mgr.events("task-q2", "user_question"))
        ok2 = await center.answer_question("q-test-1", selected=[], custom="",
                                           task_id="task-q2", skipped=True)
        assert ok2 is True
        await _wait_until(lambda: mgr.events("task-q2", "agent_finished"))
        assert agents[1].answer["skipped"] is True
        assert agents[1].answer["selected"] == []
        ev2 = mgr.events("task-q2", "user_question_answered")[0]
        assert ev2["skipped"] is True
        assert ev2["selected"] == [] and ev2["custom"] == ""

    asyncio.run(scenario())


class WsQuestionAgent:
    def __init__(self, question_callback=None):
        self.question_callback = question_callback
        self.answers = []
        self.cancelled = False
        self.task = SimpleNamespace(id="ws-q-task", status="running")

    def cancel(self):
        self.cancelled = True

    async def run(self, content, task_id=None, deep_thinking=False,
                  web_search_enabled=False, images=None):
        self.task.id = task_id or self.task.id
        yield {"type": "task_start", "task_id": self.task.id}
        ans = await self.question_callback({
            "question_id": "q-ws-1",
            "question": "你想吃哪种水果？",
            "options": [{"label": "苹果", "description": "脆甜"}, {"label": "梨子", "description": ""}],
            "multi_select": False,
            "allow_custom": True,
        })
        self.answers.append(ans)
        yield {"type": "message_chunk", "task_id": self.task.id, "round": 1,
               "content": "给你推荐苹果。", "full_text": "给你推荐苹果。"}
        yield {"type": "task_update", "task_id": self.task.id, "status": "completed"}


def test_ws_ask_user_survives_reconnect_and_answers(monkeypatch):
    created = []

    def fake_create_backend(project_path=None, confirm_callback=None, **kw):
        agent = WsQuestionAgent(question_callback=kw.get("question_callback"))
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

    url = f"ws://127.0.0.1:{port}/ws?client_id=t-ask-user&token={settings.api_token}"
    try:
        with ws_connect(url) as ws1:
            for _ in range(5):
                if json.loads(ws1.recv(timeout=5)).get("type") == "connected":
                    break
            ws1.send(json.dumps({"type": "user_message", "content": "想吃点水果",
                                 "task_id": "ws-q-task"}))
            question = None
            for _ in range(20):
                ev = json.loads(ws1.recv(timeout=5))
                if ev.get("type") == "user_question":
                    question = ev
                    break
            assert question is not None, "选项卡片事件没推出来"
            assert question["request_id"] == "q-ws-1"
            assert question["question"] == "你想吃哪种水果？"

        time.sleep(0.2)
        assert created and created[0].cancelled is False, "断线不应取消等待选项的任务"

        with ws_connect(url) as ws2:
            resumed = None
            for _ in range(10):
                ev = json.loads(ws2.recv(timeout=5))
                if ev.get("type") == "user_question":
                    resumed = ev
                    break
            assert resumed is not None, "重连后没有补发等待中的选项卡片"
            assert resumed.get("resumed") is True
            assert resumed["request_id"] == "q-ws-1"
            ws2.send(json.dumps({
                "type": "user_question_answer",
                "task_id": "ws-q-task",
                "request_id": "q-ws-1",
                "selected": ["苹果"],
                "custom": "",
            }))
            got_answered = False
            finished = False
            for _ in range(30):
                ev = json.loads(ws2.recv(timeout=5))
                if ev.get("type") == "user_question_answered":
                    got_answered = True
                    assert ev["selected"] == ["苹果"]
                if ev.get("type") == "agent_finished":
                    finished = True
                    break
            assert got_answered and finished
            assert created[0].answers and created[0].answers[0]["selected"] == ["苹果"]
    finally:
        server.should_exit = True
        thread.join(timeout=5)