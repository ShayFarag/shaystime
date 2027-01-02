"""Posters, descriptions and years for titles, cached on disk.

With a TMDB key (free, https://www.themoviedb.org/settings/api) results are in Hebrew where
TMDB has a translation. Without one, TV shows come from TVmaze and movies from the iTunes
Search API, both of which need no key.
"""

from __future__ import annotations

import threading

import asyncio
import html
import json
import os
import re
import time
from pathlib import Path

import httpx

from .kept import read_dict
from . import taste
from .categories import normalize_genres
from .parse import compact

TMDB_IMAGE = "https://image.tmdb.org/t/p/"
HEBREW = re.compile(r"[\u0590-\u05FF]")
LATIN = re.compile(r"[A-Za-z]{3}")
# Words a search adds that are not part of the name: "ספיידרמן סדרה מדובב".
KIND_WORDS = re.compile(r"(?<![\w\u0590-\u05FF])(?:סדרה|סדרת|סדרות|סרט|סרטי|סרטים|מדובב|מדובבת|מתורגם|מתורגמת|עונה|פרק|"
                        r"series|movie|season|episode)(?![\w\u0590-\u05FF])", re.I)


LANGUAGES = {"English": "en", "Hebrew": "he", "Japanese": "ja", "Korean": "ko", "Spanish": "es", "Turkish": "tr",
             "French": "fr", "German": "de", "Chinese": "zh", "Italian": "it", "Hindi": "hi", "Arabic": "ar"}


def needs_translation(text: str | None) -> bool:
    return bool(text) and not HEBREW.search(text) and bool(LATIN.search(text))


DETAILS_VERSION = 7  # 2: recommendations, age rating and whether a show is still on the air. 3: trailer. 4: episodes per season. 5: logo. 6: what the story is about. 7: the day it came out.

ADULT_RATINGS = {"TV-MA", "R", "NC-17", "18", "18+", "X"}
TEEN_RATINGS = {"TV-14", "PG-13", "16", "15", "14"}
KIDS_RATINGS = {"TV-Y", "TV-Y7", "TV-Y7-FV", "TV-G", "G", "0", "6", "7", "U"}


def age_of(ratings: list[str]) -> str | None:
    """'adult', 'teen', 'kids' or 'all' from the ratings a title got (the US one first)."""
    ratings = [r.strip().upper() for r in ratings if r and r.strip()]
    if not ratings:
        return None
    first = ratings[0]
    if first in ADULT_RATINGS:
        return "adult"
    if first in TEEN_RATINGS:
        return "teen"
    if first in KIDS_RATINGS:
        return "kids"
    return "all"


def season_counts(item: dict) -> dict:
    """How many episodes each season of a show has had so far (TMDB), by season number."""
    today = time.strftime("%Y-%m-%d")
    last = item.get("last_episode_to_air") or {}
    counts = {}
    for season in item.get("seasons") or []:
        number, count = season.get("season_number"), season.get("episode_count") or 0
        if not number or not count or not season.get("air_date") or season["air_date"] > today:
            continue
        if last.get("season_number"):
            if number > last["season_number"]:
                continue
            if number == last["season_number"] and last.get("episode_number"):
                count = min(count, last["episode_number"])
        counts[str(number)] = count
    return counts


def maze_counts(episodes: list[dict]) -> dict:
    """The same from TVmaze's list of a show's episodes."""
    today = time.strftime("%Y-%m-%d")
    counts: dict[str, int] = {}
    for e in episodes:
        if e.get("season") and e.get("number") and (e.get("airdate") or "9") <= today:
            counts[str(e["season"])] = max(counts.get(str(e["season"]), 0), e["number"])
    return counts


def pick_trailer(videos: list[dict]) -> str | None:
    """The YouTube trailer to show: an official one, in Hebrew if there is one, else in English."""
    def score(v: dict) -> tuple:
        return (v.get("type") == "Trailer", v.get("iso_639_1") == "he", bool(v.get("official")),
                v.get("iso_639_1") == "en", v.get("type") == "Teaser", v.get("published_at") or "")
    usable = [v for v in videos if v.get("site") == "YouTube" and v.get("key") and v.get("type") in ("Trailer", "Teaser")]
    return max(usable, key=score)["key"] if usable else None


def pick_logo(logos: list[dict]) -> dict | None:
    """The title's own lettering, as a picture: the Hebrew one if there is one, else the English."""
    usable = [i for i in logos if str(i.get("file_path") or "").endswith(".png") and i.get("iso_639_1") in ("he", "en")
              and 1.2 <= (i.get("aspect_ratio") or 0) <= 8]
    if not usable:
        return None
    best = max(usable, key=lambda i: (i["iso_639_1"] == "he", i.get("vote_average") or 0, i.get("vote_count") or 0))
    return {"url": TMDB_IMAGE + "w500" + best["file_path"], "he": best["iso_639_1"] == "he"}


PLAIN_EPISODE = re.compile(r"^\s*(?:פרק|episode|ep\.?|chapter|part|#)?\s*\d+\s*$", re.I)  # "Episode 4": no name at all.


