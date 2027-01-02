import asyncio
from types import SimpleNamespace

from server.catalog import Catalog


def video(vid, name, chat):
    return {"id": vid, "file_name": name, "caption": "", "title": name, "duration": 6000, "size": 10**9, "chat": chat,
            "date": "2026-01-01T00:00:00+00:00", "width": 1920, "height": 1080, "quality": "1080p", "has_thumb": False}


def test_a_dropped_chat_is_neither_shown_found_nor_read(tmp_path):
    c = Catalog(tmp_path / "library.db")
    c.chats = {p: {"name": p, "newest": 5, "oldest": 1, "complete": False} for p in ("-1", "-2")}
    c.add([video("-1:5", "Heat.1995.mkv", "-1"), video("-2:5", "Alien.1979.mkv", "-2"), video("-2:4", "Heat.1995.mkv", "-2")])
    names = lambda: sorted(t["title"].split()[0].lower() for t in c.titles())
    assert names() == ["alien", "heat"] and c.reading_back == 2
    c.dropped["-2"] = {"name": "x"}
    assert names() == ["heat"] and c.reading_back == 1
    assert c.matching("alien") == [] and [v["id"] for v in c.matching("heat")] == ["-1:5"]
    read = []

    class Fake:
        async def chats(self):
            for peer in (-1, -2):
                yield SimpleNamespace(id=peer, name=str(peer), is_channel=True, is_group=False, entity=peer)

        async def history(self, entity, name, **_):
            read.append(entity)
            return [], None

    asyncio.run(c.scan(Fake()))
    assert set(read) == {-1}
    del c.dropped["-2"]
    assert names() == ["alien", "heat"]


def test_a_dropped_chat_is_left_out_of_telegram_searches():
    from server.tg import Telegram

    tg = Telegram.__new__(Telegram)
    tg.messages, tg.asked_to_wait, tg.skip = {}, 0, {"-2": {}}
    tg.video = lambda m, chat=None, keep=True: {"id": f"{m.chat_id}:{m.id}", "chat": str(m.chat_id)}
    inside = []

    class Client:
        async def iter_messages(self, entity, **_):
            if entity is not None:
                inside.append(entity)
            for peer in (-1, -2) if entity is None else (entity,):
                async def chat(peer=peer):
                    return peer
                yield SimpleNamespace(chat_id=peer, id=5, get_input_chat=chat)

    tg.client = Client()
    assert [v["id"] for v in asyncio.run(tg.search_many(["heat"]))] == ["-1:5"]
    assert set(inside) == {-1}
