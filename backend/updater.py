"""应用内升级 / 备份 / 回滚。

升级源是一个 manifest.json：
    {"version": "0.2.0", "notes": "更新说明", "url": "PomeloZ_0.2.0.zip", "sha256": "..."}
升级包 zip 根目录需包含 `backend.exe` 和 `dist/`（dist/index.html 必须存在）。

安全策略：
- 必须校验 sha256；zip 解压禁止路径穿越，且只允许 backend.exe 与 dist/*。
- 覆盖前自动备份当前版本；替换失败时脚本自动回滚并用旧版本重启。
- 升级/回滚通过独立后台脚本在旧进程退出后执行，避免 Windows 占用正在运行的 exe。
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import sys
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Optional

from backend import __version__
from backend.config.settings import settings

MAX_MANIFEST_BYTES = 256 * 1024
MAX_PACKAGE_BYTES = 600 * 1024 * 1024
MAX_BACKUPS = 3
UPDATE_SIGNATURE_ALGORITHM = "rsa-sha256"

# 升级清单签名公钥（RSA-2048）。私钥只保存在发布机器
# ~/.pomeloz/updater_signing_key.pem，由 scripts/make-update.mjs 签名。
UPDATE_PUBLIC_KEY_PEM = """-----BEGIN PUBLIC KEY-----
MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAnUslBcA9eTHMPvVMobDx
Q+XvVANHX5nKIGNPDALgm3VNIK4ak0y9/smwsn2kf86rFt9BzLMVoMYgDa9uqHVB
O2EtDG9iD3hNxifA50E9yi9d+PJwpkNmXDatbvof7CGE7NdI4eUNa6VdE+K5v338
EXXtA84gkb+NQ4nwF8fg3Oc0eBI6ub8XCuU76E2VamjFfxZ+UiuZbGrMfpdTnYfB
6V7v51r+oNYYt4KigyXsRWn9hVosEo8WO0qrVzVajFTVP5em5p1q7OpMUvn6CvDe
qpOsWkXdrQ3i2Gm1RrFO9A4NiJZnVQD1r2jNb63aEfU/0d37dzqqMOxRd4gASipr
BwIDAQAB
-----END PUBLIC KEY-----"""


def canonical_manifest_payload(manifest: dict) -> bytes:
    """签名/验签使用的规范化 JSON：去掉 signature，键排序、无空白、UTF-8。"""
    payload = {k: v for k, v in manifest.items() if k != "signature"}
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _der_read_tlv(data: bytes, offset: int) -> tuple[int, bytes, int]:
    if offset + 2 > len(data):
        raise ValueError("DER 数据不完整")
    tag = data[offset]
    offset += 1
    first = data[offset]
    offset += 1
    if first & 0x80:
        n = first & 0x7F
        if n == 0 or n > 4 or offset + n > len(data):
            raise ValueError("DER 长度非法")
        length = int.from_bytes(data[offset:offset + n], "big")
        offset += n
    else:
        length = first
    if offset + length > len(data):
        raise ValueError("DER 内容不完整")
    return tag, data[offset:offset + length], offset + length


def _parse_rsa_public_key(pem: str | None = None) -> tuple[int, int]:
    """从 SPKI PEM 解析 RSA 公钥，返回 (n, e)。不依赖第三方加密库。"""
    text = (pem if pem is not None else UPDATE_PUBLIC_KEY_PEM) or ""
    lines = [ln.strip() for ln in text.strip().splitlines() if ln.strip() and not ln.strip().startswith("-----")]
    if not lines:
        raise ValueError("未配置升级签名公钥")
    der = base64.b64decode("".join(lines), validate=True)
    tag, spki, _ = _der_read_tlv(der, 0)
    if tag != 0x30:
        raise ValueError("公钥格式不正确")
    _alg_tag, _alg, idx = _der_read_tlv(spki, 0)
    bit_tag, bit, _ = _der_read_tlv(spki, idx)
    if bit_tag != 0x03 or not bit or bit[0] != 0:
        raise ValueError("公钥 BIT STRING 不正确")
    rsa_der = bit[1:]
    seq_tag, seq, _ = _der_read_tlv(rsa_der, 0)
    if seq_tag != 0x30:
        raise ValueError("RSA 公钥格式不正确")
    n_tag, n_raw, idx2 = _der_read_tlv(seq, 0)
    e_tag, e_raw, _ = _der_read_tlv(seq, idx2)
    if n_tag != 0x02 or e_tag != 0x02:
        raise ValueError("RSA 公钥整数格式不正确")
    return int.from_bytes(n_raw, "big"), int.from_bytes(e_raw, "big")


def verify_manifest_signature(manifest: dict, public_key_pem: str | None = None) -> bool:
    """验证 manifest 的 RSA-SHA256 PKCS#1 v1.5 签名。"""
    try:
        alg = str(manifest.get("signature_algorithm") or "").strip().lower()
        if alg != UPDATE_SIGNATURE_ALGORITHM:
            return False
        sig_b64 = str(manifest.get("signature") or "").strip()
        if not sig_b64:
            return False
        sig = base64.b64decode(sig_b64, validate=True)
        n, e = _parse_rsa_public_key(public_key_pem)
        k = (n.bit_length() + 7) // 8
        if len(sig) != k:
            return False
        s = int.from_bytes(sig, "big")
        if s >= n:
            return False
        em = pow(s, e, n).to_bytes(k, "big")
        digest_info = bytes.fromhex("3031300d060960864801650304020105000420") + hashlib.sha256(
            canonical_manifest_payload(manifest)
        ).digest()
        if len(em) < len(digest_info) + 11 or em[0] != 0 or em[1] != 1:
            return False
        sep = em.find(b"\x00", 2)
        if sep < 10:
            return False
        return em[2:sep] == b"\xff" * (sep - 2) and em[sep + 1:] == digest_info
    except Exception:
        return False


