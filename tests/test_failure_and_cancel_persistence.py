"""取消/失败落盘与最大步数收尾顺序回归。"""
import asyncio
import json
from types import SimpleNamespace

import backend.agent.main_agent as main_agent_mod
from backend.agent.main_agent import MainAgent, TaskState
from backend.api.task_center import ActiveTask, TaskCenter
from backend.config.settings import settings


def _task_file(tmp_path, task_id):
    return tmp_path / "tasks" / f"{task_id}.json"


def _read_task(tmp_path, task_id):
    return json.loads(_task_file(tmp_path, task_id).read_text(encoding="utf-8"))


def test_cancel_closes_unfinished_tool_calls_and_persists_cancelled_result(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    agent = MainAgent(harness_name="universal", project_path=tmp_path)
    agent.task = TaskState(
        id="t-cancel",
        title="检查",
        status="running",
        progress=10,
        current_step="执行工具: read_file",
        messages=[
            {"role": "user", "content": "检查一下"},
            {
                "role": "assistant",
                "content": "我先检查一下。",
                "tool_calls": [{
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "read_file", "arguments": "{}"},
                }],
            },
        ],
        project_path=str(tmp_path),
    )

    agent.cancel()
    agent.cancel()  # 幂等：重复取消不能补两条 tool 消息

    data = _read_task(tmp_path, "t-cancel")
    assert data["status"] == "cancelled"
    tools = [m for m in data["messages"] if m.get("role") == "tool"]
    assert len(tools) == 1
    assert tools[0]["tool_call_id"] == "call_1"
    assert tools[0]["cancelled"] is True
    assert tools[0]["ok"] is False
    assert "取消" in tools[0]["content"]


def test_record_task_failure_persists_status_and_error_message(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    tasks_dir = tmp_path / "tasks"
    tasks_dir.mkdir()
    (tasks_dir / "t1.json").write_text(json.dumps({
        "id": "t1",
        "title": "旧任务",
        "status": "running",
        "progress": 30,
        "current_step": "思考中",
        "messages": [{"role": "user", "content": "帮我修 bug"}],
        "events": [],
    }, ensure_ascii=False), encoding="utf-8")

    MainAgent.record_task_failure("t1", "任务执行失败: boom")
    MainAgent.record_task_failure("t1", "任务执行失败: boom")

    data = _read_task(tmp_path, "t1")
    assert data["status"] == "failed"
    errors = [m for m in data["messages"] if m.get("status") == "error"]
    assert len(errors) == 1
    assert errors[0]["role"] == "assistant"
    assert errors[0]["content"] == "任务执行失败: boom"

    # 任务文件还没建立时（例如启动阶段异常）也能补出一条可打开的历史记录
    MainAgent.record_task_failure("t2", "启动失败", content="看图")
    created = _read_task(tmp_path, "t2")
    assert created["status"] == "failed"
    assert created["messages"][0] == {"role": "user", "content": "看图"}
    assert created["messages"][-1]["status"] == "error"


def test_no_model_error_is_persisted_and_emits_error(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "auto_commit", False)
    monkeypatch.setattr(main_agent_mod.registry, "get_resilient_client", lambda *a, **k: None)

    async def scenario():
        agent = MainAgent(harness_name="universal", project_path=tmp_path)
        return [e async for e in agent.run("你好", task_id="t-nomodel")]

    events = asyncio.run(scenario())
    assert any(e.get("type") == "error" for e in events)
    data = _read_task(tmp_path, "t-nomodel")
    assert data["status"] == "failed"
    errs = [m for m in data["messages"] if m.get("status") == "error"]
    assert errs and "没有可用的模型" in errs[-1]["content"]


def test_task_center_exception_marks_disk_task_failed(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "max_concurrent_tasks", 2)

    class FakeManager:
        def __init__(self):
            self.sent = []

        async def send_message(self, client_id, message):
            self.sent.append((client_id, dict(message)))

    class ExplodingAgent:
        def __init__(self):
            self.task = SimpleNamespace(id=None, status="running")

        def cancel(self):
            self.task.status = "cancelled"

        async def run(self, content, task_id=None, deep_thinking=False,
                      web_search_enabled=False, images=None):
            self.task.id = task_id or "auto-id"
            yield {"type": "task_start", "task_id": self.task.id, "title": content}
            raise RuntimeError("boom")

    async def scenario():
        mgr = FakeManager()
        center = TaskCenter(manager=mgr, backend_factory=lambda **kw: ExplodingAgent())
        active, err = await center.submit("phone", "task-bad", "帮我检查")
        assert err is None and active is not None
        for _ in range(100):
            if any(m.get("type") == "error" for _, m in mgr.sent):
                break
            await asyncio.sleep(0.01)
        assert any(m.get("type") == "error" for _, m in mgr.sent)

    asyncio.run(scenario())
    data = _read_task(tmp_path, "task-bad")
    assert data["status"] == "failed"
    assert data["messages"][-1]["status"] == "error"
    assert "boom" in data["messages"][-1]["content"]


def test_observe_error_immediately_clears_runtime_active_and_stream():
    center = TaskCenter()
    active = ActiveTask("phone", "t-err", "hi")
    active.state = "running"
    active.stream = {"round": 1, "full_text": "半截答案"}
    center._observe(active, {"type": "error", "message": "boom"})
    assert active.state == "failed"
    assert active.stream is None
    assert active.error == "boom"


def test_max_iter_sends_completed_before_title_generation(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "auto_commit", False)

    class FakeLLM:
        def __init__(self, gate):
            self.gate = gate
            self.calls = 0
            self.on_retry = None

        async def chat(self, messages, temperature=0.3, **kw):
            self.calls += 1
            if self.calls == 1:
                return {"content": "最终总结答案"}
            await self.gate.wait()
            return {"content": "测试标题"}

    async def scenario():
        gate = asyncio.Event()
        llm = FakeLLM(gate)
        monkeypatch.setattr(main_agent_mod.registry, "get_resilient_client",
                            lambda *a, **k: llm)
        agent = MainAgent(harness_name="universal", project_path=tmp_path)
        base = agent.harness
        agent.harness = SimpleNamespace(
            available_tools=base.available_tools,
            system_prompt=base.system_prompt,
            max_iterations=0,
            temperature=0.3,
        )
        events = []
        calls_at_completed = None
        async for ev in agent.run("帮我检查一下这个项目的代码", task_id="t-max"):
            events.append(ev)
            if ev.get("type") == "task_update" and ev.get("status") == "completed":
                calls_at_completed = llm.calls
                gate.set()
        return events, calls_at_completed

    events, calls_at_completed = asyncio.run(scenario())
    # completed 事件发出时标题 LLM 还没被调用，说明起标题已经移出终态关键路径
    assert calls_at_completed == 1
    assert any(e.get("type") == "message_chunk" and "最终总结答案" in (e.get("full_text") or "")
               for e in events)
    completed_idx = next(i for i, e in enumerate(events)
                         if e.get("type") == "task_update" and e.get("status") == "completed")
    title_idx = next((i for i, e in enumerate(events)
                      if e.get("type") == "task_update" and e.get("title") == "测试标题"), -1)
    assert title_idx > completed_idx
    data = _read_task(tmp_path, "t-max")
    assert data["status"] == "completed"
    assert data["messages"][-1]["content"] == "最终总结答案"