from tags import add_tag


def test_no_state_leak():
    assert add_tag("a") == ["a"]
    assert add_tag("b") == ["b"]


def test_with_existing():
    base = ["x"]
    assert add_tag("y", base) == ["x", "y"]
