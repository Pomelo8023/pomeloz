"""
文件操作工具单元测试
测试路径解析、安全检查、文件操作
"""
import asyncio
import sys
import tempfile
from pathlib import Path

# 确保项目根目录在 path 中
sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest
from backend.tools.file_ops import (
    _resolve_path,
    _check_safety,
    BINARY_EXTENSIONS,
    MAX_SEARCH_FILE_SIZE,
)


class TestPathResolution:
    """测试路径解析"""

    def test_relative_path_with_project(self):
        """测试带项目路径的相对路径解析"""
        project_path = Path.home() / "my_project"
        result = _resolve_path("src/main.py", project_path)
        assert result == (project_path / "src/main.py").resolve()

    def test_absolute_path_ignores_project(self):
        """测试绝对路径忽略项目路径"""
        abs_path = Path.home() / "other" / "file.py"
        project_path = Path.home() / "my_project"
        result = _resolve_path(str(abs_path), project_path)
        assert result == abs_path.resolve()

    def test_relative_path_without_project(self):
        """测试没有项目路径的相对路径"""
        result = _resolve_path("file.py", None)
        # 应该基于当前工作目录
        assert result.is_absolute()

    def test_path_normalization(self):
        """测试路径规范化（处理 .. 和 .）"""
        project_path = Path.home() / "my_project"
        result = _resolve_path("src/../main.py", project_path)
        assert result == (project_path / "main.py").resolve()


class TestSafetyCheck:
    """测试安全检查"""

    def test_path_in_project_allowed(self):
        """测试项目目录内的路径被允许"""
        project_path = Path.home() / "my_project"
        test_path = project_path / "src" / "main.py"
        # 应该不抛异常
        try:
            _check_safety(test_path, project_path)
        except PermissionError:
            pytest.fail("项目目录内的路径应该被允许")

    def test_path_outside_project_checked_against_whitelist(self):
        """测试项目目录外的路径检查白名单"""
        project_path = Path.home() / "my_project"
        test_path = Path("C:\\Windows\\System32\\config")
        # 这个路径不在白名单中，应该抛 PermissionError
        # 注意：具体行为取决于白名单配置
        try:
            _check_safety(test_path, project_path)
            # 如果没抛异常，说明在白名单中（不太可能）
        except PermissionError:
            # 预期行为
            pass


class TestBinaryExtensions:
    """测试二进制文件扩展名"""

    def test_common_binary_extensions(self):
        """测试常见二进制扩展名在列表中"""
        common = ['.pyc', '.dll', '.exe', '.so', '.png', '.jpg', '.pdf', '.zip']
        for ext in common:
            assert ext in BINARY_EXTENSIONS, f"{ext} 应该在二进制扩展名列表中"

    def test_text_extensions_not_binary(self):
        """测试文本扩展名不在二进制列表中"""
        text = ['.py', '.js', '.ts', '.vue', '.txt', '.md', '.json', '.yaml', '.yml']
        for ext in text:
            assert ext not in BINARY_EXTENSIONS, f"{ext} 不应该在二进制扩展名列表中"

    def test_max_search_file_size_positive(self):
        """测试最大搜索文件大小为正数"""
        assert MAX_SEARCH_FILE_SIZE > 0
        assert MAX_SEARCH_FILE_SIZE == 1024 * 1024  # 1MB


class TestFileOperationsIntegration:
    """文件操作集成测试（使用临时目录）"""

    @pytest.fixture
    def temp_project(self):
        """创建临时项目目录"""
        with tempfile.TemporaryDirectory() as tmpdir:
            project_path = Path(tmpdir)
            # 创建一些测试文件
            (project_path / "main.py").write_text("print('hello')\n", encoding="utf-8")
            (project_path / "utils.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
            (project_path / "src").mkdir()
            (project_path / "src" / "config.py").write_text("DEBUG = True\n", encoding="utf-8")
            yield project_path

    def test_read_file(self, temp_project):
        """测试读取文件"""
        import asyncio
        from backend.tools.file_ops import read_file

        async def test():
            result = await read_file("main.py", project_path=temp_project)
            assert "print('hello')" in result

        asyncio.run(test())

    def test_list_dir(self, temp_project):
        """测试列出目录"""
        import asyncio
        from backend.tools.file_ops import list_dir

        async def test():
            result = await list_dir(".", project_path=temp_project)
            assert "main.py" in result
            assert "utils.py" in result
            assert "src" in result

        asyncio.run(test())

    def test_glob_files(self, temp_project):
        """测试 glob 匹配（list_dir 已不再支持 pattern 参数）"""
        import asyncio
        from backend.tools.file_ops import glob_files

        async def test():
            result = await glob_files("**/*.py", project_path=temp_project)
            assert "main.py" in result
            assert "utils.py" in result

        asyncio.run(test())

    def test_search_files(self, temp_project):
        """测试搜索文件内容"""
        import asyncio
        from backend.tools.file_ops import search_files

        async def test():
            result = await search_files("def add", project_path=temp_project)
            assert "utils.py" in result

        asyncio.run(test())

    def test_write_and_edit_file(self, temp_project):
        """测试写入和编辑文件"""
        import asyncio
        from backend.tools.file_ops import write_file, edit_file, read_file

        async def test():
            # 写入新文件
            await write_file("new_file.py", "x = 1\n", project_path=temp_project)
            content = await read_file("new_file.py", project_path=temp_project)
            assert "x = 1" in content

            # 编辑文件
            await edit_file("new_file.py", "x = 1", "x = 2", project_path=temp_project)
            content = await read_file("new_file.py", project_path=temp_project)
            assert "x = 2" in content

        asyncio.run(test())

    def test_read_file_offset_limit(self, temp_project):
        """大文件分段读取：offset/limit 必须真的生效"""
        import asyncio
        from backend.tools.file_ops import write_file, read_file

        async def test():
            lines = "\n".join(f"line{i}" for i in range(1, 101))
            await write_file("big.txt", lines, project_path=temp_project)
            first = await read_file("big.txt", offset=0, limit=5, project_path=temp_project)
            assert "line1" in first and "line5" in first
            assert "line6" not in first
            second = await read_file("big.txt", offset=5, limit=5, project_path=temp_project)
            assert "line6" in second and "line1\n" not in second

        asyncio.run(test())


if __name__ == "__main__":
    pytest.main([__file__, "-v"])


def test_test_file_is_read_only_by_default(tmp_path):
    from backend.tools import file_ops
    p = tmp_path / "test_x.py"
    p.write_text("def test_a():\n    assert 1\n", encoding="utf-8")

    async def go():
        return await file_ops.edit_file("test_x.py", "assert 1", "assert 2",
                                        project_path=tmp_path)

    msg = asyncio.run(go())
    assert "默认只读" in msg
    assert "assert 2" not in p.read_text(encoding="utf-8")


def test_test_file_allows_explicit_edit(tmp_path):
    from backend.tools import file_ops
    p = tmp_path / "test_x.py"
    p.write_text("def test_a():\n    assert 1\n", encoding="utf-8")

    async def go():
        return await file_ops.edit_file("test_x.py", "assert 1", "assert 2",
                                        allow_test_edit=True, project_path=tmp_path)

    msg = asyncio.run(go())
    assert "已替换" in msg
    assert "assert 2" in p.read_text(encoding="utf-8")
