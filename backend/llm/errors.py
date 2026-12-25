"""LLM 调用错误：统一的 HTTP 错误类型 + 限流恢复时间解析。

把「限流」从字符串里救出来：原实现只在 str(e) 里匹配关键词，
拿不到服务端给的恢复时间（Retry-After / "Try again after HH:MM:SS"），
调用方只能瞎等、反复重试，把请求数放大好几倍。
"""
from __future__ import annotations

import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

_TRY_AFTER_RE = re.compile(r"try again (?:after|at)\s+(\d{1,2}):(\d{2})(?::(\d{2}))?", re.I)
_TRY_IN_RE = re.compile(r"(?:try again|retry) in\s+(\d+(?:\.\d+)?)\s*(?:s|sec|secs|second|seconds)\b", re.I)

_RATE_LIMIT_KEYS = (
    "429", "rate limit", "rate_limit", "ratelimit", "too many requests",
    "请求太频繁", "限流", "quota", "额度",
)
_AUTH_KEYS = (
    "401", "403", "unauthorized", "forbidden", "invalid api key", "invalid_api_key",
)


class LLMHTTPError(RuntimeError):
    """带结构化字段的 LLM HTTP 错误（兼容旧的 RuntimeError 行为）。"""

    def __init__(
        self,
        message: str,
        *,
        status_code: Optional[int] = None,
        retry_after: Optional[float] = None,
        resume_at: Optional[float] = None,
        provider: str = "",
        model: str = "",
        auth_error: bool = False,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after
        self.resume_at = resume_at
        self.provider = provider
        self.model = model
        self.auth_error = auth_error


def parse_resume_time(text: str, now: Optional[float] = None) -> Optional[float]:
    """从报错文本里解析恢复时间，返回 epoch 秒。

    支持：
    - ``Try again after 09:36:34 UTC`` / ``try again at 09:36``（按 UTC 处理；
      若解析出的时刻已早于现在，则认为指的是明天）
    - ``retry in 30 seconds`` 这类相对时间
    """
    text = text or ""
    now = time.time() if now is None else now
    m = _TRY_AFTER_RE.search(text)
    if m:
        hh, mm = int(m.group(1)), int(m.group(2))
        ss = int(m.group(3) or 0)
        if 0 <= hh <= 23 and 0 <= mm <= 59 and 0 <= ss <= 59:
            now_utc = datetime.fromtimestamp(now, tz=timezone.utc)
            target = now_utc.replace(hour=hh, minute=mm, second=ss, microsecond=0)
            if target.timestamp() <= now + 1:
                target = target + timedelta(days=1)
            return target.timestamp()
    m2 = _TRY_IN_RE.search(text)
    if m2:
        try:
            secs = float(m2.group(1))
        except Exception:
            secs = 0.0
        if secs > 0:
            return now + secs
    return None


def classify_llm_error(err: Any, now: Optional[float] = None) -> dict:
    """把一个 LLM 异常归类成统一结构（兼容只有字符串的老式 RuntimeError）。"""
    now = time.time() if now is None else now
    text = str(err or "")
    low = text.lower()
    status = getattr(err, "status_code", None)
    retry_after = getattr(err, "retry_after", None)
    resume_at = getattr(err, "resume_at", None)
    auth_error = bool(getattr(err, "auth_error", False))

    if status is None:
        m = re.search(r"llm http (\d{3})", low)
        if m:
            try:
                status = int(m.group(1))
            except Exception:
                status = None
    if resume_at is None:
        resume_at = parse_resume_time(text, now)
    if retry_after is None and resume_at is not None:
        retry_after = max(0.0, float(resume_at) - now)

    is_auth = auth_error or status in (401, 403) or any(k in low for k in _AUTH_KEYS)
    is_rate = status == 429 or any(k in low for k in _RATE_LIMIT_KEYS)
    # 鉴权失败优先：401 的报错里也可能带 "api key" 字样
    if is_auth and status != 429:
        is_rate = False
    return {
        "rate_limit": bool(is_rate),
        "auth": bool(is_auth),
        "status": status,
        "retry_after": retry_after,
        "resume_at": resume_at,
        "provider": getattr(err, "provider", "") or "",
        "model": getattr(err, "model", "") or "",
    }


def format_resume_time(ts: Optional[float]) -> str:
    """把 epoch 秒格式成本地时间 HH:MM（用于提示用户何时恢复）。"""
    if not ts:
        return ""
    try:
        dt = datetime.fromtimestamp(float(ts))
        return dt.strftime("%H:%M")
    except Exception:
        return ""