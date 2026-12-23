"""Filling in shows: how many seasons and episodes a show has is asked from TMDB, what the
library lacks is looked for in Telegram, first in the account's chats and then with the search
bots, and what is found goes into the library.

Every show with something missing gets its turn by itself, the ones people watch first; a show
that still lacks something is tried again after a day, then more and more rarely. The button on
a show's page puts it first in line.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import time
from pathlib import Path

from .kept import read_dict
from .library import _year_in_run
from .parse import compact, parse_name, title_key

HEBREW = re.compile(r"[\u0590-\u05ff]")
DAY = 86400
WAITS = [1, 3, 7, 14, 30]  # Days until a show that still lacks something is tried again.
BOT_QUERIES_A_DAY = 250  # What the Mac asks each bot by itself; a person's button is not counted.
CHUNK = 3  # Searches made at once, so Telegram is not asked in a burst.


# ---------- what is missing ----------
def gaps(t: dict) -> dict | None:
    """{expected, have, missing: {season: [episodes]}, run} by the counts TMDB gives; None when
    they are not known. run: the files number the whole show in one go (1 to 60)."""
    counts = {int(s): n for s, n in ((t.get("meta") or {}).get("season_counts") or {}).items() if str(s).isdigit() and int(s) > 0 and n}
    if not counts or t.get("kind") != "series":
        return None
    have = {s["season"]: {n for e in s["episodes"] for n in range(e["episode"], (e.get("last") or e["episode"]) + 1)} for s in t.get("seasons") or []}
    total = sum(counts.values())
    if len(counts) > 1 and set(have) == {1} and counts.get(1) and max(have[1], default=0) > counts[1] + 2:
        missing = [n for n in range(1, total + 1) if n not in have[1]]
        return {"expected": total, "have": total - len(missing), "missing": {1: missing} if missing else {}, "run": True, "counts": counts}
    missing, got = {}, 0
    for season, count in sorted(counts.items()):
        mine = have.get(season) or set()
        if mine and max(mine) > count + 2:
            got += count  # Numbered another way (in parts, for one): no guess about what is missing.
            continue
        lacks = [n for n in range(1, count + 1) if n not in mine]
        got += count - len(lacks)
        if lacks:
            missing[season] = lacks
    return {"expected": total, "have": got, "missing": missing, "run": False, "counts": counts}


def count_missing(g: dict | None) -> int:
    return sum(len(e) for e in g["missing"].values()) if g else 0


# ---------- what to ask ----------
def search_names(t: dict, more: list[str] = ()) -> list[str]:
    """The show's names, Hebrew and English in turn (files are named in either)."""
    m = t.get("meta") or {}
    names = [n.strip() for n in (m.get("name"), m.get("original"), m.get("name_en"), t.get("title"), *more) if n and len(compact(n)) > 1]
    seen, unique = set(), []
    for n in names:
        if compact(n) not in seen:
            seen.add(compact(n))
            unique.append(n)
    hebrew, other = [n for n in unique if HEBREW.search(n)], [n for n in unique if not HEBREW.search(n)]
    out = []
    while hebrew or other:
        out += hebrew[:1] + other[:1]
        hebrew, other = hebrew[1:], other[1:]
    return out


def queries(names: list[str], g: dict, limit: int = 36) -> list[str]:
    """The searches for what is missing: a whole season by its number, single episodes by theirs."""
    names = names[:3]
    wide, narrow = [], []
    for season, episodes in g["missing"].items():
        for name in names:
            he = bool(HEBREW.search(name))
            if not g["run"]:
                wide.append(f"{name} עונה {season}" if he else f"{name} S{season:02d}")
            for e in episodes[:12]:
                if g["run"]:
                    narrow.append(f"{name} פרק {e}" if he else f"{name} E{e:02d}")
                else:
                    narrow.append(f"{name} עונה {season} פרק {e}" if he else f"{name} S{season:02d}E{e:02d}")
    return list(dict.fromkeys(wide + narrow))[:limit]


