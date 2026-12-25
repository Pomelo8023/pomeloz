"""P0 回归：重试收口为单层 + 429 解析恢复时间 + Key 失效快速失败 + 备用模型池。

以前 429 会被三层各自重试（openai_compat 按 key ×3 → ResilientChatClient ×3 →
MainAgent 长退避 ×6），实测一次限流会空打 12~18 次请求。这里锁住新行为：
  · 一次调用失败后不在底层重复打；
  · 429 带恢复时间（Retry-After / "Try again after HH:MM:SS"）能解析出来；
  · 恢复时间太久（>45s）就不空等，直接保存进度并提示何时「继续」；
  · 401/403 不重试，直接提示改 Key；
  · 主模型限流/Key 失效时自动切到启用的备用模型，且恢复后会回到主模型。
"""
import asyncio
import json
import time
from datetime import datetime, timezone

import httpx
import yaml

import backend.agent.main_agent as main_agent_mod
from backend.agent.main_agent import MainAgent, TaskState
from backend.config.settings import settings
from backend.llm.errors import (
    LLMHTTPError,
    classify_llm_error,
    format_resume_time,
    parse_resume_time,
)
from backend.llm.openai_compat import OpenAICompatClient
from backend.llm.registry import ProviderRegistry
from backend.llm.resilient_client import ResilientChatClient


# --------------------------------------------------------------------------- errors
def test_parse_resume_time_and_classify():
    now = datetime(2026, 12, 25, 9, 30, 0, tzinfo=timezone.utc).timestamp()
    ts = parse_resume_time("quota exhausted. Try again after 09:36:34 UTC.", now)
    assert ts == datetime(2026, 12, 25, 9, 36, 34, tzinfo=timezone.utc).timestamp()

    # 已经过去的时刻 → 指的是第二天
    ts2 = parse_resume_time("Try again after 09:00:00 UTC", now)
    assert ts2 == datetime(2026, 12, 26, 9, 0, 0, tzinfo=timezone.utc).timestamp()

    # 相对时间
    ts3 = parse_resume_time("please retry in 12 seconds", now)
    assert ts3 == now + 12

    e = LLMHTTPError(
        "LLM HTTP 429 from agnes-3.0-flash: ... Try again after 09:36:34 UTC",
        status_code=429,
    )
    info = classify_llm_error(e, now)
    assert info["rate_limit"] is True and info["auth"] is False
    assert info["resume_at"] == ts and info["retry_after"] == 6 * 60 + 34

    e401 = LLMHTTPError("LLM HTTP 401 from glm: invalid api key", status_code=401, auth_error=True)
    i401 = classify_llm_error(e401, now)
    assert i401["auth"] is True and i401["rate_limit"] is False

    # 兼容只有字符串的老式异常
    old = classify_llm_error(RuntimeError("LLM HTTP 429 from x: rate limit exceeded"), now)
    assert old["rate_limit"] is True and old["status"] == 429

    assert len(format_resume_time(ts)) == 5  # HH:MM


def test_openai_compat_429_carries_resume_time_and_cools_key():
    hits = []

    def handler(request):
        hits.append(request.headers.get("authorization"))
        return httpx.Response(429, text='{"error": "daily quota. Try again after 09:36:34 UTC"}')

    async def scenario():
        c = OpenAICompatClient(provider_name="agnes", base_url="https://example.test/v1",
                               model="m", api_key="k1")
        await c._client.aclose()
        c._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        try:
            await c.chat_with_tools([{"role": "user", "content": "hi"}], tools=[])
            raise AssertionError("应该抛 LLMHTTPError")
        except LLMHTTPError as e:
            assert e.status_code == 429
            assert e.resume_at is not None and e.retry_after is not None
            assert "Try again after" in str(e)
        finally:
            await c._client.aclose()
        # 单 key 只打一次；并按恢复时间进入冷却
        assert len(hits) == 1
        assert c._key_cooldown_until["k1"] > time.time()

    asyncio.run(scenario())


# --------------------------------------------------------------------------- resilient
class _FakeProvider:
    def __init__(self, name, err=None, reply="ok"):
        self.provider_name = name
        self.model_name = f"{name}-model"
        self.err = err
        self.reply = reply
        self.calls = 0

    async def chat_with_tools(self, messages, tools, **kw):
        self.calls += 1
        if self.err:
            raise self.err
        return {"content": self.reply, "tool_calls": [], "finish_reason": "stop", "usage": {}}

    async def chat(self, messages, **kw):
        return await self.chat_with_tools(messages, None, **kw)

    async def chat_with_tools_stream(self, messages, tools=None, **kw):
        self.calls += 1
        if self.err:
            raise self.err
        return {"content": self.reply, "tool_calls": [], "finish_reason": "stop", "usage": {}}


