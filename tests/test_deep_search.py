import asyncio
from types import SimpleNamespace

from telethon.tl.types import InputMessagesFilterVideo

from server.app import search_words
from server.tg import Telegram

# A channel with all seven seasons; Telegram's global search returns only seasons 1 and 7.
CHANNEL = [SimpleNamespace(id=s * 100 + e, chat_id=-1001, season=s, episode=e, name=f"Game.of.Thrones.S0{s}E0{e}.mkv")
           for s in range(1, 8) for e in range(1, 4)]


class FakeClient:
    def __init__(self):
        self.asked = []

    async def iter_messages(self, peer, search, filter, limit):
        self.asked.append((peer, search, type(filter).__name__))
        if not isinstance(filter, InputMessagesFilterVideo):
            return
        for m in CHANNEL:
            if peer is None and m.season not in (1, 7):
                continue  # The global search: only part of it.
            if peer is not None and peer != "peer-1001":
                continue
            if search.lower().replace(".", " ") in m.name.lower().replace(".", " "):
                yield m


def telegram():
    tg = object.__new__(Telegram)
    tg.client = FakeClient()
    tg.messages = {}

    def video(message, chat_name=None, keep=True):
        return {"id": f"{message.chat_id}:{message.id}", "chat": chat_name or "סדרות HD", "season": message.season}
    tg.video = video

    async def input_chat(self=None):
        return "peer-1001"
    for m in CHANNEL:
        m.get_input_chat = input_chat
    return tg


def test_each_chat_with_results_is_searched_inside_and_every_season_is_found():
    tg = telegram()
    videos = asyncio.run(tg.search_many(["game of thrones"], ["game of thrones"]))
    assert sorted({v["season"] for v in videos}) == [1, 2, 3, 4, 5, 6, 7]
    assert len(videos) == 21
    assert tg.last_search["global"] == 6 and tg.last_search["deep"] == 15
    assert ("peer-1001", "game of thrones", "InputMessagesFilterVideo") in tg.client.asked


def test_a_slow_chat_does_not_hold_the_search_up():
    tg = telegram()

    async def slow(peer, search, filter, limit):
        if peer is not None:
            await asyncio.sleep(5)
        for m in CHANNEL[:3] if peer is None and isinstance(filter, InputMessagesFilterVideo) else []:
            yield m
    tg.client.iter_messages = slow
    videos = asyncio.run(tg.search_many(["x"], wait=0.3))
    assert len(videos) == 3


def test_file_names_with_dots_are_searched_too():
    everything, deep = search_words("משחקי הכס", ["Game of Thrones"])
    assert everything == ["משחקי הכס", "Game of Thrones", "משחקי.הכס", "Game.of.Thrones"]
    assert deep == ["משחקי הכס", "Game of Thrones", "Game.of.Thrones"]
    assert search_words("הפרלמנט", []) == (["הפרלמנט"], ["הפרלמנט"])


def test_names_found_in_the_lines_that_have_words_and_without_the_hebrew_the():
    from server.library import relevant
    assert relevant("הפרלמנט", {"title": "פרלמנט", "file_name": "פרלמנט עונה 2 פרק 4.mp4", "caption": ""})
    assert relevant("משחקי הכס", {"title": "x", "file_name": "GoT.S03E01.mkv", "caption": "🔥🔥🔥\n.....\n🎬 חדש!!\n📺 משחקי הכס עונה 3"})
    assert not relevant("משחקי הכס", {"title": "x", "file_name": "x.mkv", "caption": "סרט\nשורה\nשורה\nשורה\nמיוצרי משחקי הכס"})
