"""代码索引与目录浏览：JS/TS/Vue 符号、写后缓存失效、大目录截断提示。"""
import asyncio

from backend.tools import code_index
from backend.tools.code_index import clear_cache, find_symbol, index_project
from backend.tools.file_ops import edit_file, list_dir, write_file


def test_index_js_ts_and_vue_symbols(tmp_path):
    clear_cache()
    (tmp_path / "game.js").write_text(
        "export function createGame(doc) {\n  return doc;\n}\n"
        "export const resetAll = () => {\n};\n"
        "const loadData = async function () {};\n"
        "export class Store {\n}\n",
        encoding="utf-8",
    )
    (tmp_path / "App.vue").write_text(
        "<template><div /></template>\n<script setup>\n"
        "const submitForm = async () => {};\n"
        "function onSubmit() {}\n</script>\n",
        encoding="utf-8",
    )
    index = index_project(tmp_path)
    assert "game.js" in index and "App.vue" in index
    assert find_symbol("createGame", tmp_path)[0]["file"].endswith("game.js")
    assert any(r["name"] == "resetAll" for r in find_symbol("resetAll", tmp_path))
    assert any(r["name"] == "Store" and r["type"] == "class" for r in find_symbol("Store", tmp_path))
    assert any(r["name"] == "submitForm" for r in find_symbol("submitForm", tmp_path))
    assert any(r["name"] == "loadData" for r in find_symbol("loadData", tmp_path))


def test_write_and_edit_invalidate_symbol_cache(tmp_path):
    clear_cache()
    mod = tmp_path / "mod.py"
    mod.write_text("def old_name():\n    pass\n", encoding="utf-8")
    assert find_symbol("old_name", tmp_path), "写入缓存后应能搜到旧符号"

    asyncio.run(write_file(
        path=str(mod), content="def new_name():\n    pass\n", overwrite=True,
        reason="替换符号测试", project_path=tmp_path,
    ))
    assert find_symbol("new_name", tmp_path), "write_file 后索引必须刷新"
    assert not find_symbol("old_name", tmp_path), "旧符号不应残留在缓存里"

    asyncio.run(edit_file(
        path=str(mod), old_str="def new_name():", new_str="def edited_name():",
        project_path=tmp_path,
    ))
    assert find_symbol("edited_name", tmp_path), "edit_file 后索引必须刷新"


def test_list_dir_reports_truncation(tmp_path):
    for i in range(105):
        (tmp_path / f"f{i:03d}.txt").write_text("x", encoding="utf-8")
    out = asyncio.run(list_dir(project_path=tmp_path))
    assert "105" not in out.splitlines()[0]
    assert "还有 5 项未显示" in out