"""
代码执行沙箱安全检查单元测试
测试危险代码拦截、沙箱隔离
"""
import sys
from pathlib import Path

# 确保项目根目录在 path 中
sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest
from backend.tools.code_execution import (
    ToolSandbox,
    FORBIDDEN_IMPORTS,
    FORBIDDEN_BUILTINS,
    MAX_EXECUTION_TIME,
    MAX_OUTPUT_LENGTH,
    MAX_CODE_LENGTH,
)


class TestCodeSafetyCheck:
    """测试代码安全检查"""

    def test_forbidden_os_import(self):
        """测试拦截 os 模块导入"""
        sandbox = ToolSandbox()
        safe, reason = sandbox._check_code_safety("import os")
        assert not safe
        assert "os" in reason

    def test_forbidden_subprocess_import(self):
        """测试拦截 subprocess 模块导入"""
        sandbox = ToolSandbox()
        safe, reason = sandbox._check_code_safety("import subprocess")
        assert not safe

    def test_forbidden_socket_import(self):
        """测试拦截 socket 模块导入"""
        sandbox = ToolSandbox()
        safe, reason = sandbox._check_code_safety("import socket")
        assert not safe

    def test_forbidden_from_import(self):
        """测试拦截 from os import path"""
        sandbox = ToolSandbox()
        safe, reason = sandbox._check_code_safety("from os import path")
        assert not safe

    def test_forbidden_eval(self):
        """测试拦截 eval 函数"""
        sandbox = ToolSandbox()
        safe, reason = sandbox._check_code_safety("eval('1+1')")
        assert not safe
        assert "eval" in reason

    def test_forbidden_exec(self):
        """测试拦截 exec 函数"""
        sandbox = ToolSandbox()
        safe, reason = sandbox._check_code_safety("exec('print(1)')")
        assert not safe

    def test_forbidden_open(self):
        """测试拦截 open 函数"""
        sandbox = ToolSandbox()
        safe, reason = sandbox._check_code_safety("open('file.txt')")
        assert not safe

    def test_forbidden_dunder_access(self):
        """测试拦截双下划线属性访问"""
        sandbox = ToolSandbox()
        safe, reason = sandbox._check_code_safety("x.__class__")
        assert not safe

    def test_safe_code(self):
        """测试安全代码通过检查"""
        sandbox = ToolSandbox()
        safe, reason = sandbox._check_code_safety("x = 1 + 2\nprint(x)")
        assert safe

    def test_safe_re_import(self):
        """测试安全的 re 模块导入（在允许列表中）"""
        sandbox = ToolSandbox()
        # 注意：re 在 allowed_modules 中，但 _check_code_safety 只检查 FORBIDDEN_IMPORTS
        # re 不在 FORBIDDEN_IMPORTS 中，所以应该通过
        safe, reason = sandbox._check_code_safety("import re")
        assert safe

    def test_safe_math_import(self):
        """测试安全的 math 模块导入"""
        sandbox = ToolSandbox()
        safe, reason = sandbox._check_code_safety("import math")
        assert safe

    def test_code_too_long(self):
        """测试代码过长检查"""
        # 这个测试在 code_execution 函数中，不在 _check_code_safety 中
        pass


class TestSandboxGlobals:
    """测试沙箱全局命名空间"""

    def test_safe_builtins_not_empty(self):
        """测试安全内置函数不为空"""
        sandbox = ToolSandbox()
        globals_dict = sandbox._build_globals()
        assert "__builtins__" in globals_dict
        assert len(globals_dict["__builtins__"]) > 0

    def test_forbidden_builtins_not_in_globals(self):
        """测试禁止的内置函数不在沙箱中"""
        sandbox = ToolSandbox()
        globals_dict = sandbox._build_globals()
        builtins = globals_dict["__builtins__"]
        for forbidden in ["eval", "exec", "open", "input", "__import__"]:
            assert forbidden not in builtins, f"{forbidden} 不应该在沙箱中"

    def test_safe_builtins_in_globals(self):
        """测试安全的内置函数在沙箱中"""
        sandbox = ToolSandbox()
        globals_dict = sandbox._build_globals()
        builtins = globals_dict["__builtins__"]
        for safe in ["print", "len", "range", "str", "int", "list", "dict"]:
            assert safe in builtins, f"{safe} 应该在沙箱中"

    def test_allowed_modules_in_globals(self):
        """测试允许的模块在沙箱中"""
        sandbox = ToolSandbox()
        globals_dict = sandbox._build_globals()
        for module in ["re", "json", "math", "string"]:
            assert module in globals_dict, f"{module} 应该在沙箱中"

    def test_tools_in_globals(self):
        """测试工具函数在沙箱中"""
        sandbox = ToolSandbox()
        globals_dict = sandbox._build_globals()
        for tool in ["read_file", "list_dir", "search_files", "run_shell"]:
            assert tool in globals_dict, f"{tool} 应该在沙箱中"

    def test_tool_results_in_globals(self):
        """测试 tool_results 在沙箱中"""
        sandbox = ToolSandbox()
        globals_dict = sandbox._build_globals()
        assert "tool_results" in globals_dict


class TestConstants:
    """测试常量配置"""

    def test_max_execution_time_positive(self):
        assert MAX_EXECUTION_TIME > 0

    def test_max_output_length_positive(self):
        assert MAX_OUTPUT_LENGTH > 0

    def test_max_code_length_positive(self):
        assert MAX_CODE_LENGTH > 0

    def test_forbidden_imports_not_empty(self):
        assert len(FORBIDDEN_IMPORTS) > 0

    def test_forbidden_builtins_not_empty(self):
        assert len(FORBIDDEN_BUILTINS) > 0

    def test_critical_modules_forbidden(self):
        """测试关键危险模块在禁止列表中"""
        critical = ["os", "subprocess", "socket", "sys", "shutil"]
        for module in critical:
            assert module in FORBIDDEN_IMPORTS, f"{module} 应该被禁止"

    def test_critical_builtins_forbidden(self):
        """测试关键危险函数在禁止列表中"""
        critical = ["eval", "exec", "open", "input", "__import__"]
        for func in critical:
            assert func in FORBIDDEN_BUILTINS, f"{func} 应该被禁止"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
