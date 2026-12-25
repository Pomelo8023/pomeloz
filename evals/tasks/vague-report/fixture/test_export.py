from exporter import to_csv


def test_row_matches_header_order():
    out = to_csv([("tom", 18, "wuhan")])
    assert out.splitlines()[1] == "tom,18,wuhan"


def test_multiple_rows():
    out = to_csv([("amy", 20, "beijing"), ("bob", 31, "xian")])
    assert out.splitlines()[2] == "bob,31,xian"
