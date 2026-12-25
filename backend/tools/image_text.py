"""read_image_text —— 让纯文本模型也能读图上的字。

用户的模型没有视觉能力，但截图里的内容往往就是关键信息（报错、界面、
聊天记录、文档片段）。这个工具在本地做 OCR，把文字按行还原出来交给模型。

支持两种输入：
- 手机刚发上来的图片引用 `pomeloz://uploads/xxx.png`
- 项目里的任意图片路径（登录页截图、设计稿里的文案等）
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

MAX_IMAGES = 4


async def read_image_text(path: str = "", project_path: Optional[str] = None) -> str:
    from backend.agent import ocr
    from backend.agent.attachments import REF_PREFIX, ref_to_path

    raw = (path or "").strip().strip('"').strip("'")
    if not raw:
        return "请提供图片路径，或直接引用用户刚发上来的图片（pomeloz://uploads/...）。不要编造图片路径。"

    targets: list[Path] = []
    for part in raw.replace("\n", ",").split(","):
        p = part.strip()
        if not p:
            continue
        if p.startswith(REF_PREFIX):
            got = ref_to_path(p)
            if got and Path(got).is_file():
                targets.append(Path(got))
            continue
        cand = Path(p)
        if not cand.is_absolute() and project_path:
            cand = Path(project_path) / p
        if cand.is_file():
            targets.append(cand)

    if not targets:
        return (f"错误：图片文件不存在或未找到：{raw[:200]}。"
                "该文件并不存在，不要猜测或编造截图/参考图文件名；"
                "如果用户本轮消息里没有附带图片引用，直接回到用户的文字需求继续完成任务，"
                "绝对不要为不存在的文件去 pip 安装 OCR 或其他依赖。")

    if not ocr.is_available():
        return ("本地 OCR 引擎暂不可用。请优先依据上下文已有文字或代码完成任务；"
                "确需识别上述已存在的真实截图文字时，再用 run_script 在项目虚拟环境处理，不要盲目重装。")

    lines: list[str] = []
    for i, p in enumerate(targets[:MAX_IMAGES], 1):
        text = await ocr.image_to_text_async(p)
        head = f"[{p.name}]" if len(targets) > 1 else ""
        lines.append(f"{head}\n{text}".strip() if text else f"{head}（这张图没识别出文字，可能不是文字类截图）")

    body = "\n\n".join(lines)
    return ("以下是本地 OCR 识别出的图片文字（可能有错字、顺序也可能不完美，"
            "需要精确内容时请向用户确认）：\n\n" + body)


def schema() -> dict:
    return {
        "type": "function",
        "function": {
            "name": "read_image_text",
            "description": (
                "用本地 OCR 读出图片里的文字。用户发的截图、报错截图、界面截图、"
                "文档照片都可以，返回按行还原的纯文本。想看图片内容时先调它。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "图片路径；可以是 pomeloz://uploads/xxx.png（用户刚发的图），也可以是项目内的相对/绝对路径，多个用逗号分隔",
                    },
                },
                "required": ["path"],
            },
        },
    }


read_image_text.schema = schema
