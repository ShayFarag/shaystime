"""Group search results into titles (a movie, or a show with seasons and episodes)."""

QUALITY_RANK = {"2160p": 4, "1080p": 3, "720p": 2, "576p": 1, "480p": 1, "360p": 0, None: 1}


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
    return sorted(seen.values(), key=lambda v: (QUALITY_RANK.get(v["quality"], 1), v["date"] or ""), reverse=True)
