"""参考驱动创作（寻源 → 清单 → 对照验收）回归测试。

覆盖：
- search_references 寻源工具的本地打分 / 查询构造 / 失败降级 / 渲染规则；
- 创作任务识别新增说法（滑雪大冒险、像…那样的游戏、记账工具）；
- 创作门禁：没寻源不能列清单 / research 为空不能列清单 / 寻源失败也算尝试；
- 寻源记录写入 verification 并进入 Reviewer 的参照依据。
"""
import asyncio
import time

from backend.agent import main_agent as ma
from backend.agent import reviewer as rv_mod
from backend.agent.main_agent import MainAgent, TaskState, _is_creation_task
from backend.tools import reference_search as rs


def R(coro):
    return asyncio.run(coro)


def _raw(name="demo/shooter", *, spdx="MIT", lang="HTML", size=400, stars=800,
         pushed_days_ago=30, archived=False, fork=False, desc="A cool html5 shooter game"):
    pushed = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - pushed_days_ago * 86400))
    return {
        "full_name": name,
        "html_url": f"https://github.com/{name}",
        "description": desc,
        "stargazers_count": stars,
        "language": lang,
        "license": {"spdx_id": spdx} if spdx else None,
        "size": size,
        "pushed_at": pushed,
        "archived": archived,
        "fork": fork,
        "topics": ["game", "canvas"],
    }


def _agent(tmp_path, creation=True):
    agent = MainAgent(harness_name="universal", project_path=tmp_path)
    agent._save_state = lambda *a, **k: None
    agent.task = TaskState(id="t-ref", title="做一个滑雪大冒险", status="running", progress=0,
                           current_step="", messages=[],
                           verification={"goal": "做一个像滑雪大冒险那样的游戏", "creation_task": creation})
    return agent


# ---------------- 打分与查询构造 ----------------
def test_score_reference_prefers_permissive_web_small_active_repo():
    now = time.time()
    good = rs.score_reference(_raw(), now_ts=now)
    assert good["license_verdict"] == "ok" and good["spdx"] == "MIT"
    assert good["score"] >= 80, good
    assert "协议干净" in good["reasons"] and "Web 可直接试玩打包" in good["reasons"]

    gpl = rs.score_reference(_raw(spdx="GPL-3.0", lang="Java", size=50000, stars=3,
                                  pushed_days_ago=900), now_ts=now)
    assert gpl["license_verdict"] == "copyleft" and "GPL" in gpl["license_note"]
    assert gpl["score"] < good["score"] - 30

    none = rs.score_reference(_raw(spdx=None), now_ts=now)
    assert none["license_verdict"] == "none" and "只看思路" in none["license_note"]

    bad = rs.score_reference(_raw(archived=True, fork=True, stars=0), now_ts=now)
    assert "已归档" in bad["reasons"] and "fork 仓库" in bad["reasons"]
    assert bad["score"] <= good["score"] - 20

    # Java 游戏仓库带 game/canvas topics 不能被误判成「Web 可直接试玩打包」
    java_game = rs.score_reference(_raw(spdx="APACHE-2.0", lang="Java", size=24000, stars=1000), now_ts=now)
    assert "JDK" in java_game["build_hint"] and "Web 前端" not in java_game["build_hint"]
    assert "Web 可直接试玩打包" not in java_game["reasons"]


def test_queries_for_adds_kind_hint_and_stripped_fallback():
    qs = rs._queries_for("做一个飞机大战游戏", "game", "")
    assert qs and "game" in qs[0]
    assert len(qs) >= 2 and "飞机大战" in qs[1] and "html5" in qs[1]
    # 整句太长的真实模型写法：逐级退化到单个关键词，避免 GitHub 搜索整句必 0 结果
    long_q = "滑雪 滑雪大冒险 SkiFree 躲避障碍 计分 小游戏"
    lq = rs._queries_for(long_q, "game", "html5")
    assert len(lq) <= 4 and lq[0].startswith("滑雪 滑雪大冒险")
    assert any(x == "滑雪 game html5" or x == "滑雪 game" for x in lq), lq
    assert any("滑雪大冒险" in x for x in lq)
    assert rs._queries_for("", "any", "") == []
    assert rs._queries_for("记账本", "tool", "python")[0] == "记账本 tool python"


