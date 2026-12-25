"""编辑纪律：定点替换、整文件重写门槛、语法回滚、改动预算"""
import asyncio

import pytest

from backend.agent.discipline import EditGuard, is_forbidden, set_current_guard, syntax_check
from backend.tools import file_ops


def _run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def guard():
    g = EditGuard("t1")
    set_current_guard(g)
    yield g
    set_current_guard(None)


def test_edit_replaces_unique_match_and_returns_diff(tmp_path):
    f = tmp_path / "a.py"
    f.write_text("def f():\n    return 1\n\n\ndef g():\n    return 2\n", encoding="utf-8")
    out = _run(file_ops.edit_file("a.py", "    return 1", "    return 10", project_path=tmp_path))
    assert "已替换 1 处" in out
    assert "+    return 10" in out
    assert f.read_text(encoding="utf-8").splitlines()[1] == "    return 10"


def test_edit_refuses_ambiguous_match(tmp_path):
    f = tmp_path / "a.py"
    f.write_text("x = 1\ny = 1\n", encoding="utf-8")
    out = _run(file_ops.edit_file("a.py", "= 1", "= 2", project_path=tmp_path))
    assert "匹配到 2 处" in out
    assert f.read_text(encoding="utf-8") == "x = 1\ny = 1\n"


def test_edit_reports_missing_old_str(tmp_path):
    f = tmp_path / "a.py"
    f.write_text("x = 1\n", encoding="utf-8")
    out = _run(file_ops.edit_file("a.py", "not there", "y", project_path=tmp_path))
    assert "没找到要替换的内容" in out


def test_edit_missing_old_str_gives_quote_hint(tmp_path):
    f = tmp_path / "a.py"
    f.write_text("arr = [\n    r'powershell[^\\n]*-(e|enc)\\b',\n]\n", encoding="utf-8")
    out = _run(file_ops.edit_file(
        "a.py",
        '    r"powershell[^\\n]*-(e|enc)\\b",',
        "    r'fixed',",
        project_path=tmp_path,
    ))
    assert "没找到要替换的内容" in out
    assert "引号写反了" in out
    assert "第 2 行" in out
    assert "直接重试 edit_file" in out


def test_edit_rejects_syntax_breaking_change(tmp_path):
    f = tmp_path / "a.py"
    f.write_text("def f():\n    return 1\n", encoding="utf-8")
    out = _run(file_ops.edit_file("a.py", "    return 1", "    return (1", project_path=tmp_path))
    assert "语法就错了" in out
    assert f.read_text(encoding="utf-8") == "def f():\n    return 1\n"


def test_write_refuses_rewriting_large_existing_file(tmp_path):
    f = tmp_path / "big.py"
    f.write_text("\n".join(f"v{i} = {i}" for i in range(120)), encoding="utf-8")
    out = _run(file_ops.write_file("big.py", "print('x')\n", project_path=tmp_path))
    assert "拒绝整文件重写" in out
    assert "v0 = 0" in f.read_text(encoding="utf-8")


def test_write_allows_explicit_overwrite(tmp_path, guard):
    f = tmp_path / "big.py"
    f.write_text("\n".join(f"v{i} = {i}" for i in range(120)), encoding="utf-8")
    out = _run(file_ops.write_file("big.py", "print('x')\n", overwrite=True,
                                   reason="整体重排", project_path=tmp_path))
    assert "已写入文件" in out
    assert f.read_text(encoding="utf-8") == "print('x')\n"
    assert guard.changed_lines > 100


def test_forbidden_dirs_are_refused(tmp_path):
    (tmp_path / "node_modules").mkdir()
    out = _run(file_ops.write_file("node_modules/x.js", "x", project_path=tmp_path))
    assert "拒绝写入" in out
    assert is_forbidden(tmp_path / "node_modules" / "x.js")


def test_budget_blocks_further_edits(tmp_path, guard):
    f = tmp_path / "a.py"
    f.write_text("\n".join(f"v{i} = {i}" for i in range(300)), encoding="utf-8")
    guard.changed_lines = 300
    out = _run(file_ops.edit_file("a.py", "v1 = 1", "v1 = 2", project_path=tmp_path))
    assert "预算" in out


def test_syntax_check_catches_json_and_python():
    assert syntax_check(__import__("pathlib").Path("a.py"), "def f(:\n")[0] is False
    assert syntax_check(__import__("pathlib").Path("a.json"), '{"a":1}')[0] is True


def test_guard_verification_state(guard):
    assert not guard.needs_verify()
    guard.dirty = True
    guard.code_dirty = True
    guard.verified = False
    assert guard.needs_verify()
    guard.note_verified(True, "ok")
    assert not guard.needs_verify()


def test_doc_edit_does_not_require_checks(tmp_path):
    f = tmp_path / "a.md"
    f.write_text("# 标题\n", encoding="utf-8")
    _run(file_ops.edit_file("a.md", "# 标题", "# 新标题", project_path=tmp_path))
    from backend.agent.discipline import current_guard
    assert current_guard().dirty
    assert not current_guard().needs_verify()


def test_repeat_failures_lock_file(tmp_path, guard):
    from pathlib import Path
    p = Path(tmp_path) / "a.py"
    guard.note_verified(False, "x", path=p)
    guard.note_verified(False, "x", path=p)
    assert guard.refuse_reason(p)


def test_editing_test_file_gets_a_warning(guard):
    from pathlib import Path
    msg = guard.note_edit(Path("test_pager.py"), "a = 1\n", "a = 1\nb = 2\n", existed=True)
    assert "测试文件" in msg


def test_editing_normal_file_has_no_test_warning(guard):
    from pathlib import Path
    msg = guard.note_edit(Path("pager.py"), "a = 1\n", "a = 1\nb = 2\n", existed=True)
    assert "测试文件" not in msg


def test_added_symbols_flags_new_function_only():
    from backend.agent.discipline import added_symbols
    old = "def a():\n    return 1\n"
    new = "def a():\n    return 2\n\n\ndef b():\n    return 3\n"
    assert added_symbols(old, new) == ["b"]
    assert added_symbols(old, "def a():\n    return 9\n") == []


def test_new_symbols_tracked_on_guard(guard):
    from pathlib import Path
    guard.note_edit(Path("pager.py"), "def a():\n    return 1\n",
                    "def a():\n    return 1\n\n\ndef slice_text():\n    return 2\n", existed=True)
    assert guard.new_symbols == ["slice_text"]


def test_claim_and_feature_heuristics():
    from backend.agent.main_agent import _asks_for_feature, _claims_unasked_request
    assert _claims_unasked_request("（用户明确要求补用例）", "别新增参数")
    assert not _claims_unasked_request("用户要求加个 page_size 参数", "加个 page_size 参数吧")
    assert _asks_for_feature("加个分页参数")
    assert not _asks_for_feature("第二页数据不对，修一下")


def test_summary_data_structured_for_status_card(guard, tmp_path):
    assert guard.summary_data() == {
        "changed": False, "total_edits": 0, "changed_lines": 0, "files": [], "blocked": []
    }
    f = tmp_path / "a.py"
    guard.note_edit(f, "x = 1\n", "x = 1\ny = 2\n", existed=True)
    data = guard.summary_data()
    assert data["changed"] is True
    assert data["total_edits"] == 1
    assert data["changed_lines"] == 1
    assert data["files"] == [{"path": str(f), "added": 1, "removed": 0, "existed": True}]
    assert data["blocked"] == []
