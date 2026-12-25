from repo import get_price


def final_price(sku, percent_off):
    """percent_off 是 0-100 的百分数，比如 10 表示打 9 折。"""
    base = get_price(sku)
    return base * (1 - percent_off)
