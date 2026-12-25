"""build16：创作类任务「先调研 → 列任务清单 → 再动手」的回归测试。"""
import asyncio

from backend.agent import main_agent as ma
from backend.agent.main_agent import (
    MainAgent, TaskState, _is_creation_task, _normalize_plan_items, _format_plan,
)
from backend.agent.tool_executor import ToolExecutor


def R(coro):
    return asyncio.run(coro)


def _make_agent(tmp_path, creation=True, plan=None):
    agent = MainAgent(harness_name="universal", project_path=tmp_path)
    agent._save_state = lambda *a, **k: None
    ver = {"goal": "做一个飞机大战游戏", "creation_task": creation}
    if plan is not None:
        ver["task_plan"] = plan
    agent.task = TaskState(id="t-plan", title="做个游戏", status="running", progress=0,
                           current_step="", messages=[], verification=ver)
    return agent


# ---------------- 需求判定 ----------------
def test_is_creation_task_detects_new_product_requests():
    yes = ["帮我做一个飞机大战游戏", "写一个贪吃蛇小游戏", "开发一个待办网页", "做个计算器工具",
           "帮我写一个安卓app", "制作一个打砖块的html游戏", "做一个游戏，画面要优化得好看"]
    no = ["修复飞机大战的 bug", "飞机大战有个问题：只有飞机没有小怪", "他做的游戏有问题吗",
          "改一下 index.html 的样式", "这个做游戏软件怎么优化", "检查一下项目能否打包",
          "优化一下做游戏的软件", "修改代码让生成的游戏更好玩"]
    for t in yes:
        assert _is_creation_task(t), f"应判为创作任务: {t}"
    for t in no:
        assert not _is_creation_task(t), f"不应判为创作任务: {t}"


def test_normalize_plan_items_accepts_strings_dicts_and_status_aliases():
    items = _normalize_plan_items([
        {"title": "搭建画布与开始界面", "status": "done"},
        {"task": "敌机生成", "state": "进行中"},
        "触屏拖动",
        {"title": "  ", "status": "todo"},
        {"title": "打包 APK", "status": "completed"},
    ])
    assert [x["title"] for x in items] == ["搭建画布与开始界面", "敌机生成", "触屏拖动", "打包 APK"]
    assert [x["status"] for x in items] == ["done", "doing", "todo", "done"]
    # JSON 字符串也能吃
    assert _normalize_plan_items('[{"title":"a"}]')[0] == {"title": "a", "status": "todo"}
    # 最多 12 条
    assert len(_normalize_plan_items([{"title": f"t{i}"} for i in range(30)])) == 12


def test_format_plan_shows_progress_and_research():
    txt = _format_plan({"items": [{"title": "a", "status": "done"}, {"title": "b", "status": "todo"}],
                        "research": "参考经典纵版射击玩法"})
    assert "已完成 1/2" in txt and "参考经典纵版射击玩法" in txt


# ---------------- ToolExecutor 前置门禁 ----------------
class _FakeFn:
    schema = {"type": "function", "function": {
        "name": "write_file",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
                       "required": ["path", "content"]},
    }}

    def __init__(self):
        self.called = 0

    async def __call__(self, path="", content="", **kw):
        self.called += 1
        return f"已写入 {path}"


def test_executor_pre_check_blocks_without_running_tool():
    fn = _FakeFn()
    seen = []

    def pre(name, args):
        seen.append((name, args.get("path")))
        return "先列任务清单" if name == "write_file" else None

    ex = ToolExecutor(registry={"write_file": fn}, pre_check=pre)
    out = R(ex.execute({"name": "write_file", "args": {"path": "index.html", "content": "<html>"}, "call_id": "c1"}))
    assert out.ok is False and out.error_kind == "plan_required"
    assert "先列任务清单" in out.result
    assert fn.called == 0, "被门禁拦下的调用不能真正执行"
    assert seen == [("write_file", "index.html")]

    # 门禁放行（返回 None）后正常执行
    ex2 = ToolExecutor(registry={"write_file": fn}, pre_check=lambda n, a: None)
    out2 = R(ex2.execute({"name": "write_file", "args": {"path": "index.html", "content": "<html>"}, "call_id": "c2"}))
    assert out2.ok is True and "已写入" in out2.result and fn.called == 1

    # 门禁自己抛异常不能影响执行
    def boom(n, a):
        raise RuntimeError("x")

    ex3 = ToolExecutor(registry={"write_file": fn}, pre_check=boom)
    out3 = R(ex3.execute({"name": "write_file", "args": {"path": "a.html", "content": "x"}, "call_id": "c3"}))
    assert out3.ok is True and fn.called == 2


