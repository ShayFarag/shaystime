"""The whole library as a folder Jellyfin reads, so the Jellyfin apps (Swiftfin on Apple TV,
iPhone and iPad; Jellyfin on Mac) show every movie and show, not only downloads.

Each movie and episode is a small .strm file: one line with the address Shay's Time plays it
from. Jellyfin names, describes and shows them like files on disk; playing one streams it from
Telegram through Shay's Time. They are written in the same Shows/Movies layout as downloads, so
a show's downloaded episodes and its other episodes are one show in Jellyfin.

Only files this module wrote are ever changed or removed (it keeps a list of them)."""

from __future__ import annotations

import time

import threading

import ipaddress
import json
import os
import socket
from pathlib import Path

from .downloads import library_names


def lan_address() -> str | None:
    """This Mac's address on the home network (no packet is sent)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))  # A documentation address: only picks the way out.
            address = s.getsockname()[0]
    except OSError:
        return None
    if at_home(address):
        return address
    # The way out is a VPN (a Tailscale exit node): look for the home network's own address.
    try:
        return next((a for a in socket.gethostbyname_ex(socket.gethostname())[2] if at_home(a)), None)
    except OSError:
        return None


def at_home(address: str) -> bool:
    """An address of a home network: not this Mac alone, and not Tailscale's (100.64.0.0/10)."""
    ip = ipaddress.ip_address(address)
    return ip.is_private and not ip.is_loopback and not ip.is_link_local and ip not in ipaddress.ip_network("100.64.0.0/10")


def plan(titles: list[dict], base_url: str, token: str = "", downloaded=lambda vid: False) -> dict[str, str]:
    """{relative path of a .strm file: what it holds} for every movie and episode."""
    suffix = f"?t={token}" if token else ""
    files: dict[str, str] = {}

    def address(vid: str) -> str:
        from urllib.parse import quote

        return f"{base_url.rstrip('/')}/stream/{quote(vid, safe='')}{suffix}\n"

    for t in titles:
        meta = t.get("meta") or {}
        year = meta.get("year") or t.get("year")
        info = {"title": meta.get("name") or t["title"], "year": year}
        if t["kind"] == "series":
            for season in t.get("seasons") or []:
                for episode in season.get("episodes") or []:
                    versions = episode.get("versions") or []
                    if not versions or any(downloaded(v["id"]) for v in versions):
                        continue  # A downloaded episode is already there as a real file.
                    path, _ = library_names({**info, "season": season["season"], "episode": episode["episode"]}, ".strm")
                    files.setdefault(path, address(versions[0]["id"]))
        else:
            versions = t.get("versions") or []
            if not versions or any(downloaded(v["id"]) for v in versions):
                continue
            # Jellyfin shows "Name (2010) - 1080p" and "Name (2010) - 480p" as two versions of one movie.
            for v in versions[:2]:
                label = v.get("quality") or ("חסכוני" if v.get("lite") else "")
                path, _ = library_names({**info, "quality": label}, ".strm")
                files.setdefault(path, address(v["id"]))
    return files


def write(folder: Path, files: dict[str, str], manifest: Path) -> tuple[int, int]:
    """Makes the folder hold exactly these .strm files. Returns (written, removed)."""
    try:
        saved = json.loads(manifest.read_text("utf-8"))
        before, old_folder = set(saved.get("files", [])), Path(saved.get("folder") or folder)
    except (OSError, ValueError):
        before, old_folder = set(), folder
    if old_folder != folder:  # Downloads moved to another folder: the old files all go.
        _remove(old_folder, before)
        before = set()
    written = 0
    for rel, text in files.items():
        path = folder / rel
        try:
            if path.exists() and path.read_text("utf-8") == text:
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, "utf-8")
            written += 1
        except OSError:
            continue
    removed = _remove(folder, before - set(files))
    tmp = manifest.with_name(manifest.name + f".{os.getpid()}-{threading.get_ident()}-{time.monotonic_ns()}.tmp")
    tmp.write_text(json.dumps({"folder": str(folder), "files": sorted(files)}, ensure_ascii=False), "utf-8")
    os.replace(tmp, manifest)
    return written, removed


def _remove(folder: Path, paths) -> int:
    removed = 0
    for rel in paths:
        if not rel.endswith(".strm"):
            continue
        path = folder / rel
        try:
            path.unlink()
            removed += 1
            for parent in path.parents:  # Folders left empty go too, never Shows or Movies.
                if parent == folder or parent.parent == folder or any(parent.iterdir()):
                    break
                parent.rmdir()
        except OSError:
            continue
    return removed
