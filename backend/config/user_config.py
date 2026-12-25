"""用户自定义配置：系统提示词 + 自定义工具"""
import json
import logging
from pathlib import Path
from typing import Any

from backend.config.settings import settings

logger = logging.getLogger(__name__)

_config_file = settings.config_dir / "user_config.json"


def _load() -> dict:
    if _config_file.exists():
        try:
            with open(_config_file, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def _save(data: dict):
    _config_file.parent.mkdir(parents=True, exist_ok=True)
    with open(_config_file, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


# ========== 系统提示词 ==========

def get_system_prompt() -> str:
    return _load().get("system_prompt", "")


def set_system_prompt(prompt: str):
    data = _load()
    data["system_prompt"] = prompt
    _save(data)


# ========== 自定义工具 ==========

def get_custom_tools() -> list[dict]:
    """返回自定义工具列表 [{name, description, code, enabled}]"""
    return _load().get("custom_tools", [])


def save_custom_tools(tools: list[dict]):
    data = _load()
    data["custom_tools"] = tools
    _save(data)
