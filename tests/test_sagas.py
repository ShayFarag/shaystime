"""Lists of a series of movies: what was asked for, TMDB's collection and what is missing."""
import asyncio

import httpx
import pytest

from server.meta import Metadata
from server.sagas import Hunt, Sagas, fit, is_marvel, more_for, read, with_library

FAST = [(9799, "מהיר ועצבני", "The Fast and the Furious", "2001-06-22"), (584, "מהיר ועצבני 2", "2 Fast 2 Furious", "2003-06-05"),
        (9615, "מהיר ועצבני: טוקיו דריפט", "The Fast and the Furious: Tokyo Drift", "2006-06-03"), (13804, "מהיר ועצבני 4", "Fast & Furious", "2009-04-02"),
        (51497, "מהיר ועצבני 5", "Fast Five", "2011-04-20"), (82992, "מהיר ועצבני 6", "Fast & Furious 6", "2013-05-21"),
        (755679, "מהיר ועצבני 11", "Fast Forever", "")]


@pytest.mark.parametrize("said, name, how", [
    ("סדרת הסרטים של מהיר ועצבני", "מהיר ועצבני", "list"), ("רשימת הסרטים של מארוול", "מארוול", "list"),
    ("אני רוצה את רשימת הסרטים של מארוול", "מארוול", "list"), ("כל הסרטים של הארי פוטר", "הארי פוטר", "list"),
    ("סרטי ג'יימס בונד", "ג'יימס בונד", "list"), ("מהיר ועצבני כל הסרטים", "מהיר ועצבני", "list"),
    ("סדר הצפייה של מלחמת הכוכבים", "מלחמת הכוכבים", "list"), ("סדר צפיה מלחמת הכוכבים", "מלחמת הכוכבים", "list"),
    ("תראה לי את כל הסרטים של רוקי בבקשה?", "רוקי", "list"), ("באיזה סדר לראות את איקס מן?", "איקס מן", "list"),
    ("שר הטבעות לפי הסדר", "שר הטבעות", "list"), ("טרילוגיית המטריקס", "המטריקס", "list"), ("הסאגה של דמדומים", "דמדומים", "list"),
    ("all fast and furious movies", "fast and furious", "list"), ("Harry Potter in order", "Harry Potter", "list"),
    ("star wars watch order", "star wars", "list"), ("the dark knight trilogy", "dark knight", "list"),
    ("כל הארי פוטר", "הארי פוטר", "maybe"), ("כל החיים לפניו", "החיים לפניו", "maybe"),
    ("מהיר ועצבני", "מהיר ועצבני", ""), ("The Matrix", "The Matrix", ""), ("מה קרה באנג'י", "מה קרה באנג'י", ""),
    ("סרטי אימה", "", ""), ("כל הסרטים של דיסני", "", ""), ("כל הסרטים", "", ""), ("סרטים מדובבים", "", ""), ("סרטים", "", ""),
    ("כל הפרקים של פאודה", "", ""), ("פאודה עונה 2", "", ""), ("", "", ""), ("???", "", ""),
])
def test_what_was_asked(said, name, how):
    assert read(said) == (name, how)


def test_marvel():
    assert is_marvel("מארוול") and is_marvel("Marvel") and not is_marvel("קפטן מארוול")


def movie(ident, he, en, day, votes=5000):
    return {"id": ident, "title": he, "original_title": en, "release_date": day, "vote_count": votes, "poster_path": f"/{ident}.jpg"}


class Tmdb:
    def __init__(self):
        self.asked = []

    def __call__(self, request):
        path, q = request.url.path[3:], dict(request.url.params)
        self.asked.append(path)
        english = q.get("language") == "en-US"
        say = lambda rows: [{**movie(*r), "title": r[2] if english else r[1]} for r in rows]
        if path == "search/collection":
            hit = [{"id": 9485, "name": "x"}, {"id": 77, "name": "y"}] if q["query"] in ("מהיר ועצבני", "החיים") else []
            return httpx.Response(200, json={"results": hit})
        if path == "search/movie":
            if "Hobbs" in q["query"]:
                return httpx.Response(200, json={"results": [movie(1, "אחר", "Hobbs", "2019-01-01"), movie(384018, "הובס ושו", "Fast & Furious Presents: Hobbs & Shaw", "2019-08-01")]})
            return httpx.Response(200, json={"results": say(FAST[:3]) if q["query"] == "מהיר ועצבני" else []})
        if path.startswith("movie/"):
            return httpx.Response(200, json={"belongs_to_collection": {"id": 9485}})
        if path == "collection/9485":
            return httpx.Response(200, json={"id": 9485, "name": "The Fast and the Furious Collection" if english else "מהיר ועצבני - אוסף", "parts": say(FAST)})
        if path == "collection/77":
            return httpx.Response(200, json={"id": 77, "name": "צעצועים מהיר ועצבני", "parts": [movie(5, "א", "A", "2001-01-01", 3), movie(6, "ב", "B", "2002-01-01", 3)]})
        return httpx.Response(404, json={})


