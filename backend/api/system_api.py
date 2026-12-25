"""系统版本 / 应用内升级 / 版本回滚 API。"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, HTTPException
from pydantic import BaseModel

from backend import __version__
from backend.config.settings import settings, save_settings_overrides
from backend import updater

router = APIRouter()


def _frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def _runtime_paths() -> tuple[Path, Path]:
    """返回 (app_home, dist_dir)。安装版为 resources 目录；开发模式为仓库根。"""
    if _frozen():
        app_home = Path(sys.executable).resolve().parent
        env_dist = os.environ.get("POMELOZ_DIST_DIR")
        dist_dir = Path(env_dist) if env_dist else (app_home / "dist")
    else:
        app_home = Path(__file__).resolve().parents[2]
        dist_dir = app_home / "dist"
    return app_home, dist_dir


def _clean_child_env() -> dict[str, str]:
    """剥离 PyInstaller onefile 注入的子进程标记。

    冻结版 backend.exe 会把 _PYI_PARENT_PROCESS_LEVEL / _PYI_APPLICATION_HOME_DIR /
    _PYI_ARCHIVE_FILE 传给它启动的 PowerShell；脚本再启动新的 backend.exe 时若继承这些
    变量，新进程会误以为自己是旧解包目录的子进程而不解包、不监听端口（表现为升级后卡死）。
    """
    env = os.environ.copy()
    for key in list(env):
        upper = key.upper()
        if upper.startswith("_PYI_") or upper in ("_MEIPASS", "_MEIPASS2"):
            env.pop(key, None)
    return env


def _spawn_helper(script: Path) -> None:
    env = _clean_child_env()
    creationflags = 0
    if sys.platform == "win32":
        # 不能加 DETACHED_PROCESS：脱离控制台后 powershell.exe 会直接退出不执行脚本；
        # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP 实测可以在父进程退出后继续运行。
        creationflags = (
            getattr(subprocess, "CREATE_NO_WINDOW", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        )
        subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
            creationflags=creationflags,
            close_fds=True,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    else:
        subprocess.Popen(
            ["/bin/sh", str(script)],
            start_new_session=True,
            close_fds=True,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


def _delayed_exit(seconds: float = 1.2) -> None:
    time.sleep(seconds)
    os._exit(0)


@router.get("/system/version")
async def system_version():
    return {
        "version": __version__,
        "mode": "installed" if _frozen() else "source",
        "can_self_update": _frozen(),
        "update_manifest_url": settings.update_manifest_url or "",
        "backups": updater.list_backups(),
    }


class UpdateConfigRequest(BaseModel):
    manifest_url: str = ""


@router.post("/system/update/config")
async def set_update_config(req: UpdateConfigRequest):
    url = (req.manifest_url or "").strip()
    if len(url) > 1000:
        raise HTTPException(status_code=400, detail="升级源地址过长")
    if url:
        # 提前校验格式，避免保存一个根本用不了的地址
        try:
            updater._resolve_source(url)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
    applied = save_settings_overrides({"update_manifest_url": url})
    if "update_manifest_url" not in applied:
        raise HTTPException(status_code=500, detail="保存升级源失败")
    return {"status": "ok", "update_manifest_url": settings.update_manifest_url or ""}


@router.get("/system/update/check")
async def check_update():
    return updater.check_update()


@router.get("/system/update/backups")
async def get_backups():
    return {"backups": updater.list_backups()}


@router.post("/system/update/backup")
async def create_backup():
    if not _frozen():
        raise HTTPException(status_code=400, detail="开发模式不支持应用内备份，请在安装版中使用")
    app_home, dist_dir = _runtime_paths()
    try:
        meta = updater.backup_current(app_home, dist_dir, __version__, label=f"手动备份 v{__version__}")
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"status": "ok", "backup": meta, "backups": updater.list_backups()}


@router.post("/system/update/apply")
async def apply_update(background_tasks: BackgroundTasks):
    if not _frozen():
        raise HTTPException(status_code=400, detail="开发模式请使用打包脚本更新；应用内一键升级仅在安装版可用")
    try:
        current = updater.check_update()
        if not current.get("update_available"):
            raise ValueError(current.get("message") or "没有可用更新")
        meta = updater.stage_package()
        app_home, dist_dir = _runtime_paths()
        backup = updater.backup_current(
            app_home, dist_dir, __version__,
            label=f"升级到 v{meta['version']} 前自动备份",
        )
        script = updater.scripts_root() / f"apply_{time.strftime('%Y%m%d-%H%M%S')}.ps1"
        if sys.platform != "win32":
            script = script.with_suffix(".sh")
        updater.write_apply_script(
            os.getpid(), app_home, Path(meta["stage_dir"]),
            updater.backups_root() / backup["id"], script,
        )
        _spawn_helper(script)
        background_tasks.add_task(_delayed_exit, 1.2)
        return {
            "status": "restarting",
            "message": f"正在升级到 v{meta['version']}，服务会重启并自动回来",
            "target_version": meta["version"],
            "backup_id": backup["id"],
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"启动升级失败: {e}")


class RollbackRequest(BaseModel):
    backup_id: str = ""


@router.post("/system/update/rollback")
async def rollback_update(req: RollbackRequest, background_tasks: BackgroundTasks):
    if not _frozen():
        raise HTTPException(status_code=400, detail="开发模式不支持应用内回滚，请在安装版中使用")
    backups = updater.list_backups()
    if not backups:
        raise HTTPException(status_code=400, detail="还没有可回滚的版本备份")
    target = None
    if req.backup_id:
        target = next((b for b in backups if b["id"] == req.backup_id), None)
        if not target:
            raise HTTPException(status_code=404, detail="找不到指定的备份")
    else:
        target = backups[0]
    backup_dir = updater.backups_root() / target["id"]
    if not (backup_dir / "backend.exe").is_file():
        raise HTTPException(status_code=400, detail="这个备份不完整，缺少 backend.exe")
    app_home, _dist_dir = _runtime_paths()
    script = updater.scripts_root() / f"rollback_{time.strftime('%Y%m%d-%H%M%S')}.ps1"
    if sys.platform != "win32":
        script = script.with_suffix(".sh")
    updater.write_rollback_script(os.getpid(), app_home, backup_dir, script)
    _spawn_helper(script)
    background_tasks.add_task(_delayed_exit, 1.2)
    return {
        "status": "restarting",
        "message": f"正在回滚到备份 {target.get('label') or target['id']}，服务会重启并自动回来",
        "backup_id": target["id"],
        "target_version": target.get("version", ""),
    }