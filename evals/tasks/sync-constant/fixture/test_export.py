from export import export_rows


def test_uses_config_size():
    rows = list(range(1, 31))
    assert len(export_rows(rows)) == 12


def test_keeps_order():
    rows = list(range(1, 31))
    assert export_rows(rows)[:3] == [1, 2, 3]
