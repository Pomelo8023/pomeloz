"""主循环收尾闸门的集成回归：pending 答案、纯文字收尾验证、网页冒烟失效。"""
import asyncio
import json

import backend.agent.main_agent as main_agent
import backend.agent.checkpoints as checkpoints
from backend.agent.main_agent import MainAgent
from backend.tools.file_ops import write_file, edit_file


class _StubTrace:
    def __init__(self, *a, **k):
        pass

    def mark(self, *a, **k):
        pass

    def record_outcome(self, *a, **k):
        pass


class _ScriptedLLM:
    def __init__(self, steps, web_tool_result="网页冒烟检查通过：index.html（模拟）"):
        self.steps = steps
        self.calls = 0
        self._model_name = "test-model"
        self.web_tool_result = web_tool_result
        self.web_tool_calls = 0

    async def chat_with_tools(self, messages, tools=None, temperature=0.3, thinking_mode=False):
        idx = min(self.calls, len(self.steps) - 1)
        self.calls += 1
        step = self.steps[idx]
        kind = step[0]
        if kind == "text":
            return {"content": step[1], "tool_calls": []}
        name = "final_answer" if kind == "final" else kind
        args = step[1]
        return {
            "content": "",
            "tool_calls": [{
                "id": f"call_{self.calls}",
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
            }],
        }


def _make_agent(tmp_path, monkeypatch, steps, checks_seq, smoke_seq):
    llm = _ScriptedLLM(steps)
    monkeypatch.setattr(main_agent.registry, "get_resilient_client", lambda *a, **k: llm)
    monkeypatch.setattr(main_agent, "TaskTrace", _StubTrace, raising=False)
    monkeypatch.setattr(main_agent, "_auto_web_smoke", _make_auto_smoke(smoke_seq))
    import backend.tools.checks as checks_mod
    checks_calls = []

    async def fake_checks(target="auto", project_path=None):
        checks_calls.append(target)
        i = min(len(checks_calls) - 1, len(checks_seq) - 1)
        return checks_seq[i]

    monkeypatch.setattr(checks_mod, "run_checks", fake_checks)
    monkeypatch.setattr(checkpoints, "checkpoint", lambda *a, **k: None)
    monkeypatch.setattr(checkpoints, "set_current_task", lambda *a, **k: None)
    import backend.agent.trace as trace_mod
    monkeypatch.setattr(trace_mod, "TaskTrace", _StubTrace)

    agent = MainAgent(harness_name="universal", project_path=tmp_path)
    agent._register_tools = lambda: None

    async def allow(_name, _args):
        return True, ""
    agent._approve_tool = allow

    async def final_answer(answer="", **kw):
        return answer
    final_answer.schema = lambda: {"type": "function", "function": {
        "name": "final_answer", "description": "",
        "parameters": {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"]},
    }}

    async def web_tool(path="", **kw):
        llm.web_tool_calls += 1
        return llm.web_tool_result
    web_tool.schema = lambda: {"type": "function", "function": {
        "name": "web_smoke_check", "description": "",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}}},
    }}

    agent._tool_registry = {
        "write_file": write_file,
        "edit_file": edit_file,
        "final_answer": final_answer,
        "web_smoke_check": web_tool,
    }
    agent._tool_executor = None

    async def noop(*a, **k):
        return None
    agent._save_state = lambda *a, **k: None
    agent._finish_trace = lambda *a, **k: None
    agent._emit_event = lambda *a, **k: None
    agent._auto_commit = noop
    agent._auto_extract_memory = noop
    return agent, llm, checks_calls


def _make_auto_smoke(seq):
    calls = []

    async def fake(project_path, user_text):
        calls.append(user_text)
        i = min(len(calls) - 1, len(seq) - 1)
        return seq[i]

    fake.calls = calls
    return fake


def _run(agent, prompt):
    async def collect():
        return [ev async for ev in agent.run(prompt)]
    return asyncio.run(collect())


PROMPT = "修复 index.html，确保双击能正常显示。"


def test_pending_answer_is_dropped_when_later_gate_blocks(tmp_path, monkeypatch):
    steps = [
        ("write_file", {"path": "index.html", "content": "<html><body>v1</body></html>"}),
        ("final", {"answer": "已修复 index.html 的脚本加载方式，现在双击打开可以正常显示并运行。"}),
        ("edit_file", {"path": "index.html", "old_str": "v1", "new_str": "v2"}),
        ("final", {"answer": "第二次修复完成：index.html 已改成普通脚本，并在本地检查通过。"}),
    ]
    smoke_seq = [
        (False, "网页冒烟检查未通过：模拟首页空白"),
        (True, "网页冒烟检查通过：index.html（模拟）"),
    ]
    agent, llm, checks_calls = _make_agent(
        tmp_path, monkeypatch, steps, checks_seq=["检查全部通过。"], smoke_seq=smoke_seq,
    )
    events = _run(agent, PROMPT)
    assert llm.calls == 4, "网页冒烟失败后应继续让模型修，不能用旧答案提前收尾"
    assert agent.task.status == "completed"
    answers = [m.get("content") or "" for m in agent.task.messages
               if m.get("role") == "assistant" and (m.get("content") or "").strip()]
    assert not any("现在双击打开可以正常显示并运行" in a for a in answers), "旧答案不应被发出"
    assert any("第二次修复完成" in a and "自动验证" in a for a in answers)
    assert any(ev.get("type") == "message_chunk" and "第二次修复完成" in (ev.get("content") or "")
               for ev in events)
    assert len(checks_calls) == 2


