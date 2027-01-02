"""What a profile would like to watch next, from what it watched, saved and searched.

No account, no cloud: each profile's taste is worked out from its own progress, My List and
recent searches every time the home page asks. A title's "features" are its shelves (Marvel,
anime, kids…), its genres, its original language and its collection; a profile's taste is how
often each feature appears in what it chose, newest choices counting a little more."""
from __future__ import annotations

import math
import random
import time

from . import taste as quiz
from .parse import compact

WATCHED, FINISHED, SAVED, SEARCHED, LIKED = 3.0, 4.0, 2.0, 1.5, 5.0
HALF_LIFE_DAYS = 45  # A choice made 45 days ago counts half as much as one made today.


def features(t: dict) -> set[str]:
    m = t.get("meta") or {}
    out = {f"tag:{x}" for x in t.get("tags") or []}
    out |= {f"genre:{g}" for g in m.get("genres") or []}
    out |= {f"theme:{x}" for x in m.get("themes") or [] if x not in ("true", "book")}  # Those two are shelves.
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
    for key, vote in (person.get("rated") or {}).items():
        if key in by_key and vote > 0:
            picks[key] = picks.get(key, 0) + LIKED
    for key in (person.get("taste") or {}).get("liked") or []:  # Pointed at in the questionnaire.
        if key in by_key:
            picks[key] = picks.get(key, 0) + LIKED
    searches = [compact(q) for q in (person.get("recent") or [])[:10]]
    searches = [q for q in searches if len(q) >= 3]
    if searches:
        for key, t in by_key.items():
            names = [compact(n) for n in (t.get("title"), (t.get("meta") or {}).get("name")) if n]
            if any(q in n or n in q for q in searches for n in names if len(n) >= 3):
                picks[key] = picks.get(key, 0) + SEARCHED
    # "Not for me" says more than anything watched: such a title is no pick at all.
    for key, vote in (person.get("rated") or {}).items():
        if vote < 0:
            picks.pop(key, None)
    return picks


def disliked(person: dict) -> set[str]:
    return {k for k, v in (person.get("rated") or {}).items() if v < 0}


def not_for(person: dict, titles: list[dict]) -> set[str]:
    """The keys of what the profile marked "not for me". A title whose key changed since (merged,
    or a better name) is known by its id in TMDB or TVmaze, kept when it was marked."""
    keys = disliked(person)
    if not keys:
        return keys
    about = person.setdefault("not_for_me", {})
    for t in titles:  # Marked before ids were kept.
        if t["key"] in keys and t["key"] not in about:
            about[t["key"]] = about_title(t)
    for k in [k for k in about if k not in keys]:
        del about[k]
    ids = {a["id"] for a in about.values() if a.get("id")}
    return keys | {t["key"] for t in titles if (t.get("meta") or {}).get("id") in ids} if ids else keys


def unwanted(person: dict, titles: list[dict]) -> set[str]:
    """The keys of what the questionnaire asked for less of. What the profile chose by itself
    (watched, saved, liked) says more, and stays."""
    answer = person.get("taste") or {}
    if not answer.get("less"):
        return set()
    own = {p.get("key") for p in (person.get("progress") or {}).values()} | {m.get("key") for m in person.get("mylist") or []}
    own |= {k for k, v in (person.get("rated") or {}).items() if v > 0} | set(answer.get("liked") or [])
    return {t["key"] for t in titles if t["key"] not in own and quiz.unwanted(answer, features(t))}


def about_title(t: dict) -> dict:
    m = t.get("meta") or {}
    return {"id": m.get("id"), "name": m.get("name") or t["title"], "poster": m.get("poster")}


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
    answer = person.get("taste") or {}
    if not picks and not answer.get("love"):
        return []
    weights = taste(picks, by_key)
    # What TMDB's viewers liked along with the titles this profile chose counts the most.
    liked_with: dict[str, float] = {}
    for key, weight in picks.items():
        for rank, rid in enumerate((by_key[key].get("meta") or {}).get("related") or []):
            liked_with[rid] = liked_with.get(rid, 0) + weight * (1 - rank / 40)
    top = max(weights.values() or [1]) or 1
    # What is like the titles marked "not for me" goes down.
    no = disliked(person)
    against = taste({k: 1.0 for k in no if k in by_key}, by_key)
    top_against = max(against.values() or [1]) or 1
    scored = []
    for t in titles:
        if t["key"] in picks or t["key"] in no:
            continue
        s = _score(t, weights) / top + 0.6 * liked_with.get((t.get("meta") or {}).get("id"), 0)
        if against:
            s -= 0.5 * _score(t, against) / top_against
        if answer:
            said = quiz.score(answer, features(t))
            if said > 0:
                rating = (t.get("meta") or {}).get("rating")
                s = (s + said) * (1 + 0.4 * said) * (0.85 + (rating if isinstance(rating, (int, float)) else 5) / 40)
            elif said < 0:
                continue  # Asked for less of it.
        if s > 0.25:
            scored.append((s, t["key"]))
    scored.sort(key=lambda x: -x[0])
    return [k for _, k in scored[:limit]]


