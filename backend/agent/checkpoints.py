"""写文件前的存档（checkpoint）与内容去重。

两个问题：
1. 模型最爱干的事——把一模一样的内容再写一遍（重试、改完忘了、以为没写成功）。
   于是每次改动都白跑一遍检查、白占一次审批。这里用内容哈希挡掉。
2. 改坏了没法退。写之前把旧版本存一份到
   `<data_dir>/checkpoints/<task_id>/`，同一个文件每次任务最多留 5 个版本、单文件 2MB 上限。

用 contextvar 传 task_id，工具函数不用改签名。
"""
from __future__ import annotations

import contextvars
import hashlib
import json
import logging
import shutil
import threading
import time
from pathlib import Path
from typing import Optional

from backend.config.settings import settings

logger = logging.getLogger(__name__)

CKPT_DIR = Path(settings.data_dir) / "checkpoints"
MAX_VERSIONS = 5
MAX_BYTES = 2 * 1024 * 1024
# 这些目录里的文件不值得存
SKIP_PARTS = {"node_modules", ".git", ".venv", "dist", "__pycache__", ".pytest_cache", "venv"}
_ROLLBACK_LOCK = threading.RLock()

_current_task: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("pomeloz_task_id", default=None)


def set_current_task(task_id: Optional[str]) -> None:
    _current_task.set(task_id)


def current_task() -> Optional[str]:
    return _current_task.get()


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()[:16]


def is_unchanged(path: Path, new_content: str) -> bool:
    """磁盘上的内容和要写的一样 → 没必要写。

    用和 file_ops 同一套解码（GBK/CRLF 都认），否则老编码文件永远判定成"变了"，
    去重形同虚设，模型会反复整篇重写。
    """
    try:
        if not path.is_file():
            return False
        from backend.tools.file_ops import read_text_info

        old = read_text_info(path)[0]
        norm = (new_content or "").replace("\r\n", "\n").replace("\r", "\n")
        return content_hash(old) == content_hash(norm)
    except Exception:
        return False


