"""Downloads, for watching without internet.

One file downloads at a time, in the order they were asked for. An interrupted download
(Teleflix closed, internet lost) continues from where it stopped the next time.

Space is looked after automatically, by the settings on the Downloads page:
- a download that was watched to the end is deleted after a chosen time;
- a size limit for all downloads together: when it is reached, the downloads that were
  watched longest ago make room; downloads not yet watched are never deleted for space;
- where downloads are saved: the Mac itself, or an external disk.
"""

import asyncio
import os
import re
import shutil
import time
from pathlib import Path

import httpx

GB = 1024**3
RESERVE = 2 * GB  # Always leave this much free on the disk.
AUTO_DELETE_CHOICES = (None, 0, 6, 24, 72, 168)  # Hours after watching; None = never.
LIMIT_CHOICES = (0, 20, 50, 100, 200, 500, 1000)  # GB; 0 = no limit.
WAITING = ("waiting", "no_space", "no_disk")  # Stopped until something changes.


def safe_name(vid: str) -> str:
    return re.sub(r"[^0-9A-Za-z_-]", "_", vid)


class Downloads:
    def __init__(self, default_folder: Path, state, telegram_getter, volumes_root: Path = Path("/Volumes")):
        self.default_folder = default_folder
        self.default_folder.mkdir(parents=True, exist_ok=True)
        self.volumes_root = volumes_root
        self.state = state  # app.State; kept in state.data["downloads"] and state.data["download_settings"].
        self.telegram = telegram_getter
        self.state.data.setdefault("downloads", {})
        settings = self.state.data.setdefault("download_settings", {})
        settings.setdefault("auto_delete_hours", 24)
        settings.setdefault("limit_gb", 0)
        settings.setdefault("folder", "")  # "" = on the Mac itself.
        self.wake = asyncio.Event()
        self.tasks: list[asyncio.Task] = []
        self.current: str | None = None
        self.cancelled: set[str] = set()
        self.last_save = 0.0
        for item in self.items.values():
            item.setdefault("dir", str(self.default_folder))
            # Anything that was mid-download when Teleflix stopped goes back in the queue.
            if item["status"] in ("downloading", "error"):
                item["status"] = "queued"

    # ---------- basics ----------

    @property
    def items(self) -> dict:
        return self.state.data["downloads"]

    @property
    def settings(self) -> dict:
        return self.state.data["download_settings"]

    def start(self):
        self.tasks = [asyncio.create_task(self._worker()), asyncio.create_task(self._housekeeping())]
        self.wake.set()

    async def stop(self):
        for task in self.tasks:
            task.cancel()
        for task in self.tasks:
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass

    # ---------- where files are ----------

    def new_folder(self) -> Path:
        return Path(self.settings["folder"]) if self.settings["folder"] else self.default_folder

    def folder_available(self, folder: Path) -> bool:
        """An external disk that is unplugged leaves no folder; never create one in its place."""
        if folder == self.default_folder:
            return True
        if folder.is_dir():
            return True
        if folder.parent.is_dir() and folder.parent != self.volumes_root:
            try:
                folder.mkdir()
                return True
            except OSError:
                return False
        return False

    def _dir(self, item: dict) -> Path:
        return Path(item.get("dir") or self.default_folder)

    def path(self, vid: str) -> Path | None:
        item = self.items.get(vid)
        if item and item["status"] == "done":
            path = self._dir(item) / item["file"]
            if path.exists():
                return path
        return None

    def poster_path(self, vid: str) -> Path | None:
        item = self.items.get(vid)
        path = item and self._dir(item) / f"{safe_name(vid)}.poster.jpg"
        return path if path and path.exists() else None

    def thumb_path(self, vid: str) -> Path | None:
        item = self.items.get(vid)
        path = item and self._dir(item) / f"{safe_name(vid)}.thumb.jpg"
        return path if path and path.exists() else None

    def locations(self) -> list[dict]:
        """The Mac itself, then every disk connected to it that Teleflix may write on."""
        places = [{"folder": "", "name": "המק עצמו", "free": shutil.disk_usage(self.default_folder).free}]
        if self.volumes_root.is_dir():
            for volume in sorted(self.volumes_root.iterdir()):
                try:
                    if volume.is_symlink() or not volume.is_dir() or not os.access(volume, os.W_OK):
                        continue  # The Mac's own disk shows up here as a link.
                    places.append({"folder": str(volume / "Teleflix"), "name": volume.name,
                                   "free": shutil.disk_usage(volume).free})
                except OSError:
                    continue
        current = self.settings["folder"]
        if current and not any(p["folder"] == current for p in places):
            places.append({"folder": current, "name": Path(current).parent.name, "free": None, "missing": True})
        return places

    # ---------- the queue ----------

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
            "dir": str(self.new_folder()),
            "size": int(info.get("size") or 0),
            "done_bytes": 0,
            "status": "queued",
            "added": time.time(),
        }
        self.state.save()
        self.wake.set()
        return self.items[vid]

    def remove(self, vid: str, save: bool = True):
        item = self.items.pop(vid, None)
        if not item:
            return
        self.cancelled.add(vid)
        folder = self._dir(item)
        for name in (item["file"], item["file"] + ".part", f"{safe_name(vid)}.poster.jpg", f"{safe_name(vid)}.thumb.jpg"):
            try:
                (folder / name).unlink(missing_ok=True)
            except OSError:
                pass  # The disk is unplugged; the files stay there.
        self.requeue(("no_space",))  # Freed space may let a waiting download go ahead.
        if save:
            self.state.save()

    def requeue(self, statuses=WAITING):
        changed = False
        for item in self.items.values():
            if item["status"] in statuses:
                item["status"] = "queued"
                changed = True
        if changed:
            self.wake.set()

    def retry_waiting(self):
        self.requeue(("waiting",))

    def mark_watched(self, vid: str):
        item = self.items.get(vid)
        if item and not item.get("watched_at"):
            item["watched_at"] = time.time()
            self.cleanup()

    def update_settings(self, body: dict):
        if "auto_delete_hours" in body:
            hours = body["auto_delete_hours"]
            hours = None if hours in (None, "", "off") else int(hours)
            if hours not in AUTO_DELETE_CHOICES:
                raise ValueError("auto_delete_hours")
            self.settings["auto_delete_hours"] = hours
        if "limit_gb" in body:
            limit = int(body["limit_gb"] or 0)
            if limit not in LIMIT_CHOICES:
                raise ValueError("limit_gb")
            self.settings["limit_gb"] = limit
        if "folder" in body:
            folder = str(body["folder"] or "")
            if folder and folder not in {p["folder"] for p in self.locations()}:
                raise ValueError("folder")
            if folder and not self.folder_available(Path(folder)):
                raise ValueError("folder")
            self.settings["folder"] = folder
            # Downloads that have not started yet move to the new place.
            for item in self.items.values():
                if item["status"] in ("queued",) + WAITING and not item.get("done_bytes"):
                    item["dir"] = str(self.new_folder())
        self.cleanup()
        self.requeue()
        self.state.save()

    # ---------- space ----------

    def _used(self) -> int:
        total = 0
        for item in self.items.values():
            total += item["size"] if item["status"] == "done" else item.get("done_bytes", 0)
        return total

    def cleanup(self):
        """Delete what was watched long enough ago."""
        hours = self.settings["auto_delete_hours"]
        if hours is None:
            return
        now = time.time()
        expired = [vid for vid, item in self.items.items()
                   if item["status"] == "done" and item.get("watched_at") and now - item["watched_at"] >= hours * 3600]
        for vid in expired:
            self.remove(vid, save=False)
        if expired:
            self.state.save()

    def _make_room(self, item: dict, needed: int) -> bool:
        """Free `needed` bytes within the size limit and on the disk, by deleting watched
        downloads, oldest watched first. Downloads not yet watched are never deleted."""
        folder = self._dir(item)
        limit = self.settings["limit_gb"] * GB

        def short():
            over_limit = (self._used() + needed - limit) if limit else 0
            over_disk = needed + RESERVE - shutil.disk_usage(folder).free
            return max(over_limit, over_disk)

        watched = sorted((i for i in self.items.values() if i["status"] == "done" and i.get("watched_at")
                          and i["id"] != item["id"]), key=lambda i: i["watched_at"])
        while short() > 0 and watched:
            self.remove(watched.pop(0)["id"], save=False)
        return short() <= 0

    # ---------- workers ----------

    async def _housekeeping(self):
        while True:
            await asyncio.sleep(300)
            self.cleanup()
            # An external disk that was plugged back in, or space that was freed outside Teleflix.
            self.requeue(("no_disk", "no_space"))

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
        folder = self._dir(item)
        if not self.folder_available(folder):
            item["status"] = "no_disk"
            self.state.save()
            return
        if telegram is None or not telegram.connected():
            item["status"] = "waiting"  # No connection to Telegram; tried again when it is back.
            self.state.save()
            return
        final = folder / item["file"]
        part = folder / (item["file"] + ".part")
        already = part.stat().st_size if part.exists() else 0
        if item["size"] and not self._make_room(item, max(0, item["size"] - already)):
            item["status"] = "no_space"
            self.state.save()
            return
        self.current = vid
        item["status"] = "downloading"
        item.pop("error", None)
        self.state.save()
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
                # Lost the connection or the disk: wait for it. Anything else: show the error, keep the part.
                if not self.folder_available(folder):
                    item["status"] = "no_disk"
                elif not telegram.connected():
                    item["status"] = "waiting"
                else:
                    item["status"] = "error"
                item["error"] = str(error)[:200]
        finally:
            self.current = None
            if vid in self.cancelled:
                try:
                    part.unlink(missing_ok=True)
                except OSError:
                    pass
            self.state.save()

    async def _save_pictures(self, item: dict):
        vid = item["id"]
        folder = self._dir(item)
        telegram = self.telegram()
        thumb = folder / f"{safe_name(vid)}.thumb.jpg"
        if not thumb.exists():
            try:
                data = await telegram.thumbnail(vid)
                if data:
                    thumb.write_bytes(data)
            except Exception:
                pass
        poster = folder / f"{safe_name(vid)}.poster.jpg"
        url = item.get("poster_url")
        if url and url.startswith("https://") and not poster.exists():
            try:
                async with httpx.AsyncClient(timeout=10, follow_redirects=True) as http:
                    response = await http.get(url)
                    if response.is_success and response.headers.get("content-type", "").startswith("image/"):
                        poster.write_bytes(response.content)
            except httpx.HTTPError:
                pass

    # ---------- for the page ----------

    def summary(self) -> dict:
        hours = self.settings["auto_delete_hours"]
        items = []
        for item in sorted(self.items.values(), key=lambda i: i["added"]):
            # Pictures saved with the download first, so the page looks right without internet.
            if self.poster_path(item["id"]):
                picture = f"/poster/{item['id']}"
            elif self.thumb_path(item["id"]) or not item.get("poster_url"):
                picture = f"/thumb/{item['id']}"
            else:
                picture = item["poster_url"]
            delete_at = None
            if item.get("watched_at") and hours is not None:
                delete_at = item["watched_at"] + hours * 3600
            items.append({**item, "picture": picture, "delete_at": delete_at,
                          "available": item["status"] != "done" or self.path(item["id"]) is not None})
        folder = self.new_folder()
        free = shutil.disk_usage(folder).free if self.folder_available(folder) else None
        return {
            "items": items,
            "free": free,
            "used": self._used(),
            "current": self.current,
            "settings": self.settings,
            "locations": self.locations(),
            "choices": {"auto_delete_hours": AUTO_DELETE_CHOICES, "limit_gb": LIMIT_CHOICES},
        }
