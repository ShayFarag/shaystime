"""What a profile would like to watch next, from what it watched, saved and searched.

No account, no cloud: each profile's taste is worked out from its own progress, My List and
recent searches every time the home page asks. A title's "features" are its shelves (Marvel,
anime, kids…), its genres, its original language and its collection; a profile's taste is how
often each feature appears in what it chose, newest choices counting a little more."""
from __future__ import annotations

import math
import time

from .parse import compact

WATCHED, FINISHED, SAVED, SEARCHED = 3.0, 4.0, 2.0, 1.5
HALF_LIFE_DAYS = 45  # A choice made 45 days ago counts half as much as one made today.


def features(t: dict) -> set[str]:
    m = t.get("meta") or {}
    out = {f"tag:{x}" for x in t.get("tags") or []}
    out |= {f"genre:{g}" for g in m.get("genres") or []}
    if m.get("lang"):
        out.add(f"lang:{m['lang']}")
    if (m.get("collection") or {}).get("id"):
        out.add(f"collection:{m['collection']['id']}")
    out.add(f"kind:{t.get('kind')}")
    return out


def _fresh(when: float | None, now: float) -> float:
    if not when:
        return 1.0
    days = max(0.0, (now - when) / 86400)
    return 0.5 ** (days / HALF_LIFE_DAYS)


def chosen(person: dict, by_key: dict, now: float | None = None) -> dict[str, float]:
    """Each title the profile showed interest in, and how much."""
    now = now or time.time()
    picks: dict[str, float] = {}
    for p in (person.get("progress") or {}).values():
        key = p.get("key")
        if key in by_key:
            done = p.get("duration") and p.get("position", 0) >= p["duration"] * 0.95
            weight = (FINISHED if done else WATCHED) * _fresh(p.get("updated"), now)
            picks[key] = max(picks.get(key, 0), weight)
    for m in person.get("mylist") or []:
        if m.get("key") in by_key:
            picks[m["key"]] = picks.get(m["key"], 0) + SAVED
    searches = [compact(q) for q in (person.get("recent") or [])[:10]]
    searches = [q for q in searches if len(q) >= 3]
    if searches:
        for key, t in by_key.items():
            names = [compact(n) for n in (t.get("title"), (t.get("meta") or {}).get("name")) if n]
            if any(q in n or n in q for q in searches for n in names if len(n) >= 3):
                picks[key] = picks.get(key, 0) + SEARCHED
    return picks


def taste(picks: dict[str, float], by_key: dict) -> dict[str, float]:
    weights: dict[str, float] = {}
    for key, weight in picks.items():
        for f in features(by_key[key]):
            weights[f] = weights.get(f, 0) + weight
    # "kind" is in nearly everything; it should tip a choice, not make it.
    for f in list(weights):
        if f.startswith("kind:"):
            weights[f] *= 0.3
    return weights


def _score(t: dict, weights: dict[str, float]) -> float:
    fs = features(t)
    if not fs:
        return 0.0
    score = sum(weights.get(f, 0) for f in fs) / math.sqrt(len(fs))
    rating = (t.get("meta") or {}).get("rating")
    if isinstance(rating, (int, float)):
        score *= 0.85 + rating / 40  # A well-liked title wins a tie.
    return score


def for_you(person: dict, titles: list[dict], limit: int = 20) -> list[str]:
    """Titles the profile has not touched, best match first. Empty until there is something to go by."""
    by_key = {t["key"]: t for t in titles}
    picks = chosen(person, by_key)
    if not picks:
        return []
    weights = taste(picks, by_key)
    scored = [(s, t["key"]) for t in titles if t["key"] not in picks and (s := _score(t, weights)) > 0]
    scored.sort(key=lambda x: -x[0])
    return [k for _, k in scored[:limit]]


def like(title: dict, titles: list[dict], limit: int = 12, skip: set | None = None) -> list[str]:
    """Titles most like this one: same collection first, then the most features in common."""
    mine = features(title)
    if not mine:
        return []
    skip = (skip or set()) | {title["key"]}
    scored = []
    for t in titles:
        if t["key"] in skip:
            continue
        theirs = features(t)
        shared = mine & theirs - {f"kind:{title.get('kind')}"}
        if not shared:
            continue
        score = len(shared) / math.sqrt(len(theirs)) + sum(3 for f in shared if f.startswith("collection:"))
        score += 0.3 * (t.get("kind") == title.get("kind"))
        scored.append((score, t["key"]))
    scored.sort(key=lambda x: -x[0])
    return [k for s, k in scored[:limit] if s >= 0.6]


def last_watched(person: dict, by_key: dict) -> str | None:
    """The title watched most recently that is still in the library."""
    progress = sorted((person.get("progress") or {}).values(), key=lambda p: p.get("updated", 0), reverse=True)
    for p in progress:
        if p.get("key") in by_key:
            return p["key"]
    return None
