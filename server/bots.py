"""Search bots: Telegram bots that answer a name with a list of buttons, one per video.

A search sends the name to each bot, reads the buttons on the first pages of its answer, and
shows them like any other result. Only when a video is played or downloaded is its button
pressed; the bot then sends the file to the chat, and from there it streams like any video.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import time
from pathlib import Path

from telethon import errors
from telethon.tl.functions.messages import GetBotCallbackAnswerRequest

from .parse import parse_name

DURATION = re.compile(r"\(\s*(\d+)\s*(?:דק['׳]?|min)\s*\)\s*$", re.IGNORECASE)
PAGE = re.compile(r"עמוד\s*(\d+)\s*מתוך\s*(\d+)")
QUALITY = re.compile(r"\b(2160p|4k|1080p|720p|576p|480p|360p)\b", re.IGNORECASE)
MIN_MINUTES = 20  # Shorter results are interviews, trailers and clips.
PAGES = 2  # Pages of results read per search (each has about 10).
ANSWER_SECONDS = 25  # How long to wait for a bot to answer a search.
FILE_SECONDS = 90  # How long to wait for a bot to send the file after a button is pressed.
SEPARATOR = "~"


def _buttons(message) -> list:
    return [button for row in (message.buttons or []) for button in row]


def _results(message) -> list:
    return [b for b in _buttons(message) if b.data and DURATION.search(b.text or "")]


def _page(message) -> int | None:
    for button in _buttons(message):
        match = PAGE.search(button.text or "")
        if match:
            return int(match.group(1))
    return None


def _find(message, word: str):
    return next((b for b in _buttons(message) if b.data and word in (b.text or "")), None)


def _signature(message) -> tuple:
    return tuple((b.text, b.data) for b in _buttons(message))


def _clean(text: str) -> str:
    # Drop the emoji the bot puts before each name.
    return re.sub(r"^[^\w\"'#(\[]+", "", text, flags=re.UNICODE).strip()


class SearchBots:
    def __init__(self, telegram, usernames: list[str], store: Path):
        self.telegram = telegram
        self.usernames = [u.strip().lstrip("@") for u in usernames if u.strip()]
        self.store = store
        self.files: dict[str, str] = {}  # result id -> id of the video message the bot sent
        if store.exists():
            try:
                self.files = json.loads(store.read_text("utf-8"))
            except ValueError:
                self.files = {}
        self.locks: dict[str, asyncio.Lock] = {}

    def _lock(self, username: str) -> asyncio.Lock:
        # One conversation with each bot at a time, or answers would get mixed up.
        if username not in self.locks:
            self.locks[username] = asyncio.Lock()
        return self.locks[username]

    def _save(self):
        tmp = self.store.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.files), "utf-8")
        os.replace(tmp, self.store)

    @staticmethod
    def is_bot_result(vid: str) -> bool:
        return vid.startswith("bot" + SEPARATOR)

    async def search(self, query: str) -> list[dict]:
        answers = await asyncio.gather(*(self._search(u, query) for u in self.usernames), return_exceptions=True)
        found = []
        for username, answer in zip(self.usernames, answers):
            if isinstance(answer, BaseException):
                print(f"The bot @{username} did not answer the search: {answer!r}")
            else:
                found += answer
        return found

    async def _wait(self, bot, condition, seconds: float):
        client = self.telegram.client
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            for message in await client.get_messages(bot, limit=6):
                if condition(message):
                    return message
            await asyncio.sleep(0.8)
        return None

    async def _press(self, bot, message, data: bytes):
        try:
            await self.telegram.client(GetBotCallbackAnswerRequest(peer=bot, msg_id=message.id, data=data))
        except (errors.BotResponseTimeoutError, asyncio.TimeoutError):
            pass  # Many bots do not confirm the press; what they send next is what counts.

    async def _turn(self, bot, message, word: str):
        """Press "next" or "previous" and return the message once its buttons changed."""
        button = _find(message, word)
        if button is None:
            return None
        before = _signature(message)
        await self._press(bot, message, button.data)
        return await self._wait(
            bot,
            lambda m: (m.id == message.id and _signature(m) != before) or (m.id > message.id and _results(m)),
            15,
        )

    async def _search(self, username: str, query: str) -> list[dict]:
        client = self.telegram.client
        async with self._lock(username):
            bot = await client.get_input_entity(username)
            sent = await client.send_message(bot, query)
            message = await self._wait(bot, lambda m: m.id > sent.id and _results(m), ANSWER_SECONDS)
            found = []
            for number in range(1, PAGES + 1):
                if message is None:
                    break
                found += self._read(username, message, _page(message) or number)
                if number < PAGES:
                    message = await self._turn(bot, message, "הבא")
            return found

    def _read(self, username: str, message, page: int) -> list[dict]:
        videos = []
        for button in _results(message):
            text = _clean(button.text)
            minutes = int(DURATION.search(text).group(1))
            if minutes < MIN_MINUTES:
                continue
            name = DURATION.sub("", text).strip()
            quality = QUALITY.search(name)
            data = base64.urlsafe_b64encode(button.data).decode()
            videos.append({
                "id": SEPARATOR.join(["bot", username, str(message.id), str(page), data]),
                **parse_name(name),
                "file_name": name,
                "caption": "",
                "size": None,
                "duration": minutes * 60,
                "mime": "video/mp4",
                "quality": quality.group(1).lower().replace("4k", "2160p") if quality else None,
                "chat": f"@{username}",
                "date": message.date.isoformat() if message.date else None,
                "has_thumb": False,
            })
        return videos

    async def resolve(self, vid: str) -> str:
        """Press the result's button and return the id of the video the bot sends."""
        if vid in self.files:
            return self.files[vid]
        _, username, message_id, page, data = vid.split(SEPARATOR)
        client = self.telegram.client
        async with self._lock(username):
            if vid in self.files:
                return self.files[vid]
            bot = await client.get_input_entity(username)
            message = await client.get_messages(bot, ids=int(message_id))
            if message is None:
                raise KeyError(vid)
            # The answer may have been left on another page; its buttons work only while shown.
            for _ in range(40):
                current = _page(message)
                if current is None or current == int(page):
                    break
                turned = await self._turn(bot, message, "הבא" if current < int(page) else "הקודם")
                if turned is None:
                    break
                message = turned
            latest = (await client.get_messages(bot, limit=1))[0].id
            await self._press(bot, message, base64.urlsafe_b64decode(data))
            sent = await self._wait(
                bot, lambda m: m.id > latest and self.telegram.video(m) is not None, FILE_SECONDS
            )
            if sent is None:
                raise KeyError(vid)
            real = self.telegram.video(sent)["id"]
            self.files[vid] = real
            self._save()
            return real
