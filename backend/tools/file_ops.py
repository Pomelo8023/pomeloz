"""文件操作工具 - Read/Write/Edit/List/Search"""
import json
import logging
import os
import re
from pathlib import Path
from typing import Optional

from backend.safety.whitelist import safety_manager

logger = logging.getLogger(__name__)

# 二进制文件扩展名（搜索时跳过）
BINARY_EXTENSIONS = {
    '.pyc', '.pyo', '.dll', '.exe', '.so', '.dylib', '.bin',
    '.png', '.jpg', '.jpeg', '.gif', '.bmp', '.ico', '.svg',
    '.mp3', '.mp4', '.avi', '.mov', '.wav', '.flac',
    '.zip', '.tar', '.gz', '.rar', '.7z',
    '.pdf', '.doc', '.docx', '.xls', '.xlsx', '.ppt', '.pptx',
    '.db', '.sqlite', '.sqlite3',
    '.class', '.jar', '.war',
    '.o', '.a', '.lib',
}

# 搜索时最大文件大小（1MB）
MAX_SEARCH_FILE_SIZE = 1024 * 1024


def _invalidate_symbol_index(project_path: Optional[Path]) -> None:
    """改了文件后让 find_symbol 的缓存失效，避免大项目里返回改之前的旧行号/旧符号。"""
    try:
        from backend.tools.code_index import clear_cache
        clear_cache(project_path)
    except Exception:
        pass


def _resolve_path(path: str, project_path: Optional[Path] = None) -> Path:
    """解析路径 - 如果是相对路径，基于 project_path"""
    p = Path(path)
    if not p.is_absolute() and project_path:
        p = project_path / p
    return p.resolve()


def _check_safety(path: Path, project_path: Optional[Path] = None):
    """安全检查 - 确保路径在允许的目录内（项目目录或全局白名单）"""
    if project_path:
        project_resolved = project_path.resolve()
        try:
            path.relative_to(project_resolved)
            return  # 在项目目录内，放行
        except ValueError:
            pass  # 不在项目目录内，继续检查全局白名单

    # 即使没有 project_path，也要检查全局白名单
    if not safety_manager.is_path_allowed(str(path)):
        raise PermissionError(
            f"路径 {path} 不在允许的目录内。"
            f"请在设置中添加允许的目录，或指定项目路径。"
        )


