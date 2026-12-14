"""The home page library: the movies and shows in the account's own channels and groups.

Telegram has no "browse" request, so the catalog reads the newest videos of every channel and
group, keeps them on disk, and then only asks each chat for what was posted since the last look.
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

from telethon import errors

from .library import group_results, merge_same_titles
from .parse import title_key

PER_CHAT_FIRST = 150  # Newest videos read from a chat the first time.
PER_CHAT_LATER = 60  # New videos read on each later look.
MAX_VIDEOS = 6000  # The oldest are dropped beyond this.
MOVIE_MIN_SECONDS = 40 * 60  # A shorter single video is a clip, not a movie.
MOVIE_MIN_BYTES = 300 * 1024 * 1024  # Used when Telegram does not say how long a video is.
ROW_SIZE = 24


class Catalog:
    def __init__(self, path: Path):
        self.path = path
        self.chats: dict[str, dict] = {}  # peer id -> {"name", "max_id"}
        self.videos: dict[str, dict] = {}  # video id -> video
        self.version = 0  # Goes up whenever the videos change.
        self.scanning = False
        self.progress = (0, 0)  # Chats read so far in this look, out of how many.
        if path.exists():
            try:
                data = json.loads(path.read_text("utf-8"))
                self.chats = data.get("chats", {})
                self.videos = {v["id"]: v for v in data.get("videos", [])}
            except (ValueError, KeyError, TypeError):
                pass

    def save(self):
        newest = sorted(self.videos.values(), key=lambda v: v["date"] or "", reverse=True)[:MAX_VIDEOS]
        self.videos = {v["id"]: v for v in newest}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"chats": self.chats, "videos": newest}, ensure_ascii=False), "utf-8")
        os.replace(tmp, self.path)

    async def scan(self, telegram):
        """Read what is new in every channel and group."""
        self.scanning = True
        try:
            dialogs = [d async for d in telegram.chats() if d.is_channel or d.is_group]
            print(f"Home page: reading {len(dialogs)} channels and groups for new videos…")
            for done, dialog in enumerate(dialogs, 1):
                self.progress = (done - 1, len(dialogs))
                peer = str(dialog.id)
                known = self.chats.get(peer)
                try:
                    found = await telegram.recent_videos(
                        dialog.entity,
                        dialog.name or "",
                        min_id=known["max_id"] if known else 0,
                        limit=PER_CHAT_LATER if known else PER_CHAT_FIRST,
                    )
                except errors.FloodWaitError as error:
                    await asyncio.sleep(error.seconds + 1)
                    continue
                except (errors.RPCError, ValueError) as error:
                    print(f"Skipped {dialog.name!r} for the home page: {error}")
                    continue
                max_id = max((int(v["id"].rsplit(":", 1)[1]) for v in found), default=0)
                self.chats[peer] = {"name": dialog.name or "", "max_id": max(max_id, known["max_id"] if known else 0)}
                if found:
                    for video in found:
                        self.videos[video["id"]] = video
                    self.version += 1
                # Save as it goes, so the home page fills while the first look is still running.
                if found or done % 10 == 0:
                    self.save()
                await asyncio.sleep(0.3)  # Gentle with Telegram.
            self.progress = (len(dialogs), len(dialogs))
            self.save()
            print(f"Home page: ready, {len(self.videos)} videos from {len(dialogs)} channels and groups.")
        finally:
            self.scanning = False

    def merged(self, titles: list[dict]) -> list[dict]:
        """titles() again, with differently named files of the same title (by metadata) as one."""
        keys = {t["key"] for t in titles}
        videos = [{**v, "key": title_key(v["title"])} for v in self.videos.values()]
        videos = [v for v in videos if v["key"] in keys]
        merged = merge_same_titles(videos, titles)
        merged.sort(key=lambda g: g["latest"], reverse=True)
        return merged

    def titles(self) -> list[dict]:
        """Movies and shows, newest first. Single short videos (clips, trailers) are left out."""
        # The key is made again, so videos saved by an older version group the same way.
        groups = group_results([{**v, "key": title_key(v["title"])} for v in self.videos.values()])
        keep = []
        for group in groups:
            if group["kind"] == "movie":
                best = group["versions"][0]
                long_enough = (best["duration"] or 0) >= MOVIE_MIN_SECONDS or (
                    not best["duration"] and (best["size"] or 0) >= MOVIE_MIN_BYTES
                )
                if not long_enough:
                    continue
            keep.append(group)
        keep.sort(key=lambda g: g["latest"], reverse=True)
        return keep


def rows(titles: list[dict], max_chats: int = 8) -> list[dict]:
    """The rows of the home page, as lists of title keys."""
    result = [
        {"name": "חדש בערוצים שלך", "keys": [t["key"] for t in titles[:ROW_SIZE]]},
        {"name": "סדרות", "keys": [t["key"] for t in titles if t["kind"] == "series"][:ROW_SIZE]},
        {"name": "סרטים", "keys": [t["key"] for t in titles if t["kind"] == "movie"][:ROW_SIZE]},
    ]
    by_chat: dict[str, list[str]] = {}
    for t in titles:
        for chat in t["sources"]:
            by_chat.setdefault(chat, []).append(t["key"])
    biggest = sorted(by_chat.items(), key=lambda item: len(item[1]), reverse=True)[:max_chats]
    result += [{"name": chat, "keys": keys[:ROW_SIZE]} for chat, keys in biggest if len(keys) >= 3]
    return [row for row in result if row["keys"]]
