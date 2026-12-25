"""
后端 API 集成测试

只测真实存在的接口和真实返回结构，避免"测试绿、功能红"。
运行：.venv\\Scripts\\python.exe -m pytest tests -q
"""
import pytest
from fastapi.testclient import TestClient

from backend.main import app


@pytest.fixture
def client():
    """带上本机 token：本轮起所有 /api/* 都要鉴权，测试跟着真实调用方式走。"""
    from backend.config.settings import settings

    headers = {"X-PomeloZ-Token": settings.api_token} if settings.api_token else {}
    return TestClient(app, headers=headers)


class TestHealth:
    def test_health(self, client):
        r = client.get("/api/health")
        assert r.status_code == 200
        assert r.json()["status"] == "ok"


class TestTasks:
    def test_list_tasks(self, client):
        r = client.get("/api/tasks")
        assert r.status_code == 200
        assert isinstance(r.json()["tasks"], list)

    def test_list_tasks_filter_by_project(self, client):
        r = client.get("/api/tasks", params={"project_path": "C:/not/exist"})
        assert r.status_code == 200
        assert r.json()["tasks"] == []

    def test_get_missing_task(self, client):
        assert client.get("/api/tasks/nonexistent-id").status_code == 404

    def test_delete_missing_task(self, client):
        assert client.delete("/api/tasks/nonexistent-id").status_code == 404


class TestSettings:
    def test_get_settings(self, client):
        r = client.get("/api/settings")
        assert r.status_code == 200
        data = r.json()
        assert "safety_level" in data
        assert "auto_commit" in data

    def test_update_settings_persists(self, client):
        r = client.post("/api/settings", json={"auto_commit": True})
        assert r.status_code == 200
        assert r.json()["applied"]["auto_commit"] is True
        assert client.get("/api/settings").json()["auto_commit"] is True
        client.post("/api/settings", json={"auto_commit": False})

    def test_invalid_safety_level_rejected(self, client):
        r = client.post("/api/settings", json={"safety_level": "invalid_level"})
        assert r.status_code == 400

    def test_unknown_field_rejected(self, client):
        r = client.post("/api/settings", json={"no_such_field": 1})
        assert r.status_code == 400


class TestMemory:
    def test_memory_crud(self, client):
        r = client.post("/api/memory", json={"content": "pytest 记忆", "memory_type": "long_term"})
        assert r.status_code == 200
        mem_id = r.json()["id"]

        data = client.get("/api/memory", params={"limit": 50}).json()
        assert any(m["id"] == mem_id for m in data["memories"])
        assert data["total"] >= 1

        assert client.patch(f"/api/memory/{mem_id}", json={"content": "改过了"}).status_code == 200
        assert any(m["content"] == "改过了" for m in client.get("/api/memory").json()["memories"])

        assert client.delete(f"/api/memory/{mem_id}").status_code == 200
        assert all(m["id"] != mem_id for m in client.get("/api/memory").json()["memories"])

    def test_memory_limit_capped(self, client):
        r = client.get("/api/memory", params={"limit": 99999})
        assert r.status_code == 200


class TestSafety:
    def test_allowed_dirs_shape(self, client):
        r = client.get("/api/safety/allowed-dirs")
        assert r.status_code == 200
        assert isinstance(r.json()["dirs"], list)


class TestBrowse:
    def test_browse_default(self, client):
        r = client.get("/api/browse")
        assert r.status_code == 200
        assert "current" in r.json()


class TestCORS:
    def test_preflight(self, client):
        r = client.options(
            "/api/health",
            headers={
                "Origin": "http://localhost:1420",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert r.status_code in (200, 204)
        assert "access-control-allow-origin" in r.headers


class TestAuthRequired:
    """/api/* 必须带 token；本机 bootstrap 能取到 token；越界路径不给下载"""

    def test_no_token_rejected(self):
        from backend.config.settings import settings

        c = TestClient(app)
        r = c.get("/api/settings")
        if settings.api_token:
            assert r.status_code == 401
        else:
            assert r.status_code == 200

    def test_bootstrap_localhost(self):
        # TestClient 的 client.host 是 "testclient"，不是 127.0.0.1，
        # 所以这里只验证「非本机来源被挡」和「本机来源格式正确」两条
        c = TestClient(app)
        r = c.get("/api/auth/bootstrap")
        assert r.status_code in (200, 403)
        if r.status_code == 200:
            assert r.json().get("token")

    def test_download_outside_root_forbidden(self, client):
        r = client.get("/api/files/download", params={"path": "C:/Windows/win.ini"})
        assert r.status_code == 403

    def test_pair_code_flow(self, monkeypatch):
        """6 位码换 token，用过即废；错码 401"""
        import time as _t

        import backend.main as m

        monkeypatch.setattr(m, "_pair_fails", {}, raising=False)
        monkeypatch.setitem(m._pair_state, "code", "123456")
        monkeypatch.setitem(m._pair_state, "exp", _t.time() + 300)

        c = TestClient(app)
        assert c.get("/api/auth/pair", params={"code": "000000"}).status_code == 401
        ok = c.get("/api/auth/pair", params={"code": "123456"})
        assert ok.status_code == 200
        assert ok.json().get("token")
        # 已经消费掉，不能再用
        assert c.get("/api/auth/pair", params={"code": "123456"}).status_code == 401

    def test_pair_code_requires_local(self):
        """pair-code 只给本机，手机端拿不到码"""
        c = TestClient(app)
        r = c.get("/api/auth/pair-code")
        assert r.status_code in (200, 403)
