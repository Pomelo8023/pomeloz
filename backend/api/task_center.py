"""按 task_id 隔离的后台任务中心。

设计要点：
- 任务的生命周期只跟 task_id 绑定，不跟 WebSocket 连接或 client_id 绑定。
  切后台、切网、切换历史对话都不会中断任务。
- 同一 client 可以在不同对话里同时跑多个任务，受 max_concurrent_tasks 限制；
  超过上限进入排队，而不是报错或杀掉旧任务。
- 审批回调跟着任务走（每个任务自己的 Event/Lock/待确认槽位），
  重连后的新 WebSocket 也能回答旧任务挂着的审批。
- 这里不直接依赖 ws.py 顶层对象，运行时再取 ws_mod，保证测试 monkeypatch
  ws.create_backend 仍然生效。
"""
from __future__ import annotations

import asyncio
import inspect
import logging
import time
import uuid
from pathlib import Path
from typing import Optional

from backend.config.settings import settings

logger = logging.getLogger(__name__)

LIVE_STATES = ("queued", "running", "waiting_confirm", "waiting_question")
BUSY_STATES = ("running", "waiting_confirm", "waiting_question")
QUESTION_TIMEOUT = 1800  # 选项卡片最多等 30 分钟，和审批窗口一致
TEMP_SCOPE_LABELS = {
    "all": "本次对话全部允许",
    "file_ops": "本对话仅允许改文件",
    "shell": "本对话仅允许普通命令",
}
_TEMP_FILE_TOOLS = {"write_file", "edit_file", "batch_edit", "create_file", "append_file"}


def _temp_scope_paths(tool_name: str, tool_args: dict) -> list[str]:
    args = tool_args if isinstance(tool_args, dict) else {}
    if tool_name == "batch_edit":
        edits = args.get("edits") or []
        if isinstance(edits, str):
            try:
                import json as _json
                edits = _json.loads(edits)
            except Exception:
                edits = []
        paths = []
        for item in edits if isinstance(edits, list) else []:
            if isinstance(item, dict):
                p = str(item.get("path") or item.get("file_path") or item.get("file") or "")
                if p:
                    paths.append(p)
        return paths
    p = str(args.get("path") or args.get("file_path") or "")
    return [p] if p else []


def _path_in_project(path: str, project_path: Optional[Path]) -> bool:
    if not project_path or not path:
        return False
    try:
        p = Path(path).expanduser()
        root = Path(project_path).expanduser().resolve()
        if not p.is_absolute():
            p = root / p
        p = p.resolve()
        p.relative_to(root)
        return True
    except Exception:
        return False


def _shell_escapes_project(command: str, project_path: Optional[Path]) -> bool:
    """和 MainAgent._shell_escapes_project 同口径：绝对路径越界 / 明显上跳。"""
    import re
    if not project_path:
        return True
    cmd = (command or "").lower().replace("\\", "/")
    if re.search(r"(^|[\s\"'=;|&(])\.\.($|[\s\"'\\/;|&)])", cmd):
        return True
    root = str(project_path).replace("\\", "/").lower().rstrip("/")
    for m in re.finditer(r"[a-z]:/[^\s\"']+|(?<![\w:.])/[^\s\"']+", cmd):
        token = m.group(0)
        if not (token == root or token.startswith(root + "/")):
            return True
    return False


def _temp_scope_allows(scope: str, tool_name: str, tool_args: dict,
                        project_path: Optional[Path]) -> bool:
    """该临时放行范围是否覆盖这次工具调用；硬底线永远不覆盖。"""
    if scope not in TEMP_SCOPE_LABELS:
        return False
    from backend.tools.shell import is_hard_floor_tool_call, needs_confirmation
    if is_hard_floor_tool_call(tool_name, tool_args):
        return False
    if scope == "all":
        return True
    if scope == "file_ops":
        if tool_name not in _TEMP_FILE_TOOLS:
            return False
        paths = _temp_scope_paths(tool_name, tool_args or {})
        # 只有明确在项目内的文件修改才自动放行；项目外仍需逐次确认
        return bool(paths) and all(_path_in_project(p, project_path) for p in paths)
    if scope == "shell":
        if tool_name != "run_shell":
            return False
        cmd = str((tool_args or {}).get("command") or "")
        # 破坏性命令、项目外路径命令仍需逐次确认
        return not needs_confirmation(cmd) and not _shell_escapes_project(cmd, project_path)
    return False


