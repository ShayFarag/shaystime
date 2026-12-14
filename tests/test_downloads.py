import asyncio
import time
from types import SimpleNamespace

import pytest

from server import downloads as dl_module
from server.downloads import GB, Downloads

DATA = b"x" * 1000


class FakeState:
    def __init__(self):
        self.data = {}

    def save(self):
        pass


class FakeTelegram:
    online = True

    def connected(self):
        return self.online

    async def message(self, vid):
        return SimpleNamespace(document=SimpleNamespace(size=len(DATA)))

    async def thumbnail(self, vid):
        return None

    async def stream(self, vid, start, end):
        yield DATA[start:end + 1]


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(dl_module, "RESERVE", 0)
    volumes = tmp_path / "Volumes"
    volumes.mkdir()
    tg = FakeTelegram()
    d = Downloads(tmp_path / "internal", FakeState(), lambda: tg, volumes_root=volumes)
    return d, tg, volumes


def run(d, vid):
    asyncio.run(d._download(d.items[vid]))


def add(d, vid, size=len(DATA)):
    d.add({"id": vid, "title": "t", "file_name": "a.mp4", "size": size})


def test_download_and_auto_delete_after_watching(env):
    d, _, _ = env
    d.settings["auto_delete_hours"] = 24
    add(d, "1:1")
    run(d, "1:1")
    assert d.path("1:1") and d.path("1:1").read_bytes() == DATA
    d.mark_watched("1:1")
    assert "1:1" in d.items  # Not yet: a day has not passed.
    d.items["1:1"]["watched_at"] = time.time() - 25 * 3600
    d.cleanup()
    assert "1:1" not in d.items
    assert not list((d.default_folder).glob("*.mp4"))


def test_auto_delete_off_keeps_watched(env):
    d, _, _ = env
    d.settings["auto_delete_hours"] = None
    add(d, "1:1")
    run(d, "1:1")
    d.items["1:1"]["watched_at"] = time.time() - 999 * 3600
    d.cleanup()
    assert "1:1" in d.items


def test_limit_deletes_oldest_watched_never_unwatched(env, monkeypatch):
    d, _, _ = env
    monkeypatch.setattr(dl_module, "GB", 1000)  # One "GB" = one file here.
    d.settings["auto_delete_hours"] = None
    d.settings["limit_gb"] = 0
    for vid in ("1:1", "1:2", "1:3"):
        add(d, vid)
        run(d, vid)
    d.items["1:1"]["watched_at"] = 100
    d.items["1:2"]["watched_at"] = 50  # Watched longer ago: goes first.
    d.settings["limit_gb"] = 3
    add(d, "1:4")
    run(d, "1:4")
    assert d.items["1:4"]["status"] == "done"
    assert "1:2" not in d.items and "1:1" in d.items and "1:3" in d.items
    # Only unwatched ones left besides 1:1; after 1:1 goes, nothing more can be freed.
    add(d, "1:5")
    run(d, "1:5")
    assert "1:1" not in d.items and d.items["1:5"]["status"] == "done"
    add(d, "1:6")
    run(d, "1:6")
    assert d.items["1:6"]["status"] == "no_space"
    assert all(v in d.items for v in ("1:3", "1:4", "1:5"))


def test_external_disk(env):
    d, _, volumes = env
    disk = volumes / "MyDisk"
    disk.mkdir()
    places = d.locations()
    assert [p["name"] for p in places] == ["המק עצמו", "MyDisk"]
    d.update_settings({"folder": str(disk / "ShaysTime")})
    add(d, "1:1")
    run(d, "1:1")
    assert d.path("1:1") == disk / "ShaysTime" / "Movies" / "t" / "t.mp4"
    # Unplugged: nothing is created in its place, and the download waits.
    import shutil
    shutil.rmtree(disk)
    add(d, "1:2")
    run(d, "1:2")
    assert d.items["1:2"]["status"] == "no_disk"
    assert not disk.exists()
    assert d.locations()[-1].get("missing")


def test_unknown_folder_refused(env):
    d, _, _ = env
    with pytest.raises(ValueError):
        d.update_settings({"folder": "/etc"})
    with pytest.raises(ValueError):
        d.update_settings({"limit_gb": 7})


def test_library_layout_and_cleanup(env):
    d, _, _ = env
    show = {"title": "The Wave", "year": 2025, "file_name": "x.mkv", "size": len(DATA)}
    d.add({**show, "id": "1:1", "season": 1, "episode": 1})
    d.add({**show, "id": "1:2", "season": 1, "episode": 2})
    d.add({"id": "2:1", "title": "Red Sand", "year": 2024, "quality": "1080p", "file_name": "m.mp4"})
    d.add({"id": "2:2", "title": "Red Sand", "year": 2024, "quality": "1080p", "file_name": "m.mp4"})
    for vid in ("1:1", "1:2", "2:1", "2:2"):
        run(d, vid)
    root = d.default_folder
    assert d.path("1:2") == root / "Shows/The Wave (2025)/Season 01/The Wave S01E02.mkv"
    assert d.path("2:1") == root / "Movies/Red Sand (2024)/Red Sand (2024) - 1080p.mp4"
    assert d.path("2:2") == root / "Movies/Red Sand (2024)/Red Sand (2024) - 1080p - 2_2.mp4"
    (root / "Shows/The Wave (2025)/poster.jpg").write_bytes(b"jpg")
    d.remove("1:1")
    assert (root / "Shows/The Wave (2025)/poster.jpg").exists()  # Still used by episode 2.
    d.remove("1:2")
    assert not (root / "Shows").exists() or not any((root / "Shows").iterdir())
    assert not (root / "Shows/The Wave (2025)").exists()


def test_watched_in_jellyfin(env):
    d, _, _ = env
    d.settings["auto_delete_hours"] = 0
    d.add({"id": "1:1", "title": "t", "file_name": "a.mp4"})
    d.add({"id": "1:2", "title": "u", "file_name": "a.mp4"})
    run(d, "1:1")
    run(d, "1:2")

    class FakeJellyfin:
        enabled = True
        refreshed = 0

        async def played_paths(self):
            import os
            return {os.path.realpath(d.path("1:1"))}

        async def refresh(self):
            self.refreshed += 1

        async def ping(self):
            return True

    d.jellyfin = FakeJellyfin()
    d.refresh_due = True
    asyncio.run(d.sync_jellyfin())
    assert "1:1" not in d.items and "1:2" in d.items
    assert d.jellyfin.refreshed == 1
