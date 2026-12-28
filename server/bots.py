"""Search bots: Telegram bots that answer a name with a list of videos.

A search sends the name to each bot and reads its answer, whichever way the bot gives it:
- buttons, one per video (read on the first pages of the answer). Only when a video is played
  or downloaded is its button pressed; the bot then sends the file to the chat, and from there
  it streams like any video;
- links to posts in channels (t.me/channel/123), read right away like any channel video;
- links that start the bot with a code (t.me/bot?start=code), sent to the bot when played;
- the videos themselves.
"""

from __future__ import annotations

import threading

import asyncio
import base64
import json
import os
import re
import time
from pathlib import Path
from types import SimpleNamespace

from telethon import errors
from telethon.tl.functions.messages import GetBotCallbackAnswerRequest

from .kept import read_dict
from .parse import parse_name

LINK = re.compile(r"(?:https?://)?(?:t|telegram)\.me/(?:(c)/)?([\w]+)/(\d+)", re.IGNORECASE)
START_LINK = re.compile(r"(?:https?://)?(?:t|telegram)\.me/(\w+)\?start=([\w-]+)", re.IGNORECASE)
NAVIGATION = re.compile(
    r"^[\W\d_]*$|הבא|הקודם|עמוד|חזרה|סגור|תפריט|ביטול|next|prev|back|close|menu|cancel|page|[«»◀▶⬅➡⏪⏩⏮⏭]",
    re.IGNORECASE,
)
BUILTIN_BOTS = ["Eliamra111bot", "searchgram_bbot", "searchgram_robot", "uriel22bot"]
LINKS_READ = 40  # Channel posts read from one answer.
DURATION = re.compile(r"\(\s*(\d+)\s*(?:דק['׳]?|min)\s*\)\s*$", re.IGNORECASE)
PAGE = re.compile(r"עמוד\s*(\d+)\s*מתוך\s*(\d+)")
QUALITY = re.compile(r"\b(2160p|4k|1080p|720p|576p|480p|360p)\b", re.IGNORECASE)
MIN_MINUTES = 20  # Shorter results are interviews, trailers and clips.
PAGES = 2  # Pages of results read per search (each has about 10).
ANSWER_SECONDS = 25  # How long to wait for a bot to answer a search.
FILE_SECONDS = 90  # How long to wait for a bot to send the file after a button is pressed.
SILENT_TIMES = 2  # A bot that did not answer this many times in a row is left alone for a while,
REST_SECONDS = 30 * 60  # so that every search does not wait for it.
SEPARATOR = "~"


def _buttons(message) -> list:
    return [button for row in (message.buttons or []) for button in row]


def _results(message) -> list:
    """The buttons that stand for a video: any button with a name, not paging or a menu."""
    named = [b for b in _buttons(message) if b.data and (b.text or "").strip() and not NAVIGATION.search(b.text)]
    # Bots that show each video's length ("(116 דק')") mark their results that way; other buttons are menus.
    timed = [b for b in named if DURATION.search(b.text)]
    return timed or named


def _links(message) -> list[tuple[str, str]]:
    """(url, name) for every link in the answer: in its text and on its buttons."""
    found = []
    text = message.message or ""
    lines = text.splitlines()
    try:
        entities = message.get_entities_text() if message.entities else []
    except Exception:
        entities = []
    for entity, shown in entities:
        url = getattr(entity, "url", None) or shown
        line = next((l for l in lines if shown and shown in l), shown)
        found.append((url, shown if getattr(entity, "url", None) else line))
    for line in lines:
        for match in list(LINK.finditer(line)) + list(START_LINK.finditer(line)):
            found.append((match.group(0), line))
    for button in _buttons(message):
        if getattr(button, "url", None):
            found.append((button.url, button.text or ""))
    seen, unique = set(), []
    for url, name in found:
        if url not in seen and (LINK.search(url) or START_LINK.search(url)):
            seen.add(url)
            unique.append((url, name))
    return unique