class ActiveTask:
    """一个正在排队 / 运行 / 等审批的任务。"""

    def __init__(
        self,
        client_id: str,
        requested_task_id: Optional[str],
        content: str,
        project_path: Optional[Path] = None,
        deep_thinking: bool = False,
        web_search_enabled: bool = False,
        images: Optional[list[str]] = None,
    ):
        self.client_id = client_id
        self.requested_task_id = requested_task_id
        # 有前端传来的 task_id 就直接用；没有则先临时生成一个用于路由/排队，
        # 等 Agent 第一帧 task_start 带了真实 id 再 re-key（兼容不传 id 的旧客户端与测试）。
        self.task_id = requested_task_id or str(uuid.uuid4())
        self.content = content
        self.project_path = project_path
        self.deep_thinking = deep_thinking
        self.web_search_enabled = web_search_enabled
        self.images = list(images or [])
        self.agent = None
        self.job: Optional[asyncio.Task] = None
        self.state = "queued"
        self.cancel_requested = False
        self.error: Optional[str] = None
        self.created_at = time.time()
        self.started_at: Optional[float] = None
        self.finished_at: Optional[float] = None
        self.pending_confirm: Optional[dict] = None
        self.terminal_notified = False
        self.confirm_event = asyncio.Event()
        self.confirm_result: dict = {}
        self.confirm_lock = asyncio.Lock()
        # 选项卡片（ask_user 工具）挂起状态：和审批分开存，但同样按任务隔离
        self.pending_question: Optional[dict] = None
        self.question_event = asyncio.Event()
        self.question_result: dict = {}
        self.question_lock = asyncio.Lock()
        # 当前流式输出快照（切回对话/断线恢复时用来把半截回答接上）
        self.stream: Optional[dict] = None


