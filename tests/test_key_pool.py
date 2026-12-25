"""密钥池（多 Key 轮换 / 自动跳过坏 Key / 全部冷却不空打请求 / 保存与脱敏展示）回归。

用户场景：设置页能填多把 Key，调用时多把轮换分摊限流；某把 401/429 了自动换下一把，
不用手动改配置；界面里的「密钥池」能看到每一把（脱敏）和它的状态。
"""
import asyncio
import time

import httpx
import pytest
import yaml

from backend.llm.errors import LLMHTTPError
from backend.llm.openai_compat import OpenAICompatClient, mask_api_key
from backend.llm.registry import ProviderRegistry, clean_api_keys, resolve_key_plan


def _ok_json(content="ok"):
    return httpx.Response(200, json={
        "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
        "usage": {},
    })


def _new_client(keys, rpm=6000, api_key=None):
    return OpenAICompatClient(
        provider_name="agnes",
        base_url="https://example.test/v1",
        model="m",
        api_key=keys[0] if api_key is None else api_key,
        api_keys=keys,
        rpm=rpm,
    )


# --------------------------------------------------------------------------- 客户端
def test_pool_dedupes_keys_and_works_without_single_api_key():
    c = _new_client(["sk-aaaa1111", "sk-aaaa1111", " sk-bbbb2222 "], api_key="")
    assert c.api_keys == ["sk-aaaa1111", "sk-bbbb2222"]
    assert c.api_key == "sk-aaaa1111"


def test_pool_round_robin_across_healthy_keys():
    hits = []

    def handler(request):
        hits.append(request.headers.get("authorization"))
        return _ok_json()

    async def scenario():
        c = _new_client(["sk-aaaa1111", "sk-bbbb2222"])
        await c._client.aclose()
        c._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        try:
            r1 = await c.chat_with_tools([{"role": "user", "content": "hi"}], [])
            r2 = await c.chat_with_tools([{"role": "user", "content": "hi"}], [])
            assert r1["content"] == "ok" and r2["content"] == "ok"
        finally:
            await c._client.aclose()

    asyncio.run(scenario())
    # 多把健康 Key 轮换使用，分摊同一模型的 RPM 限流
    assert hits == ["Bearer sk-aaaa1111", "Bearer sk-bbbb2222"]


def test_dead_key_is_skipped_and_marked_auth_failed():
    hits = []

    def handler(request):
        auth = request.headers.get("authorization") or ""
        hits.append(auth)
        if "bad" in auth:
            return httpx.Response(401, json={"error": {"message": "invalid api key"}})
        return _ok_json()

    async def scenario():
        c = _new_client(["sk-bad00001", "sk-good0002"])
        await c._client.aclose()
        c._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        try:
            r1 = await c.chat_with_tools([{"role": "user", "content": "hi"}], [])
            assert r1["content"] == "ok"
            # 第一把 401 → 自动换第二把，一次调用里就恢复
            assert len(hits) == 2
            st = c.key_pool_status()
            assert st[0]["state"] == "auth_failed" and st[0]["cooldown_seconds"] > 3000
            assert st[1]["state"] == "ok"
            # 后续调用直接用好的那把，不再拿坏 Key 反复试
            await c.chat_with_tools([{"role": "user", "content": "hi"}], [])
            assert len(hits) == 3 and "sk-good0002" in hits[-1]
            assert c.key_pool_status()[0]["state"] == "auth_failed"
        finally:
            await c._client.aclose()

    asyncio.run(scenario())


def test_all_keys_auth_failed_raises_401_and_stops_sending_requests():
    hits = []

    def handler(request):
        hits.append(request.headers.get("authorization"))
        return httpx.Response(401, json={"error": {"message": "invalid api key"}})

    async def scenario():
        c = _new_client(["sk-bad00001", "sk-bad00002"])
        await c._client.aclose()
        c._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        try:
            with pytest.raises(LLMHTTPError) as e1:
                await c.chat_with_tools([{"role": "user", "content": "hi"}], [])
            assert e1.value.status_code == 401 and e1.value.auth_error is True
            assert len(hits) == 2  # 每把 Key 只试一次
            assert "密钥池" in str(e1.value)

            # 全部进入失效冷却后，再调用直接报错，不再空打请求
            with pytest.raises(LLMHTTPError) as e2:
                await c.chat_with_tools([{"role": "user", "content": "hi"}], [])
            assert e2.value.status_code == 401
            assert len(hits) == 2
            assert all(k["state"] == "auth_failed" for k in c.key_pool_status())
        finally:
            await c._client.aclose()

    asyncio.run(scenario())