# ---------------- find_references / format_references ----------------
def test_find_references_sorts_dedupes_clamps_and_skips_second_query(monkeypatch):
    calls = []

    async def fake_get(q, per_page=8, timeout=12.0):
        calls.append(q)
        return [
            _raw("b/low", spdx="GPL-3.0", stars=5, lang="Java", size=90000),
            _raw("a/top", spdx="MIT", stars=900),
            _raw("a/top", spdx="MIT", stars=900),  # 重复
        ]

    monkeypatch.setattr(rs, "_github_get", fake_get)
    items, err = R(rs.find_references("做一个飞机大战", kind="game", max_results=99))
    assert err == "" and len(items) == 2
    assert items[0]["full_name"] == "a/top" and items[0]["score"] > items[1]["score"]
    assert len(items) <= 6  # clamp 到 6
    assert len(calls) == 1  # 第一条有结果就不再打第二条

    items, err = R(rs.find_references("飞机大战", kind="game", max_results=0))
    assert len(items) == 1  # clamp 到 1


def test_find_references_degrades_on_rate_limit_and_network_errors(monkeypatch):
    async def rate_limited(q, per_page=8, timeout=12.0):
        raise rs.ReferenceSearchError("GitHub 搜索接口限流/拒绝（HTTP 403）")

    monkeypatch.setattr(rs, "_github_get", rate_limited)
    items, err = R(rs.find_references("滑雪大冒险", kind="game"))
    assert items == [] and "限流" in err

    async def boom(q, per_page=8, timeout=12.0):
        raise RuntimeError("dns exploded")

    monkeypatch.setattr(rs, "_github_get", boom)
    items, err = R(rs.find_references("滑雪大冒险", kind="game"))
    assert items == [] and "寻源异常" in err

    txt = rs.format_references(items, "滑雪大冒险", err)
    assert "寻源未找到可用参考" in txt and "从零实现" in txt and "web_search" in txt


def test_format_references_lists_candidates_and_red_lines(monkeypatch):
    async def fake_get(q, per_page=8, timeout=12.0):
        return [_raw("a/top")]

    monkeypatch.setattr(rs, "_github_get", fake_get)
    items, err = R(rs.find_references("飞机大战", kind="game"))
    txt = rs.format_references(items, "飞机大战", err)
    assert "https://github.com/a/top" in txt and "MIT" in txt
    assert "【怎么用这些参考】" in txt and "红线" in txt and "update_task_plan" in txt
    assert "商标名" in txt


def test_search_references_schema_is_dispatchable():
    sch = rs.search_references.schema()
    assert sch["function"]["name"] == "search_references"
    params = sch["function"]["parameters"]
    assert params["type"] == "object" and "query" in params["properties"] and params["required"] == ["query"]


# ---------------- 创作任务识别：仿作 / 只说作品名 ----------------
def test_is_creation_task_recognizes_reference_style_requests():
    yes = ["帮我做一个滑雪大冒险", "我要做一个像滑雪大冒险那样的游戏", "帮我写一个记账工具",
           "做一个五子棋", "帮我做一个记事本", "做一个像飞机大战那样的网页游戏"]
    for t in yes:
        assert _is_creation_task(t), f"应判为创作任务: {t}"
    no = ["帮我看看他做的游戏有什么问题", "我安装到手机好像没有怪", "修改一下滑雪游戏的逻辑",
          "这个记账本的数据对不上", "怎么优化做游戏软件"]
    for t in no:
        assert not _is_creation_task(t), f"不应判为创作任务: {t}"


# ---------------- 门禁：先寻源 → 再列清单 ----------------
def test_plan_gate_requires_reference_research_and_non_empty_research(tmp_path):
    a = _agent(tmp_path)
    tasks = [{"title": "角色与雪道生成"}, {"title": "碰撞与计分"}, {"title": "冒烟验证并打包"}]

    # 1) 完全没调研
    txt = R(a._tool_update_task_plan(tasks=tasks, research="x"))
    assert "调研" in txt and "list_dir" in txt
    assert a._plan_first_precheck("write_file", {"path": "index.html"}) and "search_references" in a._plan_first_precheck("write_file", {"path": "index.html"})

    # 2) 只看了目录，没寻源 → 打回并点名 search_references
    a.task.messages.append({"role": "assistant", "content": None, "tool_calls": [
        {"id": "c0", "type": "function", "function": {"name": "list_dir", "arguments": "{}"}}]})
    txt = R(a._tool_update_task_plan(tasks=tasks, research="参考某项目"))
    assert "search_references" in txt and "寻源" in txt
    assert "task_plan" not in a.task.verification

    # 3) 调过 search_references（哪怕失败）→ 但 research 为空仍打回
    a.task.messages.append({"role": "assistant", "content": None, "tool_calls": [
        {"id": "c1", "type": "function", "function": {"name": "search_references", "arguments": "{\"query\":\"滑雪大冒险\"}"}}]})
    txt = R(a._tool_update_task_plan(tasks=tasks, research="   "))
    assert "research 不能为空" in txt
    assert "task_plan" not in a.task.verification

    # 4) research 写清楚 → 放行
    txt = R(a._tool_update_task_plan(
        tasks=tasks,
        research="参考 demo/snow（MIT）：采纳惯性滑行+雪崩追赶；放弃联机；从零用 Canvas 实现，原创素材"))
    assert "task_plan" in a.task.verification
    assert ("任务清单已保存" in txt) or ("已完成 0/3" in txt)
    assert a._plan_first_precheck("write_file", {"path": "index.html"}) is None


