"""Filling in shows by TMDB's count."""
import asyncio

from server.complete import Completer, bot_queries, count_missing, fitting, gaps, queries, same_show, search_names
from server.parse import parse_name


def show(have, counts, key="thrones", **meta):
    return {"key": key, "title": "Game of Thrones", "kind": "series",
            "meta": {"id": f"tmdb:tv:{key}", "name": "משחקי הכס", "original": "Game of Thrones", "year": 2011, "last_aired": "2019-05-19",
                     "season_counts": counts, **meta},
            "seasons": [{"season": s, "episodes": [{"episode": e, "versions": []} for e in eps]} for s, eps in have.items()]}


def video(name, id="-100:1", caption=""):
    return {"id": id, "file_name": name, "caption": caption, **parse_name(name, caption)}


def test_gaps():
    g = gaps(show({1: [1, 2, 3], 7: [1, 3]}, {"1": 3, "2": 2, "7": 3}))
    assert g["missing"] == {2: [1, 2], 7: [2]} and g["have"] == 5 and g["expected"] == 8 and count_missing(g) == 3
    assert gaps(show({1: [1]}, {})) is None


def test_gaps_one_long_run():
    g = gaps(show({1: [1, 2, 3, 4, 5, 7]}, {"1": 3, "2": 4}))
    assert g["run"] and g["missing"] == {1: [6]}
    # One season numbered in parts says nothing about that season.
    assert gaps(show({1: [1, 2], 2: [1, 40]}, {"1": 2, "2": 10}))["missing"] == {}


def test_queries():
    t = show({1: [1]}, {"1": 2, "2": 1})
    names = search_names(t)
    assert names[:2] == ["משחקי הכס", "Game of Thrones"]
    asked = queries(names, gaps(t))
    assert {"משחקי הכס עונה 2", "Game of Thrones S02", "Game of Thrones S01E02", "משחקי הכס עונה 1 פרק 2"} <= set(asked)
    assert "משחקי הכס עונה 2" in bot_queries(names, gaps(t))
    assert len(queries(names, gaps(show({}, {str(s): 20 for s in range(1, 30)})))) <= 36


def test_same_show():
    t = show({}, {"1": 1})
    names = search_names(t)
    assert same_show(video("Game.of.Thrones.S02E01.1080p.mkv"), names, t["meta"])
    assert same_show(video("Game.of.Thrones.2017.S07E01.mkv"), names, t["meta"])
    assert not same_show(video("Game.of.Thrones.1999.S02E01.mkv"), names, t["meta"])
    assert not same_show(video("Game.of.Thrones.Conquest.S02E01.mkv"), names, t["meta"])


def test_fitting_takes_only_what_is_missing():
    t = show({1: [1]}, {"1": 2, "2": 1})
    found = [video("Game.of.Thrones.S01E01.mkv", "a"), video("Game.of.Thrones.S01E02.mkv", "b"),
             video("Game.of.Thrones.S02E01.mkv", "c"), video("House.of.Cards.S02E01.mkv", "d")]
    got = fitting(found, t, search_names(t), gaps(t), taken={"c"})
    assert [v["id"] for v in got] == ["b"] and got[0]["show"] == {"key": "thrones", "title": "Game of Thrones", "season": 1, "episode": 2}


class App:
    def __init__(self, titles, chats=(), bot=()):
        self.titles, self.chats, self.bot = titles, list(chats), list(bot)
        self.asked, self.added, self.error = [], [], None

    def shows(self): return self.titles
    def show(self, key): return next((t for t in self.titles if t["key"] == key), None)
    def first(self): return ["b"]
    def ready(self): return True
    def busy(self): return False
    def wait_asked(self): return 0
    def taken(self): return {v["id"] for v in self.added}
    async def refresh(self, meta): return []

    async def search(self, asked, deep, chats, wait):
        if self.error:
            raise self.error
        self.asked += asked
        return self.chats

    async def bots(self, query):
        self.asked.append("bot:" + query)
        return self.bot

    async def add(self, videos, names=()):
        for v in videos:
            if v.get("show") and v["id"] not in self.taken():
                self.added.append(v)
                seasons = self.show(v["show"]["key"])["seasons"]
                s = next((s for s in seasons if s["season"] == v["show"]["season"]), None)
                if not s:
                    seasons.append(s := {"season": v["show"]["season"], "episodes": []})
                s["episodes"].append({"episode": v["show"]["episode"], "versions": []})


def run(tmp_path, app, monkeypatch, key="thrones", asked=True):
    async def quick(_): pass
    monkeypatch.setattr("server.complete.asyncio.sleep", quick)
    c = Completer(tmp_path / "complete.json", app)
    return c, asyncio.run(c.complete(key, asked))


def test_completes_from_chats_then_bots(tmp_path, monkeypatch):
    app = App([show({1: [1]}, {"1": 2, "2": 1})], [video("Game.of.Thrones.S01E02.mkv", "x")], [video("Game.of.Thrones.S02E01.mkv", "bot~y")])
    c, added = run(tmp_path, app, monkeypatch)
    assert added == 2 and {v["id"] for v in app.added} == {"x", "bot~y"}
    st = c.status(app.titles[0])
    assert st["missing"] == {} and not st["busy"] and st["last"]["added"] == 2
    assert Completer(tmp_path / "complete.json", app).data["shows"]["tmdb:tv:thrones"]["added"] == 2


