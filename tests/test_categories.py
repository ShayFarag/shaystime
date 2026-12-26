from server.categories import MARVEL_STORY, marvel_order, normalize_genres, shelves, tags_for


def title(name, kind="movie", files=(), sources=(), **meta):
    versions = [{"file_name": f, "caption": ""} for f in files]
    t = {"key": name.lower(), "title": name, "kind": kind, "year": meta.get("year"), "sources": list(sources), "meta": meta or None}
    if kind == "series":
        t["seasons"] = [{"season": 1, "episodes": [{"episode": 1, "versions": versions}]}]
    else:
        t["versions"] = versions
    return t


def test_genres_from_every_service():
    assert normalize_genres([16, 10751]) == ["animation", "family"]
    assert normalize_genres(["Anime", "Action"]) == ["anime", "action"]
    assert normalize_genres(["Kids & Family"]) == ["family", "kids"]
    assert "scifi" in normalize_genres(["Science-Fiction"])
    assert normalize_genres(["Reality"]) == ["reality"]
    assert normalize_genres(["Talk Show"]) == ["talk"]


def test_studios_and_channels():
    assert "marvel" in tags_for(title("Iron Man", studios=["Marvel Studios"], genres=["action"], lang="en"))
    assert tags_for(title("Frozen", studios=["Walt Disney Animation Studios"], genres=["animation", "family"]))[:1] == ["disney"]
    assert "hbo" in tags_for(title("Succession", "series", studios=["HBO"]))
    assert "netflix" in tags_for(title("Dark", "series", studios=["Netflix"], lang="de"))
    assert "apple" in tags_for(title("Severance", "series", studios=["Apple TV+"]))
    hit = tags_for(title("הישרדות", "series", studios=["Reshet 13"], genres=["reality"], lang="he"))
    assert {"reshet", "israeli", "reality"} <= set(hit)
    assert {"keshet", "israeli"} <= set(tags_for(title("חזרות", "series", studios=["Keshet 12"])))
    assert "kan" in tags_for(title("שטיסל", "series", studios=["Kan 11"]))
    # Words that only look like a channel are not one.
    assert "kan" not in tags_for(title("Kansas City", studios=["Kansas Films"]))
    assert "hot" not in tags_for(title("Hot Shots!", studios=["20th Century Fox"]))


def test_genres_and_words():
    assert "anime" in tags_for(title("Naruto", "series", studios=["TV Tokyo"], genres=["animation", "action"], lang="ja"))
    assert "animation" not in tags_for(title("Naruto", "series", genres=["animation"], lang="ja"))
    assert "animation" in tags_for(title("Shrek", genres=["animation", "comedy"], lang="en"))
    # Cartoons for grown-ups are not on the cartoons shelf.
    assert "animation" not in tags_for(title("Family Guy", "series", genres=["animation", "comedy"], lang="en"))
    assert "animation" not in tags_for(title("Rick and Morty", "series", genres=["animation", "comedy"], lang="en", age="adult"))
    assert "animation" in tags_for(title("Bluey", "series", genres=["animation", "kids"], lang="en"))
    assert "dubbed" in tags_for(title("שרק", files=["שרק מדובב 1080p.mp4"]))
    assert "dubbed" not in tags_for(title("שרק", files=["שרק 1080p.mp4"]))
    assert "kids" in tags_for(title("Bluey", "series", genres=["kids"]))
    assert "cooking" in tags_for(title("מאסטר שף", "series", lang="he"))
    assert "cooking" in tags_for(title("Chef's Table", "series", genres=["documentary"]))
    assert "cooking" not in tags_for(title("שפיץ", "series"))  # "שף" only as a whole word.
    assert "anime" in tags_for(title("One Piece", "series", sources=["אנימה מתורגמת"]))
    assert "korean" in tags_for(title("Squid Game", "series", lang="ko", genres=["drama"]))
    assert tags_for(title("Unknown")) == []


def test_shelves_and_marvel_order():
    titles = [
        title("Iron Man", studios=["Marvel Studios"], year=2008, original="Iron Man", poster="p1"),
        title("Captain Marvel", studios=["Marvel Studios"], year=2019, original="Captain Marvel"),
        title("לוקי", "series", studios=["Marvel Studios"], year=2021, original="Loki"),
        title("Iron Man", kind="series", year=2008),  # Not the movie: a show of the same name.
    ]
    for t in titles:
        t["tags"] = tags_for(t)
    found = shelves(titles)
    assert found[0]["id"] == "marvel-order"
    marvel = next(s for s in found if s["id"] == "marvel")
    assert marvel["count"] == 3 and marvel["posters"] == ["p1"]
    story = marvel_order(titles)
    names = [e["name"] for e in story if e["key"]]
    assert names == ["Captain Marvel", "Iron Man", "Loki", "Loki"]  # Two seasons, two places.
    assert next(e for e in story if e["name"] == "Iron Man")["key"] == titles[0]["key"]
    release = [e["name"] for e in marvel_order(titles, "release") if e["key"]]
    assert release == ["Iron Man", "Captain Marvel", "Loki", "Loki"]
    assert [e["name"] for e in marvel_order(titles, "release")][:3] == ["Iron Man", "The Incredible Hulk", "Iron Man 2"]


def test_marvel_list_is_the_official_one():
    keys = [(name, season) for name, _, _, season in MARVEL_STORY]
    assert len(keys) == len(set(keys)) == 78
    assert keys[0] == ("Eyes of Wakanda", 1) and keys[-1] == ("Wonder Man", 1)
    at = keys.index
    # Where the official order differs from the order of release.
    run = [("Iron Fist", 1), ("The Defenders", 1), ("Captain America: Civil War", None), ("Black Widow", None), ("Black Panther", None)]
    assert keys[at(run[0]) : at(run[0]) + 5] == run
    assert at(("Loki", 1)) < at(("Hawkeye", 1)) < at(("Loki", 2)) < at(("What If...?", 3)) < at(("Daredevil: Born Again", 1))


def test_marvel_seasons_stand_on_their_own():
    def show(name, year, seasons):
        t = title(name, "series", year=year, original=name)
        t["seasons"] = [{"season": n, "episodes": []} for n in seasons]
        return t

    old, new = show("Marvel's Daredevil", 2015, [1, 3]), show("Daredevil: Born Again", 2025, [1, 2])
    what = show("What If...?", 2021, [2])
    film = title("Agent Carter", year=2013, original="Marvel One-Shot: Agent Carter")
    found = {(e["name"], e["season"]): e for e in marvel_order([old, new, what, film])}
    assert [found["Daredevil", n]["here"] for n in (1, 2, 3)] == [True, False, True]
    assert found["Daredevil", 2]["key"] == old["key"]  # The show is in, that season is not.
    assert found["Daredevil: Born Again", 2]["key"] == new["key"] and found["Daredevil: Born Again", 2]["since"]
    assert not found["What If...?", 1]["here"] and found["What If...?", 2]["here"]
    assert found["Agent Carter", None]["here"]
    assert not found["The Punisher", 1]["key"]


def test_hashtags_do_not_make_a_shelf():
    t = title("The Odyssey", files=[])
    t["versions"] = [{"file_name": "The Odyssey 2026.mp4", "caption": "#ספיידרמן #מארוול @marvel_il t.me/marvel"}]
    assert "marvel" not in tags_for(t)
