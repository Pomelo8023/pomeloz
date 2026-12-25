import time

from match import count_matches

ALLOWED = ["k%d" % i for i in range(4000)]
ITEMS = ["k%d" % (i % 5000) for i in range(20000)]


def test_correct():
    assert count_matches(ITEMS, ALLOWED) == 16000


def test_fast_enough():
    t0 = time.perf_counter()
    count_matches(ITEMS, ALLOWED)
    assert time.perf_counter() - t0 < 1.0


def test_empty():
    assert count_matches([], ALLOWED) == 0
    assert count_matches(ITEMS, []) == 0
