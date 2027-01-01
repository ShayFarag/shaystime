"""The Mac updates itself: real git folders, and the real start.command with stand-ins for the Mac's tools."""
import asyncio
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from server.updater import Busy, Updater

ROOT = Path(__file__).resolve().parent.parent


def git(where, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=where, check=True, capture_output=True, text=True).stdout.strip()


class State:
    def __init__(self):
        self.data = {}


@pytest.fixture
def mac(tmp_path, monkeypatch):
    """A repository with one version, and the Mac's clone of it."""
    monkeypatch.setenv("SHAYSTIME_BACKGROUND", "1")
    github, clone = tmp_path / "github", tmp_path / "mac"
    github.mkdir()
    git(github, "init", "-q", "-b", "main")
    shutil.copy(ROOT / "start.command", github)
    (github / ".gitignore").write_text("data/\n.env\n.venv/\n")
    (github / "requirements.txt").write_text("")
    (github / "version").write_text("good 1")
    git(github, "add", "-A")
    git(github, "commit", "-qm", "one")
    git(tmp_path, "clone", "-q", str(github), str(clone))
    (clone / "data").mkdir()
    return github, clone


def release(github, text):
    (github / "version").write_text(text)
    git(github, "commit", "-qam", text)
    return git(github, "rev-parse", "HEAD")


@pytest.fixture(autouse=True)
def nobody():
    Busy.open, Busy.last = 0, 0.0
    yield
    Busy.open, Busy.last = 0, 0.0


def updater(clone, **more):
    stops = []
    u = Updater(clone, clone / "data", State(), stop=lambda: stops.append(1), **more)
    return u, stops


def test_installs_when_nobody_watches(mac):
    github, clone = mac
    first = git(clone, "rev-parse", "HEAD")
    u, stops = updater(clone)
    assert not u.turn() and not stops  # Nothing new.
    new = release(github, "good 2")
    Busy.open = 1
    assert not u.turn() and not stops and u.status()["waiting"]
    Busy.open, Busy.last = 0, time.time() - 60
    assert not u.turn()  # Just stopped watching: maybe only between episodes.
    Busy.last = time.time() - 700
    assert u.turn() and stops == [1]
    assert git(clone, "rev-parse", "HEAD") == new and (clone / "data/update-trial").read_text().split() == [first, new, "0"]


def test_waits_for_a_download_and_listens_to_the_owner(mac):
    github, clone = mac
    release(github, "good 2")
    u, stops = updater(clone, downloading=lambda: True)
    assert not u.turn()
    u, stops = updater(clone, downloading=lambda: True)
    u.state.data["auto_update"] = False
    assert not u.turn() and not u.checked
    Busy.open = 1
    assert not u.turn(now=True) and u.waiting and not stops  # Someone is watching.
    Busy.open = 0
    assert u.turn(now=True) and stops


def test_leaves_alone_what_it_must(mac, monkeypatch):
    github, clone = mac
    u, stops = updater(clone)
    bad = release(github, "bad")
    (clone / "data/update-bad").write_text(bad + "\n")
    assert not u.turn()
    release(github, "good 3")
    (clone / "version").write_text("changed here")  # Would be overwritten: git refuses, nothing stops.
    assert not u.turn() and u.error and not stops
    git(clone, "commit", "-qam", "mine")
    assert not u.turn() and not stops
    shutil.rmtree(github)
    assert not u.turn() and u.error  # No internet.
    monkeypatch.delenv("SHAYSTIME_BACKGROUND")
    assert not u.turn(now=True) and not u.status()["able"]


def test_what_counts_as_watching():
    seen = []

    async def app(scope, receive, send):
        seen.append(Busy.open)

    def ask(path, method="GET"):
        asyncio.run(Busy(app)({"type": "http", "path": path, "method": method}, None, None))

    ask("/api/home"), ask("/api/progress/5"), ask("/api/together-invites")
    assert Busy.quiet() and seen == [0, 0, 0]
    ask("/stream/1:2")
    assert seen[-1] == 1 and Busy.open == 0 and not Busy.quiet()
    Busy.last = 0.0
    ask("/api/progress", "POST")
    assert not Busy.quiet()


def start(clone, tmp_path, port, updated=""):
    """One start of the Mac's service, as launchd does it. The stand-in server comes up only in a good version."""
    tools = tmp_path / "tools"
    if not tools.exists():
        tools.mkdir()
        for name, body in {"xcode-select": "exit 0", "ipconfig": "exit 1", "open": "exit 0", "launchctl": f'echo "$@" >> {tmp_path}/launchctl', "sleep": 'exec /bin/sleep 0.1',
                           "caffeinate": 'shift; exec "$@"'}.items():
            (tools / name).write_text(f"#!/bin/bash\n{body}\n")
        venv = clone / ".venv/bin"
        venv.mkdir(parents=True)
        (venv / "pip").write_text("#!/bin/bash\nexit 0\n")
        (venv / "uvicorn").write_text('#!/bin/bash\necho "$(cat version)" >> data/ran\ncase "$(cat version)" in bad*) exit 1;; hang*) exec /bin/sleep 3;; esac\n'
                                      f'exec timeout 3 python3 -m http.server {port} --bind 127.0.0.1\n')
        for f in [*tools.iterdir(), *venv.iterdir()]:
            f.chmod(0o755)
    (clone / ".env").write_text(f"PORT={port}\n")
    env = {**os.environ, "PATH": f"{tools}:{os.environ['PATH']}", "SHAYSTIME_BACKGROUND": "1", "SHAYSTIME_TRIAL": "15", "no_proxy": "*"}
    env.pop("SHAYSTIME_UPDATED", None)
    subprocess.run(["bash", "start.command"], cwd=clone, env=env, capture_output=True, text=True, timeout=40)
    return (clone / "data/ran").read_text().split("\n")[:-1]


@pytest.mark.skipif(not shutil.which("timeout") or not shutil.which("curl"), reason="needs timeout and curl")
def test_a_good_version_stays(mac, tmp_path):
    github, clone = mac
    release(github, "good 2")
    assert start(clone, tmp_path, 18471) == ["good 2"]
    assert not (clone / "data/update-trial").exists() and not (clone / "data/update-bad").exists()


@pytest.mark.skipif(not shutil.which("timeout") or not shutil.which("curl"), reason="needs timeout and curl")
def test_a_version_that_does_not_start_is_taken_back(mac, tmp_path):
    github, clone = mac
    bad = release(github, "bad 2")
    for _ in range(3):
        ran = start(clone, tmp_path, 18472)
    assert ran == ["bad 2"] * 3
    assert start(clone, tmp_path, 18472)[-1] == "good 1"
    assert (clone / "data/update-bad").read_text().strip() == bad
    assert start(clone, tmp_path, 18472)[-1] == "good 1"  # Not fetched again.
    u, stops = updater(clone)
    assert not u.turn() and not stops
    release(github, "good 3")
    assert u.turn() and stops
    assert start(clone, tmp_path, 18472)[-1] == "good 3"
    assert not (clone / "data/update-trial").exists() and not (clone / "data/update-bad").exists()


@pytest.mark.skipif(not shutil.which("timeout") or not shutil.which("curl"), reason="needs timeout and curl")
def test_a_version_that_hangs_is_started_again(mac, tmp_path):
    github, clone = mac
    release(github, "hang 2")
    start(clone, tmp_path, 18473)
    time.sleep(1)
    assert "kickstart -k" in (tmp_path / "launchctl").read_text() and (clone / "data/update-trial").read_text().split()[2] == "1"
