"""Windows 上 run_shell 的输出必须是可读 UTF-8（不能被 PowerShell 按 GBK 转成乱码）。"""
import asyncio
import os
import sys

import pytest

from backend.tools.shell import run_shell, smart_decode, _project_shell_env


def test_smart_decode_keeps_utf8_checkmark_and_chinese():
    text = "✓ 中文测试 [39m"
    assert smart_decode(text.encode("utf-8")) == text


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell 输出编码回归")
def test_windows_run_shell_output_is_not_mojibake():
    out = asyncio.run(
        run_shell("node -e \"console.log('✓ 中文测试')\"", timeout=20, project_path=None)
    )
    assert "✓" in out
    assert "中文测试" in out
    assert "鉁" not in out
    assert "\ufffd" not in out


def test_project_shell_env_prefers_nested_parent_venv(tmp_path):
    bindir = tmp_path / ".venv" / ("Scripts" if sys.platform == "win32" else "bin")
    bindir.mkdir(parents=True)
    (bindir / ("python.exe" if sys.platform == "win32" else "python")).write_text("", encoding="utf-8")
    project = tmp_path / "apps" / "demo"
    project.mkdir(parents=True)
    env = _project_shell_env(project)
    assert env["PATH"].split(os.pathsep)[0] == str(bindir)
    assert env["VIRTUAL_ENV"] == str(bindir.parent)