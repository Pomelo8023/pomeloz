def count_matches(items, allowed):
    """统计 items 里有多少个值出现在 allowed 里。"""
    n = 0
    for x in items:
        if x in allowed:
            n += 1
    return n
