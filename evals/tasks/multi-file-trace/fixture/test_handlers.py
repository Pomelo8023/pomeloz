from handlers import handle_quote


def test_ten_percent_off():
    assert handle_quote({"sku": "a"})["price"] == 90.0


def test_half_off():
    assert handle_quote({"sku": "b", "off": 50})["price"] == 25.0


def test_zero_off():
    assert handle_quote({"sku": "b", "off": 0})["price"] == 50.0
