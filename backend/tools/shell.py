"""Shell 执行工具 - 带安全拦截和用户确认机制"""
import asyncio
import logging
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


def smart_decode(data: bytes) -> str:
    """智能解码字节数据，优先 UTF-8，失败后尝试 GBK（Windows 中文系统默认）"""
    if not data:
        return ""
    # 先尝试 UTF-8
    try:
        text = data.decode("utf-8")
        # 检查是否有常见的 UTF-8 解码错误字符（替换字符）
        if '\ufffd' not in text:
            return text
    except (UnicodeDecodeError, ValueError):
        pass
    # 尝试 GBK（Windows 中文系统默认编码）
    try:
        return data.decode("gbk", errors="replace")
    except (UnicodeDecodeError, ValueError):
        pass
    # 最后兜底：用 UTF-8 替换模式
    return data.decode("utf-8", errors="replace")

# 绝对禁止的命令模式（正则表达式）
FORBIDDEN_PATTERNS = [
    # 删除系统关键目录
    r'rm\s+-rf?\s+/',
    r'rm\s+-rf?\s+~',
    r'rm\s+-rf?\s+\*',
    r'rm\s+-rf?\s+\.\.',
    # 格式化磁盘
    r'mkfs',
    r'format\s+[a-z]:',
    r'dd\s+if=',
    # 系统控制
    r'shutdown',
    r'reboot',
    r'halt',
    r'poweroff',
    # fork bomb
    r':\(\)\s*\{.*\};:\s*&',
    # Windows 危险删除
    r'del\s+/[fqs]+\s+/[sq]+\s+[a-z]:',
    r'rd\s+/[sq]+\s+[a-z]:\\',
    # 修改系统关键文件
    r'>\s*/etc/passwd',
    r'>\s*/etc/shadow',
    r'>\s*/etc/sudoers',
    # PowerShell 编码命令（base64 可完全绕过文本拦截，一律禁止）。
    # 只匹配 powershell/pwsh 自己的 -e/-enc/-encodedcommand 开关，
    # 不能误伤 powershell -Command "node -e ..." 这类把 -e 传给子进程的命令。
    r'(?:^|[;&|]\s*)(?:powershell(?:\.exe)?|pwsh(?:\.exe)?)\s+(?:(?:-noprofile|-noninteractive|-nologo|-executionpolicy\s+\S+|-windowstyle\s+\S+|-workingdirectory\s+\S+)\s+)*-(?:e|en|enc|encodedcommand)\b',
]

# 需要用户确认的命令模式（有副作用但不绝对禁止）
CONFIRM_REQUIRED_PATTERNS = [
    # 删除操作
    r'rm\s+',
    r'del\s+',
    r'rd\s+',
    r'remove-item\s+',
    # 移动/重命名
    r'mv\s+',
    r'move\s+',
    r'rename\s+',
    # 写入/覆盖
    r'>\s+',
    r'>>\s+',
    r'tee\s+',
    # 安装/卸载软件
    r'pip\s+install',
    r'pip\s+uninstall',
    r'npm\s+install',
    r'npm\s+uninstall',
    r'apt\s+install',
    r'apt\s+remove',
    r'brew\s+install',
    r'brew\s+uninstall',
    # Git 有副作用操作
    r'git\s+(push|pull|merge|rebase|reset|checkout\s+--|clean|stash)',
    # 执行脚本
    r'\.sh\s*$',
    r'\.bat\s*$',
    r'\.ps1\s*$',
    r'\.py\s+',
    r'python\s+',
    r'node\s+',
    # 网络操作
    r'curl\s+',
    r'wget\s+',
    r'ssh\s+',
    r'scp\s+',
]

# 只读命令白名单（自动批准，无需确认）
READONLY_COMMANDS = {
    "ls", "dir", "cat", "type", "head", "tail", "less", "more",
    "echo", "printf", "tree", "du", "df", "tasklist", "systeminfo",
    "find", "grep", "rg", "wc", "stat", "file", "which", "where",
    "pwd", "cd", "date", "whoami", "id", "hostname",
    "git status", "git log", "git diff", "git show", "git branch",
    "python --version", "node --version", "npm --version",
    "pip list", "pip show", "npm list",
    "env", "set", "export",
    "history",
    # PowerShell 的只读 cmdlet（Windows 上模型几乎只用这些，不认就会每扫一次问一次）
    "get-childitem", "gci", "get-content", "gc", "select-string", "sls",
    "get-item", "gi", "get-location", "gl", "test-path", "resolve-path",
    "measure-object", "select-object", "where-object", "foreach-object",
    "sort-object", "group-object", "format-table", "format-list",
    "out-string", "out-host", "write-output", "write-host",
    "get-process", "get-service", "get-command", "get-help", "get-date",
    "compare-object", "join-string", "split-path", "convertto-json",
    "convertfrom-json", "findstr", "where.exe", "fc",
}


def _extract_nested_commands(command: str, max_depth: int = 8) -> list[str]:
    """
    深度提取嵌套的 shell 命令（借鉴 zafiro 的设计）
    例如: sh -c "rm -rf /" 会提取出 ["sh -c \"rm -rf /\"", "rm -rf /"]
    """
    candidates = []
    _collect_nested(command, 0, max_depth, candidates)
    return candidates


