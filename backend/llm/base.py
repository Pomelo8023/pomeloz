"""LLM 客户端基础协议"""
from abc import ABC, abstractmethod
from typing import AsyncGenerator, Optional


class LLMClient(ABC):
    """LLM 客户端协议 - 所有 Provider 都实现这个接口"""

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Provider 名称"""
        ...

    @property
    @abstractmethod
    def model_name(self) -> str:
        """模型名称"""
        ...

    @property
    @abstractmethod
    def supports_tools(self) -> bool:
        """是否支持工具调用"""
        ...

    @property
    @abstractmethod
    def supports_vision(self) -> bool:
        """是否支持视觉"""
        ...

    @abstractmethod
    async def chat_stream(
        self,
        messages: list[dict],
        tools: Optional[list[dict]] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
    ) -> AsyncGenerator[str, None]:
        """流式聊天 - 产出文本 chunk"""
        ...

    @abstractmethod
    async def chat(
        self,
        messages: list[dict],
        tools: Optional[list[dict]] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
    ) -> str:
        """非流式聊天 - 返回完整文本"""
        ...

    @abstractmethod
    async def chat_with_tools(
        self,
        messages: list[dict],
        tools: list[dict],
        temperature: float = 0.7,
    ) -> dict:
        """带工具调用的聊天 - 返回可能包含 tool_calls 的响应"""
        ...
