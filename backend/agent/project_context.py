"""项目上下文文件（AGENTS.md）—— 让模型第一次就懂这个仓库。

背景：现在的系统提示词是全局的，模型并不知道某个仓库「测试怎么跑、哪些目录别碰、
代码风格是什么」。业界已收敛的做法是在仓库根放一份 AGENTS.md，agent 每次任务自动读
（Red Hat / arXiv 的 harness 研究都推荐这么干）。

约定：
- 只读根目录的 AGENTS.md、.pomeloz/AGENTS.md，以及兼容的 CLAUDE.md；
- 最多 150 行 / 6000 字符，超了截断并明确告诉模型「已截断」；
- 文件不存在时不擅自往用户仓库里写东西，只在系统提示里补一句「可以建一个」。
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

CONTEXT_FILE_CANDIDATES = (
    "AGENTS.md",
    ".pomeloz/AGENTS.md",
    "CLAUDE.md",
)
DEFAULT_FILE_NAME = "AGENTS.md"
MAX_LINES = 150
MAX_CHARS = 6000


def _read_limited(p: Path) -> str:
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except Exception as e:
        logger.warning(f"读取 {p} 失败: {e}")
        return ""
    lines = text.splitlines()
    truncated = False
    if len(lines) > MAX_LINES:
        lines = lines[:MAX_LINES]
        truncated = True
    body = "\n".join(lines).strip()
    if len(body) > MAX_CHARS:
        body = body[:MAX_CHARS]
        truncated = True
    if truncated:
        body += "\n\n（以上内容已按上限截断。需要更详细信息时直接读文件。）"
    return body


def find_context_files(project_path: Optional[Path | str]) -> list[Path]:
    if not project_path:
        return []
    root = Path(project_path)
    if not root.exists():
        return []
    out: list[Path] = []
    for name in CONTEXT_FILE_CANDIDATES:
        p = root / name
        if p.is_file():
            out.append(p)
    return out


def load_project_context(project_path: Optional[Path | str]) -> str:
    """返回拼好的项目上下文段落；没有上下文文件时返回空串。"""
    files = find_context_files(project_path)
    if not files:
        return ""
    parts = ["# 项目约定（来自仓库内的上下文文件，必须遵守）"]
    for p in files[:2]:  # 最多两份，防止 token 爆炸
        body = _read_limited(p)
        if body:
            parts.append(f"## {p.name}\n{body}")
    return "\n\n".join(parts) if len(parts) > 1 else ""


# ---------------------------------------------------------------------------
# 自动生成初稿
# ---------------------------------------------------------------------------
def _detect(root: Path) -> dict:
    """扫一遍仓库，猜出「怎么装、怎么测、怎么跑」。只读，不执行任何命令。"""
    info: dict = {"name": root.name, "stack": [], "install": "", "test": "", "run": "", "dirs": []}

    pkg = root / "package.json"
    if pkg.is_file():
        info["stack"].append("Node/前端")
        try:
            data = json.loads(pkg.read_text(encoding="utf-8"))
            scripts = data.get("scripts") or {}
            if (root / "pnpm-lock.yaml").exists():
                info["install"] = "pnpm install"
            elif (root / "yarn.lock").exists():
                info["install"] = "yarn"
            else:
                info["install"] = "npm install"
            info["test"] = f"npm run {next((s for s in ('test', 'test:unit', 'vitest') if s in scripts), 'test')}" if scripts else ""
            info["run"] = f"npm run {next((s for s in ('dev', 'start', 'serve') if s in scripts), 'dev')}"
            deps = {**data.get("dependencies", {}), **data.get("devDependencies", {})}
            if "vue" in deps:
                info["stack"].append("Vue")
            if "react" in deps:
                info["stack"].append("React")
            if "typescript" in deps:
                info["stack"].append("TypeScript")
                if (root / "tsconfig.json").exists():
                    info["test"] = (info["test"] + "；" if info["test"] else "") + "npx tsc --noEmit"
        except Exception:
            pass

    for marker, label, test_cmd in (
        ("requirements.txt", "Python", "pytest -q"),
        ("pyproject.toml", "Python", "pytest -q"),
        ("Cargo.toml", "Rust", "cargo check"),
        ("go.mod", "Go", "go build ./..."),
    ):
        if (root / marker).exists():
            info["stack"].append(label)
            if not info["test"] or label != "Python":
                info["test"] = test_cmd
            if label == "Python":
                info["install"] = info["install"] or "pip install -r requirements.txt"
                if (root / "pytest.ini").exists() or (root / "tests").is_dir():
                    info["test"] = "pytest -q"

    for d in ("src", "backend", "frontend", "app", "tests", "docs", "scripts"):
        if (root / d).is_dir():
            info["dirs"].append(d)
    return info


def build_draft(project_path: Path | str) -> str:
    root = Path(project_path)
    info = _detect(root)
    lines = [
        f"# {info['name']}",
        "",
        "<!-- 由 PomeloZ 生成的项目约定草稿。请按实际情况修改；删掉不需要的条目。",
        "     这份文件会在每次任务开始时进入模型的上下文，所以保持简短（建议 30–80 行）。 -->",
        "",
        f"- 技术栈：{' / '.join(info['stack']) or '未识别'}",
        f"- 主要目录：{', '.join(info['dirs']) or '（待补充）'}",
    ]
    if info["install"]:
        lines.append(f"- 安装依赖：`{info['install']}`")
    if info["test"]:
        lines.append(f"- 检查/测试：`{info['test']}`")
    if info["run"]:
        lines.append(f"- 本地运行：`{info['run']}`")
    lines += [
        "",
        "## 约定",
        "",
        "- 改代码前先读完整文件，不要凭猜测编辑。",
        "- 改完后端/前端代码，先跑上面的「检查/测试」命令，通过后再汇报完成。",
        "- 不要提交 `node_modules/`、`.venv/`、`dist/`、日志和密钥文件。",
        "",
        "## 已知坑",
        "",
        "- （在这里记下这个仓库特有的坑，比如必须用某个 Python 解释器、某接口只在特定端口可用）",
        "",
    ]
    return "\n".join(lines)


async def init_project_context(project_path=None, force: bool = False) -> str:
    """在工作区生成 AGENTS.md 草稿。已存在且 force=False 时不覆盖。"""
    if not project_path:
        return "还没有选择项目目录，无法生成项目约定文件。"
    root = Path(project_path)
    if not root.is_dir():
        return f"项目目录不存在: {root}"

    target = root / DEFAULT_FILE_NAME
    existing = find_context_files(root)
    if existing and not force:
        return (f"项目里已经有上下文文件了：{', '.join(p.name for p in existing)}。"
                f"如果要重写，请显式说明（force=True）。")

    try:
        target.write_text(build_draft(root), encoding="utf-8")
    except Exception as e:
        return f"写入 {target} 失败: {e}"
    return (f"已生成 {target.name}（{len(build_draft(root).splitlines())} 行）。"
            f"里面是根据目录结构推断的草稿，建议让用户补充「已知坑」和代码风格约定。")


def schema() -> dict:
    return {
        "type": "function",
        "function": {
            "name": "init_project_context",
            "description": (
                "为当前项目生成 AGENTS.md 项目约定文件（安装/测试/运行命令、目录约定），"
                "之后每次任务模型都会自动读到它。用户说「让 AI 更懂这个项目」「初始化项目配置」时用。"
                "已存在上下文文件时不会覆盖。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "force": {"type": "boolean", "description": "已存在时是否覆盖，默认 false"},
                },
                "required": [],
            },
        },
    }


init_project_context.schema = schema
