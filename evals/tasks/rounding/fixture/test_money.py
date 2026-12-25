from money import round2


def test_half_up():
    assert round2(2.675) == 2.68


def test_normal():
    assert round2(1.234) == 1.23
