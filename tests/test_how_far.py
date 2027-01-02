from server import seen


def ep(vid, n):
    return {"episode": n, "versions": [{"id": vid}]}


SHOW = {"kind": "series", "title": "Lost", "meta": {"season_counts": {"1": 2, "2": 2}},
        "seasons": [{"season": 1, "episodes": [ep("a", 1), ep("b", 2)]}, {"season": 2, "episodes": [ep("c", 1), ep("d", 2)]}]}
MOVIE = {"kind": "movie", "title": "Heat", "year": 1995, "meta": None, "versions": [{"id": "m"}, {"id": "m2"}]}


def watched(**parts):
    return {"progress": {k: {"id": k, "position": v, "duration": 1000, "updated": 1} for k, v in parts.items()}}


def test_a_movie():
    assert seen.how_far({}, MOVIE) is None
    assert seen.how_far(watched(m=20), MOVIE) is None  # Only a look.
    assert seen.how_far(watched(m2=400), MOVIE) == {}
    assert seen.how_far(watched(m=950), MOVIE) == {"all": True}
    assert seen.how_far({"watched": {"m2": 5}}, MOVIE) == {"all": True}
    assert seen.how_far({"seen_marks": {seen.item_id("movie", "Heat", 1995): {"seen": True, "at": 1}}}, MOVIE) == {"all": True}


def test_a_show_says_the_last_episode():
    assert seen.how_far({}, SHOW) is None
    assert seen.how_far(watched(a=1000, c=300), SHOW) == {"season": 2, "episode": 1}
    assert seen.how_far(watched(a=1000, b=1000), SHOW) == {"season": 1, "episode": 2}
    assert seen.how_far(watched(a=1000, b=1000, c=1000, d=1000), SHOW) == {"all": True}


def test_a_show_with_a_season_missing_here_is_not_all_seen():
    only_first = {**SHOW, "seasons": SHOW["seasons"][:1]}
    assert seen.how_far(watched(a=1000, b=1000), only_first) == {"season": 1, "episode": 2}
