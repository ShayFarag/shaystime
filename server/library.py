"""Group search results into titles (a movie, or a show with seasons and episodes)."""

from __future__ import annotations

import re

from .parse import compact, name_source, parse_name, title_key

# The best standard quality first: 1080p. 4K only when there is no 1080p (huge files that not
# every device plays), then 720p. A file whose quality is not known comes before the low ones.
QUALITY_RANK = {"1080p": 6, "2160p": 5, "720p": 4, None: 3, "576p": 2, "480p": 1, "360p": 0}
LOW_QUALITY = {"576p", "480p", "360p"}  # Below 720p: asked before downloading.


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
        for video, numbers, name in members:
            first = numbers[varying[0]]
            title = parse_name(name[: first.start()])["title"]
            if title == "ללא שם":
                break
            numbers_here = [int(numbers[i].group()) for i in varying]
            video["season"], video["episode"] = (numbers_here if len(numbers_here) == 2 else [1, numbers_here[0]])
            video["title"], video["key"], video["kind"] = title, title_key(title), "series"


def group_results(videos: list[dict]) -> list[dict]:
    try:
        infer_episodes(videos)
    except Exception as error:  # A guess about episodes must never break search or the home page.
        print(f"Could not tell episodes apart by their numbers: {error!r}")
    # Episodes and movies of the same name ("ספיידרמן" the show and "ספיידרמן" the movie) are two titles.
    both = {v["key"] for v in videos if v["episode"] is not None} & {v["key"] for v in videos if v["episode"] is None}
    groups: dict[str, dict] = {}
    for video in videos:
        key = video["key"]
        if key in both and video["episode"] is None:
            key = f"{key}~movie"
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
            group["seasons"] = [
                {
                    "season": s,
                    "episodes": [
                        {"episode": e, "versions": _versions(seasons[s][e])} for e in sorted(seasons[s])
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


def _versions(videos: list[dict]) -> list[dict]:
    """The same file posted in several chats is shown once; best quality first."""
    seen = {}
    for v in videos:
        signature = (v["size"], v["file_name"])
        if signature not in seen:
            seen[signature] = v
    for v in seen.values():
        v["low"] = v["quality"] in LOW_QUALITY
    # Same quality: the bigger file, which is usually the sharper one.
    return sorted(seen.values(), key=lambda v: (QUALITY_RANK.get(v["quality"], 3), v["size"] or 0), reverse=True)


def merge_same_titles(videos: list[dict], groups: list[dict]) -> list[dict]:
    """Titles whose files are named differently ("Spider-Man", "ספיידרמן") but which the
    metadata says are the same movie or show become one title with all their versions."""
    canonical: dict[tuple, dict] = {}
    alias: dict[str, dict] = {}
    for group in groups:
        meta = group.get("meta")
        if not meta or not meta.get("name"):
            continue
        identity = (group["kind"], title_key(meta["name"]), meta.get("year"))
        if identity in canonical:
            alias[group["key"]] = canonical[identity]
        else:
            canonical[identity] = group
    if not alias:
        return groups
    for video in videos:
        is_episode = video["episode"] is not None
        target = None if is_episode else alias.get(f"{video['key']}~movie")
        target = target or alias.get(video["key"])
        if target and (target["kind"] == "series") == is_episode:
            video["key"], video["title"] = target["key"], target["title"]
    metas = {g["key"]: g.get("meta") for g in groups}
    merged = group_results(videos)
    for group in merged:
        group["meta"] = metas.get(group["key"])
    return merged


def _words(text: str) -> list[str]:
    return [compact(w) for w in (text or "").split() if compact(w)]


def matches(query: str, text: str) -> bool:
    """Every word of the query is in the text, ignoring spaces, dashes and case."""
    haystack = compact(text)
    if not haystack:
        return False
    return compact(query) in haystack or all(w in haystack for w in _words(query))


def relevant(query: str, video: dict) -> bool:
    """Was this video found because of its name, rather than a word somewhere in a long post?"""
    # Hashtags, mentions and links ("#ספיידרמן #מארוול") say what a post is about, not its name.
    caption = re.sub(r"[#@]\w+|https?://\S+|t\.me/\S+", " ", video.get("caption") or "")
    lines = [line for line in caption.splitlines() if line.strip()][:2]
    return any(matches(query, text) for text in [video.get("title"), video.get("file_name"), *lines])
