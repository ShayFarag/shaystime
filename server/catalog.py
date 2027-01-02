"""The library: every movie and show in the account's own channels and groups.

Telegram has no "browse" request, so the catalog reads the videos of every channel and group
and keeps them in a small database on disk. Each look first takes what was posted since the
last one, then goes on reading further back, page by page, until each chat's whole history is
in. After that, only new posts are read.
"""

from __future__ import annotations

import re

import asyncio
import json
import sqlite3
from pathlib import Path

from telethon import errors

from .library import group_results, merge_same_titles, relevant
from .parse import compact, parse_name

NEW_PER_LOOK = 2000  # New posts read from a chat on each look, at most.
OLDER_PER_LOOK = 600  # Older posts read from a chat on each look, until its history is all in.
MOVIE_MIN_SECONDS = 5 * 60  # Shorter is a trailer or a promo; kids' shows and short films are longer.
MOVIE_MIN_BYTES = 60 * 1024 * 1024  # Used when Telegram does not say how long a video is.
ROW_SIZE = 24


class Catalog:
    def __init__(self, path: Path):
        self.path = path
        self.db = sqlite3.connect(str(path))
        self.db.execute("CREATE TABLE IF NOT EXISTS videos (id TEXT PRIMARY KEY, data TEXT NOT NULL)")
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS chats (peer TEXT PRIMARY KEY, name TEXT, newest INTEGER, oldest INTEGER, complete INTEGER)"
        )
        self.db.commit()
        self.videos: dict[str, dict] = {
            id: json.loads(data) for id, data in self.db.execute("SELECT id, data FROM videos")
        }
        self.chats: dict[str, dict] = {
            peer: {"name": name, "newest": newest, "oldest": oldest, "complete": bool(complete)}
            for peer, name, newest, oldest, complete in self.db.execute("SELECT * FROM chats")
        }
        self.parsed: dict[str, dict] = {}  # video id -> its name read again with today's rules
        self.names: dict[str, str] = {}  # video id -> its names run together, for quick searching
        self.version = 0  # Goes up whenever the videos change.
        # Corrections people made: videos that are not part of the title their name puts them in,
        # and titles that are one though nothing in their names or metadata says so.
        self.apart: dict[str, str] = {}
        self.hidden: dict[str, dict] = {}  # Videos people marked "not a movie or a show".
        self.dropped: dict[str, dict] = {}  # Chats taken out of the app: neither read nor shown.
        self.joined: dict[str, str] = {}
        self.episodes: dict[str, dict] = {}  # Videos people said are episodes of a show.
        self.together: dict[str, str] = {}
        self.collections: dict[str, dict] = {}  # Movies people said are one series of movies.  # Videos people said are one title: id -> a name for the set.
        self.scanning = False
        self.progress = (0, 0)  # Chats read so far in this look, out of how many.
        self._import_old(path.parent / "catalog.json")

    def _import_old(self, old: Path):
        """Videos read by an earlier version, which kept only the newest of each chat."""
        if not old.exists():
            return
        try:
            self.add(json.loads(old.read_text("utf-8")).get("videos", []))
        except (ValueError, KeyError, TypeError):
            pass
        old.rename(old.with_name("catalog.json.old"))

    def add(self, videos: list[dict]):
        rows = []
        for video in videos:
            before = self.videos.get(video["id"]) or {}
            if before.get("show") and not video.get("show"):
                video = {**video, "show": before["show"]}  # Which show it was found for stays known.
            video = {**video, "caption": (video.get("caption") or "")[:200]}
            self.videos[video["id"]] = video
            self.names.pop(video["id"], None)
            self.parsed.pop(video["id"], None)
            rows.append((video["id"], json.dumps(video, ensure_ascii=False)))
        if rows:
            self.db.executemany("INSERT OR REPLACE INTO videos VALUES (?, ?)", rows)
            self.db.commit()
            self.version += 1

    def remove(self, vid: str):
        """A video whose post was deleted from Telegram."""
        if self.videos.pop(vid, None) is not None:
            self.names.pop(vid, None)
            self.parsed.pop(vid, None)
            self.db.execute("DELETE FROM videos WHERE id = ?", (vid,))
            self.db.commit()
            self.version += 1

    def away(self, vid: str) -> bool:
        """Is this video kept off every screen: hidden by hand, or from a chat that was taken out?"""
        return vid in self.hidden or str(vid).split(":")[0] in self.dropped

    def read_share(self, peer: str) -> int:
        """How much of a chat's history is in, 0 to 100 (by message numbers)."""
        chat = self.chats.get(peer) or {}
        if chat.get("complete"):
            return 100
        newest, oldest = chat.get("newest") or 0, chat.get("oldest") or 0
        if not newest or not oldest:
            return 0
        return max(0, min(99, round(100 * (newest - oldest) / newest)))

    def matching(self, query: str) -> list[dict]:
        """The library's videos that a search for query finds by their name."""
        words = [compact(w) for w in query.split() if compact(w)]
        found = []
        for id, video in list(self.videos.items()):  # A copy: the library may grow meanwhile.
            names = self.names.get(id)
            if names is None:
                names = self.names[id] = compact(" ".join([video.get("title") or "", video.get("file_name") or "", video.get("caption") or ""]))
            if words and not self.away(id) and all(w in names for w in words) and relevant(query, video):
                found.append(video)
        return found

    def matching_hidden(self, queries: list[str]) -> list[dict]:
        """The videos people hid that a search would otherwise have found."""
        return [self.videos[id] for id in list(self.hidden) if id in self.videos and any(relevant(q, self.videos[id]) for q in queries)]

    def _save_chat(self, peer: str):
        chat = self.chats[peer]
        self.db.execute(
            "INSERT OR REPLACE INTO chats VALUES (?, ?, ?, ?, ?)",
            (peer, chat["name"], chat["newest"], chat["oldest"], int(chat["complete"])),
        )
        self.db.commit()

    @property
    def reading_back(self) -> int:
        """How many chats still have older history to read."""
        return sum(1 for peer, c in self.chats.items() if not c["complete"] and peer not in self.dropped)

    async def scan(self, telegram, favorites=()):
        """Read what is new in every channel and group, then more of what is older. The chats
        marked as favorites are read first, and five times as much of their history at a time."""
        self.scanning = True
        favorites = set(favorites or ())
        try:
            dialogs = [d async for d in telegram.chats() if d.is_channel or d.is_group]
            dialogs.sort(key=lambda d: str(d.id) not in favorites)
            print(f"Library: reading {len(dialogs)} channels and groups…")
            for done, dialog in enumerate(dialogs, 1):
                self.progress = (done - 1, len(dialogs))
                peer = str(dialog.id)
                if peer in self.dropped:
                    continue
                chat = self.chats.setdefault(peer, {"name": "", "newest": 0, "oldest": 0, "complete": False})
                chat["name"] = dialog.name or chat["name"]
                try:
                    if chat["newest"]:  # What was posted since the last look.
                        new, _ = await telegram.history(dialog.entity, chat["name"], min_id=chat["newest"], limit=NEW_PER_LOOK)
                        self.add(new)
                        chat["newest"] = max([chat["newest"]] + [_message_id(v) for v in new])
                    if not chat["complete"]:  # Further back, until the whole history is in.
                        older, go_on = await telegram.history(
                            dialog.entity, chat["name"], before_id=chat["oldest"],
                            limit=OLDER_PER_LOOK * (5 if peer in favorites else 1),
                        )
                        self.add(older)
                        if not chat["newest"]:
                            chat["newest"] = max([_message_id(v) for v in older], default=0) or getattr(dialog, "top_id", 0) or 1
                        chat["oldest"] = go_on or 0
                        chat["complete"] = go_on is None
                except errors.FloodWaitError as error:
                    print(f"Telegram asked to wait {error.seconds} seconds before reading more.")
                    await asyncio.sleep(error.seconds + 1)
                    continue
                except (errors.RPCError, ValueError) as error:
                    print(f"Skipped {dialog.name!r} for the library: {error}")
                    continue
                self._save_chat(peer)
                await asyncio.sleep(0.3)  # Gentle with Telegram.
            self.progress = (len(dialogs), len(dialogs))
            left = self.reading_back
            more = f"; still reading further back in {left} of them" if left else ""
            print(f"Library: {len(self.videos)} videos from {len(dialogs)} channels and groups{more}.")
        finally:
            self.scanning = False

    def titles(self) -> list[dict]:
        """Movies and shows, newest first. Single short videos (clips, trailers) are left out."""
        groups = group_results(self._current())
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

    def merged(self, titles: list[dict]) -> list[dict]:
        """titles() again, with differently named files of the same title (by metadata) as one."""
        keys = {t["key"].split("~")[0] for t in titles} | {t["key"] for t in titles}
        videos = [v for v in self._current() if v["key"] in keys]
        merged = merge_same_titles(videos, titles, self.joined, self.together)
        merged.sort(key=lambda g: g["latest"], reverse=True)
        return merged


    def _current(self) -> list[dict]:
        """The videos with their names read again, so improvements to reading names apply to
        videos read by an earlier version too."""
        out = []
        for id, video in list(self.videos.items()):  # A copy: the library may grow meanwhile.
            if self.away(id):
                continue
            parsed = self.parsed.get(id)
            if parsed is None:
                parsed = self.parsed[id] = parse_name(video.get("file_name"), video.get("caption"))
            out.append(self.corrected({**video, **parsed}))
        return out

    def corrected(self, row: dict) -> dict:
        """A video with the corrections people made to it."""
        id = row["id"]
        if row.get("show"):  # Found for a show that lacked this episode (see complete.py).
            row = {**row, **row["show"], "kind": "series"}
        fix = self.episodes.get(id)
        if fix:
            row = {**row, "key": fix["key"], "title": fix["title"], "season": fix["season"], "episode": fix["episode"], "kind": "series"}
        if id in self.apart:
            row = {**row, "key": apart_key(row["key"], id)}
        return row


def apart_key(key: str, vid: str) -> str:
    """The key of a video marked as not part of the title its name puts it in: a title of its own."""
    return f"{key}~apart{re.sub(r'[^0-9]', '', vid)[-12:]}"


def _message_id(video: dict) -> int:
    return int(str(video["id"]).rsplit(":", 1)[1])


def rows(titles: list[dict], max_chats: int = 0) -> list[dict]:
    """The rows of the home page, as lists of title keys."""
    result = [
        {"id": "new", "name": "עלה לאחרונה בערוצים שלך", "keys": [t["key"] for t in titles[:ROW_SIZE]]},
    ]
    by_chat: dict[str, list[str]] = {}
    for t in titles:
        for chat in t["sources"]:
            by_chat.setdefault(chat, []).append(t["key"])
    biggest = sorted(by_chat.items(), key=lambda item: len(item[1]), reverse=True)[:max_chats]
    result += [{"name": chat, "keys": keys[:ROW_SIZE]} for chat, keys in biggest if len(keys) >= 3]
    return [row for row in result if row["keys"]]
