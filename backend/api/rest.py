"""REST API 路由"""
import json
import logging
import time
from fastapi import APIRouter, HTTPException
import re
_TASK_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")

def _validate_task_id(task_id: str):
    if not _TASK_ID_RE.match(task_id):
        raise HTTPException(status_code=400, detail="非法 task_id")
from pydantic import BaseModel
from pathlib import Path
from typing import Optional

from backend import __version__
from backend.llm.registry import registry
from backend.agent.main_agent import MainAgent
from backend.memory.store import memory_store
from backend.safety.whitelist import safety_manager
from backend.config.settings import settings, SAFETY_PRESETS, apply_safety_preset

logger = logging.getLogger(__name__)

router = APIRouter()


class HealthResponse(BaseModel):
    status: str
    version: str
    mode: str


@router.get("/health", response_model=HealthResponse)
async def health():
    """健康检查"""
    return HealthResponse(
        status="ok",
        version=__version__,
        mode=settings.mode,
    )

@router.get("/status")
async def backend_status():
    return {
        "agent_backend": settings.agent_backend,
        "relay_enabled": bool(settings.relay_url),
        "agent_id": settings.agent_id,
    }


_SETTINGS_FIELDS = [
    "safety_level",
    "safety_level_configured",
    "auto_approve_read_only",
    "auto_approve_file_ops",
    "auto_approve_shell",
    "confirmation_window_minutes",
    "auto_commit",
    "enable_file_tools",
    "enable_shell_tools",
    "enable_git_tools",
    "long_term_memory",
    "project_memory",
    "update_manifest_url",
]


@router.get("/settings")
async def get_settings():
    """读取界面设置（安全等级、自动批准、工具开关等）"""
    return {k: getattr(settings, k, None) for k in _SETTINGS_FIELDS}


@router.post("/settings")
async def update_settings(body: dict):
    """保存界面设置，写入 config/settings.json 并立即生效"""
    from backend.config.settings import save_settings_overrides

    applied = save_settings_overrides(body)
    if not applied:
        raise HTTPException(status_code=400, detail="没有可保存的字段")
    return {"status": "ok", "applied": applied}


@router.get("/providers")
async def list_providers():
    """列出所有 Provider 状态"""
    providers = registry.list_providers()
    # 获取当前用的是哪个
    current = registry._config.get("routing", {}).get("code_generation", {}).get("primary", "agnes")
    return {"providers": providers, "current": current}


@router.post("/providers/switch")
async def switch_provider(body: dict):
    """切换当前使用的模型"""
    name = body.get("name")
    if not name:
        raise HTTPException(status_code=400, detail="缺少 name")
    registry.set_default_provider(name)
    return {"status": "ok", "current": name}


@router.get("/providers/self-check")
async def providers_self_check():
    """模型配置自检：缺 Key、地址非法、当前模型不可用等问题直接给前端。"""
    return registry.self_check()


@router.post("/providers/reload")
async def reload_providers():
    """重新加载 Provider 配置"""
    registry.reload()
    return {"status": "reloaded", "providers": registry.list_providers()}


@router.get("/tasks")
async def list_tasks(project_path: str = ""):
    """列出任务；带 project_path 时只返回该项目的任务"""
    tasks = MainAgent.list_tasks()
    # 运行中的任务以内存状态为准（刚发消息时磁盘可能还没写，或状态滞后）
    try:
        from backend.api.ws import active_task_statuses
        live = active_task_statuses()
        for t in tasks:
            if t.get("id") in live:
                t["status"] = live[t["id"]]
    except Exception:
        pass
    if project_path:
        import os
        target = os.path.normcase(str(Path(project_path).resolve()))
        tasks = [
            t for t in tasks
            if t.get("project_path") and os.path.normcase(str(Path(t["project_path"]).resolve())) == target
        ]
    return {"tasks": tasks}


@router.get("/tasks/{task_id}")
async def get_task(task_id: str):
    """加载单个任务的完整消息

    events 是后端做续传用的执行流水，占文件三成左右，前端不读，别跟着手机一起传。
    """
    _validate_task_id(task_id)
    task = None
    try:
        from backend.api.ws import live_task_dict
        task = live_task_dict(task_id)
    except Exception:
        task = None
    if task is None:
        task = MainAgent.load_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    if isinstance(task, dict) and "events" in task:
        task = {k: v for k, v in task.items() if k != "events"}
    return {"task": task}


