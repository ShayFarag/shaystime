import asyncio
import json
import stat

import httpx
import pytest

from server.mybot import BotError, MyBot

TOKEN = "123456789:" + "A" * 35


class Library:
    def __init__(self):
        self.added, self.wished = [], []

    def name(self, pid):
        return {"p1": "שי", "p2": "ספיר"}.get(pid, "")

    async def find(self, pid, query):
        return [{"label": "לוקי (2021) · סדרה", "key": "loki", "listed": False}] if "לוקי" in query else []

    def add(self, pid, choice):
        self.added.append((pid, choice["key"]))
        return True

    def wait(self, pid, query):
        self.wished.append((pid, query))

    def mylist(self, pid):
        return ["<b>שם</b>"]

    def waiting(self, pid):
        return []


def make(path, sent, fail=None):
    def answer(request):
        method = request.url.path.rsplit("/", 1)[1]
        body = json.loads(request.content or b"{}")
        sent.append((method, body))
        if fail:
            return httpx.Response(fail, json={"ok": False, "error_code": fail})
        if method == "getMe":
            return httpx.Response(200, json={"ok": True, "result": {"id": 1, "username": "ShayBot"}})
        return httpx.Response(200, json={"ok": True, "result": []})
    return MyBot(path / "mybot.json", Library(), httpx.AsyncClient(transport=httpx.MockTransport(answer)))


def message(text, chat=77, kind="private"):
    return {"message": {"chat": {"id": chat, "type": kind}, "text": text}}


def test_connect_link_add_and_wait(tmp_path):
    async def run():
        sent = []
        bot = make(tmp_path, sent)
        bot.start = lambda: None
        with pytest.raises(BotError, match="format"):
            await bot.connect("hello")
        await bot.connect(f" {TOKEN} ")
        assert stat.S_IMODE((tmp_path / "mybot.json").stat().st_mode) == 0o600
        assert TOKEN not in json.dumps(bot.status("p1"))
        # A stranger gets nothing, and a code works once.
        await bot.handle(message("לוקי"))
        assert "לוקי" not in sent[-1][1]["text"] and not bot.people
        code = bot.link("p2").split("start=")[1]
        await bot.handle(message(f"/start {code}"))
        await bot.handle(message(f"/start {code}", chat=88))
        assert bot.people == {"77": "p2"} and bot.status("p2")["linked"] and not bot.status("p1")["linked"]
        await bot.handle(message("לוקי"))
        add, wish = [row[0] for row in sent[-1][1]["reply_markup"]["inline_keyboard"]]
        assert "לוקי" in add["text"] and all(len(b["callback_data"]) <= 64 for b in (add, wish))
        press = lambda mark, chat=77: {"callback_query": {"id": "q", "data": mark, "message": {"chat": {"id": chat}}}}
        await bot.handle(press(add["callback_data"], chat=88))
        assert not bot.library.added  # Someone else's button.
        await bot.handle(press(add["callback_data"]))
        assert bot.library.added == [("p2", "loki")]
        await bot.handle(message("סרט <שלא> קיים"))
        assert "&lt;שלא&gt;" in sent[-1][1]["text"]
        await bot.handle(press(sent[-1][1]["reply_markup"]["inline_keyboard"][0][0]["callback_data"]))
        assert bot.library.wished == [("p2", "סרט <שלא> קיים")]
        await bot.handle(message("/list"))
        assert "&lt;b&gt;" in sent[-1][1]["text"]
        count = len(sent)
        await bot.handle(message("לוקי", kind="group"))
        assert len(sent) == count
        await bot.tell("p2", "הגיע")
        assert sent[-1][1]["chat_id"] == 77
        await bot.handle(message("/stop"))
        assert not bot.people
    asyncio.run(run())


def test_a_refused_token_is_not_kept(tmp_path):
    async def run():
        bot = make(tmp_path, [], fail=401)
        with pytest.raises(BotError, match="token"):
            await bot.connect(TOKEN)
        assert not bot.status("p1")["on"]
    asyncio.run(run())


def test_nothing_about_the_token_in_errors(tmp_path, capsys):
    async def run():
        def broken(request):
            raise httpx.ConnectError(f"no route to {request.url}")
        bot = MyBot(tmp_path / "mybot.json", Library(), httpx.AsyncClient(transport=httpx.MockTransport(broken)))
        bot.data = {"token": TOKEN}
        bot.start()
        await asyncio.sleep(0.05)
        await bot.stop()
        assert bot.problem == "network"
    asyncio.run(run())
    out = capsys.readouterr()
    assert TOKEN not in out.out + out.err


def test_tell_says_how_many_got_it(tmp_path):
    async def run():
        sent = []
        bot = make(tmp_path, sent)
        assert await bot.tell("p1", "x") == 0  # Nobody linked.
        bot.data = {"token": TOKEN, "people": {"77": "p1", "78": "p1", "79": "p2"}}
        assert await bot.tell("p1", "x") == 2
    asyncio.run(run())
