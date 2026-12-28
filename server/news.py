"""New episodes of the shows on a profile's list: a row on its home page, and a notification
on its phone.

Each profile keeps the episodes each show on its list had when last looked at. When the library
has more, the new ones that were posted lately are news. Older episodes the library only now
reads (it reads big channels from the newest post back) are not news, so nobody gets a pile of
"new episode" alerts for episodes posted years ago.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path

from .foryou import disliked

RECENT_DAYS = 4  # An episode posted earlier than this is not news.
KEEP_DAYS = 14  # A news item stays on the home page this long, unless watched first.


def episodes_of(title: dict) -> dict[str, float]:
    """'season:episode' -> when its newest copy was posted (seconds), for one show."""
    out = {}
    for season in title.get("seasons") or []:
        for episode in season.get("episodes") or []:
            dates = [posted(v.get("date")) for v in episode.get("versions") or []]
            out[f"{season['season']}:{episode['episode']}"] = max(dates, default=0.0)
    return out


def posted(date: str | None) -> float:
    if not date:
        return 0.0
    try:
        moment = datetime.fromisoformat(date)
    except ValueError:
        return 0.0
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.timestamp()


def check(people: dict, by_key: dict, now: float | None = None) -> list[tuple[str, dict]]:
    """Compares each profile's shows with the library; returns (profile id, news item) for each
    new episode, and records it on the profile."""
    now = now or time.time()
    found = []
    for pid, person in people.items():
        known = person.setdefault("episodes_known", {})
        news = person.setdefault("news", [])
        watching = {m["key"] for m in person.get("mylist") or []}
        unwanted = disliked(person)  # "Not for me": known, but not told about.
        for key in watching:
            title = by_key.get(key)
            if not title or title.get("kind") != "series":
                continue
            current = episodes_of(title)
            before = known.get(key)
            known[key] = sorted(current)
            if before is None:
                continue  # Just added to the list: what it has now is not news.
            for ep in sorted(set(current) - set(before), key=lambda e: tuple(int(x) for x in e.split(":"))):
                if now - current[ep] > RECENT_DAYS * 86400:
                    continue
                season, episode = (int(x) for x in ep.split(":"))
                name = (title.get("meta") or {}).get("name") or title["title"]
                if key in unwanted:
                    continue
                item = {"key": key, "name": name, "season": season, "episode": episode, "at": now}
                news.append(item)
                found.append((pid, item))
        for key in list(known):
            if key not in watching:
                del known[key]
        person["news"] = [n for n in news if now - n["at"] < KEEP_DAYS * 86400][-50:]
    return found


def unseen(person: dict, by_key: dict) -> list[dict]:
    """The news still worth showing: not watched yet, newest first, one per show."""
    started = set()
    for p in (person.get("progress") or {}).values():
        if p.get("key"):
            started.add((p["key"], p.get("subtitle") or ""))
    out, shows = [], set()
    for item in sorted(person.get("news") or [], key=lambda n: -n["at"]):
        if item["key"] in shows or item["key"] not in by_key:
            continue
        if item.get("dismissed"):
            shows.add(item["key"])  # "סבבה": nothing more about this show until a newer episode.
            continue
        label = f"עונה {item['season']} · פרק {item['episode']}"
        if (item["key"], label) in started:
            continue
        shows.add(item["key"])
        out.append(item)
    return out


class Push:
    """Web Push to phones that turned notifications on (an app on the home screen, iOS 16.4+)."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.key_file = folder / "push-key.pem"
        self._vapid = None
        try:
            from py_vapid import Vapid  # noqa: F401
            import pywebpush  # noqa: F401

            self.available = True
        except Exception:
            self.available = False

    def vapid(self):
        if self._vapid is None:
            from py_vapid import Vapid

            if self.key_file.exists():
                self._vapid = Vapid.from_file(str(self.key_file))
            else:
                self._vapid = Vapid()
                self._vapid.generate_keys()
                self.folder.mkdir(parents=True, exist_ok=True)
                self._vapid.save_key(str(self.key_file))
        return self._vapid

    def public_key(self) -> str:
        import base64

        from cryptography.hazmat.primitives import serialization

        raw = self.vapid().public_key.public_bytes(serialization.Encoding.X962,
                                                   serialization.PublicFormat.UncompressedPoint)
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")

    def send(self, subscription: dict, payload: dict) -> bool:
        """False when the phone turned notifications off (the subscription is gone); raises when
        the notification could not be sent."""
        from pywebpush import WebPushException, webpush

        try:
            webpush(subscription, json.dumps(payload, ensure_ascii=False), vapid_private_key=self.vapid(),
                    vapid_claims={"sub": "mailto:noreply@shaystime.app"}, ttl=86400, timeout=10)
            return True
        except WebPushException as error:
            status = getattr(getattr(error, "response", None), "status_code", None)
            if status in (404, 410):
                return False
            # Never the error itself: it may hold the phone's private address.
            raise RuntimeError(f"the notification service answered {status}") from None
        except Exception as error:
            raise RuntimeError(type(error).__name__) from None


QUALITY_RANK = {"360p": 0, "480p": 1, "576p": 2, None: 3, "720p": 4, "1080p": 6, "2160p": 7}


def better_versions(people: dict, by_key: dict) -> list[tuple[str, dict]]:
    """Movies on a profile's list that now have a better copy than before (a 1080p or 4K one
    where there was only a lower one): (profile id, item) for each, remembered on the profile."""
    found = []
    for pid, person in people.items():
        known = person.setdefault("quality_known", {})
        listed = {m["key"] for m in person.get("mylist") or []}
        for key in listed:
            title = by_key.get(key)
            if not title or title.get("kind") != "movie" or not title.get("versions"):
                continue
            best = max(title["versions"], key=lambda v: QUALITY_RANK.get(v.get("quality"), 3))
            rank = QUALITY_RANK.get(best.get("quality"), 3)
            before = known.get(key)
            known[key] = max(rank, before or 0)
            if before is not None and key not in disliked(person) and rank > before and rank >= QUALITY_RANK["1080p"]:
                name = (title.get("meta") or {}).get("name") or title["title"]
                found.append((pid, {"key": key, "name": name, "quality": best.get("quality")}))
        for key in list(known):
            if key not in listed:
                del known[key]
    return found
