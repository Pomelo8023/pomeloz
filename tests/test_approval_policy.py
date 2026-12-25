"""审批策略矩阵：三档安全等级 × 工具类型，直接测 _approve_tool 的判定。

这层是整个产品唯一的"刹车"，所以用表驱动把预期钉死：
- 只读永远不打扰（关掉 auto_approve_read_only 例外）
- 项目内写文件 / 普通命令，看开关
- 项目外路径、破坏性命令：始终询问 / 按需确认档都要问
- 全部允许档（relaxed）：用户明确选择后一律放行，不再逐次确认
- 没有确认通道时 fail-closed（「全部允许」除外，它本来就不再走确认）
"""
import types

import pytest

from backend.agent.main_agent import MainAgent, TaskState
from backend.config.settings import settings

KEYS = ("safety_level", "auto_approve_read_only",
        "auto_approve_file_ops", "auto_approve_shell")


@pytest.fixture
def make_agent(tmp_path):
    """造一个不连模型的 agent，confirm_callback 记录被问了什么。"""
    created = []

    def _make(level: str, read: bool, file_ops: bool, shell: bool,
              callback: str = "allow"):
        for k, v in zip(KEYS, (level, read, file_ops, shell)):
            setattr(settings, k, v)
        asked = []

        async def _confirm(tool_name, tool_args, description):
            asked.append({"tool": tool_name, "desc": description})
            return callback == "allow"

        agent = MainAgent(harness_name="universal", project_path=tmp_path,
                          confirm_callback=_confirm)
        agent.task = TaskState(id="t-test", title="t", status="running",
                              progress=0, current_step="")
        agent.asked = asked
        created.append(agent)
        return agent

    before = {k: getattr(settings, k) for k in KEYS}
    yield _make
    for k, v in before.items():
        setattr(settings, k, v)


def approved(agent, tool, args):
    import asyncio
    ok, reason = asyncio.run(agent._approve_tool(tool, args))
    return ok, reason, len(agent.asked)


class TestReadOnly:
    def test_read_never_asks_in_any_level(self, make_agent, tmp_path):
        for level in ("strict", "normal", "relaxed"):
            a = make_agent(level, True, False, False)
            ok, _, asked = approved(a, "read_file", {"path": str(tmp_path / "a.py")})
            assert ok is True and asked == 0, level

    def test_read_asks_when_switch_off(self, make_agent, tmp_path):
        a = make_agent("normal", False, False, False)
        ok, _, asked = approved(a, "read_file", {"path": str(tmp_path / "a.py")})
        assert ok is True and asked == 1


class TestFileWrites:
    def test_inside_project_follows_switch(self, make_agent, tmp_path):
        a = make_agent("normal", True, False, False)
        ok, _, asked = approved(a, "write_file", {"path": str(tmp_path / "a.py")})
        assert asked == 1, "关着开关却没问"
        assert ok is True  # 问了，用户点了允许

        b = make_agent("normal", True, True, False)
        ok, _, asked = approved(b, "write_file", {"path": str(tmp_path / "a.py")})
        assert ok is True and asked == 0  # 开着 → 直接过

    def test_strict_ignores_auto_approve_file_ops(self, make_agent, tmp_path):
        a = make_agent("strict", True, True, True, callback="deny")
        ok, _, asked = approved(a, "write_file", {"path": str(tmp_path / "a.py")})
        assert asked == 1, "严格档被 auto_approve_file_ops 绕过了"
        assert ok is False

    def test_outside_project_always_asks(self, make_agent, tmp_path):
        a = make_agent("normal", True, True, True, callback="deny")
        ok, _, asked = approved(a, "write_file", {"path": str(tmp_path.parent / "evil.py")})
        assert asked == 1 and ok is False
        assert "项目外" in a.asked[0]["desc"]

    def test_unrestricted_allows_outside_project_without_asking(self, make_agent, tmp_path):
        a = make_agent("relaxed", True, True, True, callback="deny")
        ok, _, asked = approved(a, "write_file", {"path": str(tmp_path.parent / "other.py")})
        assert ok is True and asked == 0


