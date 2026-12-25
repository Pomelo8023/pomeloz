"""启动对账：磁盘上残留的 running 任务要标成 interrupted。"""
import json

from backend.agent.main_agent import MainAgent
from backend.config.settings import settings


def _write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def test_reconcile_marks_running_as_interrupted(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    _write(tasks / "run.json", {"id": "run", "status": "running", "updated_at": 100})
    _write(tasks / "done.json", {"id": "done", "status": "completed", "updated_at": 200})

    assert MainAgent.reconcile_orphan_tasks() == 1

    run = json.loads((tasks / "run.json").read_text(encoding="utf-8"))
    assert run["status"] == "interrupted"
    # 不能动时间戳，否则重启会把历史顺序打乱
    assert run["updated_at"] == 100
    assert json.loads((tasks / "done.json").read_text(encoding="utf-8"))["status"] == "completed"


def test_reconcile_noop_without_tasks_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    assert MainAgent.reconcile_orphan_tasks() == 0
