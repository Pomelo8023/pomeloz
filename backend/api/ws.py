"""
WebSocket API - 流式输出 + L1 传输层断点续传

WebSocket 只负责收发事件（多路复用），任务生命周期由 task_center 按 task_id 管理：
切后台、断线、切换对话都不会杀掉任务；每条任务事件都带 task_id，前端按对话路由。
"""
import asyncio
import json
import logging
import time
import uuid
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, Query

from backend.agent.backends import AgentBackend, create_backend
from backend.agent.attachments import save_upload, ref_to_path
from backend.config.settings import settings
from backend.api.task_center import ActiveTask, TaskCenter

logger = logging.getLogger(__name__)

router = APIRouter()


class ConnectionManager:
    """连接管理器 - 管理所有 WebSocket 连接"""

    def __init__(self):
        self.active_connections: dict[str, WebSocket] = {}
        self.message_queues: dict[str, list[dict]] = {}  # 每个连接的消息队列（用于补发）
        self.seq_counters: dict[str, int] = {}  # 每个连接的 seq 计数器
        # 还没答复的审批：一个 client 可能同时挂多个对话的审批，key 为 client_id:request_id
        self.pending_confirms: dict[str, dict] = {}

    def _confirm_keys_for(self, client_id: str) -> list[str]:
        prefix = f"{client_id}:"
        return [k for k in list(self.pending_confirms) if k == client_id or k.startswith(prefix)]

    def remember_confirm(self, client_id: str, payload: dict):
        rid = str(payload.get("request_id") or "")
        key = f"{client_id}:{rid}" if rid else client_id
        self.pending_confirms[key] = payload

    def forget_confirm(self, client_id: str, request_id: str = ""):
        if not request_id:
            for k in self._confirm_keys_for(client_id):
                self.pending_confirms.pop(k, None)
            return
        for k in self._confirm_keys_for(client_id):
            cur = self.pending_confirms.get(k)
            if k == f"{client_id}:{request_id}" or (cur and cur.get("request_id") == request_id):
                self.pending_confirms.pop(k, None)

    async def resend_pending_confirm(self, client_id: str):
        for key in self._confirm_keys_for(client_id):
            cur = self.pending_confirms.get(key)
            if not cur:
                continue
            msg = dict(cur)
            msg["type"] = "tool_confirm"
            msg["resumed"] = True
            await self.send_message(client_id, msg)

    async def connect(self, websocket: WebSocket, client_id: str):
        await websocket.accept()
        self.active_connections[client_id] = websocket
        if client_id not in self.message_queues:
            self.message_queues[client_id] = []
        if client_id not in self.seq_counters:
            self.seq_counters[client_id] = 0

    def disconnect(self, client_id: str, websocket: Optional[WebSocket] = None):
        # 重连时旧连接可能比新连接晚收到 close：只允许移除"自己"那条连接，
        # 否则会把刚连上的新 WebSocket 从 active_connections 里踢掉。
        if websocket is not None and self.active_connections.get(client_id) is not websocket:
            return
        self.active_connections.pop(client_id, None)
        # 手机息屏一天能连断几十次，断开的连接不能把补发队列永远留在内存里。
        # 但也不能立刻清：刚断开就重连（切网最典型）还得靠它补发，
        # 所以先挂一个延迟清理，期间人回来了就自动作废。
        try:
            asyncio.create_task(self._drop_idle_later(client_id))
        except RuntimeError:
            # 没有运行中的事件循环（测试里直接调用）时忽略，不影响功能
            pass

    async def _drop_idle_later(self, client_id: str, delay: float = 300):
        """断开 5 分钟后还没回来、也没在跑任务，就把这个 client 的补发队列清掉。

        待审批（pending_confirms）故意不清：审批最长等 30 分钟，人 6 分钟后回来
        还得能接着点；那条记录由 forget_confirm 在答复/超时时收走。
        """
        await asyncio.sleep(delay)
        if client_id in self.active_connections:
            return
        if any(a.client_id == client_id and a.state in ("queued", "running", "waiting_confirm", "waiting_question")
               for a in list(task_center.running.values())):
            return
        self.message_queues.pop(client_id, None)

    async def send_message(self, client_id: str, message: dict):
        """发送消息 - 带 seq 序号"""
        if client_id not in self.seq_counters:
            self.seq_counters[client_id] = 0

        self.seq_counters[client_id] += 1
        seq = self.seq_counters[client_id]
        message["seq"] = seq
        message["timestamp"] = time.time()

        # 存入队列（最多保留 1000 条）
        if client_id not in self.message_queues:
            self.message_queues[client_id] = []
        self.message_queues[client_id].append(message)
        if len(self.message_queues[client_id]) > 1000:
            self.message_queues[client_id] = self.message_queues[client_id][-1000:]

        # 发送
        ws = self.active_connections.get(client_id)
        if ws:
            try:
                await ws.send_json(message)
                logger.debug(f"已发送消息到 {client_id}: type={message.get('type')}")
            except Exception as e:
                logger.error(f"发送失败: {e}")

    async def resend_missing(self, client_id: str, last_seq: int):
        """补发缺失的消息（L1 传输层断点续传）"""
        queue = self.message_queues.get(client_id, [])
        missing = [m for m in queue if m["seq"] > last_seq]
        if not missing:
            return
        # 队列只留最近 1000 条。离线太久时中间那段已经不在队列里了，
        # 必须明确告诉前端"这里断档了"，否则用户会以为 AI 只回了这几句。
        if missing[0]["seq"] > last_seq + 1:
            ws = self.active_connections.get(client_id)
            if ws:
                try:
                    await ws.send_json({
                        "type": "history_gap",
                        "from": last_seq + 1,
                        "to": missing[0]["seq"] - 1,
                    })
                except Exception as e:
                    logger.error(f"补发断档提示失败: {e}")
        for msg in missing:
            ws = self.active_connections.get(client_id)
            if ws:
                try:
                    await ws.send_json(msg)
                except Exception as e:
                    logger.error(f"补发失败: {e}")


