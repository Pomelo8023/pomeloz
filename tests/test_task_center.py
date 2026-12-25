"""任务中心：多对话并发、排队、按 task_id 取消、运行时快照。"""
import asyncio
from types import SimpleNamespace

from backend.api.task_center import TaskCenter


class FakeManager:
    def __init__(self):
        self.sent: list[tuple[str, dict]] = []
        self.pending_confirms: dict[str, dict] = {}
        self.seq_counters: dict[str, int] = {}

    async def send_message(self, client_id, message):
        self.sent.append((client_id, dict(message)))

    def remember_confirm(self, client_id, payload):
        rid = payload.get("request_id") or ""
        self.pending_confirms[f"{client_id}:{rid}" if rid else client_id] = payload

    def forget_confirm(self, client_id, request_id=""):
        for k in list(self.pending_confirms):
            cur = self.pending_confirms[k]
            if k == client_id or k.startswith(client_id + ":"):
                if not request_id or cur.get("request_id") == request_id or k == f"{client_id}:{request_id}":
                    self.pending_confirms.pop(k, None)

    def events(self, task_id=None, typ=None):
        out = [m for _, m in self.sent]
        if task_id is not None:
            out = [m for m in out if m.get("task_id") == task_id]
        if typ is not None:
            out = [m for m in out if m.get("type") == typ]
        return out


class GateAgent:
    def __init__(self, gate: asyncio.Event, confirm_callback=None, rounds=None):
        self.gate = gate
        self.confirm_callback = confirm_callback
        self.rounds = rounds or []
        self.cancelled = False
        self.task = SimpleNamespace(id=None, status="running")

    def cancel(self):
        self.cancelled = True
        self.task.status = "cancelled"

    async def run(self, content, task_id=None, deep_thinking=False,
                  web_search_enabled=False, images=None):
        self.task.id = task_id or "auto-id"
        yield {"type": "task_start", "task_id": self.task.id, "title": content}
        for tool_name, tool_args in self.rounds:
            ok = await self.confirm_callback(tool_name, tool_args, "测试审批")
            yield {"type": "tool_result", "task_id": self.task.id, "tool": tool_name, "ok": ok}
        await self.gate.wait()
        text = f"回答:{content}"
        yield {"type": "message_chunk", "task_id": self.task.id, "round": 1,
               "content": text, "full_text": text}
        self.task.status = "completed"
        yield {"type": "task_update", "task_id": self.task.id, "status": "completed"}


async def _wait_until(pred, timeout=1.0):
    deadline = asyncio.get_event_loop().time() + timeout
    while not pred():
        if asyncio.get_event_loop().time() > deadline:
            raise AssertionError("等待条件超时")
        await asyncio.sleep(0.01)


def test_two_conversations_run_concurrently_without_cancelling(monkeypatch):
    from backend.config.settings import settings
    monkeypatch.setattr(settings, "max_concurrent_tasks", 2)

    async def scenario():
        mgr = FakeManager()
        gates = {}
        agents = {}

        def factory(project_path=None, confirm_callback=None):
            # 用 content 来建 gate 不方便，这里用调用顺序
            name = "A" if "A" not in gates else "B"
            gates.setdefault(name, asyncio.Event())
            agent = GateAgent(gates[name], confirm_callback)
            agents[name] = agent
            return agent

        center = TaskCenter(manager=mgr, backend_factory=factory)
        a, err_a = await center.submit("phone", "task-A", "任务A")
        assert err_a is None
        b, err_b = await center.submit("phone", "task-B", "任务B")
        assert err_b is None
        await _wait_until(lambda: len(center.running) == 2)
        assert center.running_count() == 2
        assert agents["A"].cancelled is False and agents["B"].cancelled is False

        # 放行 A，B 继续等；两者都是独立任务，互不取消
        gates["A"].set()
        await _wait_until(lambda: mgr.events("task-A", "agent_finished"))
        assert mgr.events("task-A", "message_chunk")[0]["full_text"] == "回答:任务A"
        assert agents["B"].cancelled is False
        assert "task-B" in center.running
        gates["B"].set()
        await _wait_until(lambda: mgr.events("task-B", "agent_finished"))
        assert mgr.events("task-B", "message_chunk")[0]["full_text"] == "回答:任务B"

    asyncio.run(scenario())


