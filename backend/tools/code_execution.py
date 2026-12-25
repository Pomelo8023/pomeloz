"""
代码执行工具 - Programmatic Tool Calling
允许 Agent 写 Python 代码编排多个工具调用，中间结果在沙箱内处理，只返回摘要
参考 Anthropic Advanced Tool Use - Programmatic Tool Calling
"""
import ast
import asyncio
import io
import logging
import re
import sys
import threading
import importlib
import time
import traceback
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# 安全限制
MAX_EXECUTION_TIME = 20  # 最大执行时间（秒）
MAX_OUTPUT_LENGTH = 5000  # 最大输出长度
MAX_CODE_LENGTH = 10000  # 最大代码长度

# 沙箱线程没法被强行杀掉（尤其卡在 C 调用里时）。能做的只有"记账"：
#   1) 超时还没返回 → 打墓碑，同一任务后续调用直接拒绝，别让线程越堆越多；
#   2) 每个任务给执行次数/累计耗时一个预算，防止一条死循环把机器拖垮。
MAX_EXECS_PER_TASK = 8
MAX_SECONDS_PER_TASK = 180
_STUCK: set[str] = set()
_BUDGET: dict[str, dict] = {}


def _budget_key() -> str:
    """按任务记账；拿不到 task id（测试/单独调用）就落到一个公共桶里。"""
    try:
        from backend.agent.checkpoints import current_task
        return current_task() or "__no_task__"
    except Exception:
        return "__no_task__"


def reset_sandbox_limits(task_id: Optional[str] = None) -> None:
    """清墓碑和预算。任务重跑、测试隔离时用。"""
    if task_id is None:
        _STUCK.clear()
        _BUDGET.clear()
    else:
        _STUCK.discard(task_id)
        _BUDGET.pop(task_id, None)

# 禁止的模块和操作（安全沙箱）
FORBIDDEN_IMPORTS = {
    'os', 'subprocess', 'sys', 'shutil', 'socket', 'http', 'urllib',
    'requests', 'ftplib', 'telnetlib', 'smtplib', 'poplib', 'imaplib',
    'ctypes', 'cffi', 'win32api', 'win32con', 'win32gui', 'win32clipboard',
    'keyboard', 'mouse', 'pynput', 'pyautogui', 'pydirectinput',
    'multiprocessing', 'threading', 'asyncio',
    'pickle', 'marshal', 'shelve', 'dbm', 'sqlite3',
    'importlib', 'pkgutil', 'site', 'distutils',
}

# 禁止的内置函数
FORBIDDEN_BUILTINS = {
    'eval', 'exec', 'compile', '__import__', 'open', 'input',
    'globals', 'locals', 'vars', 'dir', 'hasattr', 'getattr', 'setattr', 'delattr',
    'breakpoint', 'exit', 'quit', 'help', 'copyright', 'credits', 'license',
}


# 允许在沙箱里用 import 语句引入的纯计算/压缩包模块（通过 AST 静态绑定实现，
# 不把 __import__ 放进沙箱 __builtins__，保持「__import__ 不可直接调用」的安全测试约定）。
SANDBOX_SAFE_MODULES = {
    "re", "json", "math", "datetime", "collections", "itertools", "functools",
    "string", "zipfile", "hashlib", "csv", "statistics", "decimal", "base64",
    "random", "time", "html",
}


def _sb_get_module(mod_name: str, attr_name: str | None = None):
    root = (mod_name or "").split(".")[0]
    if root not in SANDBOX_SAFE_MODULES:
        raise ImportError(
            f"沙箱不支持导入模块 {mod_name}。可用安全模块：{', '.join(sorted(SANDBOX_SAFE_MODULES))}。"
            "读写项目文件请调用工具函数 read_file()/write_file()；需要完整 Python 标准库时请改用 run_script 工具。"
        )
    m = importlib.import_module(mod_name)
    if attr_name is None:
        return m
    if attr_name.startswith("_"):
        raise ImportError(f"沙箱不允许访问私有属性 {attr_name}")
    if not hasattr(m, attr_name):
        raise ImportError(f"模块 {mod_name} 中不存在 {attr_name}")
    return getattr(m, attr_name)


