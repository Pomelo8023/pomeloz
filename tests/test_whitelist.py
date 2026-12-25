"""白名单（允许目录）相关测试，对应当前 SafetyManager 的真实接口。"""
import pytest

from backend.safety.whitelist import SafetyManager


@pytest.fixture
def manager(tmp_path, monkeypatch):
    m = SafetyManager()
    monkeypatch.setattr(m, "_save_config", lambda: None)
    m.allowed_dirs = []
    return m


class TestAllowedDirs:
    def test_add_and_list(self, manager, tmp_path):
        target = tmp_path / "proj"
        target.mkdir()
        manager.add_allowed_dir(str(target))
        assert str(target.resolve()).lower() in [d.lower() for d in manager.get_allowed_dirs()]

    def test_path_inside_allowed(self, manager, tmp_path):
        target = tmp_path / "proj"
        target.mkdir()
        manager.add_allowed_dir(str(target))
        assert manager.is_path_allowed(target / "a" / "b.txt") is True

    def test_path_outside_denied(self, manager, tmp_path):
        target = tmp_path / "proj"
        target.mkdir()
        manager.add_allowed_dir(str(target))
        assert manager.is_path_allowed(tmp_path / "other" / "x.txt") is False

    def test_project_path_grants_access(self, manager, tmp_path):
        proj = tmp_path / "p2"
        proj.mkdir()
        assert manager.is_path_allowed(proj / "main.py", project_path=proj) is True

    def test_remove(self, manager, tmp_path):
        target = tmp_path / "proj"
        target.mkdir()
        manager.add_allowed_dir(str(target))
        manager.remove_allowed_dir(str(target))
        assert str(target.resolve()).lower() not in [d.lower() for d in manager.get_allowed_dirs()]

    def test_assert_raises(self, manager, tmp_path):
        with pytest.raises(Exception):
            manager.assert_path_allowed(tmp_path / "nope.txt")

    def test_path_traversal_normalized(self, manager, tmp_path):
        target = tmp_path / "proj"
        target.mkdir()
        manager.add_allowed_dir(str(target))
        assert manager.is_path_allowed(str(target / ".." / "escape.txt")) is False