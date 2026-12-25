# PomeloZ

手机端操控 Windows 电脑干活的 AI 助手：Vue3 前端（PWA）+ FastAPI 后端 + SQLite，前后端同机运行。

## 关键路径
- 后端入口 `backend/main.py`，路由在 `backend/api/`（`rest.py` REST、`ws.py` WebSocket）
- Agent 核心 `backend/agent/main_agent.py`（ReAct 循环、审批、系统提示词）
- 工具 `backend/tools/`（file_ops / shell / git / checks / deliver / code_execution / image_text）
- 前端页面 `src/views/`，状态 `src/stores/`，路由 `src/router/index.ts`（hash 模式）
- 测试 `tests/`

## 命令（Windows，PowerShell）
- 装依赖：`npm install`；后端 `.venv\Scripts\pip install -r backend\requirements.txt`
- 跑后端：`.venv\Scripts\python.exe -m uvicorn backend.main:app --host 0.0.0.0 --port 8765`
- 跑测试：`.venv\Scripts\python.exe -m pytest tests -q`
- 前端类型检查：`npx vue-tsc --noEmit`
- 前端构建：`npm run build`（约 50–80s，chunk 超 500kB 警告属正常）
- 改完代码一次性自检：调 `run_checks`（会自动跑 vue-tsc + pytest）

## 约定
- 改 `backend/agent/*.py` 前先完整读该文件；行号常因前几轮编辑漂移。
- 前端只认设计令牌 `--pomelo-*`（`src/App.vue` 定义，暗色默认，`.light` 为浅色）；`src/assets/main.css` 是旧浅色样式，新页面不要用它。
- 手机操作优先：所有交互要能单手点、按钮 ≥40px 高、弹层从底部升起。
- 流式输出已有合帧逻辑（50ms/48字一帧），改 WS 转发时别把合帧拆掉。
- 工具新增四件套：`main_agent._register_tools` 注册 → `harness.available_tools` 加名 → `builtin_tool_names` 加名 → `_tool_timeouts` 配超时，缺一模型就看不到。
- 任务状态存 `~/.pomeloz/data/tasks/<id>.json`，trace 存 `~/.pomeloz/data/traces/<id>.jsonl`，写文件前的旧版本存 `~/.pomeloz/data/checkpoints/<task_id>/`。
- 写文件有内容哈希去重：要写的内容和磁盘一致会直接返回「未做改动」，不是失败，别重试。
- 看图：模型没有视觉，图片靠 `backend/agent/ocr.py`（rapidocr，本地离线）转文字后贴进消息；用户发图后模型可直接看文字，也可调 `read_image_text` 再读一遍（带缓存）。`settings.ocr_fallback=False` 可关闭。

## 已知坑
- PowerShell 不支持 heredoc；要写多行脚本请用 Write 工具落地再执行。
- `npx`、`pytest` 在 Windows 是 `.cmd`，必须 `shutil.which()` 解析后再 `create_subprocess_exec`，否则 WinError 2。
- 后端改完要重启（没有热重载）：先杀 8765 端口进程再启动。
- 端口 8765，手机同 WiFi 访问 `http://<局域网IP>:8765`。
