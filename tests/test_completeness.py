from server import news
from server.meta import season_counts


def test_episodes_per_season_up_to_the_last_one_aired():
    item = {"seasons": [{"season_number": 0, "episode_count": 5, "air_date": "2010-01-01"},
                        {"season_number": 1, "episode_count": 10, "air_date": "2011-04-17"},
                        {"season_number": 2, "episode_count": 10, "air_date": "2012-04-01"},
                        {"season_number": 3, "episode_count": 8, "air_date": "2099-01-01"}],
            "last_episode_to_air": {"season_number": 2, "episode_number": 6}}
    assert season_counts(item) == {"1": 10, "2": 6}


def test_a_better_copy_of_a_listed_movie_is_news_once():
    people = {"p1": {"mylist": [{"key": "dune"}]}}
    low = {"dune": {"kind": "movie", "title": "Dune", "meta": {"name": "חולית"}, "versions": [{"quality": "480p"}]}}
    assert news.better_versions(people, low) == []  # Just added: what it has now is not news.
    high = {"dune": {**low["dune"], "versions": [{"quality": "1080p"}, {"quality": "480p"}]}}
    found = news.better_versions(people, high)
    assert found == [("p1", {"key": "dune", "name": "חולית", "quality": "1080p"})]
    assert news.better_versions(people, high) == []
    # 720p after 480p is better, but not worth a notification.
    people2 = {"p2": {"mylist": [{"key": "dune"}]}}
    news.better_versions(people2, low)
    assert news.better_versions(people2, {"dune": {**low["dune"], "versions": [{"quality": "720p"}]}}) == []


def test_how_much_of_a_chat_is_read(tmp_path):
    from server.catalog import Catalog
    c = Catalog(tmp_path / "lib.db")
    c.chats["-1"] = {"name": "a", "newest": 1000, "oldest": 250, "complete": False}
    c.chats["-2"] = {"name": "b", "newest": 1000, "oldest": 0, "complete": True}
    assert c.read_share("-1") == 75 and c.read_share("-2") == 100 and c.read_share("-3") == 0
    c.add([{"id": "-1:5", "title": "x", "file_name": "x.mp4"}])
    c.remove("-1:5")
    assert "-1:5" not in c.videos
