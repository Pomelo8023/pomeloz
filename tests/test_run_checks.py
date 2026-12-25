"""run_checks 的解释器选择：打包后的 backend.exe 不能把自己当 python 调。"""
import asyncio
import sys

from backend.tools import checks


def test_packed_backend_prefers_project_venv(tmp_path, monkeypatch):
    exe = tmp_path / ".venv" / ("Scripts" if sys.platform == "win32" else "bin") / (
        "python.exe" if sys.platform == "win32" else "python"
    )
    exe.parent.mkdir(parents=True)
    exe.write_text("", encoding="utf-8")
    monkeypatch.setattr(checks.sys, "frozen", True, raising=False)
    monkeypatch.setattr(checks.sys, "executable", str(tmp_path / "backend.exe"))
    assert checks._which_python(tmp_path) == str(exe)


def test_packed_backend_never_returns_itself(monkeypatch):
    monkeypatch.setattr(checks.sys, "frozen", True, raising=False)
    monkeypatch.setattr(checks.sys, "executable", str("backend.exe"))
    monkeypatch.setattr(checks.shutil, "which", lambda name: None)
    chosen = checks._which_python(None)
    assert "backend.exe" not in chosen.lower()


def test_packed_backend_discovers_venv_in_parent_for_nested_project(tmp_path, monkeypatch):
    exe = tmp_path / ".venv" / ("Scripts" if sys.platform == "win32" else "bin") / (
        "python.exe" if sys.platform == "win32" else "python"
    )
    exe.parent.mkdir(parents=True)
    exe.write_text("", encoding="utf-8")
    project = tmp_path / "apps" / "demo"
    project.mkdir(parents=True)
    monkeypatch.setattr(checks.sys, "frozen", True, raising=False)
    monkeypatch.setattr(checks.sys, "executable", str(tmp_path / "backend.exe"))
    assert checks._which_python(project) == str(exe)


def test_detect_node_test_script(tmp_path, monkeypatch):
    (tmp_path / "package.json").write_text(
        '{"type": "commonjs", "scripts": {"test": "node test_game.js"}}', encoding="utf-8"
    )
    (tmp_path / "test_game.js").write_text("console.log('ok');", encoding="utf-8")
    monkeypatch.setattr(checks.shutil, "which", lambda name: "npm" if name == "npm" else None)
    jobs = checks._detect_targets(tmp_path)
    assert any(name == "Node 测试" and cmd[0] == "npm" for name, cmd, _cwd, _timeout in jobs)


def test_detect_node_test_files_without_script(tmp_path, monkeypatch):
    (tmp_path / "package.json").write_text('{"type": "commonjs"}', encoding="utf-8")
    test_file = tmp_path / "test_game.js"
    test_file.write_text("console.log('ok');", encoding="utf-8")
    monkeypatch.setattr(checks.shutil, "which", lambda name: "node" if name == "node" else None)
    jobs = checks._detect_targets(tmp_path)
    assert any(
        name == "Node 测试" and cmd[0] == "node" and "--test" in cmd and str(test_file) in cmd
        for name, cmd, _cwd, _timeout in jobs
    )


def test_run_checks_target_node_includes_node_test_script(tmp_path, monkeypatch):
    (tmp_path / "package.json").write_text(
        '{"type": "commonjs", "scripts": {"test": "node test_game.js"}}', encoding="utf-8"
    )
    (tmp_path / "test_game.js").write_text("console.log('ok');", encoding="utf-8")
    monkeypatch.setattr(checks.shutil, "which", lambda name: "npm" if name == "npm" else None)
    calls = []

    async def fake_run(cmd, cwd, timeout):
        calls.append(cmd)
        return 0, "test_game: ok"

    monkeypatch.setattr(checks, "_run", fake_run)
    out = asyncio.run(checks.run_checks(target="node", project_path=str(tmp_path)))
    assert "检查全部通过" in out and "Node 测试" in out
    assert calls and calls[0][:2] == ["npm", "test"]