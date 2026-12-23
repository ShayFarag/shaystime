"""The phone as a remote: the app on a TV (or a computer connected to one) waits here for what
the phones press, and tells what it is showing. Everything lives in memory and only for as long
as the screen is open.
"""
from __future__ import annotations

import asyncio
import time

GONE_AFTER = 35  # Seconds without a word from a screen: it was closed.
KEEP = 50  # Presses kept for a screen that is slow to ask.
COMMANDS = {"up", "down", "left", "right", "ok", "back", "home", "toggle", "skip", "seek", "volume", "mute", "next", "search", "open", "play", "stop"}
FACTS = ("page", "title", "subtitle", "poster", "key", "id", "next")


class Remote:
    def __init__(self, clock=time.time):
        self.clock = clock
        self.screens: dict[str, dict] = {}
        self._changed: asyncio.Event | None = None

    def _tell(self):
        if self._changed:
            self._changed.set()
        self._changed = None

    async def _wait(self, seconds: float):
        if self._changed is None:
            self._changed = asyncio.Event()  # Made here: it belongs to the running loop.
        try:
            await asyncio.wait_for(self._changed.wait(), timeout=max(0.05, seconds))
        except asyncio.TimeoutError:
            pass

    def _screen(self, client: str, name: str = "") -> dict:
        s = self.screens.get(client)
        if not s:
            s = self.screens[client] = {"id": client, "name": name, "presses": [], "last": 0, "state": {}, "version": 1}
            self._tell()
        if name:
            s["name"] = name[:40]
        s["seen"] = self.clock()
        return s

    def open_screens(self) -> list[dict]:
        now = self.clock()
        for client in [c for c, s in self.screens.items() if now - s["seen"] > GONE_AFTER]:
            del self.screens[client]
        return [self.view(s) for s in sorted(self.screens.values(), key=lambda s: -s["seen"])]

    def view(self, s: dict) -> dict:
        state = dict(s["state"])
        if state.get("playing") and not state.get("paused"):
            state["position"] = state.get("position", 0) + self.clock() - state.get("at", self.clock())
        state.pop("at", None)
        return {"id": s["id"], "name": s["name"], "version": s["version"], "state": state}

    async def presses(self, client: str, name: str, after: int, wait: float = 25) -> dict:
        """What was pressed for this screen since "after"; waits for the next press."""
        s = self._screen(client, name)
        if after < 0 or after > s["last"]:  # Just opened, or the Mac restarted: nothing old is pressed again.
            return {"last": s["last"], "presses": []}
        deadline = time.monotonic() + wait
        while s["last"] <= after and time.monotonic() < deadline and self.screens.get(client) is s:
            await self._wait(deadline - time.monotonic())
        s["seen"] = self.clock()
        return {"last": s["last"], "presses": [p for p in s["presses"] if p["n"] > after]}

    def press(self, client: str, command: str, value=None) -> bool:
        s = self.screens.get(client)
        if not s or command not in COMMANDS or self.clock() - s["seen"] > GONE_AFTER:
            return False
        if isinstance(value, str):
            value = value[:300]
        elif isinstance(value, dict):
            value = {k: str(v)[:300] for k, v in value.items() if k in ("key", "id")}
        elif not isinstance(value, (int, float)):
            value = None
        s["last"] += 1
        s["presses"] = (s["presses"] + [{"n": s["last"], "do": command, "value": value}])[-KEEP:]
        self._tell()
        return True

    def showing(self, client: str, name: str, state: dict):
        s = self._screen(client, name)
        clean = {k: str(state[k])[:500] for k in FACTS if state.get(k)}
        for k in ("position", "duration", "volume"):
            if isinstance(state.get(k), (int, float)):
                clean[k] = max(0.0, float(state[k]))
        for k in ("playing", "paused", "muted"):
            clean[k] = bool(state.get(k))
        clean["at"] = self.clock()
        s["state"] = clean
        s["version"] += 1
        self._tell()

    async def watch(self, client: str, since: int, wait: float = 20) -> dict | None:
        """What the screen shows, once it is newer than "since". None: the screen was closed."""
        deadline = time.monotonic() + wait
        while True:
            s = self.screens.get(client)
            if not s or self.clock() - s["seen"] > GONE_AFTER:
                return None
            if s["version"] > since or time.monotonic() >= deadline:
                return self.view(s)
            await self._wait(deadline - time.monotonic())

    def leave(self, client: str):
        if self.screens.pop(client, None):
            self._tell()
