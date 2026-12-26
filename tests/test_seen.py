from server import seen


def movie(*ids, **meta):
    return {"kind": "movie", "versions": [{"id": i} for i in ids], "meta": meta}


def show(counts=None, **seasons):
    return {"kind": "series", "meta": {"season_counts": counts or {}}, "seasons": [
        {"season": int(s[1:]), "episodes": [{"episode": n, "versions": [{"id": f"{s}e{n}"}]} for n in eps]} for s, eps in seasons.items()]}


def test_a_movie_left_at_the_credits_was_seen_in_any_copy():
    me = {"progress": {"b": {"position": 92, "duration": 100, "updated": 5}, "c": {"position": 50, "duration": 100, "updated": 6}}}
    assert seen.watched_at(movie("a", "b"), None, seen.times(me)) == 5
    assert not seen.watched_at(movie("c"), None, seen.times(me))
    assert not seen.watched_at(None, None, seen.times(me))


def test_a_season_is_seen_when_all_of_it_was():
    when = {"s1e1": 1, "s1e2": 3}
    assert seen.watched_at(show(s1=[1, 2]), 1, when) == 3
    assert not seen.watched_at(show({"1": 6}, s1=[1, 2]), 1, when)  # Four more exist that are not here.
    assert not seen.watched_at(show(s1=[1, 2, 3]), 1, when)
    assert not seen.watched_at(show(s1=[1, 2]), 2, when)


def test_seen_once_stays_seen():
    me = {"progress": {}}
    seen.remember(me, "a", 95, 100)
    seen.remember(me, "a", 3, 100)  # Started again.
    assert seen.times(me)["a"]
    seen.forget(me, "a")
    assert not seen.times(me)


def test_a_mark_wins_until_it_is_watched_again():
    me = {}
    ident = seen.item_id("movie", "Iron Man", 2008)
    assert ident == seen.item_id("movie", "iron man", 2008, None)
    seen.mark(me, ident, True)
    assert seen.is_seen(me, ident, 0)
    seen.mark(me, ident, False)
    at = me["seen_marks"][ident]["at"]
    assert not seen.is_seen(me, ident, at - 10)
    assert seen.is_seen(me, ident, at + 10)