# How much sharing each kind of feature says about two titles being alike. Very common ones
# (drama, Hebrew, a big network) say little; a series of movies or a studio's universe says a lot.
WEIGHTS = {"collection": 6.0, "tag:marvel": 2.5, "tag:dc": 2.5, "tag:starwars": 2.5, "tag:disney": 1.2,
           "tag:anime": 2.0, "tag:animation": 1.5, "tag:kids": 1.5, "tag:reality": 2.0, "tag:cooking": 2.5,
           "tag:documentary": 1.5, "tag:shows": 1.2, "tag:korean": 1.5, "tag:turkish": 1.5, "tag:spanish": 1.2,
           "tag:israeli": 0.6, "tag:book": 0.2, "tag:true": 0.8, "tag:dubbed": 0.5, "tag:drama": 0.3, "genre:drama": 0.2}
FAMILY = {"tag:kids", "tag:animation", "tag:anime"}


def _weight(f: str) -> float:
    if f.startswith("collection:"):
        return WEIGHTS["collection"]
    if f in WEIGHTS:
        return WEIGHTS[f]
    if f.startswith("theme:"):
        return 0.5
    if f.startswith("lang:"):
        return 0.3 if f in ("lang:en", "lang:he") else 1.2
    if f.startswith("genre:"):
        return 0.5  # Its shelf (tag:…) already counts the same thing.
    if f.startswith("tag:") and f[4:] in ("netflix", "hbo", "apple", "amazon", "keshet", "reshet", "kan", "yes", "hot", "bbc"):
        return 0.4
    return 1.0


def compatible(a: dict, b: dict) -> bool:
    """A cartoon for children and a crime drama for grown-ups are never alike."""
    if bool(features(a) & FAMILY) != bool(features(b) & FAMILY):
        return False
    ages = {(a.get("meta") or {}).get("age"), (b.get("meta") or {}).get("age")}
    return not {"adult", "kids"} <= ages


def similarity(a: dict, b: dict) -> float:
    """How alike two titles are, 0 and up."""
    if not compatible(a, b):
        return 0.0
    mine, theirs = features(a) - {f"kind:{a.get('kind')}"}, features(b) - {f"kind:{b.get('kind')}"}
    shared = mine & theirs
    if not shared:
        return 0.0
    total = math.sqrt(sum(_weight(f) for f in mine) * sum(_weight(f) for f in theirs)) or 1
    score = 3 * sum(_weight(f) for f in shared) / total
    if a.get("kind") == b.get("kind"):
        score *= 1.15
    return score


def like(title: dict, titles: list[dict], limit: int = 12, skip: set | None = None) -> list[str]:
    """Titles most like this one: first those TMDB's viewers liked with it, then the same series
    of movies, then the closest by kind of story, studio and language."""
    skip = (skip or set()) | {title["key"]}
    by_meta = {}
    for t in titles:
        mid = (t.get("meta") or {}).get("id")
        if mid and t["key"] not in skip:
            by_meta.setdefault(mid, t)
    out = []
    for rid in (title.get("meta") or {}).get("related") or []:
        t = by_meta.get(rid)
        if t and t["key"] not in out and compatible(title, t):
            out.append(t["key"])
    scored = []
    for t in titles:
        if t["key"] in skip or t["key"] in out:
            continue
        score = similarity(title, t)
        if score >= 1.0:
            scored.append((score, t["key"]))
    scored.sort(key=lambda x: -x[0])
    out += [k for _, k in scored]
    return out[:limit]


def last_watched(person: dict, by_key: dict) -> str | None:
    """The title watched most recently that is still in the library."""
    progress = sorted((person.get("progress") or {}).values(), key=lambda p: p.get("updated", 0), reverse=True)
    no = disliked(person)
    for p in progress:
        if p.get("key") in by_key and p["key"] not in no:
            return p["key"]
    return None


