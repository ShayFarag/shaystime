from server.library import group_results
from server.parse import parse_name


def test_episode_dots():
    p = parse_name("Breaking.Bad.S02E05.720p.BluRay.x264.mkv")
    assert (p["title"], p["season"], p["episode"], p["kind"]) == ("Breaking Bad", 2, 5, "series")


def test_episode_x_form():
    p = parse_name("The Office 3x07 HDTV.mp4")
    assert (p["title"], p["season"], p["episode"]) == ("The Office", 3, 7)


def test_hebrew_episode():
    p = parse_name("פאודה עונה 2 פרק 4.mp4")
    assert (p["title"], p["season"], p["episode"]) == ("פאודה", 2, 4)


def test_hebrew_episode_only():
    p = parse_name("שטיסל פרק 3.mp4")
    assert (p["title"], p["season"], p["episode"]) == ("שטיסל", 1, 3)


def test_movie_with_year():
    p = parse_name("Inception.2010.1080p.WEB-DL.mkv")
    assert (p["title"], p["year"], p["kind"]) == ("Inception", 2010, "movie")


def test_movie_year_in_parens():
    p = parse_name("Dune Part Two (2024) [1080p].mp4")
    assert (p["title"], p["year"]) == ("Dune Part Two", 2024)


def test_channel_tag_and_caption_fallback():
    p = parse_name("video_2024-01-01.mp4", "@SomeChannel\nThe Bear S01E02\nmore text")
    assert p["title"] in ("The Bear",) and p["episode"] == 2


def test_channel_tag_stripped():
    p = parse_name("[@chan] Severance S02E01 1080p.mkv")
    assert (p["title"], p["season"], p["episode"]) == ("Severance", 2, 1)


def test_series_title_with_year():
    p = parse_name("Doctor.Who.2005.S01E01.mkv")
    assert p["title"] == "Doctor Who" and p["year"] == 2005 and p["episode"] == 1


def video(vid, name, size=100, chat="A", quality=None):
    p = parse_name(name)
    return {"id": vid, **p, "file_name": name, "size": size, "chat": chat, "quality": quality,
            "date": "2024-01-01", "has_thumb": True, "duration": 3000}


def test_grouping():
    videos = [
        video("1:1", "Show.S01E01.mkv"), video("1:2", "Show.S01E02.mkv"),
        video("2:1", "Show.S01E01.mkv", chat="B"),  # same file elsewhere
        video("2:2", "Show.S01E01.mkv", size=999, chat="B", quality="1080p"),
        video("1:3", "Show.S02E01.mkv"), video("1:4", "Movie.2020.mp4"),
    ]
    groups = {g["key"]: g for g in group_results(videos)}
    show = groups["show"]
    assert show["kind"] == "series" and [s["season"] for s in show["seasons"]] == [1, 2]
    ep1 = show["seasons"][0]["episodes"][0]
    assert len(ep1["versions"]) == 2 and ep1["versions"][0]["quality"] == "1080p"
    assert groups["movie"]["kind"] == "movie" and groups["movie"]["year"] == 2020


def test_best_standard_quality_first_and_low_flag():
    from server.tg import quality_from_size
    assert quality_from_size(1920, 800) == "1080p"   # A wide film.
    assert quality_from_size(1080, 1920) == "1080p"  # A tall phone video.
    assert quality_from_size(3840, 2160) == "2160p"
    assert quality_from_size(1280, 720) == "720p"
    assert quality_from_size(854, 480) == "480p"
    assert quality_from_size(None, None) is None
    videos = [
        video("1:1", "Film.2020.mp4", size=500, quality="480p"),
        video("1:2", "Film.2020.mp4", size=9000, quality="2160p"),
        video("1:3", "Film.2020.mp4", size=2000, quality="1080p"),
        video("1:4", "Film.2020.mp4", size=3000, quality="1080p"),
        video("1:5", "Film.2020.mp4", size=1000, quality=None),
    ]
    versions = group_results(videos)[0]["versions"]
    assert [v["id"] for v in versions] == ["1:4", "1:5"]  # The best, and the first lighter copy.
    assert [v.get("lite", False) for v in versions] == [False, True]