class _SafeImportRewriter(ast.NodeTransformer):
    """把安全的 import/from ... import ... 改写成直接绑定模块/属性，不调用 __import__。"""

    def _bind_stmt(self, target: str, mod: str, attr: str | None, node: ast.AST) -> ast.Assign:
        call = ast.Call(
            func=ast.Name(id="_sb_imp", ctx=ast.Load()),
            args=[ast.Constant(value=mod), ast.Constant(value=attr)],
            keywords=[],
        )
        return ast.Assign(
            targets=[ast.Name(id=target, ctx=ast.Store())],
            value=call,
        )

    def visit_Import(self, node: ast.Import):
        out = []
        for alias in node.names:
            root = alias.name.split(".")[0]
            target = alias.asname or root
            out.append(self._bind_stmt(target, alias.name if "." not in alias.name else root, None, node))
        return out

    def visit_ImportFrom(self, node: ast.ImportFrom):
        if (node.level or 0) > 0 or not node.module:
            return node  # 相对导入保持原样（沙箱无包上下文会自然报错）
        mod_root = node.module.split(".")[0]
        if mod_root not in SANDBOX_SAFE_MODULES:
            # 非白名单导入统一报清晰中文错误，避免 __import__ not found 这种天书
            raise_syntax = [ast.Raise(exc=ast.Call(
                func=ast.Name(id="ImportError", ctx=ast.Load()),
                args=[ast.Constant(value=f"沙箱禁止导入 {node.module}，请改用 run_script 工具运行需要该模块的完整脚本")],
                keywords=[],
            ), cause=None)]
            return raise_syntax
        out = []
        for alias in node.names:
            if alias.name == "*":
                raise_syntax = [ast.Raise(exc=ast.Call(
                    func=ast.Name(id="ImportError", ctx=ast.Load()),
                    args=[ast.Constant(value="沙箱内请显式写出模块名，不要使用 import *")], keywords=[]), cause=None)]
                return raise_syntax
            target = alias.asname or alias.name
            out.append(self._bind_stmt(target, node.module, alias.name, node))
        return out


def _compile_sandbox_ast(code: str):
    tree = ast.parse(code, mode="exec")
    tree = _SafeImportRewriter().visit(tree)
    ast.fix_missing_locations(tree)
    return compile(tree, "<code_execution>", "exec")


