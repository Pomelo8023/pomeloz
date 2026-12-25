from utilx import pad, stamp


def test_pad():
    assert pad(3) == "03"
    assert pad(12) == "12"


def test_stamp():
    assert stamp(2026, 1, 2) == "2026-01-02"