def test_same_title_written_differently_is_one():
    from server.library import merge_same_titles
    from server.parse import title_key
    assert title_key("Spider-Man") == title_key("Spider Man") == title_key("spiderman")
    videos = [video("1:1", "Spider-Man.2002.1080p.mkv"), video("1:2", "ספיידרמן 2002 מדובב.mp4", size=7)]
    groups = group_results([dict(v) for v in videos])
    assert len(groups) == 2  # Hebrew and English names: only the metadata can tell.
    for g in groups:
        g["meta"] = {"name": "Spider-Man", "year": 2002}
    merged = merge_same_titles(videos, groups)
    assert len(merged) == 1 and len(merged[0]["versions"]) == 2 and merged[0]["meta"]["name"] == "Spider-Man"


def test_relevant_only_when_the_name_matches():
    from server.library import relevant
    spider = video("1:1", "Spider-Man.No.Way.Home.mkv")
    odyssey = {**video("1:2", "The.Odyssey.2026.mkv"), "caption": "The Odyssey\nמהבמאי של...\n\n#ספיידרמן #מארוול"}
    hebrew = {**video("1:3", "video_1.mp4"), "caption": "ספיידר-מן: רחוק מהבית\nתקציר"}
    assert relevant("spiderman", spider) and relevant("ספיידרמן", hebrew)
    assert not relevant("ספיידרמן", odyssey)


def test_short_hebrew_episode_marks_and_leading_quality():
    for name, season, episode in [("480p ספיידרמן ע5 פ7 מדובב", 5, 7), ("ספיידרמן ע'4 פ'13", 4, 13), ("ספיידרמן ע5פ10", 5, 10)]:
        parsed = parse_name(name)
        assert (parsed["title"], parsed["season"], parsed["episode"], parsed["kind"]) == ("ספיידרמן", season, episode, "series")
    assert parse_name("עוצמה 1080p")["kind"] == "movie"


def test_more_episode_forms():
    for name, season, episode in [("Show S01 EP02", 1, 2), ("שיש פרק 7 עונה 5", 5, 7), ("Show Season 2 Ep 3", 2, 3)]:
        parsed = parse_name(name)
        assert (parsed["season"], parsed["episode"]) == (season, episode), name
    parsed = parse_name("480p.mp4", "ספיידרמן ע2 פ3")
    assert (parsed["title"], parsed["season"], parsed["episode"]) == ("ספיידרמן", 2, 3)


def _video(name, i, duration=1300, chat="c"):
    return {**parse_name(name), "id": str(i), "file_name": name, "caption": "", "size": 1000 + i, "duration": duration,
            "quality": None, "chat": chat, "date": None, "has_thumb": False}


def test_series_and_movie_of_the_same_name_are_two_titles():
    videos = [_video(f"480p ספיידרמן ע5 פ{e} מדובב", e) for e in range(1, 4)]
    videos += [_video(f"ספיידרמן {y} מדובב", y, 7200) for y in (2002, 2004, 2007, 2017)]
    groups = {g["key"]: g for g in group_results(videos)}
    assert groups["ספיידרמן"]["kind"] == "series" and groups["ספיידרמן"]["count"] == 3
    assert groups["ספיידרמן~movie"]["kind"] == "movie"


def test_episodes_told_apart_by_the_only_changing_number():
    videos = [_video(f"הבורר 480p {e} מדובב", e) for e in (1, 2, 3, 10)]
    videos += [_video(f"Some.Show.{s}.{e:02d}.720p", 100 + e) for s, e in ((2, 1), (2, 2), (2, 3))]
    videos += [_video(f"Saw {n} 1080p", 200 + n, 5400) for n in (1, 2, 3)]  # Movies: too long to be episodes.
    groups = {g["title"]: g for g in group_results(videos)}
    assert groups["הבורר"]["kind"] == "series" and [e["episode"] for e in groups["הבורר"]["seasons"][0]["episodes"]] == [1, 2, 3, 10]
    assert groups["Some Show"]["seasons"][0]["season"] == 2 and groups["Some Show"]["count"] == 3
    assert all(g["kind"] == "movie" for t, g in groups.items() if t.startswith("Saw"))


def test_names_with_a_different_count_of_numbers_do_not_break_grouping():
    names = ["Show 1 2", "Show #1", "Show 12", "Show-3", "Show 4 5 6", "show.7"]
    groups = group_results([_video(n, i) for i, n in enumerate(names)])
    assert groups


def test_hashtags_do_not_make_a_post_relevant():
    from server.library import relevant
    odyssey = {"title": "The Odyssey", "file_name": "The Odyssey 2026 1080p.mp4", "caption": "#ספיידרמן #מארוול"}
    assert not relevant("ספיידרמן", odyssey)
    assert relevant("odyssey", odyssey)