def bot_queries(names: list[str], g: dict, limit: int = 12) -> list[str]:
    asked = []
    he = next((n for n in names if HEBREW.search(n)), None)
    en = next((n for n in names if not HEBREW.search(n)), None)
    if g["run"]:
        asked = [n for n in (he, en) if n]
    for season, episodes in ({} if g["run"] else g["missing"]).items():
        asked += [f"{he} עונה {season}"] if he else []
        asked += [f"{en} S{season:02d}"] if en else []
    for season, episodes in g["missing"].items():
        if len(episodes) <= 6:
            for e in episodes:
                asked.append((f"{he} פרק {e}" if g["run"] else f"{he} עונה {season} פרק {e}") if he else f"{en} S{season:02d}E{e:02d}")
    return list(dict.fromkeys(asked))[:limit]


# ---------- what belongs ----------
def same_show(video: dict, names: list[str], meta: dict) -> bool:
    """Is the video named exactly as the show is (not only a word of it)? A year in its name
    has to be one of the show's."""
    def bare(text):
        key = title_key(text)
        return key[1:] if key.startswith("ה") and len(key) > 4 else key
    title = bare(video.get("title") or "")
    known = {bare(n) for n in names if bare(n)}
    # "Loki לוקי": both names in one file name.
    fits = title in known or any(title.startswith(a) and title[len(a):] in known for a in known)
    first = str(meta.get("year") or "")[:4]
    if fits and video.get("year") and first.isdigit():
        return _year_in_run(video["year"], meta) == int(first)
    return fits


def fitting(videos: list[dict], t: dict, names: list[str], g: dict, taken=()) -> list[dict]:
    """The videos that are episodes the show lacks, marked as belonging to it."""
    out = []
    for v in videos:
        v = {**v, **parse_name(v.get("file_name"), v.get("caption"))}
        season, episode = v.get("season") or 1, v.get("episode")
        if g["run"] and episode is not None and season > 1:
            # Numbered by seasons, in a show numbered in one go here: its place in the whole run.
            if not all(s in g["counts"] for s in range(1, season)):
                continue
            season, episode = 1, episode + sum(g["counts"][s] for s in range(1, season))
        if episode is None or episode not in (g["missing"].get(season) or ()) or v["id"] in taken or not same_show(v, names, t.get("meta") or {}):
            continue
        out.append({**v, "show": {"key": t["key"], "title": t["title"], "season": season, "episode": episode}})
    return out


