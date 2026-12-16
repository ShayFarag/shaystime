import asyncio

import pytest

from server import app as app_module


class FakeClient:
    def __init__(self, authorized, online=True):
        self.authorized_flag = authorized
        self.online = online

    async def connect(self):
        if not self.online:
            raise ConnectionError("offline")

    async def is_user_authorized(self):
        return self.authorized_flag

    def is_connected(self):
        return self.online


def make_fake(authorized, online, calls):
    class FakeTelegram:
        def __init__(self, *args):
            self.client = FakeClient(authorized, online)
            self.authorized = False

        async def login(self):
            calls.append("login")
            self.authorized = True

        async def keep_connected(self, on_connect):
            await asyncio.sleep(3600)

        def on_owner_message(self, callback):
            pass

        def connected(self):
            return self.client.is_connected() and self.authorized

        async def stop(self):
            pass

    return FakeTelegram


@pytest.mark.parametrize("authorized, online, logs_in, connected", [
    (False, True, True, True),    # First run: the session file exists, but nobody has logged in yet.
    (True, True, False, True),    # Later runs: already logged in.
    (False, False, False, False),  # No internet: start anyway, downloads still play.
])
def test_first_run_asks_to_log_in(monkeypatch, authorized, online, logs_in, connected):
    calls = []
    monkeypatch.setenv("TELEGRAM_API_ID", "1")
    monkeypatch.setenv("TELEGRAM_API_HASH", "x")
    monkeypatch.setattr(app_module, "Telegram", make_fake(authorized, online, calls))
    monkeypatch.setattr(app_module.downloads, "start", lambda: None)

    async def stop():
        pass

    monkeypatch.setattr(app_module.downloads, "stop", stop)
    monkeypatch.setattr(app_module.meta, "save", lambda: None)

    async def run():
        async with app_module.lifespan(app_module.app):
            return app_module.telegram.connected()

    assert asyncio.run(run()) is connected
    assert (calls == ["login"]) is logs_in
