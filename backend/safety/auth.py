"""
PomeloZ 认证模块 - API Token 认证

所有 REST / WebSocket 端点必须携带有效 token 才能访问。
token 由后端首次启动时生成，保存在 ~/.pomeloz/config/auth.json。
桌面端（Tauri）通过 IPC 读取并注入前端；手机端用户在设置页输入一次。

安全要点：
- token 使用 secrets.token_urlsafe(32) 生成，256 位随机熵
- 校验使用 hmac.compare_digest 恒定时间比较，防止时序攻击
- /api/health 与 / 保持公开（不泄露敏感信息），其余端点全部鉴权
"""
import hmac
import json
import logging
import secrets
from pathlib import Path

from fastapi import Header, HTTPException, WebSocket, status

from backend.config.settings import settings

logger = logging.getLogger(__name__)

AUTH_HEADER = "x-pomeloz-token"  # 自定义 header，避免与标准 Bearer 混淆
WS_TOKEN_PARAM = "token"
TOKEN_FILE = "auth.json"

_token_cache: str | None = None


def _get_auth_file() -> Path:
    return settings.config_dir / TOKEN_FILE


def get_or_create_token() -> str:
    """读取或生成访问 token（进程内缓存，避免每次读盘）"""
    global _token_cache
    if _token_cache:
        return _token_cache

    auth_file = _get_auth_file()
    try:
        if auth_file.exists():
            data = json.loads(auth_file.read_text(encoding="utf-8"))
            token = data.get("token", "")
            if token:
                _token_cache = token
                return token
    except Exception as e:
        logger.warning(f"读取认证文件失败，重新生成: {e}")

    # 生成新 token
    token = secrets.token_urlsafe(32)
    try:
        auth_file.parent.mkdir(parents=True, exist_ok=True)
        auth_file.write_text(
            json.dumps({"token": token}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        _token_cache = token
        logger.info(f"已生成新的访问 token: {_get_auth_file()}")
    except Exception as e:
        logger.error(f"保存认证文件失败: {e}")
    return token


def verify_token(token: str | None) -> bool:
    """恒定时间比较校验 token"""
    if not token:
        return False
    expected = get_or_create_token()
    return hmac.compare_digest(token.encode("utf-8"), expected.encode("utf-8"))


def require_auth(x_pomeloz_token: str | None = Header(default=None)) -> None:
    """FastAPI 依赖：REST 端点鉴权"""
    if not verify_token(x_pomeloz_token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="未授权：缺少或错误的访问 token（header: X-PomeloZ-Token）",
        )


async def require_ws_auth(websocket: WebSocket) -> bool:
    """WebSocket 握手鉴权：从 query 参数取 token"""
    token = websocket.query_params.get(WS_TOKEN_PARAM, "")
    return verify_token(token)
