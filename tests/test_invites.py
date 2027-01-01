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


def run(coro):
    return asyncio.run(coro)


def test_owner_invites_at_once_without_telegram():
    inv, state, tg, calls = setup()
    state.data["tailscale"]["key"] = KEY
    item = run(inv.request_invite("dana@gmail.com", "שי", owner=True))
    assert item["status"] == "approved" and item["url"].startswith("https://login.tailscale.com")
    assert not any("בקשת הזמנה" in text for text, _ in tg.sent)  # Not asked: he is the owner.


def test_owner_answers_in_the_app():
    inv, state, tg, calls = setup()
    state.data["tailscale"]["key"] = KEY
    item = run(inv.request_invite("dana@gmail.com", "ספיר"))
    assert item["status"] == "pending"
    assert run(inv.answer_in_app(item["id"], True))
    assert item["status"] == "approved"
    assert not run(inv.answer_in_app(item["id"], True))  # Only once.


def test_owner_key_is_kept_at_once_and_its_days_counted():
    inv, state, tg, calls = setup()
    run(inv.request_key(KEY, "שי", owner=True))
    assert inv.key == KEY and inv.key_days_left == 90
    state.data["tailscale"]["key_at"] -= 85 * 86400
    run(inv.remind_key())
    assert "יפוג בעוד 5 ימים" in tg.sent[-1][0]
    sent = len(tg.sent)
    run(inv.remind_key())
    assert len(tg.sent) == sent  # Once a stage.


def test_oauth_client_is_traded_for_a_token():
    seen = []

    def handle(request):
        seen.append((request.url.path, request.headers.get("authorization"), request.content.decode()))
        if request.url.path.endswith("/oauth/token"):
            return httpx.Response(200, json={"access_token": "tok123", "expires_in": 3600})
        if request.url.path.endswith("/devices"):
            return httpx.Response(200, json={"devices": []})
        return httpx.Response(404)

    ts = Tailscale(httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    secret = "tskey-client-kAbCd1234-SECRETsecret123"
    run(ts.check(secret))
    run(ts.check(secret))
    assert seen[0][0].endswith("/oauth/token") and "client_id=kAbCd1234" in seen[0][2]
    assert [s for s in seen if s[0].endswith("/oauth/token")].__len__() == 1  # The token is kept.
    assert seen[1][1] == "Bearer tok123"


def test_shares_and_revoke():
    calls = []

    def handle(request):
        calls.append((request.method, request.url.path))
        if request.url.path.endswith("/devices"):
            return httpx.Response(200, json={"devices": [{"nodeId": "nMac", "name": "shays-mac-mini.tail1.ts.net", "hostname": "shays-mac-mini"}]})
        if request.url.path.endswith("/device-invites") and request.method == "GET":
            return httpx.Response(200, json=[{"id": "i1", "email": "dana@gmail.com", "accepted": True, "acceptedBy": {"loginName": "dana@gmail.com"}}])
        if request.method == "DELETE":
            return httpx.Response(200)
        return httpx.Response(404)

    ts = Tailscale(httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    got = run(ts.shares(KEY, "shays-mac-mini.tail1.ts.net"))
    assert got == [{"id": "i1", "email": "dana@gmail.com", "accepted": True, "login": "dana@gmail.com", "created": ""}]
    run(ts.revoke(KEY, "i1"))
    assert ("DELETE", "/api/v2/device-invites/i1") in calls


def test_an_unclear_yes_asks_each_request_again_and_a_reply_to_either_copy_answers():
    inv, state, tg, calls = setup()
    run(inv.request_invite("dana@gmail.com", "ספיר"))
    run(inv.request_key(KEY, "ספיר"))
    first = inv.items[1]["msg"]
    run(inv.on_owner_message("כן", None))  # Two wait: nothing approved, but the owner is told.
    assert not inv.key and inv.items[0]["status"] == "pending"
    assert "לא ברור" in tg.sent[-3][0] and "🔑" in tg.sent[-1][0] and "📨" in tg.sent[-2][0]
    assert KEY not in tg.sent[-1][0]
    run(inv.on_owner_message("כן", first))  # The old copy of the key question still counts.
    assert inv.key == KEY


def test_invite_approved_while_the_key_waits_asks_for_the_key_next():
    inv, state, tg, calls = setup()
    run(inv.request_key(KEY, "שי"))
    run(inv.request_invite("ron@gmail.com", "שי"))
    run(inv.on_owner_message("כן", inv.items[1]["msg"]))
    assert inv.items[1]["status"] == "waiting_key"
    assert "🔑" in tg.sent[-1][0] and inv.items[0]["msg"] == 100 + len(tg.sent)
    run(inv.on_owner_message("כן", None))  # Only the key waits now: a plain yes is enough.
    assert inv.key == KEY and inv.items[1]["status"] == "approved"


def test_the_owner_sees_the_waiting_key_to_approve_it_in_the_app():
    inv, state, tg, calls = setup()
    run(inv.request_key(KEY, "שי"))
    assert inv.public()["key_id"] is None and inv.public(owner=True)["key_id"] == inv.items[0]["id"]
    run(inv.answer_in_app(inv.items[0]["id"], True))
    assert inv.key == KEY


def test_the_guest_gets_both_kinds_of_phones():
    from server.invites import guest_message
    text = guest_message("https://login.tailscale.com/x", "mac.tail1.ts.net")
    assert "apps.apple.com" in text and "play.google.com" in text and "https://mac.tail1.ts.net" in text and "התקנה" in text
