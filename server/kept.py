"""Reading back what the app keeps in JSON files. A file that was damaged (a power cut, a full
disk) must never stop the app from starting."""

from __future__ import annotations

import json
import time
from pathlib import Path


def read_dict(path: Path) -> dict:
    """What the file holds, or nothing when it is missing or damaged."""
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def read_state(path: Path) -> dict:
    """state.json: the profiles, what was watched and the lists. When it is damaged it is put
    aside, not written over, and the newest daily copy that can be read takes its place."""
    if not path.exists():
        return {}
    data = read_dict(path)
    if data:
        return data
    try:
        if path.read_text("utf-8", errors="replace").strip() == "{}":
            return {}
        path.replace(path.with_name(f"state-damaged-{int(time.time())}.json"))
    except OSError:
        return {}
    copies = sorted((path.parent / "backups").glob("state-*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    for copy in copies:
        data = read_dict(copy)
        if data:
            print(f"state.json was damaged; went back to the copy {copy.name}")
            return data
    print("state.json was damaged and there is no copy of it")
    return {}
