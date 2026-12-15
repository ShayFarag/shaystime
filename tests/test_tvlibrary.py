from server import tvlibrary


def test_plan_and_write(tmp_path):
    titles = [
        {"key": "a", "title": "Breaking Bad", "kind": "series", "year": None, "meta": {"name": "שובר שורות", "year": 2008},
         "seasons": [{"season": 1, "episodes": [{"episode": 1, "versions": [{"id": "-100:1"}]},
                                               {"episode": 2, "versions": [{"id": "-100:2"}]}]}]},
        {"key": "b", "title": "Dune", "kind": "movie", "year": 2021, "meta": None,
         "versions": [{"id": "-100:3", "quality": "1080p"}, {"id": "-100:4", "quality": "480p", "lite": True}, {"id": "-100:5"}]},
        {"key": "c", "title": "Saved", "kind": "movie", "year": None, "meta": None, "versions": [{"id": "-100:9"}]},
    ]
    files = tvlibrary.plan(titles, "http://10.0.0.5:8080/", token="abc", downloaded=lambda vid: vid == "-100:9")
    assert files == {
        "Shows/שובר שורות (2008)/Season 01/שובר שורות S01E01.strm": "http://10.0.0.5:8080/stream/-100%3A1?t=abc\n",
        "Shows/שובר שורות (2008)/Season 01/שובר שורות S01E02.strm": "http://10.0.0.5:8080/stream/-100%3A2?t=abc\n",
        "Movies/Dune (2021)/Dune (2021) - 1080p.strm": "http://10.0.0.5:8080/stream/-100%3A3?t=abc\n",
        "Movies/Dune (2021)/Dune (2021) - 480p.strm": "http://10.0.0.5:8080/stream/-100%3A4?t=abc\n",
    }
    manifest = tmp_path / "m.json"
    lib = tmp_path / "lib"
    (lib / "Movies").mkdir(parents=True)
    (lib / "Movies" / "mine.mkv").write_text("a downloaded file")
    assert tvlibrary.write(lib, files, manifest) == (4, 0)
    assert tvlibrary.write(lib, files, manifest) == (0, 0)  # Nothing changed: nothing written.
    fewer = {k: v for k, v in files.items() if "Dune" not in k}
    assert tvlibrary.write(lib, fewer, manifest) == (0, 2)
    assert not (lib / "Movies" / "Dune (2021)").exists()  # Its empty folder went too...
    assert (lib / "Movies" / "mine.mkv").exists() and (lib / "Movies").is_dir()  # ...nothing else.
    other = tmp_path / "disk"
    assert tvlibrary.write(other, fewer, manifest) == (2, 0)
    assert not (lib / "Shows" / "שובר שורות (2008)").exists() and (lib / "Shows").is_dir()  # Moved: the old ones went.
