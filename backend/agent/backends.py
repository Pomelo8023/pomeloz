"""
Agent Backend 抽象层
====================

PomeloZ 的核心设计决策：不自己写 Agent 循环，而是把 Agent 后端做成可插拔接口。

- BuiltinAgentBackend：内置 ReAct 循环（当前默认，用于没装外部 CLI 时）
- CliAgentBackend：spawn 外部 CLI（claude / codex / openinterpreter），把输出转发成事件

配置：~/.pomeloz/config/settings.yaml
  agent_backend: "builtin"   # 或 "cli"
  cli_command: "claude"      # 外部 CLI 命令
"""
from __future__ import annotations

import asyncio
import logging
import os
import shlex
from abc import ABC, abstractmethod
from pathlib import Path
from typing import AsyncGenerator, Optional, Callable, Awaitable

from backend.config.settings import settings

logger = logging.getLogger(__name__)

# confirm_callback: async (tool_name, tool_args, description) -> bool
ConfirmCallback = Callable[[str, dict, str], Awaitable[bool]]
# question_callback: async (question_payload) -> answer_payload
#   question_payload: {question, header, options, multi_select, allow_custom, question_id}
#   answer_payload: {request_id, selected: [...], custom: str, answered: bool}
QuestionCallback = Callable[[dict], Awaitable[dict]]


class AgentBackend(ABC):
    """Agent 后端抽象基类。所有后端都产生统一的事件流给 ws.py。"""

    def __init__(
        self,
        project_path: Optional[Path] = None,
        confirm_callback: Optional[ConfirmCallback] = None,
        question_callback: Optional[QuestionCallback] = None,
    ):
        self.project_path = project_path
        self.confirm_callback = confirm_callback
        self.question_callback = question_callback

    @abstractmethod
    async def run(
        self,
        user_message: str,
        task_id: Optional[str] = None,
        deep_thinking: bool = False,
        web_search_enabled: bool = False,
        images: Optional[list[str]] = None,
    ) -> AsyncGenerator[dict, None]:
        """运行一次用户消息，yield 事件 dict。子类必须实现。"""
        ...

    def cancel(self):
        """取消当前运行。子类可选实现。"""
        pass

    def pause(self):
        """暂停。子类可选实现。"""
        pass

    def resume(self):
        """继续。子类可选实现。"""
        pass