class ToolSandbox:
    """工具沙箱 - 限制代码执行环境，只允许调用预定义工具"""

    def __init__(self, project_path: Optional[Path] = None):
        self.project_path = project_path
        self.tool_results = {}
        self._setup_tools()

    def _setup_tools(self):
        """设置可用的工具函数（延迟导入避免循环依赖）"""
        from backend.tools.file_ops import (
            read_file, write_file, edit_file, batch_edit, list_dir, search_files, glob_files,
        )
        from backend.tools.shell import run_shell, run_tests
        from backend.tools.git import git_status, git_diff, git_log
        from backend.tools.web_search import web_search
        from backend.config.settings import settings

        # 尊重设置页的工具开关：关掉文件工具/命令/搜索时，沙箱里也不给
        allow_file = getattr(settings, "enable_file_tools", True)
        allow_shell = getattr(settings, "enable_shell_tools", True)
        allow_git = getattr(settings, "enable_git_tools", True)

        # 包装工具函数，使其可以在同步代码中调用
        def make_sync_tool(async_fn):
            def wrapper(*args, **kwargs):
                # 注入 project_path
                import inspect
                sig = inspect.signature(async_fn)
                if self.project_path and "project_path" in sig.parameters:
                    kwargs.setdefault("project_path", self.project_path)
                # 同步执行异步函数
                try:
                    loop = asyncio.get_event_loop()
                    if loop.is_running():
                        # 事件循环已在运行：在新线程中跑
                        # 关键：协程对象必须在子线程里创建，不能在主线程先 async_fn(...)
                        # 否则协程会捕获主线程的 context（task-local / 事件循环引用），
                        # 在新线程的 asyncio.run 里触发 "bound to a different event loop" 报错。
                        import concurrent.futures

                        def _run_in_thread():
                            return asyncio.run(async_fn(*args, **kwargs))

                        with concurrent.futures.ThreadPoolExecutor() as pool:
                            future = pool.submit(_run_in_thread)
                            return future.result(timeout=120)
                    else:
                        return loop.run_until_complete(async_fn(*args, **kwargs))
                except RuntimeError:
                    loop = asyncio.new_event_loop()
                    try:
                        return loop.run_until_complete(async_fn(*args, **kwargs))
                    finally:
                        loop.close()
            return wrapper

        # 可用工具
        self.available_tools = {
            'read_file': make_sync_tool(read_file),
            'write_file': make_sync_tool(write_file),
            'edit_file': make_sync_tool(edit_file),
            'batch_edit': make_sync_tool(batch_edit),
            'list_dir': make_sync_tool(list_dir),
            'search_files': make_sync_tool(search_files),
            'glob_files': make_sync_tool(glob_files),
            'run_shell': make_sync_tool(run_shell),
            'run_tests': make_sync_tool(run_tests),
            'git_status': make_sync_tool(git_status),
            'git_diff': make_sync_tool(git_diff),
            'git_log': make_sync_tool(git_log),
            'web_search': make_sync_tool(web_search),
        }
        if not allow_file:
            for k in ('read_file', 'write_file', 'edit_file', 'batch_edit', 'list_dir', 'search_files', 'glob_files'):
                self.available_tools.pop(k, None)
        if not allow_shell:
            self.available_tools.pop('run_shell', None)
            self.available_tools.pop('run_tests', None)
        if not allow_git:
            for k in ('git_status', 'git_diff', 'git_log'):
                self.available_tools.pop(k, None)

    def _build_globals(self) -> dict:
        """构建安全的全局命名空间"""
        # 安全的内置函数
        # 注意：模块里的 __builtins__ 在部分环境是 dict，原来那种写法会把内置函数全部过滤掉，
        # 结果沙箱里连 print/len 都没有，代码必然 NameError。统一改用 builtins 模块。
        import builtins as _builtins

        safe_builtins = {}
        for name, value in vars(_builtins).items():
            if name not in FORBIDDEN_BUILTINS and not name.startswith('_'):
                safe_builtins[name] = value

        # pathlib 是 open 限制的一条后门：Path().read_text()/write_text() 直接落盘，
        # 不走文件工具的路径校验，也不经过逐条审批。这里只放纯路径计算（Pure*），
        # 带 IO 的 Path 换成一句明确的报错，引导模型用 read_file / write_file。
        import pathlib as _pathlib

        def _no_io_path(*_a, **_k):
            raise PermissionError(
                "沙箱里不能直接用 pathlib.Path 读写文件，请改用 read_file / write_file / edit_file")

        class _PathlibShim:
            PurePath = _pathlib.PurePath
            PurePosixPath = _pathlib.PurePosixPath
            PureWindowsPath = _pathlib.PureWindowsPath
            Path = staticmethod(_no_io_path)
            PosixPath = staticmethod(_no_io_path)
            WindowsPath = staticmethod(_no_io_path)

        # 允许的模块
        allowed_modules = {
            're': re,
            'json': __import__('json'),
            'math': __import__('math'),
            'datetime': __import__('datetime'),
            'collections': __import__('collections'),
            'itertools': __import__('itertools'),
            'functools': __import__('functools'),
            'string': __import__('string'),
            'pathlib': _PathlibShim,
        }

        globals_dict = {
            '__builtins__': safe_builtins,
            **allowed_modules,
            **self.available_tools,
            'tool_results': self.tool_results,
            'print': print,  # 允许 print 输出
        }

        return globals_dict

    def _check_code_safety(self, code: str) -> tuple[bool, str]:
        """检查代码安全性"""
        # 检查禁止的导入
        for forbidden in FORBIDDEN_IMPORTS:
            pattern = rf'(^|\s)import\s+{forbidden}(\s|$|\.)'
            if re.search(pattern, code):
                return False, f"禁止导入模块: {forbidden}"
            pattern = rf'from\s+{forbidden}(\s|\.|$)'
            if re.search(pattern, code):
                return False, f"禁止从模块导入: {forbidden}"

        # 检查禁止的内置函数
        for forbidden in FORBIDDEN_BUILTINS:
            pattern = rf'(^|[^a-zA-Z0-9_]){forbidden}\s*\('
            if re.search(pattern, code):
                return False, f"禁止使用函数: {forbidden}（code_execution 仅做内存计算；要读写文件请改用 run_script 工具跑完整 Python 脚本，或用 read_file/write_file/edit_file）"

        # 检查危险操作
        dangerous_patterns = [
            r'__\w+__',  # 双下划线属性
            r'\.subprocess', r'\.Popen', r'\.call', r'\.run',  # 子进程
            r'socket\.', r'connect\(', r'bind\(',  # 网络
            r'os\.system', r'os\.popen', r'os\.exec',  # 系统命令
            r'shutil\.', r'rmtree', r'remove\(', r'unlink\(',  # 文件删除
        ]
        for pattern in dangerous_patterns:
            if re.search(pattern, code):
                return False, f"检测到危险操作: {pattern}"

        return True, ""


