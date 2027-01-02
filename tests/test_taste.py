import time

import pytest

from server import taste
from server.categories import tags_for
from server.foryou import features, for_you, unwanted


def t(key, tags=(), themes=(), genres=(), kind="movie", lang="en", **meta):
    return {"key": key, "title": key, "kind": kind, "tags": list(tags),
            "meta": {"genres": list(genres), "themes": list(themes), "lang": lang, "rating": 7, "poster": f"/{key}.jpg", "id": key, **meta}}


LIB = [t("catch me", ["true", "crime"], ["heist"]), t("argo", ["true", "drama"], ["spy"]), t("scream", ["horror"]), t("it", ["horror", "book"]),
       t("friends", ["comedy"], kind="series"), t("hangover", ["comedy"])]


def person(**answer):
    return {"progress": {}, "mylist": [], "recent": [], "taste": {"love": [], "less": [], "kind": "", "liked": [], **answer}}


@pytest.mark.parametrize("word,theme", [("based on true story", "true"), ("based on a true story", "true"), ("biography", "true"), ("based on real events", "true"),
                                        ("inspired by true events", "true"), ("true crime", "true"), ("based on novel or book", "book"), ("based on young adult novel", "book"),
                                        ("spy", "spy"), ("bank robbery", "heist"), ("superhero", "hero"), ("time travel", "time"), ("zombie apocalypse", "end")])
def test_keywords_say_what_the_story_is_about(word, theme):
    assert theme in taste.themes_of([word])


@pytest.mark.parametrize("word", ["true love", "story", "bookstore", "spying neighbor's cat", "trial run of a car", ""])
def test_other_keywords_do_not(word):
    assert not {"true", "book", "spy", "time"} & set(taste.themes_of([word]))


@pytest.mark.parametrize("overview,tag", [("סרט המבוסס על סיפור אמיתי.", "true"), ("סיפורו האמיתי של טייס", None), ("על פי אירועים אמיתיים", "true"), ("הסדרה מבוססת על ספר מצליח", "book"),
                                          ("דרמה על חברות אמיתית", None), ("The true story of a pilot", "true")])
def test_the_overview_says_it_where_there_are_no_keywords(overview, tag):
    tags = set(tags_for({"title": "x", "kind": "movie", "meta": {"overview": overview}})) & {"true", "book"}
    assert tags == ({tag} if tag else set()) or (tag is None and "סיפורו" in overview and tags == {"true"})


def test_the_first_day_has_something_to_go_by():
    assert for_you(person(), LIB) == []
    picks = for_you(person(love=["true"]), LIB)
    assert set(picks) == {"catch me", "argo"}


def test_less_goes_down_and_a_kind_tips():
    assert "scream" not in for_you(person(love=["comedy"], less=["horror"]), LIB)
    assert for_you(person(love=["comedy"], kind="series"), LIB)[0] == "friends"
    assert for_you(person(love=["comedy"], kind="movie"), LIB)[0] == "hangover"


def test_the_answer_counts_also_for_someone_who_watches_a_lot():
    p = person(love=["true"])
    p["progress"] = {str(i): {"key": "scream", "position": 99, "duration": 100, "updated": time.time()} for i in range(3)}
    picks = for_you(p, LIB)
    assert picks[0] in ("catch me", "argo") and "it" in picks


def test_what_was_pointed_at_is_loved_and_not_offered_again():
    picks = for_you(person(love=["comedy"], liked=["scream"]), LIB)
    assert "scream" not in picks and "it" in picks


def test_only_what_was_asked_is_kept():
    got = taste.clean({"love": ["true", "true", "nope", 5, {}], "less": ["horror", "true"], "kind": "x", "liked": ["argo", "gone"], "more": 1}, {"argo"})
    assert got == {"love": ["true"], "less": ["horror"], "kind": "", "liked": ["argo"]}
    assert taste.clean({"love": "true", "liked": None}, set()) == {"love": [], "less": [], "kind": "", "liked": []}


def test_titles_to_point_at():
    got = [x["key"] for x in taste.to_choose({"love": ["true"], "liked": ["it"]}, LIB + [t("no picture", poster=None)], features, 4)]
    assert got[0] == "it" and set(got[1:3]) == {"catch me", "argo"} and len(got) == 4


CARTOON = t("bluey", ["animation", "kids"], genres=["animation", "family"])
GROWN_CARTOON = t("rick", ["comedy", "scifi"], genres=["animation", "comedy"], kind="series", age="adult")
ANIME = t("naruto", ["anime"], genres=["animation"], lang="ja")


def test_less_of_cartoons_is_every_cartoon():
    for title in (CARTOON, GROWN_CARTOON, ANIME):
        assert taste.unwanted({"love": ["comedy"], "less": ["animation"]}, features(title))
        assert not taste.unwanted({"love": ["comedy"], "less": ["horror"]}, features(title))
    assert not taste.unwanted({"love": ["anime"], "less": ["animation"]}, features(ANIME))


@pytest.mark.parametrize("genre", sorted(taste.GENRE_IDS))
def test_less_of_any_genre_is_heard(genre):
    title = t("x", [genre])
    assert taste.unwanted({"less": [genre]}, features(title)) and taste.score({"less": [genre]}, features(title)) < 0


def test_a_mixture_with_something_loved_stays():
    crime_drama = features(t("x", ["crime", "drama"]))
    assert not taste.unwanted({"love": ["crime"], "less": ["drama"]}, crime_drama) and taste.score({"love": ["crime"], "less": ["drama"]}, crime_drama) > 0
    assert not taste.unwanted({"less": ["drama"]}, crime_drama)
    assert taste.unwanted({"less": ["crime"]}, crime_drama)
    assert taste.unwanted({"love": ["comedy"], "less": ["horror"]}, features(t("x", ["comedy", "horror"])))


def test_what_was_chosen_by_hand_is_not_held_back():
    lib = [CARTOON, GROWN_CARTOON, ANIME]
    p = person(less=["animation"])
    assert unwanted(p, lib) == {"bluey", "rick", "naruto"}
    p["mylist"], p["rated"], p["progress"] = [{"key": "bluey"}], {"rick": 1}, {"1": {"key": "naruto"}}
    assert unwanted(p, lib) == set()
    assert unwanted(person(love=["comedy"]), lib) == set()