def _require_https(url: str, what: str) -> None:
    scheme = urllib.parse.urlparse(str(url or "")).scheme.lower()
    if scheme != "https":
        raise ValueError(f"{what}必须使用 HTTPS（当前为 {scheme or '未知'}）")


def _updater_root() -> Path:
    return Path(settings.data_dir) / "updater"


def backups_root() -> Path:
    return _updater_root() / "backups"


def downloads_root() -> Path:
    return _updater_root() / "downloads"


def staging_root() -> Path:
    return _updater_root() / "staging"


def scripts_root() -> Path:
    return _updater_root() / "scripts"


def version_tuple(v: str) -> tuple:
    nums = [int(x) for x in re.findall(r"\d+", str(v or ""))]
    return tuple(nums) if nums else (0,)


def is_newer(latest: str, current: str) -> bool:
    return version_tuple(latest) > version_tuple(current)


def _resolve_source(source: str) -> tuple[str, str]:
    """把 manifest 来源解析成 ('http', url) 或 ('file', path)。"""
    raw = str(source or "").strip()
    if not raw:
        raise ValueError("还没有配置升级源（manifest.json 地址或本地路径）")
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme == "http":
        raise ValueError("远程升级源必须使用 HTTPS")
    if parsed.scheme == "https":
        return "http", raw
    if parsed.scheme == "file":
        path = urllib.request.url2pathname(parsed.path)
        return "file", path
    if re.match(r"^[A-Za-z]:[\\/]", raw) or raw.startswith(("/", "\\")):
        return "file", raw
    raise ValueError("升级源只支持 http/https 地址或本地 manifest.json 路径")