def test_continue_watching_one_card_per_show_and_next_episode():
    from server.app import continue_watching
    def p(id, pos, key, next=None, t=0, hidden=False):
        return {"id": id, "position": pos, "duration": 100, "key": key, "next": next, "next_subtitle": "עונה 1 · פרק 3",
                "title": key, "subtitle": "", "updated": t, "hidden": hidden}
    newest_first = [p("e2", 99, "show", next="e3", t=3), p("e1", 50, "show", t=2), p("m", 30, "movie", t=1), p("done", 100, "film", t=0)]
    cards = continue_watching(newest_first)
    assert [(c["id"], c.get("up_next", False)) for c in cards] == [("e3", True), ("m", False)]
    assert continue_watching([p("e2", 40, "show", hidden=True), p("e1", 50, "show")]) == []


def test_emoji_around_the_name_are_dropped():
    assert parse_name("video_1.mp4", "🎬 עוטף עזה עונה 1 פרק 1 🔥")["title"] == "עוטף עזה"
    assert parse_name("⭐️ Dune 2021 1080p.mkv")["title"] == "Dune"


def test_more_words_about_the_copy_are_not_the_title():
    names = ["ספיידרמן 2002 מדובב לעברית", "הסרט ספיידרמן 2002", "ספיידרמן (2002) HD", "סרט: ספיידרמן 2002 מתורגם"]
    assert {parse_name(n)["key"] for n in names} == {"ספיידרמן"}
    assert parse_name("סדרת הבורר עונה 1 פרק 2")["title"] == "הבורר"


def test_titles_sharing_a_file_are_one():
    from server.library import merge_same_titles
    big = 1_500_000_000
    videos = [video("1:1", "Spider-Man.2002.1080p.mkv", size=big), video("2:7", "ספיידרמן מדובב.mp4", size=big),
              video("3:1", "Some.Other.Film.2002.mkv", size=big + 1)]
    groups = group_results([dict(v) for v in videos])
    assert len(groups) == 3
    merged = merge_same_titles(videos, groups)
    assert len(merged) == 2
    spider = next(g for g in merged if g["count"] == 1 and "Spider" in g["title"] or "ספיידרמן" in g["title"])
    assert len(spider["versions"]) == 1  # The same file twice is one version.


def test_one_episode_per_season_is_one_season():
    names = [f"Show S0{n}E01 720p" for n in range(1, 6)]
    group = group_results([video(str(i), n) for i, n in enumerate(names)])[0]
    assert [s["season"] for s in group["seasons"]] == [1] and [e["episode"] for e in group["seasons"][0]["episodes"]] == [1, 2, 3, 4, 5]
    together = [f"מופע {n} חלק {n}.mp4" for n in range(1, 5)]
    group = group_results([video(str(i), n) for i, n in enumerate(together)])[0]
    assert len(group["seasons"]) == 1 and group["count"] == 4
    real = [f"Show S0{s}E0{e}" for s in (1, 2) for e in (1, 2, 3)]
    assert len(group_results([video(str(i), n) for i, n in enumerate(real)])[0]["seasons"]) == 2


def test_only_the_best_and_a_lighter_copy_are_kept():
    from server.library import _versions

    def v(i, quality, size, duration=6000):
        return {"id": str(i), "quality": quality, "size": size, "duration": duration, "file_name": f"f{i}"}

    kept = _versions([v(1, "720p", 1_500_000_000), v(2, "1080p", 3_000_000_000), v(3, "1080p", 2_800_000_000),
                      v(4, "480p", 500_000_000), v(5, "360p", 300_000_000), v(6, "720p", 1_400_000_000)])
    assert [k["id"] for k in kept] == ["2", "1"] and kept[1]["lite"] and not kept[0].get("lite")
    # An extended cut (much longer) stays, with its own best copy.
    kept = _versions([v(1, "1080p", 3_000_000_000), v(2, "1080p", 3_900_000_000, duration=9000), v(3, "1080p", 2_900_000_000)])
    assert sorted(k["id"] for k in kept) == ["1", "2"]
    # Same quality, a much smaller file is the lighter copy; one only a little smaller is a duplicate.
    kept = _versions([v(1, None, 2_000_000_000), v(2, None, 1_900_000_000), v(3, None, 700_000_000)])
    assert [k["id"] for k in kept] == ["1", "3"]


