@echo off
chcp 65001 >nul
title PomeloZ - AI 编程助手

echo ========================================
echo   PomeloZ - AI 编程助手
echo ========================================
echo.
echo 正在启动后端服务...
echo.

cd /d "%~dp0"

:: 检查是否已经有后端在运行
netstat -ano | findstr ":8765" >nul
if %errorlevel%==0 (
    echo [提示] 后端服务已经在运行中
    echo.
) else (
    echo [启动] 正在启动 Python 后端...
    start "PomeloZ Backend" python -m uvicorn backend.main:app --host 0.0.0.0 --port 8765
    echo [等待] 等待后端启动...
    timeout /t 3 /nobreak >nul
)

echo.
echo [完成] 后端服务已启动！
echo.
echo ========================================
echo   访问地址：
echo   电脑端：http://localhost:8765
echo   手机端：http://192.168.1.3:8765
echo   （确保手机和电脑在同一个 WiFi）
echo ========================================
echo.
echo 正在打开浏览器...
timeout /t 2 /nobreak >nul
start http://localhost:8765

echo.
echo 提示：关闭此窗口不会停止后端服务
echo       如需停止后端，请关闭名为 "PomeloZ Backend" 的窗口
echo.
pause
