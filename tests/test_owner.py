import pytest

from server.owner import OwnerLock, owners_only


class State:
    def __init__(self):
        self.data = {}

    def save(self):
        pass


def test_which_requests_are_the_owners():
    for method, path in [("GET", "/api/mac"), ("POST", "/api/mac/clean"), ("POST", "/api/backups/restore"), ("POST", "/api/settings"), ("POST", "/api/settings/tv"),
                         ("DELETE", "/api/mybot"), ("POST", "/api/download-settings"), ("GET", "/api/invites/shares"), ("POST", "/api/invites/key"), ("DELETE", "/api/invites/shares/5"),
                         ("GET", "/api/channels/-100/check"), ("POST", "/api/owner"), ("DELETE", "/api/owner")]:
        assert owners_only(method, path), (method, path)
    for method, path in [("GET", "/api/settings"), ("GET", "/api/mybot"), ("POST", "/api/mybot/link"), ("POST", "/api/invites"), ("GET", "/api/invites"), ("GET", "/api/channels"),
                         ("GET", "/api/owner"), ("POST", "/api/owner/unlock"), ("POST", "/api/prefs"), ("POST", "/api/downloads"), ("GET", "/api/machine"), ("POST", "/api/fixes")]:
        assert not owners_only(method, path), (method, path)


def test_the_code_opens_once_for_each_device():
    lock = OwnerLock(State())
    assert not lock.locked and not lock.opened("x") and lock.unlock("1234") is None
    token = lock.set("1234")
    assert lock.locked and lock.opened(token) and lock.unlock(" 1234 ") == token
    assert lock.unlock("1235") is None and not lock.opened(None) and not lock.opened("1234")
    assert "1234" not in [lock.data[k] for k in lock.data] and token not in lock.data.values()
    new = lock.set("abcd")
    assert lock.opened(new) and not lock.opened(token)  # Another code: the other devices type it again.
    lock.clear()
    assert not lock.locked and not lock.opened(new)


def test_short_codes_and_guessing():
    lock = OwnerLock(State())
    with pytest.raises(ValueError):
        lock.set(" 12 ")
    lock.set("1234")
    for _ in range(5):
        assert lock.unlock("0000") is None
    assert lock.wait() > 0 and lock.unlock("1234") is None
