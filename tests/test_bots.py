import asyncio
import datetime
from types import SimpleNamespace

from server import bots as bots_module
from server.bots import SearchBots

RESULTS = [
    "המפגש - 2016 | 1080P (116 דק')",
    '"לראות את האור" - ריאיון ראשון (56 דק\')',  # Long enough, but not what was asked; still listed.
    "רמי הויברגר | שום פלפל (27 דק')",
    "מדברים על אור ראשון (9 דק')",  # A clip: left out.
] + [f"הבורר עונה 1 פרק {n} | 720P (45 דק')" for n in range(1, 17)]


def button(text, data):
    return SimpleNamespace(text=text, data=data)


class FakeBotChat:
    """A bot that answers with 10 results a page, "next"/"previous", and sends a file per press."""

    def __init__(self):
        self.messages = []
        self.next_id = 1
        self.page = 1

    def add(self, **fields):
        message = SimpleNamespace(**{"id": self.next_id, "date": datetime.datetime(2026, 1, 1), "buttons": None, "document": None, **fields})
        self.next_id += 1
        self.messages.append(message)
        return message

    def show(self, message):
        start = (self.page - 1) * 10
        rows = [[button("🎬 " + text, f"v{start + i}".encode())] for i, text in enumerate(RESULTS[start:start + 10])]
        if self.page > 1:
            rows.append([button("< הקודם", b"prev")])
        if start + 10 < len(RESULTS):
            rows.append([button("הבא >", b"next")])
        rows.append([button(f"עמוד {self.page} מתוך 2", b"noop")])
        message.buttons = rows

    def press(self, message_id, data):
        message = next(m for m in self.messages if m.id == message_id)
        shown = [b.data for row in message.buttons for b in row]
        assert data in shown, "Telegram refuses a button that is not shown"
        if data in (b"next", b"prev"):
            self.page += 1 if data == b"next" else -1
            self.show(message)
        elif data.startswith(b"v"):
            self.add(document=SimpleNamespace(size=100, file=data.decode()), message="")


class FakeClient:
    def __init__(self, chat):
        self.chat = chat

    async def get_input_entity(self, username):
        return username

    async def send_message(self, bot, text):
        sent = self.chat.add(message=text)
        answer = self.chat.add(message="תוצאות חיפוש")
        self.chat.page = 1
        self.chat.show(answer)
        return sent

    async def get_messages(self, bot, limit=None, ids=None):
        if ids is not None:
            return next((m for m in self.chat.messages if m.id == ids), None)
        return list(reversed(self.chat.messages))[:limit]

    async def __call__(self, request):
        self.chat.press(request.msg_id, request.data)


class FakeTelegram:
    def __init__(self, chat):
        self.client = FakeClient(chat)

    def video(self, message):
        if message.document is None:
            return None
        return {"id": f"777:{message.id}", "file": message.document.file}


def test_search_reads_two_pages_and_skips_clips(tmp_path, monkeypatch):
    monkeypatch.setattr(bots_module, "ANSWER_SECONDS", 2)
    chat = FakeBotChat()
    bots = SearchBots(FakeTelegram(chat), ["@Eliamra111bot"], tmp_path / "bot_files.json")
    found = asyncio.run(bots.search("המפגש"))
    names = [v["file_name"] for v in found]
    assert "המפגש - 2016 | 1080P" in names
    assert not any("מדברים" in n for n in names)
    assert len(found) == 19  # 20 results on two pages, one of them a clip.
    movie = next(v for v in found if v["title"] == "המפגש")
    assert (movie["year"], movie["quality"], movie["duration"]) == (2016, "1080p", 116 * 60)
    episode = next(v for v in found if v["episode"] == 16)
    assert episode["title"] == "הבורר" and episode["season"] == 1


def test_playing_a_result_from_an_earlier_page(tmp_path):
    chat = FakeBotChat()
    bots = SearchBots(FakeTelegram(chat), ["Eliamra111bot"], tmp_path / "bot_files.json")
    found = asyncio.run(bots.search("הבורר"))
    first_page = next(v for v in found if v["title"] == "המפגש")  # The answer now shows page 2.
    real = asyncio.run(bots.resolve(first_page["id"]))
    sent = chat.messages[-1]
    assert real == f"777:{sent.id}" and sent.document.file == "v0"
    # Known from now on, also after a restart: the button is not pressed again.
    again = SearchBots(FakeTelegram(chat), ["Eliamra111bot"], tmp_path / "bot_files.json")
    assert asyncio.run(again.resolve(first_page["id"])) == real
    assert chat.messages[-1] is sent


def test_answers_read_from_buttons_without_length_and_from_links():
    from server.bots import _links, _results
    plain = SimpleNamespace(buttons=[[button("🎬 Inception 2010 1080p", b"a")], [button("הבא ➡", b"n")], [button("1/5", b"p")]], message="", entities=None)
    assert [b.text for b in _results(plain)] == ["🎬 Inception 2010 1080p"]
    timed = SimpleNamespace(buttons=[[button("🎬 המפגש (116 דק')", b"a")], [button("🔎 חיפוש חדש", b"s")]], message="", entities=None)
    assert [b.text for b in _results(timed)] == ["🎬 המפגש (116 דק')"]
    text = "1. Inception 1080p t.me/moviesil/123\n2. Dune https://t.me/somebot?start=abc_1"
    linked = SimpleNamespace(buttons=None, message=text, entities=None)
    assert [u for u, _ in _links(linked)] == ["t.me/moviesil/123", "https://t.me/somebot?start=abc_1"]


def test_a_bot_that_keeps_silent_does_not_hold_up_every_search(tmp_path, monkeypatch):
    monkeypatch.setattr(bots_module, "ANSWER_SECONDS", 0.1)
    chat = FakeBotChat()
    bots = SearchBots(FakeTelegram(chat), ["good", "dead"], tmp_path / "bot_files.json")
    asked, real = [], bots._search

    async def search(username, *rest):
        asked.append(username)
        if username == "dead":
            raise ValueError("blocked")
        return await real(username, *rest)
    monkeypatch.setattr(bots, "_search", search)
    for _ in range(3):
        assert asyncio.run(bots.search("המפגש"))
    assert asked.count("dead") == 2 and asked.count("good") == 3 and bots.awake() == ["good"]
    bots.silent["dead"] = (2, bots.silent["dead"][1] - bots_module.REST_SECONDS - 1)
    assert bots.awake() == ["good", "dead"]  # Later it gets another chance,
    asyncio.run(bots.search("המפגש"))
    assert bots.awake() == ["good"]  # and one more silence is enough.
    bots._answered("dead", True)
    assert bots.awake() == ["good", "dead"]