def checkpoint(path: Path, task_id: Optional[str] = None) -> Optional[str]:
    """覆盖前存一份旧版本。返回备份路径；跳过时返回 None。任何异常都吞掉。"""
    try:
        tid = task_id or _current_task.get()
        if not tid or not path.is_file():
            return None
        # 顺手记录「任务级回滚」基线：每个文件在本次任务里第一次被改之前存一份
        record_rollback_baseline(path, tid, existed=True)
        if any(part in SKIP_PARTS for part in path.parts):
            return None
        size = path.stat().st_size
        if size > MAX_BYTES or size == 0:
            return None

        d = CKPT_DIR / tid
        d.mkdir(parents=True, exist_ok=True)
        stem = path.name
        existing = sorted(d.glob(f"*_{stem}"))
        # 超出上限就删最旧的
        while len(existing) >= MAX_VERSIONS:
            try:
                existing.pop(0).unlink()
            except Exception:
                break
        idx = len(existing) + 1
        dest = d / f"{idx:02d}_{stem}"
        shutil.copy2(path, dest)
        # 记下备份对应的原始绝对路径，还原时才找得到地方
        try:
            manifest_path = d / "_manifest.json"
            manifest = {}
            if manifest_path.exists():
                import json
                manifest = json.loads(manifest_path.read_text(encoding="utf-8")) or {}
            manifest[dest.name] = {"original": str(path.resolve()), "at": __import__("time").time()}
            manifest_path.write_text(__import__("json").dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass
        return str(dest)
    except Exception as e:
        logger.debug(f"checkpoint 跳过 {path}: {e}")
        return None


def list_checkpoints(task_id: str) -> list[dict]:
    d = CKPT_DIR / task_id
    if not d.is_dir():
        return []
    manifest = {}
    try:
        import json
        mp = d / "_manifest.json"
        if mp.exists():
            manifest = json.loads(mp.read_text(encoding="utf-8")) or {}
    except Exception:
        manifest = {}
    out = []
    for f in sorted(d.iterdir()):
        if f.is_file() and not f.name.startswith("_"):
            info = manifest.get(f.name, {})
            out.append({
                "name": f.name,
                "size": f.stat().st_size,
                "original": info.get("original", ""),
                "path": str(f),
            })
    return out


def restore(task_id: str, name: str, target: Optional[str] = None) -> str:
    """把某个备份还原回原文件。"""
    d = CKPT_DIR / task_id
    src = d / name
    if not src.is_file():
        return f"备份不存在: {name}"
    if not target:
        try:
            import json
            mp = d / "_manifest.json"
            manifest = json.loads(mp.read_text(encoding="utf-8")) if mp.exists() else {}
            target = (manifest.get(name) or {}).get("original") or ""
        except Exception:
            target = ""
    if not target:
        real = name.split("_", 1)[-1] if "_" in name else name
        target = str(Path.cwd() / real)
    try:
        shutil.copy2(src, target)
        return f"已还原 {name} -> {target}"
    except Exception as e:
        return f"还原失败: {e}"


# ── 任务级文件回滚 ──────────────────────────────────────────────────────────
# 目标：把「本次任务/对话通过文件工具或 shell 命令改动过的文件」恢复到第一次改动前，
# 并删掉本任务新建的文件。每个文件只记第一次基线；回滚后会开启新一轮基线。
# shell 追踪范围：当前 project_path 下的普通文件（跳过依赖/构建/VCS 目录），
# 单文件 ≤2MB、总备份 ≤100MB、最多 5000 个文件；超出部分会标记跳过并如实展示。

def _rollback_meta_path(task_id: str) -> Path:
    return CKPT_DIR / task_id / "_rollback" / "manifest.json"


def _rollback_files_dir(task_id: str) -> Path:
    return CKPT_DIR / task_id / "_rollback" / "files"


def _load_rollback_manifest(task_id: str) -> dict:
    p = _rollback_meta_path(task_id)
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_rollback_manifest(task_id: str, data: dict) -> None:
    p = _rollback_meta_path(task_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)


def record_rollback_baseline(path: Path, task_id: Optional[str] = None,
                             existed: Optional[bool] = None) -> None:
    """记录一个文件在本次任务里第一次改动前的状态（存在则备份，不存在则记新建）。"""
    try:
        tid = task_id or _current_task.get()
        if not tid:
            return
        rp = Path(path).expanduser().resolve()
        with _ROLLBACK_LOCK:
            data = _load_rollback_manifest(tid)
            # 上次回滚完再继续改：旧基线已消费，开新一轮
            if data.get("rolled_back_at"):
                files_dir = _rollback_files_dir(tid)
                if files_dir.is_dir():
                    shutil.rmtree(files_dir, ignore_errors=True)
                # shell 基线同样作废，下一次 shell 重新建基线，避免拿旧基线误判
                shutil.rmtree(_shell_files_dir(tid), ignore_errors=True)
                try:
                    _shell_state_path(tid).unlink()
                except Exception:
                    pass
                data = {}
            entries = data.setdefault("entries", {})
            key = str(rp)
            if key in entries:
                return
            now_file = rp.is_file() if existed is None else bool(existed)
            entry = {"path": key, "existed": now_file, "status": "ok",
                     "reason": "", "backup": "", "source": "file_tool", "recorded_at": time.time()}
            if now_file:
                try:
                    if any(part in SKIP_PARTS for part in rp.parts):
                        entry["status"] = "skipped"
                        entry["reason"] = "依赖/构建/版本控制目录不记录"
                    elif rp.stat().st_size > MAX_BYTES:
                        entry["status"] = "skipped"
                        entry["reason"] = "超过 2MB 上限，未备份"
                    else:
                        files_dir = _rollback_files_dir(tid)
                        files_dir.mkdir(parents=True, exist_ok=True)
                        digest = hashlib.sha1(key.encode("utf-8", errors="replace")).hexdigest()[:12]
                        dest = files_dir / f"{digest}_{rp.name}"
                        shutil.copy2(rp, dest)
                        entry["backup"] = dest.name
                except Exception as e:
                    entry["status"] = "skipped"
                    entry["reason"] = f"备份失败: {e}"
            data.setdefault("created_at", time.time())
            data["entries"][key] = entry
            _save_rollback_manifest(tid, data)
    except Exception as e:
        logger.debug(f"记录任务回滚基线失败 {path}: {e}")


def record_created_file(path: Path, task_id: Optional[str] = None) -> None:
    """write_file 新建文件前调用：回滚时删除这个新文件。"""
    record_rollback_baseline(path, task_id, existed=False)


SHELL_MAX_FILES = 5000
SHELL_MAX_TOTAL_BYTES = 100 * 1024 * 1024


def _shell_state_path(task_id: str) -> Path:
    return CKPT_DIR / task_id / "_rollback" / "shell_baseline.json"


def _shell_files_dir(task_id: str) -> Path:
    return CKPT_DIR / task_id / "_rollback" / "shell_files"


def _load_shell_state(task_id: str) -> dict:
    p = _shell_state_path(task_id)
    if not p.is_file():
        return {"projects": {}}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("projects"), dict):
            return data
    except Exception:
        pass
    return {"projects": {}}


