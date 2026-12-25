# Relay Server 部署指南

让手机在 4G/外网也能连到家里的电脑，不用蹲同一个 WiFi。

## 架构

```
手机(浏览器) ←→ Relay Server(公网) ←→ 电脑(PomeloZ)
```

电脑后端启动时主动连 relay，手机连 relay 就行。

## 一、部署 Relay Server

任何能跑 Python 的地方都行：

### 免费方案（推荐新手）

**Render / Railway / Fly.io**：
1. 把这个项目 push 到 GitHub
2. 在 Render 上新建一个 Background Worker
3. Start Command: `pip install fastapi uvicorn websockets && uvicorn relay.server:app --host 0.0.0.0 --port $PORT`
4. 设环境变量 `RELAY_TOKEN=你的随机密码`

### 自己的 VPS

```bash
pip install fastapi uvicorn webscripts
# 改 relay/server.py 里的 RELAY_TOKEN，或用环境变量
RELAY_TOKEN=你的密码 uvicorn relay.server:app --host 0.0.0.0 --port 8766
```

## 二、配置 PomeloZ 后端

在 `~/.pomeloz/config/` 或 `.env` 文件里加：

```bash
POMELOZ_RELAY_URL=wss://你的-relay-地址.com
POMELOZ_RELAY_TOKEN=跟server一致的密码
# POMELOZ_AGENT_ID 不用设，自动生成，存在 ~/.pomeloz/config/agent_id.txt
```

重启后端，日志里会看到 `[relay] 已连接! agent_id=pc-xxxx`。

## 三、手机连接

手机浏览器打开你的前端地址（不管是本地构建的还是部署的），WebSocket 连：

```
wss://你的-relay-地址.com/ws/client?token=密码&agent_id=pc-xxxx
```

agent_id 在电脑后端启动日志里能看到。

## 安全注意

- **token 必须改**，默认 `change-me-in-production` 谁都能连
- relay 只做转发，不存消息内容，但消息是明文过 relay 的
- 生产环境务必用 wss://（反向代理加 TLS），不要裸 ws://
- 手机端的工具确认弹窗在远程模式下暂不支持（需要后续做跨连接的 confirm_event 共享）

## 临时测试

不想部署公网？在本地同时跑：

```bash
# 终端 1：起 relay
.venv\Scripts\python.exe -m uvicorn relay.server:app --port 8766

# 终端 2：起后端（自动连 relay）
set POMELOZ_RELAY_URL=ws://127.0.0.1:8766
set POMELOZ_RELAY_TOKEN=test-token
.venv\Scripts\python.exe -m uvicorn backend.main:app --port 8765
```
