"""Searches remembered on disk: what was found once shows at once the next time, even after a
restart or without internet, and is looked for again quietly in the background."""

from __future__ import annotations

import threading

import json
import os
import time
from pathlib import Path

from .kept import read_dict

MAX_SEARCHES = 300  # The least recent are forgotten beyond this.
FRESH_SECONDS = 60 * 60  # Older answers are shown, then asked of the chats again in the background.
DEPTH = 2  # Searches remembered from before each chat was also searched inside are made again.


def normal(query: str) -> str:
    return " ".join(query.lower().split())


class Found:
    def __init__(self, path: Path):
        self.path = path
        self.searches: dict[str, dict] = read_dict(path)  # query -> {"when", "videos", "bots"}
        self.version = 0
        self.which = list  # Gives the search bots there are now, without those that do not answer.

    def get(self, query: str) -> dict | None:
        entry = self.searches.get(normal(query))
        return entry if entry and entry.get("depth") == DEPTH else None

    def asked_bots(self, query: str) -> bool:
        """Whether every search bot there is now was asked. After a bot is added, names that
        were searched before are asked of the bots once more."""
        entry = self.get(query)
        return bool(entry and entry.get("bots") and set(self.which()) <= set(entry.get("which") or []))

    def stale(self, query: str) -> bool:
        entry = self.get(query)
        return entry is None or time.time() - entry["when"] > FRESH_SECONDS

    def put(self, query: str, videos: list[dict], bots: bool):
        """Remember what a search found. Bot results already known are kept when only the
        chats were asked again."""
        key = normal(query)
        old = self.searches.get(key)
        which = list(self.which())
        if old and not bots and old.get("bots"):
            videos = videos + [v for v in old["videos"] if str(v["id"]).startswith("bot~")]
            bots, which = True, old.get("which") or []
        self.searches[key] = {"when": time.time(), "videos": videos, "bots": bots, "which": which if bots else [], "depth": DEPTH}
        if len(self.searches) > MAX_SEARCHES:
            for oldest in sorted(self.searches, key=lambda k: self.searches[k]["when"])[: len(self.searches) - MAX_SEARCHES]:
                del self.searches[oldest]
        self.version += 1
        self.save()

    def drop(self, vid: str):
        """A video deleted from Telegram leaves every search that found it."""
        changed = False
        for entry in self.searches.values():
            kept = [v for v in entry["videos"] if v["id"] != vid]
            if len(kept) != len(entry["videos"]):
                entry["videos"] = kept
                changed = True
        if changed:
            self.version += 1
            self.save()

    def videos(self) -> list[dict]:
        """Every video any search found, once."""
        seen = {}
        for entry in self.searches.values():
            for video in entry["videos"]:
                seen[video["id"]] = video
        return list(seen.values())

    def save(self):
        tmp = self.path.with_name(self.path.name + f".{os.getpid()}-{threading.get_ident()}-{time.monotonic_ns()}.tmp")
        tmp.write_text(json.dumps(self.searches, ensure_ascii=False), "utf-8")
        os.replace(tmp, self.path)
