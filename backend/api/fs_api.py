"""目录浏览与新建文件夹接口（限制在允许目录内）"""
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.safety.whitelist import safety_manager

router = APIRouter()


@router.get("/browse")
async def browse_dir(path: str = ""):
    """浏览本地目录，返回子目录列表（限制在已允许的目录内）"""
    try:
        if not path:
            path = str(Path.home())
        p = Path(path).expanduser()
        if not p.exists() or not p.is_dir():
            return {"parent": "", "dirs": []}
        rp = p.resolve()
        if not safety_manager.is_path_allowed(rp):
            raise HTTPException(status_code=403, detail="该目录不在允许范围内")
        p = rp
        parent = str(p.parent) if p.parent != p else ""
        dirs = []
        try:
            for item in sorted(p.iterdir()):
                if item.is_dir() and not item.name.startswith("."):
                    dirs.append({"name": item.name, "path": str(item)})
        except PermissionError:
            pass
        return {"parent": parent, "current": str(p), "dirs": dirs[:100]}
    except HTTPException:
        raise
    except Exception as e:
        return {"parent": "", "dirs": [], "error": str(e)[:100]}


class NewFolderBody(BaseModel):
    path: str
    name: str


@router.post("/browse/new_folder")
async def new_folder(body: NewFolderBody):
    """在指定目录下创建新文件夹（只允许已授权目录 + 合法单层文件夹名）"""
    try:
        base = Path(body.path).expanduser()
        if not base.is_dir():
            raise HTTPException(status_code=400, detail="目标目录不存在")
        base = base.resolve()
        if not safety_manager.is_path_allowed(base):
            raise HTTPException(status_code=403, detail="该目录不在允许范围内")
        name = (body.name or "").strip()
        if (
            not name
            or name in (".", "..")
            or "/" in name
            or "\\" in name
            or "\x00" in name
            or Path(name).name != name
        ):
            raise HTTPException(status_code=400, detail="文件夹名不合法")
        p = (base / name).resolve()
        if not safety_manager.is_path_allowed(p):
            raise HTTPException(status_code=403, detail="目标路径不在允许范围内")
        p.mkdir(exist_ok=False)
        return {"ok": True, "path": str(p)}
    except HTTPException:
        raise
    except FileExistsError:
        raise HTTPException(status_code=400, detail="文件夹已存在")
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)[:100])