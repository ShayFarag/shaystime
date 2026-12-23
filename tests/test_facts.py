"""A show's episode counts are asked again, since it goes on after it was first looked up."""
import asyncio

import httpx

from server.meta import Metadata


def test_show_facts(tmp_path):
    asked = []

    def answer(request):
        asked.append(request.url.path)
        if "tvmaze" in request.url.host:
            return httpx.Response(200, json=[{"season": 1, "number": 1, "airdate": "2019-01-01"}, {"season": 1, "number": 2, "airdate": "2019-01-08"},
                                             {"season": 1, "number": 3, "airdate": "2999-01-08"}])
        return httpx.Response(200, json={
            "status": "Returning Series", "last_air_date": "2020-02-01", "last_episode_to_air": {"season_number": 2, "episode_number": 3},
            "seasons": [{"season_number": 1, "episode_count": 8, "air_date": "2019-01-01"}, {"season_number": 2, "episode_count": 9, "air_date": "2020-01-01"}],
            "alternative_titles": {"results": [{"iso_3166_1": "IL", "title": "השם האחר"}, {"iso_3166_1": "FR", "title": "Autre"}]},
            "translations": {"translations": [{"iso_639_1": "en", "data": {"name": "The Show"}}]}})

    async def go():
        meta = Metadata(tmp_path / "m.json", "k" * 32)
        meta.http = httpx.AsyncClient(transport=httpx.MockTransport(answer))
        meta.cache["series|show|"] = {"id": "tmdb:tv:5", "name": "סדרה", "season_counts": {"1": 8}}
        before = meta.version
        assert await meta.show_facts("tmdb:tv:5") == ["The Show", "השם האחר"]
        assert meta.cache["series|show|"]["season_counts"] == {"1": 8, "2": 3} and meta.version > before
        assert await meta.show_facts("tmdb:tv:5") == ["The Show", "השם האחר"] and len(asked) == 1
        meta.cache["series|other|"] = {"id": "tvmaze:9", "name": "אחרת", "season_counts": {"1": 1}}
        assert await meta.show_facts("tvmaze:9") == [] and meta.cache["series|other|"]["season_counts"] == {"1": 2}

    asyncio.run(go())