def _rate_err(seconds=600):
    return LLMHTTPError(
        "LLM HTTP 429 from agnes: rate limit. Try again after 23:59:59 UTC",
        status_code=429, retry_after=seconds, resume_at=time.time() + seconds,
    )


def _auth_err():
    return LLMHTTPError("LLM HTTP 401 from glm: invalid api key", status_code=401, auth_error=True)


def test_resilient_does_not_retry_network_errors_internally():
    async def scenario():
        p = _FakeProvider("agnes", err=RuntimeError("ReadTimeout: timed out"))
        fb = _FakeProvider("glm")
        rc = ResilientChatClient(p, [fb])
        try:
            await rc.chat_with_tools([{"role": "user", "content": "x"}], [])
            raise AssertionError("应该抛出超时错误")
        except RuntimeError as e:
            assert "timed out" in str(e)
        return p, fb

    p, fb = asyncio.run(scenario())
    # 以前这里会各自重试 3 次；现在只打一次，退避交给 MainAgent 单层处理
    assert p.calls == 1 and fb.calls == 0


def test_resilient_fails_over_once_and_returns_to_primary_after_cooldown():
    async def scenario():
        p = _FakeProvider("agnes", err=_rate_err(600))
        fb = _FakeProvider("glm", reply="backup")
        rc = ResilientChatClient(p, [fb])

        r1 = await rc.chat_with_tools([{"role": "user", "content": "x"}], [])
        assert r1["content"] == "backup"
        assert p.calls == 1 and fb.calls == 1
        assert rc.fallback_used is True and rc.active_provider_name() == "glm"

        # 主模型仍在冷却：第二次直接走备用，不再去打主模型
        r2 = await rc.chat_with_tools([{"role": "user", "content": "x"}], [])
        assert r2["content"] == "backup"
        assert p.calls == 1 and fb.calls == 2

        # 冷却结束后恢复主模型优先（旧实现会永久停在备用模型上）
        rc._cool_until.clear()
        p.err = None
        p.reply = "primary"
        r3 = await rc.chat_with_tools([{"role": "user", "content": "x"}], [])
        assert r3["content"] == "primary"
        assert p.calls == 2 and rc.fallback_used is False

    asyncio.run(scenario())


def test_resilient_auth_error_fails_fast_and_all_failed_raises_primary_rate_error():
    async def scenario():
        p = _FakeProvider("agnes", err=_auth_err())
        fb = _FakeProvider("glm", reply="ok")
        rc = ResilientChatClient(p, [fb])
        assert (await rc.chat([{"role": "user", "content": "x"}]))["content"] == "ok"
        assert p.calls == 1 and fb.calls == 1
        # 鉴权失败直接冷却 1 小时，不会反复拿坏 Key 试
        assert rc._cool_until[id(p)] - time.time() > 3000

        p2 = _FakeProvider("agnes", err=_rate_err(600))
        fb2 = _FakeProvider("glm", err=_auth_err())
        rc2 = ResilientChatClient(p2, [fb2])
        try:
            await rc2.chat_with_tools([{"role": "user", "content": "x"}], [])
            raise AssertionError("应该抛出限流错误")
        except LLMHTTPError as e:
            # 主模型 429（带恢复时间）优先抛出，供上层判断「等还是停」
            assert e.status_code == 429 and e.resume_at is not None
        assert p2.calls == 1 and fb2.calls == 1

    asyncio.run(scenario())


def test_resilient_stream_fails_over_once_and_never_retries_same_provider():
    async def scenario():
        p = _FakeProvider("agnes", err=_rate_err(600))
        fb = _FakeProvider("glm", reply="stream-ok")
        rc = ResilientChatClient(p, [fb])
        r = await rc.chat_with_tools_stream([{"role": "user", "content": "x"}], [])
        assert r["content"] == "stream-ok" and p.calls == 1 and fb.calls == 1

        p2 = _FakeProvider("agnes", err=RuntimeError("connection reset"))
        fb2 = _FakeProvider("glm")
        rc2 = ResilientChatClient(p2, [fb2])
        try:
            await rc2.chat_with_tools_stream([{"role": "user", "content": "x"}], [])
            raise AssertionError("应该抛出连接错误")
        except RuntimeError:
            pass
        assert p2.calls == 1 and fb2.calls == 0

    asyncio.run(scenario())