manager = ConnectionManager()

# "本次对话都允许"记住的规则：{(task_id, rule)}。
# 作用域是**整个对话**，不是一轮任务：一批任务里往往连着几十条同类命令，
# 每轮任务结束时把规则清掉，用户就会觉得"点了本次都允许，怎么还在问"。
# 只有删除对话、手动撤销、后端重启才会清（重启即失效是刻意的，安全侧兜底）。
SESSION_ALLOW: set[tuple[str, str]] = set()
# 带时限的放行：confirmation_window_minutes > 0 时，用户点过一次"允许"，
# 同一条规则在 N 分钟内不再问。不在这个表里的规则 = 本对话内永久放行。
SESSION_ALLOW_UNTIL: dict[tuple[str, str], float] = {}
# 每个对话记了哪些规则（有序），超过上限时淘汰最早的那条，别让表无限长
SESSION_ALLOW_ORDER: dict[str, list[str]] = {}
MAX_RULES_PER_TASK = 100

# 「本次对话临时放行」：仅对当前 task_id（即当前对话）生效，不改全局 settings，
# 只存在内存里，后端重启 / 删除对话 / 手动关闭后恢复原档位。
# value = "all" | "file_ops" | "shell"（file_ops/shell 只覆盖对应类别的普通操作）
TEMP_ALLOW_TASKS: dict[str, str] = {}
TEMP_ALLOW_SCOPES = {"all", "file_ops", "shell"}


def set_task_temp_allow(task_id: str, enabled: bool = True, scope: str = "all") -> None:
    tid = str(task_id or "").strip()
    if not tid:
        return
    if enabled:
        sc = str(scope or "all")
        if sc not in TEMP_ALLOW_SCOPES:
            sc = "all"
        TEMP_ALLOW_TASKS[tid] = sc
    else:
        TEMP_ALLOW_TASKS.pop(tid, None)


def task_temp_allow_scope(task_id: str) -> str:
    """返回该对话当前的临时放行范围；没开返回空字符串。"""
    if not task_id:
        return ""
    return TEMP_ALLOW_TASKS.get(str(task_id), "")


def task_temp_allow_active(task_id: str) -> bool:
    return bool(task_temp_allow_scope(task_id))


def session_rule_active(task_id: str, rule: str) -> bool:
    """这条规则现在还算不算"已经放行"。过期的当场清掉。"""
    key = (task_id, rule)
    if key not in SESSION_ALLOW:
        return False
    until = SESSION_ALLOW_UNTIL.get(key)
    if until is None or time.time() <= until:
        return True
    SESSION_ALLOW.discard(key)
    SESSION_ALLOW_UNTIL.pop(key, None)
    _forget_rule_order(task_id, rule)
    return False