# ---------------- 主 Agent：门禁 + update_task_plan ----------------
def test_precheck_requires_plan_only_for_creation_tasks(tmp_path):
    a = _make_agent(tmp_path, creation=True)
    msg = a._plan_first_precheck("write_file", {"path": "index.html"})
    assert msg and "update_task_plan" in msg and "list_dir" in msg
    assert a._plan_first_precheck("build_web_apk", {"html_path": "index.html"})
    assert a._plan_first_precheck("read_file", {"path": "x"}) is None
    assert a._plan_first_precheck("web_search", {"query": "x"}) is None

    # 非创作任务（修 bug/改文档）不拦
    b = _make_agent(tmp_path, creation=False)
    assert b._plan_first_precheck("write_file", {"path": "index.html"}) is None

    # 已有清单后放行
    c = _make_agent(tmp_path, creation=True, plan={"items": [{"title": "x", "status": "todo"}]})
    assert c._plan_first_precheck("edit_file", {"path": "index.html"}) is None


def test_update_task_plan_requires_research_first_then_saves_progress(tmp_path):
    a = _make_agent(tmp_path, creation=True)
    tasks = [
        {"title": "搭建画布、HUD 与开始界面", "status": "todo"},
        {"title": "玩家战机与触屏拖动、射击", "status": "todo"},
        {"title": "敌机开局 1 秒内刷出并持续生成、碰撞扣血与得分", "status": "todo"},
        {"title": "web_smoke_check 通过并打包 APK、发送文件", "status": "todo"},
    ]
    # 没调研就列清单 → 打回，不落盘
    txt = R(a._tool_update_task_plan(tasks=tasks, research=""))
    assert "调研" in txt and "list_dir" in txt
    assert "task_plan" not in a.task.verification

    # 做过一步 list_dir 调研后：还差「参考寻源」→ 仍打回，并提示 search_references
    a.task.messages.append({"role": "assistant", "content": None, "tool_calls": [
        {"id": "c0", "type": "function", "function": {"name": "list_dir", "arguments": "{}"}}]})
    txt = R(a._tool_update_task_plan(tasks=tasks, research="目录为空，从零开始；参考经典纵版射击玩法，开局 1 秒内出怪"))
    assert "search_references" in txt and "寻源" in txt
    assert "task_plan" not in a.task.verification

    # 调过一次 search_references（无论返回与否都算尝试）→ 但 research 为空仍打回
    a.task.messages.append({"role": "assistant", "content": None, "tool_calls": [
        {"id": "c1", "type": "function", "function": {"name": "search_references", "arguments": "{\"query\": \"飞机大战\"}"}}]})
    txt = R(a._tool_update_task_plan(tasks=tasks, research=""))
    assert "research 不能为空" in txt
    assert "task_plan" not in a.task.verification

    # 补齐 research（写清参考来源/采纳点/放弃点）→ 允许保存
    txt = R(a._tool_update_task_plan(tasks=tasks, research="参考 classic-shooter（MIT，仅参考）：采纳开局 1 秒内出怪、掉落；放弃复杂关卡；从零实现"))
    assert "任务清单已保存" in txt or "已完成 0/4" in txt
    assert "还有 4 项未完成" in txt and "敌机开局 1 秒内刷出" in txt
    plan = a.task.verification["task_plan"]
    assert len(plan["items"]) == 4 and "classic-shooter" in plan["research"]
    assert a._plan_first_precheck("write_file", {"path": "index.html"}) is None

    # 完成 2 项后更新（不重复传 research 也保留原调研记录）
    tasks[0]["status"] = "done"
    tasks[1]["status"] = "done"
    txt = R(a._tool_update_task_plan(tasks=tasks))
    assert "已完成 2/4" in txt and "还有 2 项未完成" in txt
    assert a.task.verification["task_plan"]["research"].startswith("参考 classic-shooter")
    assert a.task.verification["task_plan"]["version"] == 2

    # 全部完成
    for t in tasks:
        t["status"] = "done"
    txt = R(a._tool_update_task_plan(tasks=tasks))
    assert "已完成 4/4" in txt and "清单已全部完成" in txt and "web_smoke_check" in txt

    # 少于 2 条不接受
    assert "至少要有 2 条" in R(a._tool_update_task_plan(tasks=[{"title": "只写一条"}]))
    assert "至少要有 2 条" in R(a._tool_update_task_plan(tasks=[]))


