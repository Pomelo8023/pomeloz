"""
PomeloZ Relay Server
====================
最小中继服务器：让手机在外网通过公网 relay 连到家里的电脑。

架构：
  手机(浏览器) ←→ Relay(公网) ←→ 电脑(PomeloZ 后端)

两个 WebSocket 端点：
  /ws/agent?token=xxx&agent_id=abc   ← 电脑后端连上来，注册自己
  /ws/client?token=xxx&agent_id=abc  ← 手机连上来，relay 双向转发

部署：任何能跑 Python 的地方（Railway / Render / Fly.io / 自己的 VPS）
  pip install fastapi uvicorn websockets
  uvicorn relay.server:app --host 0.0.0.0 --port 8766
"""
import asyncio
import logging
from typing import Dict, Set

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Query

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("relay")

# 简单的 token 认证（部署时改环境变量或配置）
RELAY_TOKEN = "change-me-in-production"

app = FastAPI(title="PomeloZ Relay")

# agent_id -> WebSocket（电脑端，一个 agent 只连一个）
agents: Dict[str, WebSocket] = {}
# agent_id -> set of WebSocket（手机端，多个手机可同时连）
clients: Dict[str, Set[WebSocket]] = {}


def _check_token(token: str) -> bool:
    return token == RELAY_TOKEN


@app.websocket("/ws/agent")
async def agent_endpoint(
    websocket: WebSocket,
    token: str = Query(...),
    agent_id: str = Query(...),
):
    """电脑后端连上来，注册自己。"""
    if not _check_token(token):
        await websocket.close(code=1008)
        return

    await websocket.accept()
    # 如果已有旧连接，关掉
    if agent_id in agents:
        try:
            await agents[agent_id].close()
        except Exception:
            pass

    agents[agent_id] = websocket
    logger.info(f"[agent] 电脑上线: {agent_id} (当前 {len(agents)} 台)")

    try:
        while True:
            # 收到电脑的消息，转发给所有连这个 agent 的手机
            data = await websocket.receive_text()
            for client_ws in clients.get(agent_id, set()):
                try:
                    await client_ws.send_text(data)
                except Exception:
                    pass
    except WebSocketDisconnect:
        pass
    finally:
        agents.pop(agent_id, None)
        logger.info(f"[agent] 电脑下线: {agent_id}")


@app.websocket("/ws/client")
async def client_endpoint(
    websocket: WebSocket,
    token: str = Query(...),
    agent_id: str = Query(...),
):
    """手机连上来，接收 agent 的消息。"""
    if not _check_token(token):
        await websocket.close(code=1008)
        return

    await websocket.accept()

    # 先告诉手机对应的电脑在不在线
    if agent_id not in agents:
        await websocket.send_json({"type": "error", "message": f"电脑不在线: {agent_id}"})
        # 不直接关，让手机可以重试/等待

    clients.setdefault(agent_id, set()).add(websocket)
    logger.info(f"[client] 手机连接: agent={agent_id} (当前 {len(clients.get(agent_id, set()))} 台手机)")

    try:
        while True:
            # 收到手机的消息，转发给电脑
            data = await websocket.receive_text()
            agent_ws = agents.get(agent_id)
            if agent_ws:
                try:
                    await agent_ws.send_text(data)
                except Exception:
                    pass
            else:
                await websocket.send_json({"type": "error", "message": "电脑不在线"})
    except WebSocketDisconnect:
        pass
    finally:
        if agent_id in clients:
            clients[agent_id].discard(websocket)
            if not clients[agent_id]:
                del clients[agent_id]
        logger.info(f"[client] 手机断开: agent={agent_id}")


@app.get("/health")
async def health():
    return {"agents_online": len(agents), "clients_connected": sum(len(v) for v in clients.values())}