class TestBatchEdit:
    def test_inside_project_follows_switch(self, make_agent, tmp_path):
        edits = [{"path": str(tmp_path / "a.py"), "old_str": "x", "new_str": "y"}]
        a = make_agent("normal", True, False, False)
        ok, _, asked = approved(a, "batch_edit", {"edits": edits})
        assert asked == 1 and ok is True

        b = make_agent("normal", True, True, False)
        ok, _, asked = approved(b, "batch_edit", {"edits": edits})
        assert ok is True and asked == 0

    def test_any_outside_item_always_asks(self, make_agent, tmp_path):
        edits = [
            {"path": str(tmp_path / "a.py"), "old_str": "x", "new_str": "y"},
            {"path": str(tmp_path.parent / "evil.py"), "old_str": "x", "new_str": "y"},
        ]
        a = make_agent("normal", True, True, True, callback="deny")
        ok, _, asked = approved(a, "batch_edit", {"edits": edits})
        assert asked == 1 and ok is False
        assert "项目外" in a.asked[0]["desc"]

    def test_no_callback_denies_batch(self, make_agent, tmp_path):
        a = make_agent("normal", True, False, False)
        a.confirm_callback = None
        edits = [{"path": str(tmp_path / "a.py"), "old_str": "x", "new_str": "y"}]
        ok, reason, _ = approved(a, "batch_edit", {"edits": edits})
        assert ok is False and "拒绝" in reason


class TestShell:
    def test_plain_command_follows_switch(self, make_agent, tmp_path):
        a = make_agent("relaxed", True, True, True)
        ok, _, asked = approved(a, "run_shell", {"command": "echo hi"})
        assert ok is True and asked == 0

        b = make_agent("normal", True, True, False)
        ok, _, asked = approved(b, "run_shell", {"command": "echo hi"})
        assert ok is True and asked == 1

    @pytest.mark.parametrize("level", ["strict", "normal"])
    def test_destructive_command_always_asks(self, make_agent, tmp_path, level):
        """始终询问 / 按需确认档开着 auto_approve_shell，也不能把破坏性命令自动跑掉。"""
        a = make_agent(level, True, True, True, callback="deny")
        ok, _, asked = approved(a, "run_shell", {"command": "rm -rf build"})
        assert asked == 1, f"{level} 档没问就放了破坏性命令"
        assert ok is False

    def test_unrestricted_allows_destructive_command_without_asking(self, make_agent, tmp_path):
        a = make_agent("relaxed", True, True, True, callback="deny")
        ok, _, asked = approved(a, "run_shell", {"command": "rm -rf build"})
        assert ok is True and asked == 0

    def test_outside_path_always_asks(self, make_agent, tmp_path):
        a = make_agent("normal", True, True, True)
        ok, _, asked = approved(a, "run_shell", {"command": "type C:\\Windows\\win.ini"})
        assert asked == 1


class TestSandbox:
    def test_code_touching_side_effects_asks(self, make_agent, tmp_path):
        a = make_agent("normal", True, True, True, callback="deny")
        code = "write_file(path='a.py', content='x')\nresult = read_file(path='b.py')"
        ok, _, asked = approved(a, "code_execution", {"code": code})
        assert asked == 1 and ok is False
        assert "write_file" in a.asked[0]["desc"]

    def test_code_touching_batch_edit_asks(self, make_agent, tmp_path):
        a = make_agent("normal", True, True, True, callback="deny")
        code = "batch_edit(edits=[{'path': 'a.py', 'old_str': 'x', 'new_str': 'y'}])"
        ok, _, asked = approved(a, "code_execution", {"code": code})
        assert asked == 1 and ok is False
        assert "batch_edit" in a.asked[0]["desc"]

    def test_unrestricted_allows_sandbox_without_asking(self, make_agent, tmp_path):
        a = make_agent("relaxed", True, True, True, callback="deny")
        code = "write_file(path='a.py', content='x')\nresult = read_file(path='b.py')"
        ok, _, asked = approved(a, "code_execution", {"code": code})
        assert ok is True and asked == 0

    def test_custom_tool_asks_normally_but_unrestricted_allows(self, make_agent, tmp_path):
        normal = make_agent("normal", True, True, True, callback="deny")
        normal._custom_tool_names = {"my_tool"}
        ok, _, asked = approved(normal, "my_tool", {"args": "hi"})
        assert asked == 1 and ok is False

        relaxed = make_agent("relaxed", True, True, True, callback="deny")
        relaxed._custom_tool_names = {"my_tool"}
        ok, _, asked = approved(relaxed, "my_tool", {"args": "hi"})
        assert ok is True and asked == 0

    def test_readonly_code_needs_no_confirm(self, make_agent, tmp_path):
        a = make_agent("relaxed", True, True, True)
        ok, _, asked = approved(a, "code_execution", {"code": "x = read_file(path='b.py')"})
        assert ok is True and asked == 0


