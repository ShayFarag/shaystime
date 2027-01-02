import time

from server import foryou
from server.foryou import for_you, like, last_watched


def t(key, tags=(), genres=(), kind="movie", collection=None, rating=None):
    meta = {"genres": list(genres), "rating": rating}
    if collection:
        meta["collection"] = {"id": collection, "name": "c"}
    return {"key": key, "title": key, "kind": kind, "tags": list(tags), "meta": meta}


LIB = [
    t("iron man", ["marvel"], ["action"], collection=1),
    t("iron man 2", ["marvel"], ["action"], collection=1),
    t("thor", ["marvel"], ["action", "fantasy"]),
    t("avengers", ["marvel"], ["action"]),
    t("frozen", ["disney", "kids"], ["animation", "family"]),
    t("moana", ["disney", "kids"], ["animation", "family"]),
    t("master chef", ["cooking", "reality"], ["reality"], kind="series"),
]


def test_nothing_to_go_by():
    assert for_you({"progress": {}, "mylist": [], "recent": []}, LIB) == []


def test_watching_marvel_suggests_marvel_first():
    person = {"progress": {"v1": {"key": "iron man", "position": 10, "duration": 100, "updated": time.time()}},
              "mylist": [], "recent": []}
    picks = for_you(person, LIB)
    assert "iron man" not in picks
    assert set(picks[:3]) == {"iron man 2", "thor", "avengers"}
    assert picks.index("thor") < picks.index("frozen") if "frozen" in picks else True


def test_searches_and_list_count():
    person = {"progress": {}, "mylist": [{"key": "frozen"}], "recent": ["moana"]}
    picks = for_you(person, LIB)
    assert "moana" not in picks  # A searched title counts as chosen already.
    assert "frozen" not in picks


def test_like_this_puts_the_collection_first():
    assert like(LIB[0], LIB)[0] == "iron man 2"
    assert "master chef" not in like(LIB[0], LIB)


def test_last_watched():
    person = {"progress": {"a": {"key": "thor", "updated": 1}, "b": {"key": "frozen", "updated": 5}}}
    assert last_watched(person, {x["key"]: x for x in LIB}) == "frozen"


def _t(key, kind="series", tags=(), genres=(), lang="en", **meta):
    return {"key": key, "title": key, "kind": kind, "tags": list(tags),
            "meta": {"genres": list(genres), "lang": lang, "id": f"tmdb:tv:{key}", **meta}}


def test_more_like_this_is_really_alike():
    crime = _t("breaking", tags=["crime", "drama"], genres=["crime", "drama"])
    titles = [
        crime,
        _t("ozark", tags=["crime", "drama"], genres=["crime", "drama"]),
        _t("peppa", tags=["kids", "animation"], genres=["animation", "kids"]),
        _t("bake", tags=["reality", "cooking"], genres=["reality"]),
        _t("sopranos", tags=["crime", "drama"], genres=["crime", "drama"]),
        _t("lovestory", tags=["romance", "drama"], genres=["romance", "drama"]),
    ]
    got = like(crime, titles)
    assert got[:2] == ["ozark", "sopranos"] or set(got[:2]) == {"ozark", "sopranos"}
    assert "peppa" not in got and "bake" not in got


def test_tmdb_recommendations_come_first_but_never_a_cartoon_for_a_crime_show():
    crime = _t("breaking", tags=["crime"], genres=["crime"], related=["tmdb:tv:better", "tmdb:tv:peppa"])
    titles = [crime, _t("better", tags=["comedy"], genres=["comedy"]), _t("peppa", tags=["kids", "animation"]),
              _t("ozark", tags=["crime"], genres=["crime"])]
    got = like(crime, titles)
    assert got[0] == "better" and "peppa" not in got and "ozark" in got


def test_thumbs_up_and_down():
    person = {"progress": {}, "mylist": [], "recent": [], "rated": {"frozen": 1}}
    picks = for_you(person, LIB)
    assert picks[0] == "moana"  # Liked Frozen: more like it.
    person["rated"]["moana"] = -1
    assert "moana" not in for_you(person, LIB)  # Never what was marked "not for me".
    watched = {"progress": {"v1": {"key": "iron man", "position": 10, "duration": 100, "updated": time.time()}},
               "mylist": [], "recent": [], "rated": {"thor": -1}}
    assert "thor" not in for_you(watched, LIB)
    watched["rated"]["iron man"] = -1
    assert last_watched(watched, {x["key"]: x for x in LIB}) is None


