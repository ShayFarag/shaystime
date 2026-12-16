import asyncio
import json

import httpx

from server.invites import Invites, Tailscale, answer_of, valid_email

KEY = "tskey-api-kAbC123def-XYZ0123456789"


class State:
    def __init__(self):
        self.data = {}
        self.saved = 0

    def save(self):
        self.saved += 1


class FakeTelegram:
    def __init__(self, online=True):
        self.sent = []
        self.online = online

    def connected(self):
        return self.online

    async def tell_owner(self, text, reply_to=None):
        self.sent.append((text, reply_to))
        return 100 + len(self.sent)


def fake_tailscale(calls, devices=None, status=200):
    devices = devices if devices is not None else [
        {"id": "1", "nodeId": "nOther", "name": "phone.tail1.ts.net", "hostname": "phone"},
        {"id": "2", "nodeId": "nMac", "name": "shays-mac-mini.tail1.ts.net", "hostname": "shays-mac-mini"},
    ]

    def handle(request):
        calls.append((request.method, request.url.path, request.headers.get("authorization"),
                      json.loads(request.content) if request.content else None))
        if status != 200:
            return httpx.Response(status)
        if request.url.path.endswith("/devices"):
            return httpx.Response(200, json={"devices": devices})
        if request.url.path.endswith("/device-invites"):
            return httpx.Response(200, json=[{"id": "inv1", "inviteUrl": "https://login.tailscale.com/admin/invite/abc"}])
        return httpx.Response(404)

    return Tailscale(httpx.AsyncClient(transport=httpx.MockTransport(handle)))


def setup(**kw):
    calls = []
    state, tg = State(), FakeTelegram()
    inv = Invites(state, lambda: tg, fake_tailscale(calls, **kw))
    inv.remember_host("shays-mac-mini.tail1.ts.net:443")
    return inv, state, tg, calls


def run(coro):
    return asyncio.run(coro)


def test_answers():
    assert answer_of("כן") is True and answer_of(" כן! ") is True and answer_of("Yes") is True and answer_of("👍") is True
    assert answer_of("לא") is False and answer_of("no.") is False
    assert answer_of("כן אבל רק מחר") is None and answer_of("📨 בקשת הזמנה") is None and answer_of("") is None


def test_email():
    assert valid_email("dana@gmail.com") and not valid_email("dana") and not valid_email("a b@c.com")


def test_nothing_is_shared_before_the_owner_says_yes():
    inv, state, tg, calls = setup()
    state.data["tailscale"]["key"] = KEY
    run(inv.request_invite("Dana@Gmail.com", "ספיר"))
    item = inv.items[0]
    assert item["status"] == "pending" and item["email"] == "dana@gmail.com"
    assert "ספיר" in tg.sent[0][0] and "dana@gmail.com" in tg.sent[0][0]
    assert not any(c[1].endswith("/device-invites") for c in calls)
    # Some other note in Saved Messages does nothing.
    run(inv.on_owner_message("לקנות חלב", None))
    assert item["status"] == "pending"


def test_yes_as_a_reply_shares_only_the_mac():
    inv, state, tg, calls = setup()
    state.data["tailscale"]["key"] = KEY
    run(inv.request_invite("dana@gmail.com", "ספיר"))
    run(inv.on_owner_message("כן", item_msg := inv.items[0]["msg"]))
    item = inv.items[0]
    assert item["status"] == "approved" and item["url"].startswith("https://login.tailscale.com/")
    post = [c for c in calls if c[0] == "POST"][0]
    assert post[1] == "/api/v2/device/nMac/device-invites" and post[2] == f"Bearer {KEY}"
    assert post[3] == [{"email": "dana@gmail.com", "multiUse": False, "allowExitNode": False}]
    assert tg.sent[-1][1] == item_msg and "apps.apple.com" in tg.sent[-1][0] and "shays-mac-mini.tail1.ts.net" in tg.sent[-1][0]
    assert "key" not in json.dumps(inv.public()["items"])


def test_no_declines():
    inv, state, tg, calls = setup()
    state.data["tailscale"]["key"] = KEY
    run(inv.request_invite("dana@gmail.com", "ספיר"))
    run(inv.on_owner_message("לא", inv.items[0]["msg"]))
    assert inv.items[0]["status"] == "declined" and not [c for c in calls if c[0] == "POST"]


def test_a_reply_to_another_message_does_not_approve():
    inv, state, tg, calls = setup()
    state.data["tailscale"]["key"] = KEY
    run(inv.request_invite("a@x.com", "ספיר"))
    run(inv.request_invite("b@x.com", "ספיר"))
    run(inv.on_owner_message("כן", 999))
    run(inv.on_owner_message("כן", None))  # Two wait: a plain yes is unclear, so nothing.
    assert [i["status"] for i in inv.items] == ["pending", "pending"]
    run(inv.on_owner_message("כן", inv.items[1]["msg"]))
    assert [i["status"] for i in inv.items] == ["pending", "approved"]


def test_the_key_needs_the_owner_too_and_then_sends_waiting_invites():
    inv, state, tg, calls = setup()
    run(inv.request_invite("dana@gmail.com", "ספיר"))
    run(inv.on_owner_message("כן", inv.items[0]["msg"]))
    assert inv.items[0]["status"] == "waiting_key" and not inv.key
    run(inv.request_key(KEY, "ספיר"))
    assert not inv.key and inv.public()["key_pending"]
    assert KEY not in tg.sent[-1][0] and KEY[-4:] in tg.sent[-1][0]
    run(inv.on_owner_message("כן", inv.items[1]["msg"]))
    assert inv.key == KEY and inv.items[0]["status"] == "approved"


def test_bad_keys_are_refused():
    inv, state, tg, calls = setup()
    for bad in ("hello", "tskey-auth-abc1234567890"):
        try:
            run(inv.request_key(bad, "x"))
            assert False
        except ValueError as error:
            assert str(error) == "format"
    inv2, _, _, _ = setup(status=401)
    try:
        run(inv2.request_key(KEY, "x"))
        assert False
    except ValueError as error:
        assert str(error) == "rejected"


def test_an_expired_key_is_reported_in_telegram():
    inv, state, tg, calls = setup(status=401)
    state.data["tailscale"]["key"] = KEY
    run(inv.request_invite("dana@gmail.com", "ספיר"))
    run(inv.on_owner_message("כן", inv.items[0]["msg"]))
    assert inv.items[0]["status"] == "failed" and "מפתח" in inv.items[0]["error"] and "⚠️" in tg.sent[-1][0]


def test_telegram_offline_asks_nothing():
    calls = []
    state, tg = State(), FakeTelegram(online=False)
    inv = Invites(state, lambda: tg, fake_tailscale(calls))
    try:
        run(inv.request_invite("dana@gmail.com", "ספיר"))
        assert False
    except Exception as error:
        assert "טלגרם" in str(error)
    assert inv.items == []


def test_finds_the_mac_by_its_own_name_without_the_address(monkeypatch):
    import server.invites as mod
    monkeypatch.setattr(mod.socket, "gethostname", lambda: "Shays-Mac-mini.local")
    calls = []
    state, tg = State(), FakeTelegram()
    inv = Invites(state, lambda: tg, fake_tailscale(calls))
    state.data["tailscale"] = {"key": KEY}
    run(inv.request_invite("dana@gmail.com", "שי"))
    run(inv.on_owner_message("כן", None))
    assert inv.items[0]["status"] == "approved"
    assert any(c[1] == "/api/v2/device/nMac/device-invites" for c in calls)
