"""checkpoint / 内容去重 / 上下文压缩 的单元测试"""
import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.agent import checkpoints as ck


def R(coro):
    """用独立事件循环跑，跑完把 loop 留在当前线程（老测试用 get_event_loop）"""
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    return loop.run_until_complete(coro)
from backend.tools.file_ops import write_file, edit_file


def test_unchanged_write_is_skipped(tmp_path):
    f = tmp_path / "a.py"
    r1 = R(write_file(str(f), "print(1)\n"))
    assert "已写入" in r1
    r2 = R(write_file(str(f), "print(1)\n"))
    assert "完全一致" in r2
    assert f.read_text(encoding="utf-8") == "print(1)\n"


def test_checkpoint_and_restore(tmp_path, monkeypatch):
    monkeypatch.setattr(ck, "CKPT_DIR", tmp_path / "ckpt")
    ck.set_current_task("task-xyz")
    try:
        f = tmp_path / "demo.py"
        f.write_text("v1", encoding="utf-8")
        backup = ck.checkpoint(f)
        assert backup and Path(backup).exists()
        assert Path(backup).read_text(encoding="utf-8") == "v1"

        f.write_text("v2", encoding="utf-8")
        items = ck.list_checkpoints("task-xyz")
        assert items and items[0]["original"] == str(f.resolve())

        msg = ck.restore("task-xyz", items[0]["name"])
        assert "已还原" in msg
        assert f.read_text(encoding="utf-8") == "v1"
    finally:
        ck.set_current_task(None)


def test_versions_capped(tmp_path, monkeypatch):
    monkeypatch.setattr(ck, "CKPT_DIR", tmp_path / "ckpt")
    ck.set_current_task("t2")
    try:
        f = tmp_path / "x.txt"
        for i in range(8):
            f.write_text(f"v{i}", encoding="utf-8")
            ck.checkpoint(f)
        assert len(ck.list_checkpoints("t2")) <= ck.MAX_VERSIONS
    finally:
        ck.set_current_task(None)


def test_edit_file_makes_backup(tmp_path, monkeypatch):
    monkeypatch.setattr(ck, "CKPT_DIR", tmp_path / "ckpt")
    ck.set_current_task("t3")
    try:
        f = tmp_path / "e.py"
        f.write_text("a = 1\n", encoding="utf-8")
        R(edit_file(str(f), "a = 1", "a = 2"))
        assert f.read_text(encoding="utf-8") == "a = 2\n"
        assert ck.list_checkpoints("t3"), "编辑应当留下旧版本"
    finally:
        ck.set_current_task(None)


class _FakeLLM:
    async def chat(self, messages, **kw):
        return "1) 用户想让登录页支持扫码\n2) 已改 src/views/Login.vue\n3) 待办：补后端接口"


class _FailLLM:
    async def chat(self, messages, **kw):
        raise RuntimeError("model down")


def _agent_with_history():
    from backend.agent.main_agent import MainAgent, TaskState

    agent = MainAgent(project_path=str(Path(__file__).resolve().parent.parent))
    agent.task = TaskState(id="t-compact", title="测试", status="running", progress=0,
                           current_step="x", messages=[{"role": "system", "content": "sys"}])
    for i in range(12):
        agent.task.messages.append({"role": "user", "content": f"第 {i} 个需求，要改很多东西" * 20})
        agent.task.messages.append({"role": "assistant", "content": f"我改了文件 {i}.py" * 20})
    return agent


def test_compaction_uses_model_summary(monkeypatch):
    from backend.config.settings import settings
    monkeypatch.setattr(settings, "compact_llm_summary", True)
    agent = _agent_with_history()
    out = R(agent._maybe_compact(10, 4, _FakeLLM()))
    assert any("模型压缩" in str(m.get("content")) for m in out)
    assert len(out) < len(agent.task.messages)  # 只压缩副本


def test_compaction_defaults_to_local_summary_without_any_llm_call(monkeypatch):
    """默认压缩不调模型：省掉长任务每轮 1 次摘要请求。"""
    from backend.config.settings import settings
    monkeypatch.setattr(settings, "compact_llm_summary", False)
    agent = _agent_with_history()
    calls = {"n": 0}

    class _Counting:
        async def chat(self, messages, **kw):
            calls["n"] += 1
            return "模型摘要"

    out = R(agent._maybe_compact(10, 4, _Counting()))
    assert calls["n"] == 0
    assert any("本地摘要" in str(m.get("content")) for m in out)


def test_keyword_summary_lists_touched_files_and_recent_progress():
    agent = _agent_with_history()
    agent.task.messages.append({"role": "assistant", "content": "", "tool_calls": [
        {"id": "c1", "type": "function", "function": {"name": "write_file", "arguments": '{"path":"src/game.js","content":"x"}'}},
        {"id": "c2", "type": "function", "function": {"name": "batch_edit", "arguments": '{"edits":[{"path":"index.html","old_str":"a","new_str":"b"}]}'}},
    ]})
    s = agent._keyword_summary(agent.task.messages)
    assert "本地摘要" in s
    assert "src/game.js" in s and "index.html" in s
    assert "write_file×1" in s and "batch_edit×1" in s


def test_compaction_falls_back_on_model_error(monkeypatch):
    from backend.config.settings import settings
    monkeypatch.setattr(settings, "compact_llm_summary", True)
    agent = _agent_with_history()
    out = R(agent._maybe_compact(10, 4, _FailLLM()))
    assert any("历史对话摘要" in str(m.get("content")) for m in out)


def test_recent_tool_result_is_not_cut_to_500_chars():
    agent = _agent_with_history()
    long_text = "FILE_HEAD\n" + ("x = 1\n" * 800) + "FILE_TAIL"
    agent.task.messages.append({"role": "tool", "content": long_text})
    out = R(agent._maybe_compact(10 ** 7, 10, None))
    sent = out[-1]["content"]
    assert "FILE_HEAD" in sent and "FILE_TAIL" in sent, "最近一次工具结果必须完整给模型看"
    assert "已截断" not in sent


def test_old_tool_result_still_truncated_in_prompt():
    agent = _agent_with_history()
    agent.task.messages.insert(1, {"role": "tool", "content": "OLD_HEAD\n" + "y" * 3000 + "OLD_TAIL"})
    out = R(agent._maybe_compact(10 ** 7, 4, None))
    old_sent = out[1]["content"]
    assert "OLD_TAIL" not in old_sent and "已截断" in old_sent


def test_compaction_cache_reused(monkeypatch):
    from backend.config.settings import settings
    monkeypatch.setattr(settings, "compact_llm_summary", True)
    agent = _agent_with_history()
    agent._compact_cache = None
    calls = {"n": 0}

    class _Counting:
        async def chat(self, messages, **kw):
            calls["n"] += 1
            return "摘要"

    llm = _Counting()
    R(agent._maybe_compact(10, 4, llm))
    R(agent._maybe_compact(10, 4, llm))
    assert calls["n"] == 1, "历史没变时不应重复调用模型"