def test_tonight_fits_the_time_and_the_taste():
    movie = lambda key, minutes, genre, **more: {"key": key, "title": key, "kind": "movie", "tags": [], "versions": [{"id": key, "duration": minutes * 60}],
                                                 "meta": {"id": key, "name": key, "genres": [genre], "lang": "fr", "rating": 7}, **more}
    show = lambda key, minutes: {"key": key, "title": key, "kind": "series", "tags": [], "meta": {"id": key, "genres": ["comedy"], "lang": "fr"},
                                 "seasons": [{"season": 1, "episodes": [{"episode": n, "versions": [{"id": f"{key}{n}", "duration": minutes * 60}]} for n in (1, 2, 3)]}]}
    titles = [movie("seen", 100, "horror"), movie("alike", 105, "horror"), movie("long", 190, "horror"), movie("no", 100, "horror"), show("short", 22), show("hour", 58),
              {"key": "unknown", "title": "unknown", "kind": "movie", "tags": [], "meta": None, "versions": [{"id": "u", "duration": None}]}]
    person = {"progress": {"seen": {"key": "seen", "position": 6000, "duration": 6000, "updated": 1e10}}, "rated": {"no": -1}}
    keys = lambda minutes, kind="": [p["key"] for p in foryou.tonight(person, titles, minutes, kind, seed=1)]
    assert keys(30) == ["short"]
    assert set(keys(120)) == {"alike", "short", "hour"} and keys(120)[0] == "alike"
    assert "long" in keys(0) and "seen" not in keys(0) and "unknown" not in keys(0)
    assert keys(120, "series") and "alike" not in keys(120, "series")
    top = foryou.tonight(person, titles, 120, "movie")[0]
    assert top["minutes"] == 105 and top["why"] == "seen"


def test_tonight_follows_the_questionnaire():
    movie = lambda key, genre, rating=6: {"key": key, "title": key, "kind": "movie", "tags": [genre], "versions": [{"id": key, "duration": 6000}],
                                          "meta": {"id": key, "name": key, "genres": [genre], "rating": rating}}
    titles = [movie(f"scary{n}", "horror", 9) for n in range(8)] + [movie(f"funny{n}", "comedy") for n in range(7)] + [movie(f"sad{n}", "drama", 9) for n in range(5)]
    person = {"progress": {}, "taste": {"love": ["comedy"], "less": ["horror"], "kind": "", "liked": []}}
    for seed in range(20):
        picks = foryou.tonight(person, titles, 120, seed=seed)
        assert picks and all(p["key"].startswith("funny") and p["quiz"] == "קומדיה" for p in picks)
    few = [t for t in titles if t["key"] not in {f"funny{n}" for n in range(2, 7)}]
    keys = [p["key"] for p in foryou.tonight(person, few, 120, seed=3)]
    assert set(keys[:2]) == {"funny0", "funny1"} and all(k.startswith("sad") for k in keys[2:]) and len(keys) == 7
    person["mylist"] = [{"key": "scary1"}]  # Chosen by hand: still offered.
    assert "scary1" in [p["key"] for p in foryou.tonight(person, titles, 120, seed=1)]
    person["rated"] = {"funny0": -1}
    assert "funny0" not in [p["key"] for p in foryou.tonight(person, titles, 120, seed=1)]
    assert len(foryou.tonight({"progress": {}}, titles, 120, seed=1)) == 12  # No questionnaire: as before.


def test_tonight_by_mood():
    movie = lambda key, *genres: {"key": key, "title": key, "kind": "movie", "tags": [], "versions": [{"id": key, "duration": 6000}], "meta": {"id": key, "genres": list(genres)}}
    titles = [movie("laugh", "comedy"), movie("spoof", "comedy", "horror"), movie("scare", "horror"), movie("noir", "crime", "drama"), movie("tears", "drama", "romance"), movie("plain", "drama"), movie("unknown")]
    drawn = lambda mood: [p["key"] for p in foryou.tonight({"progress": {}}, titles, 120, mood=mood)]
    assert set(drawn("funny")) == {"laugh"} and set(drawn("tense")) == {"scare", "noir"}
    assert set(drawn("light")) == {"laugh", "tears"} and set(drawn("moving")) == {"tears", "plain"}
    assert len(drawn("")) == 7


def test_tonight_leaves_out_what_was_passed_over():
    titles = [{"key": f"m{n}", "title": f"m{n}", "kind": "movie", "tags": [], "versions": [{"id": str(n), "duration": 6000}], "meta": {"id": str(n)}} for n in range(5)]
    keys = {p["key"] for p in foryou.tonight({"progress": {}}, titles, 120, skip={"m1", "m3"})}
    assert keys == {"m0", "m2", "m4"}


def test_not_for_me_follows_a_title_whose_key_changed():
    def movie(key, ident):
        return {"key": key, "title": key, "kind": "movie", "tags": [], "meta": {"id": ident, "name": key}}

    person = {"rated": {"old": -1, "liked": 1}}
    assert foryou.not_for(person, [movie("old", "tmdb:movie:1"), movie("liked", "tmdb:movie:2"), movie("x", None)]) == {"old"}
    assert person["not_for_me"]["old"]["id"] == "tmdb:movie:1"
    assert foryou.not_for(person, [movie("new", "tmdb:movie:1"), movie("x", None)]) == {"old", "new"}
    person["rated"].pop("old")
    assert foryou.not_for(person, [movie("new", "tmdb:movie:1")]) == set()
