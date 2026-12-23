"""Plays files the iPhone cannot (AVI, MKV, WMV...) by converting them on the Mac as they play.

The phone gets an HLS playlist, the format Safari plays by itself: the whole video cut into
6-second parts. Each part is made by ffmpeg when it is needed, so playing starts within seconds
and jumping anywhere works: a jump far ahead restarts ffmpeg from that part. Parts already made
are kept for a while, so going back plays at once.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import signal
import time
from pathlib import Path

SEG = 6  # Seconds in each part.
PLAYABLE = {".mp4", ".m4v", ".mov"}  # What Safari plays as is (with ordinary video inside).
KEEP_SECONDS = 30 * 60  # Parts of a video nobody played for this long are deleted.
STOP_SECONDS = 90  # ffmpeg stops when no part of its video was asked for in this long.
AHEAD = 5  # A part at most this many ahead of what ffmpeg made is waited for, not restarted.


def needs_converting(name: str | None, mime: str | None = None) -> bool:
    ext = Path(name or "").suffix.lower()
    if ext:
        return ext not in PLAYABLE
    return (mime or "video/mp4") not in ("video/mp4", "video/quicktime")


def find_ffmpeg() -> str | None:
    """ffmpeg from Homebrew if installed, else the copy that comes with the imageio-ffmpeg package."""
    found = shutil.which("ffmpeg") or next(
        (p for p in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg") if os.path.exists(p)), None)
    if found:
        return found
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


DURATION = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")


def playlist(duration: float, query: str = "") -> str:
    """A playlist of the whole video, so the phone knows its length and can jump anywhere."""
    count = max(1, int((duration + SEG - 0.001) // SEG))
    lines = ["#EXTM3U", "#EXT-X-VERSION:3", f"#EXT-X-TARGETDURATION:{SEG}", "#EXT-X-MEDIA-SEQUENCE:0",
             "#EXT-X-PLAYLIST-TYPE:VOD"]
    for n in range(count):
        length = min(SEG, duration - n * SEG) if n == count - 1 else SEG
        lines += [f"#EXTINF:{max(length, 0.1):.3f},", f"seg{n}.ts{query}"]
    lines.append("#EXT-X-ENDLIST")
    return "\n".join(lines) + "\n"


class Job:
    def __init__(self, proc, start: int):
        self.proc = proc
        self.start = start
        self.used = time.time()


class Transcoder:
    def __init__(self, work: Path, ffmpeg: str | None = None):
        self.work = work
        self.ffmpeg = ffmpeg if ffmpeg is not None else find_ffmpeg()
        self.jobs: dict[str, Job] = {}
        self.durations: dict[str, float] = {}
        self.encoder: str | None = None
        self.locks: dict[str, asyncio.Lock] = {}
        self.cleaner: asyncio.Task | None = None

    @property
    def available(self) -> bool:
        return bool(self.ffmpeg)

    def folder(self, vid: str) -> Path:
        return self.work / hashlib.sha1(vid.encode()).hexdigest()[:16]

    async def _run(self, *args, timeout: float = 60) -> str:
        proc = await asyncio.create_subprocess_exec(self.ffmpeg, *args, stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.STDOUT)
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), timeout)
        except asyncio.TimeoutError:
            proc.kill()
            raise
        return out.decode("utf-8", "replace")

    async def _encoder(self) -> list[str]:
        """The Mac's own video chip when ffmpeg can use it (fast and cool), else x264."""
        if self.encoder is None:
            try:
                listed = await self._run("-hide_banner", "-encoders", timeout=20)
            except (OSError, asyncio.TimeoutError):
                listed = ""
            self.encoder = "h264_videotoolbox" if "h264_videotoolbox" in listed else "libx264"
        if self.encoder == "h264_videotoolbox":
            return ["-c:v", "h264_videotoolbox", "-b:v", "5M", "-maxrate", "8M", "-allow_sw", "1"]
        return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-maxrate", "8M", "-bufsize", "16M"]

    async def duration(self, vid: str, source: str) -> float | None:
        """How long the video is, read from the file's header by ffmpeg."""
        if vid in self.durations:
            return self.durations[vid]
        saved = self.folder(vid) / "duration.json"
        if saved.exists():
            try:
                self.durations[vid] = float(json.loads(saved.read_text())["duration"])
                return self.durations[vid]
            except (ValueError, KeyError, OSError):
                pass
        try:
            out = await self._run("-hide_banner", "-i", source, timeout=60)
        except (OSError, asyncio.TimeoutError):
            return None
        match = DURATION.search(out)
        if not match:
            return None
        h, m, s = match.groups()
        seconds = int(h) * 3600 + int(m) * 60 + float(s)
        if seconds <= 0:
            return None
        self.durations[vid] = seconds
        saved.parent.mkdir(parents=True, exist_ok=True)
        saved.write_text(json.dumps({"duration": seconds}))
        return seconds

    def _made(self, vid: str, start: int) -> int:
        """The last part made in a row from start, or start - 1."""
        n = start
        folder = self.folder(vid)
        while (folder / f"seg{n}.ts").exists():
            n += 1
        return n - 1

    async def _start(self, vid: str, source: str, n: int):
        self._stop(vid)
        folder = self.folder(vid)
        folder.mkdir(parents=True, exist_ok=True)
        args = ["-hide_banner", "-loglevel", "error", "-nostdin"]
        if n:
            args += ["-ss", str(n * SEG)]
        args += ["-i", source, "-map", "0:v:0", "-map", "0:a:0?", "-sn", "-dn",
                 "-vf", "scale='min(1920,iw)':-2,format=yuv420p", *(await self._encoder()),
                 "-force_key_frames", f"expr:gte(t,n_forced*{SEG})",
                 "-c:a", "aac", "-ac", "2", "-b:a", "160k",
                 "-f", "hls", "-hls_time", str(SEG), "-hls_list_size", "0", "-hls_flags", "temp_file",
                 "-hls_segment_type", "mpegts", "-start_number", str(n), "-output_ts_offset", str(n * SEG),
                 "-hls_segment_filename", str(folder / "seg%d.ts"), str(folder / "made.m3u8")]
        proc = await asyncio.create_subprocess_exec(self.ffmpeg, *args, stdin=asyncio.subprocess.DEVNULL,
                                                    stdout=asyncio.subprocess.DEVNULL,
                                                    stderr=asyncio.subprocess.DEVNULL, start_new_session=True)
        self.jobs[vid] = Job(proc, n)

    def _stop(self, vid: str):
        job = self.jobs.pop(vid, None)
        if job and job.proc.returncode is None:
            try:
                os.killpg(job.proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError, AttributeError):
                try:
                    job.proc.kill()
                except ProcessLookupError:
                    pass

    async def segment(self, vid: str, source: str, n: int) -> Path | None:
        """Part n of the video, made now if it is not made yet."""
        path = self.folder(vid) / f"seg{n}.ts"
        job = self.jobs.get(vid)
        if job:
            job.used = time.time()
        if path.exists():
            return path
        lock = self.locks.setdefault(vid, asyncio.Lock())
        async with lock:
            job = self.jobs.get(vid)
            running = job is not None and job.proc.returncode is None
            if not path.exists() and not (running and job.start <= n <= self._made(vid, job.start) + AHEAD):
                await self._start(vid, source, n)
        self._ensure_cleaner()
        deadline = time.time() + 45
        while time.time() < deadline:
            if path.exists():
                if vid in self.jobs:
                    self.jobs[vid].used = time.time()
                return path
            job = self.jobs.get(vid)
            if job is None or (job.proc.returncode is not None and not path.exists()):
                return None
            await asyncio.sleep(0.15)
        return None

    async def frame(self, source: str, at: float, out: Path) -> Path | None:
        """One small picture of the video at `at` seconds, for the preview over the seek bar."""
        if out.exists():
            return out
        if not hasattr(self, "frame_gate"):
            self.frame_gate = asyncio.Semaphore(2)
        async with self.frame_gate:
            if out.exists():
                return out
            out.parent.mkdir(parents=True, exist_ok=True)
            temp = out.with_suffix(".part.jpg")
            try:
                await self._run("-hide_banner", "-loglevel", "error", "-ss", f"{max(0.0, at):.1f}", "-i", source,
                                "-frames:v", "1", "-vf", "scale=320:-2", "-q:v", "6", "-y", str(temp), timeout=15)
            except (OSError, asyncio.TimeoutError):
                temp.unlink(missing_ok=True)
                return None
            if not temp.exists() or temp.stat().st_size == 0:
                temp.unlink(missing_ok=True)
                return None
            temp.replace(out)
            return out

    def _ensure_cleaner(self):
        if self.cleaner is None or self.cleaner.done():
            self.cleaner = asyncio.create_task(self._clean())

    async def _clean(self):
        while self.jobs or (self.work.exists() and any(self.work.iterdir())):
            await asyncio.sleep(30)
            now = time.time()
            for vid, job in list(self.jobs.items()):
                if now - job.used > STOP_SECONDS:
                    self._stop(vid)
            if self.work.exists():
                busy = {self.folder(v) for v in self.jobs}
                for folder in self.work.iterdir():
                    try:
                        if folder not in busy and now - folder.stat().st_mtime > KEEP_SECONDS:
                            shutil.rmtree(folder, ignore_errors=True)
                    except OSError:
                        pass

    def stop_all(self):
        for vid in list(self.jobs):
            self._stop(vid)