class Completer:
    def __init__(self, path: Path, app):
        """app: shows(), show(key), refresh(meta) -> more names, search(queries, deep, chats, wait), wait_asked(),
        bots(query) or None, add(videos), taken(), first() -> keys people care about, ready(), busy()."""
        self.path, self.app = path, app
        self.queue: list[str] = []  # Asked for by people, first come first served.
        self.now: dict | None = None  # {"key", "name", "step"}
        self.last: dict[str, dict] = {}  # What a person's check ended with, by the show's key.
        self.failed: dict[str, float] = {}  # Shows whose check failed, not tried again at once.
        self.blocked = 0.0  # Telegram asked to wait until then.
        self._wake: asyncio.Event | None = None
        self.data = read_dict(path)
        if not isinstance(self.data.get("shows"), dict):
            self.data["shows"] = {}

    def _save(self):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False), "utf-8")
        os.replace(tmp, self.path)

    @staticmethod
    def ident(t: dict) -> str:
        return (t.get("meta") or {}).get("id") or t["key"]

    # ---------- whose turn ----------
    def due(self, t: dict, now: float) -> bool:
        g = gaps(t)
        rec = self.data["shows"].get(self.ident(t))
        if g is None or now - self.failed.get(t["key"], 0) < 3600:
            return False
        if not count_missing(g):
            # Full: only a show still on the air is asked about again, for new episodes and seasons.
            return bool((t["meta"] or {}).get("on_air")) and now - (rec or {}).get("at", 0) > 4 * DAY
        if not rec or g["expected"] > rec.get("expected", 0):
            return True
        return now - rec["at"] > WAITS[min(rec.get("tries", 0), len(WAITS) - 1)] * DAY

    def next_show(self, now: float | None = None) -> str | None:
        now = now or time.time()
        first = {k: i for i, k in enumerate(self.app.first())}
        waiting = [t for t in self.app.shows() if "~apart" not in t["key"] and self.due(t, now)]
        if not waiting:
            return None
        def order(t):
            rank = min((first[k] for k in [t["key"], *(t.get("aliases") or [])] if k in first), default=10 ** 6)
            return (rank, t["meta"]["id"] in self.data["shows"] if t["meta"].get("id") else False, -float(t["meta"].get("popularity") or 0))
        return min(waiting, key=order)["key"]

    def ask(self, key: str):
        """A person wants this show checked now."""
        self.last.pop(key, None)
        if key not in self.queue and (self.now or {}).get("key") != key:
            self.queue.append(key)
        if self._wake:
            self._wake.set()

    async def keep_going(self, pause: float = 25):
        self._wake = asyncio.Event()  # Made here: it belongs to the running loop.
        while True:
            try:
                key, asked = None, False
                if self.app.ready() and time.time() > self.blocked:
                    if self.queue:
                        key, asked = self.queue[0], True
                    elif not self.app.busy():
                        key = self.next_show()
                if key:
                    try:
                        await self.complete(key, asked)
                    except Exception:
                        self.last[key] = {"at": time.time(), "added": 0, "problem": "error"}
                        raise
                    finally:
                        if asked and self.queue and self.queue[0] == key:
                            self.queue.pop(0)
            except asyncio.CancelledError:
                raise
            except Exception as error:  # One show must not stop the rest.
                print(f"[complete] {error!r}")
                key = None
            self._wake.clear()
            if self.queue and self.app.ready() and time.time() > self.blocked:
                continue
            try:
                await asyncio.wait_for(self._wake.wait(), pause if key else 60)
            except asyncio.TimeoutError:
                pass

    # ---------- one show ----------
    async def complete(self, key: str, asked: bool = False) -> int:
        """Looks for everything the show lacks. Returns how many episodes were added."""
        t = self.app.show(key)
        if not t or t["kind"] != "series":
            self.last[key] = {"at": time.time(), "added": 0, "problem": "gone"}
            return 0
        meta = t.get("meta") or {}
        me = self.now = {"key": key, "name": meta.get("name") or t["title"], "step": "tmdb"}
        self.failed[key] = time.time()  # Until it ends well: one show's trouble must not hold up the rest.
        episodes = lambda x: sum(len(s["episodes"]) for s in x.get("seasons") or [])
        start = episodes(t)
        problem = ""
        try:
            more = await self.app.refresh(meta) if meta.get("id") else []
            t = self.app.show(key) or t
            names = search_names(t, more)
            g = gaps(t)
            if count_missing(g) or asked:
                me["step"] = "chats"
                # The show's name in every chat that has it: this finds nearly everything there is.
                wide = list(dict.fromkeys(q for n in names[:5] for q in (n, n.replace(" ", "."))))
                problem = await self._search(t, names, wide[:3], wide[:8], 40, 90) or problem
                if len(wide) > 3:
                    problem = await self._search(t, names, wide[3:8], [], 0, 1) or problem
                t = self.app.show(key) or t
                g = gaps(t)
            if count_missing(g) and not problem:
                me["step"] = "episodes"
                asked_for = queries(names, g)
                for i in range(0, len(asked_for), CHUNK):
                    chunk = asked_for[i:i + CHUNK]
                    problem = await self._search(t, names, chunk, chunk[:1], 6, 20)
                    if problem:
                        break
                    await asyncio.sleep(1.5)
                t = self.app.show(key) or t
                g = gaps(t)
            if count_missing(g) and self._bots_left(asked):
                me["step"] = "bots"
                for query in bot_queries(names, g):
                    if not self._bots_left(asked):
                        break
                    if not asked:
                        self._count_bot()
                    answer = await self.app.bots(query)
                    if answer is None:
                        break
                    new = fitting(answer, t, names, g, self.app.taken())
                    if new and not self._twins(t):
                        # Sent by a bot now, not posted now: such an episode is no news.
                        await self.app.add([{**v, "date": None} for v in new])
                        t = self.app.show(key) or t
                        g = gaps(t)
                        if not count_missing(g):
                            break
                    await asyncio.sleep(2)
        finally:
            self.now = None
        added = max(0, episodes(t) - start)
        left = count_missing(g)
        if not problem and g is not None:
            old = self.data["shows"].get(self.ident(t)) or {}
            self.data["shows"][self.ident(t)] = {"at": time.time(), "expected": g["expected"], "missing": left,
                                                 "tries": 0 if added else min(old.get("tries", -1) + 1, len(WAITS) - 1),
                                                 "added": old.get("added", 0) + added}
            self._save()
        if not problem:
            self.failed.pop(key, None)
        self.last[key] = {"at": time.time(), "added": added, "problem": problem}
        print(f"[complete] {me['name']!r}: episodes {start}→{start + added}"
              + (f" of {g['expected']}, still missing {self.text(g)}" if g else ", TMDB does not know how many there are") + (f" ({problem})" if problem else ""))
        return added

    @staticmethod
    def text(g: dict) -> str:
        return ", ".join(f"S{s}: {len(e)}" for s, e in g["missing"].items()) or "nothing"

    def _twins(self, t: dict) -> bool:
        """Another show here has the same name (Spider-Man of 1994 and of 2017): a bot's answer
        that says no year could be either."""
        mine = {title_key(n) for n in search_names(t)}
        return any(o["key"] != t["key"] and mine & {title_key(n) for n in search_names(o)} for o in self.app.shows())

    async def _search(self, t, names, asked, deep, chats, wait) -> str:
        try:
            videos = await self.app.search(asked, deep, chats, wait)
        except Exception as error:
            if getattr(error, "seconds", None):
                return self._rest(error.seconds)
            print(f"[complete] a search failed: {error!r}")
            return "telegram"
        fresh = self.app.show(t["key"]) or t
        g = gaps(fresh)
        taken = self.app.taken()
        mine = {v["id"]: v for v in fitting(videos, fresh, names, g, taken)} if g and not self._twins(fresh) else {}
        await self.app.add([mine.get(v["id"], v) for v in videos if v["id"] not in taken], names)
        # Part of the searches were refused: what came is kept, and Telegram gets its rest.
        return self._rest(self.app.wait_asked())

    def _rest(self, seconds) -> str:
        if not seconds:
            return ""
        self.blocked = time.time() + seconds + 5
        print(f"[complete] Telegram asked to wait {seconds} seconds")
        return "wait"

    def _bots_left(self, asked: bool) -> bool:
        day = int(time.time() // DAY)
        if self.data.get("bots_day") != day:
            self.data.update(bots_day=day, bots_asked=0)
        return asked or self.data["bots_asked"] < BOT_QUERIES_A_DAY

    def _count_bot(self):
        self.data["bots_asked"] = self.data.get("bots_asked", 0) + 1

    # ---------- for the pages ----------
    def status(self, t: dict) -> dict:
        g = gaps(t)
        rec = self.data["shows"].get(self.ident(t)) or {}
        keys = {t["key"], *(t.get("aliases") or [])}  # It may have been merged while being checked.
        busy = (self.now or {}).get("key") in keys
        queued = bool(keys & set(self.queue))
        return {"known": g is not None, "expected": g["expected"] if g else None, "have": g["have"] if g else None, "run": bool(g and g["run"]),
                "missing": {str(s): e for s, e in g["missing"].items()} if g else {},
                "busy": busy or queued, "step": self.now["step"] if busy else ("wait" if time.time() < self.blocked else "queue") if queued else None,
                "at": rec.get("at"), "last": next((self.last[k] for k in keys if k in self.last), None)}

    def overview(self, titles: list[dict]) -> dict:
        """Of the shows this profile sees."""
        full, unknown, part = 0, 0, []
        titles = [t for t in titles if t["kind"] == "series"]
        keys = {t["key"] for t in titles}
        for t in titles:
            g = gaps(t)
            if g is None:
                unknown += 1
            elif not count_missing(g):
                full += 1
            else:
                rec = self.data["shows"].get(self.ident(t)) or {}
                part.append({"key": t["key"], "name": (t.get("meta") or {}).get("name") or t["title"], "have": g["have"], "expected": g["expected"],
                             "at": rec.get("at")})
        part.sort(key=lambda p: p["name"])
        return {"full": full, "unknown": unknown, "part": part, "now": self.now if (self.now or {}).get("key") in keys else None, "unchecked": sum(1 for p in part if not p["at"]),
                "added": sum((self.data["shows"].get(i) or {}).get("added", 0) for i in {self.ident(t) for t in titles})}
