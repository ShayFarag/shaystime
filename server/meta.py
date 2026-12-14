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

TMDB_IMAGE = "https://image.tmdb.org/t/p/"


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
        if self.lock is None:
            self.lock = asyncio.Lock()
        async with self.lock:
            self.cache[cache_key] = result
            self.dirty = True
        return result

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
            "name": item.get("trackName"),
            "year": int(date[:4]) if date[:4].isdigit() else None,
            "overview": item.get("longDescription") or item.get("shortDescription") or "",
            "poster": art or None,
            "backdrop": (item.get("artworkUrl100") or "").replace("100x100bb", "1200x1800bb") or None,
            "rating": None,
        }
