"""Posters, descriptions and years for titles, cached on disk.

With a TMDB key (free, https://www.themoviedb.org/settings/api) results are in Hebrew where
TMDB has a translation. Without one, TV shows come from TVmaze and movies from the iTunes
Search API, both of which need no key.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from pathlib import Path

import httpx

from .categories import normalize_genres

TMDB_IMAGE = "https://image.tmdb.org/t/p/"
HEBREW = re.compile(r"[\u0590-\u05FF]")
LATIN = re.compile(r"[A-Za-z]{3}")


LANGUAGES = {"English": "en", "Hebrew": "he", "Japanese": "ja", "Korean": "ko", "Spanish": "es", "Turkish": "tr",
             "French": "fr", "German": "de", "Chinese": "zh", "Italian": "it", "Hindi": "hi", "Arabic": "ar"}


def needs_translation(text: str | None) -> bool:
    return bool(text) and not HEBREW.search(text) and bool(LATIN.search(text))


class Metadata:
    def __init__(self, cache_file: Path, tmdb_key: str | None):
        self.cache_file = cache_file
        self.tmdb_key = tmdb_key or None
        self.cache: dict[str, dict | None] = {}
        if cache_file.exists():
            try:
                self.cache = json.loads(cache_file.read_text("utf-8"))
            except ValueError:
                self.cache = {}
        self.http = httpx.AsyncClient(timeout=8, follow_redirects=True)
        self.lock: asyncio.Lock | None = None  # Made on first use, inside the running event loop.
        self.dirty = False
        self.version = 0  # Goes up whenever something is learned or translated.

    async def close(self):
        await self.http.aclose()

    def save(self):
        if self.dirty:
            tmp = self.cache_file.with_suffix(".tmp")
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

    async def translate(self, text: str) -> str | None:
        """Hebrew for a description that TMDB, TVmaze or iTunes has only in English."""
        try:
            response = await self.http.get(
                "https://translate.googleapis.com/translate_a/single",
                params={"client": "gtx", "sl": "auto", "tl": "iw", "dt": "t", "q": text[:4500]},
            )
            response.raise_for_status()
            parts = response.json()[0]
            translated = "".join(part[0] for part in parts if part and part[0]).strip()
            return translated or None
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError):
            return None

    async def translate_known(self, limit: int = 60) -> int:
        """Translate descriptions looked up before translation existed. Returns how many are left."""
        waiting = [k for k, r in self.cache.items() if r and not r.get("translated") and needs_translation(r.get("overview"))]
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

    async def details(self, result: dict) -> None:
        """Adds the studios and channels, genres, original language and name, and (for a movie)
        the series of movies it is part of. Raises on a network error, so it can be tried again."""
        source, _, rest = str(result.get("id") or "").partition(":")
        if source == "tmdb" and self.tmdb_key:
            path, _, number = rest.partition(":")
            response = await self.http.get(
                f"https://api.themoviedb.org/3/{path}/{number}", params={"api_key": self.tmdb_key, "language": "he-IL"}
            )
            if response.status_code != 404:
                response.raise_for_status()
                item = response.json()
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
        elif source == "tvmaze":
            response = await self.http.get(f"https://api.tvmaze.com/shows/{rest}")
            if response.status_code != 404:
                response.raise_for_status()
                show = response.json()
                network = show.get("network") or {}
                channel = show.get("webChannel") or {}
                result["genres"] = normalize_genres(list(show.get("genres") or []) + [show.get("type") or ""])
                result["studios"] = [x["name"] for x in (network, channel) if x.get("name")]
                result["lang"] = LANGUAGES.get(show.get("language") or "", "")
                result["countries"] = [c for c in [(network.get("country") or {}).get("code")] if c]
                result["original"] = show.get("name") or ""
        elif source == "itunes":
            response = await self.http.get("https://itunes.apple.com/lookup", params={"id": rest})
            response.raise_for_status()
            items = response.json().get("results") or []
            if items:
                result["genres"] = normalize_genres([items[0].get("primaryGenreName") or ""])
                result["original"] = items[0].get("trackName") or ""
        result["detailed"] = True

    async def detail_known(self, limit: int = 200) -> int:
        """details() for titles looked up before it existed. Returns how many are left, or 0 when
        none could be done now (no internet?), so the caller waits before trying again."""
        waiting = [r for r in self.cache.values() if r and not r.get("detailed")]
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
        item = results[0]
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

    async def _tvmaze(self, title: str) -> dict | None:
        response = await self.http.get("https://api.tvmaze.com/singlesearch/shows", params={"q": title})
        if response.status_code == 404:
            return None
        response.raise_for_status()
        show = response.json()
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
        item = results[0]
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
