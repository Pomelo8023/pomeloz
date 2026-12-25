"""batch_edit：一次工具调用完成多处定点替换，同时保留 edit_file 的安全边界。"""
import asyncio
import json

from backend.agent.discipline import EditGuard, reset_guard, set_current_guard
from backend.tools.file_ops import MAX_BATCH_EDITS, batch_edit, edit_file


def _run(coro):
    return asyncio.run(coro)


def test_batch_edit_across_files_and_same_file(tmp_path):
    a = tmp_path / "a.py"
    b = tmp_path / "b.py"
    a.write_text("x = 1\ny = 2\n", encoding="utf-8")
    b.write_text("title = 'old'\n", encoding="utf-8")

    guard = EditGuard()
    set_current_guard(guard)
    try:
        out = _run(batch_edit([
            {"path": "a.py", "old_str": "x = 1", "new_str": "x = 10"},
            {"path": "b.py", "old_str": "title = 'old'", "new_str": "title = 'new'"},
            {"path": "a.py", "old_str": "y = 2", "new_str": "y = 20"},
        ], project_path=tmp_path))
    finally:
        reset_guard()

    assert out.startswith("已替换 3 处")
    assert "全部成功" in out
    assert "无需再 read_file 复读" in out
    assert a.read_text(encoding="utf-8") == "x = 10\ny = 20\n"
    assert b.read_text(encoding="utf-8") == "title = 'new'\n"
    assert len(guard.edits) == 3
    assert guard.code_dirty is True
    assert guard.verified is False


def test_batch_edit_reports_partial_failure_and_keeps_successful_changes(tmp_path):
    a = tmp_path / "a.py"
    b = tmp_path / "b.py"
    a.write_text("x = 1\n", encoding="utf-8")
    b.write_text("y = 2\n", encoding="utf-8")

    out = _run(batch_edit([
        {"path": "a.py", "old_str": "x = 1", "new_str": "x = 10"},
        {"path": "b.py", "old_str": "NOT THERE", "new_str": "z = 3"},
        {"path": "b.py", "old_str": "y = 2", "new_str": "y = 20"},
    ], project_path=tmp_path))

    assert out.startswith("已替换 2 处，另有 1 处失败")
    assert "✓" in out and "✗" in out
    assert "不要重做" in out
    assert a.read_text(encoding="utf-8") == "x = 10\n"
    assert b.read_text(encoding="utf-8") == "y = 20\n"


def test_batch_edit_syntax_error_leaves_file_unchanged(tmp_path):
    a = tmp_path / "a.py"
    a.write_text("x = 1\n", encoding="utf-8")

    out = _run(batch_edit([
        {"path": "a.py", "old_str": "x = 1", "new_str": "x = ("},
    ], project_path=tmp_path))

    assert out.startswith("错误: 批量编辑未生效")
    assert a.read_text(encoding="utf-8") == "x = 1\n"


def test_batch_edit_protects_test_files_unless_allowed(tmp_path):
    test_file = tmp_path / "tests" / "test_a.py"
    test_file.parent.mkdir(parents=True)
    test_file.write_text("assert 1 == 1\n", encoding="utf-8")
    src = tmp_path / "a.py"
    src.write_text("x = 1\n", encoding="utf-8")

    out = _run(batch_edit([
        {"path": "tests/test_a.py", "old_str": "assert 1 == 1", "new_str": "assert 2 == 2"},
        {"path": "a.py", "old_str": "x = 1", "new_str": "x = 2"},
    ], project_path=tmp_path))

    assert "已替换 1 处" in out
    assert "测试文件" in out
    assert test_file.read_text(encoding="utf-8") == "assert 1 == 1\n"
    assert src.read_text(encoding="utf-8") == "x = 2\n"

    out2 = _run(batch_edit([
        {"path": "tests/test_a.py", "old_str": "assert 1 == 1", "new_str": "assert 2 == 2",
         "allow_test_edit": True},
    ], project_path=tmp_path))
    assert out2.startswith("已替换 1 处")
    assert test_file.read_text(encoding="utf-8") == "assert 2 == 2\n"


def test_batch_edit_accepts_json_string_and_item_aliases(tmp_path):
    a = tmp_path / "a.py"
    a.write_text("x = 1\n", encoding="utf-8")

    edits = json.dumps([{"file_path": "a.py", "search": "x = 1", "replace": "x = 3"}])
    out = _run(batch_edit(edits, project_path=tmp_path))

    assert out.startswith("已替换 1 处")
    assert a.read_text(encoding="utf-8") == "x = 3\n"


def test_batch_edit_limits_and_validation(tmp_path):
    assert _run(batch_edit([], project_path=tmp_path)).startswith("错误:")
    assert _run(batch_edit("not json", project_path=tmp_path)).startswith("错误:")
    too_many = [{"path": "a.py", "old_str": "a", "new_str": "b"}] * (MAX_BATCH_EDITS + 1)
    out = _run(batch_edit(too_many, project_path=tmp_path))
    assert out.startswith("错误:") and str(MAX_BATCH_EDITS) in out


def test_batch_edit_output_stays_compact(tmp_path):
    """多文件批量替换的返回要短，避免主循环 8000 字截断把失败项吃掉。"""
    edits = []
    for i in range(8):
        f = tmp_path / f"f{i}.js"
        f.write_text(f"const v{i} = {i};\n", encoding="utf-8")
        edits.append({"path": f"f{i}.js", "old_str": f"const v{i} = {i};",
                      "new_str": f"const v{i} = {i + 100};"})
    out = _run(batch_edit(edits, project_path=tmp_path))
    assert out.startswith("已替换 8 处")
    assert len(out) < 8000
    for i in range(8):
        assert f"const v{i} = {i + 100};" in (tmp_path / f"f{i}.js").read_text(encoding="utf-8")


def test_batch_edit_schema():
    schema = batch_edit.schema()["function"]
    assert schema["name"] == "batch_edit"
    assert "edits" in schema["parameters"]["properties"]
    assert schema["parameters"]["required"] == ["edits"]
    edit_desc = edit_file.schema()["function"]["description"]
    assert "唯一推荐" not in edit_desc, "edit_file 描述不能压过 batch_edit"
    assert "batch_edit" in edit_desc


def test_batch_edit_does_not_weaken_single_edit_rules(tmp_path):
    """单文件替换仍要求唯一匹配；批处理只是复用 edit_file 的能力。"""
    a = tmp_path / "a.py"
    a.write_text("x = 1\nx = 1\n", encoding="utf-8")
    assert "匹配到 2 处" in _run(edit_file("a.py", "x = 1", "x = 2", project_path=tmp_path))
    out = _run(batch_edit([
        {"path": "a.py", "old_str": "x = 1", "new_str": "x = 2"},
    ], project_path=tmp_path))
    assert out.startswith("错误: 批量编辑未生效")
    assert "匹配到 2 处" in out
    assert a.read_text(encoding="utf-8") == "x = 1\nx = 1\n"