@router.get("/tasks/{task_id}/runtime")
async def get_task_runtime(task_id: str):
    """任务运行时快照：是否还在跑/排队、是否等审批、当前流式回答到哪了。

    断线重连、切后台回来、切换历史对话时，前端先拿它和任务消息校准，再接 WS 增量。
    """
    _validate_task_id(task_id)
    from backend.api.ws import get_runtime_snapshot
    snap = get_runtime_snapshot(task_id)
    if snap is not None:
        snap.pop("client_id", None)
        return snap
    task = MainAgent.load_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    return {
        "task_id": task_id,
        "active": False,
        "state": task.get("status") or "completed",
        "status": task.get("status") or "completed",
        "queued": False,
        "queue_position": 0,
        "pending_confirm": None,
        "pending_question": None,
        "stream": None,
    }


@router.get("/approvals/pending")
async def list_pending_approvals():
    """当前挂着的事（审批 + 选项提问；会话列表和角标用：让用户一眼看到"有事等我"）"""
    from backend.api.ws import manager, task_center

    now = time.time()
    out = []
    for client_id, item in list(manager.pending_confirms.items()):
        out.append({
            "kind": "approval",
            "task_id": item.get("task_id") or "",
            "tool_name": item.get("tool_name") or "",
            "description": (item.get("description") or "")[:200],
            "request_id": item.get("request_id") or "",
            "waited_seconds": int(now - (item.get("since") or now)),
        })
    for active in list(task_center.running.values()):
        pq = getattr(active, "pending_question", None)
        if not pq:
            continue
        out.append({
            "kind": "question",
            "task_id": pq.get("task_id") or getattr(active, "task_id", "") or "",
            "tool_name": "ask_user",
            "description": (pq.get("question") or "")[:200],
            "request_id": pq.get("request_id") or "",
            "waited_seconds": int(now - (pq.get("since") or now)),
        })
    return {"approvals": out, "count": len(out)}


@router.get("/approvals/rules")
async def list_session_rules(task_id: Optional[str] = None):
    """本会话里记住的"别再问"规则，以及是否开启了「本次对话全部允许」"""
    from backend.api.ws import SESSION_ALLOW, rule_label, session_rule_active, task_temp_allow_scope

    temp_scope = task_temp_allow_scope(task_id) if task_id else ""
    scope_labels = {
        "all": "本次对话全部允许",
        "file_ops": "本对话仅允许改文件",
        "shell": "本对话仅允许普通命令",
    }
    items = [
        {"task_id": t, "rule": r, "label": rule_label(r)}
        for (t, r) in list(SESSION_ALLOW)
        if (not task_id or t == task_id) and session_rule_active(t, r)
    ]
    items.sort(key=lambda x: (x["task_id"], x["rule"]))
    return {
        "rules": items,
        "count": len(items),
        "temp_allow": bool(temp_scope),
        "temp_scope": temp_scope,
        "temp_label": scope_labels.get(temp_scope, ""),
    }


class TempAllowRequest(BaseModel):
    task_id: str
    enabled: bool = True
    scope: str = "all"


@router.post("/approvals/temp-allow")
async def set_temp_allow(req: TempAllowRequest):
    """开启/关闭本对话临时放行：只存内存，不改全局安全档位。

    scope: all（全部）/ file_ops（仅项目内文件修改）/ shell（仅普通 Shell 命令）。
    """
    tid = (req.task_id or "").strip()
    if not tid or len(tid) > 128:
        raise HTTPException(status_code=400, detail="缺少有效的对话 ID")
    from backend.api.ws import TEMP_ALLOW_SCOPES, set_task_temp_allow

    scope = (req.scope or "all").strip()
    if req.enabled and scope not in TEMP_ALLOW_SCOPES:
        raise HTTPException(status_code=400, detail=f"未知的临时放行范围: {scope}")
    set_task_temp_allow(tid, bool(req.enabled), scope=scope)
    from backend.api.ws import task_temp_allow_scope
    applied = task_temp_allow_scope(tid)
    return {"status": "ok", "task_id": tid, "enabled": bool(applied), "scope": applied}