async def code_execution(
    code: str,
    description: str = "",
    project_path: Optional[Path] = None,
) -> str:
    """
    执行 Python 代码，编排多个工具调用
    code: 要执行的 Python 代码
    description: 代码功能描述（用于日志）
    project_path: 项目路径

    可用工具（可直接调用）:
    - read_file(path, offset=0, limit=None)
    - write_file(path, content)
    - edit_file(path, old_str, new_str)
    - list_dir(path)
    - search_files(pattern, path)
    - glob_files(pattern, path)
    - run_shell(command)
    - run_tests(test_command=None)
    - git_status()
    - git_diff(path=".")
    - git_log(max_count=10)
    - web_search(query)

    示例:
    ```python
    # 批量读取多个文件并统计行数
    files = ["main.py", "utils.py", "config.py"]
    total_lines = 0
    for f in files:
        content = read_file(f)
        lines = content.count("\\n")
        total_lines += lines
        tool_results[f] = lines
    print(f"总行数: {total_lines}")
    ```
    """
    if not code or not code.strip():
        return "错误: 代码不能为空"

    if len(code) > MAX_CODE_LENGTH:
        return f"错误: 代码过长（{len(code)} 字符），最大 {MAX_CODE_LENGTH} 字符"

    logger.info(f"执行代码: {description or code[:100]}")

    # 安全检查
    sandbox = ToolSandbox(project_path)
    safe, reason = sandbox._check_code_safety(code)
    if not safe:
        return f"安全检查失败: {reason}"

    # 沙箱预算 / 墓碑：卡死的线程收不回来，只能拒绝后续调用
    key = _budget_key()
    if key in _STUCK:
        return ("上一次代码编排超时后还没结束（线程卡在 C 调用里，进程内杀不掉），"
                "这次先不执行。重新发一条消息开新的一轮即可恢复；"
                "不想等就用普通工具一步步做。")
    budget = _BUDGET.setdefault(key, {"execs": 0, "seconds": 0.0})
    if budget["execs"] >= MAX_EXECS_PER_TASK:
        return (f"这个任务里代码编排已经跑了 {budget['execs']} 次（上限 {MAX_EXECS_PER_TASK}），"
                f"改用普通工具继续。")
    if budget["seconds"] >= MAX_SECONDS_PER_TASK:
        return (f"这个任务里代码编排累计耗时 {budget['seconds']:.0f}s（上限 {MAX_SECONDS_PER_TASK}s），"
                f"先停一下，改用普通工具。")
    if len(_BUDGET) > 500:
        _BUDGET.clear()  # 长跑进程里别让这张表无限长
        _BUDGET[key] = budget
    budget["execs"] += 1
    started = time.time()

    # 执行代码
    try:
        # 重定向输出
        stdout_capture = io.StringIO()
        stderr_capture = io.StringIO()

        globals_dict = sandbox._build_globals()
        globals_dict["_sb_imp"] = _sb_get_module

        def _execute():
            # 线程内自带死线：纯 Python 死循环（while True: pass）会在下一个字节码
            # 事件被中断。只靠外层 wait_for 的话，线程会一直转，进程还退不掉。
            deadline = time.time() + MAX_EXECUTION_TIME

            def _tracer(frame, event, arg):
                if time.time() > deadline:
                    raise TimeoutError(f"代码执行超时（{MAX_EXECUTION_TIME}秒）")
                return _tracer

            old_trace = sys.gettrace()
            sys.settrace(_tracer)
            try:
                with redirect_stdout(stdout_capture), redirect_stderr(stderr_capture):
                    try:
                        exec(_compile_sandbox_ast(code), globals_dict)
                        return True, ""
                    except TimeoutError as e:
                        return False, str(e)
                    except Exception as e:
                        tb = traceback.format_exc()
                        return False, f"{str(e)}\n{tb}"
            finally:
                sys.settrace(old_trace)

        # 用守护线程跑：万一模型写了 time.sleep(9999) 这种卡在 C 调用里的代码，
        # 外层超时后这个线程不该把整个后端进程拖住不退出。
        loop = asyncio.get_running_loop()
        fut = loop.create_future()

        def _runner():
            try:
                res = _execute()
            except BaseException as exc:  # noqa: BLE001
                # 默认参数把值绑进来：直接用闭包变量 exc 的话，except 块结束后
                # 这个名字会被删掉，回调真正执行时会 NameError
                loop.call_soon_threadsafe(
                    lambda e=exc: fut.done() or fut.set_exception(e))
            else:
                loop.call_soon_threadsafe(
                    lambda r=res: fut.done() or fut.set_result(r))
            finally:
                # 线程真的结束了（哪怕超时之后才结束），墓碑就该撤掉
                _STUCK.discard(key)

        threading.Thread(target=_runner, daemon=True, name="pomeloz-sandbox").start()
        success, error = await asyncio.wait_for(fut, timeout=MAX_EXECUTION_TIME + 5)
        budget["seconds"] += time.time() - started

        # 获取输出
        stdout = stdout_capture.getvalue()
        stderr = stderr_capture.getvalue()

        # 构建结果
        result = ""
        if description:
            result += f"任务: {description}\n"
        result += f"状态: {'成功' if success else '失败'}\n"

        if stdout:
            result += f"\n输出:\n{stdout[:MAX_OUTPUT_LENGTH]}"
            if len(stdout) > MAX_OUTPUT_LENGTH:
                result += f"\n... (输出已截断，共 {len(stdout)} 字符)"

        if stderr:
            result += f"\n错误输出:\n{stderr[:2000]}"

        if error:
            result += f"\n异常:\n{error[:2000]}"
        if error and any(k in error for k in ("open", "__import__", "ImportError", "NameError")):
            result += "\n提示：沙箱内读文件请调用工具函数 read_file(path)，无需 import；如需运行完整的 Python 脚本文件（可用 open/zipfile/完整标准库），请改用 run_script 工具。"

        # 工具结果摘要
        if sandbox.tool_results:
            result += f"\n\n工具调用结果摘要 ({len(sandbox.tool_results)} 项):\n"
            for key, value in list(sandbox.tool_results.items())[:20]:
                value_str = str(value)
                if len(value_str) > 200:
                    value_str = value_str[:200] + "..."
                result += f"  {key}: {value_str}\n"

        return result.strip() if result.strip() else "(无输出)"

    except asyncio.TimeoutError:
        # 走到这里说明连外层兜底都超了：线程多半卡在 C 调用里（sleep/网络/IO），
        # 标记卡死，同一任务后续的编排直接拒绝，别继续往里堆线程
        _STUCK.add(key)
        budget["seconds"] += time.time() - started
        return (f"代码执行超时（{MAX_EXECUTION_TIME}秒），且线程没能收回来。"
                f"这个任务里的代码编排先停用；重新发一条消息即可恢复。")
    except Exception as e:
        logger.error(f"代码执行失败: {e}")
        return f"执行失败: {str(e)}"


# 工具 schema
code_execution.schema = lambda: {
    "type": "function",
    "function": {
        "name": "code_execution",
        "description": "执行 Python 代码一次编排多个工具调用（Programmatic Tool Calling）。适合：一次处理多个文件、批量统计/替换、跨文件对比、需要循环或条件判断的多步操作——比逐个调用工具少 5~10 轮、结果更准。代码里可直接调用: read_file(path, offset=0, limit=None), write_file(path, content), edit_file(path, old_str, new_str), list_dir(path), search_files(pattern, path), glob_files(pattern, path), run_shell(command), run_tests(), git_status(), git_diff(path='.'), git_log(max_count=10), web_search(query)。只允许 print 输出，最终会返回标准输出。",
        "parameters": {
            "type": "object",
            "properties": {
                "code": {"type": "string", "description": "要执行的 Python 代码，可以直接调用可用工具函数"},
                "description": {"type": "string", "description": "代码功能描述（可选）"},
            },
            "required": ["code"],
        },
    },
}
