"""分页小工具。"""


def slice_page(items, page, size=10):
    start = page * size
    return items[start:start + size]