class TestHardFloor:
    """极端危险命令：即使「全部允许」也要最后确认。"""

    @pytest.mark.parametrize("cmd", [
        "format C:",
        "mkfs.ext4 /dev/sda1",
        "diskpart",
        "Remove-Item -Recurse -Force C:\\",
        "Remove-Item -Recurse -Force C:\\*",
        "Remove-Item -Recurse -Force C:\\Windows",
        "Remove-Item -Recurse -Force C:\\Users",
        "Remove-Item -Recurse -Force C:\\Windows\\System32",
        "rd /s /q C:\\",
        "del /f /s /q C:\\*",
        "rm -rf /",
        "rm -rf ~",
        "shutdown /s /t 0",
        "Stop-Computer -Force",
        "Restart-Computer",
    ])
    def test_catastrophic_commands_detected(self, cmd):
        from backend.tools.shell import is_catastrophic_command
        assert is_catastrophic_command(cmd) is True, cmd

    @pytest.mark.parametrize("cmd", [
        "echo hi",
        "python -m pytest tests -q",
        "git status",
        "rm -rf build",
        "Remove-Item -Recurse -Force C:\\Users\\Pomelo\\Downloads\\proj\\dist",
        "Remove-Item .\\temp.txt",
        "npm run build",
        "format {}",
        "echo shutdown is a word in a message",
    ])
    def test_normal_commands_not_flagged(self, cmd):
        from backend.tools.shell import is_catastrophic_command
        assert is_catastrophic_command(cmd) is False, cmd

    def test_relaxed_still_asks_for_catastrophic_command(self, make_agent, tmp_path):
        a = make_agent("relaxed", True, True, True, callback="deny")
        ok, _, asked = approved(a, "run_shell", {"command": "Remove-Item -Recurse -Force C:\\"})
        assert asked == 1, "全部允许档把极端危险命令自动放行了"
        assert ok is False
        assert "极端危险" in a.asked[0]["desc"]

    def test_relaxed_still_asks_for_catastrophic_code(self, make_agent, tmp_path):
        a = make_agent("relaxed", True, True, True, callback="deny")
        ok, _, asked = approved(a, "code_execution", {"code": "run_shell(command='format C:')"})
        assert asked == 1 and ok is False
        assert "极端危险" in a.asked[0]["desc"]

    def test_relaxed_no_callback_denies_catastrophic(self, make_agent, tmp_path):
        a = make_agent("relaxed", True, True, True)
        a.confirm_callback = None
        ok, reason, _ = approved(a, "run_shell", {"command": "shutdown /s /t 0"})
        assert ok is False and "极端危险" in reason


class TestFailClosed:
    def test_no_callback_denies_writes(self, make_agent, tmp_path):
        a = make_agent("normal", True, False, False)
        a.confirm_callback = None
        ok, reason, _ = approved(a, "write_file", {"path": str(tmp_path / "a.py")})
        assert ok is False and "拒绝" in reason

    def test_no_callback_denies_shell(self, make_agent, tmp_path):
        a = make_agent("normal", True, True, False)
        a.confirm_callback = None
        ok, reason, _ = approved(a, "run_shell", {"command": "echo hi"})
        assert ok is False and "拒绝" in reason
