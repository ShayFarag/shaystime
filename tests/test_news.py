import time
from datetime import datetime, timedelta, timezone

from server import news

NOW = time.time()


def iso(days_ago):
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat()


def show(key, eps, name=None):
    seasons = {}
    for s, e, days in eps:
        seasons.setdefault(s, []).append({"episode": e, "versions": [{"id": f"x:{s}{e}", "date": iso(days)}]})
    return {"key": key, "title": key, "kind": "series", "meta": {"name": name} if name else None,
            "seasons": [{"season": s, "episodes": v} for s, v in seasons.items()]}


def people(*keys):
    return {"p1": {"mylist": [{"key": k} for k in keys], "progress": {}}}


def test_adding_to_the_list_is_not_news():
    p = people("chef")
    assert news.check(p, {"chef": show("chef", [(1, 1, 0), (1, 2, 0)])}) == []


def test_a_new_recent_episode_is_news_once():
    p = people("chef")
    news.check(p, {"chef": show("chef", [(1, 1, 30)])})
    found = news.check(p, {"chef": show("chef", [(1, 1, 30), (1, 2, 0)], name="מהפכה במטבח")})
    assert [(pid, i["season"], i["episode"], i["name"]) for pid, i in found] == [("p1", 1, 2, "מהפכה במטבח")]
    assert news.check(p, {"chef": show("chef", [(1, 1, 30), (1, 2, 0)])}) == []
    assert len(p["p1"]["news"]) == 1


def test_old_episodes_read_late_are_not_news():
    p = people("chef")
    news.check(p, {"chef": show("chef", [(3, 1, 1)])})
    older = [(s, e, 400) for s in (1, 2) for e in range(1, 11)]
    assert news.check(p, {"chef": show("chef", older + [(3, 1, 1)])}) == []


def test_only_shows_on_the_list_and_only_series():
    p = people("chef", "movie")
    lib = {"chef": show("chef", [(1, 1, 9)]), "other": show("other", [(1, 1, 9)]),
           "movie": {"key": "movie", "title": "m", "kind": "movie", "versions": []}}
    news.check(p, lib)
    lib["other"] = show("other", [(1, 1, 9), (1, 2, 0)])
    assert news.check(p, lib) == []


def test_unseen_hides_watched_and_keeps_one_per_show():
    p = people("chef")
    news.check(p, {"chef": show("chef", [(1, 1, 30)])})
    lib = {"chef": show("chef", [(1, 1, 30), (1, 2, 0), (1, 3, 0)])}
    news.check(p, lib)
    shown = news.unseen(p["p1"], lib)
    assert len(shown) == 1 and shown[0]["key"] == "chef"
    p["p1"]["progress"] = {"x:13": {"key": "chef", "subtitle": "עונה 1 · פרק 3"}, "x:12": {"key": "chef", "subtitle": "עונה 1 · פרק 2"}}
    assert news.unseen(p["p1"], lib) == []


def test_removed_from_the_list_forgets_it():
    p = people("chef")
    news.check(p, {"chef": show("chef", [(1, 1, 0)])})
    p["p1"]["mylist"] = []
    news.check(p, {"chef": show("chef", [(1, 1, 0)])})
    assert "chef" not in p["p1"]["episodes_known"]


def test_ok_puts_the_note_away_until_a_newer_episode():
    from server.news import unseen
    by_key = {"show": {"key": "show"}}
    person = {"progress": {}, "news": [{"key": "show", "season": 1, "episode": 2, "at": 2, "dismissed": True},
                                       {"key": "show", "season": 1, "episode": 1, "at": 1}]}
    assert unseen(person, by_key) == []
    person["news"].append({"key": "show", "season": 1, "episode": 3, "at": 3})
    assert [n["episode"] for n in unseen(person, by_key)] == [3]
