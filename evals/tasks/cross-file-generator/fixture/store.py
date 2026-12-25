USERS = [
    {"id": 1, "seen": 3},
    {"id": 2, "seen": 9},
    {"id": 3, "seen": 1},
]


def iter_users():
    for u in USERS:
        yield u
