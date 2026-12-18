import asyncio

from server.wanted import CHECK_EVERY, GIVE_UP_AFTER, Wanted


class State:
    def __init__(self):
        self.data = {"people": {"p1": {}, "p2": {}}}
        self.saved = 0

    def save(self):
        self.saved += 1


def setup(results=None, fail=False):
    state, asked, told = State(), [], []

    async def look(q):
        asked.append(q)
        if fail:
            raise ConnectionError("offline")
        return (results or {}).get(q.lower(), [])

    async def notify(pid, item):
        told.append((pid, item["q"], item["found"]["name"]))

    w = Wanted(state, look, notify, lambda person, titles: [t for t in titles if not person.get("kids") or t.get("kids")], pause=0)
    return w, state, asked, told


def run(c):
    return asyncio.run(c)


def test_add_is_once_per_search_and_kept_per_profile():
    w, state, *_ = setup()
    p1 = state.data["people"]["p1"]
    w.add(p1, "  Dune   Part Three ")
    w.add(p1, "dune part three")
    assert [i["q"] for i in p1["wanted"]] == ["Dune Part Three"]
    assert "wanted" not in state.data["people"]["p2"]
    assert w.add(p1, "   ") is None


def test_nothing_is_searched_before_it_is_due_then_found_tells_the_profile():
    w, state, asked, told = setup({"dune": [{"title": "Dune", "meta": {"name": "חולית", "poster": "/p.jpg"}}]})
    p1 = state.data["people"]["p1"]
    item = w.add(p1, "Dune")
    assert run(w.check(now=item["at"] + 60)) == 0 and asked == []
    assert run(w.check(now=item["at"] + CHECK_EVERY + 1)) == 1
    assert told == [("p1", "Dune", "חולית")] and p1["wanted"][0]["found"]["poster"] == "/p.jpg"
    run(w.check(now=item["at"] + 3 * CHECK_EVERY))  # Found once: never told again.
    assert len(told) == 1 and asked == ["Dune"]


def test_one_search_for_two_profiles_and_what_a_profile_may_not_see():
    w, state, asked, told = setup({"saw": [{"title": "Saw", "meta": {}}]})
    p1, p2 = state.data["people"]["p1"], state.data["people"]["p2"]
    p2["kids"] = True
    w.add(p1, "Saw")
    w.add(p2, "saw")
    run(w.check(force=True))
    assert asked == ["Saw"] and told == [("p1", "Saw", "Saw")]
    assert not p2["wanted"][0].get("found")


def test_offline_tries_again_later_and_old_wishes_are_dropped():
    w, state, asked, told = setup(fail=True)
    p1 = state.data["people"]["p1"]
    item = w.add(p1, "x")
    run(w.check(force=True))
    assert not item.get("found") and item["checked"] == item["at"]
    run(w.check(now=item["at"] + GIVE_UP_AFTER + 1, force=True))
    assert p1["wanted"] == []


def test_opening_the_search_clears_the_note_and_remove_works():
    w, state, asked, told = setup({"a": [{"title": "A"}]})
    p1 = state.data["people"]["p1"]
    w.add(p1, "A")
    w.add(p1, "B")
    w.opened(p1, "B")  # Not arrived yet: stays.
    run(w.check(force=True))
    w.opened(p1, "a")
    assert [i["q"] for i in p1["wanted"]] == ["B"]
    assert w.remove(p1, "b") and p1["wanted"] == []
    assert Wanted.public(p1) == []


def test_asking_again_after_it_arrived_waits_anew():
    w, state, asked, told = setup({"a": [{"title": "A"}]})
    p1 = state.data["people"]["p1"]
    w.add(p1, "A")
    run(w.check(force=True))
    w.add(p1, "A")
    assert not p1["wanted"][0].get("found")
