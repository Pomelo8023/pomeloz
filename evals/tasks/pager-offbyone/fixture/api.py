"""对外接口：首屏调用方传 0。"""
from pager import slice_page


def first_page(items, size=10):
    return {"items": slice_page(items, 0, size)}
