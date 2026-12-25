@echo off
chcp 65001 >nul
echo ========================================
echo   PomeloZ 开发模式启动
echo ========================================
echo.

:: 检查 Python
python --version >nul 2>&1
if errorlevel 1 (
    echo [错误] 未找到 Python，请先安装 Python 3.10+
    pause
    exit /b 1
)

:: 检查 Node
node --version >nul 2>&1
if errorlevel 1 (
    echo [错误] 未找到 Node.js，请先安装 Node.js 18+
    pause
    exit /b 1
)

cd /d "%~dp0.."

:: 选 Python：优先 .venv
if exist .venv\Scripts\python.exe (
    set PY=.venv\Scripts\python.exe
) else (
    set PY=python
)

:: 冒烟测试：先跑回归，挂了就不启动
echo [0/3] 跑冒烟测试...
%PY% scripts\_smoke_approve.py
if errorlevel 1 (
    echo [失败] 审批门禁测试未通过，已中止启动
    pause
    exit /b 1
)
%PY% scripts\_smoke_multiturn.py
if errorlevel 1 (
    echo [失败] 多轮上下文测试未通过，已中止启动
    pause
    exit /b 1
)
%PY% scripts\_smoke_resume.py
if errorlevel 1 (
    echo [失败] L2 断点续传测试未通过，已中止启动
    pause
    exit /b 1
)
%PY% scripts\_smoke_checkpoint.py
if errorlevel 1 (
    echo [失败] L3 checkpoint 恢复测试未通过，已中止启动
    pause
    exit /b 1
)
%PY% scripts\_smoke_backend.py
if errorlevel 1 (
    echo [失败] Agent Backend 可插拔测试未通过，已中止启动
    pause
    exit /b 1
)
%PY% scripts\_smoke_relay.py
if errorlevel 1 (
    echo [失败] Relay Server 测试未通过，已中止启动
    pause
    exit /b 1
)
%PY% scripts\_smoke_harness.py
if errorlevel 1 (
    echo [失败] Harness 按模型选择测试未通过，已中止启动
    pause
    exit /b 1
)
%PY% scripts\_smoke_compact.py
if errorlevel 1 (
    echo [失败] Context Compaction 测试未通过，已中止启动
    pause
    exit /b 1
)
%PY% scripts\_smoke_index.py
if errorlevel 1 (
    echo [失败] 代码库索引测试未通过，已中止启动
    pause
    exit /b 1
)
echo [OK] 冒烟测试全部通过
echo.

:: 安装后端依赖
echo [1/3] 安装后端依赖...
%PY% -m pip install -r backend/requirements.txt -q
if errorlevel 1 (
    echo [警告] 后端依赖安装可能有问题，继续...
)

:: 安装前端依赖
echo [2/3] 安装前端依赖...
if not exist node_modules (
    npm install
)

:: 启动
echo [3/3] 启动 PomeloZ...
echo.
echo 后端 API: http://localhost:8765
echo 前端界面: http://localhost:1420
echo 按 Ctrl+C 停止
echo.

:: 同时启动后端和前端
start "PomeloZ Backend" cmd /k "cd /d %~dp0.. && %PY% -m uvicorn backend.main:app --host 0.0.0.0 --port 8765 --reload"
timeout /t 2 /nobreak >nul
npm run dev

pause