def test_web_search_also_counts_as_reference_attempt(tmp_path):
    a = _agent(tmp_path)
    a.task.messages.append({"role": "assistant", "content": None, "tool_calls": [
        {"id": "c0", "type": "function", "function": {"name": "web_search", "arguments": "{\"query\": \"滑雪大冒险 玩法\"}"}}]})
    assert a._reference_research_seen() and a._research_seen()


# ---------------- 寻源工具接入 MainAgent：记录进 verification + 进入 Reviewer 依据 ----------------
def test_search_references_tool_records_state_and_builds_reviewer_brief(tmp_path, monkeypatch):
    async def fake_get(q, per_page=8, timeout=12.0):
        return [_raw("demo/snow", spdx="MIT"), _raw("demo/gpl-snow", spdx="GPL-3.0", stars=10)]

    monkeypatch.setattr(rs, "_github_get", fake_get)
    a = _agent(tmp_path)
    a._get_available_tools()  # 触发懒注册
    tool = a._tool_registry.get("search_references")
    assert tool is not None, "search_references 必须注册进 MainAgent"

    out = R(tool(query="滑雪大冒险", kind="game"))
    assert "demo/snow" in out and "https://github.com/demo/snow" in out
    ver = a.task.verification
    refs = ver["references"]
    assert refs["attempted"] is True and refs["ok"] is True and refs["count"] == 2
    assert [c["name"] for c in refs["candidates"]][:1] == ["demo/snow"]
    assert any(c["license"] == "copyleft" for c in refs["candidates"])

    # 空 query 不抛异常，给参数提示
    assert "query 不能为空" in R(tool(query="  "))

    # 非创作任务的 brief 为空；创作任务 + research 才给 Reviewer 对照依据
    assert a._reference_brief({"creation_task": False}) == ""
    ver["task_plan"] = {"items": [{"title": "x", "status": "todo"}],
                        "research": "参考 demo/snow（MIT）：采纳惯性滑行；从零实现"}
    brief = a._reference_brief(ver)
    assert "寻源候选" in brief and "demo/snow" in brief and "采纳惯性滑行" in brief and "商标名" in brief

    # 交付规则块里也会提示「参考与取舍」
    rules = a._delivery_rules_block()
    assert "参考与取舍" in rules and "demo/snow" in rules


def test_search_references_exposed_in_available_tools(tmp_path):
    a = MainAgent(harness_name="universal", project_path=None)
    tools = a._get_available_tools()
    sch = next((t for t in tools if t["function"]["name"] == "search_references"), None)
    assert sch is not None, "search_references 必须下发给模型"
    params = sch["function"]["parameters"]
    assert params["type"] == "object" and isinstance(params["properties"], dict)
    assert params["required"] == ["query"]


def test_reviewer_prompt_includes_reference_brief(monkeypatch):
    captured = {}

    class FakeLLM:
        async def chat(self, messages, **kw):
            captured["prompt"] = messages[-1]["content"]
            captured["system"] = messages[0]["content"]

            class R:
                content = '{"verdict": "pass", "blockers": [], "suggestions": []}'
            return R()

    from backend.llm import registry as reg
    monkeypatch.setattr(reg.registry, "get_resilient_client", lambda *_: FakeLLM())
    out = R(rv_mod.review_delivery(
        goal="做一个滑雪大冒险游戏", checklist=["能开始", "有障碍"],
        project_path=".", draft_final="做完了", machine_evidence="smoke ok",
        reference_brief="寻源候选：\n- demo/snow | https://github.com/demo/snow | 协议:MIT",
    ))
    assert out["verdict"] == "pass"
    assert "本次参考调研与取舍" in captured["prompt"] and "demo/snow" in captured["prompt"]
    assert "参考调研落空" in captured["system"]