@router.delete("/approvals/rules")
async def clear_session_rules_api(task_id: Optional[str] = None):
    """撤销"别再问"：给我重新变成每次都要问"""
    from backend.api.ws import SESSION_ALLOW, SESSION_ALLOW_UNTIL

    removed = 0
    for k in [k for k in list(SESSION_ALLOW) if not task_id or k[0] == task_id]:
        SESSION_ALLOW.discard(k)
        SESSION_ALLOW_UNTIL.pop(k, None)
        removed += 1
    return {"status": "cleared", "removed": removed}


@router.get("/tasks/{task_id}/messages")
async def get_task_messages(task_id: str, before: int = -1, limit: int = 80):
    """分页读取一个对话的消息（手机端只先取最后一屏，往上滚再取）

    before: 取这个下标之前的消息；-1 表示"最后 limit 条"
    """
    _validate_task_id(task_id)
    task = None
    try:
        from backend.api.ws import live_task_dict
        task = live_task_dict(task_id)
    except Exception:
        task = None
    if task is None:
        task = MainAgent.load_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    msgs = task.get("messages") or []
    total = len(msgs)
    limit = max(1, min(int(limit), 200))
    end = total if before is None or before < 0 else max(0, min(int(before), total))
    start = max(0, end - limit)
    return {
        "messages": msgs[start:end],
        "total": total,
        "start": start,
        "end": end,
        "has_more": start > 0,
    }


@router.post("/tasks/{task_id}/messages")
async def post_task_message(task_id: str, payload: dict):
    """发送用户消息（可靠入口）：按 message_id 幂等接收并立即返回确认。

    真正的回答仍由 WebSocket 推送；WebSocket 断了也不影响任务，重连后拉快照即可。
    """
    _validate_task_id(task_id)
    from backend.api.ws import handle_user_message
    data = dict(payload or {})
    data["task_id"] = task_id
    client_id = str(data.get("client_id") or "default")
    result = await handle_user_message(client_id, data)
    if not result.get("ok"):
        raise HTTPException(status_code=409, detail=result.get("error") or "消息发送失败")
    return result


@router.get("/tasks/{task_id}/trace")
async def get_task_trace(task_id: str):
    """任务的运行详情：每次工具调用、耗时、失败原因。"""
    _validate_task_id(task_id)
    from backend.agent.trace import load_trace
    data = load_trace(task_id)
    if not data:
        raise HTTPException(status_code=404, detail="这个任务还没有运行记录")
    return data


@router.get("/tasks/{task_id}/diagnostics")
async def get_task_diagnostics(task_id: str):
    """一键复制的诊断信息：版本、任务状态、耗时、失败原因、模型路由、文件回滚情况。

    不包含对话正文、API Key 或完整文件内容。
    """
    _validate_task_id(task_id)
    from backend import __version__
    from backend.agent.trace import load_trace
    from backend.agent.checkpoints import rollback_info

    task = None
    try:
        from backend.api.ws import live_task_dict
        task = live_task_dict(task_id)
    except Exception:
        task = None
    if task is None:
        task = MainAgent.load_task(task_id)
    trace = load_trace(task_id) or {}
    entries = trace.get("entries") or []
    route = None
    for e in reversed(entries):
        if e.get("mark") == "model_route":
            try:
                route = json.loads(e.get("detail") or "{}")
            except Exception:
                route = None
            break
    messages = (task or {}).get("messages") or []
    diag = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "app": {"name": "PomeloZ", "version": __version__},
        "task": {
            "id": task_id,
            "title": (task or {}).get("title", ""),
            "status": (task or {}).get("status", "unknown"),
            "project_path": (task or {}).get("project_path", ""),
            "message_count": len(messages),
            "updated_at": (task or {}).get("updated_at"),
        },
        "trace_summary": trace.get("summary") or {},
        "model_route": route or {},
        "recent_model_calls": [
            e.get("model_call") for e in entries if e.get("model_call")
        ][-20:],
        "recent_errors": [
            {"tool": e.get("tool"), "error": e.get("error"), "ts": e.get("ts")}
            for e in entries if "tool" in e and not e.get("ok")
        ][-20:],
        "rollback": rollback_info(task_id),
        "environment": {
            "safety_level": settings.safety_level,
            "auto_approve_file_ops": bool(settings.auto_approve_file_ops),
            "auto_approve_shell": bool(settings.auto_approve_shell),
        },
    }
    return diag