def _forget_rule_order(task_id: str, rule: str) -> None:
    order = SESSION_ALLOW_ORDER.get(task_id)
    if not order:
        return
    try:
        order.remove(rule)
    except ValueError:
        pass
    if not order:
        SESSION_ALLOW_ORDER.pop(task_id, None)


def remember_session_rule(task_id: str, rule: str, permanent: bool = True) -> None:
    """记下一条放行规则。permanent=False 时按 confirmation_window_minutes 过期。"""
    key = (task_id, rule)
    SESSION_ALLOW.add(key)
    order = SESSION_ALLOW_ORDER.setdefault(task_id, [])
    if rule not in order:
        order.append(rule)
        while len(order) > MAX_RULES_PER_TASK:
            oldest = order.pop(0)
            SESSION_ALLOW.discard((task_id, oldest))
            SESSION_ALLOW_UNTIL.pop((task_id, oldest), None)
    window = int(getattr(settings, "confirmation_window_minutes", 0) or 0)
    if permanent or window <= 0:
        SESSION_ALLOW_UNTIL.pop(key, None)
    else:
        SESSION_ALLOW_UNTIL[key] = time.time() + window * 60


_SHELL_TOOLS = {"run_command", "shell", "run_shell", "execute_command", "bash", "terminal"}


def confirm_rule(tool_name: str, tool_args: dict) -> str:
    """把一次审批归纳成一条可比对的规则，比如 cmd:git commit

    命令取前 3 个不以 - 开头的词，够具体（npm run build 和 npm run ship 不会混），
    又不至于每换一个参数就重新问一遍。
    """
    if tool_name in _SHELL_TOOLS:
        cmd = str((tool_args or {}).get("command") or "").strip()
        toks = []
        for t in cmd.split():
            # PowerShell 常见写法 "$files = Get-ChildItem ..."：赋值不是命令本身，跳过
            if '=' in t and not t.startswith('-'):
                continue
            if t.startswith('-'):
                break
            toks.append(t)
            if len(toks) >= 3:
                break
        return "cmd:" + " ".join(toks) if toks else f"tool:{tool_name}"
    return f"tool:{tool_name}"


def rule_label(rule: str) -> str:
    """给用户看的人话"""
    if rule.startswith("cmd:"):
        return f"所有以「{rule[4:]}」开头的命令"
    return f"{rule[5:]} 这个工具"


def clear_session_rules(task_id):
    for k in [k for k in SESSION_ALLOW if k[0] == task_id]:
        SESSION_ALLOW.discard(k)
        SESSION_ALLOW_UNTIL.pop(k, None)
    SESSION_ALLOW_ORDER.pop(task_id, None)
    TEMP_ALLOW_TASKS.pop(str(task_id), None)
    # 顺手清掉已经过期的，别让表一直长
    now = time.time()
    for k in [k for k, until in SESSION_ALLOW_UNTIL.items() if until < now]:
        SESSION_ALLOW_UNTIL.pop(k, None)
        SESSION_ALLOW.discard(k)


# 任务中心：按 task_id 管理所有任务，放在连接之外，断线/切对话都不影响。
task_center = TaskCenter(manager=manager)
# 兼容旧代码/调试的别名（按 task_id 索引，不再是 client_id）
RUNNING_TASKS: dict[str, ActiveTask] = task_center.running
TASK_QUEUE: list[str] = task_center.queue


def get_runtime_snapshot(task_id: str) -> Optional[dict]:
    return task_center.snapshot(task_id)


def live_task_dict(task_id: str) -> Optional[dict]:
    return task_center.live_task_dict(task_id)


def active_task_statuses() -> dict[str, str]:
    return task_center.active_statuses()


# 同一条消息的重试幂等表：HTTP 发送超时后前端用同一个 message_id 重试，
# 这里只允许启动一次任务（缓存只保留最近 500 条，够覆盖网络重试窗口）。
_MESSAGE_ACKS: dict[str, dict] = {}
_MESSAGE_ACK_ORDER: list[str] = []
_MESSAGE_ACK_LIMIT = 500
_USER_MESSAGE_LOCK = asyncio.Lock()


def _remember_message_ack(key: str, ack: dict) -> None:
    if key not in _MESSAGE_ACKS:
        _MESSAGE_ACK_ORDER.append(key)
    _MESSAGE_ACKS[key] = ack
    while len(_MESSAGE_ACK_ORDER) > _MESSAGE_ACK_LIMIT:
        old = _MESSAGE_ACK_ORDER.pop(0)
        _MESSAGE_ACKS.pop(old, None)


