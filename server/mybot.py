"""The family's own Telegram bot: send it the name of a movie or a show, and it goes into My List,
or, when it is not there yet, into "tell me when it arrives".

The bot is made once with @BotFather and its token is pasted in the app's settings. The token is
kept in a file of its own that only this user of the Mac can read, and is never sent to a page or
written to the log. The bot answers only people who opened it from their profile's settings: the
link carries a code that works once, for a quarter of an hour.
"""
from __future__ import annotations

import asyncio
import html
import json
import os
import re
import secrets
import time
from pathlib import Path

import httpx

from .kept import read_dict

TOKEN = re.compile(r"\d{6,12}:[A-Za-z0-9_-]{30,50}")
CODE_LIFE = 15 * 60
HELP = ("שלחו לי שם של סרט או סדרה.\nאם הוא בספרייה, אוסיף אותו לרשימה שלכם. אם הוא עוד לא כאן, אודיע לכם כשיגיע.\n\n"
        "/list  הרשימה שלי\n/waiting  למה אני מחכה\n/stop  ניתוק הבוט מהפרופיל")


class BotError(Exception):
    pass


class MyBot:
    def __init__(self, path: Path, library, http: httpx.AsyncClient | None = None):
        """library: name(pid), find(pid, text) -> choices, add(pid, choice) -> bool,
        wait(pid, query), mylist(pid) -> names, waiting(pid) -> names."""
        self.path = path
        self.library = library
        self.http = http
        self.codes: dict[str, tuple[str, float]] = {}
        self.choices: dict[str, dict] = {}  # What each button does; the button itself holds only a short mark.
        self.jobs: set = set()
        self.task = None
        self.problem = ""
        self.data = read_dict(path)
        if not isinstance(self.data.get("people", {}), dict):
            self.data.pop("people")

    # ---------- what is kept ----------
    def _save(self):
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False)
        os.replace(tmp, self.path)

    @property
    def people(self) -> dict:
        return self.data.setdefault("people", {})  # chat id -> profile id

    def status(self, pid: str) -> dict:
        return {"on": bool(self.data.get("token")), "username": self.data.get("username"), "problem": self.problem,
                "linked": pid in self.people.values()}

    # ---------- talking to Telegram ----------
    async def _call(self, method: str, wait: float = 15, token: str | None = None, **body):
        if self.http is None:
            self.http = httpx.AsyncClient()
        try:
            answer = await self.http.post(f"https://api.telegram.org/bot{token or self.data.get('token')}/{method}", json=body, timeout=wait)
            data = answer.json()
        except (httpx.HTTPError, ValueError) as error:
            raise BotError("network") from None  # Never the error itself: it may hold the address, and the token in it.
        if not data.get("ok"):
            code = data.get("error_code")
            raise BotError({401: "token", 404: "token", 409: "elsewhere", 403: "blocked"}.get(code, "refused"))
        return data["result"]

    async def say(self, chat, text: str, buttons: list | None = None):
        body = {"chat_id": chat, "text": text, "parse_mode": "HTML", "link_preview_options": {"is_disabled": True}}
        if buttons:
            body["reply_markup"] = {"inline_keyboard": [[b] for b in buttons]}
        return await self._call("sendMessage", **body)

    async def tell(self, pid: str, text: str, buttons: list | None = None):
        """A message to everyone linked to this profile. Returns how many got it."""
        sent = 0
        for chat, p in list(self.people.items()):
            if p == pid:
                try:
                    await self.say(int(chat), text, buttons)
                    sent += 1
                except BotError as error:
                    if str(error) == "blocked":  # They blocked the bot.
                        self.people.pop(chat, None)
                        self._save()
        return sent

    # ---------- turning it on ----------
    async def connect(self, token: str):
        token = token.strip()
        if not TOKEN.fullmatch(token):
            raise BotError("format")
        me = await self._call("getMe", token=token)
        await self.stop()
        if self.data.get("bot_id") != me["id"]:
            self.data = {}  # Another bot: people have to open it anew.
        self.data.update(token=token, bot_id=me["id"], username=me.get("username") or "")
        self.problem = ""
        self._save()
        self.start()

    async def forget(self):
        await self.stop()
        self.data = {}
        self.problem = ""
        self._save()

    def link(self, pid: str) -> str:
        now = time.time()
        self.codes = {c: v for c, v in self.codes.items() if v[1] > now}
        code = secrets.token_urlsafe(9)
        self.codes[code] = (pid, now + CODE_LIFE)
        return f"https://t.me/{self.data.get('username')}?start={code}"

    def unlink(self, pid: str):
        self.data["people"] = {c: p for c, p in self.people.items() if p != pid}
        self._save()

    def start(self):
        if self.data.get("token") and not self.task:
            self.task = asyncio.create_task(self._listen())

    async def stop(self):
        task, self.task = self.task, None
        for t in [task, *self.jobs]:
            if t:
                t.cancel()
                try:
                    await t
                except (asyncio.CancelledError, Exception):
                    pass

    async def _listen(self):
        pause = 1
        while True:
            try:
                updates = await self._call("getUpdates", wait=40, offset=self.data.get("offset", 0), timeout=25,
                                           allowed_updates=["message", "callback_query"])
                self.problem, pause = "", 1
            except BotError as error:
                if str(error) != self.problem:
                    print(f"The family's bot: {error}")
                self.problem = str(error)
                if self.problem == "token":  # Cancelled at @BotFather: nothing more to ask.
                    self.task = None
                    return
                await asyncio.sleep(pause)
                pause = min(120, pause * 2)
                continue
            for update in updates:
                self.data["offset"] = update["update_id"] + 1
                # A search takes a while; other people are answered meanwhile.
                job = asyncio.create_task(self._safely(update))
                self.jobs.add(job)
                job.add_done_callback(self.jobs.discard)
            if updates:
                self._save()

    async def _safely(self, update: dict):
        try:
            await self.handle(update)
        except BotError as error:
            print(f"The family's bot could not answer: {error}")
        except Exception as error:
            print(f"The family's bot failed on a message: {type(error).__name__}")

    # ---------- what people send ----------
    async def handle(self, update: dict):
        if update.get("callback_query"):
            return await self._pressed(update["callback_query"])
        message = update.get("message") or {}
        chat = message.get("chat") or {}
        if chat.get("type") != "private":
            return
        text = " ".join((message.get("text") or message.get("caption") or "").split())
        who = str(chat["id"])
        if text.startswith("/start "):
            pid, until = self.codes.pop(text[7:].strip(), (None, 0))
            if not pid or until < time.time():
                return await self.say(chat["id"], "הקישור כבר לא בתוקף. פתחו קישור חדש: באפליקציה, הגדרות ← הבוט בטלגרם.")
            self.people[who] = pid
            self._save()
            return await self.say(chat["id"], f"🎩 מחוברים לפרופיל <b>{html.escape(self.library.name(pid))}</b>.\n\n{HELP}")
        pid = self.people.get(who)
        if not pid or not self.library.name(pid):
            return await self.say(chat["id"], "כדי להתחיל, פתחו אותי מתוך האפליקציה: הגדרות ← הבוט בטלגרם ← חיבור הטלגרם שלי.")
        if text == "/stop":
            self.people.pop(who, None)
            self._save()
            return await self.say(chat["id"], "הבוט נותק מהפרופיל שלכם.")
        if text in ("/list", "/waiting"):
            names = self.library.mylist(pid) if text == "/list" else self.library.waiting(pid)
            head = "הרשימה שלי" if text == "/list" else "מחכים שיגיעו"
            return await self.say(chat["id"], f"<b>{head}</b>\n" + "\n".join(f"• {html.escape(n)}" for n in names[:40]) if names else "אין כאן כלום עדיין.")
        if not text or text.startswith("/") or text.startswith("http"):
            return await self.say(chat["id"], HELP)
        query = text[:100]
        try:
            await self._call("sendChatAction", chat_id=chat["id"], action="typing")
        except BotError:
            pass
        found = (await self.library.find(pid, query))[:6]
        wish = self._button("🔔 זה לא זה, להודיע לי כשיגיע" if found else "🔔 להודיע לי כשיגיע", {"pid": pid, "wait": query})
        if not found:
            return await self.say(chat["id"], f"לא מצאתי את <b>{html.escape(query)}</b> עדיין.", [wish])
        buttons = [self._button(("✓ " if c.get("listed") else "＋ ") + c["label"], {"pid": pid, "add": c}) for c in found]
        await self.say(chat["id"], "מה להוסיף לרשימה?", buttons + [wish])

    def _button(self, text: str, does: dict) -> dict:
        mark = secrets.token_urlsafe(8)
        self.choices[mark] = does
        while len(self.choices) > 500:
            self.choices.pop(next(iter(self.choices)))
        return {"text": text[:60], "callback_data": mark}

    async def _pressed(self, query: dict):
        chat = ((query.get("message") or {}).get("chat") or {}).get("id")
        does = self.choices.get(query.get("data") or "")
        if not does or self.people.get(str(chat)) != does["pid"]:
            return await self._call("answerCallbackQuery", callback_query_id=query["id"], text="הכפתור ישן. שלחו את השם שוב.")
        if "wait" in does:
            self.library.wait(does["pid"], does["wait"])
            note = f"🔔 אודיע לכם כש<b>{html.escape(does['wait'])}</b> יגיע."
        else:
            new = self.library.add(does["pid"], does["add"])
            note = f"{'✓ נוסף לרשימה' if new else '✓ כבר ברשימה'}: <b>{html.escape(does['add']['label'])}</b>"
        await self._call("answerCallbackQuery", callback_query_id=query["id"])
        await self.say(chat, note)
