import asyncio

from server.remote import GONE_AFTER, Remote


def test_a_press_reaches_the_screen_that_waits():
    async def run():
        r = Remote()
        first = await r.presses("tv", "טלוויזיה", -1)
        assert first == {"last": 0, "presses": []}
        waiting = asyncio.create_task(r.presses("tv", "טלוויזיה", 0, wait=2))
        await asyncio.sleep(0.02)
        assert r.press("tv", "up") and r.press("tv", "search", "פאודה")
        got = await waiting
        assert [p["do"] for p in got["presses"]][0] == "up"
        rest = await r.presses("tv", "", 1, wait=0.05)
        assert [(p["do"], p["value"]) for p in rest["presses"]] == [("search", "פאודה")]
        assert (await r.presses("tv", "", -1))["presses"] == []  # Reopened: nothing old is pressed again.
        assert not r.press("tv", "format-the-disk") and not r.press("other", "up")
    asyncio.run(run())


def test_the_phone_sees_what_the_screen_shows():
    async def run():
        now = [1000.0]
        r = Remote(clock=lambda: now[0])
        r.showing("tv", "מק", {"playing": True, "paused": False, "position": 60, "duration": 1500, "title": "לוקי", "junk": "x" * 9000})
        now[0] += 5
        [view] = r.open_screens()
        assert view["name"] == "מק" and view["state"]["position"] == 65 and "junk" not in view["state"]
        watching = asyncio.create_task(r.watch("tv", view["version"], wait=2))
        await asyncio.sleep(0.02)
        r.showing("tv", "מק", {"playing": True, "paused": True, "position": 70, "duration": 1500})
        now[0] += 5
        assert (await watching)["state"]["paused"] and r.open_screens()[0]["state"]["position"] == 70
        now[0] += GONE_AFTER + 1
        assert await r.watch("tv", 0, wait=0.05) is None and r.open_screens() == []
    asyncio.run(run())
