from server.spelling import closest

NAMES = ["Spider-Man: No Way Home", "בית הדרקון", "Breaking Bad", "מאסטר שף", "Naruto"]


def test_close_names_are_suggested():
    assert closest("spidermen", NAMES) == "Spider-Man: No Way Home"
    assert closest("breakin bad", NAMES) == "Breaking Bad"
    assert closest("מסטר שף", NAMES) == "מאסטר שף"
    assert closest("בית הדרקן", NAMES) == "בית הדרקון"


def test_nothing_when_right_or_far():
    assert closest("naruto", NAMES) is None  # Spelled right.
    assert closest("spider man", NAMES) is None
    assert closest("xyzzy", NAMES) is None
    assert closest("ab", NAMES) is None
