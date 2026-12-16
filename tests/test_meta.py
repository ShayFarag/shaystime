import asyncio

from server.meta import Metadata


def test_english_descriptions_are_translated_once(tmp_path):
    async def run():
        meta = Metadata(tmp_path / "m.json", None)
        asked = []

        async def fake_translate(text):
            asked.append(text)
            return "תרגום"

        meta.translate = fake_translate
        meta.cache = {
            "movie|a|": {"name": "A", "overview": "An English description."},
            "movie|b|": {"name": "B", "overview": "תקציר בעברית"},
            "movie|c|": None,
        }
        assert await meta.translate_known() == 0
        assert meta.cache["movie|a|"]["overview"] == "תרגום" and meta.cache["movie|b|"]["overview"] == "תקציר בעברית"
        await meta.translate_known()
        assert asked == ["An English description."]  # Not translated twice.
        await meta.close()

    asyncio.run(run())


def test_details_from_tmdb_and_tvmaze(tmp_path):
    import httpx

    def answer(request: httpx.Request):
        path = request.url.path
        if path == "/3/movie/24428":
            return httpx.Response(200, json={
                "genres": [{"id": 28}, {"id": 878}], "production_companies": [{"name": "Marvel Studios"}],
                "original_language": "en", "production_countries": [{"iso_3166_1": "US"}], "original_title": "The Avengers",
                "belongs_to_collection": {"id": 86311, "name": "הנוקמים - אוסף"},
            })
        if path == "/shows/82":
            return httpx.Response(200, json={"name": "Game of Thrones", "genres": ["Drama", "Fantasy"], "type": "Scripted",
                                              "language": "English", "network": {"name": "HBO", "country": {"code": "US"}}})
        if path == "/3/tv/1":
            return httpx.Response(404)
        return httpx.Response(500)

    async def run():
        meta = Metadata(tmp_path / "m.json", "k" * 32)
        await meta.http.aclose()
        meta.http = httpx.AsyncClient(transport=httpx.MockTransport(answer))
        meta.cache = {
            "movie|avengers|": {"id": "tmdb:movie:24428", "name": "הנוקמים"},
            "series|got|": {"id": "tvmaze:82", "name": "GoT"},
            "series|gone|": {"id": "tmdb:tv:1", "name": "Gone"},
            "series|x|": {"id": "tmdb:tv:2", "name": "Server error"},
        }
        assert await meta.detail_known() == 0
        avengers = meta.cache["movie|avengers|"]
        assert avengers["studios"] == ["Marvel Studios"] and avengers["genres"] == ["action", "scifi"]
        assert avengers["original"] == "The Avengers" and avengers["collection"]["id"] == 86311 and avengers["detailed"]
        got = meta.cache["series|got|"]
        assert got["studios"] == ["HBO"] and got["lang"] == "en" and got["countries"] == ["US"] and "fantasy" in got["genres"]
        assert meta.cache["series|gone|"]["detailed"]  # Gone from TMDB: not asked again.
        assert not meta.cache["series|x|"].get("detailed")  # A server error: asked again later.
        await meta.close()

    asyncio.run(run())


def test_hebrew_search_gets_english_names(tmp_path):
    import httpx

    asked = []

    def answer(request: httpx.Request):
        asked.append(request.url.host)
        if request.url.path == "/3/search/multi":
            assert request.url.params["query"] == "ספיידרמן"
            return httpx.Response(200, json={"results": [
                {"media_type": "person", "name": "Someone"},
                {"media_type": "tv", "name": "Spider-Man: The Animated Series", "original_name": "Spider-Man: The Animated Series",
                 "first_air_date": "1994-11-19"},
            ]})
        return httpx.Response(500)

    async def run():
        meta = Metadata(tmp_path / "m.json", "k" * 32)
        await meta.http.aclose()
        meta.http = httpx.AsyncClient(transport=httpx.MockTransport(answer))
        names = await meta.other_names("ספיידרמן סדרה 1994")
        assert names == ["Spider-Man: The Animated Series", "Spider-Man"]
        assert await meta.other_names("ספיידרמן סדרה 1994") == names and len(asked) == 1  # Remembered.
        assert await meta.other_names("Spider-Man") == []  # Typed in English already.
        await meta.close()

    asyncio.run(run())


def test_hebrew_search_without_tmdb_is_translated(tmp_path):
    async def run():
        meta = Metadata(tmp_path / "m.json", None)

        async def fake_translate(text, to="iw"):
            return "The Lion King" if to == "en" else None

        meta.translate = fake_translate
        assert await meta.other_names("מלך האריות") == ["The Lion King"]
        await meta.close()

    asyncio.run(run())
