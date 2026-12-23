"""Group search results into titles (a movie, or a show with seasons and episodes)."""

from __future__ import annotations

import re
import time

from .parse import compact, last_episode, name_source, parse_name, title_key

# The best standard quality first: 1080p. 4K only when there is no 1080p (huge files that not
# every device plays), then 720p. A file whose quality is not known comes before the low ones.
QUALITY_RANK = {"1080p": 6, "2160p": 5, "720p": 4, None: 3, "576p": 2, "480p": 1, "360p": 0}
LOW_QUALITY = {"576p", "480p", "360p"}  # Below 720p: asked before downloading.


SAME_FILE_BYTES = 20 * 1024 * 1024  # Above this, two files of exactly the same size are the same file.
NUMBER = re.compile(r"\d+")
EPISODE_MAX_SECONDS = 80 * 60  # Longer files are movies, even when their names differ only by a number.


def infer_episodes(videos: list[dict]) -> None:
    """Episodes whose names have no "S01E02" or "עונה 1 פרק 2" but differ from each other only by
    a number ("Show 480p 7 מדובב", "Show 480p 8 מדובב") are told apart by that number."""
    families: dict[str, list[tuple[dict, list]]] = {}
    for video in videos:
        if video.get("episode") is not None:
            continue
        name = name_source(video.get("file_name"), video.get("caption"))
        numbers = list(NUMBER.finditer(name))
        if not numbers:
            continue
        # Each number becomes "0", so names that differ only in their numbers look the same.
        skeleton = re.sub(r"[\W_]+", " ", NUMBER.sub("0", name.lower())).strip()
        families.setdefault(skeleton, []).append((video, numbers, name))
    for members in families.values():
        if len(members) < 3:
            continue
        if any((v.get("duration") or 0) > EPISODE_MAX_SECONDS for v, _, _ in members):
            continue
        count = len(members[0][1])
        if any(len(numbers) != count for _, numbers, _ in members):
            continue
        values = [[int(m.group()) for m in numbers] for _, numbers, _ in members]
        varying = [i for i in range(count) if len({row[i] for row in values}) > 1]
        if not varying or len(varying) > 2:
            continue
        if any(not 0 < row[i] < 1000 or 1900 <= row[i] <= 2099 for row in values for i in varying):
            continue  # Years or file numbers, not episodes.
        # "Show.2.01", "Show 2 - 01": a small fixed number just before the episode is the season.
        if len(varying) == 1 and varying[0] > 0:
            i = varying[0]
            _, numbers, name = members[0]
            between = name[numbers[i - 1].end() : numbers[i].start()]
            if values[0][i - 1] <= 50 and re.fullmatch(r"[\s._x-]{1,3}", between):
                varying = [i - 1, i]
        # Two numbers that change together ("Show 01 - Part 1") are one episode number.
        if len(varying) == 2 and all(row[varying[0]] == row[varying[1]] for row in values):
            varying = [varying[0]]
        for video, numbers, name in members:
            first = numbers[varying[0]]
            title = parse_name(name[: first.start()])["title"]
            if title == "ללא שם":
                break
            numbers_here = [int(numbers[i].group()) for i in varying]
            video["season"], video["episode"] = (numbers_here if len(numbers_here) == 2 else [1, numbers_here[0]])
            video["title"], video["key"], video["kind"] = title, title_key(title), "series"


