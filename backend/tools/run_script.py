"""run_script —— 把多行 Python/Node 脚本落临时文件直接执行，绕开两层坑：

1) PowerShell 内嵌 python -c "..." 的双引号转义地狱（原飞机大战任务近半轮次死在这里）；
2) code_execution 沙箱禁用 open / __import__ 的限制（验证脚本经常要读 zip、算 hash）。

脚本在独立子进程里以真实 python/node 运行，cwd 为项目根目录，自动注入 UTF-8 环境；
执行前后走 check_points 快照，保证脚本产生的文件也进入「任务级回滚 + 跨轮交付账本」。
"""
from __future__ import annotations

import asyncio
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Optional

from backend.tools.shell import _check_command_safety, _project_shell_env


def _find_python_exe(project_path: Optional[Path]) -> str:
    if not getattr(sys, "frozen", False) and Path(sys.executable).is_file():
        return sys.executable
    env = _project_shell_env(project_path)
    for d in env.get("PATH", "").split(os.pathsep):
        if not d:
            continue
        for name in (("python.exe", "python3.exe") if sys.platform == "win32" else ("python", "python3")):
            cand = Path(d) / name
            try:
                if cand.is_file() and cand.resolve() != Path(sys.executable).resolve():
                    return str(cand)
            except OSError:
                continue
    w = shutil.which("python") or shutil.which("python3")
    return w or "python"

async def run_script(
    code: str,
    language: str = "python",
    timeout: int = 90,
    project_path: Optional[Path] = None,
) -> str:
    if not code or not str(code).strip():
        return "错误: 脚本代码为空"
    lang = str(language or "python").strip().lower()
    if lang in ("py",):
        lang = "python"
    elif lang in ("js", "javascript", "node.js"):
        lang = "node"
    if lang not in ("python", "node"):
        return f"错误: 不支持的 language={language}，仅支持 python 或 node"

    try:
        timeout = int(timeout)
    except Exception:
        timeout = 90
    timeout = max(5, min(timeout, 600))

    # 安全底线复用 shell 的危险命令扫描（格式化磁盘、删系统根目录等硬底线）
    safe, reason = _check_command_safety(str(code))
    if not safe:
        return reason

    root = Path(project_path).resolve() if project_path else Path.cwd()
    if not root.is_dir():
        return f"错误: 工作目录不存在: {root}"

    # 快照跟踪脚本新建/修改的文件（任务级回滚与交付物账本共用）
    track = False
    try:
        from backend.agent.checkpoints import prepare_shell_snapshot, sync_shell_changes
        await asyncio.to_thread(prepare_shell_snapshot, root)
        track = True
    except Exception:
        track = False

    td = tempfile.mkdtemp(prefix="pomeloz_runscript_")
    tmp_dir = Path(td)
    script_file = tmp_dir / ("script.py" if lang == "python" else "script.cjs")
    try:
        script_file.write_text(code, encoding="utf-8")
        env = _project_shell_env(root)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        # Java 子工具（javac/d8/keytool）也走 UTF-8，避免 GBK 乱码
        env.setdefault("JAVA_TOOL_OPTIONS", "-Dfile.encoding=UTF-8 -Duser.language=en")

        if lang == "python":
            argv = [_find_python_exe(root), str(script_file)]
            # py launcher 情况不需要额外参数；上面 _find_python_exe 已尽量选直接解释器
        else:
            node = shutil.which("node")
            if not node:
                return "错误: 本机找不到 node，无法执行 Node 脚本"
            argv = [node, str(script_file)]

        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=str(root),
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
            rc = proc.returncode
        except asyncio.TimeoutError:
            try:
                if sys.platform == "win32" and proc.pid:
                    killer = await asyncio.create_subprocess_exec(
                        "taskkill", "/F", "/T", "/PID", str(proc.pid),
                        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
                    )
                    await asyncio.wait_for(killer.wait(), timeout=10)
                else:
                    proc.kill()
                await asyncio.wait_for(proc.wait(), timeout=5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            return f"脚本执行超时（{timeout}秒），已终止子进程。建议减小范围或分步验证。"
        except asyncio.CancelledError:
            try:
                if sys.platform == "win32" and proc.pid:
                    subprocess_taskkill = ["taskkill", "/F", "/T", "/PID", str(proc.pid)]
                    await asyncio.create_subprocess_exec(
                        *subprocess_taskkill,
                        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
                    )
                else:
                    proc.kill()
            except Exception:
                pass
            raise

        out_text = (stdout or b"").decode("utf-8", errors="replace")
        err_text = (stderr or b"").decode("utf-8", errors="replace")
        parts = []
        if out_text.strip():
            parts.append(out_text.rstrip())
        if err_text.strip():
            parts.append("[stderr]\n" + err_text.rstrip())
        result = "\n".join(parts) if parts else "(脚本无输出)"
        # 保留末尾（报错堆栈和最终结论通常在末尾）
        if len(result) > 20000:
            result = "...（前半部分输出过长已省略）...\n" + result[-20000:]
        return f"{result}\n[脚本退出码: {rc}]" + ("\n脚本执行失败（退出码非0），请根据报错修正后再跑。" if rc != 0 else "")
    except Exception as e:
        return f"脚本执行异常: {type(e).__name__}: {e}"
    finally:
        shutil.rmtree(td, ignore_errors=True)
        if track and project_path:
            try:
                from backend.agent.checkpoints import sync_shell_changes
                await asyncio.to_thread(sync_shell_changes, Path(project_path))
            except Exception:
                pass


def schema() -> dict:
    return {
        "type": "function",
        "function": {
            "name": "run_script",
            "description": (
                "把一段完整的多行 Python 或 Node 脚本写成临时文件直接运行（cwd=项目根目录）。"
                "适用：逻辑验证脚本（检查游戏有没有敌机/计分/状态变化）、解压/核对 APK 内容、批量统计、数据处理。"
                "比 python -c \"...\" 干净得多（完全不用管 PowerShell 引号转义），也不受 code_execution 沙箱不能 import zipfile/re 的限制。"
                "语言选 python 或 node；脚本里不要写项目目录以外的破坏性操作。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "code": {"type": "string", "description": "完整的 Python 或 Node 脚本源码"},
                    "language": {"type": "string", "description": "python（默认）或 node", "enum": ["python", "node"]},
                    "timeout": {"type": "integer", "description": "超时秒数，默认 90，最大 600"},
                },
                "required": ["code"],
            },
        },
    }


run_script.schema = schema
