"""Searches that found nothing yet: "tell me when it arrives".

Each profile keeps its own list. Every couple of hours the Mac searches again (the chats and the
search bots); when something turns up, the profile gets a notification on its phones and a note
on its home page, until it opens the search or puts the note away.
"""
from __future__ import annotations

import asyncio
import time

MAX_ITEMS = 30
CHECK_EVERY = 2 * 3600  # Seconds between two searches for the same thing.
GIVE_UP_AFTER = 180 * 86400  # Nothing in half a year: the wish is dropped.


def norm(query: str) -> str:
    return " ".join((query or "").split())[:120]


class Wanted:
    def __init__(self, state, look, notify, visible, pause: float = 20):
        """look(query) -> titles found now; notify(profile_id, item) tells the profile;
        visible(person, titles) keeps what this profile may see (kids' profile, hidden kinds)."""
        self.state = state
        self.look = look
        self.notify = notify
        self.visible = visible
        self.pause = pause  # Between two searches, so Telegram is never asked in a burst.
        self.running = False

    @staticmethod
    def items(person: dict) -> list[dict]:
        return person.setdefault("wanted", [])

    def add(self, person: dict, query: str) -> dict | None:
        query = norm(query)
        if not query:
            return None
        items = self.items(person)
        same = next((i for i in items if i["q"].lower() == query.lower()), None)
        if same:
            if same.get("found"):  # Asked again after it arrived once: wait for it anew.
                same.pop("found", None)
                same["checked"] = 0
            return same
        now = time.time()
        item = {"q": query, "at": now, "checked": now}
        items.insert(0, item)
        del items[MAX_ITEMS:]
        self.state.save()
        return item

    def remove(self, person: dict, query: str) -> bool:
        items = self.items(person)
        keep = [i for i in items if i["q"].lower() != norm(query).lower()]
        if len(keep) == len(items):
            return False
        items[:] = keep
        self.state.save()
        return True

    def opened(self, person: dict, query: str):
        """The profile opened the search of something that arrived: the note has done its job."""
        items = self.items(person)
        keep = [i for i in items if not (i.get("found") and i["q"].lower() == norm(query).lower())]
        if len(keep) != len(items):
            items[:] = keep
            self.state.save()

    @staticmethod
    def public(person: dict) -> list[dict]:
        return [{"q": i["q"], "at": i["at"], "found": i.get("found")} for i in person.get("wanted") or []]

    async def check(self, now: float | None = None, force: bool = False) -> int:
        """Search again for every wish that is due. Returns how many arrived."""
        if self.running:
            return 0
        self.running = True
        arrived = 0
        try:
            now = now or time.time()
            answers: dict[str, list] = {}  # The same search for two profiles is made once.
            for pid, person in list((self.state.data.get("people") or {}).items()):
                items = person.get("wanted") or []
                for item in list(items):
                    if item.get("found"):
                        continue
                    if now - item["at"] > GIVE_UP_AFTER:
                        items.remove(item)
                        self.state.save()
                        continue
                    if not force and now - item.get("checked", 0) < CHECK_EVERY:
                        continue
                    key = item["q"].lower()
                    if key not in answers:
                        if answers:
                            await asyncio.sleep(self.pause)
                        try:
                            answers[key] = await self.look(item["q"])
                        except Exception as error:  # Telegram away: the next round tries again.
                            print(f"Could not search again for {item['q']!r}: {error!r}")
                            continue
                    item["checked"] = now
                    titles = self.visible(person, answers[key] or [])
                    if titles:
                        first = titles[0]
                        item["found"] = {"at": now, "count": len(titles),
                                         "name": (first.get("meta") or {}).get("name") or first.get("title") or item["q"],
                                         "poster": (first.get("meta") or {}).get("poster")}
                        arrived += 1
                        try:
                            await self.notify(pid, item)
                        except Exception as error:
                            print(f"Could not tell about {item['q']!r}: {error!r}")
                    self.state.save()
        finally:
            self.running = False
        return arrived