class TaskCenter:
    def __init__(self, manager=None, backend_factory=None):
        # key 一律是当前 task_id
        self.running: dict[str, ActiveTask] = {}
        # 排队中的 task_id（FIFO）
        self.queue: list[str] = []
        self._manager = manager
        self._backend_factory = backend_factory

    # ------------------------------------------------------------------ 依赖
    @property
    def manager(self):
        if self._manager is not None:
            return self._manager
        from backend.api import ws as ws_mod
        return ws_mod.manager

    @staticmethod
    def _accepts_question_callback(factory) -> bool:
        try:
            params = inspect.signature(factory).parameters.values()
        except (TypeError, ValueError):
            return False
        return any(
            p.name == "question_callback" or p.kind == inspect.Parameter.VAR_KEYWORD
            for p in params
        )

    def _create_backend(self, project_path=None, confirm_callback=None, question_callback=None):
        if self._backend_factory is not None:
            factory = self._backend_factory
        else:
            from backend.api import ws as ws_mod
            factory = ws_mod.create_backend
        kwargs = {"project_path": project_path, "confirm_callback": confirm_callback}
        # 兼容测试里只接收 project_path/confirm_callback 的旧 fake factory
        if self._accepts_question_callback(factory):
            kwargs["question_callback"] = question_callback
        return factory(**kwargs)

    async def _send(self, client_id: str, payload: dict):
        try:
            await self.manager.send_message(client_id, payload)
        except Exception as e:
            logger.warning("发送任务事件失败: %s", e)

    # ------------------------------------------------------------------ 查询
    def get(self, task_id: Optional[str]) -> Optional[ActiveTask]:
        if not task_id:
            return None
        return self.running.get(task_id)

    def get_live(self, task_id: Optional[str]) -> Optional[ActiveTask]:
        active = self.get(task_id)
        if active and active.state in LIVE_STATES:
            return active
        return None

    def latest_live(self, client_id: str) -> Optional[ActiveTask]:
        for active in reversed(list(self.running.values())):
            if active.client_id == client_id and active.state in LIVE_STATES:
                return active
        return None

    def _limit(self) -> int:
        return int(getattr(settings, "max_concurrent_tasks", 2) or 0)

    def running_count(self) -> int:
        return sum(1 for a in self.running.values() if a.state in BUSY_STATES)

    def active_statuses(self) -> dict[str, str]:
        """给任务列表用：覆盖磁盘上可能还没来得及更新的状态。"""
        out: dict[str, str] = {}
        for tid, active in self.running.items():
            if active.state in LIVE_STATES:
                out[tid] = "running"
            else:
                out[tid] = active.state
        return out

    def live_task_dict(self, task_id: str) -> Optional[dict]:
        """正在运行的任务优先读内存里的 MainAgent.task，比磁盘落盘更新。"""
        active = self.get(task_id)
        agent = getattr(active, "agent", None) if active else None
        task = getattr(agent, "task", None) if agent else None
        to_dict = getattr(task, "to_dict", None)
        if callable(to_dict):
            try:
                return to_dict()
            except Exception as e:
                logger.debug("读取运行中任务快照失败: %s", e)
        return None

    def snapshot(self, task_id: str) -> Optional[dict]:
        active = self.get(task_id)
        if not active:
            return None
        pending = dict(active.pending_confirm) if active.pending_confirm else None
        pending_question = dict(active.pending_question) if active.pending_question else None
        stream = dict(active.stream) if active.stream else None
        position = 0
        if active.task_id in self.queue:
            try:
                position = self.queue.index(active.task_id) + 1
            except ValueError:
                position = 0
        return {
            "task_id": active.task_id,
            "active": active.state in LIVE_STATES,
            "state": active.state,
            "status": "running" if active.state in ("running", "waiting_confirm", "waiting_question") else active.state,
            "queued": active.state == "queued",
            "queue_position": position,
            "queue_length": len(self.queue),
            "pending_confirm": pending,
            "pending_question": pending_question,
            "stream": stream,
            "started_at": active.started_at,
            "created_at": active.created_at,
            "client_id": active.client_id,
            "last_seq": self.manager.seq_counters.get(active.client_id, 0),
        }

    # ------------------------------------------------------------------ 启动/排队
    def _rekey(self, active: ActiveTask, new_id: str):
        old_id = active.task_id
        if not new_id or new_id == old_id:
            return
        if self.running.get(old_id) is active:
            self.running.pop(old_id, None)
        active.task_id = new_id
        self.running[new_id] = active
        if old_id in self.queue:
            try:
                self.queue[self.queue.index(old_id)] = new_id
            except ValueError:
                pass

    async def submit(
        self,
        client_id: str,
        requested_task_id: Optional[str],
        content: str,
        project_path: Optional[Path] = None,
        deep_thinking: bool = False,
        web_search_enabled: bool = False,
        images: Optional[list[str]] = None,
    ) -> tuple[Optional[ActiveTask], Optional[str]]:
        req = requested_task_id or None
        existing = self.get_live(req)
        if existing is not None:
            return None, "这个对话还在执行上一条任务，请等它完成，或先点停止。"

        active = ActiveTask(
            client_id=client_id,
            requested_task_id=req,
            content=content,
            project_path=project_path,
            deep_thinking=deep_thinking,
            web_search_enabled=web_search_enabled,
            images=images,
        )
        self.running[active.task_id] = active

        limit = self._limit()
        if limit > 0 and self.running_count() >= limit:
            active.state = "queued"
            self.queue.append(active.task_id)
            await self._send(client_id, {
                "type": "task_queued",
                "task_id": active.task_id,
                "position": len(self.queue),
                "queue_length": len(self.queue),
                "message": "前面还有任务在跑，已进入排队",
            })
            return active, None

        await self.launch(active)
        return active, None

    async def launch(self, active: ActiveTask):
        active.state = "running"
        active.started_at = active.started_at or time.time()
        active.cancel_requested = False
        active.confirm_event = asyncio.Event()
        active.confirm_result = {}
        active.question_event = asyncio.Event()
        active.question_result = {}
        try:
            agent = self._create_backend(
                project_path=active.project_path,
                confirm_callback=self._make_confirm_callback(active),
                question_callback=self._make_question_callback(active),
            )
        except Exception as e:
            logger.error("启动 Agent 出错: %s", e)
            active.state = "failed"
            active.error = str(e)
            active.finished_at = time.time()
            if self.running.get(active.task_id) is active:
                self.running.pop(active.task_id, None)
            await self._send(active.client_id, {
                "type": "error",
                "task_id": active.task_id,
                "message": f"启动 Agent 出错: {str(e)[:200]}",
            })
            return
        active.agent = agent
        logger.info("Agent 创建成功 (backend=%s, task=%s)，开始后台运行",
                    type(agent).__name__, active.task_id)
        active.job = asyncio.create_task(self._run_job(active))

    async def _emit_terminal(self, active: ActiveTask):
        """终态事件只发一次（取消可能和任务收尾抢跑）。"""
        if active.terminal_notified:
            return
        active.terminal_notified = True
        if active.state == "cancelled":
            await self._send(active.client_id, {
                "type": "task_cancelled",
                "task_id": active.task_id,
                "message": "任务已取消",
            })
        else:
            # 注意：这里不清 session 规则（规则按 task_id 隔离，整个对话有效）
            await self._send(active.client_id, {
                "type": "agent_finished",
                "task_id": active.task_id,
                "status": active.state,
            })

    def _drop_from_running(self, active: ActiveTask):
        if self.running.get(active.task_id) is active:
            self.running.pop(active.task_id, None)
        try:
            self.queue.remove(active.task_id)
        except ValueError:
            pass

    async def _drain_queue(self):
        while True:
            limit = self._limit()
            if limit > 0 and self.running_count() >= limit:
                return
            if not self.queue:
                return
            tid = self.queue.pop(0)
            active = self.running.get(tid)
            if not active or active.state != "queued":
                continue
            await self.launch(active)

    # ------------------------------------------------------------------ 执行
    async def _run_job(self, active: ActiveTask):
        agent = active.agent
        assert agent is not None
        try:
            async for event in agent.run(
                active.content,
                task_id=active.requested_task_id,
                deep_thinking=active.deep_thinking,
                web_search_enabled=active.web_search_enabled,
                images=active.images,
            ):
                if not isinstance(event, dict):
                    continue
                tid = (
                    event.get("task_id")
                    or getattr(getattr(agent, "task", None), "id", None)
                    or active.task_id
                )
                if tid and str(tid) != active.task_id:
                    self._rekey(active, str(tid))
                event["task_id"] = active.task_id
                self._observe(active, event)
                await self._send(active.client_id, event)
            logger.info("Agent 运行完成，task=%s", active.task_id)
        except asyncio.CancelledError:
            active.state = "cancelled"
            active.cancel_requested = True
            try:
                agent.cancel()
            except Exception as e:
                logger.warning("取消 Agent 失败: %s", e)
        except Exception as e:
            import traceback
            logger.error("Agent 运行出错: %s", e)
            logger.error(traceback.format_exc())
            active.state = "failed"
            active.error = str(e)
            active.stream = None
            err_text = f"任务执行失败: {str(e)[:200]}"
            # 异常兜底也要落盘：否则磁盘状态可能还停在 running，重进历史既看不到失败原因，
            # 历史列表还会一直挂着「进行中」，直到下次重启对账。
            try:
                from backend.agent.main_agent import MainAgent
                MainAgent.record_task_failure(active.task_id, err_text, content=active.content)
            except Exception as save_err:
                logger.warning("写入任务失败状态出错: %s", save_err)
            await self._send(active.client_id, {
                "type": "error",
                "task_id": active.task_id,
                "message": err_text,
            })
        else:
            if active.state not in ("failed", "cancelled"):
                task_status = getattr(getattr(agent, "task", None), "status", None)
                if task_status == "cancelled":
                    active.state = "cancelled"
                elif task_status == "failed":
                    active.state = "failed"
                else:
                    active.state = "completed"
        finally:
            if active.pending_confirm:
                self.manager.forget_confirm(active.client_id,
                                            active.pending_confirm.get("request_id", ""))
                active.pending_confirm = None
            active.pending_question = None
            self._drop_from_running(active)
            active.finished_at = active.finished_at or time.time()
            await self._emit_terminal(active)
            try:
                asyncio.create_task(self._drain_queue())
            except RuntimeError:
                pass

    def _observe(self, active: ActiveTask, event: dict):
        typ = event.get("type")
        if typ == "message_chunk":
            rnd = event.get("round")
            full = event.get("full_text")
            if isinstance(full, str):
                stream = {"round": rnd, "full_text": full}
                if event.get("edit_summary") is not None:
                    stream["edit_summary"] = event.get("edit_summary")
                active.stream = stream
            else:
                prev = active.stream
                if not prev or (rnd is not None and prev.get("round") != rnd):
                    prev = {"round": rnd, "full_text": ""}
                prev["full_text"] = (prev.get("full_text") or "") + (event.get("content") or "")
                active.stream = prev
        elif typ == "task_update":
            status = event.get("status")
            if status == "failed" and active.state != "cancelled":
                active.state = "failed"
                active.stream = None
            elif status == "completed" and active.state not in ("failed", "cancelled"):
                # 收到终态就立刻把运行时快照标成非活跃：否则「任务已完成」事件和
                # 后台协程真正退出之间有一个小窗口，前端此刻拉 /runtime 会看到
                # active=true + 旧流式文本，把已经出来的答案重新挂回「执行中」。
                active.state = "completed"
                active.stream = None
        elif typ == "error":
            active.error = event.get("message")
            # error 也是终态信号：别等生成器退出后再清，否则中间窗口 /runtime 仍报 active+旧流。
            if active.state != "cancelled":
                active.state = "failed"
                active.stream = None

    # ------------------------------------------------------------------ 审批
    def _make_confirm_callback(self, active: ActiveTask):
        async def confirm_callback(tool_name: str, tool_args: dict, description: str) -> bool:
            async with active.confirm_lock:
                return await self._confirm_locked(active, tool_name, tool_args, description)
        return confirm_callback

    async def _confirm_locked(self, active: ActiveTask, tool_name: str, tool_args: dict, description: str) -> bool:
        from backend.api import ws as ws_mod

        rule = ws_mod.confirm_rule(tool_name, tool_args)
        tid = active.task_id
        if tid and ws_mod.session_rule_active(tid, rule):
            await self._send(active.client_id, {
                "type": "tool_auto_allowed",
                "task_id": tid,
                "tool_name": tool_name,
                "rule": rule,
                "rule_label": ws_mod.rule_label(rule),
            })
            return True

        # 本次对话临时放行：全部 / 仅项目内文件 / 仅普通 Shell；极端危险命令仍走人工最后确认
        if tid and ws_mod.task_temp_allow_active(tid):
            scope = ws_mod.task_temp_allow_scope(tid)
            if _temp_scope_allows(scope, tool_name, tool_args, getattr(active, "project_path", None)):
                await self._send(active.client_id, {
                    "type": "tool_auto_allowed",
                    "task_id": tid,
                    "tool_name": tool_name,
                    "rule": f"temp:{scope}",
                    "rule_label": TEMP_SCOPE_LABELS.get(scope, "本次对话临时放行"),
                })
                return True

        active.state = "waiting_confirm"
        active.confirm_event.clear()
        request_id = uuid.uuid4().hex[:8]
        active.confirm_result = {
            "confirmed": False,
            "tool_name": tool_name,
            "request_id": request_id,
        }
        payload = {
            "request_id": request_id,
            "task_id": tid,
            "tool_name": tool_name,
            "tool_args": tool_args,
            "description": description,
            "since": time.time(),
            "rule_label": ws_mod.rule_label(rule),
        }
        active.pending_confirm = payload
        self.manager.remember_confirm(active.client_id, payload)
        await self._send(active.client_id, {
            "type": "tool_confirm",
            "task_id": tid,
            "request_id": request_id,
            "tool_name": tool_name,
            "tool_args": tool_args,
            "description": description,
            "rule_label": ws_mod.rule_label(rule),
        })

        try:
            await asyncio.wait_for(active.confirm_event.wait(), timeout=1800)
            res = active.confirm_result or {}
            confirmed = bool(res.get("confirmed", False))
            allow_session = bool(res.get("allow_session"))
            if confirmed and tid:
                remembered = bool(allow_session) or int(
                    getattr(settings, "confirmation_window_minutes", 0) or 0) > 0
                if remembered:
                    ws_mod.remember_session_rule(tid, rule, permanent=bool(allow_session))
                    await self._send(active.client_id, {
                        "type": "tool_rule_added",
                        "task_id": tid,
                        "rule": rule,
                        "rule_label": ws_mod.rule_label(rule),
                    })
            return confirmed
        except asyncio.TimeoutError:
            logger.warning("确认超时: %s (task=%s)", tool_name, tid)
            await self._send(active.client_id, {
                "type": "tool_confirm_expired",
                "task_id": tid,
                "request_id": request_id,
                "tool_name": tool_name,
            })
            return False
        finally:
            active.pending_confirm = None
            self.manager.forget_confirm(active.client_id, request_id)
            if active.state == "waiting_confirm":
                active.state = "running"

    def answer_confirm(self, request_id: Optional[str], confirmed: bool,
                       allow_session: bool = False, tool_name: str = "") -> bool:
        if not request_id:
            return False
        target = None
        for active in list(self.running.values()):
            pc = active.pending_confirm
            if pc and pc.get("request_id") == request_id:
                target = active
                break
        if target is None:
            logger.warning("忽略找不到对应任务的确认响应: %s", request_id)
            return False
        payload = target.pending_confirm or {}
        target.pending_confirm = None
        self.manager.forget_confirm(target.client_id, request_id)
        target.confirm_result = {
            "confirmed": bool(confirmed),
            "allow_session": bool(allow_session),
            "tool_name": tool_name or payload.get("tool_name", ""),
            "request_id": request_id,
        }
        target.confirm_event.set()
        return True

    # ------------------------------------------------------------------ 选项卡片（ask_user）
    def _make_question_callback(self, active: ActiveTask):
        async def question_callback(payload: dict) -> dict:
            async with active.question_lock:
                return await self._question_locked(active, payload or {})
        return question_callback

    async def _question_locked(self, active: ActiveTask, payload: dict) -> dict:
        if active.cancel_requested or active.state == "cancelled":
            return {"request_id": payload.get("question_id") or "",
                    "selected": [], "custom": "", "cancelled": True}
        options: list[dict] = []
        for opt in payload.get("options") or []:
            if isinstance(opt, str):
                label, desc = opt.strip(), ""
            elif isinstance(opt, dict):
                label = str(opt.get("label") or "").strip()
                desc = str(opt.get("description") or "").strip()
            else:
                continue
            if label:
                options.append({"label": label[:40], "description": desc[:80]})
        request_id = str(payload.get("question_id") or uuid.uuid4().hex[:10])
        qpayload = {
            "request_id": request_id,
            "task_id": active.task_id,
            "question": str(payload.get("question") or "").strip()[:300],
            "header": str(payload.get("header") or "").strip()[:40],
            "options": options[:6],
            "multi_select": bool(payload.get("multi_select")),
            "allow_custom": payload.get("allow_custom", True) is not False,
            "since": time.time(),
        }
        active.state = "waiting_question"
        active.question_event.clear()
        active.question_result = {}
        active.pending_question = qpayload
        await self._send(active.client_id, {"type": "user_question", **qpayload})

        try:
            await asyncio.wait_for(active.question_event.wait(), timeout=QUESTION_TIMEOUT)
            res = dict(active.question_result or {})
            res.setdefault("request_id", request_id)
            res["answered"] = True
            return res
        except asyncio.TimeoutError:
            logger.warning("选项等待超时: task=%s request=%s", active.task_id, request_id)
            await self._send(active.client_id, {
                "type": "user_question_expired",
                "task_id": active.task_id,
                "request_id": request_id,
            })
            return {"request_id": request_id, "selected": [], "custom": "", "expired": True}
        finally:
            pq = active.pending_question
            if pq and pq.get("request_id") == request_id:
                active.pending_question = None
            if active.state == "waiting_question":
                active.state = "running"

    async def answer_question(self, request_id: Optional[str], selected: Optional[list] = None,
                              custom: str = "", task_id: Optional[str] = None,
                              skipped: bool = False) -> bool:
        if not request_id:
            return False
        target = None
        for active in list(self.running.values()):
            pq = active.pending_question
            if pq and pq.get("request_id") == request_id:
                if task_id and task_id != active.task_id:
                    continue
                target = active
                break
        if target is None:
            logger.warning("忽略找不到对应任务的选项回答: %s", request_id)
            return False

        picked: list[str] = []
        for item in selected or []:
            s = str(item).strip()
            if s and s not in picked:
                picked.append(s)
        picked = picked[:6]
        custom_text = str(custom or "").strip()[:200]
        skipped_flag = bool(skipped)
        if skipped_flag:
            picked = []
            custom_text = ""
        elif not picked and not custom_text:
            return False

        payload = dict(target.pending_question or {})
        target.pending_question = None
        target.question_result = {
            "request_id": request_id,
            "selected": picked,
            "custom": custom_text,
            "skipped": skipped_flag,
            "answered": True,
        }
        if target.state == "waiting_question":
            target.state = "running"
        target.question_event.set()
        await self._send(target.client_id, {
            "type": "user_question_answered",
            "task_id": target.task_id,
            "request_id": request_id,
            "selected": picked,
            "custom": custom_text,
            "skipped": skipped_flag,
            "question": payload.get("question", ""),
        })
        return True

    # ------------------------------------------------------------------ 控制
    def _find_for_client(self, client_id: str, task_id: Optional[str] = None) -> Optional[ActiveTask]:
        if task_id:
            active = self.get(task_id)
            if active and active.client_id == client_id and active.state in LIVE_STATES:
                return active
            return None
        return self.latest_live(client_id)

    async def cancel(self, client_id: str, task_id: Optional[str] = None) -> bool:
        active = self._find_for_client(client_id, task_id)
        if active is None:
            if task_id:
                # 任务可能已经收尾了，仍然回一个取消回执，避免前端停止态悬着
                await self._send(client_id, {
                    "type": "task_cancelled",
                    "task_id": task_id,
                    "message": "任务已取消",
                })
            return False
        if active.state == "queued":
            self._drop_from_running(active)
            active.state = "cancelled"
            active.cancel_requested = True
            active.finished_at = time.time()
            if active.pending_confirm:
                self.manager.forget_confirm(active.client_id,
                                            active.pending_confirm.get("request_id", ""))
                active.pending_confirm = None
            active.pending_question = None
            await self._emit_terminal(active)
            return True

        active.cancel_requested = True
        # 先落终态/清槽位：任务可能还没真正开始执行，cancel() 后它的 finally 不一定会跑，
        # 不能把「已取消」和释放并发槽押在后台协程的清理时机上。
        active.state = "cancelled"
        active.finished_at = time.time()
        active.stream = None
        if active.pending_confirm:
            self.manager.forget_confirm(active.client_id,
                                        active.pending_confirm.get("request_id", ""))
            active.pending_confirm = None
        active.pending_question = None
        self._drop_from_running(active)
        try:
            if active.agent is not None:
                active.agent.cancel()
        except Exception as e:
            logger.warning("取消 Agent 失败: %s", e)
        job = active.job
        if job and not job.done():
            job.cancel()
        await self._emit_terminal(active)
        try:
            asyncio.create_task(self._drain_queue())
        except RuntimeError:
            pass
        return True

    async def cancel_task_by_id(self, task_id: str) -> bool:
        """内部使用：不按 client_id 过滤，直接取消某个 task（删对话时调用）。"""
        active = self.get(task_id)
        if active is None or active.state not in LIVE_STATES:
            return False
        return await self.cancel(active.client_id, active.task_id)

    async def pause_or_resume(self, client_id: str, task_id: Optional[str], pause: bool) -> bool:
        active = self._find_for_client(client_id, task_id)
        if active is None or active.agent is None:
            return False
        try:
            if pause:
                active.agent.pause()
            else:
                active.agent.resume()
        except Exception as e:
            logger.warning("暂停/继续任务失败: %s", e)
            return False
        await self._send(client_id, {
            "type": "task_paused" if pause else "task_resumed",
            "task_id": active.task_id,
            "message": "任务已暂停" if pause else "任务已继续",
        })
        return True

    async def cancel_client_tasks(self, client_id: str, reason: str = "连接已断开"):
        """continue_on_disconnect=False 时使用：只取消这个客户端名下的任务。"""
        for active in list(self.running.values()):
            if active.client_id == client_id and active.state in LIVE_STATES:
                await self.cancel(client_id, active.task_id)