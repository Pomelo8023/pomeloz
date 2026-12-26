"""PomeloZ FastAPI 入口"""
import asyncio
import json
import logging
import os
import re
import sys
from contextlib import asynccontextmanager
from pathlib import Path

# Windows 上必须使用 ProactorEventLoop 才能支持子进程（run_shell）
if sys.platform == 'win32':
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

# 确保 backend 目录在 path 中
sys.path.insert(0, str(Path(__file__).parent.parent))

from fastapi import FastAPI, Request, Query, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse
import time
import traceback

from backend import __version__
from backend.api.rest import router as rest_router
from backend.api.fs_api import router as fs_router
from backend.api.settings_api import router as settings_router
from backend.api.ws import router as ws_router
from backend.api.export_api import router as export_router
from backend.api.system_api import router as system_router
from backend.config.settings import settings
from backend.monitor import monitor, PerformanceTimer

# 限制监控查询参数，避免一次拉取过多数据
LIMIT_MIN = 1
LIMIT_MAX = 100
TASK_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(name)s: %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S',
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期 - 启动和关闭时的初始化/清理"""
    # 启动时初始化
    os.makedirs(settings.data_dir, exist_ok=True)
    os.makedirs(settings.projects_dir, exist_ok=True)
    logger.info(f"后端启动成功，监听端口: {settings.port}")
    logger.info(f"数据目录: {settings.data_dir}")

    # 上次进程没跑完就退出的任务，磁盘上还写着 running，先对账成 interrupted
    try:
        from backend.agent.main_agent import MainAgent

        n = MainAgent.reconcile_orphan_tasks()
        if n:
            logger.info(f"对账完成：{n} 个残留 running 任务标为 interrupted")
    except Exception as e:
        logger.warning(f"任务状态对账失败（不影响启动）: {e}")

    # 启动 relay client（如果配置了 relay_url）
    from backend.api.relay_client import start_relay_client, stop_relay_client
    start_relay_client()

    yield
    # 关闭时清理
    stop_relay_client()
    logger.info("后端正在关闭...")


app = FastAPI(
    title="PomeloZ API",
    description="手机遥控 AI 写代码 - 后端服务",
    version=__version__,
    lifespan=lifespan,
)

# CORS - 允许手机端访问
# 安全说明：
# 1. allow_credentials=False（不允许携带 Cookie），认证依赖自定义 header X-PomeloZ-Token，
#    浏览器跨站请求无法自动携带该 header，杜绝 CSRF 型跨站调用。
# 2. allow_origins=["*"] 仅放开同源校验，实际访问仍必须通过 token 认证。
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)

app.include_router(rest_router, prefix="/api")
app.include_router(fs_router, prefix="/api")
app.include_router(settings_router, prefix="/api")
app.include_router(export_router, prefix="/api")
app.include_router(system_router, prefix="/api")
app.include_router(ws_router)


# ========== API 鉴权 ==========
# 除下面这几个入口外，所有 /api/* 都必须带 X-PomeloZ-Token（或 ?token=，
# 给 <a download> / <img> 这类没法加 header 的请求用）。
# 手机第一次连接走「扫二维码」——二维码里带 ?t=<token>，前端读到后存 localStorage。
PUBLIC_API_PATHS = {
    "/api/health",
    "/api/build",
    "/api/auth/bootstrap",
    # 手机还没有 token，这两个必须放行：
    # pair-code 只给本机看，pair 自带 6 位码 + 频率限制
    "/api/auth/pair-code",
    "/api/auth/pair",
}
# 附件不再公开：图片请求带 ?token=<api_token>（同下载接口），或 X-PomeloZ-Token 头
PUBLIC_API_PREFIXES: tuple = ()


@app.middleware("http")
async def require_api_token(request: Request, call_next):
    path = request.url.path
    if not path.startswith("/api/") or not settings.api_token:
        return await call_next(request)
    # 打包后的窗口来源是 tauri.localhost，跨源请求要先走 CORS 预检；
    # 预检不带自定义头，放它过去交给 CORS 中间件回
    if request.method == "OPTIONS":
        return await call_next(request)
    if path in PUBLIC_API_PATHS or path.startswith(PUBLIC_API_PREFIXES):
        return await call_next(request)

    from backend.api.auth import verify_token
    candidates = [
        request.headers.get("x-pomeloz-token") or "",
        # at = api token 的别名，避免和下载接口的投递令牌 token 撞名
        request.query_params.get("at") or "",
        request.query_params.get("token") or "",
    ]
    authed = any(verify_token(t) for t in candidates if t)
    if not authed and path == "/api/files/download":
        # 投递链接的 token= 是文件投递令牌（16 位随机 hex）：仅当能解析到有效投递文件时放行下载，
        # 不等同于 API 鉴权，更不能拿它访问其他接口。
        dt = request.query_params.get("token") or ""
        if dt:
            from backend.tools.deliver import resolve_token
            if resolve_token(dt) is not None:
                authed = True
    if not authed:
        return JSONResponse(
            {
                "error": "unauthorized",
                "code": "UNAUTHORIZED",
                "message": "未配对：请用手机扫描电脑「设置 → 连接手机」里的二维码",
            },
            status_code=401,
        )
    return await call_next(request)


@app.get("/api/auth/bootstrap")
async def auth_bootstrap(request: Request):
    """仅限本机（电脑上打开的页面）获取 token，手机端拿不到。"""
    host = request.client.host if request.client else ""
    if host not in ("127.0.0.1", "::1", "localhost"):
        return JSONResponse({"error": "只允许本机获取"}, status_code=403)
    return {"token": settings.api_token}


# ========== 手机配对码 ==========
# 二维码要走相机，很多人是在"电脑上看着手机"的场景里打开的，
# 加一个 6 位数字码：电脑页面显示，手机输进去即可，不用切换设备扫码。
_PAIR_TTL = 300
_pair_state = {"code": "", "exp": 0.0}
_pair_fails = {}  # ip -> [次数, 窗口起点]


def _issue_pair_code():
    import secrets

    now = time.time()
    if not _pair_state["code"] or now >= _pair_state["exp"]:
        _pair_state["code"] = f"{secrets.randbelow(1000000):06d}"
        _pair_state["exp"] = now + _PAIR_TTL
    return _pair_state["code"], int(_pair_state["exp"] - now)


@app.get("/api/auth/pair-code")
async def auth_pair_code(request: Request):
    """只给电脑本机看：设置页把码显示出来，手机端读不到。"""
    host = request.client.host if request.client else ""
    if host not in ("127.0.0.1", "::1", "localhost"):
        return JSONResponse({"error": "只允许本机获取"}, status_code=403)
    code, ttl = _issue_pair_code()
    return {"code": code, "expires_in": ttl}


@app.get("/api/auth/pair")
async def auth_pair(request: Request, code: str = Query("")):
    """手机用 6 位码换 token。同一 IP 5 分钟内最多试 10 次，防止被爆。"""
    ip = (request.client.host if request.client else "") or "unknown"
    now = time.time()
    rec = _pair_fails.get(ip)
    if rec and now - rec[1] > 300:
        rec = None
        _pair_fails.pop(ip, None)
    if rec and rec[0] >= 10:
        return JSONResponse({"error": "尝试次数过多，请 5 分钟后再试"}, status_code=429)

    current, _ttl = _issue_pair_code()
    if not code or not settings.api_token:
        ok = False
    else:
        ok = hmac_compare(code.strip(), current)

    if not ok:
        if rec:
            rec[0] += 1
        else:
            _pair_fails[ip] = [1, now]
        return JSONResponse({"error": "配对码不对或已过期"}, status_code=401)

    # 用过即废，避免同一个码被反复利用
    _pair_state["code"] = ""
    _pair_state["exp"] = 0.0
    _pair_fails.pop(ip, None)
    return {"token": settings.api_token}


def hmac_compare(a: str, b: str) -> bool:
    import hmac as _hmac

    return _hmac.compare_digest(a.encode(), b.encode())


# ========== 性能监控中间件 ==========
@app.middleware("http")
async def performance_monitor(request: Request, call_next):
    """记录每个 HTTP 请求的响应时间"""
    start_time = time.time()
    success = True
    try:
        response = await call_next(request)
        return response
    except Exception as e:
        success = False
        # 记录错误
        monitor.log_error(
            error_type=type(e).__name__,
            message=str(e),
            traceback=traceback.format_exc(),
            context={"path": request.url.path, "method": request.method},
        )
        raise
    finally:
        duration = (time.time() - start_time) * 1000
        # 只记录 API 请求，不记录静态文件
        if request.url.path.startswith("/api/"):
            monitor.log_performance(
                operation=f"{request.method} {request.url.path}",
                duration_ms=duration,
                success=success,
            )


# ========== 全局异常处理 ==========
@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    """全局异常处理 - 记录所有未捕获的异常"""
    monitor.log_error(
        error_type=type(exc).__name__,
        message=str(exc),
        traceback=traceback.format_exc(),
        context={"path": request.url.path, "method": request.method},
    )
    # 对外不泄露堆栈/内部路径，仅返回通用错误码和消息
    return JSONResponse(
        status_code=500,
        content={
            "error": "服务器内部错误",
            "code": "INTERNAL_ERROR",
            "message": "服务器内部错误，请稍后重试",
        },
    )


# ========== 监控 API ==========
def _allowed_roots() -> list:
    """可以直接被手机下载 / 在文件管理器中打开的本机目录。

    收敛到「用户目录 + 应用自己的目录 + 用户显式配置的项目根目录白名单」，
    保证在自定义根目录（如 D:/code）下的项目也能下载产物和定位文件。
    """
    roots = [
        Path(os.path.expanduser("~")),
        Path(settings.data_dir),
        Path(settings.projects_dir),
        Path(settings.config_dir),
        Path(settings.app_dir),
    ]
    try:
        from backend.safety.whitelist import safety_manager
        roots.extend(safety_manager.project_roots)
    except Exception:
        pass
    out = []
    for r in roots:
        try:
            out.append(r.expanduser().resolve())
        except Exception:
            pass
    return out


def _is_allowed_path(p: Path) -> bool:
    """路径是否落在允许目录内（防目录穿越 / UNC 外链）"""
    try:
        rp = p.expanduser().resolve()
    except Exception:
        return False
    if not rp.is_absolute():
        return False
    for root in _allowed_roots():
        if rp == root or root in rp.parents:
            return True
    return False


# ========== 项目列表（落本地文件，不进浏览器缓存）==========
def _projects_file() -> Path:
    return Path(settings.data_dir) / "projects.json"


def _migrate_task_project_path(old_path: str, new_path: str) -> int:
    """项目文件夹改名/搬家后，把旧任务上的 project_path 改到新路径。

    历史是按 project_path 精确过滤的，不迁移的话，用户一改路径就以为「对话全丢了」。
    按项目 id 对比新旧列表来触发，不做路径模糊匹配，避免把别的项目的记录串过来。
    """
    if not old_path or not new_path or old_path == new_path:
        return 0
    tasks_dir = Path(settings.data_dir) / "tasks"
    if not tasks_dir.is_dir():
        return 0
    try:
        old_key = os.path.normcase(str(Path(old_path).resolve()))
    except Exception:
        return 0
    moved = 0
    from backend.agent.main_agent import MainAgent
    for f in tasks_dir.glob("*.json"):
        if f.name.endswith(".meta.json"):
            continue
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            cur = data.get("project_path")
            if not cur:
                continue
            if os.path.normcase(str(Path(cur).resolve())) != old_key:
                continue
            # 走 agent 那把锁 + 原子写，别直接覆盖运行中任务的消息
            if MainAgent.update_task_fields(f.stem, project_path=new_path) is not None:
                moved += 1
        except Exception as e:
            logger.warning(f"迁移任务 {f.name} 的项目路径失败: {e}")
    return moved


@app.get("/api/projects")
async def get_projects():
    """项目列表：以磁盘上的 projects.json 为准，前端 localStorage 只是缓存"""
    f = _projects_file()
    if not f.is_file():
        return {"projects": [], "current_project_id": ""}
    try:
        import json

        data = json.loads(f.read_text(encoding="utf-8"))
        if isinstance(data, list):
            data = {"projects": data, "current_project_id": ""}
        return data
    except Exception as e:
        logger.warning(f"读取 projects.json 失败: {e}")
        return {"projects": [], "current_project_id": ""}


def _validate_project_dir(path: str) -> tuple[bool, str, Path | None]:
    """新增/变更项目路径的统一校验：必须存在、是目录、且位于允许的项目根目录内。"""
    from backend.safety.whitelist import safety_manager
    raw = str(path or "").strip()
    if not raw or len(raw) > 500:
        return False, "项目路径为空或过长", None
    try:
        p = Path(raw).expanduser()
        if not p.is_absolute():
            return False, "请填写绝对路径，例如 C:/Users/你/你的项目", None
        rp = p.resolve()
    except Exception:
        return False, "项目路径不合法", None
    if not rp.exists():
        return False, f"项目目录不存在：{rp}", None
    if not rp.is_dir():
        return False, f"项目路径不是文件夹：{rp}", None
    # 禁止把盘符根目录（C:\、/）本身当成项目
    try:
        if rp == Path(rp.anchor).resolve():
            return False, "不能把磁盘根目录直接添加为项目，请选择具体项目文件夹", None
    except Exception:
        pass
    if not safety_manager.is_project_root_allowed(rp):
        roots = "、".join(safety_manager.get_project_roots()[:5])
        return False, f"目录不在允许的项目根目录内：{rp}（当前允许：{roots}）", None
    return True, "", rp


@app.post("/api/projects/validate")
async def validate_project(payload: dict):
    """添加项目前的后端校验：路径存在且落在允许根目录内。"""
    ok, detail, rp = _validate_project_dir(str((payload or {}).get("path") or ""))
    if not ok:
        return JSONResponse({"ok": False, "error": detail}, status_code=400)
    return {"ok": True, "path": str(rp)}


@app.put("/api/projects")
async def put_projects(payload: dict):
    """整体覆盖写入（列表本身很小，不用增量）

    安全收口：新增/改路径的项目必须通过后端根目录白名单校验，
    不能只靠前端「确认目录可信」弹窗。老项目路径未变化时原样保留，避免升级时误伤。
    """
    import json

    projects = payload.get("projects")
    if not isinstance(projects, list):
        return JSONResponse({"error": "projects 必须是数组"}, status_code=400)
    clean = []
    for p in projects:
        if not isinstance(p, dict):
            continue
        path = str(p.get("path") or "").strip()
        name = str(p.get("name") or "").strip()
        if not path or not name:
            continue
        clean.append({
            "id": str(p.get("id") or "") or name,
            "name": name[:60],
            "path": path[:500],
            "createdAt": p.get("createdAt") or 0,
            "lastOpened": p.get("lastOpened") or 0,
        })

    clean = clean[:200]

    f = _projects_file()
    # 覆盖之前先读旧的：同一个项目 id 的 path 变了，说明用户改名/搬了文件夹
    old_by_id: dict[str, str] = {}
    if f.is_file():
        try:
            old_data = json.loads(f.read_text(encoding="utf-8"))
            old_list = old_data if isinstance(old_data, list) else old_data.get("projects", [])
            for p in old_list:
                if isinstance(p, dict) and p.get("id"):
                    old_by_id[str(p["id"])] = str(p.get("path") or "")
        except Exception:
            pass

    for p in clean:
        old = old_by_id.get(p["id"])
        try:
            same_old = bool(old) and os.path.normcase(str(Path(old).expanduser().resolve())) == os.path.normcase(str(Path(p["path"]).expanduser().resolve()))
        except Exception:
            same_old = False
        if same_old:
            continue
        ok, detail, normalized = _validate_project_dir(p["path"])
        if not ok:
            return JSONResponse({"error": detail}, status_code=400)
        if normalized is not None:
            p["path"] = str(normalized)

    for p in clean:
        old = old_by_id.get(p["id"])
        if old and old != p["path"]:
            moved = _migrate_task_project_path(old, p["path"])
            if moved:
                logger.info(f"项目路径变更 {old} -> {p['path']}，迁移了 {moved} 条历史")
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".json.tmp")
    try:
        tmp.write_text(
            json.dumps(
                {"projects": clean, "current_project_id": str(payload.get("current_project_id") or "")},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        tmp.replace(f)
    except Exception as e:
        logger.error(f"写 projects.json 失败: {e}")
        return JSONResponse({"error": "写入失败"}, status_code=500)
    return {"status": "ok", "count": len(clean)}


@app.get("/api/monitor/errors")
async def get_errors(limit: int = 20):
    """获取最近的错误日志"""
    return {"errors": monitor.get_recent_errors(limit)}


@app.get("/api/monitor/performance")
async def get_performance(limit: int = 50):
    """获取最近的性能数据"""
    return {"performance": monitor.get_recent_performance(limit)}


@app.get("/api/monitor/stats")
async def get_stats():
    """获取性能统计"""
    return monitor.get_performance_stats()


@app.delete("/api/monitor/logs")
async def clear_logs():
    """清空监控日志"""
    monitor.clear_logs()
    return {"status": "ok", "message": "监控日志已清空"}


@app.post("/api/open-file")
async def open_file_location(req: dict):
    """打开文件所在文件夹"""
    import subprocess
    import os
    path = req.get("path", "")
    if not path:
        return {"error": "path is required"}
    target = Path(os.path.normpath(path))
    if not _is_allowed_path(target):
        return JSONResponse({"error": "该路径不在允许范围内"}, status_code=403)
    try:
        subprocess.Popen(['explorer', '/select,', os.path.normpath(str(target))])
        return {"status": "ok"}
    except Exception as e:
        return {"error": str(e)}


@app.api_route("/api/files/download", methods=["GET", "HEAD"])
async def download_file(path: str = Query(None), token: str = Query(None), inline: bool = Query(False)):
    """下载文件到手机。

    两种用法：
    - ?token=xxx  —— AI 用 send_file_to_user 发出来的文件（推荐，链接里不带本地路径）
    - ?path=xxx   —— 直接按本地路径下载（工具卡片上的路径直连）
    """
    hit = None
    if token:
        from backend.tools.deliver import resolve_token
        hit = resolve_token(token)
        # token= 也可能被前端当 API 令牌带上来，解不出来但有 path 就继续走 path 分支
        if not hit and not path:
            return JSONResponse({"error": "文件已过期或不存在"}, status_code=404)
    if hit:
        f, meta = hit
        if not f.is_file():
            return JSONResponse({"error": "文件已过期或不存在"}, status_code=404)
        name = meta.get("name") or f.name
        return FileResponse(
            str(f),
            headers={"Content-Disposition": _disposition("inline" if inline else "attachment", name)},
        )

    if not path:
        return JSONResponse({"error": "需要 token 或 path 参数"}, status_code=400)
    p = Path(path).expanduser()
    if not _is_allowed_path(p):
        return JSONResponse({"error": "该路径不在允许范围内"}, status_code=403)
    p = p.resolve()
    if not p.is_file():
        return JSONResponse({"error": "文件不存在"}, status_code=404)
    return FileResponse(
        str(p),
        headers={"Content-Disposition": _disposition("inline" if inline else "attachment", p.name)},
    )


@app.get("/api/uploads/{name}")
async def get_upload(name: str):
    """对话里的图片附件（前端回显历史消息时用）"""
    safe = re.sub(r"[^A-Za-z0-9_.-]", "", name)
    if not safe:
        return JSONResponse({"error": "非法文件名"}, status_code=400)
    p = Path(settings.data_dir) / "uploads" / safe
    if not p.is_file():
        return JSONResponse({"error": "图片不存在"}, status_code=404)
    return FileResponse(str(p))


def _disposition(kind: str, name: str) -> str:
    """Content-Disposition：同时给 ASCII 兜底名和 RFC 5987 的 UTF-8 真名。
    Android 上不少下载器只认 filename="..."，iOS/Chrome 认 filename*=，两个都给最稳。
    """
    from urllib.parse import quote
    ascii_name = name.encode("ascii", "ignore").decode().replace('"', "_").strip()
    if not ascii_name or ascii_name.startswith("."):
        ascii_name = "pomeloz-file" + (Path(name).suffix or "")
    return f'{kind}; filename="{ascii_name}"; filename*=UTF-8\'\'{quote(name, safe="")}'


def _get_lan_ip() -> str:
    """获取本机局域网IP"""
    import socket
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


@app.get("/api/connect-info")
async def connect_info():
    """返回当前局域网连接信息（IP动态获取），链接里带 token，扫码即可配对"""
    ip = _get_lan_ip()
    url = f"http://{ip}:{settings.port}"
    if settings.api_token:
        url += f"/?t={settings.api_token}"
    return {
        "ip": ip,
        "port": settings.port,
        "url": url,
    }


@app.get("/api/connect-qr")
async def connect_qr():
    """动态生成连接二维码PNG（二维码里带 token，扫码即完成配对）"""
    import io
    import qrcode
    ip = _get_lan_ip()
    url = f"http://{ip}:{settings.port}"
    if settings.api_token:
        url += f"/?t={settings.api_token}"
    img = qrcode.make(url)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    from fastapi.responses import Response
    return Response(content=buf.getvalue(), media_type="image/png")


@app.get("/")
async def root():
    """根路径：如果前端已构建，返回 index.html；否则返回 API 信息"""
    index_path = DIST_DIR / "index.html"
    if index_path.exists():
        return FileResponse(str(index_path), headers=dict(_SPA_HTML_HEADERS))
    return {
        "name": "PomeloZ",
        "version": __version__,
        "status": "running",
        "docs": "/docs",
    }


# ========== 前端静态文件托管 ==========
# 生产模式：前端构建后的 dist 目录由后端统一托管
# 这样只需要启动后端，手机访问 http://IP:8765 就能同时用前端和后端
import sys
if getattr(sys, 'frozen', False):
    # 打包后前端的三种来路，按优先级：
    # 1) 启动器（Tauri）用 POMELOZ_DIST_DIR 指定的安装目录里的 dist
    # 2) exe 旁边放一个 dist（手动换前端 / 便携版）
    # 3) exe 内部自带的（老版本才有，新包已不再内嵌）
    _env_dist = os.environ.get("POMELOZ_DIST_DIR")
    _exe_side_dist = Path(sys.executable).parent / "dist"
    if _env_dist and (Path(_env_dist) / "index.html").is_file():
        DIST_DIR = Path(_env_dist)
    elif (_exe_side_dist / "index.html").is_file():
        DIST_DIR = _exe_side_dist
    else:
        DIST_DIR = Path(sys._MEIPASS) / "dist"
else:
    DIST_DIR = Path(__file__).parent.parent / "dist"
# 纵深防御 CSP：脚本只允许同源外部文件（构建产物无内联脚本，不加 unsafe-inline/unsafe-eval）；
# 内联样式因组件动态 style 属性保留 unsafe-inline；图片允许 Markdown 外链与本地附件；
# connect 放开 http/ws(s) 以兼容局域网 IP 访问后端，不加 upgrade-insecure-requests 避免局域网 HTTP 被升级。
SPA_CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob: http: https:; "
    "font-src 'self' data:; "
    "connect-src 'self' ws: wss: http: https:; "
    "media-src 'self' blob: data:; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "frame-ancestors 'self'; "
    "form-action 'self'"
)
_SPA_HTML_HEADERS = {
    "Content-Security-Policy": SPA_CONTENT_SECURITY_POLICY,
    "Cache-Control": "no-cache, no-store, must-revalidate",
    "Pragma": "no-cache",
    "Expires": "0",
}

if DIST_DIR.exists():
    # 挂载静态资源目录（JS/CSS/图片等）
    app.mount("/assets", StaticFiles(directory=str(DIST_DIR / "assets")), name="assets")

    @app.get("/api/build")
    async def frontend_build():
        """当前前端构建标识。

        手机端会把页面一直挂在后台不刷新，改了前端也看不到效果——只能靠这个接口
        对比 bundle 名，发现有新版就提示用户刷一下。只回文件名，不暴露磁盘路径。
        """
        try:
            names = sorted(p.name for p in (DIST_DIR / "assets").glob("index-*.js"))
        except Exception:
            names = []
        return {"build": names[-1] if names else ""}

    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str):
        """SPA 路由支持：所有非 API 路径都返回 index.html，由前端路由处理"""
        # API 和 WebSocket 路径不处理（由其他路由处理）
        if full_path.startswith("api/") or full_path.startswith("ws") or full_path == "docs" or full_path.startswith("openapi") or full_path == "health":
            return {"error": "not found"}

        # 优先返回具体文件（如 favicon.ico, index.html 等）
        # 安全修复：使用 resolve() 规范化路径，检查是否在 DIST_DIR 内，防止路径遍历
        file_path = (DIST_DIR / full_path).resolve()
        dist_resolved = DIST_DIR.resolve()
        if file_path.is_file() and (file_path == dist_resolved or dist_resolved in file_path.parents):
            if file_path.suffix.lower() == ".html":
                return FileResponse(str(file_path), headers=dict(_SPA_HTML_HEADERS))
            return FileResponse(str(file_path))

        # 否则返回 index.html（SPA 路由），禁止缓存确保手机拿到最新版
        index_path = DIST_DIR / "index.html"
        if index_path.exists():
            return FileResponse(str(index_path), headers=dict(_SPA_HTML_HEADERS))

        return {"error": "前端未构建，请运行 npm run build"}


def _relink_root_log_stream(stream) -> int:
    """把 root logger 上绑定到 None 的 StreamHandler 改接到 stream。

    模块导入时 logging.basicConfig() 已经跑过，而无窗口 exe 里那会儿 sys.stderr 还是 None，
    handler.stream 就永久绑成了 None；之后再把 sys.stderr 指向日志文件也没用，
    每条日志都会抛 "Logging error: 'NoneType' object has no attribute 'write'"。
    返回重新接上的 handler 数量。
    """
    fixed = 0
    for h in list(logging.getLogger().handlers):
        try:
            if getattr(h, "stream", "missing") is None:
                if hasattr(h, "setStream"):
                    h.setStream(stream)
                else:
                    h.stream = stream
                fixed += 1
        except Exception:
            pass
    return fixed


if __name__ == "__main__":
    import uvicorn

    # 打包成无控制台窗口的 exe 时（Tauri 双击启动就是这样），
    # sys.stdout / sys.stderr 是 None，uvicorn 配日志会在 isatty() 上直接崩，
    # 表现就是"打包后点了没反应"。这里把输出接到本地日志文件。
    if sys.stdout is None or sys.stderr is None:
        _log_stream = None
        try:
            _log_dir = Path(settings.data_dir)
            _log_dir.mkdir(parents=True, exist_ok=True)
            _log_file = _log_dir / "backend.log"
            # 超过 5MB 先挪走一份，长期运行不会把盘写满
            try:
                if _log_file.exists() and _log_file.stat().st_size > 5 * 1024 * 1024:
                    _bak = _log_file.with_name("backend.log.1")
                    if _bak.exists():
                        _bak.unlink()
                    _log_file.rename(_bak)
            except Exception:
                pass
            _log_stream = open(_log_file, "a", encoding="utf-8", buffering=1)
        except Exception:
            try:
                _log_stream = open(os.devnull, "w", encoding="utf-8")
            except Exception:
                pass
        if _log_stream is not None:
            if sys.stdout is None:
                sys.stdout = _log_stream
            if sys.stderr is None:
                sys.stderr = _log_stream
            # 关键：导入期 basicConfig 建的 handler 还绑着 None，必须一起改接过来，
            # 否则业务日志全变成 Logging error 堆栈（backend.log 里刷爆、真实日志丢失）
            _relink_root_log_stream(_log_stream)

    if getattr(sys, "frozen", False) or not settings.debug:
        # 打包成 exe 后（PyInstaller 冻结态）入口脚本是 __main__，包内不一定能按
        # "backend.main:app" 这个导入字符串再导一次（会报 Could not import module "backend.main"），
        # 所以直接传 app 对象启动；非调试态也走这里，省掉多余的导入解析。
        uvicorn.run(app, host="0.0.0.0", port=settings.port, log_level="info")
    else:
        uvicorn.run(
            "backend.main:app",
            host="0.0.0.0",
            port=settings.port,
            reload=True,
        )
