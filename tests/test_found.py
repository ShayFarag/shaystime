import time

from server.found import FRESH_SECONDS, Found


def video(id):
    return {"id": id, "title": "x"}


def test_remembers_searches_across_restarts_and_keeps_bot_results(tmp_path):
    store = tmp_path / "searches.json"
    found = Found(store)
    assert found.get("Spider Man") is None and found.stale("Spider Man")
    found.put("Spider Man", [video("1:1"), video("bot~b~1~1~AA")], bots=True)
    again = Found(store)  # After a restart.
    assert [v["id"] for v in again.get("  spider   man ")["videos"]] == ["1:1", "bot~b~1~1~AA"]
    assert not again.stale("spider man")
    # Asking only the chats again keeps what the bots found.
    again.put("spider man", [video("1:2")], bots=False)
    entry = again.get("spider man")
    assert entry["bots"] and {v["id"] for v in entry["videos"]} == {"1:2", "bot~b~1~1~AA"}
    entry["when"] = time.time() - FRESH_SECONDS - 1
    assert again.stale("spider man")
    assert {v["id"] for v in again.videos()} == {"1:2", "bot~b~1~1~AA"}


def test_a_new_bot_is_asked_about_old_searches(tmp_path):
    found = Found(tmp_path / "s.json")
    found.which = lambda: ["one"]
    found.put("Moana", [{"id": "bot~one~1"}], bots=True)
    assert found.asked_bots("moana")
    found = Found(tmp_path / "s.json")
    found.which = lambda: ["one", "two"]
    assert not found.asked_bots("moana")
    found.put("moana", [], bots=False)  # Only the chats were asked again.
    assert not found.asked_bots("moana") and found.get("moana")["videos"]
    found.put("moana", [{"id": "bot~two~1"}], bots=True)
    assert found.asked_bots("moana")
    del found.searches["moana"]["which"]  # Remembered before this was written down.
    assert not found.asked_bots("moana")
