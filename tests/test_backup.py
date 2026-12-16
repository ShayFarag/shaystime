import asyncio
import json
import os
import time
from pathlib import Path

from server.backup import Backups, KEEP
from server.health import Watch


class FakeState:
    def __init__(self, path: Path, data: dict):
        self.path, self.data = path, data

    def save(self):
        self.path.write_text(json.dumps(self.data, ensure_ascii=False), "utf-8")


def make_state(tmp_path):
    return FakeState(tmp_path / "state.json", {
        "profiles": [{"id": "p1", "name": "שי"}],
        "people": {"p1": {"progress": {"a": {}}, "mylist": [{"key": "x"}]}},
        "fixes": {"joined": {"a": "b"}, "together": {"v1": "j1"}},
        "downloads": {"d1": {}}, "tailscale": {"key": "k"},
    })


def test_a_copy_a_day_on_both_disks(tmp_path):
    st = make_state(tmp_path)
    extra = tmp_path / "external"
    extra.mkdir()
    b = Backups(st, tmp_path / "backups", lambda: str(extra))
    assert b.make()
    assert b.make() is None  # Already made today.
    assert len(list((tmp_path / "backups").glob("state-*.json"))) == 1
    assert len(list((extra / ".shaystime-backups").glob("state-*.json"))) == 1
    shown = b.list()
    assert shown[0]["watched"] == 1 and shown[0]["listed"] == 1 and shown[0]["profiles"] == ["שי"]


def test_old_copies_go(tmp_path):
    st = make_state(tmp_path)
    folder = tmp_path / "backups"
    folder.mkdir()
    for d in range(1, 25):
        (folder / f"state-2020-01-{d:02d}.json").write_text("{}")
    Backups(st, folder).prune()
    assert len(list(folder.glob("state-*.json"))) == KEEP


def test_restore_brings_people_back_and_keeps_this_mac(tmp_path):
    st = make_state(tmp_path)
    together = st.data["fixes"]["together"]  # Held elsewhere in the app.
    b = Backups(st, tmp_path / "backups")
    name = b.make()
    st.data["people"]["p1"]["progress"] = {}
    st.data["fixes"]["together"]["v2"] = "j2"
    st.data["fixes"]["collections"] = {"v3": {}}
    st.data["downloads"] = {"d2": {}}
    assert b.restore(name)
    assert st.data["people"]["p1"]["progress"] == {"a": {}}
    assert together == {"v1": "j1"} and st.data["fixes"]["together"] is together
    assert st.data["fixes"]["collections"] == {}
    assert st.data["downloads"] == {"d2": {}}  # Files on this Mac now, not then.
    assert any(x["why"] == "before_restore" for x in b.list())
    assert not b.restore("../state.json")


def test_watch_tells_once_and_again_when_fixed():
    told = []

    async def tell(title, text):
        told.append(title)

    async def run():
        w = Watch(tell)
        t = 1000.0
        await w.check({"telegram"}, t)
        assert told == []  # A short break fixes itself.
        await w.check({"telegram"}, t + 11 * 60)
        await w.check({"telegram"}, t + 12 * 60)
        assert told == ["⚠️ טלגרם לא מחובר"]
        await w.check(set(), t + 13 * 60)
        assert told[-1] == "עובד שוב"
        await w.check({"disk"}, t + 14 * 60)
        assert told[-1] == "⚠️ המק כמעט מלא"
    asyncio.run(run())