def _collect_nested(command: str, depth: int, max_depth: int, candidates: list[str]):
    """递归收集嵌套命令"""
    if depth > max_depth:
        return

    candidates.append(command)

    # 关键：命令替换必须从「原始字符串」里提取。
    # 以前只在 tokenize 之后按 token 找 '$('，一旦替换里有空格（echo "$(rm -rf build)"）
    # 就会被切成 $(rm / -rf / build) 三个 token，正则再也匹配不上，等于完全漏检。
    for sub_cmd in _iter_substitutions(command):
        candidates.append(sub_cmd)
        _collect_nested(sub_cmd, depth + 1, max_depth, candidates)

    # 解析 shell token
    tokens = _shell_tokenize(command)
    normalized_tokens = [t.lower().strip().strip('"').strip("'") for t in tokens if t.strip()]

    # 查找嵌套的 shell 命令
    for i, token in enumerate(normalized_tokens):
        executable = token.split('/')[-1] if '/' in token else token

        # sh -c "command" / bash -c "command" / cmd /c "command"
        if executable in ("sh", "bash", "zsh", "cmd", "powershell", "pwsh"):
            # 找到 -c 或 /c 参数
            for j in range(i + 1, len(tokens)):
                t = tokens[j].lower().strip()
                if t in ("-c", "/c"):
                    if j + 1 < len(tokens):
                        nested_cmd = tokens[j + 1]
                        candidates.append(nested_cmd)
                        _collect_nested(nested_cmd, depth + 1, max_depth, candidates)
                    break
                if not t.startswith("-") and not t.startswith("/"):
                    break

        # eval "command"
        if executable == "eval":
            nested_cmd = " ".join(tokens[i + 1:])
            if nested_cmd.strip():
                candidates.append(nested_cmd)
                _collect_nested(nested_cmd, depth + 1, max_depth, candidates)


def _iter_substitutions(text: str):
    """从原始字符串里抽出命令替换：$(...)（支持嵌套括号）与 `...`（反引号）。

    引号不影响提取——双引号里的 $(...) 同样会被 shell 执行，必须一起检查。
    """
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == '$' and i + 1 < n and text[i + 1] == '(':
            depth = 0
            j = i + 1
            while j < n:
                if text[j] == '(':
                    depth += 1
                elif text[j] == ')':
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            if j < n:
                yield text[i + 2:j]
                i = j + 1
                continue
        elif ch == '`':
            j = text.find('`', i + 1)
            if j != -1:
                yield text[i + 1:j]
                i = j + 1
                continue
        i += 1


def _has_write_redirect(command: str) -> bool:
    """命令里是否有「写文件」重定向。

    只在引号外、且不是文件描述符复制（2>&1 / >&2）时才算写，
    避免把 `cmd 2>&1`、`grep "a>b"`、`--out=>x` 这类误判成写文件而反复弹确认。
    """
    in_quote = None
    i = 0
    n = len(command)
    while i < n:
        ch = command[i]
        if in_quote:
            if ch == in_quote:
                in_quote = None
            i += 1
            continue
        if ch in ('"', "'"):
            in_quote = ch
            i += 1
            continue
        if ch == '>':
            rest = command[i + 1:].lstrip()
            # >&1、2>&1、>&- 都是 fd 复制，不写文件
            if rest.startswith('&'):
                i += 1
                continue
            return True
        i += 1
    return False


def _shell_tokenize(command: str) -> list[str]:
    """简单的 shell token 解析，处理引号和转义"""
    tokens = []
    current = []
    quote = None
    escaped = False

    for char in command:
        if escaped:
            current.append(char)
            escaped = False
        elif char == '\\':
            escaped = True
        elif quote:
            if char == quote:
                quote = None
            else:
                current.append(char)
        elif char in ('"', "'"):
            quote = char
        elif char.isspace() or char in ';|&<>':
            if current:
                tokens.append(''.join(current))
                current = []
        else:
            current.append(char)

    if current:
        tokens.append(''.join(current))

    return tokens


# 需要用户确认的命令前缀（解析出的可执行命令 -> 危险子命令/操作）
CONFIRM_REQUIRED_PREFIXES = {
    "rm": None,
    "del": None,
    "rd": None,
    "move": None,
    "mv": None,
    "rename": None,
    "tee": None,
    "rmdir": None,
    "pip": {"install", "uninstall", "run", "download"},
    "pip3": {"install", "uninstall", "run", "download"},
    "npm": {"install", "uninstall", "update", "run", "exec", "publish", "link"},
    "npx": None,
    "pnpm": {"install", "remove", "update", "run", "publish", "exec"},
    "yarn": {"install", "add", "remove", "upgrade", "publish"},
    "brew": {"install", "uninstall", "update", "upgrade", "remove"},
    "apt": {"install", "remove", "purge", "update", "upgrade"},
    "apt-get": {"install", "remove", "purge", "update", "upgrade"},
    "dnf": {"install", "remove", "update", "upgrade"},
    "yum": {"install", "remove", "update", "upgrade"},
    "docker": {"rm", "rmi", "system", "run", "exec", "build", "push", "pull", "restart", "stop", "start", "kill", "stop", "volume", "network", "compose"},
    "kubectl": None,
    "git": {"push", "pull", "merge", "rebase", "reset", "clean", "stash", "checkout", "switch", "restore", "blame", "commit"},
    "ssh": None,
    "scp": None,
    "ftp": None,
    "sftp": None,
    "telnet": None,
    "curl": None,
    "wget": None,
    "python": {"-m", "-c", "http", "pip"},
    "python3": {"-m", "-c", "http", "pip"},
    "node": None,
    "sh": {"-c"},
    "bash": {"-c"},
    "zsh": {"-c"},
    "cmd": {"//c", "/c"},
    "powershell": {"-command", "-c", "-e", "-enc", "-en", "-encodedcommand"},
    "pwsh": {"-command", "-c", "-e", "-enc", "-en", "-encodedcommand"},
}

