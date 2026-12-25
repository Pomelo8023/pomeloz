"""不同模型的参数命名习惯不一致，房子负责翻译"""
import asyncio

from backend.agent.tool_executor import ARG_ALIASES, ToolExecutor, _normalize_args


def test_edit_file_aliases():
    out = _normalize_args("edit_file", {"file_path": "a.py", "search": "x", "replace": "y"})
    assert out == {"path": "a.py", "old_str": "x", "new_str": "y"}


def test_write_file_aliases():
    out = _normalize_args("write_file", {"filename": "a.txt", "text": "hi"})
    assert out == {"path": "a.txt", "content": "hi"}


def test_batch_edit_aliases():
    edits = [{"path": "a.py", "old_str": "x", "new_str": "y"}]
    for alias in ("changes", "replacements", "operations", "items", "edits_list"):
        assert _normalize_args("batch_edit", {alias: edits}) == {"edits": edits}


def test_real_args_win_over_alias():
    out = _normalize_args("edit_file", {"path": "a.py", "file_path": "b.py", "old_str": "x", "search": "z"})
    assert out["path"] == "a.py"
    assert out["old_str"] == "x"


def test_executor_translates_before_validating(tmp_path):
    seen = {}

    async def edit_file(path="", old_str="", new_str="", **kw):
        seen.update(path=path, old=old_str, new=new_str)
        return "ok"

    ex = ToolExecutor({"edit_file": edit_file}, project_path=tmp_path)
    out = asyncio.run(ex.execute({"name": "edit_file", "args": {
        "file_path": "a.py", "search": "x", "replace": "y"}, "call_id": "1"}))
    assert seen == {"path": "a.py", "old": "x", "new": "y"}
    assert out.ok


def test_unknown_tool_suggests_closest():
    ex = ToolExecutor({"read_file": lambda: "x"})
    out = asyncio.run(ex.execute({"name": "read", "args": {"path": "a"}, "call_id": "1"}))
    assert "read_file" in out.result
    assert out.error_kind == "unknown_tool"


def test_alias_table_covers_core_tools():
    for tool in ("edit_file", "write_file", "read_file"):
        assert tool in ARG_ALIASES