async def handle_user_message(client_id: str, message: dict) -> dict:
    """提交一条用户消息（HTTP 发送接口和旧 WebSocket 发送共用）。

    返回 ``{ok, task_id, message_id, status, ...}``；同一 client_id + message_id
    重复提交时直接返回第一次的结果，不会重复创建任务。
    """
    task_id = message.get("task_id") or None
    if task_id is not None:
        task_id = str(task_id)
        if any(ch in task_id for ch in ("/", "\\", "..")):
            return {"ok": False, "task_id": task_id, "error": "非法的对话编号，请新建对话后重试。"}

    message_id = str(message.get("message_id") or uuid.uuid4())
    cache_key = f"{client_id}:{message_id}"
    async with _USER_MESSAGE_LOCK:
        cached = _MESSAGE_ACKS.get(cache_key)
        if cached:
            return {**cached, "duplicate": True}

        content = str(message.get("content") or "")
        project_path_str = message.get("project_path")
        # 对话一旦创建就固定自己的项目目录：续聊/跨项目打开历史时，不能被前端当前项目串台
        if task_id:
            try:
                from backend.agent.main_agent import MainAgent
                existing = MainAgent.load_task(task_id)
                saved_path = (existing or {}).get("project_path")
                if saved_path:
                    project_path_str = saved_path
            except Exception:
                pass
        project_path = Path(project_path_str) if project_path_str else None
        deep_thinking = bool(message.get("deep_thinking", False))
        web_search_enabled = bool(message.get("web_search", False))

        # 图片附件：前端传 data URL，这里落盘成 pomeloz://uploads/xxx 轻引用
        image_refs: list[str] = []
        for img in (message.get("images") or [])[:4]:
            data_url = img.get("data") if isinstance(img, dict) else img
            if not isinstance(data_url, str):
                continue
            # 已经是我们自己的轻引用（续聊/重发历史图）就直接用，别再丢一次
            if data_url.startswith("pomeloz://uploads/") and ref_to_path(data_url):
                if data_url not in image_refs:
                    image_refs.append(data_url)
                continue
            ref = save_upload(data_url, name=(img.get("name") if isinstance(img, dict) else "") or "")
            if ref:
                image_refs.append(ref)
        if image_refs and not content.strip():
            content = "看下这张图"

        if not content.strip():
            return {"ok": False, "task_id": task_id, "message_id": message_id, "error": "消息内容为空"}

        logger.info(
            f"收到用户消息: {content[:50]}... (深度思考: {deep_thinking}, 联网搜索: {web_search_enabled}, "
            f"图片: {len(image_refs)}, task={task_id}, message={message_id})"
        )

        try:
            active, err = await task_center.submit(
                client_id=client_id,
                requested_task_id=task_id,
                content=content,
                project_path=project_path,
                deep_thinking=deep_thinking,
                web_search_enabled=web_search_enabled,
                images=image_refs,
            )
        except Exception as e:
            import traceback
            logger.error(f"启动 Agent 出错: {str(e)}")
            logger.error(traceback.format_exc())
            return {
                "ok": False,
                "task_id": task_id,
                "message_id": message_id,
                "error": f"启动 Agent 出错: {str(e)[:200]}",
            }

        if err:
            return {"ok": False, "task_id": task_id, "message_id": message_id, "error": err}

        ack = {
            "ok": True,
            "status": "accepted",
            "task_id": active.task_id if active is not None else (task_id or ""),
            "message_id": message_id,
            "state": getattr(active, "state", "running"),
        }
        _remember_message_ack(cache_key, ack)
        return ack


