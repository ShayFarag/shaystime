"""Videos made ready before they are played: the start of the next episode, fetched from
Telegram in the background while the current one is still playing (and a little of a title
as soon as its page opens). Playing it then starts from the Mac's disk at once, and Telegram
carries on from where the ready part ends.

Only the beginning (and the last few MB, where some files keep their index) is kept, in
data/warm. Old pieces are removed when the folder passes its limit."""

from __future__ import annotations

import asyncio
import re
import time
from pathlib import Path

MB = 1024 * 1024
FULL = (32 * MB, 4 * MB)  # The next episode: about the first minute or two, and the index.
LIGHT = (4 * MB, 1 * MB)  # A title whose page was opened: enough for the first seconds.
LIMIT = 800 * MB
PIECE = 512 * 1024


class Warm:
    def __init__(self, folder: Path, fetch, limit: int = LIMIT):
        self.folder = folder
        self.fetch = fetch  # async generator (vid, start, end) -> bytes, from Telegram.
        self.limit = limit
        self.jobs: dict[str, asyncio.Task] = {}
        self.queue: asyncio.Lock | None = None  # One at a time: never slows down what is playing.

    def _name(self, vid: str, part: str) -> Path:
        return self.folder / f"{re.sub(r'[^A-Za-z0-9_-]', '_', vid)}.{part}"

    def _piece(self, vid: str, part: str) -> Path | None:
        path = self._name(vid, part)
        return path if path.exists() else None

    def ready(self, vid: str) -> int:
        """How many bytes from the start are ready."""
        head = self._piece(vid, "head")
        return head.stat().st_size if head else 0

    def start(self, vid: str, size: int, full: bool = True):
        """Get the video ready in the background (nothing happens if it already is)."""
        head, tail = FULL if full else LIGHT
        head, tail = min(head, size), min(tail, max(0, size - head))
        if self.ready(vid) >= head or vid in self.jobs:
            return False
        self.jobs[vid] = asyncio.create_task(self._prepare(vid, size, head, tail))
        self.jobs[vid].add_done_callback(lambda _: self.jobs.pop(vid, None))
        return True

    async def _prepare(self, vid: str, size: int, head: int, tail: int):
        if self.queue is None:  # Made inside the running loop (Python 3.9 ties it to one).
            self.queue = asyncio.Lock()
        async with self.queue:
            try:
                self.folder.mkdir(parents=True, exist_ok=True)
                if tail and not self._piece(vid, "tail"):
                    await self._save(vid, "tail", size - tail, size - 1)
                await self._save(vid, "head", 0, head - 1)
                self.trim()
            except asyncio.CancelledError:
                raise
            except Exception as error:  # Getting ready early is a bonus: never an error to show.
                print(f"Could not get the next video ready: {error!r}")

    async def _save(self, vid: str, part: str, start: int, end: int):
        final = self._name(vid, part)
        temp = final.with_suffix(f".{part}.part")
        with temp.open("wb") as out:
            async for chunk in self.fetch(vid, start, end):
                out.write(chunk)
        if temp.stat().st_size != end - start + 1:
            temp.unlink(missing_ok=True)
            return
        if part == "tail":
            # Where the tail starts is part of its name's content: kept in a small side file.
            final.with_suffix(".tailat").write_text(str(start))
        temp.replace(final)

    def _tail_start(self, vid: str, size: int) -> int | None:
        tail = self._piece(vid, "tail")
        if not tail:
            return None
        start = size - tail.stat().st_size
        try:
            if int(self._name(vid, "tailat").read_text()) != start:
                return None  # A different file now (the message changed): not used.
        except (OSError, ValueError):
            return None
        return start

    async def read(self, vid: str, start: int, end: int, size: int):
        """Bytes start..end: from the ready pieces where there are any, the rest from Telegram."""
        head = self.ready(vid)
        tail_at = self._tail_start(vid, size)
        position = start
        while position <= end:
            if position < head:
                stop = min(end, head - 1)
                for chunk in self._from_file(self._name(vid, "head"), position, stop):
                    yield chunk
            elif tail_at is not None and position >= tail_at:
                stop = end
                for chunk in self._from_file(self._name(vid, "tail"), position - tail_at, stop - tail_at):
                    yield chunk
            else:
                stop = end if tail_at is None or tail_at > end else tail_at - 1
                async for chunk in self.fetch(vid, position, stop):
                    yield chunk
            position = stop + 1

    @staticmethod
    def _from_file(path: Path, start: int, end: int):
        try:
            path.touch()  # Used now: kept longer than pieces nobody played.
        except OSError:
            pass
        with path.open("rb") as f:
            f.seek(start)
            left = end - start + 1
            while left > 0:
                chunk = f.read(min(PIECE, left))
                if not chunk:
                    raise OSError("the ready piece is shorter than expected")
                left -= len(chunk)
                yield chunk

    def files(self) -> list[Path]:
        if not self.folder.exists():
            return []
        return [p for p in self.folder.iterdir() if p.is_file()]

    def size(self) -> int:
        total = 0
        for p in self.files():
            try:
                total += p.stat().st_size
            except OSError:
                pass
        return total

    def trim(self, limit: int | None = None):
        """Removes the pieces used longest ago until the folder is under its limit."""
        limit = self.limit if limit is None else limit
        busy = {self._name(v, "x").stem for v in self.jobs}
        pieces = []
        for p in self.files():
            if p.suffix in (".head", ".tail"):
                try:
                    pieces.append((p.stat().st_mtime, p.stat().st_size, p))
                except OSError:
                    pass
        total = sum(s for _, s, _ in pieces)
        for _, s, p in sorted(pieces):
            if total <= limit:
                break
            if p.stem in busy:
                continue
            p.unlink(missing_ok=True)
            if p.suffix == ".tail":
                p.with_suffix(".tailat").unlink(missing_ok=True)
            total -= s
        # Leftovers of a stopped download.
        for p in self.files():
            try:
                if p.suffix == ".part" and time.time() - p.stat().st_mtime > 3600:
                    p.unlink(missing_ok=True)
            except OSError:
                pass

    def clear(self) -> int:
        freed = 0
        for p in self.files():
            if p.stem in {self._name(v, "x").stem for v in self.jobs}:
                continue
            try:
                freed += p.stat().st_size
                p.unlink()
            except OSError:
                pass
        return freed