def test_plain_text_finish_is_blocked_by_auto_checks(tmp_path, monkeypatch):
    steps = [
        ("write_file", {"path": "index.html", "content": "<html><body>v1</body></html>"}),
        ("text", "已修复 index.html 的脚本加载方式，现在双击打开可以正常显示并运行。"),
        ("text", "补充验证结果：重新跑过检查，index.html 页面显示正常。"),
    ]
    agent, llm, checks_calls = _make_agent(
        tmp_path, monkeypatch, steps,
        checks_seq=["❌ 有检查未通过：模拟检查失败", "检查全部通过。"],
        smoke_seq=[(True, "网页冒烟检查通过：index.html（模拟）")],
    )
    _run(agent, PROMPT)
    assert len(checks_calls) == 2, "纯文字收尾也必须先过自动检查，失败后拦住一次"
    assert llm.calls == 3
    assert any("系统自动跑的检查没过" in (m.get("content") or "")
               for m in agent.task.messages if m.get("role") == "user")
    assert agent.task.status == "completed"


def test_unnamed_html_deliverable_still_gets_auto_smoke(tmp_path, monkeypatch):
    steps = [
        ("write_file", {"path": "index.html", "content": "<html><body>v1</body></html>"}),
        ("text", "已修复网页的脚本加载方式，现在双击打开可以正常显示并运行。"),
    ]
    agent, llm, _ = _make_agent(
        tmp_path, monkeypatch, steps,
        checks_seq=["检查全部通过。"],
        smoke_seq=[(True, "网页冒烟检查通过：index.html（模拟）")],
    )
    _run(agent, "修复这个网页，确保双击能正常显示。")
    assert llm.calls == 2
    assert len(main_agent._auto_web_smoke.calls) == 1, "没写文件名的 HTML 任务也要按编辑记录自动冒烟"
    assert agent.task.status == "completed"


def test_editing_after_smoke_pass_invalidates_the_pass(tmp_path, monkeypatch):
    steps = [
        ("write_file", {"path": "index.html", "content": "<html><body>v1</body></html>"}),
        ("web_smoke_check", {"path": "index.html"}),
        ("edit_file", {"path": "index.html", "old_str": "v1", "new_str": "v2"}),
        ("final", {"answer": "已调整 index.html 的页面标题和按钮样式，本地测试检查通过。"}),
    ]
    agent, llm, _ = _make_agent(
        tmp_path, monkeypatch, steps,
        checks_seq=["检查全部通过。"],
        smoke_seq=[(True, "网页冒烟检查通过：index.html（模拟）")],
    )
    _run(agent, PROMPT)
    assert llm.web_tool_calls == 1
    # 自检通过后改了文件，收尾前必须重新自动冒烟
    assert len(main_agent._auto_web_smoke.calls) == 1
    assert llm.calls == 4
    assert agent.task.status == "completed"


def test_polish_warnings_block_final_once_then_clean_pass(tmp_path, monkeypatch):
    steps = [
        ("write_file", {"path": "index.html", "content": "<html><body>v1</body></html>"}),
        ("final", {"answer": "第一次尝试：index.html 已修复并验证可用，浏览器冒烟通过。"}),
        ("edit_file", {"path": "index.html", "old_str": "v1", "new_str": "v2"}),
        ("final", {"answer": "第二次收尾：按细节提醒补了 viewport 和触控尺寸，index.html 复查无提醒。"}),
    ]
    warning_text = (
        "网页冒烟检查通过：index.html（模拟）\n"
        "细节提醒（请修复后重新检查，修完再收尾）：\n- 缺少 viewport"
    )
    smoke_seq = [
        (False, warning_text),
        (True, "网页冒烟检查通过：index.html（模拟）"),
    ]
    agent, llm, _ = _make_agent(
        tmp_path, monkeypatch, steps,
        checks_seq=["检查全部通过。"],
        smoke_seq=smoke_seq,
    )
    _run(agent, PROMPT)
    assert llm.calls == 4, "有前端细节提醒时应收尾拦回一次，修完再放行"
    assert len(main_agent._auto_web_smoke.calls) == 2
    user_msgs = [m.get("content") or "" for m in agent.task.messages if m.get("role") == "user"]
    assert any("前端细节提醒" in m and "只改必要的样式" in m for m in user_msgs)
    assert agent.task.status == "completed"
    answers = [m.get("content") or "" for m in agent.task.messages
               if m.get("role") == "assistant" and (m.get("content") or "").strip()]
    assert not any("第一次尝试" in a for a in answers)