def test_all_keys_rate_limited_raises_429_with_resume_time_and_no_extra_hit():
    hits = []

    def handler(request):
        hits.append(request.headers.get("authorization"))
        return httpx.Response(429, headers={"Retry-After": "120"}, text="rate limit exceeded")

    async def scenario():
        c = _new_client(["sk-aaaa1111", "sk-bbbb2222"])
        await c._client.aclose()
        c._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        try:
            with pytest.raises(LLMHTTPError) as e1:
                await c.chat_with_tools([{"role": "user", "content": "hi"}], [])
            assert e1.value.status_code == 429 and e1.value.retry_after == 120
            assert len(hits) == 2
            assert all(k["state"] == "cooling" and k["cooldown_seconds"] > 0 for k in c.key_pool_status())

            # 全在冷却：直接抛 429（带最早恢复时间），不再白打一次请求
            before = len(hits)
            with pytest.raises(LLMHTTPError) as e2:
                await c.chat_with_tools([{"role": "user", "content": "hi"}], [])
            assert e2.value.status_code == 429
            assert e2.value.retry_after and e2.value.retry_after > 0
            assert e2.value.resume_at and e2.value.resume_at > time.time()
            assert len(hits) == before
        finally:
            await c._client.aclose()

    asyncio.run(scenario())


# --------------------------------------------------------------------------- 工具函数
def test_mask_clean_and_key_plan_resolution():
    raw = "sk-UIy0R3LV1VRH61cmzamwqFXFfH7zKaMG5GvLprIPBtT4KI49"
    masked = mask_api_key(raw)
    assert masked == "sk-U…KI49"
    assert raw[:10] not in masked and raw not in masked
    assert mask_api_key("shortkey") == "…ey"

    assert clean_api_keys("sk-a, sk-b\nsk-a\n bearer sk-c ") == ["sk-a", "sk-b", "sk-c"]
    assert clean_api_keys(None) == []

    old = ["sk-1", "sk-2", "sk-3"]
    assert resolve_key_plan(old, [0, "sk-new", {"keep": 2}]) == ["sk-1", "sk-new", "sk-3"]
    # 越界、重复、非法项都被忽略
    assert resolve_key_plan(old, [99, "sk-1", 0, None, True, {"keep": "x"}]) == ["sk-1"]
    assert resolve_key_plan(old, []) == []


# --------------------------------------------------------------------------- 注册表
def _write_providers(tmp_path, cloud):
    cfg = tmp_path / "providers.yaml"
    cfg.write_text(yaml.safe_dump({
        "mode": "hybrid",
        "cloud_providers": cloud,
        "local_providers": {},
        "routing": {t: {"primary": "agnes", "fallback": ""} for t in
                    ("code_generation", "code_review", "planning", "simple_chat", "vision")},
    }, allow_unicode=True), encoding="utf-8")
    return cfg


def test_registry_save_keeps_pool_and_supports_add_edit_delete(tmp_path):
    agnes = {
        "api_key": "sk-old000001",
        "base_url": "https://api.agnes-ai.cn/v1",
        "model": "agnes-3.0-flash",
        "enabled": True,
    }
    cfg = _write_providers(tmp_path, {"agnes": agnes})
    reg = ProviderRegistry(cfg)

    base_payload = {"name": "agnes", "baseUrl": "https://api.agnes-ai.cn/v1",
                    "model": "agnes-3.0-flash", "enabled": True, "apiKey": ""}

    # 1) 前端没动密钥池（不传 keyPlan / apiKeys）：保存其它字段不能把旧 Key 弄丢
    reg.update_providers([dict(base_payload)])
    saved = yaml.safe_load(cfg.read_text(encoding="utf-8"))
    assert saved["cloud_providers"]["agnes"]["api_key"] == "sk-old000001"
    assert saved["cloud_providers"]["agnes"]["api_keys"] == ["sk-old000001"]

    # 2) 追加两把新 Key（数字 0 = 沿用旧池第一把）
    reg.update_providers([dict(base_payload, keyPlan=[0, "sk-new000002", "sk-new000003"])])
    saved = yaml.safe_load(cfg.read_text(encoding="utf-8"))
    assert saved["cloud_providers"]["agnes"]["api_keys"] == ["sk-old000001", "sk-new000002", "sk-new000003"]
    assert saved["cloud_providers"]["agnes"]["api_key"] == "sk-old000001"

    listed = {p["name"]: p for p in reg.list_providers()}["agnes"]
    assert listed["key_count"] == 3 and listed["has_api_key"] is True
    assert [k["masked"] for k in listed["keys"]] == ["…0001", "…0002", "…0003"]
    assert all(k["state"] == "ok" for k in listed["keys"])
    blob = str(listed)
    assert "sk-old000001" not in blob and "sk-new000002" not in blob

    # 3) 替换第一把（下标 0 不再保留，直接给新明文）
    reg.update_providers([dict(base_payload, keyPlan=["sk-replaced01", 1, 2])])
    assert reg.get_provider_config("agnes")["api_keys"] == ["sk-replaced01", "sk-new000002", "sk-new000003"]

    # 4) 删除中间一把（去掉下标 1）
    reg.update_providers([dict(base_payload, keyPlan=[0, 2])])
    assert reg.get_provider_config("agnes")["api_keys"] == ["sk-replaced01", "sk-new000003"]

    # 5) 全部删除：池清空，has_api_key 变 false，且能重新启用占位
    reg.update_providers([dict(base_payload, keyPlan=[])])
    cleared = reg.get_provider_config("agnes")
    assert not cleared.get("api_keys") and cleared.get("api_key") == ""
    assert reg.list_providers()[0]["has_api_key"] is False
    assert reg.list_providers()[0]["key_count"] == 0


