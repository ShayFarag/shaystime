"""Group search results into titles (a movie, or a show with seasons and episodes)."""

from __future__ import annotations

from .parse import compact, title_key

# The best standard quality first: 1080p. 4K only when there is no 1080p (huge files that not
# every device plays), then 720p. A file whose quality is not known comes before the low ones.
QUALITY_RANK = {"1080p": 6, "2160p": 5, "720p": 4, None: 3, "576p": 2, "480p": 1, "360p": 0}
LOW_QUALITY = {"576p", "480p", "360p"}  # Below 720p: asked before downloading.


def group_results(videos: list[dict]) -> list[dict]:
    groups: dict[str, dict] = {}
    for video in videos:
        group = groups.setdefault(
            video["key"],
            {"key": video["key"], "title": video["title"], "year": None, "videos": [], "chats": set()},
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
        group["kind"] = "series" if len(episodes) >= max(1, len(videos) // 2) else "movie"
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
        target = alias.get(video["key"])
        if target:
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
    lines = [line for line in (video.get("caption") or "").splitlines() if line.strip()][:2]
    return any(matches(query, text) for text in [video.get("title"), video.get("file_name"), *lines])
