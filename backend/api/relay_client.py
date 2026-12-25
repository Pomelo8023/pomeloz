"""
PomeloZ Relay Client
====================
后端启动时主动连 relay server，让手机在外网也能连。
"""
from __future__ import annotations

import asyncio
import json
import logging
import uuid
from collections import deque
from typing import Optional

import websockets

from backend.config.settings import settings

logger = logging.getLogger("relay_client")

_relay_task: Optional[asyncio.Task] = None
_ws: Optional[websockets.WebSocketClientProtocol] = None

# 远程确认：一次只问一个。以前这里是模块级单例 _confirm_event / _confirm_result，
# 两个任务同时跑会把对方的确认结果顶掉（点了"允许"落到另一个请求上），
# 也没有 request_id 校验。改成锁 + 待确认槽位 + id 匹配。
_confirm_lock: Optional[asyncio.Lock] = None
_pending_confirm: Optional[dict] = None
# 正在跑的任务，收到 cancel 时统一取消
_running: set[asyncio.Task] = set()
# 当前在跑的 agent，用来给它的一次审批找到所属对话（task_id）
_current_agent = None

# 断线期间只留"终态"事件：流式 token 丢了还能从 /api/tasks/{id} 把历史拉回来，
# 但 agent_finished / 审批请求丢了，手机端会永远停在"生成中"，或者一个弹窗等不到人。
# 所以这里不缓存 token，只缓存会让 UI 状态卡死的那几类。
_OUTBOX_TYPES = {"task_end", "agent_finished", "error", "tool_confirm",
                 "tool_confirm_expired", "task_cancelled"}
_outbox: deque = deque(maxlen=50)


def _lock() -> asyncio.Lock:
    global _confirm_lock
    if _confirm_lock is None:
        _confirm_lock = asyncio.Lock()
    return _confirm_lock


async def _remote_confirm(tool_name: str, tool_args: dict, description: str,
                          agent=None) -> bool:
    """通过 relay 发确认请求给手机，等回复。串行，且只认自己的 request_id。

    和本地 WS 用的是同一套"本次对话都允许"规则（backend.api.ws.SESSION_ALLOW）：
    外网走 relay、内网走 WS，同一台机器同一个进程，规则必须共享，
    否则手机在公司用 WiFi 点过"本次都允许"，切到 4G 又从头问一遍。
    """
    from backend.api.ws import (
        confirm_rule, remember_session_rule, rule_label, session_rule_active,
    )

    global _pending_confirm
    async with _lock():
        request_id = uuid.uuid4().hex[:8]
        rule = confirm_rule(tool_name, tool_args)
        # 优先用调用方传进来的 agent：并发多任务时模块级 _current_agent 会指错人，
        # 规则就记到别的对话上，表现出来还是"点了还在问"。
        owner = agent if agent is not None else _current_agent
        task_id = getattr(getattr(owner, "task", None), "id", None)

        if task_id and session_rule_active(task_id, rule):
            await send_to_phone({
                "type": "tool_auto_allowed",
                "task_id": task_id,
                "tool_name": tool_name,
                "rule": rule,
                "rule_label": rule_label(rule),
            })
            return True

        event = asyncio.Event()
        holder = {"confirmed": False, "allow_session": False}
        _pending_confirm = {"request_id": request_id, "event": event, "holder": holder}
        try:
            await send_to_phone({
                "type": "tool_confirm",
                "request_id": request_id,
                "task_id": task_id,
                "tool_name": tool_name,
                "tool_args": tool_args,
                "description": description,
                "rule_label": rule_label(rule),
            })
            try:
                await asyncio.wait_for(event.wait(), timeout=1800)
            except asyncio.TimeoutError:
                logger.warning(f"[relay] 确认超时: {tool_name}")
                await send_to_phone({
                    "type": "tool_confirm_expired",
                    "request_id": request_id,
                    "tool_name": tool_name,
                })
                return False
            confirmed = bool(holder["confirmed"])
            if confirmed and task_id:
                allow_session = bool(holder.get("allow_session"))
                window = int(getattr(settings, "confirmation_window_minutes", 0) or 0)
                if allow_session or window > 0:
                    remember_session_rule(task_id, rule, permanent=allow_session)
                    await send_to_phone({
                        "type": "tool_rule_added",
                        "task_id": task_id,
                        "rule": rule,
                        "rule_label": rule_label(rule),
                    })
            return confirmed
        finally:
            _pending_confirm = None