def group_results(videos: list[dict], by_year: bool = True) -> list[dict]:
    try:
        infer_episodes(videos)
    except Exception as error:  # A guess about episodes must never break search or the home page.
        print(f"Could not tell episodes apart by their numbers: {error!r}")
    # Episodes and movies of the same name ("ספיידרמן" the show and "ספיידרמן" the movie) are two titles.
    both = {v["key"] for v in videos if v["episode"] is not None} & {v["key"] for v in videos if v["episode"] is None}
    split = years_apart(videos) if by_year else set()
    groups: dict[str, dict] = {}
    for video in videos:
        key = video["key"]
        if key in both and video["episode"] is None:
            key = f"{key}~movie"
        if video.get("year") and (key, video["episode"] is not None) in split:
            key = f"{key}~{video['year']}"
        video["group"] = key
        group = groups.setdefault(
            key,
            {"key": key, "title": video["title"], "year": None, "videos": [], "chats": set()},
        )
        group["videos"].append(video)
        group["chats"].add(video["chat"])
        if video["year"] and not group["year"]:
            group["year"] = video["year"]

    result = []
    for group in groups.values():
        videos = group.pop("videos")
        chats = group.pop("chats")
        episodes = [v for v in videos if v["episode"] is not None]
        group["kind"] = "series" if episodes else "movie"
        group["sources"] = sorted(c for c in chats if c)
        if group["kind"] == "series":
            seasons: dict[int, dict[int, list]] = {}
            for v in episodes:
                seasons.setdefault(v["season"] or 1, {}).setdefault(v["episode"], []).append(v)
            seasons = _one_season_if_numbered_as_seasons(seasons)
            group["seasons"] = [
                {
                    "season": s,
                    "episodes": [
                        _episode(e, _versions(seasons[s][e])) for e in sorted(seasons[s])
                    ],
                }
                for s in sorted(seasons)
            ]
            group["extras"] = _versions([v for v in videos if v["episode"] is None])
            group["count"] = sum(len(s["episodes"]) for s in group["seasons"])
        else:
            group["versions"] = _versions(videos)
            group["count"] = len(group["versions"])
        group["latest"] = max((v["date"] or "" for v in videos), default="")
        group["thumb_id"] = next((v["id"] for v in videos if v["has_thumb"]), None)
        result.append(group)

    # Shows with many episodes and titles with many copies are what most people are looking for.
    result.sort(key=lambda g: (g["count"], g["latest"]), reverse=True)
    return result


def _episode(number: int, versions: list[dict]) -> dict:
    out = {"episode": number, "versions": versions}
    last = last_episode(versions[0].get("file_name"), versions[0].get("caption")) if versions else None
    if last and last > number:
        out["last"] = last  # The file goes on to the next episodes too.
    return out


def _one_season_if_numbered_as_seasons(seasons: dict[int, dict[int, list]]) -> dict[int, dict[int, list]]:
    """Files numbered so that each "season" holds a single episode (season 1 episode 1,
    season 2 episode 1 or 2, ...) are one season whose episodes are those numbers."""
    if len(seasons) < 3 or any(len(episodes) != 1 for episodes in seasons.values()):
        return seasons
    flat: dict[int, list] = {}
    for season, episodes in seasons.items():
        (episode, videos), = episodes.items()
        flat[season] = videos
        for v in videos:
            v["season"], v["episode"] = 1, season
    return {1: flat}


def _versions(videos: list[dict]) -> list[dict]:
    """The same file posted in several chats is shown once; best quality first."""
    seen = {}
    for v in videos:
        # The same file has the same size to the byte, whatever it was named in each chat.
        signature = v["size"] if (v["size"] or 0) >= SAME_FILE_BYTES else (v["size"], v["file_name"])
        if signature not in seen:
            seen[signature] = v
    for v in seen.values():
        v["low"] = v["quality"] in LOW_QUALITY
        v.pop("lite", None)
    # Same quality: the bigger file, which is usually the sharper one.
    ranked = sorted(seen.values(), key=lambda v: (QUALITY_RANK.get(v["quality"], 3), v["size"] or 0), reverse=True)
    return _best_and_lite(ranked)


def _same_video(a: dict, b: dict) -> bool:
    """Two files of the same length are the same video (in another quality or dub)."""
    if a.get("year") and b.get("year") and abs(a["year"] - b["year"]) > 1:
        return False  # Spider-Man 1994 and Spider-Man 2017, episode 1: two shows, not two copies.
    if not a.get("duration") or not b.get("duration"):
        return True
    return abs(a["duration"] - b["duration"]) <= 0.1 * max(a["duration"], b["duration"]) + 60


def _best_and_lite(ranked: list[dict]) -> list[dict]:
    """Of the copies of one video only two are kept: the best one, and a lighter one (a lower
    quality or a much smaller file) for watching on mobile data. Videos of a clearly different
    length (an extended cut, another video under the same name) are kept as well."""
    kept: list[dict] = []
    for v in ranked:
        family = [k for k in kept if _same_video(k, v)]
        if not family:
            kept.append(v)
            continue
        best = family[0]
        if len(family) > 1:
            continue  # The best and the lighter one of this video are there already.
        lower = QUALITY_RANK.get(v["quality"], 3) < QUALITY_RANK.get(best["quality"], 3)
        if not v["size"] or not best["size"]:
            lighter = lower
        else:  # Lighter means a smaller download: never a 4K file next to a 1080p one.
            lighter = v["size"] <= (0.8 if lower else 0.6) * best["size"]
        if lighter:
            v["lite"] = True
            kept.append(v)
    return kept


