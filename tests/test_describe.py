import pytest

from server.describe import discover, matching, read


def t(key, kind="movie", tags=(), **meta):
    return {"key": key, "title": key, "kind": kind, "tags": list(tags), "year": None, "meta": meta}


@pytest.mark.parametrize("query, kind, genres, origin, since, until, rating", [
    ("קומדיה ישראלית משנות ה-90", None, ["comedy"], "lang:he", 1990, 1999, None),
    ("סרט אימה עם דירוג מעל 7", "movie", ["horror"], None, None, None, 7),
    ("סדרת פשע בריטית משנות האלפיים", "series", ["crime"], "country:GB", 2000, 2009, None),
    ("דרמה צרפתית בין 2000 ל-2010", None, ["drama"], "lang:fr", 2000, 2010, None),
    ("horror movies rated above 7.5", "movie", ["horror"], None, None, None, 7.5),
    ("korean series", "series", [], "lang:ko", None, None, None),
    ("סרטים מ-2019", "movie", [], None, 2019, 2019, None),
])
def test_reads_a_description(query, kind, genres, origin, since, until, rating):
    r = read(query)
    assert r["sure"]
    assert (r["kind"], r["genres"], r["origin"], r["since"], r["until"], r["rating"]) == (kind, genres, origin, since, until, rating)


@pytest.mark.parametrize("query", ["הארי פוטר", "1917", "300", "2012", "מלחמת הכוכבים", "משפחה מודרנית", "American Horror Story", "Scary Movie",
                                   "La Casa de Papel", "סרט", "ישראלי", "סרטי מארוול", "", "?", "סרט 1 או 2"])
def test_a_name_is_not_a_description(query):
    assert read(query) is None


def test_only_kinds_may_be_a_name():
    assert read("אימה")["sure"] is False
    assert read("אהבה ומלחמה")["sure"] is False


def test_what_fits():
    library = [t("old", genres=["comedy"], lang="he", year=1995, rating=6), t("us", genres=["comedy"], lang="en", year=1995, rating=9),
               t("new", genres=["comedy"], lang="he", year=2015, rating=9), t("show", "series", ["israeli"], genres=["comedy"], year=1991, rating=8), t("bare")]
    library[4]["meta"] = None
    assert [x["key"] for x in matching(library, read("קומדיה ישראלית משנות ה-90"))] == ["show", "old"]
    assert [x["key"] for x in matching(library, read("סרטי קומדיה עם דירוג מעל 7"))] == ["us", "new"]


def test_what_tmdb_is_asked():
    assert [p for p, _ in discover(read("קומדיה ישראלית משנות ה-90"))] == ["movie", "tv"]
    (path, q), = discover(read("סרט אימה עם דירוג מעל 7"))
    assert path == "movie" and q["with_genres"] == "27" and q["vote_average.gte"] == 7
    assert discover(read("סדרות אימה")) == []  # TMDB has no such kind of series.
    assert discover(read("סרטי ילדים מדובבים")) == []
