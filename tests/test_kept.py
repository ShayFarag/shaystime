import json

from server.kept import read_dict, read_state


def test_damaged_files(tmp_path):
    f = tmp_path / "x.json"
    assert read_dict(f) == {}
    for text in ("", "{", "[]", "null", "3"):
        f.write_text(text)
        assert read_dict(f) == {}


def test_a_damaged_state_goes_back_to_the_last_copy(tmp_path):
    state, copies = tmp_path / "state.json", tmp_path / "backups"
    assert read_state(state) == {}
    copies.mkdir()
    (copies / "state-2026-12-22.json").write_text(json.dumps({"people": {"p1": {}}}))
    state.write_text('{"people": {"p1"')
    assert read_state(state) == {"people": {"p1": {}}}
    assert not state.exists() and [p.read_text() for p in tmp_path.glob("state-damaged-*")] == ['{"people": {"p1"']