def _save_shell_state(task_id: str, data: dict) -> None:
    p = _shell_state_path(task_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)


def _iter_project_files(project_path: Path, limit: int = SHELL_MAX_FILES):
    """遍历项目内可追踪的普通文件（跳过依赖/构建/VCS 目录与符号链接）。返回 (files, truncated)。"""
    import os

    files: list[tuple[str, Path, int, int]] = []
    truncated = False
    root = project_path.resolve()
    for base, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_PARTS)
        for name in sorted(names):
            fp = Path(base) / name
            try:
                st = fp.stat(follow_symlinks=False)
            except Exception:
                continue
            if not fp.is_file() or fp.is_symlink():
                continue
            files.append((str(fp.resolve()), fp, st.st_size, st.st_mtime_ns))
            if len(files) >= limit:
                truncated = True
                return files, truncated
    return files, truncated


def prepare_shell_snapshot(project_path: Path) -> None:
    """在任务内首次需要可写的 shell 命令之前，对项目文件做基线快照。

    只对当前任务上下文生效；同一任务内同一项目只做一次。只备份 ≤2MB 的文件，
    单文件超限/总容量超限/文件数超限会标记跳过，回滚结果里会如实列出。
    """
    try:
        tid = _current_task.get()
        if not tid or not project_path:
            return
        root = Path(project_path).expanduser().resolve()
        if not root.is_dir():
            return
        with _ROLLBACK_LOCK:
            # 上次回滚后继续执行 shell：旧基线已被消费，开启新一轮
            rb = _load_rollback_manifest(tid)
            if rb.get("rolled_back_at"):
                shutil.rmtree(_shell_files_dir(tid), ignore_errors=True)
                try:
                    _shell_state_path(tid).unlink()
                except Exception:
                    pass
            state = _load_shell_state(tid)
            projects = state.setdefault("projects", {})
            key = str(root)
            if key in projects:
                return
            files, truncated = _iter_project_files(root)
            entry = {"created_at": time.time(), "truncated": bool(truncated),
                     "skip_reason": "项目文件超过 5000 个，基线已截断，不自动记录新建文件" if truncated else "",
                     "files": {}, "backups": {}}
            backup_dir = _shell_files_dir(tid)
            total_bytes = 0
            for abs_path, fp, size, mtime_ns in files:
                rec = {"fp": [size, mtime_ns], "backup": "", "reason": ""}
                if size > MAX_BYTES:
                    rec["reason"] = "超过 2MB 上限，未备份"
                elif total_bytes + size > SHELL_MAX_TOTAL_BYTES:
                    rec["reason"] = "总备份容量超过 100MB，未备份"
                elif size == 0:
                    rec["backup"] = ""  # 空文件无需副本，恢复时直接建空文件
                else:
                    try:
                        backup_dir.mkdir(parents=True, exist_ok=True)
                        digest = hashlib.sha1(abs_path.encode("utf-8", errors="replace")).hexdigest()[:12]
                        dest = backup_dir / f"{digest}_{fp.name}"
                        shutil.copy2(fp, dest)
                        rec["backup"] = dest.name
                        total_bytes += size
                    except Exception as ex:
                        rec["reason"] = f"备份失败: {ex}"
                entry["files"][abs_path] = rec
            projects[key] = entry
            _save_shell_state(tid, state)
            logger.info(f"shell 回滚基线已建立：{root}，{len(entry['files'])} 个文件"
                        + ("（已截断）" if truncated else ""))
    except Exception as e:
        logger.debug(f"prepare_shell_snapshot 跳过: {e}")


