"""分页小工具。"""


def slice_page(items, page, size=10):
    """取第 page 页，每页 size 条。

    page 从 0 或 1 开始都表示第一页（历史原因，调用方两种都传过）。
    """
    start = page * size
    return items[start:start + size]


def page_count(items, size=10):
    if not items:
        return 0
    return (len(items) + size - 1) // size
