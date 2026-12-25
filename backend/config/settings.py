"""PomeloZ 全局配置"""
import os
import secrets
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """全局配置"""

    # 服务配置
    host: str = "0.0.0.0"
    port: int = 8765
    debug: bool = False

    # 目录配置
    app_dir: Path = Path(os.path.expanduser("~/.pomeloz"))
    data_dir: Path = Path(os.path.expanduser("~/.pomeloz/data"))
    projects_dir: Path = Path(os.path.expanduser("~/.pomeloz/projects"))
    config_dir: Path = Path(os.path.expanduser("~/.pomeloz/config"))

    # API 认证令牌 - 首次启动自动生成，保存在配置文件中
    # 前端需要在请求头 X-PomeloZ-Token 或 WebSocket query 参数中携带
    api_token: str = ""

    # 模型模式
    mode: Literal["cloud", "local", "hybrid"] = "hybrid"

    # 安全配置
    safety_level: Literal["strict", "normal", "relaxed"] = "normal"
    # 用户有没有在首次启动时明确选过安全等级。
    # 注意：不能靠"settings.json 里有没有 safety_level"来推断——前端每次保存设置都会带上它，
    # 那样首次选择的弹窗永远不会出现。只认这个显式标记。
    safety_level_configured: bool = False
    auto_approve_read_only: bool = True
    auto_approve_file_ops: bool = True  # 自动批准文件操作（write/edit/batch_edit）
    auto_approve_shell: bool = True  # 自动批准 shell 命令（危险！）
    deep_review: bool = True  # 交付前独立审查员（游戏/网页/APK 默认开启）
    # 长对话压缩摘要是否调用模型（默认关：本地关键词摘要零请求；打开后每轮多 1 次模型请求）
    compact_llm_summary: bool = False
    confirmation_window_minutes: int = 0  # 确认窗口（分钟），0 表示每次都确认，>0 表示确认后 N 分钟内自动批准
    auto_commit: bool = False  # 任务结束后自动 git commit（默认关闭，避免把无关文件提交进用户仓库）

    # 工具开关
    enable_file_tools: bool = True
    enable_shell_tools: bool = True
    enable_git_tools: bool = True

    # 记忆开关（前端设置页可改）
    long_term_memory: bool = True
    project_memory: bool = True

    # 模型没有视觉能力时，用本地 OCR 把截图读成文字（默认开）
    ocr_fallback: bool = True

    # Agent 后端："builtin" = 内置 ReAct 循环；"cli" = spawn 外部 CLI（claude/codex/interpreter）
    agent_backend: str = "builtin"
    cli_command: str = "claude"

    # Relay 远程连接：留空则不启用，手机只能同 WiFi 连
    relay_url: str = ""          # 例: "wss://your-relay.example.com"
    relay_token: str = ""        # 跟 relay server 一致
    agent_id: str = ""           # 这台电脑的标识，留空自动生成

    # 断点续传配置
    max_retries: int = 3
    retry_timeout: int = 30
    continue_on_disconnect: bool = True

    # 任务配置
    max_concurrent_tasks: int = 2
    task_timeout: int = 3600  # 1小时

    # 应用更新源（manifest.json 的 URL 或本地绝对路径；留空则不检查更新）
    update_manifest_url: str = ""

    model_config = SettingsConfigDict(env_prefix="POMELOZ_", env_file=".env")


settings = Settings()

# 确保目录存在
for d in [settings.app_dir, settings.data_dir, settings.projects_dir, settings.config_dir]:
    d.mkdir(parents=True, exist_ok=True)

# ── 界面里改的设置项持久化到 config/settings.json，重启后仍然生效 ──
_SETTINGS_OVERRIDES_FILE = settings.config_dir / "settings.json"

# 允许前端修改的字段白名单
MUTABLE_SETTINGS = {
    "safety_level",
    "safety_level_configured",
    "auto_approve_read_only",
    "auto_approve_file_ops",
    "auto_approve_shell",
    "deep_review",
    "compact_llm_summary",
    "confirmation_window_minutes",
    "auto_commit",
    "enable_file_tools",
    "enable_shell_tools",
    "enable_git_tools",
    "long_term_memory",
    "project_memory",
    "ocr_fallback",
    "update_manifest_url",
}