def _useful(message) -> bool:
    return bool(_results(message) or _links(message) or getattr(message, "document", None))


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
        self.files: dict[str, str] = read_dict(store)  # result id -> id of the video message the bot sent
        self.locks: dict[str, asyncio.Lock] = {}
        self.silent: dict[str, tuple[int, float]] = {}  # username -> (times in a row, when last)

    def _lock(self, username: str) -> asyncio.Lock:
        # One conversation with each bot at a time, or answers would get mixed up.
        if username not in self.locks:
            self.locks[username] = asyncio.Lock()
        return self.locks[username]

    def _save(self):
        tmp = self.store.with_name(self.store.name + f".{os.getpid()}-{threading.get_ident()}-{time.monotonic_ns()}.tmp")
        tmp.write_text(json.dumps(self.files), "utf-8")
        os.replace(tmp, self.store)

    @staticmethod
    def is_bot_result(vid: str) -> bool:
        return vid.startswith("bot" + SEPARATOR)

    def awake(self) -> list[str]:
        """The bots worth asking now: not those that keep silent (blocked, down, never started)."""
        return [u for u in self.usernames
                if self.silent.get(u, (0, 0))[0] < SILENT_TIMES or time.monotonic() - self.silent[u][1] > REST_SECONDS]

    def _answered(self, username: str, yes: bool):
        if yes:
            self.silent.pop(username, None)
            return
        times = self.silent.get(username, (0, 0))[0] + 1
        self.silent[username] = (times, time.monotonic())
        if times == SILENT_TIMES:
            print(f"The bot @{username} does not answer; it is not asked for {REST_SECONDS // 60} minutes")

    async def search(self, query: str, pages: int = PAGES, minutes: int = MIN_MINUTES) -> list[dict]:
        asked = self.awake() or self.usernames
        answers = await asyncio.gather(*(self._search(u, query, pages, minutes) for u in asked), return_exceptions=True)
        found = []
        for username, answer in zip(asked, answers):
            if isinstance(answer, BaseException):
                self._answered(username, False)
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

    async def _search(self, username: str, query: str, pages: int = PAGES, minutes: int = MIN_MINUTES) -> list[dict]:
        client = self.telegram.client
        async with self._lock(username):
            bot = await client.get_input_entity(username)
            sent = await client.send_message(bot, query)
            message = await self._wait(bot, lambda m: m.id > sent.id and not getattr(m, "out", False) and _useful(m), ANSWER_SECONDS)
            if message is None:
                replies = [m for m in await client.get_messages(bot, limit=3) if m.id > sent.id]
                self._answered(username, bool(replies))
                said = (replies[0].message or "").replace("\n", " ")[:200] if replies else "nothing"
                print(f"The bot @{username} gave no videos for \"{query}\". It answered: {said}")
                return []
            self._answered(username, True)
            # The bot may send a few messages: videos, or the list in more than one message.
            await asyncio.sleep(1.5)
            answers = [m for m in await client.get_messages(bot, limit=12) if m.id > sent.id and not getattr(m, "out", False)]
            found = await self._from_links(username, [m for m in answers if _links(m)])
            for m in answers:
                video = self.telegram.video(m) if getattr(m, "document", None) else None
                if video:
                    found.append(video)
            if not _results(message):
                return found
            for number in range(1, pages + 1):
                if message is None:
                    break
                found += self._read(username, message, _page(message) or number, minutes)
                if number < pages:
                    message = await self._turn(bot, message, "הבא")
            return found

    async def _from_links(self, username: str, messages: list) -> list[dict]:
        """Videos behind the links in the bot's answer."""
        client = self.telegram.client
        posts: dict[str, list[int]] = {}
        videos = []
        for message in messages:
            for url, name in _links(message):
                start = START_LINK.search(url)
                if start:
                    clean = _clean(LINK.sub("", START_LINK.sub("", name))) or start.group(2)
                    videos.append(self._result(username, "start", 0, start.group(2).encode(), clean, None, message))
                    videos[-1]["id"] = SEPARATOR.join(["bot", start.group(1), "start", "0", base64.urlsafe_b64encode(start.group(2).encode()).decode()])
                    continue
                post = LINK.search(url)
                channel = f"-100{post.group(2)}" if post.group(1) else post.group(2)
                ids = posts.setdefault(channel, [])
                if len(ids) < LINKS_READ:
                    ids.append(int(post.group(3)))
        for channel, ids in posts.items():
            try:
                entity = await client.get_input_entity(int(channel) if channel.lstrip("-").isdigit() else channel)
                for post in await client.get_messages(entity, ids=ids):
                    video = self.telegram.video(post) if post is not None else None
                    if video:
                        videos.append(video)
            except Exception as error:  # A private channel the account is not in, a deleted post.
                print(f"Could not read the posts @{username} linked in {channel}: {error!r}")
        return videos

    def _result(self, username: str, message_id, page: int, data: bytes, name: str, minutes, message) -> dict:
        quality = QUALITY.search(name)
        return {
            "id": SEPARATOR.join(["bot", username, str(message_id), str(page), base64.urlsafe_b64encode(data).decode()]),
            **parse_name(name),
            "file_name": name,
            "caption": "",
            "size": None,
            "duration": minutes * 60 if minutes else None,
            "mime": "video/mp4",
            "quality": quality.group(1).lower().replace("4k", "2160p") if quality else None,
            "chat": f"@{username}",
            "date": message.date.isoformat() if message.date else None,
            "has_thumb": False,
        }

    def _read(self, username: str, message, page: int, shortest: int = MIN_MINUTES) -> list[dict]:
        videos = []
        for button in _results(message):
            text = _clean(button.text)
            duration = DURATION.search(text)
            minutes = int(duration.group(1)) if duration else None
            if minutes is not None and minutes < shortest:
                continue
            name = DURATION.sub("", text).strip()
            if name:
                videos.append(self._result(username, message.id, page, button.data, name, minutes, message))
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
            if message_id == "start":  # A link that starts the bot with a code: the bot answers with the file.
                latest = (await client.get_messages(bot, limit=1) or [SimpleNamespace(id=0)])[0].id
                await client.send_message(bot, "/start " + base64.urlsafe_b64decode(data).decode())
                return self._remember(vid, await self._wait(
                    bot, lambda m: m.id > latest and self.telegram.video(m) is not None, FILE_SECONDS
                ))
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
            return self._remember(vid, sent)

    def _remember(self, vid: str, sent) -> str:
        if sent is None:
            raise KeyError(vid)
        real = self.telegram.video(sent)["id"]
        self.files[vid] = real
        self._save()
        return real
