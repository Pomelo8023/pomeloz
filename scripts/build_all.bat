@echo off
chcp 65001 >nul
echo ========================================
echo   PomeloZ 完整打包
echo ========================================
echo.

:: 1. 打包前端
echo [1/4] 构建前端...
cd /d "%~dp0.."
call npm run build
if errorlevel 1 (
    echo [错误] 前端构建失败
    pause
    exit /b 1
)

:: 2. 打包后端
echo [2/4] 打包后端...
call scripts\build_backend.bat
if errorlevel 1 (
    echo [错误] 后端打包失败
    pause
    exit /b 1
)

:: 3. 复制后端到 Tauri resources
echo [3/4] 复制后端到 Tauri resources...
if not exist src-tauri\resources mkdir src-tauri\resources
copy /Y dist\backend.exe src-tauri\resources\backend.exe >nul

:: 4. 打包桌面端
echo [4/4] 打包桌面端...
call npm run tauri build

echo.
echo ========================================
echo   打包完成！
echo ========================================
echo 桌面端安装包: src-tauri\target\release\bundle\
echo 后端 exe: dist\backend.exe
pause
