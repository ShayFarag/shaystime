import asyncio

import httpx

from server.meta import Metadata


def made(tmp_path, answers, key="k"):
    asked = []

    def handle(request):
        asked.append((request.url.path, dict(request.url.params)))
        for path, body in answers.items():
            if request.url.path.endswith(path):
                return httpx.Response(200, json=body)
        return httpx.Response(404)
    m = Metadata(tmp_path / "m.json", key)
    m.http = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    return m, asked


ROW = {"id": 5, "title": "אבודים בחלל", "original_title": "Lost", "release_date": "1998-04-03", "poster_path": "/p.jpg", "vote_average": 6.24}


def test_candidates_with_the_year_asked_first(tmp_path):
    m, asked = made(tmp_path, {"/search/movie": {"results": [{**ROW, "id": 6, "release_date": "2018-01-01"}, ROW]}})
    rows = asyncio.run(m.candidates("Lost 1998", "movie"))
    assert [r["id"] for r in rows] == ["tmdb:movie:5", "tmdb:movie:6"]
    assert rows[0]["year"] == 1998 and rows[0]["rating"] == 6.2 and rows[0]["poster"].endswith("/p.jpg")
    assert [q["query"] for _, q in asked] == ["Lost 1998", "Lost"]


def test_candidates_without_a_key(tmp_path):
    m, _ = made(tmp_path, {"/search/shows": [{"show": {"id": 9, "name": "Lost", "premiered": "2004-09-22", "image": None}}],
                           "/search": {"results": [{"trackId": 3, "trackName": "Up", "releaseDate": "2009-05-29", "artworkUrl100": "a/100x100bb.jpg"}]}}, None)
    assert asyncio.run(m.candidates("Lost", "series"))[0]["id"] == "tvmaze:9"
    assert asyncio.run(m.candidates("Up", "movie"))[0]["poster"] == "a/400x600bb.jpg"


def test_by_id_is_kept_and_an_unknown_id_is_none(tmp_path):
    m, asked = made(tmp_path, {"/movie/5": {**ROW, "overview": "סיפור", "genres": [{"id": 878}], "original_language": "en"}})

    async def go():
        assert await m.by_id("tmdb:movie:404") is None
        got = await m.by_id("tmdb:movie:5")
        before = len(asked)
        return got, await m.by_id("tmdb:movie:5"), len(asked) - before
    got, again, more = asyncio.run(go())
    assert got["name"] == "אבודים בחלל" and got["genres"] == ["scifi"] and got["original"] == "Lost"
    assert again is got and more == 0 and m.known_id("tmdb:movie:5") is got


def test_discover(tmp_path):
    m, asked = made(tmp_path, {"/discover/movie": {"results": [ROW]}})
    rows = asyncio.run(m.discover("movie", {"with_genres": "27"}))
    assert rows[0]["name"] == "אבודים בחלל" and asked[0][1]["with_genres"] == "27" and len(asked) == 2
    asyncio.run(m.discover("movie", {"with_genres": "27"}))
    assert len(asked) == 2  # Remembered.
