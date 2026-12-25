from pipeline import normalize_tags


def test_keeps_original_order():
    assert normalize_tags(["b", "a", "b", "c"]) == ["b", "a", "c"]


def test_empty():
    assert normalize_tags([]) == []