def load_settings_overrides() -> dict:
    """读取已保存的界面设置"""
    if _SETTINGS_OVERRIDES_FILE.exists():
        try:
            import json
            data = json.loads(_SETTINGS_OVERRIDES_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                applied = {}
                for k, v in data.items():
                    if k in MUTABLE_SETTINGS:
                        try:
                            setattr(settings, k, v)
                            applied[k] = v
                        except Exception:
                            pass
                return applied
        except Exception:
            pass
    return {}


def save_settings_overrides(updates: dict) -> dict:
    """保存并立即应用界面设置"""
    import json
    current = {}
    if _SETTINGS_OVERRIDES_FILE.exists():
        try:
            current = json.loads(_SETTINGS_OVERRIDES_FILE.read_text(encoding="utf-8")) or {}
        except Exception:
            current = {}

    applied = {}
    for k, v in (updates or {}).items():
        if k not in MUTABLE_SETTINGS:
            continue
        if k == "safety_level" and v not in ("strict", "normal", "relaxed"):
            continue  # 非法取值直接忽略，前端会看到 applied 里没有它
        try:
            # 按字段类型做一次转换，避免 "false" 字符串被当成 True
            field = Settings.model_fields.get(k)
            if field is not None:
                if field.annotation is bool:
                    v = v if isinstance(v, bool) else str(v).lower() in ("1", "true", "yes", "on")
                elif field.annotation is int:
                    v = int(v)
            setattr(settings, k, v)
            current[k] = v
            applied[k] = v
        except Exception:
            continue

    _SETTINGS_OVERRIDES_FILE.write_text(
        json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return applied


load_settings_overrides()


# ── 三档安全等级：首次启动由用户选一次，之后可以在设置里改 ──
# 这套定义是唯一真相来源：接口把 presets 原样给前端，选择时也按它落盘，
# 避免"界面文案说一套、实际行为另一套"（之前 safety_level 就是纯装饰）。
SAFETY_PRESETS: dict[str, dict] = {
    "strict": {
        "title": "始终询问",
        "desc": "在本地电脑上改文件或执行命令始终询问",
        "detail": "只读不打扰；写文件、执行命令、代码编排、自定义工具一律逐次确认。最安全，最啰嗦。",
        "flags": {
            "auto_approve_read_only": True,
            "auto_approve_file_ops": False,
            "auto_approve_shell": False,
        },
    },
    "normal": {
        "title": "按需确认",
        "desc": "只针对有风险的操作进行询问",
        "detail": "项目内改文件自动执行；shell 命令、项目外路径、代码编排、自定义工具仍会询问。推荐。",
        "flags": {
            "auto_approve_read_only": True,
            "auto_approve_file_ops": True,
            "auto_approve_shell": False,
        },
    },
    "relaxed": {
        "title": "全部允许",
        "desc": "不受限制地改文件、执行命令和运行工具",
        "detail": "不再逐次确认：项目内外文件、普通 Shell 命令、代码编排、自定义工具全部自动放行；格式化磁盘、批量删除系统目录、关机等极端危险命令仍会最后确认。仅在完全信任当前任务时使用，风险自负。",
        "flags": {
            "auto_approve_read_only": True,
            "auto_approve_file_ops": True,
            "auto_approve_shell": True,
        },
    },
}


def apply_safety_preset(level: str) -> dict:
    """按档位一次性落盘 安全等级 + 三个自动批准开关，并标记"已经选过了"。"""
    if level not in SAFETY_PRESETS:
        raise ValueError(f"未知的安全等级: {level}")
    updates = {"safety_level": level, "safety_level_configured": True}
    updates.update(SAFETY_PRESETS[level]["flags"])
    return save_settings_overrides(updates)


# 自动生成并保存 API token（如果未设置）
if not settings.api_token:
    token_file = settings.config_dir / "api_token.txt"
    if token_file.exists():
        settings.api_token = token_file.read_text(encoding="utf-8").strip()
    else:
        settings.api_token = secrets.token_urlsafe(32)
        token_file.write_text(settings.api_token, encoding="utf-8")
        try:
            import os
            os.chmod(token_file, 0o600)
        except Exception:
            pass

# 自动生成 agent_id（如果未设置）
if not settings.agent_id:
    agent_id_file = settings.config_dir / "agent_id.txt"
    if agent_id_file.exists():
        settings.agent_id = agent_id_file.read_text(encoding="utf-8").strip()
    else:
        import uuid as _uuid
        settings.agent_id = f"pc-{_uuid.uuid4().hex[:8]}"
        agent_id_file.write_text(settings.agent_id, encoding="utf-8")