def test_update_task_plan_tool_schema_exposed():
    a = MainAgent(harness_name="universal", project_path=None)
    tools = a._get_available_tools()
    sch = next((t for t in tools if t["function"]["name"] == "update_task_plan"), None)
    assert sch is not None, "update_task_plan 必须下发给模型"
    fn = sch["function"]
    assert "tasks" in fn["parameters"]["properties"] and "research" in fn["parameters"]["properties"]
    assert fn["parameters"]["required"] == ["tasks"]
    assert "update_task_plan" in a.harness.available_tools
    # 系统提示词里要有「先调研 → 列清单 → 再动手」规则
    prompt = a.harness.system_prompt
    assert "update_task_plan" in prompt and "先调研" in prompt and "任务清单" in prompt


def test_executor_wired_with_plan_precheck(tmp_path):
    a = _make_agent(tmp_path, creation=True)
    assert a._executor().pre_check == a._plan_first_precheck


# ---------------- 交付闸门 ----------------
def test_delivery_gate_blocks_missing_or_undone_plan(tmp_path):
    a = _make_agent(tmp_path, creation=True)
    ok, push, app, events = R(a._run_delivery_gates("做一个飞机大战游戏", "做好了"))
    assert ok is False and "update_task_plan" in push and "任务清单" in push
    assert a.task.verification.get("plan_pushbacks") == 1

    a2 = _make_agent(tmp_path, creation=True, plan={"items": [
        {"title": "搭建界面", "status": "done"},
        {"title": "敌机生成与碰撞", "status": "doing"},
    ]})
    ok, push, app, events = R(a2._run_delivery_gates("做一个飞机大战游戏", "做好了"))
    assert ok is False and "敌机生成与碰撞" in push and "未完成" in push


def test_delivery_gate_passes_when_plan_all_done(tmp_path):
    a = _make_agent(tmp_path, creation=True, plan={"items": [
        {"title": "搭建界面", "status": "done"},
        {"title": "敌机生成与碰撞", "status": "done"},
    ]})
    ok, push, app, events = R(a._run_delivery_gates("做一个飞机大战游戏", "做好了"))
    assert ok is True and not push


def test_delivery_gate_stops_pushing_after_limit_and_marks_partial(tmp_path):
    a = _make_agent(tmp_path, creation=True)
    for _ in range(3):
        ok, push, app, events = R(a._run_delivery_gates("做一个飞机大战游戏", "做好了"))
        assert ok is False
    ok, push, app, events = R(a._run_delivery_gates("做一个飞机大战游戏", "做好了"))
    assert ok is True and "部分完成" in app and "任务清单" in app
    assert a.task.verification.get("partial") is True


def test_delivery_gate_skips_plan_check_for_repair_tasks(tmp_path):
    a = MainAgent(harness_name="universal", project_path=tmp_path)
    a._save_state = lambda *a, **k: None
    a.task = TaskState(id="t-fix", title="修 bug", status="running", progress=0, current_step="",
                       messages=[], verification={"goal": "修复飞机大战的 bug", "creation_task": False})
    ok, push, app, events = R(a._run_delivery_gates("修复飞机大战的 bug", "修好了"))
    assert ok is True and not push