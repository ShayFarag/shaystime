"""What a profile has already seen of a list to watch in order (Marvel, a series of movies): by what
it watched here, and by the ✓ it put on what it saw elsewhere."""
from __future__ import annotations

import time

from .categories import _mcu_key as name_key

SHARE = 0.9  # A movie left at the credits was seen.
KEPT = 5000


def item_id(kind: str, name: str, year: int | None, season: int | None = None) -> str:
    """The same for one movie in every list it is on."""
    return f"series|{name_key(name)}|{season or 1}" if kind == "series" else f"movie|{name_key(name)}|{year or ''}"


def remember(person: dict, vid: str, position: float, duration: float) -> None:
    """Progress is kept for the last videos only, and starts over when one is watched again;
    that it was once seen to the end stays known."""
    if duration and position >= duration * SHARE:
        watched = person.setdefault("watched", {})
        watched.pop(vid, None)
        watched[vid] = round(time.time())
        for old in list(watched)[:max(0, len(watched) - KEPT)]:
            del watched[old]


def forget(person: dict, vid: str) -> None:
    (person.get("watched") or {}).pop(vid, None)


def times(person: dict) -> dict[str, float]:
    """When each video was watched to its end."""
    out = dict(person.get("watched") or {})
    for vid, p in (person.get("progress") or {}).items():
        if p.get("duration") and p.get("position", 0) >= p["duration"] * SHARE:
            out[vid] = max(out.get(vid, 0), p.get("updated") or 1)
    return out


def watched_at(t: dict | None, season: int | None, when: dict[str, float]) -> float:
    """When a movie, or the whole of a season, was last seen; 0 when it was not."""
    if not t:
        return 0
    if t["kind"] == "movie":
        return max((when.get(v["id"], 0) for v in t.get("versions") or []), default=0)
    episodes = [e for s in t.get("seasons") or [] if season is None or s["season"] == season for e in s["episodes"]]
    last, done = 0, 0
    for e in episodes:
        at = max((when.get(v["id"], 0) for v in e["versions"]), default=0)
        if not at:
            return 0
        last = max(last, at)
        done += (e.get("last") or e["episode"]) - e["episode"] + 1
    # Only part of the season is here: seeing that part is not seeing the season.
    counts = (t.get("meta") or {}).get("season_counts") or {}
    needed = counts.get(str(season), 0) if season is not None else sum(counts.values())
    return last if done and done >= (needed or 0) else 0


def is_seen(person: dict, ident: str, at: float) -> bool:
    """What the person said, unless it was watched since they took the ✓ off."""
    mark = (person.get("seen_marks") or {}).get(ident)
    if not mark:
        return bool(at)
    return bool(mark["seen"]) or at > mark["at"]


def mark(person: dict, ident: str, seen: bool) -> None:
    person.setdefault("seen_marks", {})[ident] = {"seen": bool(seen), "at": time.time()}