def years_apart(videos: list[dict]) -> set:
    """Names shared by two different titles that their years tell apart: two movies of one name
    years apart ("The Lion King 1994", "The Lion King 2019"), or two shows whose episodes are
    numbered alike ("Spider-Man 1994 S01E01", "Spider-Man 2017 S01E01"). A show whose seasons
    carry their own years ("2019 S01", "2020 S02") is one show."""
    years: dict[tuple, dict[int, set]] = {}
    for v in videos:
        if v.get("year") and "~" not in v["key"]:
            is_episode = v["episode"] is not None
            years.setdefault((v["key"], is_episode), {}).setdefault(v["year"], set()).add((v.get("season"), v["episode"]))
    out = set()
    for (key, is_episode), by_year in years.items():
        ordered = sorted(by_year)
        far = [(a, b) for i, a in enumerate(ordered) for b in ordered[i + 1:] if b - a > 1]
        if any(not is_episode or by_year[a] & by_year[b] for a, b in far):
            out.add((key, is_episode))
    return out


def _year_in_run(year, meta: dict):
    """A show's files often carry the year of their season ("Game of Thrones 2017 S07"): any year
    from the show's first to its last is the show's own year, so its seasons stay one title."""
    def number(value):
        text = str(value or "")[:4]
        return int(text) if text.isdigit() else None
    first, got = number(meta.get("year")), number(year)
    if not first or not got:
        return year
    last = number(meta.get("last_aired")) or (time.localtime().tm_year if meta.get("on_air") or not meta.get("last_aired") else first)
    return first if first - 1 <= got <= max(last, first) + 1 else year


def merge_same_titles(videos: list[dict], groups: list[dict], joined: dict | None = None,
                      together: dict | None = None) -> list[dict]:
    """Titles that are really one become one, with all their versions:
    - they share a file: the same file posted in several chats under different names
      ("Spider-Man.2002.1080p", "ספיידרמן מדובב") has the same size to the byte;
    - the metadata says they are the same movie or show."""
    parent = {g["key"]: g["key"] for g in groups}

    def find(k):
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    owner: dict[tuple, str] = {}

    def claim(identity, key):
        if identity in owner:
            a, b = find(owner[identity]), find(key)
            if a != b:
                parent[b] = a
        else:
            owner[identity] = key

    kind_of = {g["key"]: g["kind"] for g in groups}

    by_year = years_apart(videos)

    def group_of(video):
        key = video.get("group")
        if key in parent:
            return key
        if video.get("year") and (video["key"], video.get("episode") is not None) in by_year:
            own = f"{video['key']}~{video['year']}"
            if own in parent:
                return own
        if video.get("episode") is None and f"{video['key']}~movie" in parent:
            return f"{video['key']}~movie"
        return video["key"] if video["key"] in parent else None

    for video in videos:
        video["group"] = key = group_of(video)
        if key in parent and "~apart" not in key and (video.get("size") or 0) >= SAME_FILE_BYTES:
            claim(("file", kind_of[key], video["size"]), key)
        # Files people said are one title, whatever their titles are called now.
        if key in parent and (together or {}).get(video["id"]):
            claim(("together", together[video["id"]]), key)
    for group in groups:
        meta = group.get("meta")
        if meta and meta.get("name") and "~apart" not in group["key"]:
            # Files that say another year ("Spider-Man 1994" and "Spider-Man 2017") are another
            # show or movie, even when the lookup matched them to the same one.
            year = group.get("year") or meta.get("year")
            if group["kind"] == "series":
                year = _year_in_run(year, meta)
            claim(("meta", group["kind"], meta.get("id") or title_key(meta["name"]), year), group["key"])
    # Titles people said are one.
    for key, other in (joined or {}).items():
        if key in parent and other in parent and find(key) != find(other):
            parent[find(key)] = find(other)
    clusters: dict[str, list[dict]] = {}
    for group in groups:
        clusters.setdefault(find(group["key"]), []).append(group)
    if all(len(c) == 1 for c in clusters.values()):
        return groups
    target: dict[str, dict] = {}
    for members in clusters.values():
        # The title kept: the one the metadata knows, then the one with the most files.
        best = max(members, key=lambda g: (bool(g.get("meta")), g["count"], -len(g["title"])))
        for g in members:
            target[g["key"]] = best
    for video in videos:
        best = target.get(video.get("group"))
        if best:
            video["key"], video["title"] = best["key"], best["title"]
    metas = {g["key"]: g.get("meta") for g in groups}
    others: dict[str, list[str]] = {}
    for key, best in target.items():
        if key != best["key"]:
            others.setdefault(best["key"], []).append(key)
    merged = group_results(videos, by_year=False)  # Told apart by year already, and then joined.
    for group in merged:
        group["meta"] = metas.get(group["key"])
        # The keys it had before merging: a list or a link saved with one of them still opens it.
        group["aliases"] = sorted(others.get(group["key"], []))
    return merged