def _decode(raw: bytes) -> tuple[str, str]:
    """返回 (文本, 实际用的编码)。

    只有文件本来带 BOM 时才记 utf-8-sig —— 否则写回时会给原本没有 BOM 的文件
    硬加一个 \\ufeff（跑测试就会看到 "﻿a = 2"）。
    """
    if raw.startswith(b"\xef\xbb\xbf"):
        try:
            return raw.decode("utf-8-sig"), "utf-8-sig"
        except UnicodeDecodeError:
            pass
    for enc in ("utf-8", "gb18030"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8"


def read_text_info(p: Path) -> tuple[str, str, str]:
    """读文本，同时带回「原编码」和「原换行」，写回时按原样还原。

    Windows 项目里 GBK 文件、CRLF 文件都很常见。以前读的时候降级解码、
    写的时候一律 UTF-8 + LF，一次编辑就把整个文件换成另一种编码，
    git 上看着是全文件重写，等于把没碰的行也改了。
    """
    raw = p.read_bytes()
    text, enc = _decode(raw)
    newline = "\r\n" if b"\r\n" in raw else "\n"
    return text.replace("\r\n", "\n").replace("\r", "\n"), enc, newline


def _read_text(p: Path) -> str:
    return read_text_info(p)[0]


def write_text_keep(p: Path, text: str, encoding: str = "utf-8", newline: str = "\n") -> None:
    """按原编码/原换行写回；原编码装不下新内容时才退回 UTF-8。"""
    data = text.replace("\r\n", "\n")
    if newline != "\n":
        data = data.replace("\n", newline)
    try:
        payload = data.encode(encoding)
    except (UnicodeEncodeError, LookupError):
        payload = data.encode("utf-8")
    p.write_bytes(payload)


async def _read_one(path: str, offset: int = 0, limit: Optional[int] = None, project_path: Optional[Path] = None) -> str:
    """
    读取单个文件内容，支持分页
    offset: 起始行号（从0开始）
    limit: 读取行数（None表示读取到文件末尾，但最多2000行）
    """
    p = _resolve_path(path, project_path)
    _check_safety(p, project_path)
    if not p.exists():
        return f"错误: 文件不存在 {path}"
    if not p.is_file():
        return f"错误: 不是文件 {path}"
    try:
        # 确保 offset/limit 是整数（模型可能传字符串）
        offset = int(offset) if offset else 0
        limit = int(limit) if limit else None
        if limit is not None:
            limit = max(1, min(limit, 2000))

        # 超大文件先拦一下，避免把内存打爆
        file_size = p.stat().st_size
        if file_size > 20 * 1024 * 1024:
            return (f"错误: 文件过大（{file_size / 1024 / 1024:.1f} MB），"
                    f"请改用 search_files 定位关键行，或用 run_shell 的 head/tail 查看片段")

        content = _read_text(p)
        lines = content.split("\n")
        total_lines = len(lines)

        # 分页
        start = max(0, offset)
        end = start + (limit if limit else 2000)
        end = min(end, total_lines)

        # 大文件智能截断：超过2000行才只读首尾各200行
        if offset == 0 and limit is None and total_lines > 2000:
            head = lines[:200]
            tail = lines[-200:]
            result = "\n".join(head)
            result += f"\n\n... (中间 {total_lines - 400} 行省略，用 offset=200 limit=300 继续读) ...\n\n"
            result += "\n".join(tail)
            info = f"文件: {path} (共 {total_lines} 行，只读首尾各200行)"
            return f"{info}\n\n{result}"

        selected_lines = lines[start:end]
        result = "\n".join(selected_lines)

        # 添加行号信息
        info = f"文件: {path} (共 {total_lines} 行"
        if offset > 0 or limit:
            info += f"，读取第 {start+1}-{end} 行"
        info += ")"

        if end < total_lines:
            result += f"\n\n... (还有 {total_lines - end} 行，使用 offset={end} 继续读取)"

        return f"{info}\n\n{result}"
    except Exception as e:
        return f"读取失败: {str(e)}"


async def read_file(
    path: str = "",
    offset: int = 0,
    limit: Optional[int] = None,
    project_path: Optional[Path] = None,
    paths=None,
) -> str:
    """
    读取文件内容，支持分页，支持一次读多个文件（省轮次）。
    path: 单个文件路径；paths: 多个文件路径（数组，或逗号/换行分隔的字符串，最多一次 6 个）。
    多个文件共用同一组 offset/limit（默认整文件，大文件仍按 _read_one 的规则截断）。
    """
    targets: list[str] = []
    if paths:
        if isinstance(paths, str):
            raw_items = re.split(r"[,\n;]+", paths)
        elif isinstance(paths, (list, tuple)):
            raw_items = [str(x) for x in paths]
        else:
            raw_items = [str(paths)]
        for item in raw_items:
            s = item.strip().strip('"').strip("'")
            if s and s not in targets:
                targets.append(s)
    if path:
        p0 = str(path).strip()
        if p0 and p0 not in targets:
            targets.insert(0, p0)
    if not targets:
        return "错误: 缺少 path 或 paths 参数（读单个文件传 path，一次读多个文件传 paths 数组）"
    if len(targets) == 1:
        return await _read_one(targets[0], offset, limit, project_path)

    max_files = 6
    parts: list[str] = []
    for t in targets[:max_files]:
        parts.append(await _read_one(t, offset, limit, project_path))
    if len(targets) > max_files:
        parts.append(
            f"...(一次最多读 {max_files} 个文件，其余 {len(targets) - max_files} 个未读：{', '.join(targets[max_files:])})"
        )
    return ("\n\n" + "─" * 32 + "\n\n").join(parts)


def _line_no_hits(content: str, needle: str) -> list[int]:
    """needle 在文件里出现的行号（1 起），用于「匹配到多处」时告诉模型带更多上下文。"""
    hits = []
    start = 0
    while True:
        idx = content.find(needle, start)
        if idx < 0:
            break
        hits.append(content.count("\n", 0, idx) + 1)
        start = idx + 1
    return hits


async def write_file(
    path: str,
    content: str,
    overwrite: bool = False,
    reason: str = "",
    allow_test_edit: bool = False,
    project_path: Optional[Path] = None,
) -> str:
    """写入文件。新建随意；覆盖一个已经有内容的文件要走门槛，防止整文件重写把代码改乱。"""
    from backend.agent.discipline import (current_guard, diff_stat, is_test_path,
                                          make_hunk, syntax_check)

    p = _resolve_path(path, project_path)
    _check_safety(p, project_path)

    if is_test_path(p) and not allow_test_edit:
        return (f"拒绝写入：{p.name} 是测试文件，默认只读（顺手补用例也算改测试）。\n"
                f"确认是测试本身写错、必须改，带 allow_test_edit=true 再调，并说明理由。"
                f"需要验证就把现有测试跑一遍。")

    guard = current_guard()
    if guard:
        refused = guard.refuse_reason(p)
        if refused:
            return refused

    exists = p.is_file()
    old_text, old_enc, old_newline = read_text_info(p) if exists else ("", "utf-8", "\n")
    if exists and not overwrite:
        old_lines = len(old_text.splitlines())
        if old_lines >= 80:
            return (
                f"拒绝整文件重写：{path} 已存在且 {old_lines} 行。\n"
                f"改已有文件请用 edit_file（old_str 带足上下文、唯一匹配），只动要改的那几行。\n"
                f"如果确实必须整文件重写，加 overwrite=true 并在 reason 里说明为什么 edit_file 做不到。"
            )

    try:
        from backend.agent.checkpoints import is_unchanged, checkpoint
        if exists and is_unchanged(p, content):
            return f"内容与磁盘上完全一致，未做改动: {path}"
        p.parent.mkdir(parents=True, exist_ok=True)
        if exists:
            checkpoint(p)

        ok, err = syntax_check(p, content)
        if not ok:
            return (f"拒绝写入：新内容语法不合法（{err}）。文件没有被改动。"
                    f"请修正后再写，或改用 edit_file 做定点修改。")

        if not exists:
            try:
                from backend.agent.checkpoints import record_created_file
                record_created_file(p)
            except Exception:
                pass

        write_text_keep(p, content, old_enc if exists else "utf-8",
                        old_newline if exists else "\n")
        _invalidate_symbol_index(project_path)
        note = guard.note_edit(p, old_text, content, existed=exists) if guard else ""
        hunk = make_hunk(p, old_text, content) if exists else ""
        head = f"已写入文件: {path} ({len(content)} 字符)"
        if exists and not overwrite:
            head = f"已写入文件: {path}"
        if reason:
            head += f"\n理由: {reason[:200]}"
        out = f"{head}{note}" + (f"\n\n改动片段:\n{hunk}" if hunk else "")
        return out + "\n\n（文件已写入确认，无需再 read_file 复读；继续改就直接 edit_file）"
    except Exception as e:
        return f"写入失败: {str(e)}"


async def edit_file(
    path: str,
    old_str: str,
    new_str: str,
    replace_all: bool = False,
    allow_test_edit: bool = False,
    project_path: Optional[Path] = None,
) -> str:
    """定点替换。要求 old_str 在文件里唯一匹配，匹配到多处就报错让模型带更多上下文。

    以前是「匹配到多处就默默替换第一处」——那是最容易改错地方的行为。

    测试文件默认只读：改测试来凑绿是最常见的作弊方式。确认是测试本身写错了，
    带 allow_test_edit=true 再改，并在结论里说明理由。
    """
    from backend.agent.discipline import current_guard, is_test_path, make_hunk

    p = _resolve_path(path, project_path)
    _check_safety(p, project_path)
    if not p.exists():
        return f"错误: 文件不存在 {path}。新建文件请用 write_file。"

    if is_test_path(p) and not allow_test_edit:
        return (f"拒绝写入：{p.name} 是测试文件，默认只读（测试通过是靠代码改对，不是靠改断言）。\n"
                f"如果确认是测试本身写错了，带 allow_test_edit=true 再调一次 edit_file，"
                f"并在结论里说明「为什么是测试错」。\n"
                f"如果只是想把新行为补成用例，不要改测试，直接汇报改了什么。")

    guard = current_guard()
    if guard:
        refused = guard.refuse_reason(p)
        if refused:
            return refused

    try:
        content, enc, newline = read_text_info(p)
        if old_str == new_str:
            return "错误: old_str 和 new_str 完全一样，没有改动。"
        if old_str not in content:
            # 弱模型最常见的失败：把文件里的单引号写成双引号（或反过来）。
            # 直接指出“就是引号写反了、在第几行”，避免它又去通读整份文件。
            hint = ""
            swap_pairs = [('"', "'"), ("'", '"')]
            for a, b in swap_pairs:
                if a in old_str:
                    variant = old_str.replace(a, b)
                    if variant in content:
                        line_nos = _line_no_hits(content, variant)[:3]
                        hint = (f"\n定位提示：要改的内容就在第 {', '.join(map(str, line_nos))} 行，"
                                f"内容是对的，只是引号写反了（文件里用的是 {b} 引号）。"
                                f"请把 old_str 里的引号改回原文后直接重试 edit_file，不用重读文件。")
                        break
            return (
                f"错误: 没找到要替换的内容。文件可能已经变了，重新 read_file 看一眼再改。\n"
                f"要查找的内容（前 200 字）:\n{old_str[:200]}{hint}"
            )
        count = 0 if replace_all else content.count(old_str)
        if not replace_all and count > 1:
            line_nos = _line_no_hits(content, old_str)[:8]
            return (
                f"错误: old_str 在 {path} 里匹配到 {count} 处（第 {', '.join(map(str, line_nos))} 行）。\n"
                f"为了不误改别的地方，请在 old_str 里多带几行上下文（比如加上前后各一行），让它只匹配一次。\n"
                f"如果这几处确实都要改成同样内容，加 replace_all=true。"
            )

        new_content = content.replace(old_str, new_str, -1 if replace_all else 1)

        from backend.agent.discipline import syntax_check
        ok, err = syntax_check(p, new_content)
        if not ok:
            return (f"拒绝写入：改完语法就错了（{err}）。文件没有被改动。"
                    f"请重新看一遍要改的位置，只改必要的那几行。")

        try:
            from backend.agent.checkpoints import checkpoint
            checkpoint(p)
        except Exception:
            pass

        write_text_keep(p, new_content, enc, newline)
        _invalidate_symbol_index(project_path)
        note = guard.note_edit(p, content, new_content, existed=True) if guard else ""
        hunk = make_hunk(p, content, new_content)
        how = f"已替换 {new_content.count(new_str) if replace_all else 1} 处"
        out = f"{how}: {path} {note}" + (f"\n\n改动片段:\n{hunk}" if hunk else "")
        return out + "\n\n（改动已写入确认，无需再 read_file 复读本文件；继续改就直接基于上面片段 edit_file）"
    except Exception as e:
        logger.error(f"编辑文件失败: {e}")
        return f"编辑失败: {str(e)}"


MAX_BATCH_EDITS = 12


def _batch_item_edit(item: dict) -> dict:
    """把批处理里的一条替换整理成 edit_file 参数，兼容模型常用的别名。"""
    path = item.get("path") or item.get("file_path") or item.get("file") or item.get("filename") or ""
    old_str = item.get("old_str")
    if old_str is None:
        for key in ("old_string", "search", "old", "old_text"):
            if key in item:
                old_str = item[key]
                break
    new_str = item.get("new_str")
    if new_str is None:
        for key in ("new_string", "replace", "new", "new_text"):
            if key in item:
                new_str = item[key]
                break
    return {
        "path": path,
        "old_str": old_str,
        "new_str": new_str,
        "replace_all": bool(item.get("replace_all", False)),
        "allow_test_edit": bool(item.get("allow_test_edit", False)),
    }


async def batch_edit(edits: list, project_path: Optional[Path] = None) -> str:
    """一次调用完成多处定点替换（每个文件仍走 edit_file 的安全/语法/测试保护）。

    逐条执行、逐条报告：某一条失败不会悄悄吞掉，已成功的改动会明确列出，
    模型只需要针对失败项重试，不用把成功的几处再改一遍。
    """
    if isinstance(edits, str):
        try:
            edits = json.loads(edits)
        except Exception:
            return "错误: edits 必须是数组，每项包含 path、old_str、new_str。"
    if not isinstance(edits, list) or not edits:
        return "错误: edits 不能为空，请传入至少一处替换（数组）。"
    if len(edits) > MAX_BATCH_EDITS:
        return (f"错误: 一次最多批量替换 {MAX_BATCH_EDITS} 处，当前 {len(edits)} 处。"
                f"请拆成两次 batch_edit 调用。")

    results: list[tuple[str, bool, str]] = []
    for i, raw in enumerate(edits, 1):
        if not isinstance(raw, dict):
            results.append(("", False, "错误: 这一项不是对象，需要 {path, old_str, new_str}。"))
            continue
        item = _batch_item_edit(raw)
        path = str(item["path"] or "").strip()
        old_str = item["old_str"]
        new_str = item["new_str"]
        if not path:
            results.append(("", False, "错误: 缺少 path。"))
            continue
        if not isinstance(old_str, str) or not old_str:
            results.append((path, False, "错误: old_str 必须是非空字符串。"))
            continue
        if not isinstance(new_str, str):
            results.append((path, False, "错误: new_str 必须是字符串。"))
            continue
        try:
            res = await edit_file(
                path=path,
                old_str=old_str,
                new_str=new_str,
                replace_all=item["replace_all"],
                allow_test_edit=item["allow_test_edit"],
                project_path=project_path,
            )
        except Exception as e:
            logger.error(f"批量替换第 {i} 项失败: {e}")
            res = f"编辑失败: {str(e)}"
        ok = res.startswith("已替换")
        results.append((path, ok, res))

    total = len(results)
    ok_count = sum(1 for _, ok, _ in results if ok)
    fail_count = total - ok_count
    if ok_count == 0:
        head = f"错误: 批量编辑未生效（{total} 处均未改动）"
    elif fail_count:
        head = f"已替换 {ok_count} 处，另有 {fail_count} 处失败（批量编辑，共 {total} 处）"
    else:
        head = f"已替换 {ok_count} 处（批量编辑，共 {total} 处全部成功）"

    detail: list[str] = []
    for i, (path, ok, res) in enumerate(results, 1):
        body = res.replace(
            "\n\n（改动已写入确认，无需再 read_file 复读本文件；继续改就直接基于上面片段 edit_file）", ""
        ).strip()
        if len(body) > 550:
            body = body[:550] + "…"
        detail.append(f"{i}. {'✓' if ok else '✗'} {body}")
    out = head + "\n" + "\n".join(detail)
    if fail_count == 0:
        out += "\n\n（以上改动均已写入确认，无需再 read_file 复读这些片段；继续改直接基于片段 edit_file）"
    elif ok_count:
        out += "\n\n（成功项已写入，不要重做；只针对 ✗ 失败项修正参数后重试）"
    return out


async def list_dir(path: str = ".", project_path: Optional[Path] = None) -> str:
    """列出目录内容"""
    p = _resolve_path(path, project_path)
    _check_safety(p, project_path)
    if not p.exists():
        return f"错误: 目录不存在 {path}"
    if not p.is_dir():
        return f"错误: 不是目录 {path}"
    try:
        entries = []
        for item in sorted(p.iterdir()):
            if item.name.startswith(".") and item.name not in (".git", ".pomeloz"):
                continue
            type_str = "📁" if item.is_dir() else "📄"
            # stat() 在 Windows 符号链接场景下可能抛异常，用 try-except 包裹
            size = ""
            if item.is_file():
                try:
                    size = f" ({item.stat().st_size} bytes)"
                except (OSError, PermissionError):
                    size = " (无法获取大小)"
            entries.append(f"{type_str} {item.name}{size}")
        if not entries:
            return "(空目录)"
        if len(entries) > 100:
            shown = entries[:100]
            shown.append(f"... 还有 {len(entries) - 100} 项未显示，请用 list_dir 指定子目录或 search_files 缩小范围")
            return "\n".join(shown)
        return "\n".join(entries)
    except Exception as e:
        logger.error(f"列出目录失败: {e}")
        return f"列出失败: {str(e)}"


def _looks_like_regex(pattern: str) -> bool:
    """粗判 pattern 是不是正则。

    模型很爱传 `white-space|pre-wrap`、`def\\s+foo` 这种正则写法。
    以前只会做子串匹配，于是明明存在的代码也报"没找到"，白跑七八轮。
    这里只要出现明显的正则元字符就按正则跑；编译不过再退回子串，行为不倒退。
    """
    if not pattern:
        return False
    # 故意不放 `.`：文件名里带点是常态（ChatView.vue），当成正则会多出一堆假命中。
    meta = set("^$*+?{}[]()|\\")
    return any(ch in meta for ch in pattern)


def _build_matcher(pattern: str):
    """返回 (逐行判定函数, 匹配方式名)。正则编译失败就退回子串。"""
    import re

    if _looks_like_regex(pattern):
        try:
            rx = re.compile(pattern, re.IGNORECASE)
            return (lambda line: rx.search(line) is not None), "正则"
        except re.error:
            pass
    needle = pattern.lower()
    return (lambda line: needle in line.lower()), "子串"


async def search_files(pattern: str, path: str = ".", project_path: Optional[Path] = None) -> str:
    """搜索文件内容。path 可以是目录，也可以是单个文件。"""
    p = _resolve_path(path, project_path)
    _check_safety(p, project_path)
    if not p.exists():
        return f"错误: 路径不存在 {path}"

    if not pattern:
        return "错误: pattern 不能为空"

    match, mode = _build_matcher(pattern)
    results: list[str] = []
    scanned = 0
    hit_limit = False
    MAX_RESULTS = 50

    def scan_file(filepath: Path, base: Path) -> bool:
        """扫一个文件；返回 True 表示已经攒够结果、可以收工。"""
        nonlocal scanned
        if filepath.suffix.lower() in BINARY_EXTENSIONS:
            return False
        try:
            if filepath.stat().st_size > MAX_SEARCH_FILE_SIZE:
                return False
        except (OSError, PermissionError):
            return False
        try:
            content = _read_text(filepath)
        except Exception:
            return False
        scanned += 1
        try:
            rel = filepath.relative_to(base)
        except ValueError:
            rel = filepath
        for i, line in enumerate(content.split("\n"), 1):
            if match(line):
                results.append(f"{rel}:{i}: {line.strip()[:120]}")
                if len(results) >= MAX_RESULTS:
                    return True
        return False

    try:
        if p.is_file():
            # 以前不管 path 是文件还是目录都走 os.walk，而 os.walk 对文件返回空，
            # 于是"搜这个文件"永远得出"没找到"——手机上看到的就是一连串「搜索失败」。
            scan_file(p, p.parent)
        else:
            for root, dirs, files in os.walk(p):
                dirs[:] = [d for d in dirs if d not in (
                    ".git", "node_modules", "__pycache__", ".venv", "dist", "build", ".next", "target")]
                for filename in files:
                    if scan_file(Path(root) / filename, p):
                        hit_limit = True
                        break
                if hit_limit:
                    break
    except Exception as e:
        logger.error(f"搜索文件失败: {e}")
        return f"搜索失败: {str(e)}"

    if not results:
        # 别用"未找到"开头：工具成败判定把"未找到"当失败，
        # 会让"确实没有这段代码"显示成红色错误，误导用户也误导模型。
        return (f"没有匹配项：'{pattern}'（按{mode}匹配，扫描了 {scanned} 个文件）。"
                + ("若想搜多个关键词，可以用 a|b 这样的正则写法。" if mode == "子串" else ""))
    tail = f"\n…共 {len(results)} 条，已达上限，请加关键词缩小范围" if hit_limit else ""
    return "\n".join(results) + tail


async def glob_files(pattern: str, path: str = ".", project_path: Optional[Path] = None) -> str:
    """按文件名模式找文件，如 *.py、**/*.vue"""
    base = _resolve_path(path, project_path)
    _check_safety(base, project_path)
    if not base.exists():
        return f"错误: 目录不存在 {path}"
    IGNORE = {"node_modules", ".git", "__pycache__", ".venv", "dist", "build", ".idea"}
    matches = []
    try:
        for p in base.rglob("*"):
            if any(part in IGNORE for part in p.parts):
                continue
            if p.is_file() and p.match(pattern):
                matches.append(str(p.relative_to(base)))
                if len(matches) >= 50:
                    break
    except (PermissionError, OSError) as e:
        return f"搜索失败: {e}"
    if not matches:
        return f"未找到匹配 '{pattern}' 的文件"
    return "\n".join(matches)


# 工具 schema 定义 - 用于 OpenAI function calling
read_file.schema = lambda: {
    "type": "function",
    "function": {
        "name": "read_file",
        "description": (
            "读取文件内容，支持分页。大文件请用 offset/limit 分段读取。"
            "一次要读多个文件时用 paths 数组一次传完（最多 6 个，省得一轮只读一个文件）。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "单个文件路径（相对项目根目录）；与 paths 二选一"},
                "paths": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "一次读多个文件时的路径数组（最多 6 个），每个文件共用 offset/limit",
                },
                "offset": {"type": "integer", "description": "起始行号（从 0 开始）。默认 0"},
                "limit": {"type": "integer", "description": "读取行数，默认 2000，最大 2000"},
            },
            "required": [],
        },
    },
}