def test_stops_asking_once_full(tmp_path, monkeypatch):
    app = App([show({1: [1]}, {"1": 2})], [video("Game.of.Thrones.S01E02.mkv", "x")])
    run(tmp_path, app, monkeypatch)
    assert not any(q.startswith("bot:") or "S01E02" in q for q in app.asked)


def test_flood_wait_is_kept(tmp_path, monkeypatch):
    app = App([show({1: [1]}, {"1": 2})])
    app.error = type("Flood", (Exception,), {"seconds": 500})()
    c, added = run(tmp_path, app, monkeypatch)
    assert added == 0 and c.blocked and c.last["thrones"]["problem"] and "tmdb:tv:thrones" not in c.data["shows"]


def test_same_name_twins_are_not_mixed(tmp_path, monkeypatch):
    app = App([show({1: [1]}, {"1": 2}, "a"), show({1: [1]}, {"1": 2}, "b", year=1994)], [video("Game.of.Thrones.S01E02.mkv", "x")], [video("Game.of.Thrones.S01E02.mkv", "bot~y")])
    _, added = run(tmp_path, app, monkeypatch, "a")
    assert added == 0


def test_turns(tmp_path):
    a, b, full = show({}, {"1": 2}, "a"), show({}, {"1": 2}, "b"), show({1: [1, 2]}, {"1": 2}, "c")
    c = Completer(tmp_path / "c.json", App([full, a, b]))
    now = 1e9
    assert c.next_show(now) == "b"  # Being watched: first.
    c.data["shows"]["tmdb:tv:b"] = {"at": now, "expected": 2, "tries": 0}
    assert c.next_show(now) == "a"
    c.data["shows"]["tmdb:tv:a"] = {"at": now, "expected": 2, "tries": 2}
    assert c.next_show(now) is None and c.next_show(now + 2 * 86400) == "b"
    a["meta"]["season_counts"]["2"] = 4  # A new season: at once.
    assert c.next_show(now) == "a"


def test_loop_takes_the_button_first(tmp_path, monkeypatch):
    app = App([show({1: [1]}, {"1": 2}, "a"), show({1: [1]}, {"1": 2}, "b", original="Other", name="אחר")])
    order = []
    async def go():
        c = Completer(tmp_path / "c.json", app)
        async def fake(key, asked=False):
            order.append((key, asked))
            c.data["shows"][f"tmdb:tv:{key}"] = {"at": 9e12, "expected": 9}
            if len(order) == 1:
                c.ask("a")
                assert c.status(app.titles[0])["busy"]
        c.complete = fake
        task = asyncio.create_task(c.keep_going(pause=5))
        await asyncio.sleep(0.2)
        task.cancel()
        assert not c.queue
    asyncio.run(go())
    assert order == [("b", False), ("a", True)]


def test_a_failing_show_does_not_hold_up_the_rest(tmp_path):
    app = App([show({1: [1]}, {"1": 2}, "a"), show({1: [1]}, {"1": 2}, "b")])
    c = Completer(tmp_path / "c.json", app)
    async def broken(meta): raise KeyError("boom")
    app.refresh = broken
    for expected in ("b", "a", None):
        key = c.next_show()
        assert key == expected
        if key:
            try:
                asyncio.run(c.complete(key))
            except KeyError:
                pass


def test_season_numbers_in_a_show_numbered_in_one_go():
    t = show({1: [1, 2, 3, 4, 6, 7, 8]}, {"1": 5, "2": 4})
    g = gaps(t)
    assert g["run"] and g["missing"] == {1: [5, 9]}
    found = [video("Game.of.Thrones.S02E05.mkv", "a"), video("Game.of.Thrones.S02E04.mkv", "b"), video("Game of Thrones פרק 5", "c"), video("Game.of.Thrones.S04E01.mkv", "d")]
    assert [(v["id"], v["show"]["episode"]) for v in fitting(found, t, search_names(t), g)] == [("b", 9), ("c", 5)]


def test_files_of_two_episodes():
    from server.library import group_results
    from server.parse import last_episode
    for name, last in {"Show.S01E01E02.mkv": 2, "Show.S01E01-E02.mkv": 2, "Show S01E01-02.mkv": 2, "פאודה עונה 1 פרקים 1-2": 2, "פאודה עונה 1 פרק 1+2": 2,
                       "Show.S01E01.1080p.mkv": None, "Show S01E01-1080p.mkv": None, "Show S01E05 - 720p": None, "פאודה עונה 1 פרק 5 - 720p": None,
                       "Show S01E02-01": None, "פאודה עונה 1 פרק 5": None}.items():
        assert last_episode(name) == last, name
    assert parse_name("Show.S01E01E02.mkv")["episode"] == 1 and parse_name("Show.S01E01E02.mkv")["title"] == "Show"
    assert parse_name("פאודה עונה 1 פרקים 1-2")["title"] == "פאודה"
    assert parse_name("פאודה כל הפרקים 720p")["episode"] is None
    base = {"size": 9e8, "duration": 5000, "quality": None, "chat": "c", "date": None, "has_thumb": False, "caption": ""}
    t = group_results([{**base, **video("Show.S01E01E02.mkv", "a")}, {**base, **video("Show.S01E03.mkv", "b"), "size": 8e8}])[0]
    assert t["seasons"][0]["episodes"][0]["last"] == 2
    assert gaps({**t, "meta": {"season_counts": {"1": 3}}})["missing"] == {}
