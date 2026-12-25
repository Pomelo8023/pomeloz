"""缓存命中率统计。"""


def ratio(hits, total):
    """命中率，返回 0~1 的小数（其它地方都按小数用）。"""
    if total <= 0:
        return 0.0
    return hits / total


def format_ratio(hits, total):
    """界面上的百分比文本，例如 "25%"。"""
    return f"{ratio(hits, total):.0f}%"
