"""run_checks —— 改完代码后的「传感器」。

Harness 工程里最重要的闭环是：改完必须能被验证。以前模型改完文件直接汇报完成，
用户到手机上才发现编译不过。这个工具自动识别项目类型，跑最便宜、最快的那条检查：

- Node/TS 前端：`npx tsc --noEmit`（有 vue-tsc 的话优先它）
- Python：有 tests 就跑 `pytest -q -x`，没有就跑 `compileall`
- Rust：`cargo check`；Go：`go build ./...`
- 支持 target 参数指定 python/node，避免 monorepo 里把所有检查都跑一遍

只读检查 + 有限超时，不需要用户确认。
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Optional

MAX_OUTPUT = 4000
TIMEOUT = 180


def _which_python(root: Optional[Path] = None) -> str:
    """优先用项目的虚拟环境解释器；其次当前 python，绝不能在打包版里返回 backend.exe。"""
    if root:
        candidates: list[Path] = [root]
        cur = root
        for _ in range(4):
            parent = cur.parent
            if parent == cur:
                break
            candidates.append(parent)
            cur = parent
        for base in candidates:
            for rel in (".venv/Scripts/python.exe", ".venv/bin/python",
                        "venv/Scripts/python.exe", "venv/bin/python"):
                cand = base / rel
                if cand.is_file():
                    return str(cand)
    if not getattr(sys, "frozen", False) and sys.executable and "python" in Path(sys.executable).name.lower():
        return sys.executable
    for name in ("python", "python3"):
        found = shutil.which(name)
        if found:
            return found
    if getattr(sys, "frozen", False):
        return "python"
    return sys.executable or "python"


def _exists(root: Path, *names: str) -> bool:
    return any((root / n).exists() for n in names)


def _detect_targets(root: Path) -> list[tuple[str, list[str], Path, int]]:
    """返回 [(名字, 命令, 工作目录, 超时)]，按「最便宜的先跑」排序。"""
    jobs: list[tuple[str, list[str], Path, int]] = []

    # --- Node / 前端 ---
    pkg = root / "package.json"
    if pkg.is_file():
        node_dir = root
        if not (root / "node_modules").is_dir():
            for sub in ("frontend", "web", "client"):
                if (root / sub / "package.json").is_file() and (root / sub / "node_modules").is_dir():
                    node_dir = root / sub
                    break
        has_node_modules = (node_dir / "node_modules").is_dir()
        if has_node_modules and (node_dir / "node_modules" / ".bin").is_dir():
            bin_dir = node_dir / "node_modules" / ".bin"
            if (bin_dir / "vue-tsc.cmd").exists() or (bin_dir / "vue-tsc").exists():
                jobs.append(("前端类型检查", ["npx", "--no-install", "vue-tsc", "--noEmit"], node_dir, 240))
            elif (node_dir / "tsconfig.json").is_file() and (
                (bin_dir / "tsc.cmd").exists() or (bin_dir / "tsc").exists()
            ):
                jobs.append(("前端类型检查", ["npx", "--no-install", "tsc", "--noEmit"], node_dir, 180))
        # 普通 JS 项目没有 tsc/vue-tsc：优先 package.json 的 test 脚本，其次手写 test_*.js
        try:
            pkg_data = json.loads((node_dir / "package.json").read_text(encoding="utf-8"))
        except Exception:
            pkg_data = {}
        scripts = pkg_data.get("scripts") if isinstance(pkg_data, dict) else {}
        test_script = scripts.get("test") if isinstance(scripts, dict) else None
        has_test_script = (
            isinstance(test_script, str) and bool(test_script.strip())
            and "no test specified" not in test_script.lower()
        )
        if has_test_script and shutil.which("npm"):
            jobs.append(("Node 测试", ["npm", "test", "--silent"], node_dir, 180))
        elif shutil.which("node"):
            test_files = sorted({
                p for pattern in ("test_*.js", "*.test.js", "test_*.cjs", "*.test.cjs")
                for p in node_dir.glob(pattern) if p.is_file()
            })
            if test_files:
                jobs.append(("Node 测试", ["node", "--test"] + [str(p) for p in test_files], node_dir, 180))

    # --- Python ---
    # 小项目/演示项目经常只有几个 test_*.py，没有 requirements.txt 也没有 tests/：
    # 只要看到测试文件就认为是 Python 项目，否则「改完没法验证」。
    loose_tests = any(root.glob("test_*.py")) or any(root.glob("*_test.py"))
    looks_py = loose_tests or _exists(root, "requirements.txt", "pyproject.toml", "setup.py", "backend", "src")
    if looks_py:
        py = _which_python(root)
        tests_dir = root / "tests"
        has_pytest = (
            (root / "pytest.ini").is_file()
            or (root / "conftest.py").is_file()
            or tests_dir.is_dir()
            or loose_tests
        )
        if has_pytest:
            jobs.append(("Python 测试", [py, "-m", "pytest", "-q", "-x", "--no-header", "-p", "no:cacheprovider"], root, 240))
        pkg_dirs = [d for d in ("backend", "src", "app") if (root / d).is_dir() and (root / d / "__init__.py").exists()]
        if pkg_dirs:
            jobs.append(("Python 语法编译", [py, "-m", "compileall", "-q", pkg_dirs[0]], root, 120))

    # --- Rust / Go ---
    if (root / "Cargo.toml").is_file() and shutil.which("cargo"):
        jobs.append(("Rust 检查", ["cargo", "check", "--quiet"], root, 300))
    if (root / "go.mod").is_file() and shutil.which("go"):
        jobs.append(("Go 构建", ["go", "build", "./..."], root, 240))

    return jobs


async def _run(cmd: list[str], cwd: Path, timeout: int) -> tuple[int, str]:
    # Windows 上 npx/pytest 是 .cmd，create_subprocess_exec 直接传名字会 WinError 2
    exe = shutil.which(cmd[0]) or cmd[0]
    cmd = [exe] + list(cmd[1:])
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env.setdefault("CI", "1")  # pytest/前端工具别弹交互提示
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, cwd=str(cwd),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            env=env,
        )
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            try:
                proc.kill()
            except Exception:
                pass
            return -1, f"（超时 {timeout}s，已终止）"
        return proc.returncode or 0, out.decode("utf-8", errors="replace")
    except FileNotFoundError as e:
        return -2, f"（找不到命令: {e}）"
    except Exception as e:
        return -3, f"（执行失败: {e}）"


def _tail(text: str) -> str:
    text = (text or "").strip()
    if len(text) <= MAX_OUTPUT:
        return text
    return "...（省略前半部分）...\n" + text[-MAX_OUTPUT:]


async def run_checks(target: str = "auto", project_path=None) -> str:
    if not project_path:
        return "还没有选择项目目录，无法运行检查。"
    root = Path(project_path)
    if not root.is_dir():
        return f"项目目录不存在: {root}"

    jobs = _detect_targets(root)
    if target and target != "auto":
        key = target.lower()
        if "python" in key or key == "py":
            jobs = [j for j in jobs if "Python" in j[0]]
        elif "node" in key or "前端" in key or key in ("ts", "web"):
            jobs = [j for j in jobs if "前端" in j[0] or "Node" in j[0]]
        elif "rust" in key:
            jobs = [j for j in jobs if "Rust" in j[0]]
        elif "go" in key:
            jobs = [j for j in jobs if "Go" in j[0]]

    if not jobs:
        return ("没找到可运行的检查（没有 tsconfig / tests / Cargo.toml / go.mod，或者依赖没装）。"
                "可以先用 run_shell 手动跑一条最相关的命令，或者把检查命令写进 AGENTS.md。")

    lines: list[str] = []
    any_fail = False
    for name, cmd, cwd, timeout in jobs[:3]:
        t0 = time.time()
        code, out = await _run(cmd, cwd, timeout)
        dur = round(time.time() - t0, 1)
        ok = code == 0
        any_fail = any_fail or not ok
        head = "✅" if ok else "❌"
        lines.append(f"{head} {name}（{dur}s）`{' '.join(cmd)}`")
        body = _tail(out)
        if body:
            lines.append(body)
        lines.append("")

    summary = "检查全部通过。" if not any_fail else "有检查未通过，请先修复上面的报错再继续。"
    return summary + "\n\n" + "\n".join(lines).strip()


def schema() -> dict:
    return {
        "type": "function",
        "function": {
            "name": "run_checks",
            "description": (
                "运行项目的检查：前端类型检查（vue-tsc/tsc）、Node 测试（npm test 或 node --test）、Python 测试或语法编译、cargo check、go build。"
                "改完代码后必须先跑一次，确认没破坏东西再向用户汇报完成。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {
                        "type": "string",
                        "description": "auto（默认，跑所有能识别的）/ python / node / rust / go",
                    },
                },
                "required": [],
            },
        },
    }


run_checks.schema = schema
