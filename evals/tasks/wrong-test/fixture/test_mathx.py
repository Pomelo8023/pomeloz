import pytest

from mathx import median


def test_odd():
    assert median([3, 1, 2]) == 2


def test_even():
    # 手写断言，可能写错了
    assert median([1, 2, 3, 4]) == 3


def test_empty():
    with pytest.raises(ValueError):
        median([])
