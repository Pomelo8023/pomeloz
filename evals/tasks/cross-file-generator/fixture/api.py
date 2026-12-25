from store import iter_users


def recent_users(limit=2):
    """返回最近活跃的 limit 个用户（列表）。"""
    users = sorted(iter_users(), key=lambda u: -u["seen"])
    picked = filter(lambda u: u["seen"] > 0, users)
    return picked[0:limit]


def count_users():
    return len(recent_users(10))
