"""纯问答/画图不该被「还没动手就交卷」门禁推回去重答。"""
from backend.agent.main_agent import (
    _task_requires_action,
    _task_requires_edit,
    _deliverable_paths,
    _missing_deliverables,
)


def test_missing_deliverables_are_detected(tmp_path):
    game = tmp_path / "eval_game"
    game.mkdir()
    (game / "index.html").write_text("ok", encoding="utf-8")
    prompt = (
        "请交付 eval_game\\index.html、eval_game\\game.js、REPORT.md；"
        "然后运行 node eval_game\\game.test.js 验证。"
    )
    paths = _deliverable_paths(prompt)
    assert set(paths) == {
        "eval_game/index.html", "eval_game/game.js", "REPORT.md", "eval_game/game.test.js",
    }
    missing = _missing_deliverables(str(tmp_path), prompt)
    assert set(missing) == {"eval_game/game.js", "eval_game/REPORT.md", "eval_game/game.test.js"}


def test_deleted_files_are_not_deliverables_and_bare_names_follow_subdir(tmp_path):
    game = tmp_path / "eval_game"
    game.mkdir()
    (game / "game.js").write_text("ok", encoding="utf-8")
    prompt = (
        "修复 eval_game\\game.js，删除临时调试文件 eval_game\\debug4.js。"
        "补写 eval_game\\REPORT.md，确认 game.js、REPORT.md 齐全，debug4.js 已删除。"
    )
    paths = _deliverable_paths(prompt)
    assert not any("debug4" in p for p in paths)
    assert set(_missing_deliverables(str(tmp_path), prompt)) == {"eval_game/REPORT.md"}


def test_delete_wording_does_not_leak_across_clauses(tmp_path):
    # 前一个分句说“删掉”，不能把后面的交付文件一起误跳过
    assert _deliverable_paths("删掉 debug.js，修好 index.html") == ["index.html"]
    assert _deliverable_paths("删除 debug4.js 后交付 index.html") == ["index.html"]
    assert _deliverable_paths("把 debug4.js 删掉，并交付 index.html") == ["index.html"]
    assert _deliverable_paths("交付 a.html，删掉 debug.js") == ["a.html"]
    assert _deliverable_paths("删掉 debug.js，然后修好 game.js 和 REPORT.md") == [
        "game.js", "REPORT.md",
    ]
    # 已删除的文件不能因为标点写法不同又被当成缺失交付物
    assert _deliverable_paths("debug4.js，已删除") == []
    assert _deliverable_paths("debug4.js（已删除）") == []
    (tmp_path / "index.html").write_text("ok", encoding="utf-8")
    assert _missing_deliverables(str(tmp_path), "修好 index.html，debug4.js，已删除") == []


def test_pure_qa_and_drawing_do_not_require_action():
    assert not _task_requires_action("svg")
    assert not _task_requires_action("帮我画一下整体架构图")
    assert not _task_requires_action("经常刷短视频会让大脑变笨吗？")
    assert not _task_requires_action("解释一下什么是 ReAct")


def test_action_requests_still_require_action():
    assert _task_requires_action("帮我修复这个 bug")
    assert _task_requires_action("把输入框改成圆角")
    assert _task_requires_action("跑一下测试")
    assert _task_requires_action("删除多余的文件")


def test_edit_expectation_distinguishes_readonly_work():
    assert _task_requires_edit("帮我修复这个 bug")
    assert _task_requires_edit("实现一个 2048 小游戏")
    assert _task_requires_edit("把这个函数改成异步")
    assert not _task_requires_edit("帮我看看有没有 bug")
    assert not _task_requires_edit("跑一下测试")
    assert not _task_requires_edit("解释一下什么是 ReAct")