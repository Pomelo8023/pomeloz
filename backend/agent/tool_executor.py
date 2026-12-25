"""工具执行中间层。

原来的 ReAct 循环里，工具执行那一坨逻辑（LoopGuard、熔断、超时、read_file 缓存、
参数 JSON 容错、结果截断）全部挤在 main_agent._run_one 里，每加一条防御就改一次主循环。
这里把它们收进一个执行器，主循环只负责编排：

    outcomes = await executor.run_many(calls)

执行器负责：
1. 参数校验：按工具 schema 的 required/properties + 函数签名过滤未知参数、补齐缺参提示；
2. 审批：把「要不要问用户」交给注入的 approve 回调（主循环那边还管 settings 开关）；
3. 防死循环：同一工具 + 同一组参数重复 3 次直接拦；
4. 熔断：某工具连续失败 3 次，本次任务内不再调用；
5. 超时：每个工具有独立超时，超时按「可恢复错误」返回给模型，让它换思路；
6. 缓存：read_file 按 路径+mtime 缓存，同一轮改完文件 mtime 变了会自动失效；
7. 错误分类：把异常翻成模型能理解的一句话（超时/参数错/路径不存在/内部异常）。
"""
from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Optional

logger = logging.getLogger(__name__)

ApproveFn = Callable[[str, dict], Awaitable[tuple[bool, str]]]
# 前置门禁：返回非空字符串 = 本次调用不执行，直接把这句话当工具结果喂回模型（同步、纯内存判断）
PreCheckFn = Callable[[str, dict], Optional[str]]

DEFAULT_TIMEOUTS: dict[str, float] = {
    "run_shell": 60,
    "code_execution": 90,
    "web_search": 30,
    "read_file": 10,
    "edit_file": 10,
    "batch_edit": 20,
    "write_file": 10,
    "search_files": 10,
    "list_dir": 5,
    "get_weather": 10,
}
DEFAULT_TIMEOUT = 30.0

# 结果截断：read_file 放宽，其余 8000 字符
RESULT_LIMIT = {"read_file": 50000}
DEFAULT_RESULT_LIMIT = 8000


@dataclass
class ToolOutcome:
    """一次工具调用的结果。error_kind 为空表示成功。"""
    name: str
    args: dict
    call_id: str
    tool_call_id: str
    result: str
    ok: bool = True
    full_result: str = ""
    elapsed: float = 0.0
    error_kind: str = ""      # denied | loop | circuit_open | timeout | invalid_args | unknown_tool | exception | plan_required
    recoverable: bool = True
    meta: dict = field(default_factory=dict)

    @property
    def denied(self) -> bool:
        return self.error_kind in ("denied", "loop", "circuit_open", "invalid_args")


# 不同模型对参数名的习惯不一样（有的叫 search/replace，有的叫 file_path）。
# 房子替它们翻译，别让一个命名习惯把整轮任务判死。
ARG_ALIASES: dict[str, dict[str, str]] = {
    "edit_file": {
        "file_path": "path", "file": "path", "filename": "path",
        "search": "old_str", "old": "old_str", "old_text": "old_str", "old_string": "old_str",
        "replace": "new_str", "new": "new_str", "new_text": "new_str", "new_string": "new_str",
    },
    "write_file": {
        "file_path": "path", "file": "path", "filename": "path",
        "text": "content", "body": "content", "data": "content",
    },
    "batch_edit": {
        "changes": "edits", "replacements": "edits", "operations": "edits",
        "items": "edits", "edits_list": "edits",
    },
    "read_file": {
        "file_path": "path", "file": "path", "filename": "path",
        "files": "paths", "file_paths": "paths", "path_list": "paths",
        "start": "offset", "line": "offset", "lines": "limit",
    },
    "list_dir": {"dir": "path", "directory": "path", "folder": "path"},
    "search_files": {"query": "pattern", "keyword": "pattern", "dir": "path"},
    "glob_files": {"pattern": "pattern", "name": "pattern", "dir": "path"},
    "run_shell": {"cmd": "command", "shell_command": "command"},
}


def _normalize_args(name: str, args: dict) -> dict:
    table = ARG_ALIASES.get(name)
    if not table or not args:
        return args
    out = dict(args)
    for alias, real in table.items():
        if alias in out and real not in out:
            out[real] = out.pop(alias)
    return out


def _schema_of(fn: Any) -> Optional[dict]:
    try:
        s = fn.schema() if hasattr(fn, "schema") else None
    except Exception:
        return None
    if isinstance(s, dict):
        return s.get("function", s)
    return None