# ---------------------------------------------------------------------------
# Builtin: 现有的 MainAgent ReAct 循环
# ---------------------------------------------------------------------------
class BuiltinAgentBackend(AgentBackend):
    """用 PomeloZ 内置的 ReAct 循环跑。"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._agent = None

    @property
    def task(self):
        return getattr(getattr(self, "_agent", None), "task", None)

    async def run(self, user_message, task_id=None, deep_thinking=False, web_search_enabled=False, images=None):
        from backend.agent.main_agent import MainAgent
        agent = MainAgent(
            harness_name=None,  # auto-detect by model name
            project_path=self.project_path,
            confirm_callback=self.confirm_callback,
            question_callback=self.question_callback,
        )
        self._agent = agent
        async for ev in agent.run(
            user_message,
            task_id=task_id,
            deep_thinking=deep_thinking,
            web_search_enabled=web_search_enabled,
            images=images,
        ):
            yield ev

    def cancel(self):
        agent = getattr(self, "_agent", None)
        if agent is not None and hasattr(agent, "cancel"):
            agent.cancel()

    def pause(self):
        agent = getattr(self, "_agent", None)
        if agent is not None and hasattr(agent, "pause"):
            agent.pause()

    def resume(self):
        agent = getattr(self, "_agent", None)
        if agent is not None and hasattr(agent, "resume"):
            agent.resume()


# ---------------------------------------------------------------------------
# CLI: spawn 外部 CLI 进程（claude / codex / openinterpreter）
# ---------------------------------------------------------------------------
class CliAgentBackend(AgentBackend):
    """
    Spawn 外部 CLI Agent，把它的 stdout 转发成流式事件。

    当前是最小实现：
    - 把 user_message 作为 stdin 传给 CLI
    - stdout 每一行作为 message_chunk 推给前端
    - 不解析 CLI 的工具调用（不同 CLI 格式不同，后续按具体 CLI 适配）
    - 危险操作确认：CLI 自己处理（claude/codex 在 TUI 里问用户），手机端无法介入
      → 如果需要手机审批，用 builtin backend
    """

    def __init__(self, *args, command: Optional[str] = None, **kwargs):
        super().__init__(*args, **kwargs)
        self.command = command or getattr(settings, "cli_command", "") or "claude"
        self._proc: Optional[asyncio.subprocess.Process] = None

    async def run(self, user_message, task_id=None, deep_thinking=False, web_search_enabled=False, images=None):
        import uuid

        task_id = task_id or str(uuid.uuid4())

        # 推 task_start，前端拿到 task_id
        yield {
            "type": "task_start",
            "task_id": task_id,
            "title": user_message[:50],
            "status": "running",
        }
        yield {"type": "task_update", "task_id": task_id, "progress": 5,
               "current_step": f"启动 CLI: {self.command}", "status": "running"}

        # 构造命令：把 user_message 作为参数
        # posix=False 避免 shlex 在 Windows 上把路径里的 \ 当转义符
        cmd = shlex.split(self.command, posix=False) + [user_message]

        cwd = str(self.project_path) if self.project_path and Path(self.project_path).exists() else None

        try:
            self._proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=cwd,
            )
        except FileNotFoundError:
            yield {"type": "error", "message": f"未找到 CLI: {self.command}。请先安装，或切回 builtin backend。"}
            yield {"type": "task_update", "task_id": task_id, "progress": 0,
                   "current_step": "CLI 未安装", "status": "failed"}
            return

        yield {"type": "task_update", "task_id": task_id, "progress": 20,
               "current_step": f"等待 {self.command} 输出...", "status": "running"}

        # 逐行读 stdout，转发成 message_chunk
        if self._proc.stdout:
            async for line in self._proc.stdout:
                text = line.decode("utf-8", errors="replace")
                if text.strip():
                    yield {"type": "message_chunk", "content": text}

        # 等进程结束
        exit_code = await self._proc.wait()
        stderr_text = ""
        if self._proc.stderr:
            stderr_text = (await self._proc.stderr.read()).decode("utf-8", errors="replace")

        if exit_code == 0:
            yield {"type": "task_update", "task_id": task_id, "progress": 100,
                   "current_step": "完成", "status": "completed"}
        else:
            err = stderr_text[:500] if stderr_text else f"退出码 {exit_code}"
            yield {"type": "error", "message": f"CLI 错误: {err}"}
            yield {"type": "task_update", "task_id": task_id, "progress": 100,
                   "current_step": "失败", "status": "failed"}

        self._proc = None

    def cancel(self):
        if self._proc and self._proc.returncode is None:
            try:
                self._proc.kill()
            except Exception:
                pass


# ---------------------------------------------------------------------------
# 工厂：根据配置创建 backend
# ---------------------------------------------------------------------------
def create_backend(
    project_path: Optional[Path] = None,
    confirm_callback: Optional[ConfirmCallback] = None,
    question_callback: Optional[QuestionCallback] = None,
) -> AgentBackend:
    """根据 settings.agent_backend 创建对应的 AgentBackend。"""
    backend_type = getattr(settings, "agent_backend", "builtin")

    if backend_type == "cli":
        return CliAgentBackend(
            project_path=project_path,
            confirm_callback=confirm_callback,
            question_callback=question_callback,
        )
    # 默认 builtin
    return BuiltinAgentBackend(
        project_path=project_path,
        confirm_callback=confirm_callback,
        question_callback=question_callback,
    )
