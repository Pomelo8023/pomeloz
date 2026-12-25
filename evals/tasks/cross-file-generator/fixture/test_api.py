from api import recent_users, count_users


def test_recent_users_is_list():
    got = recent_users(2)
    assert isinstance(got, list)
    assert [u["id"] for u in got] == [2, 1]


def test_count_users():
    assert count_users() == 3
