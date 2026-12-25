@echo off
chcp 65001 >nul
echo ========================================
echo   PomeloZ 后端打包为 exe
echo ========================================
echo.

:: 检查 PyInstaller
pip show pyinstaller >nul 2>&1
if errorlevel 1 (
    echo [1/2] 安装 PyInstaller...
    pip install pyinstaller
)

echo [2/2] 打包后端...
cd /d "%~dp0.."

pyinstaller ^
    --name backend ^
    --onefile ^
    --clean ^
    --add-data "backend/config/providers.yaml;backend/config" ^
    --hidden-import=uvicorn.logging ^
    --hidden-import=uvicorn.loops ^
    --hidden-import=uvicorn.loops.auto ^
    --hidden-import=uvicorn.protocols ^
    --hidden-import=uvicorn.protocols.http ^
    --hidden-import=uvicorn.protocols.http.auto ^
    --hidden-import=uvicorn.protocols.websockets ^
    --hidden-import=uvicorn.protocols.websockets.auto ^
    backend/main.py

if errorlevel 1 (
    echo [错误] 打包失败
    pause
    exit /b 1
)

echo.
echo [完成] 后端已打包到 dist/backend.exe
echo 复制到 src-tauri/resources/ 后即可打包桌面端
pause
