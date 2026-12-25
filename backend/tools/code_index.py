"""
代码库索引 - 结构化符号检索
不依赖 tree-sitter，用正则提取 Python 的 class/function 定义。
"""
import ast
import logging
import re
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# 缓存：project_path -> {file: {classes: [(name, lineno, methods)], functions: [(name, lineno)]}}
_index_cache: dict[str, dict] = {}

_SKIP_PARTS = {"venv", ".venv", "node_modules", "__pycache__", ".git", "dist", "build"}
_JS_SUFFIXES = {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".vue"}
_JS_CLASS_RE = re.compile(r"^\s*(?:export\s+(?:default\s+)?)?class\s+([A-Za-z_$][\w$]*)", re.M)
_JS_FUNC_RE = re.compile(
    r"^\s*(?:export\s+(?:default\s+)?)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(", re.M
)
_JS_ARROW_RE = re.compile(
    r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*=>",
    re.M,
)
_JS_FUNC_EXPR_RE = re.compile(
    r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s+)?function\b", re.M
)


def _index_python_file(pyfile: Path) -> dict:
    tree = ast.parse(pyfile.read_text(encoding="utf-8", errors="replace"))
    classes = []
    functions = []
    # 显式遍历顶层 body，避免依赖 node.parent（Python ast 节点没有该属性）
    # 第一遍：收集类 + 顶层函数
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            methods = [n.name for n in node.body
                       if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
            classes.append((node.name, node.lineno, methods))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            # 模块顶层函数
            functions.append((node.name, node.lineno))
    # 类方法单独记入 functions（带类前缀，便于 find_symbol 搜到方法名）
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            for m in node.body:
                if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    functions.append((f"{node.name}.{m.name}", m.lineno))
    return {"classes": classes, "functions": functions}


def _index_js_file(path: Path) -> dict:
    """JS/TS/Vue 没有 AST 依赖，用行首正则提取常见定义，够定位入口用。"""
    text = path.read_text(encoding="utf-8", errors="replace")
    classes = []
    functions = []

    def line_of(pos: int) -> int:
        return text.count("\n", 0, pos) + 1

    seen: set[tuple[str, int]] = set()
    for m in _JS_CLASS_RE.finditer(text):
        name, line = m.group(1), line_of(m.start())
        if (name, line) not in seen:
            seen.add((name, line))
            classes.append((name, line, []))
    for rx in (_JS_FUNC_RE, _JS_ARROW_RE, _JS_FUNC_EXPR_RE):
        for m in rx.finditer(text):
            name, line = m.group(1), line_of(m.start())
            if (name, line) not in seen:
                seen.add((name, line))
                functions.append((name, line))
    return {"classes": classes, "functions": functions}


def index_project(project_path: Path) -> dict:
    """扫描项目，建立 Python + JS/TS/Vue 符号索引。"""
    key = str(project_path)
    if key in _index_cache:
        return _index_cache[key]

    index = {}
    for filepath in project_path.rglob("*"):
        if not filepath.is_file() or filepath.suffix.lower() not in (".py", *_JS_SUFFIXES):
            continue
        if any(p in _SKIP_PARTS for p in filepath.parts):
            continue
        try:
            if filepath.suffix.lower() == ".py":
                entry = _index_python_file(filepath)
            else:
                entry = _index_js_file(filepath)
            if entry["classes"] or entry["functions"]:
                rel = str(filepath.relative_to(project_path))
                index[rel] = entry
        except Exception:
            continue

    _index_cache[key] = index
    logger.info(f"[index] {project_path}: {len(index)} files indexed")
    return index


def find_symbol(name: str, project_path: Path) -> list[dict]:
    """按名字找类或函数定义位置。"""
    index = index_project(project_path)
    results = []
    name_lower = name.lower()
    for filepath, symbols in index.items():
        for cls_name, lineno, methods in symbols["classes"]:
            if name_lower in cls_name.lower():
                results.append({"type": "class", "name": cls_name, "file": filepath, "line": lineno, "methods": methods})
        for fn_name, lineno in symbols["functions"]:
            if name_lower in fn_name.lower():
                results.append({"type": "function", "name": fn_name, "file": filepath, "line": lineno})
    return results


def clear_cache(project_path: Optional[Path] = None):
    if project_path:
        _index_cache.pop(str(project_path), None)
    else:
        _index_cache.clear()


# ---- Agent 工具接口 ----
async def find_symbol_tool(name: str, project_path: Optional[Path] = None) -> str:
    """按名字找类/函数定义位置。"""
    if not project_path:
        return "需要指定 project_path"
    results = find_symbol(name, project_path)
    if not results:
        return f"没找到包含 '{name}' 的类或函数"
    lines = [f"找到 {len(results)} 个结果:"]
    for r in results:
        if r["type"] == "class":
            lines.append(f"  class {r['name']} @ {r['file']}:{r['line']}  methods: {', '.join(r['methods'][:10])}")
        else:
            # 类方法形如 "Class.method"，展示更友好
            disp = r['name']
            if '.' in disp:
                disp = f"{disp}  (class method)"
            lines.append(f"  def {disp} @ {r['file']}:{r['line']}")
    return "\n".join(lines)


find_symbol_tool.schema = lambda: {
    "type": "function",
    "function": {
        "name": "find_symbol",
        "description": "在项目代码中按名字查找类或函数的定义位置（结构化索引，比全文搜索快）",
        "parameters": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "类名或函数名（支持模糊匹配）"},
            },
            "required": ["name"],
        },
    },
}