@router.get("/providers/route")
async def get_model_route(task_type: str = "code_generation"):
    """当前模型路由说明（主模型、降级链、原因；不含密钥）"""
    return registry.describe_route(task_type)


@router.get("/tasks/{task_id}/checkpoints")
async def get_task_checkpoints(task_id: str):
    """这个任务改文件之前存下的旧版本，以及任务级一键回滚信息。"""
    _validate_task_id(task_id)
    from backend.agent.checkpoints import list_checkpoints, rollback_info
    return {"checkpoints": list_checkpoints(task_id), "rollback": rollback_info(task_id)}


@router.post("/tasks/{task_id}/rollback")
async def rollback_task_files(task_id: str):
    """任务级文件回滚：恢复本任务通过文件工具改过的文件，并删除新建文件。"""
    _validate_task_id(task_id)
    from backend.agent.checkpoints import rollback_task
    result = rollback_task(task_id)
    if not result.get("ok") and not (result.get("restored") or result.get("deleted")):
        raise HTTPException(status_code=400, detail=result.get("error") or result.get("message") or "回滚失败")
    return {"status": "ok" if result.get("ok") else "partial", **result}


@router.post("/tasks/{task_id}/checkpoints/restore")
async def restore_checkpoint(task_id: str, payload: dict):
    """把某个备份还原回原文件。{name: '02_main.py'}"""
    _validate_task_id(task_id)
    name = (payload or {}).get("name", "")
    if not name or "/" in name or "\\" in name or ".." in name:
        raise HTTPException(status_code=400, detail="备份文件名不合法")
    from backend.agent.checkpoints import restore
    msg = restore(task_id, name)
    if "失败" in msg or "不存在" in msg:
        raise HTTPException(status_code=400, detail=msg)
    return {"status": "ok", "message": msg}


@router.delete("/tasks/{task_id}")
async def delete_task(task_id: str):
    """删除任务"""
    _validate_task_id(task_id)
    tasks_dir = settings.data_dir / "tasks"
    task_file = tasks_dir / f"{task_id}.json"
    if not task_file.exists():
        raise HTTPException(status_code=404, detail="任务不存在")
    # 先记下这个对话引用过的图片：清理时只能动它自己的，别把别的对话或刚上传的图误删
    deleted_refs: set = set()
    try:
        import json as _json
        _data = _json.loads(task_file.read_text(encoding="utf-8"))
        deleted_refs = _collect_upload_refs(_data.get("messages"))
    except Exception:
        pass
    # 运行中的任务必须先取消，否则删完文件后台还在跑、还会把状态写回来
    try:
        from backend.api.ws import task_center
        await task_center.cancel_task_by_id(task_id)
    except Exception as e:
        logger.warning(f"删除对话前取消运行任务失败 {task_id}: {e}")
    if not MainAgent.delete_task_file(task_id):
        raise HTTPException(status_code=404, detail="任务不存在")
    try:
        # 对话删了，它记住的「本次都允许」规则也要一起清，别让同名 task_id 复用时直接放行
        try:
            from backend.api.ws import clear_session_rules
            clear_session_rules(task_id)
        except Exception:
            pass
        # 对话删了，它的运行记录和文件备份也要跟着清，否则磁盘里全是孤儿文件
        import shutil

        for p in (
            settings.data_dir / "traces" / f"{task_id}.jsonl",
            settings.data_dir / "traces" / f"{task_id}.summary.json",
        ):
            try:
                if p.is_file():
                    p.unlink()
            except Exception:
                pass
        ck_dir = settings.data_dir / "checkpoints" / task_id
        try:
            if ck_dir.is_dir():
                shutil.rmtree(ck_dir, ignore_errors=True)
        except Exception:
            pass
        # 这个对话里引用过、但别的对话都没在用的图片，一起删掉（uploads 只增不减会一直涨）
        try:
            _cleanup_orphan_uploads(task_id, deleted_refs)
        except Exception:
            pass
        return {"status": "deleted"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"删除失败: {str(e)}")


def _collect_upload_refs(messages) -> set:
    """从消息里收集 pomeloz://uploads/xxx 引用"""
    import re

    refs = set()
    for m in messages or []:
        for v in (m.get("content"), m.get("images")):
            if isinstance(v, str):
                refs.update(re.findall(r"pomeloz://uploads/[\w.\-]+", v))
            elif isinstance(v, list):
                for x in v:
                    if isinstance(x, str):
                        refs.update(re.findall(r"pomeloz://uploads/[\w.\-]+", x))
    return refs


