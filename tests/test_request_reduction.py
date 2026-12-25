"""P1 省请求：标题本地生成 / 默认本地压缩 / Reviewer 只在高价值或机器验收失败后触发。"""
import asyncio

from backend.agent.main_agent import MainAgent, TaskState, _local_title_from_user
from backend.agent.reviewer import build_acceptance_checklist


def R(coro):
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    return loop.run_until_complete(coro)


def test_local_title_rules():
    assert _local_title_from_user("帮我做个飞机大战小游戏，要求有敌机和触屏") == "飞机大战小游戏"
    assert _local_title_from_user("做一个记账本网页\n要求能导出") == "记账本网页"
    assert _local_title_from_user("请帮我写一个待办清单工具，支持分类") == "待办清单工具"
    assert _local_title_from_user("发我") == "发我"
    assert _local_title_from_user("") == ""


def _agent(tmp_path, goal):
    agent = MainAgent(project_path=str(tmp_path))
    agent.task = TaskState(id="t-req", title="test", status="running", progress=0, current_step="",
                           project_path=str(tmp_path),
                           verification={"goal": goal, "checklist": build_acceptance_checklist(goal)})
    agent._save_state = lambda force=False: None
    return agent


def _prep_page(tmp_path, monkeypatch, html):
    (tmp_path / "index.html").write_text(html, encoding="utf-8")
    monkeypatch.setattr(
        "backend.agent.checkpoints.rollback_info",
        lambda tid: {"available": True, "files": [
            {"path": str(tmp_path / "index.html"), "action": "create", "status": "ok", "source": "shell"}]},
    )

    async def fake_smoke(*a, **k):
        return True, "网页冒烟检查通过：index.html"

    monkeypatch.setattr("backend.tools.web_smoke.run_html_browser_smoke", fake_smoke)


def test_reviewer_skipped_for_plain_tool_page_when_machine_ok(tmp_path, monkeypatch):
    from backend.config.settings import settings
    _prep_page(tmp_path, monkeypatch,
               "<html><body><h1>记账本</h1><form><input aria-label='金额'><button>保存</button></form></body></html>")
    monkeypatch.setattr(settings, "deep_review", True)
    calls = {"n": 0}

    async def fake_review(**kw):
        calls["n"] += 1
        return {"verdict": "pass", "blockers": [], "suggestions": []}

    monkeypatch.setattr("backend.agent.reviewer.review_delivery", fake_review)
    agent = _agent(tmp_path, "做一个记账本网页")
    ok, push, appendix, events = R(agent._run_delivery_gates("做一个记账本网页", "记账本网页已完成，文件 index.html"))
    assert ok is True
    assert calls["n"] == 0, "普通工具页机器验收一次通过时不再额外调 Reviewer"


def test_reviewer_still_runs_for_game_task(tmp_path, monkeypatch):
    from backend.config.settings import settings
    _prep_page(tmp_path, monkeypatch,
               "<html><body><canvas id='c'></canvas><script>var enemy=1;</script></body></html>")
    monkeypatch.setattr(settings, "deep_review", True)
    calls = {"n": 0}

    async def fake_review(**kw):
        calls["n"] += 1
        return {"verdict": "pass", "blockers": [], "suggestions": ["可以加音效"]}

    monkeypatch.setattr("backend.agent.reviewer.review_delivery", fake_review)
    agent = _agent(tmp_path, "做一个飞机大战小游戏")
    ok, push, appendix, events = R(agent._run_delivery_gates("做一个飞机大战小游戏", "飞机大战小游戏做好了，文件 index.html"))
    assert ok is True
    assert calls["n"] == 1
    assert "可以加音效" in appendix


def test_reviewer_forced_after_machine_failure_on_plain_page(tmp_path, monkeypatch):
    from backend.config.settings import settings
    _prep_page(tmp_path, monkeypatch,
               "<html><body><h1>记账本</h1><form><input aria-label='金额'><button>保存</button></form></body></html>")
    monkeypatch.setattr(settings, "deep_review", True)
    calls = {"n": 0}

    async def fake_review(**kw):
        calls["n"] += 1
        return {"verdict": "pass", "blockers": [], "suggestions": []}

    monkeypatch.setattr("backend.agent.reviewer.review_delivery", fake_review)
    agent = _agent(tmp_path, "做一个记账本网页")
    agent.task.verification["machine_ever_failed"] = True
    ok, _, _, _ = R(agent._run_delivery_gates("做一个记账本网页", "修好后重新交：文件 index.html"))
    assert ok is True and calls["n"] == 1