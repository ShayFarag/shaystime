"""The Telegram side: search for videos across the account's chats, and stream any part of a file."""

from __future__ import annotations

import asyncio
import re

from telethon import TelegramClient, errors, events, utils
from telethon.tl.types import (
    DocumentAttributeFilename,
    DocumentAttributeVideo,
    InputMessagesFilterDocument,
    InputMessagesFilterVideo,
    Message,
)

from .parse import parse_name

VIDEO_EXT = re.compile(r"\.(mkv|mp4|avi|mov|m4v|webm|ts|wmv|flv)$", re.IGNORECASE)
QUALITY = re.compile(r"\b(2160p|4k|1080p|720p|576p|480p|360p)\b", re.IGNORECASE)
CHUNK = 512 * 1024  # Telegram serves files in parts; this is the largest part it allows.
DEEP_CHATS = 10  # A search looks again inside the chats with the most results...
DEEP_SECONDS = 20.0  # ...for at most this long.


def quality_from_size(width: int | None, height: int | None) -> str | None:
    """The usual name of a picture size. Wide films (1920x800) count by their width."""
    if not width or not height:
        return None
    width, height = max(width, height), min(width, height)  # Phone videos are tall.
    if width >= 3200 or height >= 2000:
        return "2160p"
    if width >= 1800 or height >= 1000:
        return "1080p"
    if width >= 1200 or height >= 700:
        return "720p"
    if height >= 540:
        return "576p"
    if height >= 440:
        return "480p"
    return "360p"


def video_id(message: Message) -> str:
    return f"{utils.get_peer_id(message.peer_id)}:{message.id}"


def _file_info(message: Message) -> dict | None:
    document = message.document
    if document is None:
        return None
    name = None
    duration = None
    width = height = None
    for attribute in document.attributes:
        if isinstance(attribute, DocumentAttributeFilename):
            name = attribute.file_name
        elif isinstance(attribute, DocumentAttributeVideo):
            duration = attribute.duration
            width, height = attribute.w, attribute.h
            if getattr(attribute, "round_message", False):
                return None
    mime = document.mime_type or ""
    is_video = mime.startswith("video/") or (name and VIDEO_EXT.search(name))
    if not is_video:
        return None
    if duration is not None and duration < 60 and document.size < 20 * 1024 * 1024:
        return None  # A short clip, not a movie or an episode.
    return {"name": name, "mime": mime or "video/mp4", "size": document.size, "duration": duration,
            "width": width, "height": height}


