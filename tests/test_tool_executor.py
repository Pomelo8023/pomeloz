"""ToolExecutor 的单元测试：这些是原来散在主循环里、最容易回归的防御逻辑。"""
import asyncio
import time

import pytest

from backend.agent.tool_executor import ToolExecutor


def _schema(name, props, required=None):
    def schema():
        return {"type": "function", "function": {
            "name": name,
            "description": "",
            "parameters": {"type": "object", "properties": props, "required": required or []},
        }}
    return schema


async def _echo(text: str = "", **kwargs):
    return f"echo:{text}"


_echo.schema = _schema("echo", {"text": {"type": "string"}}, ["text"])


async def _slow(seconds: float = 5):
    await asyncio.sleep(seconds)
    return "done"


_slow.schema = _schema("slow", {"seconds": {"type": "number"}}, [])


class _Flaky:
    def __init__(self):
        self.calls = 0

    async def __call__(self, text: str = ""):
        self.calls += 1
        if self.calls < 99:
            raise RuntimeError("boom")
        return "ok"


flaky = _Flaky()
flaky.schema = _schema("flaky", {"text": {"type": "string"}}, [])


def sync_tool(text: str = ""):
    return f"sync:{text}"


sync_tool.schema = _schema("sync_tool", {"text": {"type": "string"}}, [])


def _registry():
    return {"echo": _echo, "slow": _slow, "flaky": flaky, "sync_tool": sync_tool}


def run(coro):
    return asyncio.run(coro)


def test_ok_and_truncate_and_cache():
    ex = ToolExecutor(_registry())
    out = run(ex.execute({"name": "echo", "args": {"text": "hi"}, "call_id": "1"}))
    assert out.ok and out.result == "echo:hi"


def test_read_file_cache_distinguishes_ranges(tmp_path):
    f = tmp_path / "a.txt"
    f.write_text("line\n", encoding="utf-8")
    calls = []

    async def read_file(path: str, offset: int = 0, limit: int = None, **kw):
        calls.append((offset, limit))
        return f"range:{offset}:{limit}"

    read_file.schema = _schema("read_file", {
        "path": {"type": "string"},
        "offset": {"type": "integer"},
        "limit": {"type": "integer"},
    }, ["path"])
    ex = ToolExecutor({"read_file": read_file}, project_path=tmp_path)
    a = run(ex.execute({"name": "read_file", "args": {"path": "a.txt", "offset": 0, "limit": 10}}))
    b = run(ex.execute({"name": "read_file", "args": {"path": "a.txt", "offset": 50, "limit": 10}}))
    assert a.result == "range:0:10"
    assert b.result == "range:50:10", "换区间读同一文件不能命中旧区间缓存"
    assert len(calls) == 2
    c = run(ex.execute({"name": "read_file", "args": {"path": "a.txt", "offset": 50, "limit": 10}}))
    assert len(calls) == 2 and c.meta.get("cached"), "同区间重复读应命中缓存"


def test_unknown_tool():
    ex = ToolExecutor(_registry())
    out = run(ex.execute({"name": "nope", "args": {}}))
    assert not out.ok and out.error_kind == "unknown_tool"
    assert "可用工具" in out.result


def test_missing_required_arg():
    ex = ToolExecutor(_registry())
    out = run(ex.execute({"name": "echo", "args": {}}))
    assert not out.ok and out.error_kind == "invalid_args"
    assert "text" in out.result


def test_unknown_arg_is_dropped_not_crash():
    ex = ToolExecutor(_registry())
    out = run(ex.execute({"name": "echo", "args": {"text": "hi", "bogus": 1}}))
    assert out.ok


def test_loop_guard_trips_on_third_identical_call():
    ex = ToolExecutor(_registry())
    args = {"text": "same"}
    for _ in range(2):
        assert run(ex.execute({"name": "echo", "args": args})).ok
    third = run(ex.execute({"name": "echo", "args": args}))
    assert not third.ok and third.error_kind == "loop"


def test_circuit_breaker_after_three_failures():
    ex = ToolExecutor({"flaky": flaky})
    for i in range(3):
        out = run(ex.execute({"name": "flaky", "args": {"text": str(i)}}))
        assert not out.ok
    out = run(ex.execute({"name": "flaky", "args": {"text": "again"}}))
    assert out.error_kind == "circuit_open"


def test_timeout_classified():
    ex = ToolExecutor({"slow": _slow}, timeouts={"slow": 0.1})
    t0 = time.time()
    out = run(ex.execute({"name": "slow", "args": {"seconds": 2}}))
    assert not out.ok and out.error_kind == "timeout"
    assert time.time() - t0 < 2


def test_sync_tool_runs_in_thread():
    ex = ToolExecutor({"sync_tool": sync_tool})
    out = run(ex.execute({"name": "sync_tool", "args": {"text": "x"}}))
    assert out.ok and out.result == "sync:x"


def test_denied_by_approve():
    async def deny(_name, _args):
        return False, "用户拒绝了"

    ex = ToolExecutor(_registry(), approve=deny)
    out = run(ex.execute({"name": "echo", "args": {"text": "hi"}}))
    assert not out.ok and out.denied and out.error_kind == "denied"


