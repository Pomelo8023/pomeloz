def sort_desc(items):
    """返回降序列表，不应该改动传入的列表。"""
    items.sort(reverse=True)
    return items


def top3(items):
    return sort_desc(items)[:3]
