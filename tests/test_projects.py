"""项目列表落盘接口：GET/PUT /api/projects，以及新增/改路径的后端白名单校验。"""
import json
import os

from fastapi.testclient import TestClient

from backend import main as main_mod
from backend.config.settings import settings
from backend.safety.whitelist import safety_manager

client = TestClient(main_mod.app)
H = {"X-PomeloZ-Token": settings.api_token}


def _use_tmp(monkeypatch, tmp_path):
    f = tmp_path / "projects.json"
    monkeypatch.setattr(main_mod, "_projects_file", lambda: f)
    # 测试中的项目目录都建在 tmp_path 下，并把项目根白名单收窄到 tmp_path
    monkeypatch.setattr(safety_manager, "project_roots", [tmp_path.resolve()])
    return f


def _mkdir(tmp_path, *names):
    out = []
    for n in names:
        d = tmp_path / n
        d.mkdir(parents=True, exist_ok=True)
        out.append(str(d))
    return out


def test_projects_empty_when_no_file(tmp_path, monkeypatch):
    _use_tmp(monkeypatch, tmp_path)
    r = client.get("/api/projects", headers=H)
    assert r.status_code == 200
    assert r.json() == {"projects": [], "current_project_id": ""}


def test_projects_roundtrip(tmp_path, monkeypatch):
    f = _use_tmp(monkeypatch, tmp_path)
    p1, p2 = _mkdir(tmp_path, "PomeloZ", "柚创")
    body = {
        "projects": [
            {"id": "a", "name": "PomeloZ", "path": p1, "createdAt": 1, "lastOpened": 2},
            {"id": "b", "name": "柚创", "path": p2, "createdAt": 3, "lastOpened": 4},
        ],
        "current_project_id": "b",
    }
    r = client.put("/api/projects", headers=H, json=body)
    assert r.status_code == 200 and r.json()["count"] == 2
    assert f.is_file()

    got = client.get("/api/projects", headers=H).json()
    assert [p["name"] for p in got["projects"]] == ["PomeloZ", "柚创"]
    assert got["current_project_id"] == "b"


def test_projects_drops_invalid_and_caps(tmp_path, monkeypatch):
    _use_tmp(monkeypatch, tmp_path)
    (p,) = _mkdir(tmp_path, "p0")
    items = [{"id": "x", "name": "", "path": p}]  # 缺 name
    items += [{"id": str(i), "name": f"p{i}", "path": p} for i in range(300)]
    r = client.put("/api/projects", headers=H, json={"projects": items, "current_project_id": ""})
    assert r.status_code == 200
    assert r.json()["count"] == 200


def test_projects_rejects_non_list(tmp_path, monkeypatch):
    _use_tmp(monkeypatch, tmp_path)
    r = client.put("/api/projects", headers=H, json={"projects": "oops"})
    assert r.status_code == 400


def test_projects_requires_token(tmp_path, monkeypatch):
    _use_tmp(monkeypatch, tmp_path)
    assert client.get("/api/projects").status_code == 401
    assert client.put("/api/projects", json={"projects": []}).status_code == 401


def test_projects_rejects_outside_root_and_bad_paths(tmp_path, monkeypatch):
    _use_tmp(monkeypatch, tmp_path)
    outside = str(tmp_path.parent)
    r = client.put("/api/projects", headers=H, json={
        "projects": [{"id": "x", "name": "outside", "path": outside}], "current_project_id": "x",
    })
    assert r.status_code == 400
    assert "允许的项目根目录" in (r.json().get("error") or r.json().get("detail") or "")

    # 不存在的目录、相对路径都应被拒；空路径沿用既有语义：丢弃该项
    for bad in (str(tmp_path / "does-not-exist"), "relative/dir"):
        r = client.put("/api/projects", headers=H, json={
            "projects": [{"id": "x", "name": "bad", "path": bad}], "current_project_id": "x",
        })
        assert r.status_code == 400
    r = client.put("/api/projects", headers=H, json={
        "projects": [{"id": "x", "name": "bad", "path": ""}], "current_project_id": "x",
    })
    assert r.status_code == 200 and r.json()["count"] == 0

    v = client.post("/api/projects/validate", headers=H, json={"path": outside})
    assert v.status_code == 400 and v.json().get("ok") is False


def test_projects_rejects_drive_root_on_windows(tmp_path, monkeypatch):
    if os.name != "nt":
        return
    _use_tmp(monkeypatch, tmp_path)
    r = client.put("/api/projects", headers=H, json={
        "projects": [{"id": "x", "name": "root", "path": "C:/"}], "current_project_id": "x",
    })
    assert r.status_code == 400


def test_projects_validate_accepts_allowed_dir(tmp_path, monkeypatch):
    _use_tmp(monkeypatch, tmp_path)
    (inside,) = _mkdir(tmp_path, "inside")
    r = client.post("/api/projects/validate", headers=H, json={"path": inside})
    assert r.status_code == 200 and r.json()["ok"] is True


def test_project_path_change_migrates_task_history(tmp_path, monkeypatch):
    """项目文件夹改名/搬家后，旧对话的 project_path 要跟着挪，否则历史看起来像丢了。"""
    f = _use_tmp(monkeypatch, tmp_path)
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    old_p, new_p = _mkdir(tmp_path, "old", "new")
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    task_file = tasks / "t1.json"
    task_file.write_text(
        json.dumps({"id": "t1", "status": "completed", "project_path": old_p, "updated_at": 1}),
        encoding="utf-8",
    )
    other = tasks / "t2.json"
    other.write_text(
        json.dumps({"id": "t2", "status": "completed", "project_path": "C:/other/Proj", "updated_at": 1}),
        encoding="utf-8",
    )
    f.write_text(
        json.dumps({"projects": [{"id": "a", "name": "Proj", "path": old_p}], "current_project_id": "a"}),
        encoding="utf-8",
    )

    r = client.put(
        "/api/projects",
        headers=H,
        json={"projects": [{"id": "a", "name": "Proj", "path": new_p}], "current_project_id": "a"},
    )
    assert r.status_code == 200
    assert json.loads(task_file.read_text(encoding="utf-8"))["project_path"] == new_p
    # 别的项目的记录不能被顺手改掉
    assert json.loads(other.read_text(encoding="utf-8"))["project_path"] == "C:/other/Proj"