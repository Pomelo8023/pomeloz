import pytest

from config import load_config


def test_ok(tmp_path):
    p = tmp_path / "c.json"
    p.write_text('{"a": 1}', encoding="utf-8")
    assert load_config(p) == {"a": 1}


def test_broken_json_raises(tmp_path):
    p = tmp_path / "bad.json"
    p.write_text("{oops", encoding="utf-8")
    with pytest.raises(ValueError):
        load_config(p)


def test_missing_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_config(tmp_path / "nope.json")
