@echo off
chcp 65001 >nul
title PomeloZ 启动器
cd /d "%~dp0"

set PORT=8765

echo [1/3] 检查端口 %PORT% 是否被占用...
for /f "tokens=5" %%p in ('netstat -ano ^| findstr ":%PORT%" ^| findstr "LISTENING"') do (
    echo     端口被 PID %%p 占用，只结束这个进程...
    taskkill /f /pid %%p >nul 2>nul
)
timeout /t 1 /nobreak >nul

echo [2/3] 启动后端服务...
if exist ".venv\Scripts\python.exe" (
    start /min "" ".venv\Scripts\python.exe" -m uvicorn backend.main:app --host 0.0.0.0 --port %PORT%
) else (
    start /min "" python -m uvicorn backend.main:app --host 0.0.0.0 --port %PORT%
)

echo [3/3] 等待服务就绪...
timeout /t 4 /nobreak >nul

echo.
echo ============================================
echo   PomeloZ 已启动！
echo   电脑访问: http://localhost:%PORT%
echo   手机扫码连接（设置里有二维码）
echo ============================================
echo.
start http://localhost:%PORT%
exit