# 验证类命令：跑测试 / 类型检查 / 构建检查。它们本来就该在每次改完后重复跑，
# 被 LoopGuard 拦掉只会逼模型换着花样绕。
_VERIFY_HINTS = (
    "pytest", "unittest", "npm test", "npm run test", "vitest", "jest",
    "tsc", "vue-tsc", "cargo test", "cargo check", "go test", "go build",
    "mvn test", "gradle test", "make test",
)

_TEST_FAIL_RE = re.compile(r"(?:^|\n)\s*(?:FAILED\b|✗)|FAILURES|AssertionError|\b[1-9]\d* failed\b|有失败|有检查未通过|❌|网页冒烟检查未通过", re.I)
_EXPORT_ERR_HINT = (
    "\n\n【排查提示】浏览器双击打开时 <script type=\"module\"> 会被 file:// 的 CORS 拦截；"
    "而根目录 package.json 有 type=module 时，Node 会把 game.js 当 ESM，CJS 的 module.exports 不算导出。"
    "正确做法：index.html 用普通 <script src=\"game.js\"></script>；game.js 末尾不写 export，"
    "改写 globalThis.createGame = createGame；game.test.js 顶部改成 "
    "import './game.js'; const { createGame } = globalThis; 然后直接跑 node 测试。"
)


def _append_debug_hint(text: str) -> str:
    if "does not provide an export named" in text or ("origin 'null'" in text and "cors" in text.lower()):
        if "globalThis.createGame" not in text:
            return text + _EXPORT_ERR_HINT
    return text


def _is_verification(name: str, args: dict) -> bool:
    if name in ("run_checks", "web_smoke_check"):
        return True
    if name == "run_shell":
        cmd = str(args.get("command", "")).lower()
        if any(h in cmd for h in _VERIFY_HINTS):
            return True
        # 自定义测试脚本：node game.test.js、node --test、python test_x.py 等
        if any(r in cmd for r in ("node ", "python", "py ", "deno ", "bun ")) and \
                any(w in cmd for w in ("test", "spec", "--check")):
            return True
        if any(r in cmd for r in ("npm ", "pnpm ", "yarn ")) and \
                any(w in cmd for w in ("test", "check", "build")):
            return True
    return False


def _signature_params(fn: Any) -> set[str]:
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return set()
    return {
        name for name, p in sig.parameters.items()
        if p.kind in (p.POSITIONAL_OR_KEYWORD, p.KEYWORD_ONLY)
    }


