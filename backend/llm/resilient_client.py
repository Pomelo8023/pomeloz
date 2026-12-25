"""Resilient chat client with retry and continuation."""
import asyncio
import logging
from typing import AsyncGenerator, Optional, Callable
from backend.llm.openai_compat import OpenAICompatClient

logger = logging.getLogger(__name__)


class ResilientChatClient:
    def __init__(self, primary, fallbacks=None, max_retries=3):
        self.primary = primary
        self.fallbacks = fallbacks or []
        self.max_retries = max_retries
        self._current_client = primary
        self.on_retry = None

    @staticmethod
    def _client_attr(client, attr: str) -> str:
        val = getattr(client, attr, "")
        if callable(val):
            try:
                val = val()
            except Exception:
                val = ""
        return str(val or "")

    def active_provider_name(self) -> str:
        return self._client_attr(self._current_client, "provider_name")

    def active_model_name(self) -> str:
        return self._client_attr(self._current_client, "model_name")

    @property
    def fallback_used(self) -> bool:
        return self._current_client is not self.primary and self._current_client is not None

    def _build_continue_messages(self, original_messages, partial_text):
        continue_msg = {"role": "user", "content": "[CONTINUATION] Continue. Do not repeat."}
        messages = original_messages.copy()
        if partial_text:
            messages.append({"role": "assistant", "content": partial_text})
        messages.append(continue_msg)
        return messages

    async def chat_stream(self, messages, tools=None, temperature=0.7, max_tokens=None, thinking_mode=None):
        accumulated = ""
        current_messages = messages
        client = self._current_client
        no_content_timeout = 60
        max_continuations = 3
        continuation_count = 0

        for attempt in range(self.max_retries):
            try:
                stream_gen = client.chat_stream(current_messages, tools, temperature, max_tokens, thinking_mode)
                while True:
                    try:
                        chunk = await asyncio.wait_for(stream_gen.__anext__(), timeout=no_content_timeout)
                        accumulated += chunk
                        yield chunk
                    except asyncio.TimeoutError:
                        if continuation_count < max_continuations and accumulated.strip():
                            logger.info(f"Timeout, continuing ({continuation_count+1})")
                            continuation_count += 1
                            try: await stream_gen.aclose()
                            except: pass
                            current_messages = self._build_continue_messages(messages, accumulated)
                            break
                        else:
                            logger.warning("Max continuations")
                            return
                if continuation_count > 0 and attempt < self.max_retries - 1:
                    continue
            except Exception as e:
                err_str = str(e)
                logger.warning(f"Failed ({attempt+1}/{self.max_retries}): {err_str[:100]}")
                if attempt < self.max_retries - 1:
                    wait = self._parse_backoff(e, attempt)
                    await asyncio.sleep(wait)
                    if accumulated.strip():
                        current_messages = self._build_continue_messages(messages, accumulated)
                    if attempt >= 1 and self.fallbacks:
                        client = self.fallbacks[min(attempt - 1, len(self.fallbacks) - 1)]
                        self._current_client = client
                else:
                    if accumulated.strip():
                        return
                    raise

    def _parse_backoff(self, e, attempt: int) -> float:
        """429 读 Retry-After，其他指数退避"""
        err_str = str(e)
        if "429" in err_str or "rate limit" in err_str.lower():
            # 优先读 Retry-After
            retry_after = None
            resp = getattr(e, "response", None)
            if resp is not None:
                try:
                    ra = resp.headers.get("Retry-After") or resp.headers.get("retry-after")
                    if ra:
                        retry_after = float(ra)
                except Exception:
                    pass
            if retry_after:
                wait = retry_after
            else:
                wait = min(2 ** (attempt + 1), 15)
            import random
            wait += random.uniform(0, 1)
            logger.info(f"429限流，等待 {wait:.1f}s 后重试")
            return wait
        return min(2 ** attempt, 30)

    async def chat_with_tools_stream(self, messages, tools, temperature=0.7, thinking_mode=None,
                                      on_token=None, on_reasoning=None):
        """Streaming chat with tool calling support, with retry."""
        client = self._current_client
        for attempt in range(self.max_retries):
            try:
                resp = await client.chat_with_tools_stream(
                    messages, tools, temperature=temperature,
                    thinking_mode=thinking_mode,
                    on_token=on_token, on_reasoning=on_reasoning
                )
                return resp
            except Exception as e:
                err_str = str(e)
                logger.warning(f"chat_with_tools_stream failed ({attempt+1}/{self.max_retries}): {err_str[:200]}")
                # Log response body if available
                if hasattr(e, 'response') and e.response is not None:
                    try:
                        body = e.response.text[:500]
                        logger.warning(f"API response body: {body}")
                    except:
                        pass
                if attempt < self.max_retries - 1:
                    wait = self._parse_backoff(e, attempt)
                    await asyncio.sleep(wait)
                    if attempt >= 1 and self.fallbacks:
                        client = self.fallbacks[min(attempt - 1, len(self.fallbacks) - 1)]
                        self._current_client = client
                else:
                    raise

    async def chat_with_tools(self, messages, tools, **kwargs):
        return await self._current_client.chat_with_tools(messages, tools, **kwargs)

    async def chat(self, messages, **kwargs):
        return await self._current_client.chat(messages, **kwargs)
