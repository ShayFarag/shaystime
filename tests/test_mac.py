from server import mac


def test_a_long_log_keeps_its_end(tmp_path):
    log = tmp_path / "background.log"
    log.write_bytes(b"".join(b"line %d\n" % i for i in range(200_000)))
    freed = mac.trim_log(log, keep=10_000, over=50_000)
    text = log.read_bytes()
    assert freed > 0 and len(text) < 11_000
    assert text.endswith(b"line 199999\n") and text.startswith(b"[older lines removed")
    assert mac.trim_log(log, keep=10_000, over=50_000) == 0  # Short now: left alone.


def test_clearing_keeps_what_is_busy(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "x.ts").write_bytes(b"1" * 1000)
    (tmp_path / "b").mkdir()
    (tmp_path / "b" / "y.ts").write_bytes(b"1" * 500)
    assert mac.clear_folder(tmp_path, {tmp_path / "b"}) == 1000
    assert not (tmp_path / "a").exists() and (tmp_path / "b" / "y.ts").exists()
    assert mac.folder_size(tmp_path) == 500
    assert mac.disk(tmp_path)["free"] > 0