class ToolExecutor:
    def __init__(
        self,
        registry: dict[str, Any],
        project_path=None,
        approve: Optional[ApproveFn] = None,
        timeouts: Optional[dict[str, float]] = None,
        tracer: Optional[Any] = None,
        pre_check: Optional[PreCheckFn] = None,
    ):
        self.registry = registry
        self.tracer = tracer  # 可选回调：每次工具执行结束后喂一条 trace
        self.project_path = project_path
        self.approve = approve
        self.pre_check = pre_check  # 可选前置门禁：拦下调用但不执行（如「先列任务清单再动手」）
        self.timeouts = {**DEFAULT_TIMEOUTS, **(timeouts or {})}
        self._cache: dict[str, str] = {}
        self._loop_counts: dict[str, int] = {}
        self._fail_counts: dict[str, int] = {}
        self._verify_fail_streak = 0  # 没改文件却连续失败的验证次数
        self.stats: dict[str, dict[str, int]] = {}

    # ---------- 参数 ----------
    def _prepare_args(self, name: str, args: dict) -> tuple[dict, Optional[str]]:
        """返回 (可用参数, 错误说明)。未知参数过滤掉，缺必填参数给模型一句人话。"""
        fn = self.registry.get(name)
        if fn is None:
            # 模型偶尔会把工具名写歪（read 而不是 read_file）：给个最近的名字提示它
            import difflib
            near = difflib.get_close_matches(name, list(self.registry.keys()), n=1, cutoff=0.6)
            available = ", ".join(sorted(self.registry.keys()))
            hint = f"你是不是想用 '{near[0]}'？" if near else ""
            return args, f"未知工具 '{name}'。{hint} 可用工具: {available}"

        args = _normalize_args(name, args)

        schema = _schema_of(fn) or {}
        props: dict = schema.get("parameters", {}).get("properties", {}) or {}
        required: list = schema.get("parameters", {}).get("required", []) or []

        missing = [
            k for k in required
            if k not in args or args.get(k) in (None, "")
        ]
        if missing:
            return args, f"缺少必填参数 {', '.join(missing)}。请补齐参数后重试。"

        allowed = set(props.keys()) | _signature_params(fn) | {"project_path"}
        cleaned = {k: v for k, v in args.items() if k in allowed}
        dropped = [k for k in args if k not in allowed]
        if dropped:
            logger.info(f"[ToolExecutor] {name} 丢弃未声明参数: {dropped}")
        return cleaned, None

    # ---------- 缓存 ----------
    def _cache_key(self, name: str, args: dict) -> Optional[str]:
        if name != "read_file":
            return None
        p = args.get("path")
        if not p:
            return None
        fp = p
        if not os.path.isabs(fp) and self.project_path:
            fp = str(os.path.join(str(self.project_path), fp))
        try:
            if not os.path.exists(fp):
                return None
            # 缓存键必须区分 offset/limit：否则同一文件换了区间读，仍返回第一次那段内容，
            # 模型会以为文件内容不对，反复重读/换命令打印。mtime 变化仍会自动失效。
            offset = args.get("offset", 0) or 0
            limit = args.get("limit")
            return f"{fp}:{os.path.getmtime(fp)}:{offset}:{limit}"
        except OSError:
            return None

    # ---------- 错误翻译 ----------
    def _classify_error(self, name: str, exc: Exception) -> tuple[str, str]:
        text = str(exc)
        low = text.lower()
        if isinstance(exc, asyncio.TimeoutError):
            return "timeout", f"工具执行超时，已中断。可以换个更快的方式，或者缩小范围。"
        if isinstance(exc, TypeError):
            return "invalid_args", f"参数不匹配：{text[:160]}。请检查参数名和类型后重试。"
        if isinstance(exc, FileNotFoundError) or "no such file" in low or "找不到" in text:
            return "exception", f"路径不存在：{text[:160]}。先用 list_dir / glob_files 确认路径。"
        if isinstance(exc, PermissionError) or "permission" in low or "access is denied" in low:
            return "exception", f"没有访问权限：{text[:160]}。"
        return "exception", f"工具执行失败：{text[:200]}"

    def _truncate(self, name: str, raw: str) -> str:
        limit = RESULT_LIMIT.get(name, DEFAULT_RESULT_LIMIT)
        if len(raw) <= limit:
            return raw
        return raw[: int(limit * 0.75)] + "\n\n... [已截断] ...\n\n" + raw[-int(limit * 0.25):]

    def _count(self, name: str, key: str):
        bucket = self.stats.setdefault(name, {})
        bucket[key] = bucket.get(key, 0) + 1

    # ---------- 执行单个 ----------
    async def execute(self, call: dict) -> ToolOutcome:
        outcome = await self._execute(call)
        if self.tracer is not None:
            try:
                self.tracer(outcome)
            except Exception as e:  # trace 永远不能影响主流程
                logger.debug(f"[ToolExecutor] trace 记录失败: {e}")
        return outcome

    async def _execute(self, call: dict) -> ToolOutcome:
        name = call.get("name", "")
        args = call.get("args") or {}
        call_id = call.get("call_id", "")
        tool_call_id = call.get("tool_call_id") or call_id
        t0 = time.time()

        def done(result: str, **kw) -> ToolOutcome:
            return ToolOutcome(name=name, args=args, call_id=call_id, tool_call_id=tool_call_id,
                               result=result, elapsed=round(time.time() - t0, 1), **kw)

        # 1) 参数校验
        prepared, arg_err = self._prepare_args(name, args)
        if arg_err:
            # 未知工具不算「参数错」，分开统计
            kind = "unknown_tool" if name not in self.registry else "invalid_args"
            self._count(name, kind)
            return done(f"错误: {arg_err}", ok=False, error_kind=kind, full_result=arg_err)

        # 1.5) 前置门禁（如：创作类任务未列任务清单前不许写文件）
        if self.pre_check is not None:
            try:
                blocked = self.pre_check(name, prepared)
            except Exception as e:  # 门禁自己出错不能拖垮工具执行
                logger.debug(f"[ToolExecutor] pre_check 异常已忽略: {e}")
                blocked = None
            if blocked:
                self._count(name, "plan_required")
                return done(str(blocked), ok=False, error_kind="plan_required", full_result=str(blocked))

        # 2) 防死循环：同工具同参数 3 次
        # 例外：验证类命令（跑测试/类型检查）本身就该在每次修改后重复跑，
        # 拦掉它们等于逼模型换着花样绕，反而更容易乱改。
        sig = json.dumps({"n": name, "a": {k: prepared.get(k) for k in sorted(prepared)}}, sort_keys=True, default=str)
        verify_like = _is_verification(name, prepared)
        if not verify_like:
            count = self._loop_counts.get(sig, 0) + 1
            self._loop_counts[sig] = count
            if count >= 3:
                self._count(name, "loop")
                return done(f"LoopGuard: 相同调用已重复 {count} 次，已拦截避免死循环。请换个思路或直接总结。",
                            ok=False, error_kind="loop")

        # 2.5) 没改任何文件却反复跑测试：重跑不会变绿，推它回去改代码
        if verify_like and self._verify_fail_streak >= 2:
            self._count(name, "verify_loop")
            return done(
                "测试已经连续失败 2 次，而且这期间你没有改动任何文件。重跑不会变绿："
                "请先看失败断言，修实现；如果是测试本身依赖随机数/环境导致不稳定，"
                "就把测试改成可重复（固定随机源或注入确定性随机）。改完再跑。",
                ok=False, error_kind="verify_loop",
            )

        # 3) 熔断
        fail_limit = 5 if verify_like else 3
        if self._fail_counts.get(name, 0) >= fail_limit:
            self._count(name, "circuit_open")
            return done(f"工具 {name} 连续失败 {fail_limit} 次，本次任务内已停用。请换一种方式。",
                        ok=False, error_kind="circuit_open")

        # 4) 用户审批
        if self.approve:
            allowed, reason = await self.approve(name, prepared)
            if not allowed:
                self._count(name, "denied")
                return done(f"已拒绝执行: {reason}".rstrip(), ok=False, error_kind="denied")

        # 5) 缓存
        cache_key = self._cache_key(name, prepared)
        if cache_key and cache_key in self._cache:
            self._count(name, "cache_hit")
            cached = self._cache[cache_key]
            return done(cached, full_result=cached, meta={"cached": True})

        # 6) 真正执行
        fn = self.registry[name]
        timeout = self.timeouts.get(name, DEFAULT_TIMEOUT)
        kwargs = dict(prepared)
        if self.project_path is not None and "project_path" in _signature_params(fn):
            kwargs["project_path"] = self.project_path
        try:
            # 内置工具都是 async；自定义工具可能是同步函数，扔到线程里跑，同样受超时保护。
            # 注意：可调用对象（带 async __call__）用 iscoroutinefunction 判断会漏，单独兜一层。
            is_async = inspect.iscoroutinefunction(fn) or inspect.iscoroutinefunction(getattr(fn, "__call__", None))
            if is_async:
                r = await asyncio.wait_for(fn(**kwargs), timeout=timeout)
            else:
                r = await asyncio.wait_for(asyncio.to_thread(fn, **kwargs), timeout=timeout)
            raw = r if isinstance(r, str) else str(r)
            result = self._truncate(name, _append_debug_hint(raw))
            if cache_key:
                self._cache[cache_key] = result

            # 记录验证失败 streak：只有成功改/写文件才重置。
            # code_execution 不重置（它可能只是被拒绝的探测命令，重置会让人
            # 用“失败测试 → code_execution → 失败测试”绕开连续失败拦截）。
            if name in ("edit_file", "write_file", "batch_edit") and result.startswith(("已替换", "已写入")):
                self._verify_fail_streak = 0
            elif verify_like:
                if _TEST_FAIL_RE.search(result):
                    self._verify_fail_streak += 1
                else:
                    self._verify_fail_streak = 0
            self._fail_counts.pop(name, None)
            self._count(name, "ok")
            return done(result, full_result=raw)
        except asyncio.TimeoutError:
            self._fail_counts[name] = self._fail_counts.get(name, 0) + 1
            self._count(name, "timeout")
            return done(f"工具执行超时（{timeout:g} 秒），已中断。", ok=False, error_kind="timeout")
        except asyncio.CancelledError:
            raise
        except Exception as e:
            self._fail_counts[name] = self._fail_counts.get(name, 0) + 1
            kind, msg = self._classify_error(name, e)
            self._count(name, kind)
            logger.warning(f"[ToolExecutor] {name} 失败: {e}")
            return done(msg, ok=False, error_kind=kind)

    async def run_many(self, calls: list[dict]) -> list[ToolOutcome]:
        """并行执行一批调用，保持与输入相同的顺序。"""
        if not calls:
            return []
        return list(await asyncio.gather(*[self.execute(c) for c in calls]))

    def summary(self) -> dict:
        return {
            name: dict(counts) for name, counts in self.stats.items()
        }
