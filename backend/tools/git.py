"""Git 工具"""
import re
from pathlib import Path
from typing import Optional

from backend.tools.shell import run_shell

# 路径参数只允许安全字符（字母/数字/_/./-//），防止注入 shell 元字符
_SAFE_PATH_RE = re.compile(r"^[A-Za-z0-9_./\\-]{0,256}$")


async def git_status(project_path: Optional[Path] = None) -> str:
    """查看 git 状态"""
    return await run_shell("git status", project_path=project_path)


async def git_diff(path: str = ".", project_path: Optional[Path] = None) -> str:
    """查看 git diff"""
    if not _SAFE_PATH_RE.match(path or ""):
        return f"错误: 路径包含非法字符: {path[:50]}"
    cmd = f"git diff {path}" if path != "." else "git diff"
    result = await run_shell(cmd, project_path=project_path)
    if len(result) > 8000:
        result = result[:8000] + "\n\n... (diff 过长已截断)"
    return result


async def git_log(max_count: int = 10, project_path: Optional[Path] = None) -> str:
    """查看 git 日志"""
    return await run_shell(f"git log --oneline -{max_count}", project_path=project_path)


# 工具 schema
git_status.schema = lambda: {
    "type": "function",
    "function": {
        "name": "git_status",
        "description": "查看当前 git 状态",
        "parameters": {"type": "object", "properties": {}},
    },
}

git_diff.schema = lambda: {
    "type": "function",
    "function": {
        "name": "git_diff",
        "description": "查看 git diff 变更",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "文件或目录路径", "default": "."},
            },
        },
    },
}
