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


def test_logo_cast_and_episode_names(tmp_path):
    import httpx

    from server.meta import pick_logo

    he = {"file_path": "/he.png", "iso_639_1": "he", "aspect_ratio": 2.5, "vote_average": 1}
    en = {"file_path": "/en.png", "iso_639_1": "en", "aspect_ratio": 2.5, "vote_average": 9}
    assert pick_logo([en, he])["url"].endswith("w500/he.png") and pick_logo([en, he])["he"]
    assert pick_logo([en])["he"] is False
    assert pick_logo([{**en, "file_path": "/x.svg"}, {**en, "iso_639_1": "fr"}]) is None

    asked = []

    def answer(request: httpx.Request):
        path, lang = request.url.path, request.url.params.get("language")
        asked.append((path, lang))
        if path == "/3/tv/7/aggregate_credits":
            return httpx.Response(200, json={"cast": [
                {"name": "Second", "order": 1, "roles": [{"character": "B"}]},
                {"name": "First", "order": 0, "roles": [{"character": "A"}], "profile_path": "/a.jpg"}]})
        if path == "/3/tv/7/season/2":
            he = lang == "he-IL"
            return httpx.Response(200, json={"episodes": [
                {"episode_number": 1, "name": "פרק 1" if he else "Pilot", "overview": "" if he else "It begins.", "still_path": "/s.jpg"},
                {"episode_number": 2, "name": "השני" if he else "Second", "overview": "סיפור" if he else "Story"},
                {"episode_number": 3, "name": "פרק 3" if he else "Episode 3", "overview": ""}]})
        return httpx.Response(500)

    async def run():
        meta = Metadata(tmp_path / "m.json", "k" * 32)
        await meta.http.aclose()
        meta.http = httpx.AsyncClient(transport=httpx.MockTransport(answer))

        async def fake_translate(text, to="iw"):
            return "\n".join("עברית " + line for line in text.split("\n"))

        meta.translate = fake_translate
        cast = await meta.cast("tmdb:tv:7")
        assert [(c["name"], c["role"]) for c in cast] == [("First", "A"), ("Second", "B")]
        assert cast[0]["photo"].endswith("w185/a.jpg") and cast[1]["photo"] is None
        assert meta.plays_somewhere("first") and not meta.plays_somewhere("nobody")
        episodes = await meta.episodes("tmdb:tv:7", 2)
        assert episodes["1"].pop("still").endswith("w780/s.jpg")
        assert episodes == {"1": {"name": "עברית Pilot", "about": "עברית It begins."}, "2": {"name": "השני", "about": "סיפור", "still": None}}
        before = len(asked)
        await meta.cast("tmdb:tv:7"), await meta.episodes("tmdb:tv:7", 2)
        assert len(asked) == before  # Remembered.
        assert await meta.episodes("tmdb:tv:8", 1) == {} and "season|tmdb:tv:8|1" not in meta.cache  # An error is not.
        await meta.close()

    asyncio.run(run())
