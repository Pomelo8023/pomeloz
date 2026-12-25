"""首启安全档位接口：GET /api/safety/setup、POST /api/safety/setup

两个坑必须在这里守住：
1. 测试绝不能写真实的 ~/.pomeloz/config/settings.json（之前手测就踩过），
   所以配置文件路径整个指到 tmp_path。
2. "选过没有"必须靠 safety_level_configured 这个显式字段判断，
   不能靠 settings.json 里有没有 safety_level——前端每次保存都会带上它。
"""
import json

import pytest
from fastapi.testclient import TestClient

from backend.main import app


@pytest.fixture
def isolated_settings(tmp_path, monkeypatch):
    """把设置落盘目录换到临时目录，并在结束后还原内存里的设置。"""
    import backend.config.settings as sm

    fake_file = tmp_path / "settings.json"
    monkeypatch.setattr(sm, "_SETTINGS_OVERRIDES_FILE", fake_file)

    keys = ("safety_level", "safety_level_configured",
            "auto_approve_read_only", "auto_approve_file_ops", "auto_approve_shell")
    before = {k: getattr(sm.settings, k) for k in keys}
    sm.settings.safety_level_configured = False
    sm.settings.safety_level = "normal"
    sm.settings.auto_approve_read_only = True
    sm.settings.auto_approve_file_ops = False
    sm.settings.auto_approve_shell = False
    try:
        yield sm, fake_file
    finally:
        for k, v in before.items():
            setattr(sm.settings, k, v)


@pytest.fixture
def client():
    from backend.config.settings import settings

    headers = {"X-PomeloZ-Token": settings.api_token} if settings.api_token else {}
    return TestClient(app, headers=headers)


class TestSafetySetup:
    def test_get_when_not_configured(self, client, isolated_settings):
        sm, _ = isolated_settings
        r = client.get("/api/safety/setup")
        assert r.status_code == 200
        data = r.json()
        assert data["configured"] is False
        assert data["level"] == "normal"
        # 前端靠这三个开关预选"最接近的一档"，不能只按 level 猜
        assert data["current_flags"] == {
            "auto_approve_read_only": True,
            "auto_approve_file_ops": False,
            "auto_approve_shell": False,
        }
        levels = [p["level"] for p in data["presets"]]
        assert levels == ["strict", "normal", "relaxed"]
        # 每档都要有能直接给前端渲染的文案和开关
        for p in data["presets"]:
            assert p["title"] and p["desc"] and p["detail"]
            assert set(p["flags"]) == {
                "auto_approve_read_only", "auto_approve_file_ops", "auto_approve_shell"
            }

    def test_post_strict_applies_flags_and_persists(self, client, isolated_settings):
        sm, fake_file = isolated_settings
        r = client.post("/api/safety/setup", json={"level": "strict"})
        assert r.status_code == 200
        applied = r.json()["applied"]
        assert applied["safety_level"] == "strict"
        assert applied["safety_level_configured"] is True
        # 严格档：只读放行，写文件和 shell 都要问
        assert applied["auto_approve_read_only"] is True
        assert applied["auto_approve_file_ops"] is False
        assert applied["auto_approve_shell"] is False

        # 内存生效
        assert sm.settings.safety_level == "strict"
        assert sm.settings.auto_approve_shell is False

        # 落盘生效（且落在临时文件里，没碰真实配置）
        on_disk = json.loads(fake_file.read_text(encoding="utf-8"))
        assert on_disk["safety_level"] == "strict"
        assert on_disk["safety_level_configured"] is True

        # 再查就是"已配置"
        assert client.get("/api/safety/setup").json()["configured"] is True

    def test_post_relaxed_opens_shell(self, client, isolated_settings):
        sm, _ = isolated_settings
        r = client.post("/api/safety/setup", json={"level": "relaxed"})
        assert r.status_code == 200
        assert sm.settings.auto_approve_shell is True
        assert sm.settings.auto_approve_file_ops is True

    def test_post_rejects_unknown_level(self, client, isolated_settings):
        sm, fake_file = isolated_settings
        r = client.post("/api/safety/setup", json={"level": "yolo"})
        assert r.status_code == 400
        # 非法值不能留下任何痕迹
        assert not fake_file.exists()
        assert sm.settings.safety_level_configured is False

    def test_later_settings_save_keeps_configured_flag(self, client, isolated_settings):
        """前端之后保存普通设置时不带 configured 字段，不能把标记刷掉。"""
        sm, _ = isolated_settings
        client.post("/api/safety/setup", json={"level": "normal"})
        r = client.post("/api/settings", json={"auto_approve_shell": False})
        assert r.status_code == 200
        assert sm.settings.safety_level_configured is True
        assert client.get("/api/safety/setup").json()["configured"] is True