def test_people_correct_the_library():
    from server.catalog import apart_key
    from server.library import merge_same_titles
    videos = [video("1:1", "Show.A.S01E01.mkv"), video("1:2", "Show.A.S01E02.mkv"), video("1:3", "Other.Name.S01E03.mkv")]
    groups = group_results([dict(v) for v in videos])
    assert len(groups) == 2
    # Nothing says they are one, until someone says so; the old key still names the result.
    merged = merge_same_titles([dict(v) for v in videos], groups, {"othername": "showa"})
    assert len(merged) == 1 and merged[0]["key"] == "showa" and merged[0]["aliases"] == ["othername"]
    # An episode marked as not part of the show is a title of its own, even with the same metadata.
    marked = [dict(v) for v in videos[:2]]
    marked[1]["key"] = apart_key("showa", "1:2")
    groups = group_results([dict(v) for v in marked])
    for g in groups:
        g["meta"] = {"id": "tmdb:tv:1", "name": "Show A"}
    assert len(merge_same_titles(marked, groups)) == 2


def test_titles_of_one_name_told_apart_by_year():
    shows = [video("1:1", "Spider-Man.1994.S01E01.avi"), video("1:2", "Spider-Man.1994.S01E02.avi"),
             video("1:3", "Spider-Man.2017.S01E01.mkv"), video("1:4", "Spider-Man.S01E03.mkv")]
    keys = sorted(g["key"] for g in group_results([dict(v) for v in shows]))
    assert keys == ["spiderman", "spiderman~1994", "spiderman~2017"]
    # Seasons that carry their own year are one show.
    seasons = [video("1:5", "Show.2019.S01E01.mkv"), video("1:6", "Show.2020.S02E01.mkv"), video("1:7", "Show.2022.S03E01.mkv")]
    assert len(group_results([dict(v) for v in seasons])) == 1
    movies = [video("1:8", "The.Lion.King.1994.mkv"), video("1:9", "The.Lion.King.2019.mkv"), video("1:10", "The.Lion.King.2019.720p.mkv")]
    groups = group_results([dict(v) for v in movies])
    assert sorted(g["key"] for g in groups) == ["lionking~1994", "lionking~2019"]


def test_marked_files_stay_one_title_when_names_change():
    from server.library import merge_same_titles
    videos = [video("1:1", "Iron.Man.2008.mkv"), video("1:2", "The.Avengers.2012.mkv"), video("1:3", "Thor.2011.mkv")]
    groups = group_results([dict(v) for v in videos])
    together = {"1:1": "j1", "1:2": "j1", "1:3": "j1"}
    merged = merge_same_titles([dict(v) for v in videos], groups, None, together)
    assert len(merged) == 1 and sorted(merged[0]["aliases"]) == ["avengers", "ironman"]  # People said they are one.


def test_episode_number_followed_by_underscore():
    from server.parse import parse_name
    p = parse_name("kitchen-nightmares-israel.S2E10_480P.mp4", "מהפכה במטבח עונה 2 פרק 7_480P")
    assert (p["title"], p["season"], p["episode"]) == ("מהפכה במטבח", 2, 10)
    p = parse_name("kitchen-nightmares-israel.S1E1_480P.mp4")
    assert (p["title"], p["season"], p["episode"]) == ("kitchen nightmares israel", 1, 1)
    assert parse_name("Show_S01E02_720p.mkv")["episode"] == 2


def test_names_with_numbers_and_years():
    from server.parse import parse_name
    want = {
        ("2012.2009.1080p.mkv", None): ("2012", 2009, None),
        ("1917.2019.720p.mkv", None): ("1917", 2019, None),
        ("Blade Runner 2049 (2017).mkv", None): ("Blade Runner 2049", 2017, None),
        ("2001 A Space Odyssey 1968.mkv", None): ("2001 A Space Odyssey", 1968, None),
        ("One.Piece.E1000.mkv", None): ("One Piece", None, 1000),
        ("Episode 5.mp4", "מאסטר שף עונה 9"): ("מאסטר שף", None, 5),
        ("Ep01.mp4", "בייבי שארק"): ("בייבי שארק", None, 1),
        ("9-1-1.S06E01.mkv", None): ("9-1-1", None, 1),
    }
    for (name, caption), (title, year, episode) in want.items():
        p = parse_name(name, caption)
        assert (p["title"], p["year"], p["episode"]) == (title, year, episode), name