def _read_manifest(source: str) -> tuple[dict, str, str]:
    """返回 (manifest dict, kind, base)。base 用于解析相对包地址。"""
    kind, target = _resolve_source(source)
    if kind == "http":
        _require_https(target, "远程升级源")
        req = urllib.request.Request(target, headers={"User-Agent": "PomeloZ-Updater"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            final_url = resp.geturl()
            _require_https(final_url, "远程升级源（含重定向）")
            raw = resp.read(MAX_MANIFEST_BYTES + 1)
        if len(raw) > MAX_MANIFEST_BYTES:
            raise ValueError("manifest 文件过大")
        base = final_url
    else:
        p = Path(target).expanduser()
        if not p.is_file():
            raise ValueError(f"找不到升级清单：{p}")
        raw = p.read_bytes()
        base = str(p.parent)
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception as e:
        raise ValueError(f"升级清单不是合法 JSON: {e}")
    if not isinstance(data, dict):
        raise ValueError("升级清单格式不正确")
    if not str(data.get("version") or "").strip():
        raise ValueError("升级清单缺少 version")
    if not verify_manifest_signature(data):
        raise ValueError("升级清单签名校验失败（清单可能被篡改、缺少签名或公钥不匹配）")
    return data, kind, base


def _resolve_package_ref(manifest: dict, kind: str, base: str) -> tuple[str, str]:
    url = str(manifest.get("url") or manifest.get("package_url") or "").strip()
    if not url:
        raise ValueError("升级清单缺少升级包 url")
    if kind == "http":
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme == "http":
            raise ValueError("升级包地址必须使用 HTTPS")
        if parsed.scheme == "https":
            _require_https(url, "升级包地址")
            return "http", url
        if parsed.scheme == "file" or re.match(r"^[A-Za-z]:[\\/]", url):
            raise ValueError("远程升级清单不能指向本地文件")
        joined = urllib.parse.urljoin(base, url)
        _require_https(joined, "升级包地址")
        return "http", joined
    # 本地清单：相对路径相对于清单所在目录
    p = Path(url).expanduser()
    if not p.is_absolute():
        p = Path(base) / p
    return "file", str(p)


def check_update(source: Optional[str] = None, current_version: Optional[str] = None) -> dict:
    """只检查不下载：返回当前版本、最新版本、是否可升级和更新说明。"""
    src = settings.update_manifest_url if source is None else source
    cur = current_version or __version__
    out = {
        "configured": bool(str(src or "").strip()),
        "current_version": cur,
        "latest_version": "",
        "update_available": False,
        "notes": "",
        "sha256": "",
        "signed": False,
    }
    if not out["configured"]:
        out["message"] = "尚未配置升级源"
        return out
    try:
        manifest, kind, base = _read_manifest(src)
    except Exception as e:
        out["message"] = f"检查更新失败：{e}"
        return out
    latest = str(manifest.get("version") or "").strip()
    out["latest_version"] = latest
    out["notes"] = str(manifest.get("notes") or "")[:2000]
    out["sha256"] = str(manifest.get("sha256") or "").strip().lower()
    out["signed"] = True
    out["update_available"] = is_newer(latest, cur)
    out["message"] = "发现新版本" if out["update_available"] else "已是最新版本"
    return out


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _download_package(kind: str, target: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".tmp")
    if kind == "file":
        p = Path(target).expanduser()
        if not p.is_file():
            raise ValueError(f"找不到升级包：{p}")
        if p.stat().st_size > MAX_PACKAGE_BYTES:
            raise ValueError("升级包过大")
        shutil.copy2(p, tmp)
    else:
        _require_https(target, "升级包地址")
        req = urllib.request.Request(target, headers={"User-Agent": "PomeloZ-Updater"})
        total = 0
        with urllib.request.urlopen(req, timeout=30) as resp, tmp.open("wb") as f:
            _require_https(resp.geturl(), "升级包地址（含重定向）")
            while True:
                chunk = resp.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_PACKAGE_BYTES:
                    raise ValueError("升级包过大")
                f.write(chunk)
    tmp.replace(dest)


def _safe_extract_package(zip_path: Path, dest_dir: Path) -> Path:
    """解压升级包到 dest_dir；只允许 backend.exe 和 dist/*，禁止路径穿越。"""
    if dest_dir.exists():
        shutil.rmtree(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    root = dest_dir.resolve()
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
        if not names:
            raise ValueError("升级包是空的")
        for info in zf.infolist():
            name = info.filename.replace("\\", "/")
            if name.endswith("/"):
                continue
            if name.startswith("/") or ".." in Path(name).parts or ":" in name.split("/")[0]:
                raise ValueError(f"升级包包含非法路径：{name}")
            first = name.split("/", 1)[0]
            if first not in ("backend.exe", "dist"):
                raise ValueError(f"升级包包含不允许的文件：{name}")
            out_path = (dest_dir / name).resolve()
            try:
                out_path.relative_to(root)
            except ValueError:
                raise ValueError(f"升级包包含非法路径：{name}")
            out_path.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, out_path.open("wb") as dst:
                shutil.copyfileobj(src, dst)
    if not (dest_dir / "backend.exe").is_file():
        raise ValueError("升级包缺少 backend.exe")
    if not (dest_dir / "dist" / "index.html").is_file():
        raise ValueError("升级包缺少 dist/index.html")
    return dest_dir


def stage_package(source: Optional[str] = None, current_version: Optional[str] = None) -> dict:
    """下载并校验升级包，解压到 staging；不替换当前运行文件。"""
    src = settings.update_manifest_url if source is None else source
    manifest, kind, base = _read_manifest(src)
    latest = str(manifest.get("version") or "").strip()
    cur = current_version or __version__
    if not is_newer(latest, cur):
        raise ValueError(f"当前已是最新版本（{cur}），无需升级")
    sha_expected = str(manifest.get("sha256") or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", sha_expected):
        raise ValueError("升级清单缺少合法的 sha256，拒绝安装未校验的包")
    pkg_kind, pkg_target = _resolve_package_ref(manifest, kind, base)
    safe_ver = re.sub(r"[^A-Za-z0-9._-]", "_", latest)[:40] or "new"
    zip_path = downloads_root() / f"PomeloZ_{safe_ver}.zip"
    _download_package(pkg_kind, pkg_target, zip_path)
    actual = _sha256_file(zip_path)
    if actual != sha_expected:
        try:
            zip_path.unlink()
        except Exception:
            pass
        raise ValueError("升级包 sha256 校验失败，已拒绝安装")
    stage_dir = staging_root() / safe_ver
    _safe_extract_package(zip_path, stage_dir)
    meta = {"version": latest, "notes": str(manifest.get("notes") or "")[:2000],
            "staged_at": time.time(), "stage_dir": str(stage_dir), "sha256": actual}
    (stage_dir / "staged.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return meta


def backup_current(app_home: Path, dist_dir: Optional[Path], version: str,
                   label: str = "", backup_root: Optional[Path] = None) -> dict:
    """备份当前 backend.exe + dist 到备份目录。"""
    app_home = Path(app_home).resolve()
    dist_dir = Path(dist_dir).resolve() if dist_dir else (app_home / "dist")
    root = Path(backup_root) if backup_root else backups_root()
    backup_id = f"{time.strftime('%Y%m%d-%H%M%S')}-{re.sub(r'[^A-Za-z0-9._-]', '_', version)[:30]}"
    dest = root / backup_id
    suffix = 1
    while dest.exists():
        suffix += 1
        dest = root / f"{backup_id}-{suffix}"
    dest.mkdir(parents=True, exist_ok=False)
    exe = app_home / "backend.exe"
    if not exe.is_file():
        shutil.rmtree(dest, ignore_errors=True)
        raise ValueError(f"找不到当前后端程序：{exe}")
    shutil.copy2(exe, dest / "backend.exe")
    if dist_dir.is_dir():
        shutil.copytree(dist_dir, dest / "dist")
    meta = {
        "id": dest.name,
        "version": version,
        "label": label or f"v{version}",
        "created_at": time.time(),
        "has_dist": (dest / "dist" / "index.html").is_file(),
    }
    (dest / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    # 只保留最近 MAX_BACKUPS 个备份，避免无限占磁盘
    try:
        all_b = sorted(root.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True)
        dirs = [p for p in all_b if p.is_dir() and (p / "meta.json").is_file()]
        for old in dirs[MAX_BACKUPS:]:
            shutil.rmtree(old, ignore_errors=True)
    except Exception:
        pass
    return meta


def list_backups(backup_root: Optional[Path] = None) -> list[dict]:
    root = Path(backup_root) if backup_root else backups_root()
    if not root.is_dir():
        return []
    out = []
    for d in root.iterdir():
        if not d.is_dir():
            continue
        meta_path = d / "meta.json"
        if not meta_path.is_file():
            continue
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        meta["id"] = d.name
        meta["available"] = (d / "backend.exe").is_file()
        out.append(meta)
    out.sort(key=lambda x: x.get("created_at") or 0, reverse=True)
    return out


def _ps_quote(s: str) -> str:
    return "'" + str(s).replace("'", "''") + "'"


def _start_cmd(app_home: str, dist_dir: str, log_prefix: Optional[str] = None) -> str:
    # 脚本可能由冻结版 backend.exe 间接启动，务必清掉 PyInstaller 的子进程标记，
    # 否则新启动的 backend.exe 会错误复用旧解包目录并卡住。
    cmd = (
        "Get-ChildItem Env: | Where-Object { $_.Name -like '_PYI_*' -or $_.Name -like '_MEIPASS*' } | "
        "ForEach-Object { Remove-Item -LiteralPath (\"Env:\" + $_.Name) -ErrorAction SilentlyContinue }\n"
        f"$env:POMELOZ_DIST_DIR = {_ps_quote(dist_dir)}\n"
        f"Start-Process -FilePath (Join-Path {_ps_quote(app_home)} 'backend.exe') "
        f"-WorkingDirectory {_ps_quote(app_home)} -WindowStyle Hidden"
    )
    if log_prefix:
        out_log = log_prefix + ".out.log"
        err_log = log_prefix + ".err.log"
        cmd += (
            f" -RedirectStandardOutput {_ps_quote(out_log)}"
            f" -RedirectStandardError {_ps_quote(err_log)}"
        )
    return cmd


def write_apply_script(pid: int, app_home: Path, stage_dir: Path, backup_dir: Path,
                       script_path: Path) -> Path:
    script_path.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        app_s, stage_s, backup_s = str(app_home), str(stage_dir), str(backup_dir)
        dist_s = str(Path(app_home) / "dist")
        content = f"""$ErrorActionPreference = 'Stop'
$targetPid = {int(pid)}
$deadline = (Get-Date).AddSeconds(45)
while ((Get-Process -Id $targetPid -ErrorAction SilentlyContinue) -and ((Get-Date) -lt $deadline)) {{ Start-Sleep -Milliseconds 300 }}
Start-Sleep -Milliseconds 800
$appHome = {_ps_quote(app_s)}
$stage = {_ps_quote(stage_s)}
$backup = {_ps_quote(backup_s)}
$distDir = {_ps_quote(dist_s)}
function Copy-WithRetry {{
  param([string]$From, [string]$To, [bool]$IsDir = $false)
  # PyInstaller 单文件版可能还有子进程短暂占用文件：多试几次，不要一次失败就放弃
  for ($i = 0; $i -lt 40; $i++) {{
    try {{
      if ($IsDir) {{
        if (Test-Path -LiteralPath $To) {{ Remove-Item -LiteralPath $To -Recurse -Force -ErrorAction Stop }}
        Copy-Item -LiteralPath $From -Destination $To -Recurse -Force -ErrorAction Stop
      }} else {{
        Copy-Item -LiteralPath $From -Destination $To -Force -ErrorAction Stop
      }}
      return $true
    }} catch {{
      Start-Sleep -Milliseconds 500
    }}
  }}
  return $false
}}
$ok = Copy-WithRetry (Join-Path $stage 'backend.exe') (Join-Path $appHome 'backend.exe') $false
if ($ok) {{
  $ok = Copy-WithRetry (Join-Path $stage 'dist') $distDir $true
}}
if (-not $ok) {{
  # 任何一步失败：恢复升级前的备份，保证至少还能启动旧版本
  [void](Copy-WithRetry (Join-Path $backup 'backend.exe') (Join-Path $appHome 'backend.exe') $false)
  if (Test-Path -LiteralPath (Join-Path $backup 'dist')) {{
    [void](Copy-WithRetry (Join-Path $backup 'dist') $distDir $true)
  }}
}}
Start-Sleep -Milliseconds 1200
{_start_cmd(app_s, dist_s, str(script_path.parent / f"start-{script_path.stem}"))}
"""
    else:
        content = f"""#!/bin/sh
while kill -0 {int(pid)} 2>/dev/null; do sleep 1; done
sleep 1
cp {stage_dir}/backend.exe {app_home}/backend.exe || {{
  cp {backup_dir}/backend.exe {app_home}/backend.exe 2>/dev/null
}}
rm -rf {app_home}/dist
cp -R {stage_dir}/dist {app_home}/dist || {{
  rm -rf {app_home}/dist
  cp -R {backup_dir}/dist {app_home}/dist 2>/dev/null
}}
unset _PYI_ARCHIVE_FILE _PYI_APPLICATION_HOME_DIR _PYI_PARENT_PROCESS_LEVEL _PYI_SPLASH_IPC _MEIPASS _MEIPASS2 2>/dev/null
cd {app_home} && POMELOZ_DIST_DIR={app_home}/dist nohup ./backend.exe >/dev/null 2>&1 &
"""
    script_path.write_text(content, encoding="utf-8-sig" if sys.platform == "win32" else "utf-8")
    return script_path


def write_rollback_script(pid: int, app_home: Path, backup_dir: Path, script_path: Path) -> Path:
    script_path.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        app_s, backup_s = str(app_home), str(backup_dir)
        dist_s = str(Path(app_home) / "dist")
        content = f"""$ErrorActionPreference = 'Stop'
$targetPid = {int(pid)}
$deadline = (Get-Date).AddSeconds(45)
while ((Get-Process -Id $targetPid -ErrorAction SilentlyContinue) -and ((Get-Date) -lt $deadline)) {{ Start-Sleep -Milliseconds 300 }}
Start-Sleep -Milliseconds 800
$appHome = {_ps_quote(app_s)}
$backup = {_ps_quote(backup_s)}
$distDir = {_ps_quote(dist_s)}
function Rollback-CopyWithRetry {{
  param([string]$From, [string]$To, [bool]$IsDir = $false)
  for ($i = 0; $i -lt 40; $i++) {{
    try {{
      if ($IsDir) {{
        if (Test-Path -LiteralPath $To) {{ Remove-Item -LiteralPath $To -Recurse -Force -ErrorAction Stop }}
        Copy-Item -LiteralPath $From -Destination $To -Recurse -Force -ErrorAction Stop
      }} else {{
        Copy-Item -LiteralPath $From -Destination $To -Force -ErrorAction Stop
      }}
      return $true
    }} catch {{
      Start-Sleep -Milliseconds 500
    }}
  }}
  return $false
}}
[void](Rollback-CopyWithRetry (Join-Path $backup 'backend.exe') (Join-Path $appHome 'backend.exe') $false)
if (Test-Path -LiteralPath (Join-Path $backup 'dist')) {{
  [void](Rollback-CopyWithRetry (Join-Path $backup 'dist') $distDir $true)
}}
Start-Sleep -Milliseconds 1200
{_start_cmd(app_s, dist_s, str(script_path.parent / f"start-{script_path.stem}"))}
"""
    else:
        content = f"""#!/bin/sh
while kill -0 {int(pid)} 2>/dev/null; do sleep 1; done
sleep 1
cp {backup_dir}/backend.exe {app_home}/backend.exe
if [ -d {backup_dir}/dist ]; then rm -rf {app_home}/dist; cp -R {backup_dir}/dist {app_home}/dist; fi
unset _PYI_ARCHIVE_FILE _PYI_APPLICATION_HOME_DIR _PYI_PARENT_PROCESS_LEVEL _PYI_SPLASH_IPC _MEIPASS _MEIPASS2 2>/dev/null
cd {app_home} && POMELOZ_DIST_DIR={app_home}/dist nohup ./backend.exe >/dev/null 2>&1 &
"""
    script_path.write_text(content, encoding="utf-8-sig" if sys.platform == "win32" else "utf-8")
    return script_path