def test_run_many_keeps_order():
    ex = ToolExecutor(_registry())
    outs = run(ex.run_many([
        {"name": "echo", "args": {"text": "a"}, "call_id": "1"},
        {"name": "echo", "args": {"text": "b"}, "call_id": "2"},
    ]))
    assert [o.result for o in outs] == ["echo:a", "echo:b"]


def test_clarifying_question_is_not_pushed_to_act():
    from backend.agent.main_agent import _looks_like_followup, _looks_thin_final
    assert not _looks_like_followup("我先确认一下：你是要改导出条数，还是改每页条数？")
    assert _looks_like_followup("我先看一下导出的代码")
    assert _looks_thin_final("（已验证通过，任务结束）")
    assert not _looks_thin_final("已修好 pager.py 第 5 行，pytest 2 passed。")


def test_tool_outcome_separates_finished_from_succeeded():
    from backend.agent.main_agent import tool_outcome
    assert tool_outcome("拒绝写入：a.py 本次任务已被锁定。")["ok"] is False
    assert tool_outcome("拒绝写入：x.py 已被锁定。")["refused"] is True
    assert tool_outcome("错误: 文件不存在")["ok"] is False
    assert tool_outcome("已写入 a.py（+2/-0 行）")["ok"] is True
    assert tool_outcome({"ok": False})["ok"] is False


def test_custom_node_test_is_treated_as_verification():
    from backend.agent.tool_executor import _is_verification
    assert _is_verification("run_shell", {"command": r"node eval_game\game.test.js"})
    assert _is_verification("run_shell", {"command": "python -m pytest tests -q"})
    assert _is_verification("run_shell", {"command": "npm run build"})
    assert not _is_verification("run_shell", {"command": "node -e \"console.log(1)\""})


def test_failed_verification_without_edits_is_blocked():
    async def shell(command: str = ""):
        return "=== 2048 测试 ===\n✗ 同一行四个 2 向左移动只合并一次\n第3格应为 0 2 !== 0"
    shell.schema = _schema("run_shell", {"command": {"type": "string"}}, ["command"])

    async def edit(path: str = "", old: str = "", new: str = ""):
        return "已替换 1 处"
    edit.schema = _schema("edit_file", {"path": {"type": "string"}, "old": {"type": "string"}, "new": {"type": "string"}}, ["path"])

    ex = ToolExecutor({"run_shell": shell, "edit_file": edit})
    a = run(ex.execute({"name": "run_shell", "args": {"command": "node game.test.js"}}))
    b = run(ex.execute({"name": "run_shell", "args": {"command": "node game.test.js"}}))
    c = run(ex.execute({"name": "run_shell", "args": {"command": "node game.test.js"}}))
    assert a.ok and b.ok and not c.ok
    assert c.error_kind == "verify_loop" and "没有改动任何文件" in c.result
    # 改一次文件就可以再跑
    d = run(ex.execute({"name": "edit_file", "args": {"path": "game.js", "old": "a", "new": "b"}}))
    e = run(ex.execute({"name": "run_shell", "args": {"command": "node game.test.js"}}))
    assert d.ok and e.ok and "✗" in e.result


def test_code_execution_does_not_reset_failed_verification_streak():
    async def shell(command: str = ""):
        return "=== 测试 ===\n✗ 断言失败"
    shell.schema = _schema("run_shell", {"command": {"type": "string"}}, ["command"])

    async def code_execution(code: str = ""):
        return "执行完成"
    code_execution.schema = _schema("code_execution", {"code": {"type": "string"}})

    async def edit(path: str = "", old: str = "", new: str = ""):
        return "已替换 1 处"
    edit.schema = _schema("edit_file", {"path": {"type": "string"}, "old": {"type": "string"}, "new": {"type": "string"}}, ["path"])

    ex = ToolExecutor({"run_shell": shell, "code_execution": code_execution, "edit_file": edit})
    for _ in range(2):
        assert run(ex.execute({"name": "run_shell", "args": {"command": "node game.test.js"}})).ok
    assert run(ex.execute({"name": "code_execution", "args": {"code": "print(1)"}})).ok
    blocked = run(ex.execute({"name": "run_shell", "args": {"command": "node game.test.js"}}))
    assert not blocked.ok and blocked.error_kind == "verify_loop"
    # 只有真正改了文件才放行下一次验证
    assert run(ex.execute({"name": "edit_file", "args": {"path": "game.js", "old": "a", "new": "b"}})).ok
    nxt = run(ex.execute({"name": "run_shell", "args": {"command": "node game.test.js"}}))
    assert nxt.ok and "✗" in nxt.result


def test_export_error_gets_dual_env_hint():
    from backend.agent.tool_executor import _append_debug_hint
    err = "SyntaxError: The requested module './game.js' does not provide an export named 'createGame'"
    out = _append_debug_hint(err)
    assert "globalThis.createGame" in out and "type=module" in out
    out2 = _append_debug_hint("Access to script at 'file:///x/game.js' from origin 'null' has been blocked by CORS policy")
    assert "globalThis.createGame" in out2
    assert _append_debug_hint("all good") == "all good"