def test_passing_web_smoke_counts_as_verification_for_final_answer(tmp_path, monkeypatch):
    steps = [
        ("write_file", {"path": "index.html", "content": "<html><body>v1</body></html>"}),
        ("web_smoke_check", {"path": "index.html"}),
        ("final", {"answer": "已修复 index.html，双击打开页面显示正常，按钮也有反应，浏览器冒烟检查通过。"}),
    ]
    agent, llm, checks_calls = _make_agent(
        tmp_path, monkeypatch, steps,
        checks_seq=["没找到可运行的检查。"],
        smoke_seq=[(True, "网页冒烟检查通过：index.html（模拟）")],
    )
    events = _run(agent, PROMPT)
    assert agent.task.status == "completed"
    assert llm.web_tool_calls == 1
    assert len(checks_calls) == 0, "冒烟已通过时不应再跑自动检查拦回 final_answer"
    assert llm.calls == 3, "不需要再让模型重发一次 final_answer"
    finals = [ev for ev in events if ev.get("type") == "message_chunk" and "浏览器冒烟检查通过" in (ev.get("content") or "")]
    assert len(finals) == 1


BUDGET_PROMPT = """这个记账工具帮我再升级一版，直接在当前项目改：
1. 记录用 localStorage 保存：第一次打开没有存档时，用现在这 3 条示例；之后新增或删除记录，刷新页面不能丢。注意 Node 跑测试时没有 localStorage，不能因此报错。
2. 在列表上方加一行当前筛选的汇总，比如“全部 · 3 笔 · 合计 ¥5980.00”；切换全部/收入/支出时，笔数和小计跟着变。
3. 加一个“导出 CSV”按钮，把当前筛选结果导出成 CSV（带 BOM，列为：备注,类型,金额，金额用元并保留两位小数）。
4. 手机端再收拾一下：列表里的备注、金额和删除按钮排得紧凑些，别让删除按钮单独占一行；筛选按钮当前选中项要有明显高亮。
5. 原有功能别弄坏，测试文件不要改。改完跑 `npm test` 和 `web_smoke_check`，细节提醒清零再收尾。"""

INCOMPLETE_FINAL = (
    "已按「移动端 390px 下记录行紧凑、删除按钮不独占一行」完成修改。改动：styles.css 将 .record-item 改成横排。"
    "验证：npm test 3/3 通过，web_smoke_check 无控制台报错。"
)

COMPLETE_FINAL = """完成升级并验证通过：
1. app.js 用 localStorage 保存记录，首次无存档用 3 条示例，新增/删除后刷新不丢，Node 测试环境不报错。
2. 列表上方新增筛选汇总行，全部显示「全部 · 3 笔 · 合计 ¥5980.00」，切换收入/支出时笔数和小计同步更新。
3. 新增导出 CSV 按钮，带 BOM，列为备注,类型,金额，金额按元两位小数，且只导出当前筛选结果。
4. 手机端 390px 记录行横排紧凑，删除按钮不独占一行；筛选按钮当前项用 active 明显高亮。
5. 原有功能保留、测试文件未改，已运行 npm test（3/3 通过）和 web_smoke_check（细节提醒清零）。"""


def test_numbered_checklist_catches_final_that_only_reports_last_item():
    from backend.agent.main_agent import _checklist_missing, _numbered_requirements

    items = _numbered_requirements(BUDGET_PROMPT)
    assert len(items) == 5
    missing = [idx for idx, _ in _checklist_missing(INCOMPLETE_FINAL, BUDGET_PROMPT)]
    assert missing == [1, 2, 3], f"应发现漏报 localStorage、汇总、CSV，实际={missing}"
    assert _checklist_missing(COMPLETE_FINAL, BUDGET_PROMPT) == []
    # 非编号需求任务不做这项检查
    assert _checklist_missing("已完成", "帮我修一下这个 bug") == []


def test_incomplete_numbered_final_is_nudged_once_then_accepted(tmp_path, monkeypatch):
    steps = [
        ("write_file", {"path": "app.js", "content": "var records = [];\n"}),
        ("final", {"answer": INCOMPLETE_FINAL}),
        ("final", {"answer": COMPLETE_FINAL}),
    ]
    agent, llm, checks_calls = _make_agent(
        tmp_path, monkeypatch, steps,
        checks_seq=["检查全部通过。"],
        smoke_seq=[(True, "")],
    )
    events = _run(agent, BUDGET_PROMPT)
    assert llm.calls == 3, "收尾漏项应被拦回一次，让模型按编号补全"
    user_msgs = [m.get("content") or "" for m in agent.task.messages if m.get("role") == "user"]
    joined = "\n".join(user_msgs)
    assert "没有覆盖" in joined and "第 1 项" in joined and "第 2 项" in joined and "第 3 项" in joined
    assert "按用户编号逐条对照" in joined
    assert any(ev.get("type") == "status" and "逐条补全" in (ev.get("message") or "") for ev in events)
    answers = [m.get("content") or "" for m in agent.task.messages
               if m.get("role") == "assistant" and (m.get("content") or "").strip()]
    assert any("筛选汇总行" in a and "导出 CSV" in a for a in answers)
    assert not any("已按「移动端 390px" in a for a in answers), "被拦下的不完整收尾不应发给用户"
    assert agent.task.status == "completed"