"""OpenAI 兼容 API 客户端 - 支持所有 OpenAI 兼容的 Provider，支持密钥池多容灾"""
import asyncio
import json
import time
import logging
from typing import AsyncGenerator, Optional, Callable

import httpx

from backend.llm.base import LLMClient

logger = logging.getLogger(__name__)


class OpenAICompatClient(LLMClient):
    """OpenAI 兼容 API 客户端 - 支持密钥池多容灾"""

    def __init__(
        self,
        provider_name: str,
        base_url: str,
        model: str,
        api_key: str,
        api_keys: Optional[list] = None,
        max_tokens: int = 8192,
        supports_tools: bool = True,
        supports_vision: bool = False,
        thinking_mode: bool = False,
        rpm: int = 60,
        **kwargs,
    ):
        self._provider_name = provider_name
        self.base_url = base_url.rstrip("/")
        self._model_name = model
        self.api_key = api_key
        self.max_tokens = max_tokens
        self._supports_tools = supports_tools
        self._supports_vision = supports_vision
        self.thinking_mode = thinking_mode
        self.extra = kwargs
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=10.0))

        # 密钥池多容灾
        self.api_keys = api_keys if api_keys else [api_key]
        self._current_key_idx = 0
        self._key_failures = {k: 0 for k in self.api_keys}
        self._key_cooldown_until = {k: 0.0 for k in self.api_keys}
        self._max_failures = 3
        self._cooldown_sec = 60

        # 令牌桶限流
        self._min_interval = 60.0 / max(rpm, 1)
        self._last_request_time = 0.0
        self._rate_lock = asyncio.Lock()

    @property
    def provider_name(self) -> str:
        return self._provider_name

    @property
    def model_name(self) -> str:
        return self._model_name

    @property
    def supports_tools(self) -> bool:
        return self._supports_tools

    @property
    def supports_vision(self) -> bool:
        return self._supports_vision

    def _get_headers(self, key: str) -> dict:
        return {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        }

    def _pick_key(self) -> str:
        """选一个可用的 key，跳过冷却中的"""
        now = time.time()
        for i in range(len(self.api_keys)):
            idx = (self._current_key_idx + i) % len(self.api_keys)
            k = self.api_keys[idx]
            if now >= self._key_cooldown_until[k]:
                self._current_key_idx = idx
                return k
        # 都在冷却：挑最早恢复的那个（而不是固定第一个，避免死磕刚被限流的 key）
        k = min(self.api_keys, key=lambda x: self._key_cooldown_until.get(x, 0.0))
        self._current_key_idx = self.api_keys.index(k)
        return k

    def _on_key_success(self, key: str):
        self._key_failures[key] = 0
        self._key_cooldown_until[key] = 0.0

    def _on_key_failure(self, key: str, err: Optional[BaseException] = None):
        self._key_failures[key] = self._key_failures.get(key, 0) + 1
        now = time.time()
        status = getattr(err, "status_code", None)
        resume_at = getattr(err, "resume_at", None)
        retry_after = getattr(err, "retry_after", None)
        auth_failed = bool(getattr(err, "auth_error", False)) or status in (401, 403)
        if auth_failed:
            # Key 无效：直接长冷却，不要拿坏 Key 反复试错
            self._key_cooldown_until[key] = now + 3600
            self._key_failures[key] = 0
            logger.warning(f"Key 鉴权失败，进入 1 小时冷却: ...{key[-6:]}")
            return
        if status == 429:
            # 优先按服务端给的恢复时间冷却（Retry-After 或 "Try again after HH:MM:SS"）
            until = None
            if resume_at:
                until = min(float(resume_at) + 3.0, now + 24 * 3600)
            elif retry_after:
                try:
                    until = now + min(float(retry_after) + 1.0, 24 * 3600)
                except Exception:
                    until = None
            if until and until > now:
                self._key_cooldown_until[key] = until
                self._key_failures[key] = 0
                logger.warning(
                    f"Key 被限流，冷却到 {time.strftime('%H:%M:%S', time.localtime(until))}: ...{key[-6:]}"
                )
                return
        if self._key_failures[key] >= self._max_failures:
            self._key_cooldown_until[key] = now + self._cooldown_sec
            self._key_failures[key] = 0
            logger.warning(f"Key 进入冷却 {self._cooldown_sec}s: ...{key[-6:]}")

    async def _acquire(self):
        """令牌桶：保证请求间隔不小于 min_interval"""
        async with self._rate_lock:
            now = time.monotonic()
            wait = self._min_interval - (now - self._last_request_time)
            if wait > 0:
                logger.debug(f"RPM 限流：等待 {wait:.1f}s")
                await asyncio.sleep(wait)
            self._last_request_time = time.monotonic()

    def _effective_max_tokens(self, max_tokens: Optional[int]) -> int:
        mt = int(max_tokens or self.max_tokens or 8192)
        if (self._provider_name or '').lower() == 'agnes' or 'agnes' in (self._model_name or '').lower():
            mt = max(mt, 32768)
        return mt

    async def _raise_http_with_body(self, resp) -> None:
        try:
            await resp.aread()
        except Exception:
            pass
        full_body = ''
        try:
            full_body = resp.text or ''
        except Exception:
            try:
                full_body = (resp.content or b'').decode('utf-8', 'replace')
            except Exception:
                pass
        body = full_body[:600]
        status = int(getattr(resp, 'status_code', 0) or 0)
        retry_after = None
        resume_at = None
        headers = getattr(resp, 'headers', None) or {}
        try:
            ra = headers.get('retry-after') or headers.get('Retry-After')
        except Exception:
            ra = None
        if ra:
            try:
                retry_after = max(0.0, float(ra))
            except Exception:
                try:
                    from email.utils import parsedate_to_datetime
                    retry_after = max(0.0, parsedate_to_datetime(ra).timestamp() - time.time())
                except Exception:
                    retry_after = None
        if status == 429 or 'try again after' in full_body.lower():
            from backend.llm.errors import parse_resume_time
            resume_at = parse_resume_time(full_body)
            if retry_after is None and resume_at is not None:
                retry_after = max(0.0, resume_at - time.time())
        from backend.llm.errors import LLMHTTPError
        raise LLMHTTPError(
            f'LLM HTTP {status} from {self._model_name}: {body}',
            status_code=status,
            retry_after=retry_after,
            resume_at=resume_at,
            provider=self._provider_name,
            model=self._model_name,
            auth_error=status in (401, 403),
        )

    def _build_payload(
        self,
        messages: list[dict],
        tools: Optional[list[dict]] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        stream: bool = False,
        thinking_mode: Optional[bool] = None,
    ) -> dict:
        payload = {
            "model": self._model_name,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": self._effective_max_tokens(max_tokens),
            "stream": stream,
        }
        if tools and self._supports_tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        # 思考模式：优先使用传入的参数，否则使用默认值
        use_thinking = thinking_mode if thinking_mode is not None else self.thinking_mode
        if use_thinking and self._provider_name == "agnes":
            payload["chat_template_kwargs"] = {"enable_thinking": True}

        return payload

    async def chat_stream(
        self,
        messages: list[dict],
        tools: Optional[list[dict]] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        thinking_mode: Optional[bool] = None,
    ) -> AsyncGenerator[str, None]:
        payload = self._build_payload(messages, tools, temperature, max_tokens, stream=True, thinking_mode=thinking_mode)
        url = f"{self.base_url}/chat/completions"

        await self._acquire()
        last_err = None
        for attempt in range(len(self.api_keys)):
            key = self._pick_key()
            try:
                async with self._client.stream("POST", url, headers=self._get_headers(key), json=payload) as resp:
                    if resp.status_code >= 400:
                        await self._raise_http_with_body(resp)
                    self._on_key_success(key)
                    async for line in resp.aiter_lines():
                        if not line or not line.startswith("data: "):
                            continue
                        data = line[6:]
                        if data == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data)
                            if chunk.get("choices"):
                                delta = chunk["choices"][0].get("delta", {})
                                content = delta.get("content")
                                if content:
                                    yield content
                        except json.JSONDecodeError:
                            continue
                    return
            except Exception as e:
                last_err = e
                self._on_key_failure(key, e)
                self._current_key_idx = (self._current_key_idx + 1) % len(self.api_keys)
                continue
        raise last_err

    async def chat(
        self,
        messages: list[dict],
        tools: Optional[list[dict]] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
    ) -> str:
        full_text = ""
        async for chunk in self.chat_stream(messages, tools, temperature, max_tokens):
            full_text += chunk
        return full_text

    async def chat_with_tools(
        self,
        messages: list[dict],
        tools: list[dict],
        temperature: float = 0.7,
        thinking_mode: Optional[bool] = None,
    ) -> dict:
        payload = self._build_payload(messages, tools, temperature, stream=False, thinking_mode=thinking_mode)
        url = f"{self.base_url}/chat/completions"

        await self._acquire()
        last_err = None
        for attempt in range(len(self.api_keys)):
            key = self._pick_key()
            try:
                resp = await self._client.post(url, headers=self._get_headers(key), json=payload)
                if resp.status_code >= 400:
                    await self._raise_http_with_body(resp)
                self._on_key_success(key)
                data = resp.json()
                if data.get("choices"):
                    choice = data["choices"][0]
                    message = choice.get("message", {})
                    return {
                        "content": message.get("content") or "",
                        "tool_calls": message.get("tool_calls", []),
                        "finish_reason": choice.get("finish_reason", ""),
                        "usage": data.get("usage") or {},
                    }
                return {"content": "", "tool_calls": [], "finish_reason": "error", "usage": {}}
            except Exception as e:
                last_err = e
                self._on_key_failure(key, e)
                self._current_key_idx = (self._current_key_idx + 1) % len(self.api_keys)
                continue
        raise last_err

    async def chat_with_tools_stream(
        self,
        messages: list[dict],
        tools: list[dict],
        temperature: float = 0.7,
        thinking_mode: Optional[bool] = None,
        on_token: Optional[Callable[[str], None]] = None,
        on_reasoning: Optional[Callable[[str], None]] = None,
    ) -> dict:
        """流式版 chat_with_tools：边收边调 on_token(content)，返回完整结果。"""
        payload = self._build_payload(messages, tools, temperature, stream=True, thinking_mode=thinking_mode)
        url = f"{self.base_url}/chat/completions"

        await self._acquire()
        last_err = None
        for attempt in range(len(self.api_keys)):
            key = self._pick_key()
            full_content = ""
            tool_calls_map = {}
            usage = {}
            finish_reason = ""
            saw_done = False
            try:
                async with self._client.stream("POST", url, headers=self._get_headers(key), json=payload) as resp:
                    if resp.status_code >= 400:
                        await self._raise_http_with_body(resp)
                    self._on_key_success(key)
                    async for line in resp.aiter_lines():
                        if not line or not line.startswith("data:"):
                            continue
                        data = line[5:].lstrip()
                        if data == "[DONE]":
                            saw_done = True
                            break
                        try:
                            chunk = json.loads(data)
                        except json.JSONDecodeError:
                            continue
                        if chunk.get("usage"):
                            usage = chunk.get("usage") or {}
                        if not chunk.get("choices"):
                            continue
                        ch0 = chunk["choices"][0]
                        if ch0.get("finish_reason"):
                            finish_reason = ch0.get("finish_reason") or finish_reason
                        delta = ch0.get("delta", {})
                        reasoning = delta.get("reasoning_content") or delta.get("reasoning")
                        if reasoning and on_reasoning:
                            on_reasoning(reasoning)
                        elif not reasoning and not delta.get("content") and not delta.get("tool_calls"):
                            import logging
                            logging.getLogger("backend").debug(f"Delta keys: {list(delta.keys())}")
                        content = delta.get("content")
                        if content:
                            full_content += content
                            if on_token:
                                on_token(content)
                        tc = delta.get("tool_calls")
                        if tc:
                            for part in tc:
                                idx = part.get("index", 0)
                                if idx not in tool_calls_map:
                                    tool_calls_map[idx] = {"id": part.get("id", ""), "type": "function",
                                                            "function": {"name": "", "arguments": ""}}
                                if part.get("id"):
                                    tool_calls_map[idx]["id"] = part["id"]
                                fn = part.get("function", {})
                                if fn.get("name"):
                                    tool_calls_map[idx]["function"]["name"] += fn["name"]
                                if fn.get("arguments"):
                                    tool_calls_map[idx]["function"]["arguments"] += fn["arguments"]

                    calls = [tool_calls_map[k] for k in sorted(tool_calls_map)]
                    for c in calls:
                        if not c.get("id"):
                            c["id"] = f"call_{id(c)}"
                    return {
                        "content": full_content if full_content else None,
                        "tool_calls": calls,
                        "finish_reason": finish_reason or ("stop" if saw_done else "incomplete"),
                        "usage": usage,
                    }
            except Exception as e:
                last_err = e
                self._on_key_failure(key, e)
                self._current_key_idx = (self._current_key_idx + 1) % len(self.api_keys)
                continue
        raise last_err

    async def aclose(self):
        await self._client.aclose()