# 明确禁止的命令（不弹窗，直接拦截）
DANGEROUS_EXECUTABLES = {
    "mkfs", "fdisk", "gdisk", "sfdisk", "parted",
    "shutdown", "reboot", "halt", "poweroff",
    "dd", "del", "rd",
}

# ── 极端危险命令：即使「全部允许」/「本次对话全部允许」也必须最后确认 ──
# 只拦真正会造成不可逆大面积破坏的命令（格式化、删盘根/系统目录、关机等），
# 普通项目内删除、安装依赖、git 操作不在此列，避免把「全部允许」变成摆设。
_SHELL_TOOL_NAMES = {"run_shell", "run_command", "shell", "bash", "terminal", "execute_command"}
_CATASTROPHIC_PATTERNS = [
    r"(?:^|[;&|]\s*)(?:sudo\s+)?format\s+[a-z]:",
    r"(?:^|[;&|]\s*)(?:sudo\s+)?(?:mkfs(?:\.\w+)?|diskpart|clear-disk|format-volume|initialize-disk|fdisk|gdisk|parted)\b",
    r"(?:^|[;&|]\s*)(?:sudo\s+)?dd\s+if=",
    r"(?:^|[;&|]\s*)(?:sudo\s+)?(?:shutdown|reboot|halt|poweroff|stop-computer|restart-computer)\b",
    r":\(\)\s*\{.*\};\s*:\s*&",
]
_DELETE_VERBS = re.compile(
    r"(?:^|[;&|]\s*)(?:remove-item|ri|rm|rmdir|rd|del|erase)\b"
)
_ROOT_DELETE_TARGETS = {
    "/", "/*", "~", "~/*", "..", "../", "*",
    "c:\\", "c:/", "c:\\*", "c:/*",
    "$env:systemroot", "%systemroot%", "$env:windir", "%windir%",
}
_SYSTEM_DIR_RE = re.compile(
    r"[a-z]:[\\/](?:windows(?:[\\/]system32)?|program files(?: \(x86\))?|users|system32|programdata)(?:[\\/]\*)?$"
)
_UNIX_SYSTEM_DIR_RE = re.compile(
    r"/(?:home|usr|etc|var|boot|bin|sbin|lib|opt|root)(?:/\*)?$"
)
_DRIVE_ROOT_RE = re.compile(r"[a-z]:[\\/]?\*?$")


def is_catastrophic_command(command: str) -> bool:
    """判断命令是否属于「极端危险」：格式化磁盘、删盘根/系统目录、关机等。

    用于「全部允许」和「本次对话全部允许」下的最后一道人工确认；
    宁可多确认一条，也不让模型一句命令把系统盘或用户目录删光。
    """
    if not command or not isinstance(command, str):
        return False
    c = command.strip().lower()
    if not c:
        return False
    for pattern in _CATASTROPHIC_PATTERNS:
        if re.search(pattern, c):
            return True
    if _DELETE_VERBS.search(c):
        tokens = re.findall(r'"[^"]*"|\'[^\']*\'|\S+', c)
        for raw in tokens:
            t = raw.strip("\"'").rstrip(";,)}")
            if not t:
                continue
            if t in _ROOT_DELETE_TARGETS:
                return True
            if _DRIVE_ROOT_RE.fullmatch(t) or _SYSTEM_DIR_RE.fullmatch(t):
                return True
            if _UNIX_SYSTEM_DIR_RE.fullmatch(t):
                return True
    return False


def is_hard_floor_tool_call(tool_name: str, tool_args: dict) -> bool:
    """工具调用是否触及极端危险底线（shell 命令或代码编排里的危险操作）。"""
    if not isinstance(tool_args, dict):
        return False
    if tool_name in _SHELL_TOOL_NAMES:
        return is_catastrophic_command(str(tool_args.get("command") or ""))
    if tool_name == "code_execution":
        code = str(tool_args.get("code") or "")
        if is_catastrophic_command(code):
            return True
        # 代码编排里的危险命令通常放在字符串里（run_shell("format C:")），
        # 逐个取出引号里的内容按命令再判一次。
        for m in re.finditer(r'(["\'])(.*?)\1', code, re.S):
            if is_catastrophic_command(m.group(2)):
                return True
        # 直接用 shutil.rmtree 删目录也属于批量删除，保留最后确认
        if re.search(r"\bshutil\.rmtree\s*\(", code):
            return True
        return False
    return False


