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
