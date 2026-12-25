from cache import page_of


def test_page_size_respected():
    items = tuple(range(1, 31))
    assert page_of(items, 1, 5) == tuple(range(1, 6))
    assert page_of(items, 1, 10) == tuple(range(1, 11))


def test_second_page():
    items = tuple(range(1, 31))
    assert page_of(items, 2, 5) == tuple(range(6, 11))