def _split_command_segments(command: str) -> list[str]:
    """
    按 ;、&&、||、|、& 把一条 shell 命令拆成独立子命令段。
    正确处理引号内的分隔符（不拆）。返回各段（去空）。
    """
    segments: list[str] = []
    current: list[str] = []
    in_quote: str | None = None
    escaped = False
    i = 0
    n = len(command)
    while i < n:
        ch = command[i]
        if escaped:
            current.append(ch)
            escaped = False
            i += 1
            continue
        if ch == '\\' and in_quote is None:
            escaped = True
            i += 1
            continue
        if in_quote:
            current.append(ch)
            if ch == in_quote:
                in_quote = None
            i += 1
            continue
        if ch in ('"', "'"):
            in_quote = ch
            current.append(ch)
            i += 1
            continue
        if ch in (';', '|', '&'):
            # 2>&1 / >&2 里的 & 是文件描述符复制，不是命令分隔符
            if ch == '&' and current and ''.join(current).rstrip().endswith('>'):
                current.append(ch)
                i += 1
                continue
            seg = ''.join(current).strip()
            if seg:
                segments.append(seg)
            current = []
            # 跳过连续的分隔符（&&、||、&）
            j = i
            while j < n and command[j] in (';', '|', '&'):
                j += 1
            i = j
            continue
        current.append(ch)
        i += 1
    if current:
        seg = ''.join(current).strip()
        if seg:
            segments.append(seg)
    return segments


def _parsed_commands(command: str) -> list[tuple[str, list[str]]]:
    """解析命令，返回 [(executable, args), ...]，包含嵌套命令和所有子命令段"""
    nested = _extract_nested_commands(command)
    parsed: list[tuple[str, list[str]]] = []
    for cmd in nested:
        # 先按 ; && || | 拆成多个子命令段，逐段解析
        for seg in _split_command_segments(cmd):
            tokens = _shell_tokenize(seg)
            tokens = [t for t in tokens if t.strip()]
            if not tokens:
                continue

            # 跳过前置环境变量赋值
            i = 0
            while i < len(tokens):
                tok = tokens[i]
                if '=' in tok and not tok.startswith('=') and not tok.startswith('-'):
                    i += 1
                    continue
                break

            if i >= len(tokens):
                continue

            exe = tokens[i]
            # 去掉路径（Windows: C:\Windows\System32\cmd.exe -> cmd.exe）
            if '/' in exe or '\\' in exe:
                exe = exe.replace('\\', '/').split('/')[-1]
            exe = exe.lower().strip('\"\'')
            args = tokens[i + 1:]
            parsed.append((exe, args))

    return parsed


def _is_dangerous(exe: str, args: list[str], command: str) -> str | None:
    """检查是否命中绝对禁止的命令，返回原因或 None"""
    cmd_args_lower = ' '.join([a.lower() for a in args if not a.startswith('-')])

    # dd if=... 直接写入磁盘
    if exe == "dd" and any("if=" in a for a in args):
        return f"禁止使用 dd 的 if 参数直接写磁盘: {command[:100]}"

    # rm -rf 关键路径
    if exe == "rm":
        if '-rf' in args or '-fr' in args:
            # 检查路径参数
            path_args = [a for a in args if not a.startswith('-')]
            for p in path_args:
                p_norm = p.lower()
                if p_norm in ('/', '\\', '~', '.', '..') or p_norm.startswith('c:\\') or p_norm.startswith('c:/'):
                    return f"禁止 rm -rf 系统关键路径: {command[:100]}"
                # 绝对路径的根目录
                if len(p_norm) == 1 and p_norm.isalpha():
                    return f"禁止 rm -rf 驱动器根目录: {command[:100]}"

    # git 高危子命令
    if exe == "git":
        sub = args[0].lower() if args else ""
        if sub in ("push",) and "--force" in args:
            return "禁止 git push --force: 可能破坏远端仓库"

    # 危险可执行文件
    if exe in DANGEROUS_EXECUTABLES:
        return f"禁止执行危险系统命令: {exe}"

    # 兜底正则（保留原有 FORBIDDEN_PATTERNS 作为补充）
    for pattern in FORBIDDEN_PATTERNS:
        if re.search(pattern, command.lower().strip()):
            return f"命令被安全策略拦截（匹配危险模式: {pattern}）: {command[:100]}"

    return None


def _check_command_safety(command: str) -> tuple[bool, str]:
    """检查命令安全性 - 返回 (是否允许, 原因)"""
    parsed = _parsed_commands(command)

    for exe, args in parsed:
        danger = _is_dangerous(exe, args, command)
        if danger:
            logger.warning(f"拦截危险命令: {command[:100]} ({exe} {args})")
            return False, danger

    return True, ""


def _is_readonly(command: str) -> bool:
    """判断是否为只读命令（自动批准），基于命令解析而非纯文本前缀"""
    parsed = _parsed_commands(command)
    if not parsed:
        return False

    # 命令必须只包含只读执行，且没有管道到危险命令
    if _has_write_redirect(command):
        return False  # 重定向 = 写文件，绝非只读
    for exe, args in parsed:
        # PowerShell 里 "$($_.Path)" 这种只是取值表达式，不是命令，别当成未知可执行文件
        if not exe or exe.startswith('$') or exe.startswith('{') or exe in ('.', '..'):
            continue
        if exe not in READONLY_COMMANDS:
            # git 子命令
            if exe == "git" and args and args[0].lower() in ("status", "log", "diff", "show", "branch", "remote", "config"):
                continue
            # 版本检查
            if exe in ("python", "python3", "node", "npm", "pip") and args and args[0] == "--version":
                continue
            return False
    return True