def _cleanup_orphan_uploads(task_id: str, deleted_refs=None):
    """删除某个对话时，把它引用过的图片里"没有其他对话在用"的删掉。

    deleted_refs 为 None 时保留旧的「全盘清孤图」行为（仅给旧调用/测试用）；
    正常删除对话必须传被删对话自己的引用集合，否则会误删别的对话还没落盘的新图。
    """
    import json as _json

    from backend.agent.attachments import REF_PREFIX, uploads_dir

    tasks_dir = settings.data_dir / "tasks"
    # 任务文件此刻已经被删了，所以引用要从其余任务里反查
    in_use = set()
    for f in tasks_dir.glob("*.json"):
        if f.name.endswith(".meta.json") or f.stem == task_id:
            continue
        try:
            t = _json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        in_use |= _collect_upload_refs(t.get("messages"))
    d = uploads_dir()
    if not d.is_dir():
        return
    for img in d.iterdir():
        if not img.is_file():
            continue
        ref = REF_PREFIX + img.name
        if deleted_refs is not None and ref not in deleted_refs:
            continue
        # 只看被删对话引用过的图；旧调用（deleted_refs=None）仍保留 24 小时保护
        if ref in in_use:
            continue
        try:
            import time
            if deleted_refs is None and time.time() - img.stat().st_mtime < 86400:
                continue
            img.unlink()
        except Exception:
            pass


class RenameTaskRequest(BaseModel):
    title: str


@router.patch("/tasks/{task_id}")
async def rename_task(task_id: str, req: RenameTaskRequest):
    """重命名任务"""
    _validate_task_id(task_id)
    # 走 agent 那把锁 + os.replace：直接 open(w) 会和 agent 每步落盘抢同一个文件，
    # 谁后写谁赢，正在进行的对话可能被改回旧快照。
    data = MainAgent.update_task_fields(task_id, title=req.title)
    if data is None:
        if not (settings.data_dir / "tasks" / f"{task_id}.json").is_file():
            raise HTTPException(status_code=404, detail="任务不存在")
        raise HTTPException(status_code=500, detail="重命名失败：任务文件写入异常")
    return {"status": "renamed", "title": req.title}


@router.get("/memory")
async def get_memory(task_id: str = "", limit: int = 20, offset: int = 0):
    """获取记忆；带 task_id 时只返回该对话的记忆"""
    limit = max(1, min(int(limit), 200))
    offset = max(0, int(offset))
    conn = memory_store._get_conn()
    if task_id:
        cursor = conn.execute(
            "SELECT id, content, created_at FROM memories WHERE json_extract(metadata,'$.task_id')=? "
            "ORDER BY updated_at DESC LIMIT ? OFFSET ?",
            (task_id, limit, offset))
    else:
        cursor = conn.execute(
            "SELECT id, content, created_at FROM memories ORDER BY updated_at DESC LIMIT ? OFFSET ?",
            (limit, offset))
    items = [{"id": r[0], "content": r[1], "created_at": r[2]} for r in cursor.fetchall()]
    total = conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
    return {"memories": items, "total": total}


class MemoryRequest(BaseModel):
    content: str
    task_id: str = ""
    memory_type: str = "conversation"

@router.post("/memory")
async def add_memory(req: MemoryRequest):
    """添加记忆"""
    if not req.content.strip():
        raise HTTPException(status_code=400, detail="内容不能为空")
    item = memory_store.add(req.content.strip()[:2000], memory_type=req.memory_type or "conversation",
                            metadata={"task_id": req.task_id} if req.task_id else {})
    return {"status": "added", "id": item.id}


@router.delete("/memory")
async def clear_all_memory():
    """清空全部记忆"""
    conn = memory_store._get_conn()
    conn.execute("DELETE FROM memories")
    conn.commit()
    return {"status": "cleared"}


@router.delete("/memory/{mem_id}")
async def delete_memory(mem_id: str):
    """删除单条记忆"""
    conn = memory_store._get_conn()
    conn.execute("DELETE FROM memories WHERE id = ?", (mem_id,))
    conn.commit()
    return {"status": "deleted"}


class MemoryUpdateRequest(BaseModel):
    content: str


