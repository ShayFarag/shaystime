import asyncio

from server import warm as warm_module
from server.warm import Warm

DATA = bytes(range(256)) * 400  # 102,400 bytes.
asked = []


async def fetch(vid, start, end):
    asked.append((start, end))
    for i in range(start, end + 1, 1000):
        yield DATA[i:min(end + 1, i + 1000)]


def run(c):
    return asyncio.run(c)


async def read(w, start, end):
    return b"".join([c async for c in w.read("-100:5", start, end, len(DATA))])


def prepared(tmp_path, monkeypatch):
    monkeypatch.setattr(warm_module, "FULL", (30_000, 5_000))
    w = Warm(tmp_path, fetch)

    async def go():
        assert w.start("-100:5", len(DATA))
        assert not w.start("-100:5", len(DATA))  # Already on its way.
        await asyncio.gather(*w.jobs.values())
    run(go())
    return w


def test_ready_pieces_are_read_from_disk_and_the_rest_from_telegram(tmp_path, monkeypatch):
    w = prepared(tmp_path, monkeypatch)
    assert w.ready("-100:5") == 30_000
    asked.clear()
    assert run(read(w, 0, 29_999)) == DATA[:30_000] and asked == []
    assert run(read(w, 100, 50_000)) == DATA[100:50_001] and asked == [(30_000, 50_000)]
    asked.clear()
    assert run(read(w, 98_000, len(DATA) - 1)) == DATA[98_000:] and asked == []  # The tail.
    asked.clear()
    assert run(read(w, 20_000, len(DATA) - 1)) == DATA[20_000:] and asked == [(30_000, len(DATA) - 5_001)]
    assert run(read(w, 0, len(DATA) - 1)) == DATA


def test_a_file_that_changed_is_not_read_from_an_old_tail(tmp_path, monkeypatch):
    w = prepared(tmp_path, monkeypatch)
    other = len(DATA) + 10
    asked.clear()

    async def go():
        return b"".join([c async for c in w.read("-100:5", other - 100, other - 1, other)])
    run(go())
    assert asked == [(other - 100, other - 1)]


def test_the_folder_stays_under_its_limit_and_clears(tmp_path, monkeypatch):
    monkeypatch.setattr(warm_module, "FULL", (30_000, 5_000))
    w = Warm(tmp_path, fetch, limit=70_000)

    async def go():
        for n in range(4):
            w.start(f"-100:{n}", len(DATA))
            await asyncio.gather(*w.jobs.values())
    run(go())
    assert w.size() <= 70_000 + 100
    assert w.ready("-100:3") == 30_000  # The newest stays.
    assert w.clear() > 0 and w.size() == 0


def test_a_failed_fetch_leaves_nothing_half_made(tmp_path, monkeypatch):
    monkeypatch.setattr(warm_module, "FULL", (30_000, 5_000))

    async def broken(vid, start, end):
        yield DATA[start:start + 1000]
        raise ConnectionError("cut")
    w = Warm(tmp_path, broken)

    async def go():
        w.start("-100:5", len(DATA))
        await asyncio.gather(*w.jobs.values())
    run(go())
    assert w.ready("-100:5") == 0
