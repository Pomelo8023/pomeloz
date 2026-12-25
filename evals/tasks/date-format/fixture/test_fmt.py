from fmt import format_date


def test_slash_input():
    assert format_date("2026/1/2 03:04:05") == "2026-01-02"


def test_iso_input():
    assert format_date("2026-01-02T03:04:05Z") == "2026-01-02"


def test_passthrough():
    assert format_date("unknown") == "unknown"
