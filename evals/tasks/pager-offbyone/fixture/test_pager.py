from pager import slice_page
from api import first_page


def test_first_page_with_1():
    assert slice_page(list(range(1, 26)), 1, 10) == list(range(1, 11))


def test_second_page():
    assert slice_page(list(range(1, 26)), 2, 10) == list(range(11, 21))


def test_first_page_with_0():
    assert first_page(list(range(1, 26)), 10)["items"] == list(range(1, 11))