@router.patch("/memory/{mem_id}")
async def update_memory(mem_id: str, req: MemoryUpdateRequest):
    """修改单条记忆的内容"""
    if not req.content.strip():
        raise HTTPException(status_code=400, detail="内容不能为空")
    conn = memory_store._get_conn()
    conn.execute(
        "UPDATE memories SET content = ?, updated_at = ? WHERE id = ?",
        (req.content.strip()[:2000], time.time(), mem_id),
    )
    conn.commit()
    return {"status": "updated"}


@router.get("/safety/setup")
async def get_safety_setup():
    """首次启动的三档安全等级：是否已经选过 + 每档的具体行为。

    presets 由后端给，前端只负责展示，避免文案和行为两处维护走偏。
    current_flags 用来让前端预选"和他现有设置最接近的那一档"——
    只看 safety_level 会骗人：很多人手动关过 auto_approve_file_ops，
    按 level 预选等于悄悄把他收紧的设置放松回去。
    """
    return {
        "configured": bool(getattr(settings, "safety_level_configured", False)),
        "level": settings.safety_level,
        "current_flags": {
            "auto_approve_read_only": settings.auto_approve_read_only,
            "auto_approve_file_ops": settings.auto_approve_file_ops,
            "auto_approve_shell": settings.auto_approve_shell,
        },
        "presets": [
            {"level": k, **v} for k, v in SAFETY_PRESETS.items()
        ],
    }


class SafetySetupRequest(BaseModel):
    level: str


@router.post("/safety/setup")
async def save_safety_setup(req: SafetySetupRequest):
    """选一个档位：一次性写入 安全等级 + 三个自动批准开关，并标记已配置。"""
    if req.level not in SAFETY_PRESETS:
        raise HTTPException(status_code=400, detail=f"未知的安全等级: {req.level}")
    applied = apply_safety_preset(req.level)
    if not applied:
        raise HTTPException(status_code=500, detail="写入设置失败")
    return {"status": "ok", "level": req.level, "applied": applied}


@router.get("/safety/allowed-dirs")
async def get_allowed_dirs():
    """获取允许的目录列表"""
    return {"dirs": safety_manager.get_allowed_dirs()}


@router.post("/safety/allowed-dirs")
async def add_allowed_dir(path: str):
    """添加允许的目录"""
    safety_manager.add_allowed_dir(path)
    return {"status": "added", "dirs": safety_manager.get_allowed_dirs()}


@router.delete("/safety/allowed-dirs")
async def remove_allowed_dir(path: str):
    """移除允许的目录"""
    safety_manager.remove_allowed_dir(path)
    return {"status": "removed", "dirs": safety_manager.get_allowed_dirs()}


def _default_project_roots() -> list[str]:
    return [str(Path.home().resolve()), str(Path(settings.projects_dir).resolve())]


@router.get("/safety/project-roots")
async def get_project_roots():
    """获取允许作为项目的根目录白名单；同时返回内置默认目录（不可移除）"""
    return {"roots": safety_manager.get_project_roots(),
            "defaults": _default_project_roots()}


@router.post("/safety/project-roots")
async def add_project_root(path: str):
    """添加允许的项目根目录（用于 D:/code 这类不在用户主目录下的项目区）"""
    p = Path(path).expanduser()
    if not path or not p.is_absolute():
        raise HTTPException(status_code=400, detail="请填写绝对路径")
    try:
        rp = p.resolve()
    except Exception:
        raise HTTPException(status_code=400, detail="目录路径不合法")
    if not rp.is_dir():
        raise HTTPException(status_code=400, detail=f"目录不存在：{rp}")
    safety_manager.add_project_root(rp)
    return {"status": "added", "roots": safety_manager.get_project_roots()}


@router.delete("/safety/project-roots")
async def remove_project_root(path: str):
    """移除允许的项目根目录（默认的用户主目录与应用项目目录无法移除）"""
    try:
        rp = Path(path).expanduser().resolve()
    except Exception:
        raise HTTPException(status_code=400, detail="目录路径不合法")
    defaults = {d.lower() for d in _default_project_roots()}
    if str(rp).lower() in defaults:
        raise HTTPException(status_code=400, detail="这是内置默认允许目录，不能移除")
    safety_manager.remove_project_root(path)
    safety_manager._load_allowed_dirs()
    return {"status": "removed", "roots": safety_manager.get_project_roots()}