def test_registry_accepts_plain_api_keys_list_and_pool_only_config(tmp_path):
    cfg = _write_providers(tmp_path, {"agnes": {
        "api_keys": ["sk-pool01111", "sk-pool02222"],
        "base_url": "https://api.agnes-ai.cn/v1",
        "model": "agnes-3.0-flash",
        "enabled": True,
    }})
    reg = ProviderRegistry(cfg)
    client = reg._create_client("agnes", reg.get_provider_config("agnes"))
    assert client is not None
    assert client.api_keys == ["sk-pool01111", "sk-pool02222"]
    listed = reg.list_providers()[0]
    assert listed["key_count"] == 2 and listed["has_api_key"] is True

    # 直传完整明文池（apiKeys）时整池替换
    reg.update_providers([{"name": "agnes", "baseUrl": "https://api.agnes-ai.cn/v1",
                           "model": "agnes-3.0-flash", "enabled": True,
                           "apiKeys": ["sk-only000001", "sk-only000002"]}])
    assert reg.get_provider_config("agnes")["api_keys"] == ["sk-only000001", "sk-only000002"]


def test_registry_explicit_pool_drops_env_key_source(tmp_path, monkeypatch):
    """显式保存密钥池后不再被 api_key_env 里的环境变量压一头（否则用户删掉的 Key 还会被拿来用）。"""
    monkeypatch.setenv("PZ_POOL_TEST_KEY", "sk-fromenv001")
    cfg = _write_providers(tmp_path, {"agnes": {
        "api_key_env": "PZ_POOL_TEST_KEY",
        "base_url": "https://api.agnes-ai.cn/v1",
        "model": "agnes-3.0-flash",
        "enabled": True,
    }})
    reg = ProviderRegistry(cfg)
    assert reg.list_providers()[0]["key_count"] == 1
    assert reg._get_api_keys(reg.get_provider_config("agnes")) == ["sk-fromenv001"]

    reg.update_providers([{"name": "agnes", "baseUrl": "https://api.agnes-ai.cn/v1",
                           "model": "agnes-3.0-flash", "enabled": True,
                           "keyPlan": ["sk-newpool001"]}])
    saved = yaml.safe_load(cfg.read_text(encoding="utf-8"))
    assert "api_key_env" not in saved["cloud_providers"]["agnes"]
    assert saved["cloud_providers"]["agnes"]["api_keys"] == ["sk-newpool001"]

    # 环境变量换个值也不再影响这个模型
    monkeypatch.setenv("PZ_POOL_TEST_KEY", "sk-fromenv999")
    reg2 = ProviderRegistry(cfg)
    assert reg2._get_api_keys(reg2.get_provider_config("agnes")) == ["sk-newpool001"]


def test_registry_update_tolerates_non_string_fields(tmp_path):
    cfg = _write_providers(tmp_path, {"agnes": {
        "api_key": "sk-old000001", "api_keys": ["sk-old000001"],
        "base_url": "https://api.agnes-ai.cn/v1", "model": "agnes-3.0-flash", "enabled": True,
    }})
    reg = ProviderRegistry(cfg)
    # 非字符串 model / apiKey / baseUrl 不应当把保存接口打成 500
    reg.update_providers([{"name": "agnes", "baseUrl": 123, "model": 456, "enabled": "yes", "apiKey": 789}])
    saved = yaml.safe_load(cfg.read_text(encoding="utf-8"))["cloud_providers"]["agnes"]
    assert saved["model"] == "456"
    assert saved["enabled"] is True
    assert saved["api_keys"] == ["sk-old000001"]  # 非字符串 apiKey 视为没填，旧池保留