def _record_shell_entry(task_id: str, rp: Path, existed: bool,
                        backup_src: Optional[Path] = None,
                        skip_reason: str = "", empty: bool = False) -> None:
    """登记一条来源为 shell 的回滚记录；同一文件已有记录（含文件工具登记）时不覆盖。"""
    with _ROLLBACK_LOCK:
        data = _load_rollback_manifest(task_id)
        # 上次回滚完再继续改：旧基线已消费，开新一轮
        if data.get("rolled_back_at"):
            files_dir = _rollback_files_dir(task_id)
            if files_dir.is_dir():
                shutil.rmtree(files_dir, ignore_errors=True)
            data = {}
        entries = data.setdefault("entries", {})
        key = str(rp)
        if key in entries:
            return
        entry = {"path": key, "existed": existed, "status": "ok" if not skip_reason else "skipped",
                 "reason": skip_reason, "backup": "", "source": "shell", "recorded_at": time.time()}
        if existed and not skip_reason:
            if empty:
                pass  # 原文件为空：回滚时写入空文件
            elif backup_src is not None and backup_src.is_file():
                try:
                    files_dir = _rollback_files_dir(task_id)
                    files_dir.mkdir(parents=True, exist_ok=True)
                    digest = hashlib.sha1(key.encode("utf-8", errors="replace")).hexdigest()[:12]
                    dest = files_dir / f"{digest}_{rp.name}"
                    if not dest.exists():
                        shutil.copy2(backup_src, dest)
                    entry["backup"] = dest.name
                except Exception as e:
                    entry["status"] = "skipped"
                    entry["reason"] = f"备份失败: {e}"
            else:
                entry["status"] = "skipped"
                entry["reason"] = "基线备份缺失，未备份"
        # 原文件为空时需要特殊标记，避免回滚时因 backup 为空被当成丢失
        if existed and entry["status"] == "ok" and empty:
            entry["empty"] = True
        data.setdefault("created_at", time.time())
        entries[key] = entry
        _save_rollback_manifest(task_id, data)


def sync_shell_changes(project_path: Path) -> None:
    """shell 命令结束后对比基线：修改/删除的基线文件登记恢复，新建文件登记删除。"""
    try:
        tid = _current_task.get()
        if not tid or not project_path:
            return
        root = Path(project_path).expanduser().resolve()
        with _ROLLBACK_LOCK:
            state = _load_shell_state(tid)
            proj = (state.get("projects") or {}).get(str(root))
            if not proj:
                return
            baseline = proj.get("files") or {}
            backups = _shell_files_dir(tid)
            current, scan_truncated = _iter_project_files(root)
            current_map = {abs_path: (size, mtime_ns) for abs_path, _fp, size, mtime_ns in current}
            # 1) 基线文件：被修改或删除
            for abs_path, rec in baseline.items():
                old_fp = rec.get("fp") or [0, 0]
                new = current_map.get(abs_path)
                changed = (new is None) or (list(new) != list(old_fp))
                if not changed:
                    continue
                rp = Path(abs_path)
                if rec.get("reason"):
                    _record_shell_entry(tid, rp, True, skip_reason=rec["reason"])
                else:
                    bname = rec.get("backup") or ""
                    if bname:
                        _record_shell_entry(tid, rp, True, backup_src=backups / bname)
                    else:
                        # 空文件基线
                        _record_shell_entry(tid, rp, True, empty=True)
            # 2) 新建文件：仅在基线完整时记录，避免截断情况下把原有文件误当新建删除
            if not proj.get("truncated") and not scan_truncated:
                for abs_path in current_map:
                    if abs_path not in baseline:
                        _record_shell_entry(tid, Path(abs_path), False)
    except Exception as e:
        logger.debug(f"sync_shell_changes 跳过: {e}")


