"""全面体检修复的回归测试：投递下载鉴权冲突、过期令牌、自定义项目根下载、
自定义工具清理与签名缓存、LLM 客户端连接池释放、附件图片缓存上限。"""
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend import main as main_mod
from backend.agent import attachments
from backend.config.settings import settings
from backend.safety.whitelist import safety_manager
from backend.tools import deliver

client = TestClient(main_mod.app)


def test_delivery_download_links_no_longer_401(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    f = tmp_path / "note.txt"
    f.write_text("hello download", encoding="utf-8")
    import asyncio
    out = deliver.send_file_to_user
    res = asyncio.run(out(str(f)))
    import json
    url = json.loads(res)["files"][0]["url"]

    # 裸投递令牌链接（window.open 兜底场景）可直接下载
    r1 = client.get(url)
    assert r1.status_code == 200 and r1.text == "hello download"

    # 带 &at=<api_token> 的链接不再被投递令牌撞名导致 401
    r2 = client.get(f"{url}&at={settings.api_token}")
    assert r2.status_code == 200 and r2.text == "hello download"

    # 过期投递令牌不再放行
    dt = url.split("token=", 1)[1]
    meta_path = Path(settings.data_dir) / "outbox" / f"{dt}.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["created"] = time.time() - deliver.KEEP_SECONDS - 10
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    assert deliver.resolve_token(dt) is None
    assert client.get(url).status_code == 401


def test_download_path_still_requires_api_token(tmp_path):
    f = tmp_path / "secret.txt"
    f.write_text("secret", encoding="utf-8")
    r = client.get("/api/files/download", params={"path": str(f)})
    assert r.status_code == 401
    r2 = client.get("/api/files/download", params={"path": str(f), "token": "0" * 16})
    assert r2.status_code == 401


def test_allowed_roots_includes_custom_project_roots(tmp_path, monkeypatch):
    custom = tmp_path / "custom_root"
    custom.mkdir()
    (custom / "a.txt").write_text("ok", encoding="utf-8")
    monkeypatch.setattr(safety_manager, "project_roots",
                        list(safety_manager.project_roots) + [custom.resolve()])
    assert main_mod._is_allowed_path(custom / "a.txt") is True


def test_custom_tools_cache_and_removal(tmp_path, monkeypatch):
    from backend.agent.main_agent import MainAgent

    counter_file = tmp_path / "exec_count.txt"
    marker = "custom_marker_tool_xyz"
    cfg = [{"name": marker, "description": "测试工具", "enabled": True,
            "code": f"p = {str(counter_file)!r}\n"
                    "open(p, 'a').write('x')\n"
                    f"def {marker}(args=''):\n"
                    "    return 'ok'\n"}]
    import backend.config.user_config as uc
    monkeypatch.setattr(uc, "get_custom_tools", lambda: cfg)

    agent = MainAgent.__new__(MainAgent)
    agent._tool_registry = {}
    agent._custom_tool_names = set()
    agent._custom_tools_sig = None
    agent._tool_executor = object()

    agent._load_custom_tools()
    assert marker in agent._tool_registry and marker in agent._custom_tool_names
    assert counter_file.read_text(encoding="utf-8") == "x"

    # 配置未变：不重复 exec
    agent._load_custom_tools()
    assert counter_file.read_text(encoding="utf-8") == "x"

    # 禁用后：从注册表与自定义工具集合中移除
    cfg2 = [dict(cfg[0], enabled=False)]
    monkeypatch.setattr(uc, "get_custom_tools", lambda: cfg2)
    agent._load_custom_tools()
    assert marker not in agent._tool_registry
    assert marker not in agent._custom_tool_names
    assert counter_file.read_text(encoding="utf-8") == "x"


def test_close_resilient_cache_closes_httpx_clients():
    from backend.llm.registry import ProviderRegistry

    closed = []

    class FakeClient:
        def __init__(self, name):
            self.name = name

        async def aclose(self):
            closed.append(self.name)

    reg = ProviderRegistry.__new__(ProviderRegistry)
    p, fb = FakeClient("p"), FakeClient("fb")
    rc = SimpleNamespace(primary=p, fallbacks=[fb])
    reg._resilient_cache = {"code_generation": rc}
    reg._close_resilient_cache()
    assert reg._resilient_cache == {}
    assert sorted(closed) == ["fb", "p"]


def test_attachment_data_url_cache_is_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    attachments._data_url_cache.clear()
    import base64
    raw_b64 = base64.b64encode(b"\x89PNG\r\n\x1a\n1234").decode()
    refs = []
    for i in range(attachments._DATA_URL_CACHE_MAX + 5):
        ref = attachments.save_upload(f"data:image/png;base64,{raw_b64}")
        refs.append(ref)
    for r in refs:
        assert attachments.ref_to_data_url(r) is not None
    assert len(attachments._data_url_cache) == attachments._DATA_URL_CACHE_MAX
