from store import all_items

DEFAULT_SIZE = 20
MAX_SIZE = 100


def list_items(page=1, size=None):
    """返回一页数据。"""
    return all_items()
