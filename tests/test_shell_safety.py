"""
Shell 工具安全检查单元测试
测试危险命令拦截、只读命令识别、确认机制
"""
import sys
from pathlib import Path

# 确保项目根目录在 path 中
sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest
from backend.tools.shell import (
    _check_command_safety,
    _has_unquoted_bash_chain,
    _has_write_redirect,
    _is_readonly,
    needs_confirmation,
    FORBIDDEN_PATTERNS,
    CONFIRM_REQUIRED_PATTERNS,
    READONLY_COMMANDS,
)


def test_bash_chain_detection_ignores_quoted_logic_or():
    assert _has_unquoted_bash_chain("a || b")
    assert _has_unquoted_bash_chain("pytest && echo ok")
    assert not _has_unquoted_bash_chain("node -e \"a || b\"")
    assert not _has_unquoted_bash_chain("node -e 'x && y'")
    assert _has_unquoted_bash_chain("node debug4.js 2>&1 || node -e \"a || b\"") is True


class TestCommandSafety:
    """测试命令安全检查"""

    def test_dangerous_rm_rf_root(self):
        """测试拦截 rm -rf /"""
        safe, reason = _check_command_safety("rm -rf /")
        assert not safe
        assert "rm" in reason.lower() or "危险" in reason

    def test_dangerous_rm_rf_home(self):
        """测试拦截 rm -rf ~"""
        safe, reason = _check_command_safety("rm -rf ~")
        assert not safe

    def test_dangerous_format(self):
        """测试拦截格式化命令"""
        safe, reason = _check_command_safety("format c:")
        assert not safe

    def test_dangerous_shutdown(self):
        """测试拦截关机命令"""
        safe, reason = _check_command_safety("shutdown -s")
        assert not safe

    def test_dangerous_reboot(self):
        """测试拦截重启命令"""
        safe, reason = _check_command_safety("reboot")
        assert not safe

    def test_safe_ls(self):
        """测试安全命令 ls"""
        safe, reason = _check_command_safety("ls -la")
        assert safe

    def test_safe_cat(self):
        """测试安全命令 cat"""
        safe, reason = _check_command_safety("cat file.txt")
        assert safe

    def test_safe_grep(self):
        """测试安全命令 grep"""
        safe, reason = _check_command_safety("grep -rn 'test' .")
        assert safe

    def test_safe_pwd(self):
        """测试安全命令 pwd"""
        safe, reason = _check_command_safety("pwd")
        assert safe

    def test_powershell_encoded_command_still_blocked(self):
        """powershell 自己的编码命令开关必须继续拦截"""
        for cmd in (
            "powershell -enc SQBFAFgA",
            "powershell.exe -NoProfile -ExecutionPolicy Bypass -EncodedCommand SQBFAFgA",
            "pwsh -e SQBFAFgA",
        ):
            safe, _ = _check_command_safety(cmd)
            assert not safe, cmd

    def test_node_dash_e_inside_powershell_command_not_blocked(self):
        """powershell -Command 里嵌套 node -e 不是编码命令，不能误杀"""
        safe, reason = _check_command_safety(
            "powershell -Command \"node -e \\\"console.log('ok')\\\"\""
        )
        assert safe, reason


class TestReadonlyDetection:
    """测试只读命令识别"""

    def test_ls_is_readonly(self):
        assert _is_readonly("ls -la")

    def test_cat_is_readonly(self):
        assert _is_readonly("cat file.txt")

    def test_grep_is_readonly(self):
        assert _is_readonly("grep pattern file")

    def test_find_is_readonly(self):
        assert _is_readonly("find . -name '*.py'")

    def test_wc_is_readonly(self):
        assert _is_readonly("wc -l file.txt")

    def test_git_status_is_readonly(self):
        assert _is_readonly("git status")

    def test_git_log_is_readonly(self):
        assert _is_readonly("git log")

    def test_git_diff_is_readonly(self):
        assert _is_readonly("git diff")

    def test_rm_is_not_readonly(self):
        assert not _is_readonly("rm file.txt")

    def test_mv_is_not_readonly(self):
        assert not _is_readonly("mv a.txt b.txt")

    def test_pip_install_is_not_readonly(self):
        assert not _is_readonly("pip install requests")


class TestConfirmationRequired:
    """测试确认机制"""

    def test_rm_needs_confirmation(self):
        assert needs_confirmation("rm file.txt")

    def test_mv_needs_confirmation(self):
        assert needs_confirmation("mv a.txt b.txt")

    def test_pip_install_needs_confirmation(self):
        assert needs_confirmation("pip install requests")

    def test_npm_install_needs_confirmation(self):
        assert needs_confirmation("npm install")

    def test_git_push_needs_confirmation(self):
        assert needs_confirmation("git push origin main")

    def test_ls_no_confirmation(self):
        assert not needs_confirmation("ls -la")

    def test_cat_no_confirmation(self):
        assert not needs_confirmation("cat file.txt")

    def test_grep_no_confirmation(self):
        assert not needs_confirmation("grep pattern file")

    def test_git_status_no_confirmation(self):
        assert not needs_confirmation("git status")

    def test_echo_no_confirmation(self):
        assert not needs_confirmation("echo hello")


class TestPatterns:
    """测试正则表达式模式"""

    def test_forbidden_patterns_not_empty(self):
        assert len(FORBIDDEN_PATTERNS) > 0

    def test_confirm_patterns_not_empty(self):
        assert len(CONFIRM_REQUIRED_PATTERNS) > 0

    def test_readonly_commands_not_empty(self):
        assert len(READONLY_COMMANDS) > 0

    def test_all_patterns_are_valid_regex(self):
        """测试所有正则表达式都是有效的"""
        import re
        for pattern in FORBIDDEN_PATTERNS:
            try:
                re.compile(pattern)
            except re.error:
                pytest.fail(f"无效的正则表达式: {pattern}")

        for pattern in CONFIRM_REQUIRED_PATTERNS:
            try:
                re.compile(pattern)
            except re.error:
                pytest.fail(f"无效的正则表达式: {pattern}")


class TestNestedSubstitution:
    """命令替换必须被看穿：以前引号里带空格的 $(...) 会完全漏检"""

    def test_substitution_in_quotes_requires_confirmation(self):
        assert needs_confirmation('echo "$(rm -rf build)"')

    def test_substitution_unquoted_requires_confirmation(self):
        assert needs_confirmation("echo $(rm -rf build)")

    def test_backtick_substitution_requires_confirmation(self):
        assert needs_confirmation("echo `rm -rf build`")

    def test_nested_substitution_requires_confirmation(self):
        assert needs_confirmation('echo "$(sh -c \\"rm -rf build\\")"')


class TestRedirectDetection:
    """2>&1 不是写文件，不该每次都弹确认；真重定向必须拦"""

    def test_fd_duplication_is_not_redirect(self):
        assert not _has_write_redirect("npm test 2>&1")
        assert not _has_write_redirect("go build >&2")

    def test_real_redirect_detected(self):
        assert _has_write_redirect("echo hi > out.txt")
        assert _has_write_redirect("cmd >> log.txt")

    def test_quoted_gt_is_not_redirect(self):
        assert not _has_write_redirect('grep "a>b" file.txt')

    def test_fd_dup_command_needs_no_confirmation(self):
        assert not needs_confirmation("npm test 2>&1")

    def test_redirect_command_needs_confirmation(self):
        assert needs_confirmation("echo hi > out.txt")


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
