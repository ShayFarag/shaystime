"""Optional link to a Jellyfin server on the same Mac, so downloads show up in Jellyfin apps
(Streamyfin, Jellyfin for iPhone, Android and TV) as soon as they finish.

Set JELLYFIN_API_KEY in .env (Jellyfin: Dashboard > API Keys > +). JELLYFIN_URL defaults to
http://localhost:8096.
"""

from __future__ import annotations

import os

import httpx


class Jellyfin:
    def __init__(self, url: str | None, api_key: str | None):
        self.url = (url or "http://localhost:8096").rstrip("/")
        self.api_key = (api_key or "").strip()

    @classmethod
    def from_env(cls):
        return cls(os.environ.get("JELLYFIN_URL"), os.environ.get("JELLYFIN_API_KEY"))

    @property
    def enabled(self) -> bool:
        return bool(self.api_key)

    def _headers(self) -> dict:
        return {"Authorization": f'MediaBrowser Token="{self.api_key}"', "X-Emby-Token": self.api_key}

    async def ping(self) -> bool:
        """Whether Jellyfin answers and accepts the API key."""
        if not self.enabled:
            return False
        try:
            async with httpx.AsyncClient(timeout=5) as http:
                response = await http.get(f"{self.url}/System/Info", headers=self._headers())
                return response.is_success
        except httpx.HTTPError:
            return False

    async def refresh(self) -> bool:
        """Ask Jellyfin to look for new files in its libraries."""
        if not self.enabled:
            return False
        try:
            async with httpx.AsyncClient(timeout=10) as http:
                response = await http.post(f"{self.url}/Library/Refresh", headers=self._headers())
                return response.is_success
        except httpx.HTTPError:
            return False

    async def played_paths(self) -> set[str]:
        """Paths of every movie and episode that any Jellyfin user watched to the end."""
        if not self.enabled:
            return set()
        paths: set[str] = set()
        try:
            async with httpx.AsyncClient(timeout=20) as http:
                users = await http.get(f"{self.url}/Users", headers=self._headers())
                users.raise_for_status()
                for user in users.json():
                    params = {"Recursive": "true", "IsPlayed": "true", "IncludeItemTypes": "Movie,Episode",
                              "Fields": "Path", "userId": user["Id"]}
                    response = await http.get(f"{self.url}/Items", params=params, headers=self._headers())
                    if not response.is_success:
                        response = await http.get(f"{self.url}/Users/{user['Id']}/Items", params=params,
                                                  headers=self._headers())
                    response.raise_for_status()
                    for item in response.json().get("Items", []):
                        if item.get("Path"):
                            paths.add(os.path.realpath(item["Path"]))
        except (httpx.HTTPError, ValueError, KeyError):
            return set()
        return paths
