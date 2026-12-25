"""OpenAI 兼容 API 客户端 - 支持所有 OpenAI 兼容的 Provider，支持密钥池多容灾"""
import asyncio
import json
import time
import logging
from typing import AsyncGenerator, Optional, Callable

import httpx

from backend.llm.base import LLMClient

logger = logging.getLogger(__name__)


def mask_api_key(key: str) -> str:
    """给前端看的脱敏 Key：长 Key 保留前 4 位与后 4 位；中短 Key 只露尾巴，避免把半把 Key 暴露出去。"""
    k = (key or "").strip()
    if not k:
        return ""
    if len(k) <= 8:
        return "…" + k[-2:]
    if len(k) <= 16:
        return "…" + k[-4:]
    return f"{k[:4]}…{k[-4:]}"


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

        # 密钥池多容灾：api_keys 优先（清洗、去重、保序），没给就退回单个 api_key
        cleaned: list[str] = []
        for raw in list(api_keys or []):
            if isinstance(raw, str):
                k = raw.strip()
                if k and k not in cleaned:
                    cleaned.append(k)
        single = (api_key or "").strip() if isinstance(api_key, str) else ""
        if not cleaned:
            # 老配置只有单个 api_key / ollama 占位符
            cleaned = [single or api_key]
        self.api_keys = cleaned
        self.api_key = cleaned[0]
        self._current_key_idx = 0
        self._key_failures = {k: 0 for k in self.api_keys}
        self._key_cooldown_until = {k: 0.0 for k in self.api_keys}
        # 因 401/403 被打入长冷却的 Key（用于区分「Key 失效」与「限流冷却」）
        self._key_auth_dead: set[str] = set()
        self._max_failures = 3
        self._cooldown_sec = 60

        # 令牌桶限流：每个 Key 独立计时（多把 Key 时各自按 rpm 放行，分摊限流）
        self._min_interval = 60.0 / max(rpm, 1)
        self._last_request_time: dict[str, float] = {k: 0.0 for k in self.api_keys}
        self._rate_locks: dict[str, asyncio.Lock] = {k: asyncio.Lock() for k in self.api_keys}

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

    def _pick_key(self) -> Optional[str]:
        """选一个不在冷却里的 key（按当前指针轮询）；全部冷却时返回 None。

        以前全冷却时会挑「最早恢复」的那个立刻再打一次，明知会 429 还白耗一次请求；
        现在直接返回 None，由调用方抛错（带重试时间）交给上层决定等还是停。
        """
        now = time.time()
        for i in range(len(self.api_keys)):
            idx = (self._current_key_idx + i) % len(self.api_keys)
            k = self.api_keys[idx]
            if now >= self._key_cooldown_until.get(k, 0.0):
                self._current_key_idx = idx
                return k
        return None

    def _on_key_success(self, key: str):
        self._key_failures[key] = 0
        self._key_cooldown_until[key] = 0.0
        self._key_auth_dead.discard(key)
        # 成功后指针挪到下一把：多把健康 Key 轮换分摊限流（单 Key 时原地不动）
        if len(self.api_keys) > 1 and key in self.api_keys:
            self._current_key_idx = (self.api_keys.index(key) + 1) % len(self.api_keys)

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
            self._key_auth_dead.add(key)
            logger.warning(f"Key 鉴权失败，进入 1 小时冷却: {mask_api_key(key)}")
            return
        if status == 429:
            # 优先按服务端给的恢复时间冷却（Retry-After 或 "Try again after HH:MM:SS"）
            until = None
            if resume_at:
                try:
                    until = min(float(resume_at) + 3.0, now + 24 * 3600)
                except Exception:
                    until = None
            if until is None and retry_after:
                try:
                    until = now + min(float(retry_after) + 1.0, 24 * 3600)
                except Exception:
                    until = None
            if not (until and until > now):
                # 服务端没给恢复时间：也立刻短冷却，别拿刚被限流的 Key 连续撞墙（省请求）
                until = now + self._cooldown_sec
            self._key_cooldown_until[key] = until
            self._key_failures[key] = 0
            logger.warning(
                f"Key 被限流，冷却到 {time.strftime('%H:%M:%S', time.localtime(until))}: {mask_api_key(key)}"
            )
            return
        if self._key_failures[key] >= self._max_failures:
            self._key_cooldown_until[key] = now + self._cooldown_sec
            self._key_failures[key] = 0
            logger.warning(f"Key 进入冷却 {self._cooldown_sec}s: {mask_api_key(key)}")

    async def _acquire(self, key: Optional[str] = None):
        """令牌桶：按 Key 独立限速，保证同一把 Key 的请求间隔不小于 min_interval"""
        k = key if key in self._rate_locks else (key or self.api_keys[0])
        lock = self._rate_locks.setdefault(k, asyncio.Lock())
        async with lock:
            now = time.monotonic()
            last = self._last_request_time.get(k, 0.0)
            wait = self._min_interval - (now - last)
            if wait > 0:
                logger.debug(f"RPM 限流({mask_api_key(k)})：等待 {wait:.1f}s")
                await asyncio.sleep(wait)
            self._last_request_time[k] = time.monotonic()

    def key_pool_status(self, now: Optional[float] = None) -> list[dict]:
        """密钥池运行状态（给前端展示：脱敏 Key + 正常/冷却中/已失效）"""
        now = time.time() if now is None else now
        out: list[dict] = []
        for i, k in enumerate(self.api_keys):
            until = self._key_cooldown_until.get(k, 0.0) or 0.0
            state = "ok"
            remaining = 0
            if until > now:
                remaining = int(until - now)
                state = "auth_failed" if k in self._key_auth_dead else "cooling"
            out.append({
                "index": i,
                "masked": mask_api_key(k),
                "state": state,
                "cooldown_seconds": remaining,
                "cooldown_until": until if state != "ok" else 0,
            })
        return out

    def key_states_by_value(self) -> dict[str, dict]:
        return {k: st for k, st in zip(self.api_keys, self.key_pool_status())}

    def _all_cooling_error(self):
        """所有 Key 都在冷却时构造错误：全是 Key 失效 → 401（提示改 Key）；否则 429（带最早恢复时间）。"""
        from backend.llm.errors import LLMHTTPError
        now = time.time()
        pending = [(k, self._key_cooldown_until.get(k, 0.0)) for k in self.api_keys
                   if (self._key_cooldown_until.get(k, 0.0) or 0.0) > now]
        n = len(self.api_keys)
        if pending and all(k in self._key_auth_dead for k, _ in pending):
            return LLMHTTPError(
                f"所有 API Key 均鉴权失败（共 {n} 个），请检查 Base URL 是否正确，或在设置页「密钥池」里替换、删除失效 Key",
                status_code=401,
                provider=self._provider_name,
                model=self._model_name,
                auth_error=True,
            )
        earliest = min((u for _, u in pending), default=now + self._cooldown_sec)
        remaining = max(1.0, earliest - now)
        return LLMHTTPError(
            f"LLM HTTP 429 from {self._model_name}: 密钥池里 {n} 个 Key 均在限流冷却中，最早约 {int(remaining)} 秒后恢复",
            status_code=429,
            retry_after=remaining,
            resume_at=earliest,
            provider=self._provider_name,
            model=self._model_name,
        )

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

        last_err = None
        for attempt in range(len(self.api_keys)):
            key = self._pick_key()
            if key is None:
                # 所有 Key 都在冷却：不再空打请求，直接抛出带恢复时间的错误
                if last_err is not None:
                    raise last_err
                raise self._all_cooling_error()
            await self._acquire(key)
            yielded = False
            try:
                async with self._client.stream("POST", url, headers=self._get_headers(key), json=payload) as resp:
                    if resp.status_code >= 400:
                        await self._raise_http_with_body(resp)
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
                                    yielded = True
                                    yield content
                        except json.JSONDecodeError:
                            continue
                    self._on_key_success(key)
                    return
            except Exception as e:
                last_err = e
                self._on_key_failure(key, e)
                self._current_key_idx = (self._current_key_idx + 1) % len(self.api_keys)
                if yielded:
                    # 已经吐出一部分内容：换 Key 重来会把前半段重复输出，直接抛给上层按「部分结果」处理
                    raise
                continue
        if last_err is None or all(k in self._key_auth_dead for k in self.api_keys):
            raise self._all_cooling_error()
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

        last_err = None
        for attempt in range(len(self.api_keys)):
            key = self._pick_key()
            if key is None:
                if last_err is not None:
                    raise last_err
                raise self._all_cooling_error()
            await self._acquire(key)
            try:
                resp = await self._client.post(url, headers=self._get_headers(key), json=payload)
                if resp.status_code >= 400:
                    await self._raise_http_with_body(resp)
                data = resp.json()
                self._on_key_success(key)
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
        if last_err is None or all(k in self._key_auth_dead for k in self.api_keys):
            raise self._all_cooling_error()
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

        last_err = None
        for attempt in range(len(self.api_keys)):
            key = self._pick_key()
            if key is None:
                if last_err is not None:
                    raise last_err
                raise self._all_cooling_error()
            await self._acquire(key)
            full_content = ""
            tool_calls_map = {}
            usage = {}
            finish_reason = ""
            saw_done = False
            emitted_any = False
            try:
                async with self._client.stream("POST", url, headers=self._get_headers(key), json=payload) as resp:
                    if resp.status_code >= 400:
                        await self._raise_http_with_body(resp)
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
                            emitted_any = True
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
                    self._on_key_success(key)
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
                if emitted_any:
                    # 已经边流边吐给用户的内容，换 Key 重来会重复一遍；抛给上层按「部分结果」收尾
                    raise
                continue
        if last_err is None or all(k in self._key_auth_dead for k in self.api_keys):
            raise self._all_cooling_error()
        raise last_err

    async def aclose(self):
        await self._client.aclose()
