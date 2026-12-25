"""Resilient chat client: 主备模型切换 + 冷却管理。

重试策略统一收口到调用方（MainAgent）做单层控制：
- 429 限流：带恢复时间（Retry-After / "Try again after HH:MM:SS"）原样抛出，由调用方决定等或停；
- 401/403：把该 provider 打入长冷却，立即切到下一个健康 provider，不重试；
- 其它网络抖动/超时：原样抛出，由调用方做有限次短退避。

本类只负责两件事：按冷却时间挑选 provider、一次主备切换（不再内部叠加重试）。
"""
import asyncio
import logging
import time
from typing import AsyncGenerator, Optional, Callable

from backend.llm.errors import classify_llm_error

logger = logging.getLogger(__name__)

_COOLDOWN_DEFAULT = 60.0     # 普通失败（网络抖动/超时）：该 provider 暂歇 60s，优先用备用的
_COOLDOWN_AUTH = 3600.0      # Key 无效/无权限：1 小时内不再用这个 provider
_COOLDOWN_MAX = 24 * 3600.0


class ResilientChatClient:
    def __init__(self, primary, fallbacks=None, max_retries: int = 3):
        self.primary = primary
        self.fallbacks = fallbacks or []
        self.max_retries = max_retries  # 仅为兼容旧签名保留；重试由调用方统一控制
        self._current_client = primary
        self._cool_until: dict[int, float] = {}
        self.on_retry = None

    # ------------------------------------------------------------------ 元信息
    @staticmethod
    def _client_attr(client, attr: str) -> str:
        val = getattr(client, attr, "")
        if callable(val):
            try:
                val = val()
            except Exception:
                val = ""
        return str(val or "")

    def _provider_label(self, client) -> str:
        return self._client_attr(client, "provider_name") or type(client).__name__

    def active_provider_name(self) -> str:
        return self._client_attr(self._current_client, "provider_name")

    def active_model_name(self) -> str:
        return self._client_attr(self._current_client, "model_name")

    @property
    def fallback_used(self) -> bool:
        return self._current_client is not self.primary and self._current_client is not None

    # -------------------------------------------------------------- 冷却与挑选
    def _providers(self) -> list:
        return [c for c in [self.primary, *self.fallbacks] if c is not None]

    def _cooling(self, client, now: Optional[float] = None) -> bool:
        return (self._cool_until.get(id(client), 0.0) or 0.0) > (now if now is not None else time.time())

    def _mark_cooldown(self, client, err: Optional[BaseException]) -> None:
        info = classify_llm_error(err) if err is not None else {}
        now = time.time()
        if info.get("resume_at"):
            until = min(float(info["resume_at"]) + 3.0, now + _COOLDOWN_MAX)
        elif info.get("auth"):
            until = now + _COOLDOWN_AUTH
        elif not info.get("rate_limit") and info.get("retry_after"):
            until = now + min(float(info["retry_after"]) + 1.0, _COOLDOWN_MAX)
        elif info.get("rate_limit"):
            until = now + min(float(info.get("retry_after") or _COOLDOWN_DEFAULT) + 1.0, _COOLDOWN_MAX)
        else:
            until = now + _COOLDOWN_DEFAULT
        self._cool_until[id(client)] = max(self._cool_until.get(id(client), 0.0), until)

    def _plan(self) -> list:
        """本次调用按顺序尝试哪些 provider：不在冷却里的（主在前）；全在冷却则只试主。"""
        candidates = self._providers()
        if not candidates:
            return []
        now = time.time()
        ready = [c for c in candidates if not self._cooling(c, now)]
        return ready if ready else [self.primary]

    @staticmethod
    def _should_failover(info: dict) -> bool:
        """限流/鉴权失败是「这个 provider 不行」，换一个；网络抖动是「这次请求不行」，交给调用方退避。"""
        return bool(info.get("rate_limit") or info.get("auth"))

    def _build_continue_messages(self, original_messages, partial_text):
        continue_msg = {"role": "user", "content": "[CONTINUATION] Continue. Do not repeat."}
        messages = original_messages.copy()
        if partial_text:
            messages.append({"role": "assistant", "content": partial_text})
        messages.append(continue_msg)
        return messages

    # ---------------------------------------------------------------- 通用执行
    async def _run(self, call):
        plan = self._plan()
        primary_err: Optional[BaseException] = None
        last_err: Optional[BaseException] = None
        for i, client in enumerate(plan):
            self._current_client = client
            try:
                result = await call(client)
                self._cool_until.pop(id(client), 0)
                return result
            except Exception as e:
                last_err = e
                info = classify_llm_error(e)
                if i == 0:
                    primary_err = e
                self._mark_cooldown(client, e)
                if self._should_failover(info) and i < len(plan) - 1:
                    logger.warning(
                        "模型 %s 调用失败（%s），切换备用模型 %s",
                        self._provider_label(client), str(e)[:120], self._provider_label(plan[i + 1]),
                    )
                    continue
                if self._should_failover(info):
                    # 最后一个 provider 也失败了：跳出循环，由下面决定抛哪个错误
                    break
                raise
        if primary_err is not None and classify_llm_error(primary_err).get("rate_limit"):
            raise primary_err
        if last_err is not None:
            raise last_err
        raise RuntimeError("LLM 调用失败：没有可用的模型")

    # ------------------------------------------------------------------ 对外接口
    async def chat_stream(self, messages, tools=None, temperature=0.7, max_tokens=None,
                          thinking_mode=None) -> AsyncGenerator[str, None]:
        """流式纯文本：单层主备切换 + 长时间无输出时的续写。"""
        plan = self._plan()
        primary_err: Optional[BaseException] = None
        last_err: Optional[BaseException] = None
        for i, client in enumerate(plan):
            self._current_client = client
            accumulated = ""
            emitted = False
            try:
                current_messages = messages
                continuation_count = 0
                max_continuations = 3
                no_content_timeout = 60
                while True:
                    stream_gen = client.chat_stream(
                        current_messages, tools, temperature, max_tokens, thinking_mode
                    )
                    need_continue = False
                    while True:
                        try:
                            chunk = await asyncio.wait_for(stream_gen.__anext__(), timeout=no_content_timeout)
                        except StopAsyncIteration:
                            break
                        except asyncio.TimeoutError:
                            try:
                                await stream_gen.aclose()
                            except Exception:
                                pass
                            if continuation_count < max_continuations and accumulated.strip():
                                continuation_count += 1
                                logger.info(f"Timeout, continuing ({continuation_count})")
                                current_messages = self._build_continue_messages(messages, accumulated)
                                need_continue = True
                                break
                            logger.warning("Max continuations")
                            break
                        accumulated += chunk
                        emitted = True
                        yield chunk
                    if not need_continue:
                        break
                self._cool_until.pop(id(client), 0)
                return
            except Exception as e:
                last_err = e
                info = classify_llm_error(e)
                if i == 0:
                    primary_err = e
                self._mark_cooldown(client, e)
                if accumulated.strip():
                    # 已经吐出一部分内容：不换模型重来，直接把已输出内容当作结果
                    self._current_client = client
                    return
                if self._should_failover(info) and i < len(plan) - 1 and not emitted:
                    logger.warning(
                        "模型 %s 调用失败（%s），切换备用模型 %s",
                        self._provider_label(client), str(e)[:120], self._provider_label(plan[i + 1]),
                    )
                    continue
                if self._should_failover(info) and not emitted:
                    break
                raise
        if primary_err is not None and classify_llm_error(primary_err).get("rate_limit"):
            raise primary_err
        if last_err is not None:
            raise last_err
        raise RuntimeError("LLM 调用失败：没有可用的模型")

    async def chat_with_tools_stream(self, messages, tools, temperature=0.7, thinking_mode=None,
                                     on_token: Optional[Callable[[str], None]] = None,
                                     on_reasoning: Optional[Callable[[str], None]] = None):
        """流式工具调用：主备切换一次，不做内部重试放大。"""
        plan = self._plan()
        primary_err: Optional[BaseException] = None
        last_err: Optional[BaseException] = None
        for i, client in enumerate(plan):
            self._current_client = client
            emitted = {"flag": False}

            def _wrapped_token(chunk, _client=client):
                emitted["flag"] = True
                if on_token:
                    on_token(chunk)

            try:
                resp = await client.chat_with_tools_stream(
                    messages, tools, temperature=temperature,
                    thinking_mode=thinking_mode,
                    on_token=_wrapped_token if on_token else None, on_reasoning=on_reasoning,
                )
                self._cool_until.pop(id(client), 0)
                return resp
            except Exception as e:
                last_err = e
                info = classify_llm_error(e)
                if i == 0:
                    primary_err = e
                self._mark_cooldown(client, e)
                if (self._should_failover(info) and i < len(plan) - 1
                        and not emitted["flag"]):
                    logger.warning(
                        "模型 %s 调用失败（%s），切换备用模型 %s",
                        self._provider_label(client), str(e)[:120], self._provider_label(plan[i + 1]),
                    )
                    continue
                if self._should_failover(info) and not emitted["flag"]:
                    break
                raise
        if primary_err is not None and classify_llm_error(primary_err).get("rate_limit"):
            raise primary_err
        if last_err is not None:
            raise last_err
        raise RuntimeError("LLM 调用失败：没有可用的模型")

    async def chat_with_tools(self, messages, tools, **kwargs):
        return await self._run(lambda client: client.chat_with_tools(messages, tools, **kwargs))

    async def chat(self, messages, **kwargs):
        return await self._run(lambda client: client.chat(messages, **kwargs))