def needs_confirmation(command: str) -> bool:
    """判断命令是否需要用户确认（包括嵌套命令）"""
    if _is_readonly(command):
        return False

    # 任何含重定向写文件的命令都必须确认（覆盖 echo/printf 等本工具可见的绕过）
    if _has_write_redirect(command):
        return True

    parsed = _parsed_commands(command)
    for exe, args in parsed:
        # 明确禁止的会在 _check_command_safety 拦截，这里判断需要确认的
        subs = CONFIRM_REQUIRED_PREFIXES.get(exe)
        if subs is None:
            # None 表示该可执行文件只要出现在非只读上下文就需要确认
            return True
        if isinstance(subs, set):
            sub = args[0].lower() if args else ""
            if sub in subs:
                return True
            # python -m / -c 等
            if exe in ("python", "python3") and sub in ("-m", "-c"):
                return True

        # git 需要额外检查（部分子命令）
        if exe == "git" and args:
            sub = args[0].lower()
            if sub in CONFIRM_REQUIRED_PREFIXES["git"]:
                return True

        # 重定向写文件
        if exe == "tee":
            return True

        # 管道到危险命令
        if exe in ("sh", "bash", "zsh", "cmd", "powershell", "pwsh") and any(
            a in ("-c", "//c", "/c", "-command") for a in args
        ):
            return True

    return False


def _has_unquoted_bash_chain(command: str) -> bool:
    """命令顶层（引号外）有没有 && 或 ||；引号里的 JS 逻辑或不能误判。"""
    quote = None
    i = 0
    n = len(command)
    while i < n:
        ch = command[i]
        if quote:
            if ch == quote:
                quote = None
            elif ch == "`" and quote != "'" and i + 1 < n:
                i += 1
        else:
            if ch in ("'", '"'):
                quote = ch
            elif i + 1 < n and command[i:i + 2] in ("&&", "||"):
                return True
        i += 1
    return False


def _project_shell_env(project_path: Optional[Path]) -> dict:
    """让项目虚拟环境里的 python/pytest 优先于系统解释器，并确保 JAVA_HOME 指向真实 JDK 且 Java 输出 UTF-8。

    项目可能是仓库/工作区的子目录，所以逐级向上最多 4 层找 .venv/venv。
    """
    env = dict(os.environ)
    venv_found = False
    if project_path:
        try:
            cur = Path(project_path).resolve()
        except Exception:
            cur = Path(project_path)
        candidates: list[Path] = [cur]
        for _ in range(4):
            parent = cur.parent
            if parent == cur:
                break
            candidates.append(parent)
            cur = parent
        for base in candidates:
            if venv_found:
                break
            for rel in (".venv/Scripts", ".venv/bin", "venv/Scripts", "venv/bin"):
                d = base / rel
                py = d / ("python.exe" if sys.platform == "win32" else "python")
                if py.is_file():
                    old = env.get("PATH", "")
                    env["PATH"] = str(d) + (os.pathsep + old if old else "")
                    env["VIRTUAL_ENV"] = str(d.parent)
                    venv_found = True
                    break

    # JAVA_HOME 防呆：之前模型把 ANDROID_HOME 赋给 JAVA_HOME 去拼 java/bin/keytool.exe 必然失败
    exe_suffix = ".exe" if sys.platform == "win32" else ""
    jh = env.get("JAVA_HOME", "")
    if not jh or not (Path(jh) / "bin" / f"java{exe_suffix}").is_file():
        java_on_path = shutil.which("java", path=env.get("PATH"))
        if java_on_path:
            real_jdk_bin = Path(java_on_path).resolve().parent
            if (real_jdk_bin / f"java{exe_suffix}").is_file():
                env["JAVA_HOME"] = str(real_jdk_bin.parent)
                old_path = env.get("PATH", "")
                if str(real_jdk_bin).lower() not in old_path.lower():
                    env["PATH"] = str(real_jdk_bin) + os.pathsep + old_path
    # 让 keytool / apksigner / javac 子进程输出 UTF-8，避免 PowerShell 里出现「锟斤拷」乱码
    jto = env.get("JAVA_TOOL_OPTIONS", "")
    if "-Dfile.encoding=" not in jto:
        env["JAVA_TOOL_OPTIONS"] = (jto + " " if jto else "") + "-Dfile.encoding=UTF-8 -Duser.language=en"
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


