from server.transcode import needs_converting, playlist


def test_what_needs_converting():
    assert needs_converting("Spider-Man.1994.S01E01.HebDub.avi")
    assert needs_converting("show.MKV") and needs_converting("a.wmv") and needs_converting("b.ts")
    assert not needs_converting("movie.mp4") and not needs_converting("x.M4V") and not needs_converting("y.mov")
    assert needs_converting(None, "video/x-msvideo") and not needs_converting(None, "video/mp4")


def test_playlist_covers_the_whole_video():
    text = playlist(90.1, "?t=abc")
    lines = text.splitlines()
    assert lines[0] == "#EXTM3U" and lines[-1] == "#EXT-X-ENDLIST" and "#EXT-X-PLAYLIST-TYPE:VOD" in lines
    parts = [l for l in lines if l.startswith("seg")]
    assert parts[0] == "seg0.ts?t=abc" and parts[-1] == "seg15.ts?t=abc" and len(parts) == 16
    lengths = [float(l.split(":")[1].rstrip(",")) for l in lines if l.startswith("#EXTINF")]
    assert abs(sum(lengths) - 90.1) < 0.01
    assert len([l for l in playlist(60).splitlines() if l.startswith("seg")]) == 10
