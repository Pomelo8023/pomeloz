from parse import extract_number


def test_first_number_only():
    assert extract_number("a1b22") == 1


def test_no_number():
    assert extract_number("abc") is None


def test_leading_spaces():
    assert extract_number(" 42 ") == 42