@router.websocket("/ws")
async def websocket_endpoint(
    websocket: WebSocket,
    client_id: str = Query("default"),
    last_seq: int = Query(0),
    token: str = Query(None),
):
    """
    WebSocket 端点
    client_id: 客户端标识（用于多设备）
    last_seq: 客户端最后收到的消息序号（用于断点续传）
    token: 配对 token（未配对直接拒绝，否则同网段任何设备都能下发任务）
    """
    from backend.api.auth import verify_websocket_token
    if not await verify_websocket_token(websocket, token):
        return

    await manager.connect(websocket, client_id)

    # 补发缺失的消息
    if last_seq > 0:
        await manager.resend_missing(client_id, last_seq)

    # 断了网但审批还挂着的，重新弹给用户，不然他只能等到超时
    await manager.resend_pending_confirm(client_id)

    # 发送连接确认（顺带告诉前端这个客户端名下还有哪些任务在跑/排队）
    active_tasks = [
        {"task_id": a.task_id, "state": a.state, "queued": a.state == "queued"}
        for a in list(task_center.running.values())
        if a.client_id == client_id
    ]
    await manager.send_message(client_id, {
        "type": "connected",
        "client_id": client_id,
        "current_seq": manager.seq_counters.get(client_id, 0),
        "active_tasks": active_tasks,
    })

    # 断线/切后台期间可能正好有任务在等用户选选项：重连后补发，选项卡片不会丢
    for active in list(task_center.running.values()):
        if active.client_id == client_id and active.pending_question:
            resumed = dict(active.pending_question)
            resumed["type"] = "user_question"
            resumed["resumed"] = True
            await manager.send_message(client_id, resumed)

    # 心跳计数器
    missed_pongs = 0

    async def heartbeat():
        """每15秒发ping保活，前端超过约45秒收不到任何帧会主动重连"""
        while True:
            await asyncio.sleep(15)
            try:
                await websocket.send_json({"type": "ping"})
            except Exception:
                return

    hb_task = asyncio.create_task(heartbeat())

    try:
        while True:
            try:
                data = await asyncio.wait_for(websocket.receive_text(), timeout=30)
            except asyncio.TimeoutError:
                continue
            try:
                message = json.loads(data)
            except json.JSONDecodeError:
                continue

            msg_type = message.get("type", "")

            if msg_type == "pong":
                missed_pongs = 0
                continue

            if msg_type == "ping":
                await websocket.send_json({"type": "pong"})
                continue

            if msg_type == "tool_confirm_response":
                # 用户对危险操作的确认响应：按 request_id 找到对应任务（可能是另一个对话）
                req_id = message.get("request_id")
                confirmed = bool(message.get("confirmed", False))
                tool_name = message.get("tool_name", "")
                ok = task_center.answer_confirm(
                    req_id,
                    confirmed,
                    allow_session=bool(message.get("allow_session")),
                    tool_name=tool_name,
                )
                if ok:
                    logger.info(f"收到确认响应: {tool_name} = {confirmed} (request_id={req_id})")
                continue

            if msg_type == "user_question_answer":
                req_id = message.get("request_id")
                task_id = message.get("task_id")
                selected = message.get("selected")
                if not isinstance(selected, list):
                    selected = []
                ok = await task_center.answer_question(
                    req_id,
                    selected=selected,
                    custom=str(message.get("custom") or ""),
                    task_id=task_id,
                    skipped=bool(message.get("skipped", False)),
                )
                if ok:
                    logger.info(f"收到选项回答: request_id={req_id}, task={task_id}")
                else:
                    await manager.send_message(client_id, {
                        "type": "user_question_expired",
                        "task_id": task_id,
                        "request_id": req_id,
                    })
                continue

            if msg_type == "user_message":
                # 旧 WebSocket 发送入口（保留兼容）；新前端走 HTTP POST，有确认和重试
                result = await handle_user_message(client_id, message)
                if not result.get("ok"):
                    await manager.send_message(client_id, {
                        "type": "error",
                        "task_id": message.get("task_id"),
                        "message": result.get("error") or "消息发送失败",
                    })
                continue

            elif msg_type == "pause":
                await task_center.pause_or_resume(client_id, message.get("task_id"), True)

            elif msg_type == "resume":
                await task_center.pause_or_resume(client_id, message.get("task_id"), False)

            elif msg_type == "cancel":
                await task_center.cancel(client_id, message.get("task_id"))

    except WebSocketDisconnect:
        manager.disconnect(client_id, websocket)
    except Exception as e:
        await manager.send_message(client_id, {
            "type": "error",
            "message": f"WebSocket 错误: {str(e)[:200]}",
        })
        manager.disconnect(client_id, websocket)
    finally:
        # 心跳一定收掉。
        hb_task.cancel()
        # 任务默认不取消：手机息屏/切网/切后台会让 WS 断开，但任务该继续跑完并落盘，
        # 用户重连后用 task_id 拉回历史即可。
        # continue_on_disconnect=False 时反过来：人走了就把这个客户端名下的任务停掉
        # （省算力、避免无人看管的自动执行）。有另一个新连接在线时不误杀。
        if not getattr(settings, "continue_on_disconnect", True):
            if manager.active_connections.get(client_id) in (None, websocket):
                try:
                    await task_center.cancel_client_tasks(client_id)
                except Exception as e:
                    logger.warning("断开连接取消任务失败: %s", e)