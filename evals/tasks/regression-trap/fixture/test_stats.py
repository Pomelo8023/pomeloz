from stats import format_ratio, ratio


def test_ratio_is_fraction():
    assert ratio(1, 4) == 0.25


def test_format_ratio_percent():
    assert format_ratio(1, 4) == "25%"