def length(t: dict) -> float:
    """How long one sitting of a title takes, in minutes: the movie, or a usual episode."""
    if t.get("kind") == "movie":
        lengths = [v.get("duration") for v in t.get("versions") or []][:1]
    else:
        lengths = [v.get("duration") for s in t.get("seasons") or [] for e in s["episodes"] for v in e["versions"][:1]]
    lengths = sorted(x for x in lengths if x)
    return lengths[len(lengths) // 2] / 60 if lengths else 0


# What a mood asks for: (any of these, none of these).
MOODS = {
    "funny": ({"tag:comedy", "genre:comedy"}, {"tag:horror", "genre:horror", "genre:war"}),
    "tense": ({"tag:crime", "tag:horror", "genre:crime", "genre:thriller", "genre:horror", "theme:killer", "theme:spy", "theme:heist", "theme:survival"},
              {"tag:comedy", "genre:comedy", "tag:kids", "genre:kids", "genre:family"}),
    "light": ({"tag:comedy", "genre:comedy", "tag:animation", "genre:animation", "tag:romance", "genre:romance", "tag:kids", "genre:family",
               "tag:reality", "genre:reality", "tag:cooking", "genre:food", "tag:shows", "genre:talk", "genre:music"},
              {"tag:crime", "genre:crime", "tag:horror", "genre:horror", "genre:thriller", "genre:war", "theme:killer", "theme:end"}),
    "moving": ({"tag:drama", "genre:drama", "tag:romance", "genre:romance", "tag:true"},
               {"tag:horror", "genre:horror", "tag:action", "genre:action", "tag:crime", "genre:crime", "genre:thriller", "tag:scifi", "genre:scifi",
                "tag:reality", "genre:reality", "tag:anime"}),
}
# What makes a story a tearjerker, and not just "a drama".
MOVING = {"tag:romance", "genre:romance", "tag:true", "theme:growing", "theme:doctors", "genre:family"}


def suits(t: dict, mood: str) -> bool:
    yes, no = MOODS[mood]
    has = features(t)
    return bool(has & yes) and not has & no


def tonight(person: dict, titles: list[dict], minutes: int = 0, kind: str = "", limit: int = 12, seed: int = 0, skip: set | frozenset = frozenset(), mood: str = "") -> list[dict]:
    """What to watch now, for this taste and this much free time (0: all evening), best first.
    The questionnaire leads: what fits it comes first, and what it wanted less of is not offered.
    Each: {key, minutes, why (key of the title it resembles, or None), going (a show in the middle),
    quiz (what the profile said it loves that this has, or "")}. `skip`: passed over in earlier draws.
    `mood`: one of MOODS, or any."""
    answer = person.get("taste") or {}
    by_key = {t["key"]: t for t in titles}
    picks = chosen(person, by_key)
    no = disliked(person)
    progress = list((person.get("progress") or {}).values())
    finished = {p.get("key") for p in progress if p.get("duration") and p.get("position", 0) >= p["duration"] * 0.95}
    started = {p.get("key") for p in progress}
    saved = {m.get("key") for m in person.get("mylist") or []}
    rank = {k: i for i, k in enumerate(for_you(person, titles, limit=300))}
    rng = random.Random(seed)
    scored = []
    for t in titles:
        key = t["key"]
        if key in no or key in skip or (kind and t.get("kind") != kind):
            continue
        if mood and not suits(t, mood):
            continue
        if t["kind"] == "movie" and key in started:
            continue  # Seen, or waiting in "continue watching".
        takes = length(t)
        if not takes or (minutes and takes > minutes + 5):
            continue
        said = quiz.score(answer, features(t)) if answer else 0
        own = key in started or key in saved  # Its own choice says more than the questionnaire.
        if said < 0 and not own:
            continue
        fits = not answer.get("love") or said > 0 or own
        score = 1 - rank[key] / 300 if key in rank else 0.0
        score += 0.45 * (key in saved)
        going = t["kind"] == "series" and key in started
        score += 0.35 * going
        rating = (t.get("meta") or {}).get("rating")
        score += (rating - 6) / 12 if isinstance(rating, (int, float)) and rating else 0
        score += 0.15 * bool((t.get("meta") or {}).get("overview")) + 0.15 * bool((t.get("meta") or {}).get("backdrop"))
        if minutes and t["kind"] == "movie":
            score += 0.25 * min(1, takes / minutes)  # A movie that fills the time, not a short one.
        score += 0.3 * (mood == "moving" and bool(features(t) & MOVING))
        score += 0.5 * max(0.0, min(2.0, said)) - 0.2 * bool(answer.get("kind") and t["kind"] != answer["kind"])
        scored.append((score + rng.random() * 0.3, t, takes, going, fits))  # Another evening, another order.
    scored.sort(key=lambda x: (not x[4], -x[0]))
    if sum(x[4] for x in scored) >= 6:  # Enough for a choice: nothing beside the answers.
        scored = [x for x in scored if x[4]]
    reasons = sorted((k for k in picks if k in started | saved or (person.get("rated") or {}).get(k, 0) > 0), key=lambda k: -picks[k])[:25]
    out = []
    for _, t, takes, going, _ in scored[:limit]:
        near = max(((similarity(by_key[k], t), k) for k in reasons if k != t["key"]), default=(0, None))
        loved = quiz.hits(answer, features(t))
        out.append({"key": t["key"], "minutes": round(takes), "going": going, "saved": t["key"] in saved,
                    "quiz": quiz.NAMES[loved[0]] if loved else "",
                    "why": near[1] if near[0] >= 1.0 else None})
    return out