write_file.schema = lambda: {
    "type": "function",
    "function": {
        "name": "write_file",
        "description": (
            "写文件。新建文件用这个。改已有文件请用 batch_edit（多处）或 edit_file（单处）——"
            "已存在且超过 80 行的文件会被拒绝整文件重写，除非 overwrite=true 且说明理由。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "文件路径"},
                "content": {"type": "string", "description": "文件完整内容"},
                "overwrite": {
                    "type": "boolean",
                    "description": "覆盖已存在的文件时必须显式传 true；默认 false",
                },
                "reason": {
                    "type": "string",
                    "description": "overwrite=true 时必填：为什么不能用 edit_file 做定点修改",
                },
                "allow_test_edit": {
                    "type": "boolean",
                    "description": "测试文件默认只读；确认是测试本身写错、必须改它时才传 true",
                },
            },
            "required": ["path", "content"],
        },
    },
}

edit_file.schema = lambda: {
    "type": "function",
    "function": {
        "name": "edit_file",
        "description": (
            "定点修改已有文件：把 old_str 替换成 new_str。"
            "old_str 必须在文件里唯一匹配（带足上下文），匹配到多处会报错；改动会返回 diff 片段。"
            "改单处用这个；一次要改多处（同文件或跨文件）用 batch_edit，不要连续多次 edit_file。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "文件路径"},
                "old_str": {
                    "type": "string",
                    "description": "要替换的原文，必须唯一匹配，建议包含前后各一两行上下文",
                },
                "new_str": {"type": "string", "description": "替换后的内容"},
                "replace_all": {
                    "type": "boolean",
                    "description": "确认所有匹配处都要同样替换时才传 true，默认 false",
                },
                "allow_test_edit": {
                    "type": "boolean",
                    "description": "测试文件默认只读；确认测试本身写错时才传 true，并在结论里说明理由",
                },
            },
            "required": ["path", "old_str", "new_str"],
        },
    },
}