def rollback_info(task_id: str) -> dict:
    data = _load_rollback_manifest(task_id)
    entries = list((data.get("entries") or {}).values())
    modified = [e for e in entries if e.get("existed") and e.get("status") == "ok"]
    created = [e for e in entries if not e.get("existed") and e.get("status") == "ok"]
    skipped = [e for e in entries if e.get("status") != "ok"]
    shell_count = sum(1 for e in entries if e.get("source") == "shell")
    files = []
    for e in entries:
        action = "恢复原文件" if e.get("existed") else "删除新建文件"
        files.append({"path": e.get("path", ""), "action": action,
                      "status": e.get("status", "ok"), "reason": e.get("reason", ""),
                      "source": e.get("source", "file_tool")})
    return {
        "available": bool(entries) and not data.get("rolled_back_at") and bool(modified or created),
        "count": len(entries),
        "modified": len(modified),
        "created": len(created),
        "skipped": len(skipped),
        "by_shell": shell_count,
        "files": files[:100],
        "created_at": data.get("created_at"),
        "rolled_back_at": data.get("rolled_back_at"),
    }


def rollback_task(task_id: str) -> dict:
    """把本次任务改动过的文件恢复到基线，并删除新建文件。"""
    with _ROLLBACK_LOCK:
        data = _load_rollback_manifest(task_id)
        entries = data.get("entries") or {}
        if not entries:
            return {"ok": False, "error": "本次任务还没有可回滚的文件改动",
                    "restored": 0, "deleted": 0, "skipped": [], "failed": []}
        if data.get("rolled_back_at"):
            return {"ok": False, "error": "本次任务的文件改动已经回滚过了",
                    "restored": 0, "deleted": 0, "skipped": [], "failed": []}
        try:
            from backend.safety.whitelist import safety_manager
        except Exception:
            safety_manager = None
        restored = deleted = 0
        skipped: list[str] = []
        failed: list[str] = []
        files_dir = _rollback_files_dir(task_id)
        for key, e in entries.items():
            target = Path(e.get("path") or key)
            if e.get("status") != "ok":
                skipped.append(f"{target}（{e.get('reason') or '已跳过'}）")
                continue
            # 只还原仍在允许范围内/原项目根目录内的路径，避免 manifest 被篡改后乱写
            if safety_manager is not None:
                allowed = safety_manager.is_path_allowed(target) or safety_manager.is_project_root_allowed(target)
                if not allowed:
                    failed.append(f"{target}（不在允许目录内）")
                    continue
            try:
                if e.get("existed"):
                    target.parent.mkdir(parents=True, exist_ok=True)
                    if e.get("empty"):
                        target.write_bytes(b"")
                        restored += 1
                        continue
                    src = files_dir / str(e.get("backup") or "")
                    if not src.is_file():
                        failed.append(f"{target}（备份文件丢失）")
                        continue
                    shutil.copy2(src, target)
                    restored += 1
                else:
                    if target.exists():
                        if target.is_file() or target.is_symlink():
                            target.unlink()
                            deleted += 1
                        else:
                            failed.append(f"{target}（路径已变成目录，未自动删除）")
                    else:
                        deleted += 1  # 已经不存在，也算清理完成
            except Exception as ex:
                failed.append(f"{target}（{ex}）")
        ok = not failed
        # 有失败项时不标记完成，用户可以修好原因后再点一次回滚重试
        if ok:
            data["rolled_back_at"] = time.time()
            try:
                _save_rollback_manifest(task_id, data)
            except Exception:
                pass
            # 回滚完成后清理 shell 基线，下一次 shell 会重新建立新一轮基线
            shutil.rmtree(_shell_files_dir(task_id), ignore_errors=True)
            try:
                _shell_state_path(task_id).unlink()
            except Exception:
                pass
        msg = f"已恢复 {restored} 个文件，删除 {deleted} 个新建文件"
        if skipped:
            msg += f"，跳过 {len(skipped)} 个"
        if failed:
            msg += f"，失败 {len(failed)} 个"
        return {"ok": ok, "message": msg, "restored": restored, "deleted": deleted,
                "skipped": skipped[:30], "failed": failed[:30]}
