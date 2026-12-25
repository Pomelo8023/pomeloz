"""P1 回归：read_file 一次读多个文件 + APK 验收自动按小游戏标准跑冒烟。"""
import asyncio
import io
import zipfile

from backend.agent.tool_executor import ToolExecutor, _normalize_args
from backend.tools.file_ops import read_file
from backend.tools.web_smoke import looks_like_game


# --------------------------------------------------------------------------- read_file 多文件
def test_read_file_multiple_paths_in_one_call(tmp_path):
    (tmp_path / "a.txt").write_text("AAA-line1\nAAA-line2", encoding="utf-8")
    (tmp_path / "b.txt").write_text("BBB-only", encoding="utf-8")
    out = asyncio.run(read_file(paths=["a.txt", "b.txt"], project_path=tmp_path))
    assert "AAA-line1" in out and "BBB-only" in out
    # 两份报告都带各自的「文件:」头
    assert out.count("文件: ") == 2
    assert "a.txt" in out and "b.txt" in out


def test_read_file_multiple_paths_string_and_missing(tmp_path):
    (tmp_path / "a.txt").write_text("hello-a", encoding="utf-8")
    (tmp_path / "b.txt").write_text("hello-b", encoding="utf-8")
    out = asyncio.run(read_file(paths="a.txt, b.txt", project_path=tmp_path))
    assert "hello-a" in out and "hello-b" in out

    missing = asyncio.run(read_file(paths=["a.txt", "nope.txt"], project_path=tmp_path))
    assert "hello-a" in missing and "文件不存在" in missing

    none_out = asyncio.run(read_file(project_path=tmp_path))
    assert "缺少 path 或 paths" in none_out


def test_read_file_paths_cap_and_single_path_unchanged(tmp_path):
    for i in range(8):
        (tmp_path / f"f{i}.txt").write_text(f"content-{i}", encoding="utf-8")
    out = asyncio.run(read_file(paths=[f"f{i}.txt" for i in range(8)], project_path=tmp_path))
    assert "content-0" in out and "content-5" in out
    assert "content-6" not in out and "最多读 6 个" in out

    single = asyncio.run(read_file(path="f0.txt", project_path=tmp_path))
    assert "content-0" in single and single.startswith("文件: ")


def test_read_file_multi_paths_goes_through_executor_and_aliases(tmp_path):
    (tmp_path / "a.txt").write_text("exec-A", encoding="utf-8")
    (tmp_path / "b.txt").write_text("exec-B", encoding="utf-8")
    ex = ToolExecutor({"read_file": read_file}, project_path=tmp_path)
    out = asyncio.run(ex.execute({"name": "read_file", "args": {"paths": ["a.txt", "b.txt"]}, "call_id": "c1"}))
    assert out.ok and "exec-A" in out.result and "exec-B" in out.result

    out2 = asyncio.run(ex.execute({"name": "read_file", "args": {"files": ["a.txt", "b.txt"]}, "call_id": "c2"}))
    assert out2.ok and "exec-A" in out2.result and "exec-B" in out2.result

    assert _normalize_args("read_file", {"files": ["x"]}) == {"paths": ["x"]}
    assert _normalize_args("read_file", {"file_paths": ["y"]}) == {"paths": ["y"]}
    # schema 里声明了 paths，Executor 不会把它当未知参数丢掉
    props = read_file.schema()["function"]["parameters"]["properties"]
    assert "paths" in props


# --------------------------------------------------------------------------- 小游戏自动识别
def test_looks_like_game_detection():
    assert looks_like_game("<html><canvas id='c'></canvas><script>draw()</script></html>") is True
    assert looks_like_game("<html>飞机大战 敌机 子弹</html>") is True
    assert looks_like_game("<html><body><h1>记账本</h1><button>保存</button><table></table></body></html>") is False


def test_verify_apk_auto_uses_game_standard_without_expect_game_flag(tmp_path, monkeypatch):
    import backend.agent.task_verification as tv

    html = "<html><body><canvas id='c'></canvas><script>ctx.fillRect(0,0,1,1)</script></body></html>"
    (tmp_path / "game.html").write_text(html, encoding="utf-8")
    apk = tmp_path / "Game.apk"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("AndroidManifest.xml", b"manifest")
        zf.writestr("classes.dex", b"dex")
        zf.writestr("assets/game.html", html)
    apk.write_bytes(buf.getvalue() + b"pad" * 2000)

    seen = {}

    async def fake_cmd(*a, **k):
        return 0, "Signer #1 certificate SHA-256 digest: abcd"
    monkeypatch.setattr(tv, "_apksigner_cmd", lambda: ["apksigner"])
    monkeypatch.setattr(tv, "_run_cmd", fake_cmd)

    async def fake_smoke(page, root, **k):
        seen["expect_game"] = k.get("expect_game")
        seen["text"] = "网页冒烟检查通过：ok"
        return True, "网页冒烟检查通过：ok"

    monkeypatch.setattr("backend.tools.web_smoke.run_html_browser_smoke", fake_smoke)
    out = asyncio.run(tv.verify_apk(str(apk), str(tmp_path)))
    # 没有 canvas 英文关键词、也没传 expect_game，仍自动按小游戏标准跑
    assert seen["expect_game"] is True
    assert "按小游戏标准做玩法活性检查" in out
    assert "浏览器实测通过" in out