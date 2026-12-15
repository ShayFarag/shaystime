import time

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
