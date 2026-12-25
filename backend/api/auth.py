"""
认证模块 - API Token 认证
所有 REST API 和 WebSocket 连接都必须携带有效的 API Token
"""
import hmac

from fastapi import Header, HTTPException, Query, WebSocket, status

from backend.config.settings import settings


def verify_token(token: str) -> bool:
    """验证 API Token 是否有效"""
    if not settings.api_token:
        return True  # 未配置 token 时不认证（兼容旧版本）
    # 常数时间比较，避免按字节泄露 token
    return hmac.compare_digest((token or "").encode(), settings.api_token.encode())


async def get_api_token(x_pomeloz_token: str = Header(None, alias="X-PomeloZ-Token")) -> str:
    """REST API 认证依赖 - 从请求头获取 Token"""
    if not verify_token(x_pomeloz_token or ""):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="无效的 API Token，请在设置中查看或重新生成",
        )
    return x_pomeloz_token


async def verify_websocket_token(websocket: WebSocket, token: str = Query(None)) -> bool:
    """
    WebSocket 认证 - 从 query 参数获取 Token
    返回 True 表示认证通过，返回 False 表示认证失败
    """
    if not verify_token(token or ""):
        await websocket.close(code=4401, reason="无效的 API Token")
        return False
    return True