class Metadata:
    def __init__(self, cache_file: Path, tmdb_key: str | None):
        self.cache_file = cache_file
        self.tmdb_key = tmdb_key or None
        self.cache: dict[str, dict | None] = read_dict(cache_file)
        self.http = httpx.AsyncClient(timeout=8, follow_redirects=True)
        self.lock: asyncio.Lock | None = None  # Made on first use, inside the running event loop.
        self.dirty = False
        self.version = 0  # Goes up whenever something is learned or translated.
        self.names_failed: dict[str, float] = {}

    async def close(self):
        await self.http.aclose()

    def save(self):
        if self.dirty:
            tmp = self.cache_file.with_name(self.cache_file.name + f".{os.getpid()}-{threading.get_ident()}-{time.monotonic_ns()}.tmp")
            tmp.write_text(json.dumps(self.cache, ensure_ascii=False), "utf-8")
            os.replace(tmp, self.cache_file)
            self.dirty = False

    def cached(self, title: str, kind: str, year: int | None) -> tuple[bool, dict | None]:
        """What lookup() would return, without asking anyone: (known, result)."""
        cache_key = f"{kind}|{title.lower()}|{year or ''}"
        return cache_key in self.cache, self.cache.get(cache_key)

    async def lookup(self, title: str, kind: str, year: int | None) -> dict | None:
        cache_key = f"{kind}|{title.lower()}|{year or ''}"
        if cache_key in self.cache:
            return self.cache[cache_key]
        result = None
        try:
            if self.tmdb_key:
                result = await self._tmdb(title, kind, year)
            if result is None:
                result = await (self._tvmaze(title) if kind == "series" else self._itunes(title, year))
        except (httpx.HTTPError, ValueError, KeyError):
            return None  # Not cached: try again next time.
        if result:
            try:
                await self.details(result)
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                pass  # Looked up again later by detail_known().
        if result and needs_translation(result.get("overview")):
            result["overview"] = await self.translate(result["overview"]) or result["overview"]
            result["translated"] = True
        if self.lock is None:
            self.lock = asyncio.Lock()
        async with self.lock:
            self.cache[cache_key] = result
            self.dirty = True
            self.version += 1
        return result

    async def other_names(self, query: str) -> list[str]:
        """English names for a search typed in Hebrew ("ספיידרמן" → "Spider-Man"), since files in
        the channels are often named only in English. Remembered, so each search asks once."""
        words = KIND_WORDS.sub(" ", query)
        year = next(iter(re.findall(r"\b(?:19|20)\d\d\b", words)), None)
        words = " ".join(re.sub(r"\b(?:19|20)\d\d\b", " ", words).split())
        if not HEBREW.search(words) or len(words) < 2:
            return []
        cache_key = f"names|{words.lower()}"
        if cache_key in self.cache:
            return self.cache[cache_key] or []
        if time.time() - self.names_failed.get(cache_key, 0) < 600:
            return []  # Could not ask a moment ago: searches do not wait for it again so soon.
        self.names_failed[cache_key] = time.time()
        names: list[str] = []
        try:
            if self.tmdb_key:
                names = await self._tmdb_names(words, year)
            if not names:
                english = await self.translate(words, "en")
                if english is None:
                    return []  # Not answered: not remembered, asked again later.
                if not HEBREW.search(english):
                    names = [english]
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return []  # Not remembered: try again later.
        self.names_failed.pop(cache_key, None)
        out: list[str] = []
        for name in names:
            # "Spider-Man: The Animated Series" is also named just "Spider-Man" in the files.
            for n in (name, re.split(r"\s*[:\-–]\s+", name)[0]):
                n = n.strip()
                if n and len(n) >= 3 and not HEBREW.search(n) and n.lower() not in {o.lower() for o in out}:
                    out.append(n)
        out = out[:4]
        if self.lock is None:
            self.lock = asyncio.Lock()
        async with self.lock:
            self.cache[cache_key] = out
            self.dirty = True
        return out

    async def _tmdb_names(self, words: str, year: str | None) -> list[str]:
        response = await self.http.get(
            "https://api.themoviedb.org/3/search/multi",
            params={"api_key": self.tmdb_key, "query": words, "language": "en-US", "include_adult": "false"},
        )
        response.raise_for_status()
        results = [r for r in response.json().get("results") or [] if r.get("media_type") in ("tv", "movie")]
        if year:
            dated = [r for r in results if (r.get("first_air_date") or r.get("release_date") or "")[:4] == year]
            results = dated or results
        names = []
        for r in results[:2]:
            for n in (r.get("name") or r.get("title"), r.get("original_name") or r.get("original_title")):
                if n and n not in names:
                    names.append(n)
        return names

    async def translate(self, text: str, to: str = "iw") -> str | None:
        """Hebrew for a description that TMDB, TVmaze or iTunes has only in English."""
        try:
            response = await self.http.get(
                "https://translate.googleapis.com/translate_a/single",
                params={"client": "gtx", "sl": "auto", "tl": to, "dt": "t", "q": text[:4500]},
            )
            response.raise_for_status()
            parts = response.json()[0]
            translated = "".join(part[0] for part in parts if part and part[0]).strip()
            return translated or None
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError):
            return None

    async def translate_lines(self, lines: list[str]) -> list[str]:
        """Each line in Hebrew, asked for together; a line that could not be translated stays."""
        out = [" ".join((line or "").split()) for line in lines]
        waiting = [i for i, line in enumerate(out) if needs_translation(line)]
        while waiting:
            part, length = [], 0
            while waiting and (not part or length + len(out[waiting[0]]) < 3500):
                length += len(out[waiting[0]]) + 1
                part.append(waiting.pop(0))
            answer = ((await self.translate("\n".join(out[i] for i in part))) or "").split("\n")
            if len(answer) == len(part):
                for i, text in zip(part, answer):
                    out[i] = text.strip() or out[i]
        return out

    async def _remember(self, cache_key: str, value: dict) -> None:
        if self.lock is None:
            self.lock = asyncio.Lock()
        async with self.lock:
            self.cache[cache_key] = {"at": time.time(), **value}
            self.dirty = True

    def _new_counts(self, meta_id: str, counts: dict, **more) -> None:
        for result in list(self.cache.values()):
            if isinstance(result, dict) and result.get("id") == meta_id and "name" in result:
                if counts and result.get("season_counts") != counts:
                    result["season_counts"] = counts
                    self.version += 1
                result.update({k: v for k, v in more.items() if v != ""})

    async def show_facts(self, meta_id: str) -> list[str]:
        """Asks TMDB again how many episodes each season has by now (a show goes on after it was
        first looked up), and gives the show's other names, for searching. At most twice a day."""
        source, _, rest = str(meta_id or "").partition(":")
        cache_key = f"facts|{meta_id}"
        known = self.cache.get(cache_key)
        if source == "tvmaze" and rest and not (isinstance(known, dict) and time.time() - known.get("at", 0) < 12 * 3600):
            try:
                r = await self.http.get(f"https://api.tvmaze.com/shows/{rest}/episodes")
                r.raise_for_status()
                self._new_counts(meta_id, maze_counts(r.json() or []))
            except (httpx.HTTPError, ValueError):
                return []
            await self._remember(cache_key, {"names": []})
        if source != "tmdb" or not rest.startswith("tv:") or not self.tmdb_key:
            return []
        if isinstance(known, dict) and time.time() - known.get("at", 0) < 12 * 3600:
            return known.get("names") or []
        try:
            r = await self.http.get(f"https://api.themoviedb.org/3/tv/{rest[3:]}", params={
                "api_key": self.tmdb_key, "language": "he-IL", "append_to_response": "alternative_titles,translations"})
            r.raise_for_status()
            item = r.json()
        except (httpx.HTTPError, ValueError):
            return (known or {}).get("names") or []
        names = [x.get("data", {}).get("name") for x in (item.get("translations") or {}).get("translations") or [] if x.get("iso_639_1") in ("he", "en")]
        names += [x.get("title") for x in (item.get("alternative_titles") or {}).get("results") or [] if x.get("iso_3166_1") in ("IL", "US", "GB")]
        names = list(dict.fromkeys(n for n in names if n))[:6]
        self._new_counts(meta_id, season_counts(item), on_air=bool(item.get("in_production")) or item.get("status") == "Returning Series",
                         last_aired=item.get("last_air_date") or "")
        await self._remember(cache_key, {"names": names})
        return names

    async def cast(self, meta_id: str) -> list[dict]:
        """Who plays in a title: [{name, role, photo}], the main ones first. Remembered for two months."""
        source, _, rest = str(meta_id or "").partition(":")
        cache_key = f"cast|{meta_id}"
        known = self.cache.get(cache_key)
        if isinstance(known, dict) and time.time() - known.get("at", 0) < 60 * 86400:
            return known.get("cast") or []
        cast: list[dict] = []
        try:
            if source == "tmdb" and self.tmdb_key:
                path, _, number = rest.partition(":")
                part = "aggregate_credits" if path == "tv" else "credits"
                r = await self.http.get(f"https://api.themoviedb.org/3/{path}/{number}/{part}", params={"api_key": self.tmdb_key, "language": "he-IL"})
                r.raise_for_status()
                rows = sorted(r.json().get("cast") or [], key=lambda c: c.get("order") if c.get("order") is not None else 999)
                for c in rows[:14]:
                    role = c.get("character") or next((x.get("character") for x in c.get("roles") or [] if x.get("character")), "")
                    cast.append({"name": c.get("name") or "", "role": role or "",
                                 "photo": TMDB_IMAGE + "w185" + c["profile_path"] if c.get("profile_path") else None})
            elif source == "tvmaze":
                r = await self.http.get(f"https://api.tvmaze.com/shows/{rest}/cast")
                r.raise_for_status()
                for c in (r.json() or [])[:14]:
                    person = c.get("person") or {}
                    cast.append({"name": person.get("name") or "", "role": (c.get("character") or {}).get("name") or "",
                                 "photo": (person.get("image") or {}).get("medium")})
            else:
                return []
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
            return []
        cast = [c for c in cast if c["name"]]
        await self._remember(cache_key, {"cast": cast})
        return cast

    def plays_somewhere(self, name: str) -> bool:
        """Whether this name was shown in the cast of a title: pressing it searches for them."""
        wanted = compact(name)
        return any(compact(c["name"]) == wanted for k, v in list(self.cache.items()) if k.startswith("cast|") and isinstance(v, dict)
                   for c in v.get("cast") or [])

    async def episodes(self, meta_id: str, season: int, on_air: bool = False) -> dict:
        """The names and stories of a season's episodes: {"4": {name, about}}. In Hebrew, translated
        where there is only English. Remembered; a show on the air is asked about again each day."""
        source, _, rest = str(meta_id or "").partition(":")
        cache_key = f"season|{meta_id}|{season}"
        known = self.cache.get(cache_key)
        if isinstance(known, dict) and time.time() - known.get("at", 0) < (1 if on_air else 60) * 86400:
            return known.get("episodes") or {}
        rows: dict[str, dict] = {}
        try:
            if source == "tmdb" and rest.startswith("tv:") and self.tmdb_key:
                url = f"https://api.themoviedb.org/3/tv/{rest[3:]}/season/{season}"
                answers = await asyncio.gather(*(self.http.get(url, params={"api_key": self.tmdb_key, "language": lang}) for lang in ("he-IL", "en-US")))
                for r in answers:
                    if r.status_code != 404:
                        r.raise_for_status()
                for r in answers:
                    for e in (r.json().get("episodes") or []) if r.is_success else []:
                        row = rows.setdefault(str(e.get("episode_number")), {"name": "", "about": "", "still": None})
                        row["still"] = row["still"] or (TMDB_IMAGE + "w780" + e["still_path"] if e.get("still_path") else None)
                        name = (e.get("name") or "").strip()
                        if not row["name"] and not PLAIN_EPISODE.match(name):
                            row["name"] = name
                        row["about"] = row["about"] or (e.get("overview") or "").strip()
            elif source == "tvmaze":
                r = await self.http.get(f"https://api.tvmaze.com/shows/{rest}/episodes")
                r.raise_for_status()
                for e in r.json() or []:
                    if e.get("season") == season and e.get("number"):
                        name = (e.get("name") or "").strip()
                        rows[str(e["number"])] = {"name": "" if PLAIN_EPISODE.match(name) else name,
                                                  "about": html.unescape(re.sub(r"<[^>]+>", "", e.get("summary") or "")).strip(),
                                                  "still": (e.get("image") or {}).get("original")}
            else:
                return {}
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
            return (known or {}).get("episodes") or {}
        rows = {n: e for n, e in rows.items() if e["name"] or e["about"] or e["still"]}
        order = list(rows)
        lines = await self.translate_lines([rows[n]["name"] for n in order] + [rows[n]["about"] for n in order])
        for i, n in enumerate(order):
            rows[n] = {**rows[n], "name": lines[i], "about": lines[len(order) + i]}
        await self._remember(cache_key, {"episodes": rows})
        return rows

    async def translate_known(self, limit: int = 60) -> int:
        """Translate descriptions looked up before translation existed. Returns how many are left."""
        waiting = [k for k, r in self.cache.items() if isinstance(r, dict) and not r.get("translated") and needs_translation(r.get("overview"))]
        for key in waiting[:limit]:
            result = self.cache[key]
            hebrew = await self.translate(result["overview"])
            result["translated"] = True  # Tried: not again, even if it failed.
            if hebrew:
                result["overview"] = hebrew
            self.dirty = True
            self.version += 1
        self.save()
        return max(0, len(waiting) - limit)

    async def trending(self, kind: str) -> list[str]:
        """What people watch most this week (TMDB's weekly chart, and what is popular in Israel),
        best first, as metadata ids. Asked again every six hours; empty without a TMDB key."""
        if not self.tmdb_key:
            return []
        path = "tv" if kind == "series" else "movie"
        cache_key = f"trending|{path}"
        known = self.cache.get(cache_key)
        if isinstance(known, dict) and time.time() - known.get("at", 0) < 6 * 3600:
            return known.get("ids") or []
        ids: list[str] = []
        try:
            requests = [
                self.http.get(f"https://api.themoviedb.org/3/trending/{path}/week", params={"api_key": self.tmdb_key, "language": "he-IL"}),
                # Watchable in Israel, most popular first.
                self.http.get(f"https://api.themoviedb.org/3/discover/{path}", params={
                    "api_key": self.tmdb_key, "language": "he-IL", "watch_region": "IL", "sort_by": "popularity.desc",
                    "with_watch_monetization_types": "flatrate"}),
            ]
            answers = await asyncio.gather(*requests)
            lists = []
            for answer in answers:
                answer.raise_for_status()
                lists.append([f"tmdb:{path}:{r['id']}" for r in answer.json().get("results") or [] if r.get("id")])
            # Taken in turns from the two charts.
            for pair in zip(*lists):
                for i in pair:
                    if i not in ids:
                        ids.append(i)
            for rest in lists:
                ids += [i for i in rest if i not in ids]
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return (known or {}).get("ids") or [] if isinstance(known, dict) else []
        if self.lock is None:
            self.lock = asyncio.Lock()
        async with self.lock:
            self.cache[cache_key] = {"at": time.time(), "ids": ids}
            self.dirty = True
        return ids

    async def person(self, query: str) -> dict | None:
        """An actor or a director by that name, with what they played in or made, most popular
        first ("טום הנקס" → Forrest Gump, Toy Story…). Remembered for a week; None without TMDB."""
        words = " ".join(KIND_WORDS.sub(" ", query).split())
        if not self.tmdb_key or len(words) < 4 or re.search(r"\d", words):
            return None
        cache_key = f"person|{words.lower()}"
        known = self.cache.get(cache_key)
        if isinstance(known, dict) and time.time() - known.get("at", 0) < 7 * 86400:
            return known.get("person")
        try:
            response = await self.http.get("https://api.themoviedb.org/3/search/person", params={
                "api_key": self.tmdb_key, "query": words, "language": "he-IL", "include_adult": "false"})
            response.raise_for_status()
            people = response.json().get("results") or []
            found = None
            top = people[0] if people else None
            # Only someone well known whose name is what was typed: a search for a show is not
            # answered with an extra who happens to share a word of its name.
            if top and ((top.get("popularity") or 0) >= 4 or self.plays_somewhere(words)) and top.get("known_for_department") in ("Acting", "Directing", "Writing", "Creator"):
                if compact(top.get("name") or "") == compact(words) or (HEBREW.search(words) and not LATIN.search(words)):
                    found = top
            person = None
            if found:
                credits = await self.http.get(f"https://api.themoviedb.org/3/person/{found['id']}/combined_credits",
                                              params={"api_key": self.tmdb_key, "language": "he-IL"})
                credits.raise_for_status()
                body = credits.json()
                directing = found.get("known_for_department") == "Directing"
                rows = (body.get("crew") or []) if directing else (body.get("cast") or [])
                if directing:
                    rows = [r for r in rows if r.get("job") in ("Director", "Creator", "Executive Producer")] or rows
                works, seen = [], set()
                for r in sorted(rows, key=lambda r: r.get("popularity") or 0, reverse=True):
                    kind = r.get("media_type")
                    if kind not in ("movie", "tv") or not r.get("id"):
                        continue
                    # Talk shows, the news and award nights are not their work.
                    if set(r.get("genre_ids") or []) & {10767, 10763} or re.search(r"\bself\b|himself|herself", r.get("character") or "", re.I):
                        continue
                    mid = f"tmdb:{kind}:{r['id']}"
                    if mid in seen:
                        continue
                    seen.add(mid)
                    date = r.get("release_date") or r.get("first_air_date") or ""
                    works.append({"id": mid, "kind": "series" if kind == "tv" else "movie",
                                  "name": r.get("title") or r.get("name") or "",
                                  "original": r.get("original_title") or r.get("original_name") or "",
                                  "year": int(date[:4]) if date[:4].isdigit() else None,
                                  "poster": TMDB_IMAGE + "w342" + r["poster_path"] if r.get("poster_path") else None})
                    if len(works) >= 40:
                        break
                if works:
                    person = {"id": found["id"], "name": found.get("name") or words,
                              "photo": TMDB_IMAGE + "w185" + found["profile_path"] if found.get("profile_path") else None,
                              "role": "במאי" if directing else "שחקן", "works": works}
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return None
        if self.lock is None:
            self.lock = asyncio.Lock()
        async with self.lock:
            self.cache[cache_key] = {"at": time.time(), "person": person}
            self.dirty = True
        return person

    async def upcoming(self, meta_id: str) -> dict | None:
        """The next episode of a show still on the air: {date, season, episode, name}, or None.
        Asked again every twelve hours."""
        source, _, rest = str(meta_id or "").partition(":")
        cache_key = f"next|{meta_id}"
        known = self.cache.get(cache_key)
        if isinstance(known, dict) and time.time() - known.get("at", 0) < 12 * 3600:
            return known.get("next")
        found = None
        try:
            if source == "tmdb" and self.tmdb_key and rest.startswith("tv:"):
                r = await self.http.get(f"https://api.themoviedb.org/3/tv/{rest[3:]}", params={"api_key": self.tmdb_key, "language": "he-IL"})
                r.raise_for_status()
                e = r.json().get("next_episode_to_air") or {}
                if e.get("air_date"):
                    found = {"date": e["air_date"], "season": e.get("season_number"), "episode": e.get("episode_number"), "name": e.get("name") or ""}
            elif source == "tvmaze":
                r = await self.http.get(f"https://api.tvmaze.com/shows/{rest}", params={"embed": "nextepisode"})
                r.raise_for_status()
                e = (r.json().get("_embedded") or {}).get("nextepisode") or {}
                if e.get("airdate"):
                    found = {"date": e["airdate"], "season": e.get("season"), "episode": e.get("number"), "name": e.get("name") or ""}
            else:
                return None
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return (known or {}).get("next") if isinstance(known, dict) else None
        self.cache[cache_key] = {"at": time.time(), "next": found}
        self.dirty = True
        return found

    async def details(self, result: dict) -> None:
        """Adds the studios and channels, genres, original language and name, and (for a movie)
        the series of movies it is part of. Raises on a network error, so it can be tried again."""
        source, _, rest = str(result.get("id") or "").partition(":")
        if source == "tmdb" and self.tmdb_key:
            path, _, number = rest.partition(":")
            extra = "recommendations,similar,videos,images,keywords," + ("content_ratings" if path == "tv" else "release_dates")
            response = await self.http.get(
                f"https://api.themoviedb.org/3/{path}/{number}",
                params={"api_key": self.tmdb_key, "language": "he-IL", "append_to_response": extra,
                        "include_video_language": "he,en,null", "include_image_language": "he,en"},
            )
            if response.status_code != 404:
                response.raise_for_status()
                item = response.json()
                result["released"] = item.get("release_date") or item.get("first_air_date") or ""
                result["genres"] = normalize_genres([g.get("id") for g in item.get("genres") or []])
                result["studios"] = [c["name"] for c in (item.get("networks") or []) + (item.get("production_companies") or []) if c.get("name")]
                result["lang"] = item.get("original_language") or ""
                result["countries"] = list(item.get("origin_country") or []) + [
                    c.get("iso_3166_1") for c in item.get("production_countries") or [] if c.get("iso_3166_1")
                ]
                result["original"] = item.get("original_title") or item.get("original_name") or ""
                collection = item.get("belongs_to_collection")
                if collection and collection.get("id"):
                    result["collection"] = {"id": collection["id"], "name": collection.get("name") or ""}
                # Titles TMDB's viewers liked along with this one: "more like this" that really is.
                related = []
                for part in ("recommendations", "similar"):
                    for r in ((item.get(part) or {}).get("results") or [])[:20]:
                        rid = f"tmdb:{path}:{r.get('id')}"
                        if r.get("id") and rid not in related:
                            related.append(rid)
                result["related"] = related[:30]
                if path == "tv":
                    ratings = sorted(item.get("content_ratings", {}).get("results") or [], key=lambda r: r.get("iso_3166_1") != "US")
                    result["age"] = age_of([r.get("rating") or "" for r in ratings])
                    result["on_air"] = bool(item.get("in_production")) or item.get("status") == "Returning Series"
                    result["last_aired"] = item.get("last_air_date") or ""
                    result["season_counts"] = season_counts(item)
                else:
                    dates = sorted(item.get("release_dates", {}).get("results") or [], key=lambda r: r.get("iso_3166_1") != "US")
                    result["age"] = age_of([d.get("certification") or "" for r in dates for d in r.get("release_dates") or []])
                words = item.get("keywords") or {}
                result["themes"] = taste.themes_of([k.get("name") or "" for k in words.get("keywords") or words.get("results") or []])
                result["popularity"] = item.get("popularity")
                result["logo"] = pick_logo((item.get("images") or {}).get("logos") or [])
                result["trailer"] = pick_trailer((item.get("videos") or {}).get("results") or [])
        elif source == "tvmaze":
            response = await self.http.get(f"https://api.tvmaze.com/shows/{rest}")
            if response.status_code != 404:
                response.raise_for_status()
                show = response.json()
                network = show.get("network") or {}
                channel = show.get("webChannel") or {}
                result["released"] = show.get("premiered") or ""
                result["genres"] = normalize_genres(list(show.get("genres") or []) + [show.get("type") or ""])
                result["studios"] = [x["name"] for x in (network, channel) if x.get("name")]
                result["lang"] = LANGUAGES.get(show.get("language") or "", "")
                result["countries"] = [c for c in [(network.get("country") or {}).get("code")] if c]
                result["original"] = show.get("name") or ""
                result["on_air"] = show.get("status") == "Running"
                result["last_aired"] = show.get("ended") or ""
                episodes = await self.http.get(f"https://api.tvmaze.com/shows/{rest}/episodes")
                if episodes.is_success:
                    result["season_counts"] = maze_counts(episodes.json() or [])
        elif source == "itunes":
            response = await self.http.get("https://itunes.apple.com/lookup", params={"id": rest})
            response.raise_for_status()
            items = response.json().get("results") or []
            if items:
                result["released"] = str(items[0].get("releaseDate") or "")[:10]
                result["genres"] = normalize_genres([items[0].get("primaryGenreName") or ""])
                result["original"] = items[0].get("trackName") or ""
        result["detailed"] = DETAILS_VERSION
        await self.hebrew_names(result)

    async def hebrew_names(self, result: dict) -> None:
        """A Hebrew name where TMDB has only the English one ("The Bear" → "הדוב"); the English
        one is kept in "original" for matching files."""
        name = result.get("name") or ""
        if name and not HEBREW.search(name) and LATIN.search(name) and not result.get("name_tried"):
            result["name_tried"] = True
            hebrew = await self.translate(name)
            if hebrew and HEBREW.search(hebrew):
                result.setdefault("original", name)
                result["name_en"] = name
                result["name"] = hebrew
        collection = result.get("collection") or {}
        cname = collection.get("name") or ""
        if cname and not HEBREW.search(cname) and LATIN.search(cname) and not collection.get("tried"):
            collection["tried"] = True
            hebrew = await self.translate(re.sub(r"\s*[-–]?\s*Collection$", "", cname, flags=re.I))
            if hebrew and HEBREW.search(hebrew):
                collection["name"] = re.sub(r"^(?:אוסף|סדרת)\s+", "", hebrew)

    async def detail_known(self, limit: int = 200) -> int:
        """details() for titles looked up before it existed. Returns how many are left, or 0 when
        none could be done now (no internet?), so the caller waits before trying again."""
        waiting = [r for r in self.cache.values() if isinstance(r, dict) and "id" in r and r.get("detailed") != DETAILS_VERSION]
        if not waiting:
            return 0
        semaphore = asyncio.Semaphore(6)
        done = 0

        async def one(result):
            nonlocal done
            async with semaphore:
                try:
                    await self.details(result)
                    done += 1
                except (httpx.HTTPError, ValueError, KeyError, TypeError):
                    pass

        await asyncio.gather(*(one(r) for r in waiting[:limit]))
        if done:
            self.dirty = True
            self.version += 1
            self.save()
        return max(0, len(waiting) - limit) if done else 0

    async def _tmdb(self, title: str, kind: str, year: int | None) -> dict | None:
        path = "tv" if kind == "series" else "movie"
        params = {"api_key": self.tmdb_key, "query": title, "language": "he-IL", "include_adult": "false"}
        if year:
            params["first_air_date_year" if kind == "series" else "year"] = year
        response = await self.http.get(f"https://api.themoviedb.org/3/search/{path}", params=params)
        response.raise_for_status()
        results = response.json().get("results") or []
        if not results and year:
            return await self._tmdb(title, kind, None)
        if not results:
            return None
        return await self._tmdb_row(path, results[0])

    async def _tmdb_row(self, path: str, item: dict) -> dict:
        date = item.get("first_air_date") or item.get("release_date") or ""
        overview = item.get("overview")
        if not overview:
            params = {"api_key": self.tmdb_key, "language": "en-US"}
            detail = await self.http.get(f"https://api.themoviedb.org/3/{path}/{item['id']}", params=params)
            if detail.is_success:
                overview = detail.json().get("overview")
        return {
            "id": f"tmdb:{path}:{item['id']}",
            "name": item.get("name") or item.get("title"),
            "year": int(date[:4]) if date[:4].isdigit() else None,
            "overview": overview or "",
            "poster": TMDB_IMAGE + "w342" + item["poster_path"] if item.get("poster_path") else None,
            "backdrop": TMDB_IMAGE + "w1280" + item["backdrop_path"] if item.get("backdrop_path") else None,
            "rating": round(item["vote_average"], 1) if item.get("vote_average") else None,
        }

    # ---------- a title that was taken for another ----------
    async def candidates(self, query: str, kind: str) -> list[dict]:
        """The movies or shows of that name, for a person to say which one it is:
        [{id, name, original, year, poster}]. Raises when nobody could be asked."""
        words = " ".join(query.split())[:120]
        year = next(iter(re.findall(r"\b(?:19|20)\d\d\b", words)), None)
        bare = " ".join(re.sub(r"\b(?:19|20)\d\d\b", " ", words).split())
        rows: list[dict] = []
        if self.tmdb_key:
            path = "tv" if kind == "series" else "movie"
            for text in dict.fromkeys([words, bare] if bare else [words]):  # "1917", "Blade Runner 2049": a year may be the name.
                response = await self.http.get(f"https://api.themoviedb.org/3/search/{path}", params={
                    "api_key": self.tmdb_key, "query": text, "language": "he-IL", "include_adult": "false"})
                response.raise_for_status()
                rows += [self.listed(path, r) for r in response.json().get("results") or [] if r.get("id")]
        elif kind == "series":
            response = await self.http.get("https://api.tvmaze.com/search/shows", params={"q": bare or words})
            response.raise_for_status()
            for show in (r.get("show") or {} for r in response.json() or []):
                day = show.get("premiered") or ""
                rows.append({"id": f"tvmaze:{show.get('id')}", "kind": kind, "name": show.get("name") or "", "original": "",
                             "year": int(day[:4]) if day[:4].isdigit() else None, "poster": (show.get("image") or {}).get("medium"), "rating": None})
        else:
            response = await self.http.get("https://itunes.apple.com/search", params={"term": bare or words, "media": "movie", "entity": "movie", "limit": 15})
            response.raise_for_status()
            for item in response.json().get("results") or []:
                day = item.get("releaseDate") or ""
                rows.append({"id": f"itunes:{item.get('trackId')}", "kind": kind, "name": item.get("trackName") or "", "original": "",
                             "year": int(day[:4]) if day[:4].isdigit() else None,
                             "poster": (item.get("artworkUrl100") or "").replace("100x100bb", "400x600bb") or None, "rating": None})
        rows = list({r["id"]: r for r in reversed(rows) if r["name"]}.values())[::-1]
        if year:
            rows.sort(key=lambda r: str(r["year"]) != year)
        return rows[:15]

    @staticmethod
    def listed(path: str, r: dict) -> dict:
        """One of TMDB's answers as a card shows it."""
        day = r.get("release_date") or r.get("first_air_date") or ""
        return {"id": f"tmdb:{path}:{r['id']}", "kind": "series" if path == "tv" else "movie",
                "name": r.get("title") or r.get("name") or "", "original": r.get("original_title") or r.get("original_name") or "",
                "year": int(day[:4]) if day[:4].isdigit() else None, "rating": round(r["vote_average"], 1) if r.get("vote_average") else None,
                "poster": TMDB_IMAGE + "w342" + r["poster_path"] if r.get("poster_path") else None}

    def known_id(self, ident: str) -> dict | None:
        """The details of a title a person said it is (see by_id)."""
        entry = self.cache.get(f"id|{ident}")
        return entry if isinstance(entry, dict) and entry.get("name") else None

    async def by_id(self, ident: str) -> dict | None:
        """All about one title by its id, kept like any other. None when there is no such title;
        raises when nobody could be asked."""
        if self.known_id(ident):
            return self.known_id(ident)
        source, _, rest = ident.partition(":")
        result = None
        if source == "tmdb" and self.tmdb_key:
            path, _, number = rest.partition(":")
            response = await self.http.get(f"https://api.themoviedb.org/3/{path}/{number}", params={"api_key": self.tmdb_key, "language": "he-IL"})
            if response.status_code != 404:
                response.raise_for_status()
                result = await self._tmdb_row(path, response.json())
        elif source == "tvmaze":
            response = await self.http.get(f"https://api.tvmaze.com/shows/{rest}")
            if response.status_code != 404:
                response.raise_for_status()
                result = self._tvmaze_row(response.json())
        elif source == "itunes":
            response = await self.http.get("https://itunes.apple.com/lookup", params={"id": rest})
            response.raise_for_status()
            items = response.json().get("results") or []
            result = self._itunes_row(items[0]) if items else None
        if not result or not result.get("name"):
            return None
        try:
            await self.details(result)
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            pass  # Asked again later by detail_known().
        if needs_translation(result.get("overview")):
            result["overview"] = await self.translate(result["overview"]) or result["overview"]
            result["translated"] = True
        if self.lock is None:
            self.lock = asyncio.Lock()
        async with self.lock:
            self.cache[f"id|{ident}"] = result
            self.dirty = True
            self.version += 1
        self.save()
        return result

    async def discover(self, path: str, asked: dict) -> list[dict]:
        """TMDB's movies or shows by kind, years, language and rating. Remembered for a day."""
        if not self.tmdb_key:
            return []
        cache_key = f"discover|{path}|{json.dumps(asked, sort_keys=True)}"
        known = self.cache.get(cache_key)
        if isinstance(known, dict) and time.time() - known.get("at", 0) < 86400:
            return known.get("rows") or []
        for old in [k for k, v in list(self.cache.items()) if k.startswith("discover|") and time.time() - (v or {}).get("at", 0) > 86400]:
            self.cache.pop(old, None)
        rows = []
        try:
            answers = await asyncio.gather(*(self.http.get(f"https://api.themoviedb.org/3/discover/{path}", params={
                "api_key": self.tmdb_key, "language": "he-IL", "page": page, **asked}) for page in (1, 2)))
            for answer in answers:
                answer.raise_for_status()
                rows += [self.listed(path, r) for r in answer.json().get("results") or [] if r.get("id")]
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return []
        await self._remember(cache_key, {"rows": rows})
        return rows

    async def _tvmaze(self, title: str) -> dict | None:
        response = await self.http.get("https://api.tvmaze.com/singlesearch/shows", params={"q": title})
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return self._tvmaze_row(response.json())

    @staticmethod
    def _tvmaze_row(show: dict) -> dict:
        image = show.get("image") or {}
        premiered = show.get("premiered") or ""
        return {
            "id": f"tvmaze:{show.get('id')}",
            "name": show.get("name"),
            "year": int(premiered[:4]) if premiered[:4].isdigit() else None,
            "overview": re.sub(r"<[^>]+>", "", show.get("summary") or ""),
            "poster": image.get("medium") or image.get("original"),
            "backdrop": image.get("original"),
            "rating": (show.get("rating") or {}).get("average"),
        }

    async def _itunes(self, title: str, year: int | None) -> dict | None:
        params = {"term": title, "media": "movie", "entity": "movie", "limit": 5}
        response = await self.http.get("https://itunes.apple.com/search", params=params)
        response.raise_for_status()
        results = response.json().get("results") or []
        if year:
            results.sort(key=lambda r: (r.get("releaseDate", "")[:4] != str(year)))
        if not results:
            return None
        return self._itunes_row(results[0])

    @staticmethod
    def _itunes_row(item: dict) -> dict:
        art = (item.get("artworkUrl100") or "").replace("100x100bb", "600x900bb")
        date = item.get("releaseDate") or ""
        return {
            "id": f"itunes:{item.get('trackId')}",
            "name": item.get("trackName"),
            "year": int(date[:4]) if date[:4].isdigit() else None,
            "overview": item.get("longDescription") or item.get("shortDescription") or "",
            "poster": art or None,
            "backdrop": (item.get("artworkUrl100") or "").replace("100x100bb", "1200x1800bb") or None,
            "rating": None,
        }