async def _handle_phone_message(raw: str):
    from backend.agent.backends import create_backend

    try:
        message = json.loads(raw)
    except json.JSONDecodeError:
        return

    msg_type = message.get("type", "")

    if msg_type == "tool_confirm_response":
        pend = _pending_confirm
        if not pend:
            logger.warning("[relay] 收到确认回复但没有待确认请求，忽略")
            return
        rid = message.get("request_id")
        if rid and rid != pend["request_id"]:
            logger.warning(f"[relay] 确认回复的 request_id 不匹配（{rid}≠{pend['request_id']}），忽略")
            return
        pend["holder"]["confirmed"] = bool(message.get("confirmed", False))
        pend["holder"]["allow_session"] = bool(message.get("allow_session"))
        pend["event"].set()
        return

    if msg_type == "cancel":
        for t in list(_running):
            if not t.done():
                t.cancel()
        _running.clear()
        await send_to_phone({"type": "task_cancelled", "message": "任务已取消"})
        return

    if msg_type == "user_message":
        content = message.get("content", "")
        project_path_str = message.get("project_path")
        from pathlib import Path
        project_path = Path(project_path_str) if project_path_str else None
        task_id = message.get("task_id")
        deep_thinking = message.get("deep_thinking", False)

        if not content:
            return
        logger.info(f"[relay] 收到远程消息: {content[:50]}...")

        async def _run():
            global _current_agent
            holder: dict = {}

            async def _cb(tool_name, tool_args, description):
                return await _remote_confirm(tool_name, tool_args, description,
                                             agent=holder.get("agent"))

            agent = create_backend(project_path=project_path, confirm_callback=_cb)
            holder["agent"] = agent
            _current_agent = agent
            try:
                async for event in agent.run(content, task_id=task_id,
                                             deep_thinking=deep_thinking):
                    await send_to_phone(event)
            except Exception as e:
                await send_to_phone({"type": "error", "message": str(e)[:200]})
            finally:
                await send_to_phone({"type": "agent_finished"})

        t = asyncio.ensure_future(_run())
        _running.add(t)
        t.add_done_callback(_running.discard)


async def send_to_phone(event: dict):
    if _ws and not _ws.closed:
        try:
            await _ws.send(json.dumps(event, ensure_ascii=False))
            return
        except Exception as e:
            logger.warning(f"[relay] 发送失败: {e}")
    # 没连上：终态事件排队，等重连后补发；流式 token 直接丢（历史接口能拉回来）
    if event.get("type") in _OUTBOX_TYPES:
        _outbox.append(event)


async def _flush_outbox():
    """重连后把断线期间攒下的终态事件补发出去。发失败就留着，不无限重试。"""
    if not _outbox:
        return
    logger.info(f"[relay] 补发断线期间的 {len(_outbox)} 条终态事件")
    while _outbox:
        ev = _outbox[0]
        if not (_ws and not _ws.closed):
            return
        try:
            await _ws.send(json.dumps(ev, ensure_ascii=False))
            _outbox.popleft()
        except Exception as e:
            logger.warning(f"[relay] 补发失败，保留待下次重连: {e}")
            return


async def _connect_loop():
    relay_url = settings.relay_url.rstrip("/")
    agent_id = settings.agent_id
    token = settings.relay_token
    url = f"{relay_url}/ws/agent?token={token}&agent_id={agent_id}"

    while True:
        try:
            logger.info(f"[relay] 连接中: {relay_url} ...")
            async with websockets.connect(url) as ws:
                global _ws
                _ws = ws
                logger.info(f"[relay] 已连接! agent_id={agent_id}")
                await ws.send(json.dumps({"type": "connected", "agent_id": agent_id}))
                await _flush_outbox()
                async for raw in ws:
                    await _handle_phone_message(raw)
        except Exception as e:
            logger.warning(f"[relay] 断开: {e}，5秒后重连...")
            await asyncio.sleep(5)


def start_relay_client():
    if not settings.relay_url:
        logger.info("[relay] 未配置 relay_url，不启用")
        return
    global _relay_task
    _relay_task = asyncio.create_task(_connect_loop())
    logger.info(f"[relay] 已启动，agent_id={settings.agent_id}")


def stop_relay_client():
    if _relay_task:
        _relay_task.cancel()