def _words(text: str) -> list[str]:
    return [compact(w) for w in (text or "").split() if compact(w)]


HEBREW_PREFIX = re.compile(r"^[הו](?=[\u05d0-\u05ea]{3})")


def _word_in(word: str, haystack: str) -> bool:
    # "הפרלמנט" finds "פרלמנט", "והכס" finds "הכס": Hebrew glues "the" and "and" to the word.
    return word in haystack or bool(HEBREW_PREFIX.match(word)) and word[1:] in haystack


def matches(query: str, text: str) -> bool:
    """Every word of the query is in the text, ignoring spaces, dashes and case."""
    haystack = compact(text)
    if not haystack or not compact(query):
        return False  # A search of only signs ("😀", "!!") names nothing.
    return compact(query) in haystack or all(_word_in(w, haystack) for w in _words(query))


LETTER = re.compile(r"[A-Za-z\u05d0-\u05ea]")


def relevant(query: str, video: dict) -> bool:
    """Was this video found because of its name, rather than a word somewhere in a long post?"""
    # Hashtags, mentions and links ("#ספיידרמן #מארוול") say what a post is about, not its name.
    caption = re.sub(r"[#@]\w+|https?://\S+|t\.me/\S+", " ", video.get("caption") or "")
    # The name is in the first lines that have words: a line of only emoji ("🔥🔥🔥") or dots
    # above it does not count.
    lines = [line for line in caption.splitlines() if LETTER.search(line)][:3]
    return any(matches(query, text) for text in [video.get("title"), video.get("file_name"), *lines])


CLIP_WORDS = re.compile(r"trailer|teaser|promo|טריילר|טיזר|פרומו|קדימון|מאחורי הקלעים|making of", re.I)


def is_clip(t: dict) -> bool:
    """A "movie" that is only a trailer, a promo or a short clip: every copy is short."""
    if t.get("kind") != "movie":
        return False
    lengths = [v.get("duration") or 0 for v in t.get("versions") or []]
    if not lengths or not all(lengths):
        return False
    longest = max(lengths)
    words = " ".join(f"{v.get('file_name') or ''} {(v.get('caption') or '')[:200]}" for v in t.get("versions") or [])
    return longest < 4 * 60 or (longest < 12 * 60 and bool(CLIP_WORDS.search(f"{t.get('title') or ''} {words}")))


def match_score(query: str, names: list[str], t: dict) -> int:
    """How well a title's names answer a search: 3 the very name, 2 starts with it, 1 has it."""
    m = t.get("meta") or {}
    own = [n for n in (t.get("title"), m.get("name"), m.get("original"), m.get("name_en")) if n]
    best = 0
    for q in [query, *names]:
        cq = compact(re.sub(r"\b(?:19|20)\d\d\b", " ", q))
        if not cq:
            continue
        for n in own:
            cn = compact(n)
            if cn == cq or (HEBREW_PREFIX.match(cq) and cn == cq[1:]) or (HEBREW_PREFIX.match(cn) and cn[1:] == cq):
                best = max(best, 3)
            elif cn.startswith(cq) or cq.startswith(cn) and len(cn) >= 4:
                best = max(best, 2)
            elif matches(q, n):
                best = max(best, 1)
    return best


def arrange_results(query: str, names: list[str], titles: list[dict]) -> list[dict]:
    """The best match first: the title of that very name, then the ones that start with it, then
    the rest; among equals the shows with more episodes and titles with more copies. Trailers and
    short clips are left out (unless that is all there is)."""
    kept = [t for t in titles if not is_clip(t)] or titles
    year = next(iter(re.findall(r"\b(?:19|20)\d\d\b", query)), None)
    def key(t):
        m = t.get("meta") or {}
        same_year = bool(year) and str(m.get("year") or t.get("year") or "") == year
        return (match_score(query, names, t), same_year, bool(m.get("name")), t.get("count") or 0, t.get("latest") or "")
    return sorted(kept, key=key, reverse=True)
