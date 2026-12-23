from server.library import arrange_results, group_results, is_clip, merge_same_titles
from server.parse import parse_name


def _video(name, i, duration=3000):
    return {**parse_name(name), "id": str(i), "file_name": name, "caption": "", "size": 5000 + i, "duration": duration,
            "quality": None, "chat": "c", "date": None, "has_thumb": False}


def test_the_very_name_comes_first():
    titles = [
        {"title": "Parliament of Owls", "kind": "series", "count": 40, "meta": None},
        {"title": "הפרלמנט", "kind": "series", "count": 12, "meta": {"name": "הפרלמנט"}},
        {"title": "פרלמנט הציפורים", "kind": "movie", "count": 1, "meta": None, "versions": [{"duration": 5000}]},
    ]
    names = [t["title"] for t in arrange_results("הפרלמנט", [], titles)]
    assert names[0] == "הפרלמנט"
    # "פרלמנט" without ה׳ is the same name.
    assert arrange_results("פרלמנט", [], titles)[0]["title"] == "הפרלמנט"


def test_trailers_and_short_clips_are_left_out():
    trailer = {"title": "Dune Trailer", "kind": "movie", "versions": [{"duration": 150, "file_name": "Dune.Trailer.mp4"}]}
    promo = {"title": "Dune", "kind": "movie", "versions": [{"duration": 400, "file_name": "Dune official teaser"}]}
    movie = {"title": "Dune", "kind": "movie", "versions": [{"duration": 9000, "file_name": "Dune.2021.mkv"}]}
    unknown = {"title": "Dune", "kind": "movie", "versions": [{"duration": 0, "file_name": "Dune.mkv"}]}
    assert is_clip(trailer) and is_clip(promo) and not is_clip(movie) and not is_clip(unknown)
    assert arrange_results("Dune", [], [trailer, promo, movie]) == [movie]
    assert arrange_results("Dune", [], [trailer]) == [trailer]  # All there is: kept.


def test_a_show_whose_files_carry_each_seasons_year_is_one_title():
    """Game of Thrones S01 (2011) and S07 (2017) were two cards: each only "its" season."""
    videos = [_video(f"Game of Thrones {2010 + s} S0{s}E0{e}", s * 10 + e) for s in (1, 7) for e in (1, 2)]
    videos += [_video(f"Game of Thrones 2017 S01E01 re-upload", 99)]  # Same episode number, another year.
    groups = group_results(videos)
    for g in groups:
        g["meta"] = {"id": "tmdb:tv:1399", "name": "משחקי הכס", "year": 2011, "last_aired": "2019-05-19", "on_air": False}
    merged = merge_same_titles(videos, groups)
    shows = [t for t in merged if t["kind"] == "series"]
    assert len(shows) == 1 and [s["season"] for s in shows[0]["seasons"]] == [1, 7]


def test_two_shows_of_one_name_decades_apart_stay_apart():
    videos = [_video(f"Spider-Man 1994 S01E0{e}", e) for e in (1, 2)] + [_video(f"Spider-Man 2017 S01E0{e}", 10 + e) for e in (1, 2)]
    groups = group_results(videos)
    for g in groups:
        g["meta"] = {"id": "tmdb:tv:1", "name": "Spider-Man", "year": 1994, "last_aired": "1998-01-31"}
    assert len([t for t in merge_same_titles(videos, groups) if t["kind"] == "series"]) == 2