async def _run_shell_exec(
    command: str,
    timeout: int = 60,
    project_path: Optional[Path] = None,
) -> str:
    """
    执行 shell 命令（内部实现；对外请用 run_shell）
    """
    # 参数验证
    if not command:
        return "错误: 命令不能为空"
    if not isinstance(command, str):
        return f"错误: 命令必须是字符串，当前类型: {type(command).__name__}"
    if not command.strip():
        return "错误: 命令不能为空（只有空白字符）"

    # 安全检查
    safe, reason = _check_command_safety(command)
    if not safe:
        return reason

    # 验证 project_path 存在
    if project_path and not Path(project_path).exists():
        return f"错误: 工作目录不存在: {project_path}"

    if sys.platform == "win32" and _has_unquoted_bash_chain(command):
        return (
            "错误: Windows PowerShell 5.1 不支持用 && 或 || 连接命令。"
            "请拆成两次 run_shell，或改用 PowerShell 写法："
            "成功后再跑用 `; if ($?) { 第二条 }`，失败后再跑用 `; if (-not $?) { 第二条 }`。"
            "引号里的 && / || 不受此限制。"
        )

    try:
        logger.info(f"执行 shell 命令: {command[:100]} (cwd: {project_path})")

        # Windows 下显式走 PowerShell：cmd.exe 认不出管道/Select-String 一类写法，
        # 模型按 PowerShell 语法写命令时会被 cmd 判成「不是内部或外部命令」。
        shell_env = _project_shell_env(project_path)
        if sys.platform == "win32":
            # Windows PowerShell 默认按控制台代码页（中文系统是 GBK）解码子进程输出，
            # 会把 node/vitest 的 UTF-8 对勾和中文变成乱码；先统一切到 UTF-8。
            ps_command = (
                "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
                "$OutputEncoding = [System.Text.Encoding]::UTF8; "
                + command
            )
            proc = await asyncio.create_subprocess_exec(
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                ps_command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(project_path) if project_path else None,
                env=shell_env,
            )
        else:
            proc = await asyncio.create_subprocess_shell(
                command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(project_path) if project_path else None,
                env=shell_env,
            )

        def _kill_tree_sync(pid: int):
            """同步杀整棵进程树。不用 await，因为取消路径里 await 会立刻再抛 CancelledError。"""
            import subprocess as _sp
            try:
                if sys.platform == "win32" and pid:
                    _sp.Popen(["taskkill", "/F", "/T", "/PID", str(pid)],
                              stdout=_sp.DEVNULL, stderr=_sp.DEVNULL)
                    return
            except Exception:
                pass
            try:
                proc.kill()
            except Exception:
                pass

        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
            exit_code = proc.returncode
        except asyncio.TimeoutError:
            # 只 kill shell 会留下子进程（npm/node/java…），Windows 上用 taskkill /T 杀整棵树
            try:
                if sys.platform == "win32" and proc.pid:
                    _killer = await asyncio.create_subprocess_exec(
                        "taskkill", "/F", "/T", "/PID", str(proc.pid),
                        stdout=asyncio.subprocess.DEVNULL,
                        stderr=asyncio.subprocess.DEVNULL,
                    )
                    await asyncio.wait_for(_killer.wait(), timeout=10)
                else:
                    proc.kill()
            except Exception:
                _kill_tree_sync(proc.pid if proc.pid else 0)
            try:
                await asyncio.wait_for(proc.wait(), timeout=5)
            except Exception:
                pass
            logger.warning(f"命令超时 ({timeout}秒): {command[:100]}")
            return f"命令超时 ({timeout}秒)，已终止该命令及其子进程: {command[:100]}"
        except asyncio.CancelledError:
            # 用户点「取消」或执行器超时会把这里取消掉。不收拾进程的话，
            # 命令会继续在后台跑（手机上看着像停了，其实还在改文件）。
            _kill_tree_sync(proc.pid if proc.pid else 0)
            logger.warning(f"命令被取消，已终止进程树: {command[:100]}")
            raise

        result = ""
        if stdout:
            result += smart_decode(stdout)
        if stderr:
            result += f"\n[stderr]\n{smart_decode(stderr)}"
        if exit_code != 0:
            result += f"\n[退出码: {exit_code}]"

        # 截断过长输出
        if len(result) > 20000:
            result = f"... (输出过长已省略前半部分，原共 {len(result)} 字符) ...\n\n" + result[-20000:]

        return result if result.strip() else "(无输出)"

    except FileNotFoundError as e:
        error_msg = f"命令未找到: {str(e) or e.__class__.__name__}"
        logger.error(f"Shell 执行失败 - {error_msg}")
        return f"执行失败: {error_msg}"
    except PermissionError as e:
        error_msg = f"权限不足: {str(e) or e.__class__.__name__}"
        logger.error(f"Shell 执行失败 - {error_msg}")
        return f"执行失败: {error_msg}"
    except OSError as e:
        error_msg = f"系统错误 (errno={e.errno}): {str(e) or e.strerror or e.__class__.__name__}"
        logger.error(f"Shell 执行失败 - {error_msg}")
        return f"执行失败: {error_msg}"
    except Exception as e:
        # 确保异常信息不为空
        error_detail = str(e)
        if not error_detail:
            error_detail = f"{type(e).__name__} (无错误信息)"
        logger.error(f"Shell 执行失败: {type(e).__name__}: {error_detail}")
        return f"执行失败: {error_detail}"



def _unsupported_win_syntax_hint(command: str) -> str:
    """Windows PowerShell 下必失败且极浪费步数的 bash 专属写法，提前给出可执行替代方案。"""
    if os.name != "nt" or not command:
        return ""
    cmd = command.strip()
    reasons = []
    if re.search(r"<<\s*['\"]?\w+", cmd):
        reasons.append("bash heredoc（<<'PY' / <<EOF）在 PowerShell 会直接报「重定向运算符后面缺少文件规范」")
    if re.search(r"\|\s*head\b", cmd):
        reasons.append("PowerShell 默认没有 head 命令（改用 | Select-Object -First N）")
    if re.search(r"node\s+--check\s+[^\s'\"]*\.html\b", cmd, re.I):
        reasons.append("node --check 只能检查 .js 文件，不能直接检查 .html（HTML 整文件做 JS 语法检查必报 SyntaxError）")
    if re.search(r"python(?:\.exe)?\s+-c\s+['\"]\s*\n", cmd, re.I):
        reasons.append("多行 Python 代码写在 run_shell 的 python -c 引号里极易转义出错，且系统 python 不一定安装了 playwright 等包")
    if reasons:
        return (
            "[命令未执行：Windows 环境写法不兼容]\n- " + "\n- ".join(reasons) +
            "\n建议替代做法：\n"
            "1) 检查 HTML 游戏能否运行：直接用 web_smoke_check(path=..., expect_game=True)，它会用真实浏览器抓 JS 报错与运行异常；\n"
            "2) 要检查内嵌 JS 语法：用 write_file 把提取出的 JS 写成临时 .js 文件后跑 node --check 文件名.js，跑完删除临时文件；\n"
            "3) 要写多行 Python/Node 脚本：直接用 run_script 传完整代码（支持 subprocess/os 等完整标准库），或 write_file 写 .py 后用 run_script 执行，避免 run_shell python -c 引号转义；浏览器玩法/报错验证请直接用内置 web_smoke_check（自带 Node Playwright，不需要 pip 安装 playwright）。"
        )
    return ""


