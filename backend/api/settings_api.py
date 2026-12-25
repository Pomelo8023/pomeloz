"""用户自定义配置接口：系统提示词 + 自定义工具"""
import re

from fastapi import APIRouter, HTTPException

from backend.config.user_config import (
    get_custom_tools,
    get_system_prompt,
    save_custom_tools,
    set_system_prompt,
)

router = APIRouter()
_TOOL_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
MAX_TOOLS = 50
MAX_CODE_CHARS = 20000


@router.get("/settings/system-prompt")
async def get_sys_prompt():
    return {"prompt": get_system_prompt()}


@router.post("/settings/system-prompt")
async def set_sys_prompt(body: dict):
    set_system_prompt(str(body.get("prompt", "")))
    return {"status": "ok"}


@router.get("/settings/custom-tools")
async def list_custom_tools():
    return {"tools": get_custom_tools()}


@router.post("/settings/custom-tools")
async def update_custom_tools(body: dict):
    """保存自定义工具；含可执行代码时必须由前端明确确认，避免误保存/静默执行。"""
    raw = body.get("tools", [])
    if not isinstance(raw, list):
        raise HTTPException(status_code=400, detail="tools 必须是数组")
    if len(raw) > MAX_TOOLS:
        raise HTTPException(status_code=400, detail=f"自定义工具最多 {MAX_TOOLS} 个")
    tools = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        description = str(item.get("description") or "").strip()[:500]
        code = str(item.get("code") or "")
        enabled = bool(item.get("enabled", True))
        if code and len(code) > MAX_CODE_CHARS:
            raise HTTPException(status_code=400, detail=f"工具 {name or '(未命名)'} 的代码过长")
        if name or code:
            if not _TOOL_NAME_RE.match(name):
                raise HTTPException(status_code=400, detail=f"工具名不合法: {name or '(空)'}")
            if code.strip() and name == "args":
                raise HTTPException(status_code=400, detail="工具名不能为 args")
        tools.append({
            "name": name,
            "description": description,
            "code": code,
            "enabled": enabled,
        })
    has_code = any(t["code"].strip() for t in tools)
    if has_code and body.get("confirm") is not True:
        raise HTTPException(
            status_code=400,
            detail="自定义工具包含可执行 Python 代码，需要确认后才能保存",
        )
    save_custom_tools(tools)
    return {"status": "ok", "count": len(tools)}