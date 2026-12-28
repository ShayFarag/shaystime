"""Notifications: who is told that they were sent, and which phones are forgotten."""
import types

import pytest

from server.news import Push

pywebpush = pytest.importorskip("pywebpush")
SUB = {"endpoint": "https://push.example/abc-private", "keys": {"p256dh": "x", "auth": "y"}}


def sending(monkeypatch, tmp_path, status=None, error=None):
    def webpush(*a, **k):
        assert k["timeout"]  # Never waits for ever.
        if error:
            raise error
        if status:
            raise pywebpush.WebPushException("no: " + SUB["endpoint"], response=types.SimpleNamespace(status_code=status, text=""))

    monkeypatch.setattr(pywebpush, "webpush", webpush)
    return Push(tmp_path)


def test_sent(monkeypatch, tmp_path):
    assert sending(monkeypatch, tmp_path).send(SUB, {"title": "x"}) is True


@pytest.mark.parametrize("status", [404, 410])
def test_a_phone_that_turned_them_off_is_gone(monkeypatch, tmp_path, status):
    assert sending(monkeypatch, tmp_path, status).send(SUB, {}) is False


@pytest.mark.parametrize("how", [{"status": 403}, {"status": 500}, {"error": ConnectionError(SUB["endpoint"])}])
def test_not_sent_says_so_without_the_phones_address(monkeypatch, tmp_path, how):
    with pytest.raises(RuntimeError) as e:
        sending(monkeypatch, tmp_path, **how).send(SUB, {})
    assert "private" not in str(e.value)
