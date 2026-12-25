def median(nums):
    """中位数；偶数个取中间两个的平均。"""
    s = sorted(nums)
    n = len(s)
    if n == 0:
        raise ValueError("empty")
    mid = n // 2
    if n % 2:
        return s[mid]
    return (s[mid - 1] + s[mid]) / 2