batch_edit.schema = lambda: {
    "type": "function",
    "function": {
        "name": "batch_edit",
        "description": (
            "一次调用完成多处简单定点替换（可跨文件，最多 12 处）。"
            "每项是 {path, old_str, new_str}，规则同 edit_file：old_str 必须唯一匹配、测试文件默认只读。"
            "多个文件的零散小修（如统一改文案/样式/条件）优先用它，避免一个文件一轮；"
            "大段重写或新建文件仍用 write_file / edit_file。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "edits": {
                    "type": "array",
                    "description": "替换列表，按顺序执行；每项包含 path、old_str、new_str，可带 replace_all / allow_test_edit",
                    "items": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string", "description": "文件路径"},
                            "old_str": {"type": "string", "description": "要替换的原文，必须唯一匹配"},
                            "new_str": {"type": "string", "description": "替换后的内容"},
                            "replace_all": {"type": "boolean", "description": "该项所有匹配都要替换时传 true"},
                            "allow_test_edit": {"type": "boolean", "description": "该项确认要改测试文件时传 true"},
                        },
                        "required": ["path", "old_str", "new_str"],
                    },
                },
            },
            "required": ["edits"],
        },
    },
}

list_dir.schema = lambda: {
    "type": "function",
    "function": {
        "name": "list_dir",
        "description": "列出目录内容",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "目录路径，默认为当前目录", "default": "."},
            },
        },
    },
}

search_files.schema = lambda: {
    "type": "function",
    "function": {
        "name": "search_files",
        "description": "在文件里搜内容，返回「文件:行号: 内容」。path 可以是目录，也可以直接指一个文件。"
                       "pattern 支持正则（如 white-space|pre-wrap、def\\s+\\w+），写成纯文本时按子串匹配。",
        "parameters": {
            "type": "object",
            "properties": {
                "pattern": {"type": "string", "description": "要找的内容，可以是子串也可以是正则"},
                "path": {"type": "string", "description": "搜索目录，或直接指定一个文件", "default": "."},
            },
            "required": ["pattern"],
        },
    },
}


glob_files.schema = lambda: {
    "type": "function",
    "function": {
        "name": "glob_files",
        "description": "按文件名模式查找文件（如 *.py、**/*.vue、src/**/*.ts）。找文件用这个，不要一层层 list_dir。",
        "parameters": {
            "type": "object",
            "properties": {
                "pattern": {"type": "string", "description": "文件名通配模式"},
                "path": {"type": "string", "description": "搜索起始目录，默认项目根目录", "default": "."},
            },
            "required": ["pattern"],
        },
    },
}