class ProviderUpdateRequest(BaseModel):
    providers: list[dict]
    mode: Optional[str] = "hybrid"


@router.post("/providers")
async def update_providers(req: ProviderUpdateRequest):
    """更新 Provider 配置（来自前端设置页）"""
    try:
        registry.update_providers(req.providers, req.mode or "hybrid")
        return {"status": "ok", "providers": registry.list_providers()}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"更新失败: {str(e)[:200]}")


class TestConnectionRequest(BaseModel):
    provider: str
    api_key: Optional[str] = None
    api_keys: Optional[list] = None
    base_url: Optional[str] = None
    model: Optional[str] = None


@router.post("/test-connection")
async def test_connection(req: TestConnectionRequest):
    """测试 Provider 连接；允许用设置页尚未保存的 Key/地址/模型做即时验证。

    密钥池里有多个 Key 时会逐个测（每个 Key 只发一条最小请求），返回每把 Key 的结果，
    前端可以据此把失效的 Key 标红，而不是只有一句「连接失败」。
    """
    cfg = registry.get_provider_config(req.provider)
    if not cfg and not (req.base_url and req.model):
        raise HTTPException(status_code=404, detail=f"Provider {req.provider} 未配置")

    from backend.llm.openai_compat import OpenAICompatClient, mask_api_key
    from backend.llm.registry import _normalize_base_url, clean_api_keys

    # 待测试的 Key 池：显式传入 > 已保存的池
    if req.api_keys is not None:
        pool = clean_api_keys(req.api_keys)
        if not pool and req.api_key:
            pool = clean_api_keys([req.api_key])
    elif req.api_key and req.api_key.strip():
        pool = clean_api_keys([req.api_key])
    else:
        pool = registry._get_api_keys(cfg) if cfg else []
    if not pool and req.provider in ("ollama", "ollama_vision"):
        pool = ["ollama"]  # 本地模型不需要 Key，占位走同一套流程

    base_url = (req.base_url or cfg.get("base_url") or "").strip()
    base_url = _normalize_base_url(base_url)
    model = (req.model or cfg.get("model") or "").strip()
    if not pool:
        raise HTTPException(status_code=400, detail="缺少 API Key")
    if not base_url.startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="Base URL 必须是以 http:// 或 https:// 开头")
    if not model:
        raise HTTPException(status_code=400, detail="缺少模型名")

    # 一次「测试连接」最多逐把测 20 个 Key，防止误粘贴一长串 Key 时发几十条请求烧额度
    MAX_TEST_KEYS = 20
    total_pool = len(pool)
    if total_pool > MAX_TEST_KEYS:
        pool = pool[:MAX_TEST_KEYS]

    results: list[dict] = []
    first_response: Optional[str] = None
    for i, key in enumerate(pool):
        client = OpenAICompatClient(
            provider_name=req.provider,
            base_url=base_url,
            model=model,
            api_key=key,
            max_tokens=16,
            supports_tools=cfg.get("supports_tools", True),
            supports_vision=cfg.get("supports_vision", False),
            thinking_mode=cfg.get("thinking_mode", False),
        )
        try:
            response = await client.chat(
                messages=[{"role": "user", "content": "回复 'pong'"}],
                max_tokens=10,
            )
            results.append({"index": i, "masked": mask_api_key(key), "ok": True, "state": "ok", "error": ""})
            if first_response is None:
                first_response = response[:50]
        except Exception as e:
            status_code = getattr(e, "status_code", None)
            msg = str(e) or e.__class__.__name__
            if status_code in (401, 403) or getattr(e, "auth_error", False):
                state = "auth_failed"
            elif status_code == 429:
                state = "cooling"
            else:
                state = "error"
            results.append({
                "index": i,
                "masked": mask_api_key(key),
                "ok": False,
                "state": state,
                "error": msg[:160],
            })
        finally:
            await client.aclose()

    ok_count = sum(1 for r in results if r["ok"])
    overall = "ok" if ok_count == len(results) else ("partial" if ok_count else "failed")
    return {
        "status": overall,
        "provider": req.provider,
        "model": model,
        "base_url": base_url,
        "response": first_response or "",
        "key_count": len(results),
        "total_key_count": total_pool,
        "truncated": total_pool > len(results),
        "ok_count": ok_count,
        "keys": results,
    }
