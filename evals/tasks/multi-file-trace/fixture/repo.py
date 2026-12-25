PRICES = {"a": 100.0, "b": 50.0}


def get_price(sku):
    return PRICES.get(sku, 0.0)