def test_find_and_order(tmp_path):
    tmdb = Tmdb()

    async def go():
        meta = Metadata(tmp_path / "m.json", "k" * 32)
        meta.http = httpx.AsyncClient(transport=httpx.MockTransport(tmdb))
        sagas = Sagas(meta)
        lists = await sagas.find("מהיר ועצבני")
        assert [s["id"] for s in lists] == [9485]  # The one that hardly anyone knows is left out.
        saga = lists[0]
        assert saga["name"] == "מהיר ועצבני" and saga["en"] == "The Fast and the Furious" and saga["story"]
        assert [p["year"] for p in saga["parts"]] == [2001, 2003, 2006, 2009, 2011, 2013, 2019, None]
        hobbs = next(p for p in saga["parts"] if p["year"] == 2019)
        assert hobbs["extra"] and hobbs["id"] == "tmdb:movie:384018"
        plot = [p["en"] for p in sorted(saga["parts"], key=lambda p: p["story"])]
        assert plot[4:7] == ["Fast & Furious 6", "The Fast and the Furious: Tokyo Drift", "Fast & Furious Presents: Hobbs & Shaw"]
        assert plot[-1] == "Fast Forever"
        asked = len(tmdb.asked)
        assert await sagas.find("מהיר ועצבני") == lists and len(tmdb.asked) == asked  # Remembered.
        assert await sagas.find("החיים", sure=False) == []
        assert await Sagas(Metadata(tmp_path / "n.json", None)).find("מהיר ועצבני") == []

    asyncio.run(go())


def test_fit():
    saga = {"name": "מהיר ועצבני", "en": "The Fast and the Furious", "parts": [{"name": "הובס ושו", "en": "Hobbs & Shaw"}]}
    assert fit("מהיר ועצבני", saga) == fit("fast and furious", saga) == fit("Hobbs and Shaw", saga) == 2
    assert fit("עצבני", saga) == 1 and fit("עצב", saga) == 0 and fit("ast", saga) == 0


def test_more_for():
    for name in ("The Fast and the Furious Collection", "Fast & Furious Collection", "Star Wars Collection", "The Lord of the Rings Collection",
                 "Harry Potter Collection", "The Conjuring Collection", "X-Men Collection", "Ocean's Collection", "Despicable Me Collection"):
        assert more_for(name), name
    assert not more_for("The Fast Show Collection") and not more_for("")


def test_with_library():
    def t(key, year=None, kind="movie", **meta):
        return {"key": key, "kind": kind, "title": key, "year": year, "meta": meta or None}

    def p(ident, name, en, day):
        return {"id": f"tmdb:movie:{ident}", "name": name, "en": en, "date": day, "year": int(day[:4]) if day else None}

    saga = {"parts": [p(1, "ראשון", "First", "2001-01-01"), p(2, "שני", "Second", "2003-01-01"), p(3, "שלישי", "Third", "2005-01-01"),
                      p(4, "רביעי", "Fourth", "2007-01-01"), p(5, "חמישי", "Fifth", "2999-01-01"), p(6, "שישי", "Sixth", "")]}
    found = with_library(saga, [t("other name", 2001, id="tmdb:movie:1"), t("Second", 2004), t("Third", 1950), t("שלישי", 2005, kind="series"),
                                t("Fourth", 2007, id="tmdb:movie:999")])
    assert [x["key"] for x in found] == ["other name", "Second", None, None, None, None]
    assert [x["out"] for x in found] == [True] * 4 + [False, False]


def test_hunt():
    asked = []

    async def look(part):
        asked.append(part["id"])
        if part["id"] == "gone":
            raise ConnectionError
        return part["id"] == "here"

    def part(i):
        return {"id": i, "name": i, "en": i}

    async def go():
        hunt = Hunt(look, lambda: 0)
        hunt.PAUSE = 0
        job = hunt.start({"id": 1}, [part("here"), part("not")])
        assert hunt.start({"id": 1}, [part("again")]) is job  # One hunt for a list at a time.
        await job["task"]
        assert hunt.public(1) == {"running": False, "total": 2, "done": 2, "found": 1, "now": None, "none": ["not"], "stopped": False}
        job = hunt.start({"id": 2}, [part("gone"), part("gone"), part("later")])
        await job["task"]
        assert job["stopped"] and job["none"] == [] and "later" not in asked and hunt.public(3) is None
        # Telegram asked for a long wait: stops, and does not call the movie missing.
        slow = Hunt(look, lambda: 600)
        job = slow.start({"id": 4}, [part("not"), part("here")])
        await job["task"]
        assert job["stopped"] and job["none"] == [] and job["done"] == 1

    asyncio.run(go())