# --------------------------------------------------------------------------- registry
def test_registry_auto_fills_fallback_pool(tmp_path):
    cfg = tmp_path / "providers.yaml"
    cfg.write_text(yaml.safe_dump({
        "mode": "hybrid",
        "cloud_providers": {
            "agnes": {"api_key": "sk-a", "base_url": "https://apihub.agnes-ai.cn/v1",
                       "model": "agnes-3.0-flash", "enabled": True},
            "glm": {"api_key": "sk-b", "base_url": "https://open.bigmodel.cn/api/paas/v4",
                    "model": "glm-4-flash", "enabled": True},
            "glm4v": {"api_key": "", "base_url": "https://open.bigmodel.cn/api/paas/v4",
                      "model": "glm-4v-flash", "enabled": True},
            "deepseek": {"api_key": "sk-d", "base_url": "https://api.deepseek.com/v1",
                         "model": "deepseek-chat", "enabled": False},
        },
        "local_providers": {},
        "routing": {t: {"primary": "agnes", "fallback": ""} for t in
                    ("code_generation", "code_review", "planning", "simple_chat", "vision")},
    }, allow_unicode=True), encoding="utf-8")

    reg = ProviderRegistry(cfg)
    rc = reg.get_resilient_client("code_generation")
    assert rc is not None and rc.primary.provider_name == "agnes"
    # 路由没写 fallback，但同分组里「已启用 + 有 Key」的 glm 自动进入备用池；
    # glm4v 没 Key、deepseek 被禁用，都不该出现
    assert [f.provider_name for f in rc.fallbacks] == ["glm"]
    d = reg.describe_route("code_generation", client=rc)
    assert d["primary"]["provider"] == "agnes"
    assert [f["provider"] for f in d["fallbacks"]] == ["glm"]
    assert "sk-a" not in str(d) and "sk-b" not in str(d)


# --------------------------------------------------------------------------- main_agent
class _FailLLM:
    def __init__(self, exc_factory):
        self.exc_factory = exc_factory
        self.calls = 0
        self.on_retry = None

    async def chat_with_tools_stream(self, messages, tools=None, **kw):
        self.calls += 1
        raise self.exc_factory()

    async def chat_with_tools(self, messages, tools=None, **kw):
        self.calls += 1
        raise self.exc_factory()

    async def chat(self, messages, **kw):
        self.calls += 1
        raise self.exc_factory()


def _run_agent_events(tmp_path, monkeypatch, llm, task_id, goal="帮我做个飞机大战小游戏"):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "auto_commit", False)
    monkeypatch.setattr(main_agent_mod.registry, "get_resilient_client", lambda *a, **k: llm)

    async def scenario():
        agent = MainAgent(harness_name="universal", project_path=tmp_path)
        return [e async for e in agent.run(goal, task_id=task_id)]

    events = asyncio.run(scenario())
    saved = json.loads((tmp_path / "tasks" / f"{task_id}.json").read_text(encoding="utf-8"))
    return events, saved


def test_agent_429_long_wait_pauses_immediately_with_resume_time(tmp_path, monkeypatch):
    resume_at = time.time() + 300
    err_text = "LLM HTTP 429 from agnes-3.0-flash: rate limit. Try again after 23:59:59 UTC"

    def factory():
        return LLMHTTPError(err_text, status_code=429, retry_after=300, resume_at=resume_at)

    llm = _FailLLM(factory)
    started = time.time()
    events, saved = _run_agent_events(tmp_path, monkeypatch, llm, "t-429-long")
    elapsed = time.time() - started

    # 等太久就不空打、不空等：只发 1 次请求就保存进度并提示
    assert llm.calls == 1
    assert elapsed < 10
    errs = [e for e in events if e.get("type") == "error"]
    assert errs and "限流" in errs[-1]["message"] and "继续" in errs[-1]["message"]
    when = format_resume_time(resume_at)
    assert when in errs[-1]["message"]
    assert saved["status"] == "failed"
    assert "限流暂停" in saved["current_step"]
    assert any(m.get("status") == "error" and "继续" in m.get("content", "") for m in saved["messages"])


def test_agent_429_short_wait_retries_at_most_twice(tmp_path, monkeypatch):
    def factory():
        return LLMHTTPError("LLM HTTP 429 from agnes: too many requests", status_code=429, retry_after=0.01)

    llm = _FailLLM(factory)
    started = time.time()
    events, saved = _run_agent_events(tmp_path, monkeypatch, llm, "t-429-short")
    elapsed = time.time() - started

    # 服务端只让等 0.01s → 短暂退避重试最多 2 次（1+2=3 次请求封顶），然后暂停
    assert llm.calls == 3
    assert elapsed < 15
    assert any(e.get("type") == "status" and "重试" in e.get("message", "") for e in events)
    errs = [e for e in events if e.get("type") == "error"]
    assert errs and "限流" in errs[-1]["message"]
    assert saved["status"] == "failed"


def test_agent_auth_error_fails_without_retry(tmp_path, monkeypatch):
    llm = _FailLLM(_auth_err)
    events, saved = _run_agent_events(tmp_path, monkeypatch, llm, "t-401")
    assert llm.calls == 1
    errs = [e for e in events if e.get("type") == "error"]
    assert errs and "API Key" in errs[-1]["message"]
    assert saved["status"] == "failed"
    assert "API Key" in saved["current_step"]