"""The Mac installs a new version by itself, when nobody is watching.

Every few minutes it asks GitHub. A new version is fetched and the server stops; launchd
(background.command) starts it again, which installs what the new version needs. start.command
watches the first minutes of a new version, and goes back to the one before if it does not come up."""
from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from pathlib import Path

QUIET = 10 * 60  # Seconds with nobody watching before a restart.
WATCHING = ("/stream/", "/hls/", "/play/")
TELLING = ("/api/progress", "/api/together/", "/api/together")


class Busy:
    """ASGI middleware: is something being watched now, and when was it last?"""

    open = 0
    last = 0.0

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "") if scope["type"] == "http" else ""
        if path.startswith(WATCHING):
            Busy.open += 1
            Busy.last = time.time()
            try:
                return await self.app(scope, receive, send)
            finally:
                Busy.open -= 1
                Busy.last = time.time()
        if scope.get("method") == "POST" and (path in TELLING or path.startswith("/api/together/")):
            Busy.last = time.time()
        await self.app(scope, receive, send)

    @classmethod
    def quiet(cls, seconds: int = QUIET) -> bool:
        return cls.open <= 0 and time.time() - cls.last > seconds


class Updater:
    def __init__(self, root: Path, data: Path, state, downloading=lambda: False, stop=None):
        self.root, self.state, self.downloading = root, state, downloading
        self.trial, self.bad = data / "update-trial", data / "update-bad"
        self.stop = stop or stop_server
        self.checked = 0.0
        self.waiting = self.error = ""

    def git(self, *args: str) -> str:
        answer = subprocess.run(["git", *args], cwd=self.root, capture_output=True, text=True, timeout=90,
                                env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
        if answer.returncode:
            raise OSError(f"git {args[0]}: {answer.stderr.strip()[:200]}")
        return answer.stdout.strip()

    @property
    def able(self) -> bool:
        """Only where something starts the server again: in the background, from a git clone."""
        return bool(os.environ.get("SHAYSTIME_BACKGROUND")) and (self.root / ".git").exists()

    @property
    def on(self) -> bool:
        return self.state.data.get("auto_update", True) is not False

    def refused(self) -> str:
        try:
            return self.bad.read_text("utf-8").strip()
        except OSError:
            return ""

    def look(self) -> str:
        """The new version waiting on GitHub, if there is one to install."""
        self.git("fetch", "-q")
        self.checked = time.time()
        here, there = self.git("rev-parse", "HEAD"), self.git("rev-parse", "@{u}")
        if here == there or there == self.refused():
            return ""
        if self.git("merge-base", here, there) != here:
            return ""  # This Mac has changes of its own: left alone.
        return there

    def install(self, new: str):
        here = self.git("rev-parse", "HEAD")
        self.git("merge", "--ff-only", "-q", new)
        # The version to go back to: one that is known to have come up.
        try:
            here = self.trial.read_text("utf-8").split()[0]
        except (OSError, IndexError):
            pass
        self.trial.write_text(f"{here} {new} 0\n", "utf-8")
        print(f"[update] {here[:7]} -> {new[:7]}, starting again")
        self.stop()

    def turn(self, now: bool = False) -> bool:
        """One look. Returns whether a new version is being installed. `now`: asked for by the
        owner, who does not wait for downloads, but still never stops someone who is watching."""
        if not self.able or not (self.on or now):
            return False
        try:
            self.waiting, self.error = self.look(), ""
            if not self.waiting or not (Busy.quiet(60) if now else Busy.quiet() and not self.downloading()):
                return False
            self.install(self.waiting)
            return True
        except (OSError, subprocess.SubprocessError) as error:
            self.error = str(error)[:200]
            print(f"[update] {error}")
            return False

    def status(self) -> dict:
        out = {"able": self.able, "on": self.on, "checked": self.checked or None, "waiting": bool(self.waiting),
               "error": bool(self.error), "refused": bool(self.refused()), "version": "", "at": None}
        try:
            out["version"], at = self.git("log", "-1", "--format=%h %ct").split()
            out["at"] = int(at)
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
        return out


def stop_server():
    # A phone that left a connection open must not hold the restart for ever.
    timer = threading.Timer(60, lambda: os._exit(0))
    timer.daemon = True
    timer.start()
    os.kill(os.getpid(), signal.SIGTERM)