def test_terminal_task_update_clears_runtime_before_generator_returns(monkeypatch):
    """task_update completed 一到，/runtime 快照就必须是非活跃，避免前端校准把答案挂回执行中。"""
    from backend.config.settings import settings
    monkeypatch.setattr(settings, "max_concurrent_tasks", 2)

    async def scenario():
        mgr = FakeManager()
        after_terminal = asyncio.Event()

        class TailAgent:
            def __init__(self, gate):
                self.gate = gate
                self.task = SimpleNamespace(id=None, status="running")

            def cancel(self):
                self.task.status = "cancelled"

            async def run(self, content, task_id=None, deep_thinking=False,
                          web_search_enabled=False, images=None):
                self.task.id = task_id or "auto-id"
                yield {"type": "task_start", "task_id": self.task.id, "title": content}
                text = "最终答案"
                self.task.status = "completed"
                yield {"type": "message_chunk", "task_id": self.task.id, "round": 3, "content": text, "full_text": text}
                yield {"type": "task_update", "task_id": self.task.id, "status": "completed", "progress": 100}
                # 模拟主协程还没真正退出（例如还在写盘/清理）的窗口
                await after_terminal.wait()

        center = TaskCenter(manager=mgr, backend_factory=lambda project_path=None, confirm_callback=None: TailAgent(after_terminal))
        tid, err = await center.submit("phone", "task-tail", "继续")
        assert err is None
        await _wait_until(lambda: bool(mgr.events("task-tail", "task_update")))
        snap = center.snapshot("task-tail")
        assert snap is not None
        assert snap["active"] is False
        assert snap["state"] == "completed"
        assert snap["stream"] is None
        assert snap["status"] == "completed"
        after_terminal.set()
        await _wait_until(lambda: bool(mgr.events("task-tail", "agent_finished")))

    asyncio.run(scenario())


def test_third_task_queues_and_starts_when_slot_frees(monkeypatch):
    from backend.config.settings import settings
    monkeypatch.setattr(settings, "max_concurrent_tasks", 2)

    async def scenario():
        mgr = FakeManager()
        gates = []
        counter = {"n": 0}

        def factory(project_path=None, confirm_callback=None):
            counter["n"] += 1
            g = asyncio.Event()
            gates.append(g)
            return GateAgent(g, confirm_callback)

        center = TaskCenter(manager=mgr, backend_factory=factory)
        await center.submit("phone", "task-1", "一")
        await center.submit("phone", "task-2", "二")
        c, err = await center.submit("phone", "task-3", "三")
        assert err is None
        assert c.state == "queued"
        queued = mgr.events("task-3", "task_queued")
        assert queued and queued[0]["position"] == 1
        assert len([a for a in center.running.values() if a.state in ("running", "waiting_confirm")]) == 2
        assert center.snapshot("task-3")["queued"] is True
        assert center.snapshot("task-3")["queue_position"] == 1

        gates[0].set()  # task-1 完成，空出一个并发槽
        await _wait_until(lambda: c.state == "running")
        assert c.job is not None
        gates[1].set()
        gates[2].set()
        await _wait_until(lambda: mgr.events("task-3", "agent_finished"))
        assert mgr.events("task-3", "message_chunk")[0]["full_text"] == "回答:三"

    asyncio.run(scenario())


def test_cancel_only_cancels_target_task(monkeypatch):
    from backend.config.settings import settings
    monkeypatch.setattr(settings, "max_concurrent_tasks", 2)

    async def scenario():
        mgr = FakeManager()
        gates = {}
        agents = {}
        names = iter(["A", "B"])

        def factory(project_path=None, confirm_callback=None):
            name = next(names)
            gates[name] = asyncio.Event()
            agents[name] = GateAgent(gates[name], confirm_callback)
            return agents[name]

        center = TaskCenter(manager=mgr, backend_factory=factory)
        await center.submit("phone", "task-A", "A")
        await center.submit("phone", "task-B", "B")
        await _wait_until(lambda: "task-A" in center.running and "task-B" in center.running)

        ok = await center.cancel("phone", "task-A")
        assert ok is True
        await _wait_until(lambda: mgr.events("task-A", "task_cancelled"))
        assert "task-A" not in center.running
        assert agents["A"].cancelled is True
        assert "task-B" in center.running
        assert agents["B"].cancelled is False

        gates["B"].set()
        await _wait_until(lambda: mgr.events("task-B", "agent_finished"))
        assert mgr.events("task-B", "message_chunk")[0]["full_text"] == "回答:B"
        assert mgr.events("task-A", "message_chunk") == []

    asyncio.run(scenario())


def test_snapshot_exposes_pending_confirm_and_stream(monkeypatch):
    from backend.config.settings import settings
    monkeypatch.setattr(settings, "max_concurrent_tasks", 2)

    async def scenario():
        mgr = FakeManager()
        gate = asyncio.Event()
        agent = None

        def factory(project_path=None, confirm_callback=None):
            nonlocal agent
            agent = GateAgent(gate, confirm_callback, rounds=[("write_file", {"path": "a.txt"})])
            return agent

        center = TaskCenter(manager=mgr, backend_factory=factory)
        active, err = await center.submit("phone", "task-c", "改文件")
        assert err is None
        await _wait_until(lambda: mgr.events("task-c", "tool_confirm"))
        confirm = mgr.events("task-c", "tool_confirm")[0]
        snap = center.snapshot("task-c")
        assert snap["active"] is True
        assert snap["pending_confirm"]["request_id"] == confirm["request_id"]
        assert snap["pending_confirm"]["task_id"] == "task-c"
        assert snap["client_id"] == "phone"
        # 答复后任务继续，快照里不再挂审批
        assert center.answer_confirm(confirm["request_id"], True, tool_name="write_file") is True
        await _wait_until(lambda: center.snapshot("task-c").get("pending_confirm") is None)
        gate.set()
        await _wait_until(lambda: mgr.events("task-c", "agent_finished"))
        assert agent.task.status == "completed"
        assert center.snapshot("task-c") is None

    asyncio.run(scenario())