class Telegram:
    skip: dict = {}  # Chats whose results are left out of every search (the app sets it).

    def __init__(self, session_path: str, api_id: int, api_hash: str):
        self.client = TelegramClient(session_path, api_id, api_hash, connection_retries=2, retry_delay=2)
        self.messages: dict[str, Message] = {}
        self.authorized = False
        self.asked_to_wait = 0  # Seconds Telegram asked to wait during the last search_many.
        self.bots = None  # SearchBots, set by the app when search bots are configured.

    async def login(self):
        """First run: asks for the phone number, the login code and the two-step
        verification password, if any, in the terminal."""
        await self.client.start()
        self.authorized = True

    async def keep_connected(self, on_connect):
        """Shay's Time also works without internet (downloads only); connect whenever possible."""
        while True:
            if not self.client.is_connected():
                try:
                    await self.client.connect()
                    self.authorized = await self.client.is_user_authorized()
                    if self.authorized:
                        print("Connected to Telegram.")
                        on_connect()
                    else:
                        print("Not logged in to Telegram. Close this window and start Shay's Time again to log in.")
                except (OSError, ConnectionError, asyncio.TimeoutError):
                    print("No connection to Telegram; downloaded videos still play. Trying again shortly.")
            elif self.authorized:
                on_connect()  # Telethon may have reconnected by itself; resume waiting downloads.
            await asyncio.sleep(15)

    def connected(self) -> bool:
        return self.client.is_connected() and self.authorized

    async def tell_owner(self, text: str, reply_to: int | None = None) -> int:
        """Writes to the account's own Saved Messages, which only the owner can read or write."""
        sent = await self.client.send_message("me", text, reply_to=reply_to, link_preview=False)
        return sent.id

    def on_owner_message(self, callback):
        """Calls callback(text, reply_to_id) for each message the owner writes in Saved Messages."""
        async def handler(event):
            if not event.is_private or not event.message.out:
                return
            me = await self.client.get_me(input_peer=True)
            if event.chat_id != me.user_id:
                return
            try:
                await callback(event.raw_text or "", event.message.reply_to_msg_id)
            except Exception as error:  # A failed answer must not stop the other updates.
                print("Answering in Saved Messages failed:", error)
        self.client.add_event_handler(handler, events.NewMessage(outgoing=True))

    async def inspect(self, peer: str, limit: int = 400) -> list[dict]:
        """The latest posts of one chat, each with what kind of post it is, to explain what the
        library takes from it: a video file, or a poster with a link, a zip file, a short clip..."""
        entity = await self.client.get_entity(int(peer))
        username = getattr(entity, "username", None)
        out = []
        async for message in self.client.iter_messages(entity, limit=limit):
            text = (message.message or "").strip()
            first = text.split("\n")[0][:90]
            link = f"https://t.me/{username}/{message.id}" if username else f"https://t.me/c/{str(peer).replace('-100', '', 1)}/{message.id}"
            item = {"msg": message.id, "date": message.date.isoformat() if message.date else None, "text": first, "link": link}
            video = self.video(message, keep=False)
            if video:
                item.update(kind="video", video=video)
            elif message.document is not None:
                info = message.document
                name = next((a.file_name for a in info.attributes if isinstance(a, DocumentAttributeFilename)), "") or ""
                is_video = (info.mime_type or "").startswith("video/") or VIDEO_EXT.search(name)
                item.update(kind="short" if is_video else "file", name=name[:90])
            else:
                buttons = [b for row in getattr(message.reply_markup, "rows", None) or [] for b in row.buttons]
                has_link = "t.me/" in text or "http" in text or any(getattr(b, "url", None) for b in buttons)
                if has_link:
                    item["kind"] = "link"
                elif message.photo is not None:
                    item["kind"] = "photo"
                elif text:
                    item["kind"] = "text"
                else:
                    continue
            out.append(item)
        return out

    async def stop(self):
        await self.client.disconnect()

    def video(self, message: Message, chat_name: str | None = None, keep: bool = True) -> dict | None:
        """A video message as the library sees it, or None for anything else. keep=False when
        reading whole chats, which would otherwise hold every message in memory."""
        info = _file_info(message)
        if info is None:
            return None
        vid = video_id(message)
        if keep:
            self.messages[vid] = message
        parsed = parse_name(info["name"], message.message)
        quality = QUALITY.search(f"{info['name'] or ''} {message.message or ''}")
        if chat_name is None:
            chat_name = utils.get_display_name(message.chat) if message.chat else ""
        return {
            "id": vid,
            **parsed,
            "file_name": info["name"] or (message.message or "").split("\n")[0][:80],
            "caption": (message.message or "")[:400],
            "size": info["size"],
            "duration": info["duration"],
            "mime": info["mime"],
            # The name says it; otherwise the picture size Telegram reports.
            "quality": quality.group(1).lower().replace("4k", "2160p") if quality
            else quality_from_size(info["width"], info["height"]),
            "chat": chat_name,
            "date": message.date.isoformat() if message.date else None,
            "has_thumb": bool(message.document.thumbs),
        }

    async def chats(self, limit: int | None = None):
        """The account's channels, groups and chats, most recently active first."""
        async for dialog in self.client.iter_dialogs(limit=limit):
            yield dialog

    async def history(self, entity, chat_name: str, min_id: int = 0, before_id: int = 0, limit: int = 600):
        """Videos of one chat, newest first: those newer than min_id, or else those older than
        before_id (0: from the newest). Returns (videos, where to go on reading further back),
        the second being None once the chat's first post was reached."""
        found: dict[str, dict] = {}
        go_on = None
        for filter_type in (InputMessagesFilterVideo(), InputMessagesFilterDocument()):
            count, oldest = 0, None
            async for message in self.client.iter_messages(
                entity, filter=filter_type, min_id=min_id, offset_id=before_id, limit=limit
            ):
                count += 1
                oldest = message.id
                video = self.video(message, chat_name, keep=False)
                if video:
                    found[video["id"]] = video
            if count >= limit and oldest:
                # This kind of post goes further back: carry on from the newest place where one
                # of the two stopped, so nothing in between is skipped.
                go_on = max(go_on or 0, oldest)
        return list(found.values()), go_on

    async def search(self, query: str, limit: int = 1000) -> list[dict]:
        return await self.search_many([query], limit=limit)

    async def search_many(self, queries: list[str], deep: list[str] | None = None, limit: int = 1000,
                          chats: int = DEEP_CHATS, wait: float = DEEP_SECONDS) -> list[dict]:
        """Every query in all the account's chats at once (Telegram's global search), then the
        `deep` queries again inside each chat that had results. The global search returns only
        part of what there is (one season of a show, not all seven); inside a chat Telegram
        finds everything. self.last_search says what came from where."""
        found: dict[str, dict] = {}
        where: dict[int, dict] = {}  # Chat id -> {"peer", "name", "hits"}

        async def run_global(query, filter_type):
            async for message in self.client.iter_messages(None, search=query, filter=filter_type, limit=limit):
                if str(message.chat_id) in self.skip:
                    continue
                video = self.video(message)
                if not video:
                    continue
                found[video["id"]] = video
                chat_id = message.chat_id
                if chat_id is not None:
                    entry = where.setdefault(chat_id, {"peer": None, "name": video["chat"], "hits": 0})
                    entry["hits"] += 1
                    if entry["peer"] is None:
                        try:
                            entry["peer"] = await message.get_input_chat()
                        except Exception:
                            pass

        jobs = [run_global(q, f) for q in queries for f in (InputMessagesFilterVideo(), InputMessagesFilterDocument())]
        results = await asyncio.gather(*jobs, return_exceptions=True)
        self.asked_to_wait = max((getattr(r, "seconds", 0) or 0 for r in results if isinstance(r, BaseException)), default=0)
        if all(isinstance(r, BaseException) for r in results):
            raise results[0]
        first = len(found)

        deep = queries if deep is None else deep
        busiest = sorted((c for c in where.values() if c["peer"] is not None), key=lambda c: -c["hits"])[:chats]
        gate = asyncio.Semaphore(4)
        added: dict[str, int] = {}

        async def run_deep(chat, query, filter_type):
            async with gate:
                async for message in self.client.iter_messages(chat["peer"], search=query, filter=filter_type, limit=limit * 3):
                    video = self.video(message, chat["name"])
                    if video and video["id"] not in found:
                        found[video["id"]] = video
                        added[chat["name"]] = added.get(chat["name"], 0) + 1

        tasks = [asyncio.ensure_future(run_deep(c, q, f)) for c in busiest for q in deep
                 for f in (InputMessagesFilterVideo(), InputMessagesFilterDocument())]
        if tasks:
            done, pending = await asyncio.wait(tasks, timeout=wait)
            for task in pending:  # A slow chat does not hold the page up: what came in is shown.
                task.cancel()
            for task in done:
                if not task.cancelled() and task.exception():
                    self.asked_to_wait = max(self.asked_to_wait, getattr(task.exception(), "seconds", 0) or 0)
                    print(f"A chat could not be searched: {task.exception()!r}")
        self.last_search = {"global": first, "deep": len(found) - first, "chats": len(busiest),
                            "from": {c["name"]: c["hits"] for c in busiest}, "added": added}
        return list(found.values())

    async def message(self, vid: str, refresh: bool = False) -> Message:
        if self.bots and self.bots.is_bot_result(vid):
            vid = await self.bots.resolve(vid)  # Asks the bot for the file the first time.
        if not refresh and vid in self.messages:
            return self.messages[vid]
        peer_id, message_id = vid.rsplit(":", 1)
        entity = await self.client.get_input_entity(int(peer_id))
        message = await self.client.get_messages(entity, ids=int(message_id))
        if message is None or message.document is None:
            raise KeyError(vid)
        self.messages[vid] = message
        return message

    async def thumbnail(self, vid: str) -> bytes | None:
        message = await self.message(vid)
        if not message.document.thumbs:
            return None
        return await self.client.download_media(message, file=bytes, thumb=-1)

    async def stream(self, vid: str, start: int, end: int):
        """Yield bytes start..end (inclusive) of the file, fetching only those parts."""
        message = await self.message(vid)
        position = start  # The next byte to send.
        for attempt in range(2):
            aligned = position - position % CHUNK
            skip = position - aligned
            try:
                async for chunk in self.client.iter_download(
                    message.document, offset=aligned, request_size=CHUNK, file_size=message.document.size
                ):
                    chunk = bytes(chunk[skip:]) if skip else bytes(chunk)
                    skip = 0
                    remaining = end - position + 1
                    if len(chunk) >= remaining:
                        yield chunk[:remaining]
                        return
                    position += len(chunk)
                    yield chunk
                return
            except errors.FileReferenceExpiredError:
                if attempt:
                    raise
                message = await self.message(vid, refresh=True)
