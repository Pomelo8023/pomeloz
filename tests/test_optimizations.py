"""本轮全面优化回归：配置自检、附件鉴权、自定义工具确认、任务摘要索引。"""
import asyncio
import json

from fastapi.testclient import TestClient

from backend import main as main_mod
from backend.agent.main_agent import MainAgent, TaskState
from backend.config.settings import settings
from backend.llm.registry import ProviderRegistry

client = TestClient(main_mod.app)
H = {"X-PomeloZ-Token": settings.api_token}


def _write_providers(path, providers, primary="agnes"):
    import yaml
    path.write_text(yaml.safe_dump({
        "mode": "hybrid",
        "cloud_providers": providers,
        "local_providers": {},
        "routing": {t: {"primary": primary, "fallback": ""} for t in
                    ("code_generation", "code_review", "planning", "simple_chat", "vision")},
    }, allow_unicode=True), encoding="utf-8")


def test_self_check_flags_missing_key_and_disabled_primary(tmp_path):
    cfg = tmp_path / "providers.yaml"
    _write_providers(cfg, {
        "agnes": {"api_key": "sk-test", "base_url": "https://api.agnes-ai.cn/v1",
                   "model": "agnes-3.0-flash", "enabled": True},
        "glm4v": {"api_key": "", "base_url": "https://open.bigmodel.cn/api/paas/v4",
                   "model": "glm-4v-flash", "enabled": True},
    })
    reg = ProviderRegistry(cfg)
    check = reg.self_check()
    assert check["ok"] is False
    codes = {i["code"] for i in check["issues"]}
    assert "missing_api_key" in codes
    assert any(i["provider"] == "glm4v" for i in check["issues"])
    assert all("api_key" in str(i) and "sk-test" not in str(i) for i in check["issues"])

    _write_providers(cfg, {
        "agnes": {"api_key": "sk-test", "base_url": "https://api.agnes-ai.cn/v1",
                   "model": "agnes-3.0-flash", "enabled": False},
    })
    reg2 = ProviderRegistry(cfg)
    codes2 = {i["code"] for i in reg2.self_check()["issues"]}
    assert "primary_disabled" in codes2


def test_uploads_require_token(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    (uploads / "a.png").write_bytes(b"not-a-real-png")
    assert client.get("/api/uploads/a.png").status_code == 401
    ok = client.get("/api/uploads/a.png", headers=H)
    assert ok.status_code == 200
    assert client.get("/api/uploads/nope.png", headers=H).status_code == 404


def test_custom_tools_require_confirmation_and_validate(tmp_path, monkeypatch):
    from backend.config import user_config
    monkeypatch.setattr(user_config, "_config_file", tmp_path / "user_config.json")
    body = {"tools": [{"name": "my_tool", "description": "x",
                       "code": "def my_tool(args):\n    return args\n", "enabled": True}]}
    r = client.post("/api/settings/custom-tools", headers=H, json=body)
    assert r.status_code == 400
    assert "确认" in r.json()["detail"]
    r2 = client.post("/api/settings/custom-tools", headers=H, json={**body, "confirm": True})
    assert r2.status_code == 200 and r2.json()["count"] == 1
    bad = {"tools": [{"name": "../evil", "code": "def x(args): pass"}], "confirm": True}
    assert client.post("/api/settings/custom-tools", headers=H, json=bad).status_code == 400


def test_custom_tool_requires_per_call_confirmation(tmp_path, monkeypatch):
    from backend.config import user_config
    monkeypatch.setattr(user_config, "_config_file", tmp_path / "user_config.json")
    user_config.save_custom_tools([{
        "name": "my_tool", "description": "x", "code": "def my_tool(args):\n    return args\n",
        "enabled": True,
    }])
    asked = []

    async def confirm(tool, args, desc):
        asked.append((tool, desc))
        return False

    monkeypatch.setattr(settings, "safety_level", "normal")
    agent = MainAgent(harness_name="universal", project_path=tmp_path, confirm_callback=confirm)
    agent.task = TaskState(id="custom-tool-test", title="t", status="running", progress=0, current_step="")
    agent._load_custom_tools()
    assert "my_tool" in agent._custom_tool_names
    ok, reason = asyncio.run(agent._approve_tool("my_tool", {"args": "hi"}))
    assert ok is False and asked and "my_tool" in asked[0][1]
    assert "自定义工具" in reason


def test_task_meta_index_and_delete(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    task_id = "meta-index-test"
    task = {
        "id": task_id, "title": "旧标题", "status": "completed", "progress": 100,
        "created_at": 1, "updated_at": 2, "project_path": "C:/p",
        "messages": [{"role": "user", "content": "很长的历史"}] * 50,
        "events": [],
    }
    (tasks / f"{task_id}.json").write_text(json.dumps(task, ensure_ascii=False), encoding="utf-8")
    listed = MainAgent.list_tasks()
    assert listed[0]["id"] == task_id and listed[0]["title"] == "旧标题"
    meta = tasks / f"{task_id}.meta.json"
    assert meta.is_file()

    MainAgent.update_task_fields(task_id, title="新标题")
    assert MainAgent.list_tasks()[0]["title"] == "新标题"
    assert meta.is_file()

    assert MainAgent.delete_task_file(task_id) is True
    assert not meta.exists()
    assert all(t["id"] != task_id for t in MainAgent.list_tasks())

def test_stale_agnes_base_url_is_auto_migrated(tmp_path):
    """旧 Agnes 地址（apihub.agnes-ai.com / apihub.agnes-ai.cn）在加载与保存时统一改成国内站正式入口。"""
    import yaml
    from backend.llm.registry import _normalize_base_url

    for old in (
        "https://apihub.agnes-ai.com/v1",
        "http://apihub.agnes-ai.com/v1",
        "https://api.agnes-ai.com/v1",
        "https://apihub.agnes-ai.cn/v1",
        "https://apihub.agnes-ai.cn/v1/",
        "  https://apihub.agnes-ai.cn/v1  ",
    ):
        assert _normalize_base_url(old) == "https://api.agnes-ai.cn/v1", old
    assert _normalize_base_url("https://api.agnes-ai.cn/v1") == "https://api.agnes-ai.cn/v1"

    cfg = tmp_path / "providers.yaml"
    _write_providers(cfg, {
        "agnes": {"api_key": "sk-test", "base_url": "https://apihub.agnes-ai.cn/v1",
                   "model": "agnes-3.0-flash", "enabled": True},
    })
    reg = ProviderRegistry(cfg)
    assert reg.get_provider_config("agnes")["base_url"] == "https://api.agnes-ai.cn/v1"
    saved = yaml.safe_load(cfg.read_text(encoding="utf-8"))
    assert saved["cloud_providers"]["agnes"]["base_url"] == "https://api.agnes-ai.cn/v1"

    # 前端/旧版设置页回传旧域名时，保存也会纠正
    reg.update_providers([{"name": "agnes", "baseUrl": "https://apihub.agnes-ai.com/v1",
                           "model": "agnes-3.0-flash", "enabled": True}], mode="hybrid")
    saved = yaml.safe_load(cfg.read_text(encoding="utf-8"))
    assert saved["cloud_providers"]["agnes"]["base_url"] == "https://api.agnes-ai.cn/v1"
    assert saved["cloud_providers"]["agnes"]["api_key"] == "sk-test"
