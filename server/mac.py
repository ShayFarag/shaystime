"""The Mac's state, for the status card in Settings: free space, what takes room, and cleaning
what can be made again (videos made ready early, converted pieces, an old log). Downloads and
backups are never touched here."""

from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

GB = 1024 ** 3
LOW = 8 * GB  # Under this, what can be made again is cleaned by itself.
LOG_KEEP = 2 * 1024 * 1024
LOG_MAX = 20 * 1024 * 1024
STARTED = time.time()


def folder_size(path: Path) -> int:
    total = 0
    if not path.exists():
        return 0
    if path.is_file():
        return path.stat().st_size
    for root, _, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                pass
    return total


def disk(path: Path) -> dict | None:
    try:
        usage = shutil.disk_usage(path)
    except OSError:
        return None
    return {"total": usage.total, "free": usage.free, "used": usage.total - usage.free}


def trim_log(path: Path, keep: int = LOG_KEEP, over: int = LOG_MAX) -> int:
    """Keeps the end of a log that grew past `over`. The app keeps writing to the same file."""
    try:
        size = path.stat().st_size
    except OSError:
        return 0
    if size <= over:
        return 0
    with path.open("r+b") as f:
        f.seek(-keep, os.SEEK_END)
        f.readline()  # Starts at a whole line.
        rest = f.read()
        f.seek(0)
        f.write(b"[older lines removed to save space]\n" + rest)
        f.truncate()
    return size - path.stat().st_size


def clear_folder(path: Path, busy: set[Path] = frozenset()) -> int:
    """Removes everything in a folder except the busy entries; returns the bytes freed."""
    freed = 0
    if not path.exists():
        return 0
    for entry in path.iterdir():
        if entry in busy:
            continue
        size = folder_size(entry)
        try:
            shutil.rmtree(entry) if entry.is_dir() else entry.unlink()
            freed += size
        except OSError:
            pass
    return freed
