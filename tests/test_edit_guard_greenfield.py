import asyncio
from pathlib import Path
from backend.agent.discipline import EditGuard, CHANGE_BUDGET


def test_new_file_segmented_edits_not_counted_as_old_file_budget(tmp_path):
    g = EditGuard("t1")
    f = tmp_path / "index.html"
    g.note_edit(f, "", "\n".join("x" + str(i) for i in range(300)), existed=False)
    # 后续 6 次分段 edit_file 调用方传 existed=True，也不应计入旧文件改动预算
    for _ in range(6):
        g.note_edit(f, "\n".join("a" + str(i) for i in range(40)), "\n".join("b" + str(i) for i in range(100)), existed=True)
    assert g.changed_lines == 0
    g.changed_lines = CHANGE_BUDGET + 50  # 就算别的旧文件超了预算
    assert g.refuse_reason(f) is None


def test_old_file_budget_still_blocks_old_file(tmp_path):
    g = EditGuard("t2")
    old = tmp_path / "legacy.py"
    newf = tmp_path / "new_game.html"
    g.note_edit(old, "", "\n".join("line" + str(i) for i in range(250)), existed=True)
    g.note_edit(newf, "", "hello", existed=False)
    assert g.refuse_reason(old) is not None
    assert g.refuse_reason(newf) is None


def test_seed_created_from_manifest_restores_after_restart(tmp_path, monkeypatch):
    f = tmp_path / "index.html"
    from backend.agent import checkpoints
    monkeypatch.setattr(checkpoints, "_load_rollback_manifest", lambda tid: {
        "entries": {
            "k1": {"path": str(f), "existed": False, "status": "ok"},
            "k2": {"path": str(tmp_path / "old.py"), "existed": True, "status": "ok"},
        }
    })
    g = EditGuard("task-resume")
    assert g.seed_created_from_manifest() == 1
    assert str(f).lower() in g.created_paths
    assert str(tmp_path / "old.py").lower() not in g.created_paths
    g.changed_lines = CHANGE_BUDGET + 10
    assert g.refuse_reason(f) is None
