from api import list_items


def test_default_size():
    got = list_items()
    assert len(got["items"]) == 20
    assert got["total"] == 50
    assert got["page"] == 1
    assert got["size"] == 20


def test_second_page():
    got = list_items(page=2, size=15)
    assert len(got["items"]) == 15
    assert got["items"][0]["id"] == 16


def test_size_clamped():
    assert list_items(size=500)["size"] == 100
    assert list_items(size=0)["size"] == 1
    assert len(list_items(size=500)["items"]) == 50


def test_last_page_short():
    assert len(list_items(page=3)["items"]) == 10