def test_registry_legacy_single_key_input_still_replaces_pool(tmp_path):
    cfg = _write_providers(tmp_path, {"agnes": {
        "api_key": "sk-old000001", "api_keys": ["sk-old000001", "sk-old000002"],
        "base_url": "https://api.agnes-ai.cn/v1", "model": "agnes-3.0-flash", "enabled": True,
    }})
    reg = ProviderRegistry(cfg)
    reg.update_providers([{"name": "agnes", "baseUrl": "https://api.agnes-ai.cn/v1",
                           "model": "agnes-3.0-flash", "enabled": True, "apiKey": "sk-legacy9999"}])
    saved = reg.get_provider_config("agnes")
    assert saved["api_keys"] == ["sk-legacy9999"] and saved["api_key"] == "sk-legacy9999"


# --------------------------------------------------------------------------- HTTP API
def _api_client():
    from fastapi.testclient import TestClient
    from backend.main import app
    from backend.config.settings import settings

    headers = {"X-PomeloZ-Token": settings.api_token} if settings.api_token else {}
    return TestClient(app, headers=headers)


def test_test_connection_endpoint_reports_each_key_without_leaking(monkeypatch):
    import backend.llm.openai_compat as oc
    from backend.api import rest

    seen = []

    class _FakeClient:
        def __init__(self, **kw):
            self.key = kw.get("api_key")
            seen.append(self.key)

        async def chat(self, messages, max_tokens=None):
            if self.key == "sk-bad00001":
                raise LLMHTTPError("LLM HTTP 401 from m: invalid api key", status_code=401, auth_error=True)
            return "pong"

        async def aclose(self):
            pass

    monkeypatch.setattr(oc, "OpenAICompatClient", _FakeClient)
    monkeypatch.setattr(rest.registry, "get_provider_config", lambda name: {
        "base_url": "https://example.test/v1", "model": "m", "enabled": True,
    })
    r = _api_client().post("/api/test-connection", json={
        "provider": "agnes",
        "api_keys": ["sk-bad00001", "sk-good00002"],
        "base_url": "https://example.test/v1",
        "model": "m",
    })
    assert r.status_code == 200
    data = r.json()
    assert data["status"] == "partial"
    assert data["key_count"] == 2 and data["ok_count"] == 1
    assert data["keys"][0]["ok"] is False and data["keys"][0]["state"] == "auth_failed"
    assert data["keys"][1]["ok"] is True and data["keys"][1]["state"] == "ok"
    assert seen == ["sk-bad00001", "sk-good00002"]
    assert "sk-bad00001" not in str(data) and "sk-good00002" not in str(data)


def test_test_connection_caps_large_pool_at_twenty(monkeypatch):
    import backend.llm.openai_compat as oc
    from backend.api import rest

    seen = []

    class _FakeClient:
        def __init__(self, **kw):
            self.key = kw.get("api_key")
            seen.append(self.key)

        async def chat(self, messages, max_tokens=None):
            return "pong"

        async def aclose(self):
            pass

    monkeypatch.setattr(oc, "OpenAICompatClient", _FakeClient)
    monkeypatch.setattr(rest.registry, "get_provider_config", lambda name: {
        "base_url": "https://example.test/v1", "model": "m", "enabled": True,
    })
    keys = [f"sk-cap{i:05d}" for i in range(25)]
    r = _api_client().post("/api/test-connection", json={
        "provider": "agnes", "api_keys": keys,
        "base_url": "https://example.test/v1", "model": "m",
    })
    assert r.status_code == 200
    data = r.json()
    assert data["key_count"] == 20 and data["total_key_count"] == 25 and data["truncated"] is True
    assert data["ok_count"] == 20 and len(seen) == 20


def test_chat_stream_midstream_failure_does_not_retry_other_key():
    """已经吐出一段内容后流出错：不能换下一把 Key 从头再来（会把前半段重复输出），直接抛错。"""
    hits = []

    class _BreakingStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'data: {"choices":[{"delta":{"content":"\xe4\xbd\xa0\xe5\xa5\xbd"}}]}\n\n'
            raise httpx.ReadError("connection reset")

    def handler(request):
        hits.append(request.headers.get("authorization"))
        return httpx.Response(200, stream=_BreakingStream())

    async def scenario():
        c = _new_client(["sk-aaaa1111", "sk-bbbb2222"])
        await c._client.aclose()
        c._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        try:
            got = []
            with pytest.raises(Exception):
                async for t in c.chat_stream([{"role": "user", "content": "hi"}]):
                    got.append(t)
            assert got == ["你好"]
            assert len(hits) == 1  # 没有换第二把 Key 重打
        finally:
            await c._client.aclose()

    asyncio.run(scenario())


def test_providers_endpoint_lists_masked_pool_for_ui():
    r = _api_client().get("/api/providers")
    assert r.status_code == 200
    data = r.json()
    assert isinstance(data.get("providers"), list)
    for p in data["providers"]:
        assert isinstance(p.get("keys"), list)
        assert isinstance(p.get("key_count"), int)
        assert "api_key" not in p
        for k in p["keys"]:
            assert "masked" in k and "state" in k and "api_key" not in k