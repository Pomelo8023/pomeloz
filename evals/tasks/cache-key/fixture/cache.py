from functools import lru_cache


@lru_cache(maxsize=128)
def build_page(items, page=1):
    """按页切分，page 从 1 开始。"""
    size = 10
    start = (page - 1) * size
    return tuple(items[start:start + size])


def page_of(items, page, page_size):
    """按调用方给的 page_size 切分。"""
    return build_page(items, page, page_size)