def _manual_apk_shell_hint(command: str) -> str:
    """拦截手搓 aapt2/d8/zipalign 编译链，避免模型在 R.java、虚拟盘符、d8.bat 上空耗上百步。"""
    if os.name != "nt" or not command:
        return ""
    cmd = command.strip()
    if re.search(r"POMELOZ_ALLOW_MANUAL_APK\s*=\s*[\"']?1", cmd):
        return ""
    # 只读探查与清理残留脚本（删除/移动/列目录）放行，防止误伤整理目录操作
    if re.match(r"^\s*(?:Remove-Item|rm|del|dir|ls|Get-ChildItem|Move-Item|Copy-Item)\b", cmd, re.I):
        return ""
    if not re.search(r"(?:\baapt2(?:\.exe)?[\"\']?\s+link\b|\bd8(?:\.bat)?[\"\']?\s+(?:--output|--min-api)|\bzipalign(?:\.exe)?[\"\']?\s+-|apk_build[\\/](?:build\.py|[^\s\"']*\.ps1)|build_apk\.ps1|apk_build\\build_apk)", cmd, re.I):
        return ""
    return (
        "[命令未执行：已拦截手动 APK 编译链，改用一键打包工具]\n"
        "手写 aapt2/javac/d8/zipalign 脚本极易因 R.java 未加入编译、d8.bat 调用方式、虚拟映射盘符等问题反复报错耗尽步数（实测曾空耗 90+ 步仍未交付）。\n"
        "正确做法：直接在工具调用（function calling）中发起 `build_web_apk` 工具（不是 shell 命令！），参数传 html_path、app_name、独立 package_name——它会自动收集 HTML 同目录外链的 game.js/style.css/图片一起打进 assets、生成专属 5 档图标 + Android 8+ 自适应图标（有 icon.png 自动用，传 icon_path 指定）、按画布宽高比自动锁横屏/竖屏、沉浸式全屏 WebView 原生壳、自动签名并自检；\n"
        "若 `build_web_apk` 返回报错，按它的具体报错信息修复（如缺少工具链、HTML 报错），或用 `apk_verify` 工具复核产物。\n"
        "（仅当用户任务本身就是开发/调试 APK 构建工具链时，才可在命令中显式加 `$env:POMELOZ_ALLOW_MANUAL_APK='1'` 绕过此拦截。）"
    )


_AGENT_TOOL_NAMES_IN_SHELL = {"build_web_apk", "apk_verify", "web_smoke_check", "send_file_to_user", "run_script"}


def _tool_name_in_shell_hint(command: str) -> str:
    """模型把内置工具名误当 shell 命令执行/where 查找时，明确指回工具调用，避免误以为环境没装去手搓。"""
    if not command:
        return ""
    c = command.strip()
    # 纯工具名命令（可带参数尾巴、引号、cmd /c 包装）
    norm = re.sub(r"^(?:cmd(?:\.exe)?\s+/c\s+|powershell(?:\.exe)?\s+-Command\s+|&\s+|\.\\)", "", c, flags=re.I).strip()
    m = re.match(r"^['\"]?([a-z_]+)['\"]?(?:\s|$)", norm, re.I)
    first_tok = m.group(1) if m else ""
    # where.exe <tool> / Get-Command *apk*
    is_where_tool = bool(re.search(r"(?:where(?:\.exe)?|Get-Command)\b[^\n|;]*\b(build_web_apk|apk_verify|web_smoke_check)\b", c, re.I))
    if first_tok not in _AGENT_TOOL_NAMES_IN_SHELL and not is_where_tool:
        return ""
    return (
        f"[命令未执行：{first_tok or 'build_web_apk'} 是内置工具，不是命令行程序]\n"
        "它不在 PATH 里，where/which/cmd 都找不到——请不要因此去手写 aapt2/d8 编译脚本！\n"
        "请直接在「工具调用（function calling）」中发起对应工具，例如：\n"
        "- 打包 APK：调用工具 `build_web_apk`，参数传 html_path=index.html、app_name=飞机大战\n"
        "- 验收 APK：调用工具 `apk_verify`，参数传 apk_path=index.apk\n"
        "- 浏览器冒烟：调用工具 `web_smoke_check`，参数传 path=index.html、expect_game=True\n"
        "- 发文件给用户：调用工具 `send_file_to_user`（每次发一个文件路径）。"
    )


