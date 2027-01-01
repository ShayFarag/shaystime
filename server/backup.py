"""A copy a day of what the app keeps (profiles, what was watched, the lists, the corrections,
the settings), so that a broken or deleted state.json costs at most a day.

The copies are kept in data/backups, and also on the downloads disk when that is another disk
(an external one survives the Mac's own disk). The last 14 days are kept. Restoring brings back
the people and the corrections; what belongs to this Mac as it is now (the files downloaded,
the Tailscale connection, the phones that get notifications, friend requests) stays as it is."""

from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path

KEEP = 14
NAME = re.compile(r"^state-(\d{4}-\d{2}-\d{2})(?:-(\w+))?\.json$")
# Facts about this Mac right now, not about the people: a restore never takes them back.
MACHINE_KEYS = ("downloads", "download_settings", "tailscale", "push", "invites", "owner", "auto_update", "update_told")


class Backups:
    def __init__(self, state, folder: Path, extra_folder=lambda: None):
        self.state = state
        self.folder = folder
        self.extra_folder = extra_folder  # Another disk to keep copies on too, or None.

    def folders(self) -> list[Path]:
        out = [self.folder]
        extra = self.extra_folder()
        if extra:
            out.append(Path(extra) / ".shaystime-backups")
        return out

    def _write(self, folder: Path, name: str, text: str) -> bool:
        try:
            folder.mkdir(parents=True, exist_ok=True)
            tmp = folder / f"{name}.{threading.get_ident()}-{time.monotonic_ns()}.tmp"
            tmp.write_text(text, "utf-8")
            os.replace(tmp, folder / name)
            return True
        except OSError as error:
            print(f"Could not keep a backup in {folder}: {error!r}")
            return False

    def make(self, why: str = "", force: bool = False) -> str | None:
        """Today's copy (once a day, unless forced or for a reason like 'before-restore')."""
        day = time.strftime("%Y-%m-%d")
        name = f"state-{day}{'-' + why if why else ''}.json"
        if not force and not why and (self.folder / name).exists():
            return None
        text = json.dumps(self.state.data, ensure_ascii=False, indent=1)
        made = [self._write(folder, name, text) for folder in self.folders()]
        self.prune()
        return name if any(made) else None

    def prune(self):
        for folder in self.folders():
            try:
                names = sorted((p for p in folder.glob("state-*.json") if NAME.match(p.name)), key=lambda p: p.name, reverse=True)
            except OSError:
                continue
            days = []
            for p in names:
                day = NAME.match(p.name).group(1)
                if day not in days:
                    days.append(day)
                if days.index(day) >= KEEP:
                    try:
                        p.unlink()
                    except OSError:
                        pass

    def list(self) -> list[dict]:
        """Every copy, newest first, with what it holds (without opening the big parts)."""
        seen = {}
        for folder in self.folders():
            try:
                files = list(folder.glob("state-*.json"))
            except OSError:
                continue
            for p in files:
                m = NAME.match(p.name)
                if not m or p.name in seen:
                    continue
                try:
                    data = json.loads(p.read_text("utf-8"))
                except (OSError, ValueError):
                    continue
                people = data.get("people") or {}
                seen[p.name] = {
                    "name": p.name, "day": m.group(1), "why": m.group(2) or "",
                    "at": p.stat().st_mtime,
                    "profiles": [x.get("name") for x in data.get("profiles") or []],
                    "watched": sum(len((v or {}).get("progress") or {}) for v in people.values()),
                    "listed": sum(len((v or {}).get("mylist") or []) for v in people.values()),
                    "where": "disk" if folder != self.folder else "mac",
                }
        return sorted(seen.values(), key=lambda b: (b["day"], b["at"]), reverse=True)

    def restore(self, name: str) -> bool:
        if not NAME.match(name or ""):
            return False
        for folder in self.folders():
            path = folder / name
            if path.is_file():
                try:
                    data = json.loads(path.read_text("utf-8"))
                except (OSError, ValueError):
                    return False
                if not isinstance(data, dict):
                    return False
                self.make("before_restore")
                kept = {k: self.state.data[k] for k in MACHINE_KEYS if k in self.state.data}
                # In place: other parts of the app hold the inner dictionaries.
                fixes_now = self.state.data.setdefault("fixes", {})
                fixes_then = data.pop("fixes", {}) or {}
                for k in list(self.state.data):
                    if k != "fixes":
                        del self.state.data[k]
                self.state.data.update({k: v for k, v in data.items() if k not in MACHINE_KEYS})
                self.state.data.update(kept)
                for k, v in fixes_now.items():
                    if isinstance(v, dict) and k not in fixes_then:
                        v.clear()
                for k, v in fixes_then.items():
                    if isinstance(fixes_now.get(k), dict) and isinstance(v, dict):
                        fixes_now[k].clear()
                        fixes_now[k].update(v)
                    else:
                        fixes_now[k] = v
                self.state.save()
                return True
        return False
