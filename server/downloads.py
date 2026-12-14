"""Downloads to the Mac, for watching without internet.

One file downloads at a time, in the order they were asked for. An interrupted download
(Teleflix closed, internet lost) continues from where it stopped the next time.
"""

import asyncio
import os
import re
import shutil
import time
from pathlib import Path

import httpx


def safe_name(vid: str) -> str:
    return re.sub(r"[^0-9A-Za-z_-]", "_", vid)


class Downloads:
    def __init__(self, folder: Path, state, telegram_getter):
        self.folder = folder
        self.folder.mkdir(parents=True, exist_ok=True)
        self.state = state  # app.State; downloads live in state.data["downloads"].
        self.telegram = telegram_getter
        self.state.data.setdefault("downloads", {})
        self.wake = asyncio.Event()
        self.task: asyncio.Task | None = None
        self.current: str | None = None
        self.cancelled: set[str] = set()
        self.last_save = 0.0
        # Anything that was mid-download when Teleflix stopped goes back in the queue.
        for item in self.items.values():
            if item["status"] in ("downloading", "error"):
                item["status"] = "queued"

    @property
    def items(self) -> dict:
        return self.state.data["downloads"]

    def start(self):
        self.task = asyncio.create_task(self._worker())
        self.wake.set()

    async def stop(self):
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except (asyncio.CancelledError, Exception):
                pass

    def path(self, vid: str) -> Path | None:
        item = self.items.get(vid)
        if item and item["status"] == "done":
            path = self.folder / item["file"]
            if path.exists():
                return path
        return None

    def poster_path(self, vid: str) -> Path | None:
        path = self.folder / f"{safe_name(vid)}.poster.jpg"
        return path if path.exists() else None

    def thumb_path(self, vid: str) -> Path | None:
        path = self.folder / f"{safe_name(vid)}.thumb.jpg"
        return path if path.exists() else None

    def add(self, info: dict):
        vid = str(info["id"])
        if vid in self.items and self.items[vid]["status"] != "error":
            return self.items[vid]
        ext = Path(info.get("file_name") or "").suffix.lower()
        if not re.fullmatch(r"\.[a-z0-9]{2,4}", ext):
            ext = ".mp4"
        self.cancelled.discard(vid)
        self.items[vid] = {
            "id": vid,
            "title": str(info.get("title") or "")[:200],
            "subtitle": str(info.get("subtitle") or "")[:200],
            "poster_url": info.get("poster"),
            "key": str(info.get("key") or ""),
            "season": info.get("season"),
            "episode": info.get("episode"),
            "file": safe_name(vid) + ext,
            "size": int(info.get("size") or 0),
            "done_bytes": 0,
            "status": "queued",
            "added": time.time(),
        }
        self.state.save()
        self.wake.set()
        return self.items[vid]

    def remove(self, vid: str):
        item = self.items.pop(vid, None)
        if not item:
            return
        self.cancelled.add(vid)
        for path in (
            self.folder / item["file"],
            self.folder / (item["file"] + ".part"),
            self.folder / f"{safe_name(vid)}.poster.jpg",
            self.folder / f"{safe_name(vid)}.thumb.jpg",
        ):
            path.unlink(missing_ok=True)
        self.state.save()

    def summary(self) -> dict:
        usage = shutil.disk_usage(self.folder)
        items = []
        for item in sorted(self.items.values(), key=lambda i: i["added"]):
            # Pictures saved on the Mac first, so the page looks right without internet.
            if self.poster_path(item["id"]):
                picture = f"/poster/{item['id']}"
            elif self.thumb_path(item["id"]) or not item.get("poster_url"):
                picture = f"/thumb/{item['id']}"
            else:
                picture = item["poster_url"]
            items.append({**item, "picture": picture})
        return {"items": items, "free": usage.free, "current": self.current}

    async def _worker(self):
        while True:
            await self.wake.wait()
            self.wake.clear()
            while True:
                queued = [i for i in sorted(self.items.values(), key=lambda i: i["added"]) if i["status"] == "queued"]
                if not queued:
                    break
                await self._download(queued[0])

    async def _download(self, item: dict):
        vid = item["id"]
        telegram = self.telegram()
        if telegram is None or not telegram.connected():
            item["status"] = "waiting"  # No connection to Telegram; tried again when it is back.
            self.state.save()
            return
        self.current = vid
        item["status"] = "downloading"
        self.state.save()
        final = self.folder / item["file"]
        part = self.folder / (item["file"] + ".part")
        try:
            await self._save_pictures(item)
            message = await telegram.message(vid)
            size = message.document.size
            item["size"] = size
            start = part.stat().st_size if part.exists() else 0
            if start > size:
                part.unlink()
                start = 0
            with open(part, "ab") as out:
                item["done_bytes"] = start
                if start < size:
                    async for chunk in telegram.stream(vid, start, size - 1):
                        if vid in self.cancelled:
                            return
                        out.write(chunk)
                        item["done_bytes"] += len(chunk)
                        if time.time() - self.last_save > 5:
                            self.last_save = time.time()
                            self.state.save()
            os.replace(part, final)
            item["status"] = "done"
            item["finished"] = time.time()
        except asyncio.CancelledError:
            raise
        except Exception as error:  # Keep going with the rest of the queue.
            if vid in self.items:
                # Lost the connection: wait for it. Anything else: show the error, keep the part.
                item["status"] = "waiting" if not telegram.connected() else "error"
                item["error"] = str(error)[:200]
        finally:
            self.current = None
            if vid in self.cancelled:
                part.unlink(missing_ok=True)
            self.state.save()

    async def _save_pictures(self, item: dict):
        vid = item["id"]
        telegram = self.telegram()
        thumb = self.folder / f"{safe_name(vid)}.thumb.jpg"
        if not thumb.exists():
            try:
                data = await telegram.thumbnail(vid)
                if data:
                    thumb.write_bytes(data)
            except Exception:
                pass
        poster = self.folder / f"{safe_name(vid)}.poster.jpg"
        url = item.get("poster_url")
        if url and url.startswith("https://") and not poster.exists():
            try:
                async with httpx.AsyncClient(timeout=10, follow_redirects=True) as http:
                    response = await http.get(url)
                    if response.is_success and response.headers.get("content-type", "").startswith("image/"):
                        poster.write_bytes(response.content)
            except httpx.HTTPError:
                pass

    def retry_waiting(self):
        changed = False
        for item in self.items.values():
            if item["status"] == "waiting":
                item["status"] = "queued"
                changed = True
        if changed:
            self.wake.set()