async def run_shell(
    command: str,
    timeout: int = 120,
    project_path: Optional[Path] = None,
) -> str:
    """执行 shell 命令；可写命令执行前后对比项目基线，供任务级文件回滚。"""
    hint = _tool_name_in_shell_hint(command) or _unsupported_win_syntax_hint(command) or _manual_apk_shell_hint(command)
    if hint:
        return hint
    track = False
    if project_path:
        try:
            from backend.agent.checkpoints import prepare_shell_snapshot, sync_shell_changes
            # 只读命令不动磁盘，跳过快照避免首次扫描/备份开销。
            # 快照/对比涉及文件复制与遍历，放到线程里跑，避免阻塞 async 事件循环。
            if not _is_readonly(command):
                await asyncio.to_thread(prepare_shell_snapshot, Path(project_path))
                track = True
        except Exception as e:
            logger.debug(f"shell 回滚基线准备跳过: {e}")
    try:
        return await _run_shell_exec(command, timeout=timeout, project_path=project_path)
    finally:
        if track:
            try:
                await asyncio.to_thread(sync_shell_changes, Path(project_path))
            except Exception as e:
                logger.debug(f"shell 回滚变更记录跳过: {e}")


# 工具 schema
run_shell.schema = lambda: {
    "type": "function",
    "function": {
        "name": "run_shell",
        "description": "执行 shell 命令（只读命令自动执行，有副作用的命令需要用户确认）",
        "parameters": {
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "要执行的命令。复杂多行 Python/JS 脚本请改用 run_script 工具（免引号转义）"},
                "timeout": {"type": "integer", "description": "超时时间（秒），默认 120；编译/打包/测试命令建议传 300", "default": 120},
            },
            "required": ["command"],
        },
    },
}


async def run_tests(
    test_command: Optional[str] = None,
    timeout: int = 120,
    project_path: Optional[Path] = None,
) -> str:
    """
    运行测试并返回精简结果
    自动检测项目类型，或使用指定的测试命令
    """
    # 自动检测测试命令
    if not test_command:
        if project_path:
            # Python 项目
            if (project_path / "pytest.ini").exists() or (project_path / "setup.py").exists() or (project_path / "pyproject.toml").exists():
                test_command = "python -m pytest -v --tb=short"
            # Node.js 项目
            elif (project_path / "package.json").exists():
                test_command = "npm test"
            else:
                test_command = "echo '未检测到测试框架，请指定 test_command'"

    if not test_command:
        return "错误: 无法检测测试命令，请指定 test_command"

    logger.info(f"运行测试: {test_command}")

    try:
        # Windows 使用 PowerShell
        if hasattr(asyncio, "WindowsSelectorEventLoopPolicy"):
            proc = await asyncio.create_subprocess_shell(
                test_command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(project_path) if project_path else None,
            )
        else:
            proc = await asyncio.create_subprocess_shell(
                test_command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(project_path) if project_path else None,
            )

        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
            exit_code = proc.returncode
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            return f"测试超时 ({timeout}秒)"

        output = ""
        if stdout:
            output += stdout.decode("utf-8", errors="replace")
        if stderr:
            output += f"\n{smart_decode(stderr)}"

        # 解析测试结果
        passed = 0
        failed = 0
        errors = 0

        # pytest 格式
        import re
        pytest_match = re.search(r'(\d+)\s+passed', output)
        if pytest_match:
            passed = int(pytest_match.group(1))
        pytest_fail = re.search(r'(\d+)\s+failed', output)
        if pytest_fail:
            failed = int(pytest_fail.group(1))
        pytest_error = re.search(r'(\d+)\s+error', output)
        if pytest_error:
            errors = int(pytest_error.group(1))

        # 精简输出：只保留失败的测试和最后总结
        lines = output.split('\n')
        summary_lines = []
        failure_lines = []
        in_failure = False

        for line in lines:
            # 收集失败信息
            if 'FAILED' in line or 'ERROR' in line or 'failed' in line.lower():
                failure_lines.append(line)
                in_failure = True
            elif in_failure and (line.startswith(' ') or line.startswith('\t') or line.startswith('E ')):
                failure_lines.append(line)
            elif in_failure and line.strip() == '':
                in_failure = False
            # 收集总结
            if 'passed' in line.lower() or 'failed' in line.lower() or 'test run' in line.lower():
                summary_lines.append(line)

        # 构建精简结果
        result = f"测试命令: {test_command}\n"
        result += f"退出码: {exit_code}\n"

        if passed or failed or errors:
            result += f"\n测试结果: ✅ {passed} 通过, ❌ {failed} 失败, ⚠️ {errors} 错误\n"

        if failure_lines:
            result += f"\n失败详情:\n" + "\n".join(failure_lines[:30])
            if len(failure_lines) > 30:
                result += f"\n... (还有 {len(failure_lines) - 30} 行)"

        if summary_lines:
            result += f"\n总结:\n" + "\n".join(summary_lines[-5:])

        if not failure_lines and not summary_lines:
            result += f"\n输出:\n" + output[:2000]

        return result

    except Exception as e:
        logger.error(f"测试运行失败: {e}")
        return f"测试运行失败: {str(e)}"


run_tests.schema = lambda: {
    "type": "function",
    "function": {
        "name": "run_tests",
        "description": "运行项目测试并返回精简结果。自动检测 pytest/npm test 等测试框架，也可指定测试命令。",
        "parameters": {
            "type": "object",
            "properties": {
                "test_command": {"type": "string", "description": "测试命令（不指定则自动检测）"},
                "timeout": {"type": "integer", "description": "超时时间（秒）", "default": 120},
            },
        },
    },
}
