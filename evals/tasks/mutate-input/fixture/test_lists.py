from lists import sort_desc, top3


def test_does_not_mutate():
    src = [3, 1, 2]
    assert sort_desc(src) == [3, 2, 1]
    assert src == [3, 1, 2]


def test_empty():
    assert sort_desc([]) == []


def test_top3():
    src = [5, 1, 4, 2, 3]
    assert top3(src) == [5, 4, 3]
    assert src == [5, 1, 4, 2, 3]
