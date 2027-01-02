"""Shay's Time web server: the library pages, the API and video streaming."""

from __future__ import annotations

import shutil
import threading

import asyncio
import base64
import hashlib
import itertools
import json
import math
import os
import re
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path
from html import escape
from urllib.parse import quote

import httpx
from fastapi import FastAPI, HTTPException, Request
from telethon import errors
from starlette.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import catalog as catalog_module
from . import categories
from . import tvlibrary
from . import foryou
from . import news
from . import health
from . import mac
from .backup import Backups
from .complete import Completer
from .kept import read_state
from . import spelling
from .bots import BUILTIN_BOTS, SearchBots
from .found import Found
from .transcode import SEG, Transcoder, needs_converting, playlist as hls_playlist
from . import invites as invites_module
from .invites import Invites, TailscaleError as InviteError
from .catalog import Catalog
from .downloads import Downloads
from .jellyfin import Jellyfin
from .library import arrange_results, group_results, matches, merge_same_titles, relevant
from .meta import Metadata
from .parse import compact, title_key
from .tg import Telegram
from .mybot import BotError, MyBot
from .remote import Remote
from . import describe
from . import sagas as sagas_module
from . import owner as owner_module
from . import seen as seen_module
from . import updater as updater_module
from . import taste as quiz
from .sagas import Hunt, Sagas, with_library
from .wanted import Wanted
from .warm import Warm

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
WEB = ROOT / "web"


def load_env(path: Path):
    if not path.exists():
        return
    for line in path.read_text("utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            name, value = line.split("=", 1)
            os.environ.setdefault(name.strip(), value.strip().strip('"').strip("'"))


load_env(ROOT / ".env")
DATA.mkdir(exist_ok=True)

PIN = os.environ.get("SHAYSTIME_PIN", "").strip()
PIN_TOKEN = hashlib.sha256(f"shaystime:{PIN}".encode()).hexdigest()[:32] if PIN else ""


class State:
    """What is kept between runs: watch progress, My List and recent searches."""

    def __init__(self, path: Path):
        self.path = path
        self.data = {"progress": {}, "mylist": [], "recent": []}
        self.data.update(read_state(path))
        if not isinstance(self.data.get("people", {}), dict):
            self.data.pop("people")
        if self.data.get("profiles"):
            self.data.setdefault("people", {})

    def person(self, request: Request) -> dict:
        """The progress, My List and recent searches of the profile the page is using."""
        if not self.data.get("profiles"):
            # The first profiles: the watching done so far is Shay's.
            self.data["profiles"] = [
                {"id": "p1", "name": "שי", "color": "#c49a45"},
                {"id": "p2", "name": "ספיר", "color": "#b07aa1"},
            ]
            self.data["people"] = {
                "p1": {k: self.data.get(k, empty) for k, empty in (("progress", {}), ("mylist", []), ("recent", []))},
                "p2": {"progress": {}, "mylist": [], "recent": []},
            }
        return self.data["people"].setdefault(self.profile_id(request), {"progress": {}, "mylist": [], "recent": []})

    def profile_id(self, request: Request) -> str:
        if not self.data.get("profiles"):
            self.person(request)
        wanted = request.headers.get("x-profile") or request.query_params.get("profile")
        ids = [p["id"] for p in self.data["profiles"]]
        return wanted if wanted in ids else ids[0]

    def save(self):
        tmp = self.path.with_name(self.path.name + f".{os.getpid()}-{threading.get_ident()}-{time.monotonic_ns()}.tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), "utf-8")
        os.replace(tmp, self.path)


state = State(DATA / "state.json")
meta = Metadata(DATA / "metadata.json", os.environ.get("TMDB_API_KEY") or state.data.get("tmdb_key"))
catalog = Catalog(DATA / "library.db")
catalog.apart = state.data.setdefault("fixes", {}).setdefault("apart", {})
catalog.joined = state.data["fixes"].setdefault("joined", {})
catalog.episodes = state.data["fixes"].setdefault("episodes", {})
catalog.together = state.data["fixes"].setdefault("together", {})
catalog.collections = state.data["fixes"].setdefault("collections", {})
catalog.hidden = state.data["fixes"].setdefault("hidden", {})
catalog.dropped = state.data["fixes"].setdefault("chats", {})
found = Found(DATA / "searches.json")
telegram: Telegram | None = None
downloads = Downloads(DATA / "downloads", state, lambda: telegram,
                      volumes_root=Path(os.environ.get("SHAYSTIME_VOLUMES", "/Volumes")),
                      jellyfin=Jellyfin.from_env())
invites = Invites(state, lambda: telegram)
owner_lock = owner_module.OwnerLock(state)
updater = updater_module.Updater(ROOT, DATA, state, lambda: any(i.get("status") == "downloading" for i in downloads.items.values()))
transcoder = Transcoder(DATA / "converting")
warm = Warm(DATA / "warm", lambda vid, start, end: telegram.stream(vid, start, end))
push = news.Push(DATA)
backups = Backups(state, DATA / "backups", lambda: downloads.settings.get("folder") or None)
library_read_at = {"at": time.time()}


async def tell_shay(title: str, text: str):
    """A message to Shay: in Telegram's Saved Messages, and a banner on his phones."""
    if telegram and telegram.connected():
        try:
            await telegram.tell_owner(f"{title}\n{text}")
        except Exception as error:
            print(f"Could not write to Telegram: {error!r}")
    owner = (state.data.get("profiles") or [{"id": "p1"}])[0]["id"]
    await push_to(owner, {"title": title, "body": text, "url": "/#/settings", "tag": "health"})


watch = health.Watch(tell_shay)


def problems_now() -> set[str]:
    seen = set()
    if not (telegram and telegram.connected()):
        seen.add("telegram")
    elif time.time() - library_read_at["at"] > 3 * 3600:
        seen.add("library")
    try:
        if shutil.disk_usage(DATA).free < 3 * 1024 ** 3:
            seen.add("disk")
    except OSError:
        pass
    folder = downloads.settings.get("folder")
    if folder and not downloads.folder_available(Path(folder)):
        seen.add("downloads_disk")
    return seen


auto_clean = {"at": 0.0, "freed": 0}


def clean_mac() -> int:
    """Removes what can be made again: videos made ready early, converted pieces, an old log."""
    freed = warm.clear()
    freed += mac.clear_folder(transcoder.work, {transcoder.folder(v) for v in transcoder.jobs})
    freed += mac.clear_folder(FRAMES)
    freed += mac.trim_log(DATA / "background.log", over=mac.LOG_KEEP)
    return freed


def look_after_disk():
    """The log never grows without end, and a Mac short of room is cleaned before anything stops."""
    mac.trim_log(DATA / "background.log")
    space = mac.disk(DATA)
    if space and space["free"] < mac.LOW and time.time() - auto_clean["at"] > 600:
        freed = clean_mac()
        auto_clean.update(at=time.time(), freed=freed)
        print(f"Little room left on the Mac: cleaned {freed / 1024 ** 2:.0f} MB")


async def keep_watch():
    """Every minute: today's backup, and whether anything is stuck."""
    while True:
        try:
            await asyncio.get_running_loop().run_in_executor(None, look_after_disk)
        except Exception as error:
            print(f"Could not check the Mac's disk: {error!r}")
        try:
            await asyncio.get_running_loop().run_in_executor(None, backups.make)
        except Exception as error:
            print(f"Could not make today's backup: {error!r}")
        try:
            await watch.check(problems_now())
        except Exception as error:
            print(f"Could not check the app's health: {error!r}")
        await asyncio.sleep(60)


async def keep_looking():
    """Searches that found nothing: asked again every couple of hours (see wanted.py)."""
    await asyncio.sleep(120)
    while True:
        if telegram and telegram.connected():
            try:
                await wanted.check()
            except Exception as error:
                print(f"Could not look again for the searches waiting: {error!r}")
        await asyncio.sleep(15 * 60)


async def keep_updated():
    """A new version on GitHub is installed by itself, once nobody is watching."""
    await asyncio.sleep(60)
    refused = updater.refused()
    if refused and state.data.get("update_told") != refused:
        state.data["update_told"] = refused
        state.save()
        await tell_shay("⚠️ העדכון האחרון לא עלה", "המק חזר לבד לגרסה הקודמת, והכל ממשיך לעבוד. הגרסה הבאה תותקן כשתהיה מוכנה.")
    while True:
        await asyncio.get_running_loop().run_in_executor(None, updater.turn)
        await asyncio.sleep(300)


@asynccontextmanager
async def lifespan(app: FastAPI):
    global telegram
    api_id = os.environ.get("TELEGRAM_API_ID", "").strip()
    api_hash = os.environ.get("TELEGRAM_API_HASH", "").strip()
    if not api_id.isdigit() or not api_hash:
        raise SystemExit("Fill TELEGRAM_API_ID and TELEGRAM_API_HASH in the .env file (see README).")
    telegram = Telegram(str(DATA / "shaystime"), int(api_id), api_hash)
    telegram.skip = catalog.dropped
    # The search bots, plus any added in .env. SEARCH_BOTS=off searches only the account's chats.
    extra = os.environ.get("SEARCH_BOTS", "").replace(",", " ").replace("@", "").split()
    bots = [] if extra == ["off"] else list(dict.fromkeys(BUILTIN_BOTS + extra))
    if bots:
        telegram.bots = SearchBots(telegram, bots, DATA / "bot_files.json")
        found.which = telegram.bots.awake
    telegram.on_owner_message(invites.on_owner_message)  # The owner's answers to invite requests.
    # Telethon creates the session file before anyone logs in, so ask Telegram itself.
    try:
        await telegram.client.connect()
        if await telegram.client.is_user_authorized():
            telegram.authorized = True
        else:
            await telegram.login()
    except (OSError, ConnectionError, asyncio.TimeoutError):
        print("No connection to Telegram right now; downloaded videos still play. Trying again shortly.")
    connector = asyncio.create_task(telegram.keep_connected(downloads.retry_waiting))
    browser = asyncio.create_task(keep_catalog_fresh())
    watcher = asyncio.create_task(keep_watch())
    waiter = asyncio.create_task(keep_looking())
    completing = asyncio.create_task(keep_completing())
    updating = asyncio.create_task(keep_updated())
    mybot.start()
    downloads.start()
    if not transcoder.available:
        print("ffmpeg was not found: AVI and MKV files will open only in another player.")
    yield
    transcoder.stop_all()
    connector.cancel()
    browser.cancel()
    watcher.cancel()
    waiter.cancel()
    completing.cancel()
    updating.cancel()
    await mybot.stop()
    await downloads.stop()
    meta.save()
    await meta.close()
    await telegram.stop()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None)
app.add_middleware(updater_module.Busy)


class Compressed:
    """The library's lists and the app's own code travel compressed (about a tenth of the size), which is
    felt on a phone away from home. Videos and pictures are left alone: they are compressed already, and
    are sent in parts."""

    def __init__(self, app):
        self.app = app
        self.gzip = GZipMiddleware(app, minimum_size=1500, compresslevel=5)

    async def __call__(self, scope, receive, send):
        path = scope.get("path") or ""
        text = path == "/" or path.endswith((".js", ".css", ".html", ".svg")) or path.startswith("/api/") and not path.startswith(("/api/image", "/api/backup"))
        if scope["type"] == "http" and text and not any(k == b"range" for k, _ in scope.get("headers") or []):
            return await self.gzip(scope, receive, send)
        return await self.app(scope, receive, send)


app.add_middleware(Compressed)


@app.exception_handler(Exception)
async def bad_request_or_bug(request: Request, error: Exception):
    """A request whose body is not what the page sends (a list instead of an object, a missing
    field) is answered "bad request"; anything else is a bug, written to the log in full."""
    import traceback
    traceback.print_exception(type(error), error, error.__traceback__)
    if request.method in ("POST", "DELETE", "PUT") and isinstance(error, (KeyError, TypeError, AttributeError, ValueError)):
        return JSONResponse({"error": "bad request"}, status_code=400)
    return JSONResponse({"error": "internal"}, status_code=500)


@app.middleware("http")
async def require_pin(request: Request, call_next):
    path = request.url.path
    if "\0" in path:
        return JSONResponse({"error": "not found"}, status_code=404)
    if PIN and (path.startswith("/api/") or path.startswith(("/stream/", "/thumb/", "/poster/", "/userposter/", "/avatars/", "/hls/", "/play/", "/chatpic/", "/frame/"))):
        token = request.cookies.get("tf") or request.query_params.get("t")
        if path != "/api/pin" and not (token and secrets.compare_digest(token, PIN_TOKEN)):
            return JSONResponse({"error": "pin"}, status_code=401)
    if owner_module.owners_only(request.method, path.rstrip("/")) and await owner_access(request) != "open":
        return JSONResponse({"error": "owner"}, status_code=403)
    response = await call_next(request)
    if path.endswith((".js", ".css", ".html", ".json", ".svg")) or path == "/":
        # Browsers check for a newer copy each time, so an update shows without a forced reload.
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.post("/api/pin")
async def check_pin(request: Request):
    body = await request.json()
    if not PIN or not secrets.compare_digest(str(body.get("pin", "")), PIN):
        await asyncio.sleep(1)
        raise HTTPException(401)
    response = JSONResponse({"ok": True})
    response.set_cookie("tf", PIN_TOKEN, max_age=365 * 86400, httponly=True, samesite="lax")
    return response


@app.get("/api/address")
async def secure_address():
    """This Mac's secure address in Tailscale: only from there can a phone install the app."""
    if not invites.host:
        invites.remember_host(await invites_module.local_name())
    return {"host": invites.host}


def web_version() -> int:
    """Changes with every update, so an app that stayed open knows to load again."""
    return max(int((WEB / name).stat().st_mtime) for name in ("index.html", "updates.js", "app.js", "style.css"))


@app.get("/api/config")
async def config():
    # The token: only reachable with the PIN; used in links for outside players.
    # The home address: a TV fetches an AirPlay video by itself, and the Tailscale address it cannot reach.
    lan = tvlibrary.lan_address()
    return {"token": PIN_TOKEN, "home": f"http://{lan}:{os.environ.get('PORT', '8080')}" if lan else None,
            "version": web_version(), "update": updater.waiting[:12] if updater.on else ""}


def said_to_be(t: dict) -> tuple[bool, dict | None]:
    """(whether a person said what this title really is, the details of that title). "" was
    said when none of the suggestions was it: then only its own name is shown."""
    ids = state.data["fixes"].get("ids") or {}
    said = [v for v in video_ids(t, set()) if v in ids] if ids else []
    if not said:
        return False, None
    ident = ids[min(said)]
    known = meta.known_id(ident) if ident else None
    return (True, known) if known or not ident else (False, None)


def rightly_named(titles: list[dict]) -> list[dict]:
    """The titles, with the details people corrected instead of those that were looked up."""
    if state.data["fixes"].get("ids"):
        for t in titles:
            said, right = said_to_be(t)
            if said:
                t["meta"] = right
    return titles


async def enrich(groups: list[dict], limit: int = 40):
    semaphore = asyncio.Semaphore(6)

    async def one(group):
        async with semaphore:
            group["meta"] = await meta.lookup(group["title"], group["kind"], group["year"])

    await asyncio.gather(*(one(g) for g in groups[:limit]))
    for group in groups[limit:]:
        group["meta"] = None
    rightly_named(groups)
    meta.save()


refreshing: set[str] = set()  # Searches being asked of the chats again in the background.


async def refresh_search(query: str):
    """Ask the chats again for a remembered search, so the next visit has what is new."""
    try:
        found.put(query, await search_chats(query, await other_names(query)), bots=False)
    except Exception as error:
        print(f"Could not refresh the search {query!r}: {error!r}")
    finally:
        refreshing.discard(query.lower())


VIDEO_ID = re.compile(r"-?\d+:\d+")


def video_ids(node, out: set) -> set:
    """Every video id inside a title (its versions, seasons and episodes)."""
    if isinstance(node, dict):
        vid = node.get("id")
        if isinstance(vid, str) and (VIDEO_ID.fullmatch(vid) or vid.startswith("bot~")):
            out.add(vid)
        for name, value in node.items():
            if isinstance(value, (dict, list)) and name not in ("meta", "collection"):
                video_ids(value, out)
    elif isinstance(node, list):
        for value in node:
            video_ids(value, out)
    return out


async def ids_by_name(query: str) -> set:
    """The videos of library titles whose name, Hebrew name or original name matches."""
    out: set = set()
    for t in await library_titles():
        m = t.get("meta") or {}
        # Searches often add the kind or the year: "ספיידרמן סדרה 1994", "פרוזן סרט".
        extra = " ".join([str(m.get("year") or t.get("year") or ""),
                          "סדרה סדרת series" if t["kind"] == "series" else "סרט movie"])
        if any(n and matches(query, f"{n} {extra}") for n in (m.get("name"), m.get("original"), t.get("title"))):
            video_ids(t, out)
    return out


async def other_names(query: str) -> list[str]:
    """The English names of a search typed in Hebrew; never holds a search up for long."""
    try:
        return await asyncio.wait_for(meta.other_names(query), 5)
    except Exception:
        return []


def unique(videos: list[dict]) -> list[dict]:
    seen, out = set(), []
    for v in videos:
        if v["id"] not in seen:
            seen.add(v["id"])
            out.append(v)
    return out


def search_words(query: str, names: list[str]) -> tuple[list[str], list[str]]:
    """What to ask Telegram: what was typed and its English names, also written the way file
    names are ("Game.of.Thrones"), which a search with spaces does not find. The second list is
    asked again inside each chat with results (fewer, so it stays quick)."""
    asked = list(dict.fromkeys(q for q in [query, *names] if q.strip()))
    dotted = [q.replace(" ", ".") for q in asked if " " in q.strip()]
    everything = list(dict.fromkeys(asked + dotted))
    deep = list(dict.fromkeys([query, *names[:1], *[q.replace(" ", ".") for q in names[:1] if " " in q]]))
    return everything, deep


async def search_chats(query: str, names: list[str]) -> list[dict]:
    """The chats searched for what was typed and for its English names."""
    everything, deep = search_words(query, names)
    videos = await telegram.search_many(everything, deep)
    stats = getattr(telegram, "last_search", None) or {}
    print(f"[search] {query!r} asked={everything} global={stats.get('global')} deep+={stats.get('deep')} "
          f"chats={stats.get('from')} added={stats.get('added')}")
    return videos


async def titles_for(query: str, videos: list[dict], names: list[str] | None = None) -> list[dict]:
    names = names if names is not None else await other_names(query)
    asked = [query, *names]
    # The library's own videos of this name too: Telegram's search returns only some of them.
    loop = asyncio.get_running_loop()
    for q in asked:
        videos = unique(videos + await loop.run_in_executor(None, catalog.matching, q))
    # Telegram also finds a word anywhere in a long post ("from the makers of Spider-Man").
    gone = set(state.data.get("gone_videos") or [])
    videos = [catalog.corrected(dict(v)) for v in videos if not catalog.away(v["id"]) and v["id"] not in gone and any(relevant(q, v) for q in asked)]
    # Titles whose Hebrew or original name matches, though their files are named otherwise:
    # "ספיידרמן" finds Spider-Man.1994.S01E01.avi, "פרוזן" finds Frozen.2013.mkv.
    have = {v["id"] for v in videos}
    for q in asked:
        for vid in await ids_by_name(q):
            if vid not in have and vid in catalog.videos and not catalog.away(vid):
                videos.append(catalog.corrected(dict(catalog.videos[vid])))
                have.add(vid)
    groups = group_results(videos)
    await enrich(groups)
    titles = rightly_named(merge_same_titles(videos, groups, None, catalog.together))
    for t in titles:
        try:
            t["tags"] = categories.tags_for(t)  # For the filters over the results.
        except Exception:
            t["tags"] = []
    return arrange_results(query, names, titles)


SHELF_NAMES = {sid: name for sid, name, *_ in categories.STUDIOS + categories.GENRES}


def tag_names(titles: list[dict]) -> dict:
    """The names of the shelves the results are on, for the filters over them."""
    return {tag: SHELF_NAMES[tag] for t in titles for tag in t.get("tags") or [] if tag in SHELF_NAMES}


async def person_for(me: dict, query: str, titles: list[dict]) -> dict | None:
    """A search for an actor or a director: what they made that is here, and what is not."""
    try:
        person = await asyncio.wait_for(meta.person(query), 5)
    except Exception:
        return None
    if not person:
        return None
    by_meta: dict[str, dict] = {}
    for t in (await library_titles()) + (await found_titles())["titles"]:
        mid = (t.get("meta") or {}).get("id")
        if mid and "~apart" not in t["key"]:
            by_meta.setdefault(mid, t)
    have = [by_meta[w["id"]] for w in person["works"] if w["id"] in by_meta]
    if not have and titles:
        return None  # Results of that name and none of this person's: the search was not for them.
    return {"name": person["name"], "photo": person.get("photo"), "role": person.get("role"),
            "have": visible_titles(me, list({t["key"]: t for t in have}.values()))[:30],
            "missing": [w for w in person["works"] if w["id"] not in by_meta][:12]}


async def look_for(query: str) -> list[dict]:
    """A search made again by the Mac itself, for a profile waiting for something to arrive:
    the chats and the search bots, remembered like any search."""
    names = await other_names(query)
    videos = await search_chats(query, names)
    asked_bots = False
    if telegram.bots:
        try:
            videos = unique(videos + await telegram.bots.search(query))
            asked_bots = True
        except Exception as error:
            print(f"The search bots did not answer for {query!r}: {error!r}")
    found.put(query, videos, bots=asked_bots)
    return await titles_for(query, videos, names)


async def tell_arrived(pid: str, item: dict):
    name = item["found"]["name"]
    await push_to(pid, {"title": f"🎉 הגיע: {name}", "body": f"חיפשת \"{item['q']}\", ועכשיו זה זמין לצפייה",
                        "url": "/#/search/" + quote(item["q"], safe=""), "tag": "wanted-" + item["q"]})
    await mybot.tell(pid, f"🎉 הגיע: <b>{escape(name)}</b>\nחיפשת \"{escape(item['q'])}\", ועכשיו זה זמין לצפייה.")


wanted = Wanted(state, lambda q: look_for(q), lambda pid, item: tell_arrived(pid, item), lambda person, titles: visible_titles(person, titles))


class BotLibrary:
    """What the family's bot may do in the app, for the profile that writes to it."""

    @staticmethod
    def _person(pid: str) -> dict:
        return state.data["people"].setdefault(pid, {"progress": {}, "mylist": [], "recent": []})

    def name(self, pid: str) -> str:
        return next((p["name"] for p in state.data.get("profiles") or [] if p["id"] == pid), "")

    async def find(self, pid: str, query: str) -> list[dict]:
        me = self._person(pid)
        titles = []
        for t in await library_titles():
            m = t.get("meta") or {}
            if any(n and matches(query, str(n)) for n in (m.get("name"), m.get("original"), t.get("title"))):
                titles.append(t)
        titles.sort(key=lambda t: len((t.get("meta") or {}).get("name") or t["title"]))  # The closest name first.
        if not titles and telegram.connected():
            known = found.get(query)
            titles = await titles_for(query, known["videos"]) if known else await look_for(query)
        listed = {m["key"] for m in me["mylist"]}
        out = []
        for t in visible_titles(me, titles)[:6]:
            m = t.get("meta") or {}
            name, year = m.get("name") or t["title"], m.get("year") or t.get("year")
            out.append({"label": f"{name}{f' ({year})' if year else ''} · {'סדרה' if t['kind'] == 'series' else 'סרט'}", "listed": t["key"] in listed,
                        "key": t["key"], "title": name, "poster": m.get("poster"), "thumb_id": t.get("thumb_id"), "query": query})
        return out

    def add(self, pid: str, choice: dict) -> bool:
        return add_to_list(self._person(pid), choice)

    def wait(self, pid: str, query: str):
        wanted.add(self._person(pid), query)

    def mylist(self, pid: str) -> list[str]:
        return [m["title"] for m in self._person(pid)["mylist"]]

    def waiting(self, pid: str) -> list[str]:
        return [w["q"] for w in self._person(pid).get("wanted") or [] if not w.get("found")]


mybot = MyBot(DATA / "mybot.json", BotLibrary())


@app.get("/api/mybot")
async def mybot_status(request: Request):
    return {**mybot.status(state.profile_id(request)), "may_change": await may_restore(request)}


@app.post("/api/mybot")
async def mybot_connect(request: Request):
    """The token made at @BotFather, pasted in the settings by the owner. It is never sent back."""
    if not await may_restore(request):
        raise HTTPException(403)
    try:
        await mybot.connect(str((await request.json()).get("token") or ""))
    except BotError as error:
        return JSONResponse({"error": str(error)}, status_code=502 if str(error) == "network" else 400)
    return await mybot_status(request)


@app.delete("/api/mybot")
async def mybot_forget(request: Request):
    if not await may_restore(request):
        raise HTTPException(403)
    await mybot.forget()
    return await mybot_status(request)


@app.post("/api/mybot/link")
async def mybot_link(request: Request):
    if not mybot.data.get("username"):
        raise HTTPException(404)
    return {"url": mybot.link(state.profile_id(request))}


@app.delete("/api/mybot/link")
async def mybot_unlink(request: Request):
    mybot.unlink(state.profile_id(request))
    return await mybot_status(request)


@app.get("/api/wanted")
async def get_wanted(request: Request):
    return {"wanted": Wanted.public(state.person(request))}


@app.post("/api/wanted")
async def add_wanted(request: Request):
    """"Tell me when it arrives": the Mac searches again every couple of hours."""
    body = await request.json()
    me = state.person(request)
    if not wanted.add(me, str(body.get("q") or "")):
        raise HTTPException(400)
    return {"wanted": Wanted.public(me)}


@app.delete("/api/wanted")
async def remove_wanted(request: Request, q: str):
    me = state.person(request)
    wanted.remove(me, q)
    return {"wanted": Wanted.public(me)}


@app.get("/api/search")
async def search(request: Request, q: str, bots: int = 0):
    """Search the account's chats. With bots=1 the search bots are asked too; that is slower,
    so the page first asks without them and then again with them. A search made before
    answers at once from what it found then, and is asked again in the background."""
    query = q.strip()
    if not query:
        return {"query": "", "titles": []}
    me = state.person(request)
    ShowLibrary.searched_at = time.time()
    if not bots:
        recent = [r for r in me["recent"] if r.lower() != query.lower()]
        me["recent"] = [query] + recent[:19]
        wanted.opened(me, query)
        state.save()
    known = found.get(query)
    names = await other_names(query)
    if known and not bots:
        if telegram.connected() and found.stale(query) and query.lower() not in refreshing:
            refreshing.add(query.lower())
            asyncio.create_task(refresh_search(query))
        more = bool(telegram.bots) and not found.asked_bots(query) and telegram.connected()
        titles = await titles_for(query, known["videos"], names)
        person = await person_for(me, query, titles)
        maybe = None if titles or more or person else await did_you_mean(query)
        return {"query": query, "titles": visible_titles(me, titles), "more": more, "remembered": True, "maybe": maybe, "person": person,
                "tag_names": tag_names(titles)}
    if not telegram.connected():
        local = await titles_for(query, [], names)
        if local:
            return {"query": query, "titles": visible_titles(me, local), "more": False, "remembered": True}
        return JSONResponse({"error": "offline"}, status_code=503)
    if bots and telegram.bots:
        chats = known["videos"] if known else await search_chats(query, names)
        chats = [v for v in chats if not str(v["id"]).startswith("bot~")]
        from_bots = await asyncio.gather(*(telegram.bots.search(q) for q in [query, *names[:1]]), return_exceptions=True)
        if isinstance(from_bots[0], BaseException):
            raise from_bots[0]
        videos = unique(chats + [v for r in from_bots if not isinstance(r, BaseException) for v in r])
        found.put(query, videos, bots=True)
    else:
        videos = await search_chats(query, names)
        found.put(query, videos, bots=False)
    titles = await titles_for(query, videos, names)
    print(f"[search] {query!r} {'with bots ' if bots else ''}found={len(videos)} titles: " + "; ".join(
        f"{(t.get('meta') or {}).get('name') or t['title']}"
        + (f" seasons {[s['season'] for s in t.get('seasons', [])]}" if t.get("kind") == "series" else "")
        for t in titles[:6]))
    more = bool(telegram.bots) and not bots
    person = await person_for(me, query, titles)
    return {"query": query, "titles": visible_titles(me, titles), "more": more, "person": person, "tag_names": tag_names(titles),
            "maybe": None if titles or more or person else await did_you_mean(query)}


@app.get("/api/describe")
async def describe_search(request: Request, q: str, more: int = 0):
    """A search that describes ("קומדיה ישראלית משנות ה-90"): what fits in the library, at once;
    with more=1, what TMDB knows that fits and is not here. sure: false when it may be a name."""
    asked = describe.read(q)
    if not asked:
        return {"asked": None}
    me = state.person(request)
    everything = await library_titles()
    name = compact(q)
    if asked["sure"] and any(compact(n or "") == name for t in everything + (await found_titles())["titles"]
                             for n in (t["title"], (t.get("meta") or {}).get("name"), (t.get("meta") or {}).get("original"))):
        asked["sure"] = False  # There is a title of exactly that name.
    if not more:
        fit = describe.matching(for_screens(me, visible_titles(me, everything)), asked)
        if asked["sure"]:
            me["recent"] = [q.strip()] + [r for r in me["recent"] if r.lower() != q.strip().lower()][:19]
            state.save()
        return {"asked": asked, "total": len(fit), "titles": [card(t) for t in fit[:120]], "more": bool(meta.tmdb_key and describe.discover(asked)) and not prefs_of(me)["kids_only"]}
    if prefs_of(me)["kids_only"]:
        return {"asked": asked, "missing": []}
    lists = await asyncio.gather(*(meta.discover(path, what) for path, what in describe.discover(asked)))
    rows = [r for pair in itertools.zip_longest(*lists) for r in pair if r]  # Movies and shows in turns.
    here = {(t.get("meta") or {}).get("id") for t in everything}
    names = {(t["kind"], compact(n)) for t in everything for n in (t["title"], (t.get("meta") or {}).get("name"), (t.get("meta") or {}).get("original")) if n}
    return {"asked": asked, "missing": [r for r in rows if r["id"] not in here and not {(r["kind"], compact(r["name"])), (r["kind"], compact(r["original"]))} & names][:36]}


@app.get("/api/search/why")
async def search_why(request: Request, q: str):
    """Where a search looked, and what it found and left out: files whose name does not say what
    was searched, clips, and titles someone hid."""
    query = q.strip()
    me = state.person(request)
    names = await other_names(query)
    known = found.get(query) or {"videos": [], "bots": False, "when": None}
    videos = unique(known["videos"])
    gone = set(state.data.get("gone_videos") or [])
    shown: set = set()
    for t in await titles_for(query, videos, names):
        video_ids(t, shown)
    hidden = {h.get("name") or "" for v in videos + catalog.matching_hidden([query, *names]) if (h := catalog.hidden.get(v["id"]))}
    left = [catalog.corrected(dict(v)) for v in videos if v["id"] not in shown and v["id"] not in gone and not catalog.away(v["id"])]
    groups = group_results(left)
    for g in groups:
        g["meta"] = meta.cached(g["title"], g["kind"], g.get("year"))[1]
        g["tags"] = []
    kids = prefs_of(me)["kids_only"]
    return {"asked": search_words(query, names)[0], "chats": len(catalog.chats.keys() - catalog.dropped.keys()), "bots": bool(known["bots"]), "when": known["when"],
            "hidden": sorted(n for n in hidden if n) if not kids else [],
            "gone": sum(1 for v in videos if v["id"] in gone), "titles": [] if kids else rightly_named(groups)[:60]}


async def did_you_mean(query: str) -> str | None:
    """The name in the library, or found before, closest to a search that found nothing."""
    titles = await library_titles() + (await found_titles())["titles"]
    names = {n for t in titles for n in (t["title"], (t.get("meta") or {}).get("name"), (t.get("meta") or {}).get("original")) if n}
    return await asyncio.get_running_loop().run_in_executor(None, spelling.closest, query, names)


@app.get("/api/found")
async def found_titles():
    """Every title found by earlier searches, for the suggestions while typing."""
    if found_cache["version"] != found.version:
        videos = [{**v, "key": title_key(v["title"])} for v in found.videos() if not catalog.away(v["id"])]
        groups = group_results(videos)
        for group in groups:
            group["meta"] = meta.cached(group["title"], group["kind"], group.get("year"))[1]
        rightly_named(groups)
        found_cache.update(version=found.version, data={"titles": with_own_posters(rightly_named(merge_same_titles(videos, groups)))})
    return found_cache["data"]


found_cache: dict = {"version": -1, "data": None}


async def keep_catalog_fresh():
    """Read the channels now and keep reading further back until every chat's whole history is
    in; after that, look for new videos every half hour."""
    while True:
        if telegram and telegram.connected():
            undescribed = 0
            try:
                await catalog.scan(telegram, favorites=state.data.get("fav_chats") or [])
                library_read_at["at"] = time.time()
                undescribed = await describe_library()
            except Exception as error:  # Never let the library stop the app; try again later.
                print(f"The library could not be updated now: {error!r}")
            try:
                await export_tv_library()
            except Exception as error:
                print(f"Could not update the library for the TV apps: {error!r}")
            try:
                await invites.remind_key()
            except Exception as error:
                print(f"Could not remind about the Tailscale key: {error!r}")
            gone_checked["task"] = asyncio.create_task(check_ahead())
            more_to_do = catalog.reading_back or undescribed
            library_wake().clear()
            try:  # A channel just marked as a favorite is read at once.
                await asyncio.wait_for(library_wake().wait(), LIBRARY_PASS_SECONDS if more_to_do else 30 * 60)
            except asyncio.TimeoutError:
                pass
        else:
            await asyncio.sleep(15)


tv_status: dict = {"version": None, "made": 0.0, "files": 0, "error": None}


def tv_settings() -> dict:
    saved = state.data.get("tv") or {}
    auto = f"http://{tvlibrary.lan_address() or 'localhost'}:{os.environ.get('PORT', '8080')}"
    return {"enabled": saved.get("enabled", True), "base": saved.get("base") or auto, "auto": not saved.get("base")}


async def export_tv_library(force: bool = False):
    """Keeps the folder Jellyfin reads in step with the library (see tvlibrary.py): when the
    library changed, at most every 5 minutes, or at once when the settings change."""
    settings = tv_settings()
    if not settings["enabled"]:
        return
    titles = await library_titles()
    version = library_cache["version"]
    if not titles or (not force and (version == tv_status["version"] or time.time() - tv_status["made"] < 300)):
        return
    folder = downloads.new_folder()
    if not downloads.folder_available(folder):
        tv_status["error"] = "folder"
        return
    loop = asyncio.get_running_loop()
    files = await loop.run_in_executor(
        None, lambda: tvlibrary.plan(titles, settings["base"], PIN_TOKEN, lambda vid: bool(downloads.path(vid)))
    )
    written, removed = await loop.run_in_executor(None, tvlibrary.write, folder, files, DATA / "tv-library.json")
    tv_status.update(version=version, made=time.time(), files=len(files), error=None, folder=str(folder))
    if (written or removed) and downloads.jellyfin and downloads.jellyfin.enabled:
        await downloads.jellyfin.refresh()
    if written or removed:
        print(f"TV apps library: {len(files)} movies and episodes ({written} new, {removed} gone).")


LIBRARY_PASS_SECONDS = 60  # Between looks while older history is still being read.
library_waker: dict = {"event": None}


def library_wake() -> asyncio.Event:
    """Made on first use: under Python 3.9 an Event made at import belongs to another loop."""
    if library_waker["event"] is None:
        library_waker["event"] = asyncio.Event()
    return library_waker["event"]
library_cache: dict = {"version": None, "made": 0.0, "titles": [], "by_key": {}}
posters_task: asyncio.Task | None = None


async def find_posters(titles: list[dict]):
    """Posters and descriptions, looked up in the background."""
    await enrich(titles, limit=len(titles))


def videos_of(titles: list[dict]) -> dict:
    """Which title each video is shown in."""
    out = {}
    for t in titles:
        for vid in video_ids(t, set()):
            out[vid] = t["key"]
    return out


def keys_of(titles: list[dict]) -> dict:
    """Each title by its key, and by the keys it had before it was merged with its duplicates."""
    by_key = {}
    for t in titles:
        for alias in t.get("aliases") or []:
            by_key.setdefault(alias, t)
    by_key.update({t["key"]: t for t in titles})
    return by_key


def library_title(key: str, name: str = ""):
    """The library's title for a key saved earlier (in a list, a link, a search), even if the
    library has since renamed or merged it."""
    by_key = library_cache.get("by_key") or {}
    if key in by_key:
        return by_key[key]
    base = key.split("~")[0]
    kind = "movie" if key.endswith("~movie") else None
    for k in (base, title_key(name) if name else ""):
        t = by_key.get(k)
        if t and (kind is None or t["kind"] == kind):
            return t
    return None


def _make_titles(version) -> None:
    titles = catalog.titles()
    for t in titles:
        # A video marked as not part of its title is not that title either.
        t["meta"] = None if "~apart" in t["key"] else meta.cached(t["title"], t["kind"], t["year"])[1]
    titles = catalog.merged(rightly_named(titles))
    for t in titles:
        said, right = said_to_be(t)
        if said:
            t["meta"] = right
        elif "~apart" not in t["key"]:
            t["meta"] = t.get("meta") or meta.cached(t["title"], t["kind"], t["year"])[1]
        try:
            t["tags"] = categories.tags_for(t)
        except Exception:  # One odd title must not keep the whole library from showing.
            t["tags"] = []
    posters = state.data["fixes"].get("posters") or {}
    if posters:
        for t in titles:
            mine = next((posters[v] for v in video_ids(t, set()) if v in posters), None)
            if mine:
                t["meta"] = {**(t.get("meta") or {}), "poster": mine["url"], "own_poster": True}
    collections = catalog.collections
    if collections:
        for t in titles:
            mine = next((collections[v] for v in video_ids(t, set()) if v in collections), None)
            if mine:
                t["meta"] = {**(t.get("meta") or {}),
                             "collection": {"id": "user:" + mine["id"], "name": mine["name"], "order": mine.get("order")}}
    library_cache.update(
        version=version, made=time.time(), titles=titles, by_key=keys_of(titles), by_video=videos_of(titles),
        shelves=categories.shelves(titles),
    )


async def library_titles() -> list[dict]:
    """Every movie and show in the library, newest first.

    Making the list takes seconds for a big library, so nobody waits for it: the list made last
    is answered at once and a new one is made in the background, at most every 10 seconds when
    videos were added and every 30 when only posters and details arrived (they arrive all the
    time while the library is being described). Only the very first list is waited for."""
    version = (catalog.version, meta.version)
    if library_cache["version"] == version:
        return library_cache["titles"]
    if library_cache["version"] is None:
        await _rebuild_titles()
        return library_cache["titles"]
    task = library_cache.get("task")
    if task is None or task.done():
        only_details = library_cache["version"][0] == catalog.version
        gap = 30 if only_details else (20 if catalog.reading_back else 10)
        wait = max(0.0, library_cache["made"] + gap - time.time())
        library_cache["task"] = asyncio.create_task(_rebuild_titles(wait))
    return library_cache["titles"]


async def _rebuild_titles(wait: float = 0.0):
    if wait:
        await asyncio.sleep(wait)
    lock = library_cache.setdefault("lock", asyncio.Lock())
    async with lock:
        version = (catalog.version, meta.version)
        if library_cache["version"] != version:
            try:
                await asyncio.get_running_loop().run_in_executor(None, _make_titles, version)
            except Exception as error:  # Keep the list made last rather than none.
                print(f"Could not make the list of titles: {error!r}")
                if library_cache["version"] is None:
                    library_cache.update(version=(-1, -1), made=time.time())  # Tried again later.
            else:
                await announce_new_episodes()


async def announce_new_episodes():
    """New episodes of the shows on each profile's list: kept for its home page, and sent to
    the phones where it turned notifications on."""
    if not state.data.get("people"):
        return
    try:
        found = news.check(state.data["people"], library_cache.get("by_key") or {})
    except Exception as error:
        print(f"Could not look for new episodes: {error!r}")
        return
    try:
        better = news.better_versions(state.data["people"], library_cache.get("by_key") or {})
    except Exception as error:
        print(f"Could not look for better copies: {error!r}")
        better = []
    state.save()
    for pid, item in better:
        await push_to(pid, {"title": f"✨ {item['name']} באיכות טובה יותר", "body": f"הגיעה גרסה {QUALITY_NAMES.get(item['quality'], item['quality'])} של סרט מהרשימה שלך",
                            "url": "/#/t/" + quote(item["key"], safe=""), "tag": "better-" + item["key"]})
    if not found or not push.available:
        return
    by_profile: dict[str, list[dict]] = {}
    for pid, item in found:
        by_profile.setdefault(pid, []).append(item)
    loop = asyncio.get_running_loop()
    for pid, items in by_profile.items():
        subs = (state.data.get("push") or {}).get(pid) or []
        if not subs:
            continue
        first = items[0]
        if len(items) == 1:
            body = f"{first['name']} · עונה {first['season']} פרק {first['episode']}"
        else:
            shows = list(dict.fromkeys(i["name"] for i in items))
            body = f"{len(items)} פרקים חדשים: " + ", ".join(shows[:3])
        payload = {"title": "פרק חדש ב-Shay's Time 🍿", "body": body, "url": "/#/t/" + quote(first["key"], safe=""), "tag": first["key"]}
        await push_to(pid, payload)


background: set = set()  # Tasks that go on after the answer; kept, or Python may drop them.
QUALITY_NAMES = {"2160p": "4K", "1080p": "Full HD (1080p)", "720p": "HD (720p)"}


async def push_to(pid: str, payload: dict) -> int:
    """A banner on every phone where this profile turned notifications on; a phone that no
    longer takes them is forgotten. Returns how many phones got it."""
    subs = list((state.data.get("push") or {}).get(pid) or [])
    if not subs or not push.available:
        print(f"[push] {pid}: " + ("notifications are not on, on any phone" if push.available else "pywebpush is not installed"))
        return 0
    loop = asyncio.get_running_loop()
    answers = await asyncio.gather(*(loop.run_in_executor(None, push.send, sub, payload) for sub in subs), return_exceptions=True)
    gone = {sub["endpoint"] for sub, answer in zip(subs, answers) if answer is False}
    for answer in answers:
        if isinstance(answer, BaseException):
            print(f"Could not send a notification: {answer!r}")
    if gone:  # Only these: another phone may have been added meanwhile.
        state.data["push"][pid] = [s for s in state.data["push"].get(pid) or [] if s.get("endpoint") not in gone]
        state.save()
    sent = sum(1 for a in answers if a is True)
    print(f"[push] {pid}: {sent} of {len(subs)} phones" + (f", {len(gone)} no longer take notifications" if gone else ""))
    return sent


async def describe_library() -> int:
    """Look up the name, poster and description of titles in the library, a batch at a time,
    so that every title gets them and the metadata can tell which differently named titles are
    one. Returns how many are still to look up."""
    titles = await library_titles()
    missing = [t for t in titles if not meta.cached(t["title"], t["kind"], t["year"])[0]]
    batch = missing[: 400 if meta.tmdb_key else 40]  # Without TMDB the free services are slow.
    left_to_translate = await meta.translate_known()
    left_to_translate += await meta.detail_known(300 if meta.tmdb_key else 60)
    if not batch:
        return left_to_translate
    before = len(meta.cache)
    await enrich([dict(t) for t in batch], limit=len(batch))
    if len(meta.cache) == before:
        return 0  # Nothing could be looked up now (no internet?): try again in the next half hour.
    return len(missing) - len(batch)


def card(t: dict) -> dict:
    """What a title's card needs; the whole title comes from /api/title when it is opened."""
    return {**{k: t.get(k) for k in ("key", "title", "kind", "count", "year", "meta", "thumb_id", "latest", "sources", "tags")}, "uhd": is_uhd(t)}


def is_uhd(t: dict) -> bool:
    """A movie with a 4K copy, or a show that has most of its episodes in 4K."""
    if t["kind"] == "movie":
        return any(v.get("quality") == "2160p" for v in t.get("versions") or [])
    episodes = [e for s in t.get("seasons") or [] for e in s["episodes"]]
    return bool(episodes) and 2 * sum(any(v.get("quality") == "2160p" for v in e["versions"]) for e in episodes) >= len(episodes)


def want_posters(titles: list[dict]):
    global posters_task
    missing = [t for t in titles if not meta.cached(t["title"], t["kind"], t["year"])[0]]
    if missing and (posters_task is None or posters_task.done()):
        posters_task = asyncio.create_task(find_posters([dict(t) for t in missing[:150]]))


def reading_status() -> dict:
    done, total = catalog.progress
    busy = catalog.scanning or (posters_task is not None and not posters_task.done())
    # The titles shown were made before the last chats were read to the end: not done yet.
    made_from = (library_cache.get("version") or (None,))[0]
    reading_back = catalog.reading_back or (1 if made_from != catalog.version else 0)
    return {"scanning": catalog.scanning and not catalog.videos, "busy": busy, "chats_done": done,
            "chats_total": total, "reading_back": reading_back, "videos": len(catalog.videos)}


@app.get("/api/browse")
async def browse(request: Request):
    """The home page rows. Answers at once with what is known; missing posters arrive later."""
    person = state.person(request)
    prefs = prefs_of(person)
    everything = visible_titles(person, await library_titles())
    titles = for_pages(person, everything)
    best = best_for(person, titles) if prefs["show_foryou"] else []
    rows = catalog_module.rows(fitting(titles, best)) if prefs["show_new"] else []
    rows[1:1] = shelf_rows(titles, best)
    if prefs["show_top10"]:
        tops = await asyncio.gather(top_titles("series", titles), top_titles("movie", titles))
        top = [t for pair in zip(*tops) for t in pair] + tops[0][len(tops[1]):] + tops[1][len(tops[0]):]
        if len(top) >= 3:
            rows.insert(0, {"id": "top10", "name": "טופ 10 השבוע", "keys": [t["key"] for t in top[:10]], "top": True})
    sent = await recommended_to(person)
    rows[0:0] = personal_rows(person, titles, prefs["show_foryou"], sent, best)
    here = {t["key"] for t in titles}
    titles = titles + [t for t, _ in sent if t["key"] not in here]  # Found by a search, or outside the library.
    shown = {k for row in rows for k in row["keys"]}
    on_home = [t for t in titles if t["key"] in shown]
    want_posters(on_home)
    with_picture = [t for t in on_home if t["meta"] and t["meta"].get("backdrop") and t["meta"].get("overview")]
    with_picture = with_picture or [t for t in on_home[:12] if t["meta"] and t["meta"].get("backdrop")]
    # First of all what fits this profile best: the page is its own.
    place = {k: n for n, k in enumerate(best[:40])}
    fits = sorted((t for t in with_picture if t["key"] in place), key=lambda t: place[t["key"]])
    with_picture = fits[:15] if len(fits) >= 4 else with_picture
    hero = (with_picture or on_home or [None])[0]
    # The big pictures at the top take turns, like on the Apple TV: a different few every day.
    day = int(time.time() // 86400)
    heroes = with_picture[:1] + sorted(with_picture[1:], key=lambda t: hash((t["key"], day)))[:5]
    return {"titles": [{**t, "uhd": is_uhd(t)} for t in on_home], "rows": rows, "hero": hero["key"] if hero else None, "heroes": [t["key"] for t in heroes],
            "shelves": library_cache.get("shelves") or [], **reading_status()}


async def recommended_to(person: dict) -> list[tuple[dict, dict]]:
    """(title, note) for everything others recommended to this profile that it did not start yet,
    also when only a search ever found it."""
    started = {p.get("key") for p in (person.get("progress") or {}).values()}
    no = foryou.not_for(person, library_cache.get("titles") or [])
    out, keys = [], set()
    for note in list(person.get("inbox") or []):
        t = await any_title(note["key"], note.get("name") or "")
        if t and t["key"] not in keys and t["key"] not in no and not {t["key"], note["key"]} & started and visible_titles(person, [t]):
            keys.add(t["key"])
            out.append((visible_titles(person, [t])[0], note))
    return out


def best_for(person: dict, titles: list[dict]) -> list[str]:
    """Everything that fits a profile, best first; nothing when there is nothing to go by."""
    try:
        return foryou.for_you(person, titles, limit=len(titles))
    except Exception as error:  # Never let a guess break the home page.
        print(f"Could not tell what fits: {error!r}")
        return []


def fitting(titles: list[dict], best: list[str], size: int = catalog_module.ROW_SIZE) -> list[dict]:
    """The newest titles for the home page: the very newest, then those of the recent ones that fit
    the profile, still in their order."""
    if not best:
        return titles
    place, recent = {k: n for n, k in enumerate(best)}, titles[: size * 4]
    first = {t["key"] for t in recent[: size // 3]}
    rest = sorted((t for t in recent if t["key"] not in first), key=lambda t: place.get(t["key"], len(best)))
    keep = first | {t["key"] for t in rest[: size - len(first)]}
    return [t for t in recent if t["key"] in keep]


def personal_rows(person: dict, titles: list[dict], guesses: bool = True, sent: list | None = None, best: list[str] | None = None) -> list[dict]:
    """Rows made for the profile: what others recommended to it, what it would like, and more
    like the last thing it watched."""
    no = foryou.not_for(person, titles)
    by_key = {k: t for k, t in (library_cache.get("by_key") or {}).items() if k not in no}
    rows = []
    fresh = news.unseen(person, by_key)
    if fresh:
        rows.append({"id": "news", "name": "🔔 פרקים חדשים ברשימה שלך", "keys": [n["key"] for n in fresh], "news": True,
                     "label": {n["key"]: f"עונה {n['season']} · פרק {n['episode']}" for n in fresh}})
    if sent:
        rows.append({"id": "inbox", "name": "המלצות בשבילך", "keys": [t["key"] for t, _ in sent], "inbox": True,
                     "from": {t["key"]: note["from"] for t, note in sent}})
    if not guesses:
        return rows
    try:
        best = [k for k in (best_for(person, titles) if best is None else best) if k not in no]
        picks = best[:20]
        if len(picks) >= 4:
            rows.append({"id": "foryou", "name": "מומלץ בשבילך", "keys": picks})
        rows.extend(story_row(person, best, by_key))
        last = foryou.last_watched(person, by_key)
        if last:
            seen_keys = {p.get("key") for p in (person.get("progress") or {}).values()}
            similar = foryou.like(by_key[last], titles, skip=seen_keys | no)
            if len(similar) >= 4:
                name = (by_key[last].get("meta") or {}).get("name") or by_key[last]["title"]
                rows.append({"id": "because", "name": f"כי צפית ב{name}", "keys": similar})
    except Exception as error:  # Never let a guess break the home page.
        print(f"Could not make the personal rows: {error!r}")
    return rows


def story_row(person: dict, best: list[str], by_key: dict) -> list[dict]:
    """A row of one kind of story the profile said it loves ("based on a true story"), another every day."""
    loved = [i for i in (person.get("taste") or {}).get("love") or [] if i in quiz.STORY_IDS]
    rows = []
    for i in loved:
        keys = [k for k in best if k in by_key and quiz.MEANS[i] & foryou.features(by_key[k])][:20]
        if len(keys) >= 4:
            rows.append({"id": "story", "name": f"{quiz.NAMES[i]}, בשבילך", "keys": keys})
    return [rows[int(time.time() // 86400) % len(rows)]] if rows else []


# Shelves that get a row of their own on the home page: two always, two more that change daily.
FAVORITE_SHELVES = ["marvel", "disney", "dubbed", "kids", "anime", "israeli", "netflix", "hbo", "animation", "reality"]


def shelf_rows(titles: list[dict], best: list[str] = ()) -> list[dict]:
    """Two shelves for the home page: for a profile with a taste, those that hold most of what fits
    it, with what fits first."""
    place = {k: n for n, k in enumerate(best)}
    by_tag: dict[str, list[str]] = {}
    for t in titles:
        for tag in t.get("tags") or []:
            by_tag.setdefault(tag, []).append(t["key"])
    big = [s for s in FAVORITE_SHELVES if len(by_tag.get(s, [])) >= 6]
    others = [s for s in categories.INFO if s not in big[:2] and len(by_tag.get(s, [])) >= 6]
    if best:
        top = set(best[:80])
        share = lambda s: len(top & set(by_tag[s])) / math.sqrt(len(by_tag[s]))
        big = sorted((s for s in categories.INFO if len(by_tag.get(s, [])) >= 6 and top & set(by_tag[s])), key=share, reverse=True)[:5] or big
        others = [s for s in big if s != big[0]]
        for keys in by_tag.values():
            keys.sort(key=lambda k: place.get(k, len(place)))
    chosen = big[:1]
    if others:
        day = int(time.time() // 86400)
        for i in range(min(1, len(others))):
            pick = others[(day * 2 + i) % len(others)]
            if pick not in chosen:
                chosen.append(pick)
    return [
        {"id": "shelves", "name": categories.INFO[s][0], "keys": by_tag[s][: catalog_module.ROW_SIZE], "more": f"#/c/{s}"} for s in chosen
    ]


@app.get("/api/library")
async def library(request: Request, kind: str = "", chat: str = "", shelf: str = "", offset: int = 0, limit: int = 60):
    """One page of the whole library: all series, all movies, one chat's or one shelf's titles."""
    me = state.person(request)
    titles = for_screens(me, visible_titles(me, await library_titles()))
    if shelf:
        titles = [t for t in titles if shelf in (t.get("tags") or [])]
        if shelf in CURRENT_SHELVES:  # What is on the air now first, newest first.
            titles = sorted(sorted(titles, key=lambda t: str(t.get("latest") or ""), reverse=True), key=lambda t: not is_current(t))
    if kind in ("series", "movie"):
        titles = [t for t in titles if t["kind"] == kind]
    if chat:
        titles = [t for t in titles if chat in t["sources"]]
    page = titles[max(0, offset) : max(0, offset) + min(max(1, limit), 200)]
    want_posters(page)
    return {"titles": [card(t) for t in page], "total": len(titles), **reading_status()}


CURRENT_SHELVES = ("shows", "reality", "cooking")  # Shelves where what is on the air now comes first.


def is_current(t: dict) -> bool:
    """A show still on the air, or aired in the last year and a half, or (with nothing known
    about it) posted in the channels in the last half year."""
    m = t.get("meta") or {}
    if m.get("on_air"):
        return True
    cutoff = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 540 * 86400))
    if m.get("last_aired"):
        return m["last_aired"] >= cutoff
    year = m.get("year") or t.get("year")
    if year and year >= time.gmtime().tm_year - 1:
        return True
    if "last_aired" in m:  # Known, and not recent.
        return False
    return str(t.get("latest") or "") >= time.strftime("%Y-%m-%d", time.gmtime(time.time() - 180 * 86400))


def year_of(t: dict) -> int:
    return (t.get("meta") or {}).get("year") or t.get("year") or 0


def came_out(t: dict) -> str:
    """The day a title came out; when only its year is known, the middle of that year."""
    return (t.get("meta") or {}).get("released") or (f"{year_of(t)}-07-01" if year_of(t) else "")


def length_of(t: dict) -> float:
    return ((t.get("versions") or [{}])[0] or {}).get("duration") or 0


async def top_titles(kind: str, titles: list[dict], limit: int = 10) -> list[dict]:
    """The library's titles that are on this week's charts, in the charts' order."""
    try:
        chart = await asyncio.wait_for(meta.trending(kind), 6)
    except asyncio.TimeoutError:
        chart = []
    by_meta = {}
    for t in titles:
        mid = (t.get("meta") or {}).get("id")
        if mid:
            by_meta.setdefault(mid, t)
    return [by_meta[i] for i in chart if i in by_meta][:limit]


@app.get("/api/kind")
async def kind_page(request: Request, kind: str):
    """The series page or the movies page: rows like a streaming service's (top 10, new, for
    you, on the air, by kind of story and studio), rather than one long wall of posters."""
    if kind not in ("series", "movie"):
        raise HTTPException(400)
    person = state.person(request)
    everything = visible_titles(person, await library_titles())
    titles = [t for t in for_pages(person, everything) if t["kind"] == kind]
    picks = []
    size = catalog_module.ROW_SIZE
    series = kind == "series"
    word = "סדרות" if series else "סרטים"
    this_year = time.gmtime().tm_year
    rows = []
    used: dict[str, int] = {}  # How many rows each title is already in: the first rows of a page should differ.

    def add(name: str, chosen: list[dict], least: int = 4, **extra):
        if len(chosen) < least:
            return
        chosen = sorted(chosen[: size * 2], key=lambda t: used.get(t["key"], 0) > 1)[:size] if not extra.get("keep_order") else chosen[:size]
        extra.pop("keep_order", None)
        for t in chosen:
            used[t["key"]] = used.get(t["key"], 0) + 1
        rows.append({"name": name, "keys": [t["key"] for t in chosen], **extra})

    top = await top_titles(kind, titles) if prefs_of(person)["show_top10"] else []
    if len(top) >= 3:
        add(f"טופ 10 {word} השבוע", top, least=3, top=True, keep_order=True)
    by_key = {t["key"]: t for t in titles}
    try:
        picks = [k for k in foryou.for_you(person, everything, limit=60)]
        add("מומלץ בשבילך", [by_key[k] for k in picks if k in by_key], keep_order=True)
        last = next((p.get("key") for p in sorted((person.get("progress") or {}).values(), key=lambda p: -p.get("updated", 0))
                     if p.get("key") in by_key and p.get("key") not in foryou.disliked(person)), None)
        if last:
            seen_keys = {p.get("key") for p in (person.get("progress") or {}).values()}
            similar = [by_key[k] for k in foryou.like(by_key[last], titles, skip=seen_keys | foryou.disliked(person))]
            name = (by_key[last].get("meta") or {}).get("name") or by_key[last]["title"]
            add(f"כי צפית ב{name}", similar, keep_order=True)
    except Exception as error:  # Never let a guess break the page.
        print(f"Could not make the personal rows: {error!r}")
    a_year_ago = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 365 * 86400))
    fresh = sorted([t for t in titles if came_out(t) >= a_year_ago], key=lambda t: (came_out(t), t["latest"]), reverse=True)
    add("סדרות חדשות" if series else "סרטים חדשים", fresh, least=3, keep_order=True)
    newest = sorted(titles, key=lambda t: str(t.get("latest") or ""), reverse=True)
    add("עלו לאחרונה לטלגרם", newest, keep_order=True)
    if series:
        on_air = sorted([t for t in titles if (t.get("meta") or {}).get("on_air")], key=lambda t: str(t.get("latest") or ""), reverse=True)
        add("ממשיכות לשדר: פרקים חדשים בדרך", on_air, keep_order=True)
        shows = [t for t in titles if set(t.get("tags") or []) & set(CURRENT_SHELVES) and is_current(t)]
        add("תוכניות שמשודרות עכשיו", sorted(shows, key=lambda t: str(t.get("latest") or ""), reverse=True), keep_order=True)
        short = [t for t in titles if len(t.get("seasons") or []) == 1 and not (t.get("meta") or {}).get("on_air")
                 and ((t.get("meta") or {}).get("rating") or 0) >= 7 and "kids" not in (t.get("tags") or [])]
        add("סדרות קצרות: עונה אחת וזהו", short)
    if not series:
        families: dict[str, list[dict]] = {}
        for t in titles:
            c = (t.get("meta") or {}).get("collection") or {}
            if c.get("id"):
                families.setdefault(c["id"], []).append(t)
        firsts = [min(f, key=lambda t: ((t["meta"]["collection"].get("order") or 999), year_of(t) or 9999))
                  for f in families.values() if len(f) >= 2]
        firsts.sort(key=lambda t: -len(families[t["meta"]["collection"]["id"]]))
        add("סדרות סרטים", firsts, least=1, keep_order=True,
            label={t["key"]: f"{len(families[t['meta']['collection']['id']])} סרטים" for t in firsts})
    rated = sorted([t for t in titles if ((t.get("meta") or {}).get("rating") or 0) >= 7.5], key=lambda t: -t["meta"]["rating"])
    add("הכי מדורגים" if not series else "הכי מדורגות", rated, keep_order=True)
    israeli = [t for t in newest if "israeli" in (t.get("tags") or [])]
    add("תוצרת הארץ", israeli, keep_order=True, more="#/c/israeli")
    family = [t for t in newest if "kids" in (t.get("tags") or [])]
    add("לכל המשפחה", family, keep_order=True, more="#/c/kids")
    if not series:
        quick = sorted([t for t in titles if 60 * 60 <= length_of(t) <= 95 * 60 and "kids" not in (t.get("tags") or [])],
                       key=lambda t: -((t.get("meta") or {}).get("rating") or 0))
        add("פחות משעה וחצי", quick)
        classics = sorted([t for t in titles if 0 < year_of(t) < 2000 and ((t.get("meta") or {}).get("rating") or 0) >= 6.5],
                          key=lambda t: -t["meta"]["rating"])
        add("קלאסיקות", classics)
    by_tag: dict[str, list[dict]] = {}
    for t in newest:
        for tag in t.get("tags") or []:
            by_tag.setdefault(tag, []).append(t)
    order = [g[0] for g in categories.GENRES if g[0] not in ("israeli", "kids")] + [x[0] for x in categories.STUDIOS]
    for sid in sorted(order, key=lambda x: -len(by_tag.get(x, []))):
        members = by_tag.get(sid, [])
        if sid in CURRENT_SHELVES:
            members = [t for t in members if is_current(t)] or members
        add(categories.INFO[sid][0], members, more=f"#/c/{sid}")
    shown = {k for row in rows for k in row["keys"]}
    on_page = [t for t in titles if t["key"] in shown]
    want_posters(on_page)
    fits = [by_key[k] for k in picks if k in by_key]
    with_picture = [t for t in (fits[:12] if len(fits) >= 4 and prefs_of(person)["show_foryou"] else []) + top + fresh + newest if t.get("meta") and t["meta"].get("backdrop") and t["meta"].get("overview")]
    with_picture = list({t["key"]: t for t in with_picture}.values())
    on_page += [t for t in with_picture[:5] if t["key"] not in shown]
    heroes = {t["key"] for t in with_picture[:5]}
    return {"titles": [t if t["key"] in heroes else card(t) for t in on_page], "rows": rows, "heroes": [t["key"] for t in with_picture[:5]],
            "total": len(titles), **reading_status()}


@app.get("/api/shelves")
async def shelves():
    """Every studio, channel and genre shelf that has titles."""
    await library_titles()
    return {"shelves": library_cache.get("shelves") or [], **reading_status()}


@app.get("/api/marvel")
async def marvel(request: Request, order: str = "story"):
    """The Marvel movies and shows in watching order, with the ones the library has."""
    me = state.person(request)
    titles = visible_titles(me, await library_titles())
    entries = categories.marvel_order(titles, order)
    by_key = library_cache["by_key"]
    have = [by_key[e["key"]] for e in entries if e["key"]]
    want_posters(have)
    when = seen_module.times(me)
    for e in entries:
        kind = "series" if e["kind"] == "series" else "movie"
        e["seen_id"] = seen_module.item_id(kind, e["name"], e["year"], e["season"])
        at = seen_module.watched_at(by_key[e["key"]] if e["key"] else None, e["season"], when)
        e["seen"] = seen_module.is_seen(me, e["seen_id"], at)
    return {"entries": entries, "titles": [card(t) for t in have]}


sagas = Sagas(meta)


async def look_for_part(part: dict) -> bool:
    """Search for one movie of a list, by its Hebrew and its English name."""
    if not telegram or not telegram.connected():
        raise ConnectionError("Telegram is away")
    query = part["name"]
    names = [part["en"]] if part["en"] and part["en"].lower() != query.lower() else []
    videos = await search_chats(query, names)
    asked_bots = bool(telegram.bots)
    for q in [query, *names] if telegram.bots else []:
        try:
            videos = unique(videos + await telegram.bots.search(q))
        except Exception as error:
            asked_bots = False
            print(f"The search bots did not answer for {q!r}: {error!r}")
    found.put(query, videos, bots=asked_bots)
    titles = await titles_for(query, videos, names)
    return bool(with_library({"parts": [part]}, titles)[0]["key"])


hunt = Hunt(lambda part: look_for_part(part), lambda: getattr(telegram, "asked_to_wait", 0))


async def saga_page(me: dict, saga: dict) -> dict:
    """A list with what of it is here, if any."""
    everything = with_own_posters((await library_titles()) + (await found_titles())["titles"])
    parts = with_library(saga, everything)
    keys = {p["key"] for p in parts if p["key"]}
    by_key, when = {t["key"]: t for t in reversed(everything) if t["key"] in keys}, seen_module.times(me)
    for p in parts:
        p["seen_id"] = seen_module.item_id("movie", p["en"], p["year"])
        p["seen"] = seen_module.is_seen(me, p["seen_id"], seen_module.watched_at(by_key.get(p["key"]), None, when))
    titles = list({t["key"]: card(t) for t in reversed(everything) if t["key"] in keys}.values())
    return {**{k: saga[k] for k in ("id", "name", "en", "story")}, "parts": parts, "titles": titles, "job": hunt.public(saga["id"])}


@app.post("/api/seen")
async def mark_seen(request: Request):
    """The ✓ on a list to watch in order: seen, here or anywhere else."""
    body = await request.json()
    ident = str(body.get("id") or "")
    if not re.fullmatch(r"(?:movie|series)\|[^|]{1,200}\|\d{0,4}", ident):
        raise HTTPException(400)
    seen_module.mark(state.person(request), ident, bool(body.get("seen")))
    state.save()
    return {"ok": True}


@app.get("/api/saga/ask")
async def saga_ask(request: Request, q: str):
    """The list of movies a search asks for ("סדרת הסרטים של מהיר ועצבני"). how: "list" when a list
    was clearly asked for, "maybe" when it could be a name too, "" when only a name was typed."""
    me = state.person(request)
    name, how = sagas_module.read(q)
    if not name or prefs_of(me)["kids_only"]:
        return {"name": name, "how": how, "saga": None}
    if how and sagas_module.is_marvel(name):
        return {"name": name, "how": how, "marvel": True, "saga": None}

    async def look():
        # "סדר הצפייה בהארי פוטר": the first letter may be "in" and not part of the name.
        for n in [name] + ([name[1:]] if how == "list" and name[0] == "ב" and len(name) > 3 else []):
            lists = await sagas.find(n, await other_names(n), sure=how == "list")
            if lists:
                return lists
        return []

    try:  # Goes on by itself when it is slow, so the next time it is known.
        lists = await asyncio.wait_for(asyncio.shield(asyncio.ensure_future(look())), 9 if how else 4)
    except Exception as error:
        print(f"[saga] {q!r}: {error!r}")
        return {"name": name, "how": how, "saga": None}
    if not lists:
        return {"name": name, "how": how, "saga": None}
    if how:
        me["recent"] = [q.strip()] + [r for r in me["recent"] if r.lower() != q.strip().lower()][:19]
        state.save()
    return {"name": name, "how": how, "saga": await saga_page(me, lists[0]),
            "others": [{"id": s["id"], "name": s["name"], "count": len(s["parts"])} for s in lists[1:]]}


async def saga_of(me: dict, ident: int) -> dict:
    if prefs_of(me)["kids_only"]:
        raise HTTPException(404)
    try:
        saga = await sagas.saga(ident)
    except Exception as error:
        print(f"[saga] {ident}: {error!r}")
        raise HTTPException(502)
    if not saga:
        raise HTTPException(404)
    return saga


@app.get("/api/saga/{ident}")
async def get_saga(request: Request, ident: int):
    me = state.person(request)
    return await saga_page(me, await saga_of(me, ident))


@app.post("/api/saga/{ident}/search")
async def search_saga(request: Request, ident: int):
    """Search Telegram for every movie of the list that is not here."""
    me = state.person(request)
    saga = await saga_of(me, ident)
    if not telegram or not telegram.connected():
        return JSONResponse({"error": "offline"}, status_code=503)
    missing = [p for p in (await saga_page(me, saga))["parts"] if p["out"] and not p["key"]]
    if missing:
        hunt.start(saga, missing)
    return await saga_page(me, saga)


async def any_title(key: str, name: str = "") -> dict | None:
    """A title of the library, or one that only a search found."""
    await library_titles()
    title = library_title(key, name)
    if title is None:
        title = next((t for t in (await found_titles())["titles"] if t["key"] == key), None)
        # A search found it, but the library has the same show (by its metadata) in full.
        ident = ((title or {}).get("meta") or {}).get("id")
        if ident:
            title = next((t for t in library_cache["titles"]
                          if (t.get("meta") or {}).get("id") == ident and t["kind"] == title["kind"]), title)
    return title


@app.get("/api/title")
async def one_title(key: str, name: str = ""):
    """A whole title (seasons, episodes, versions), from the library or an earlier search."""
    title = await any_title(key, name)
    if title is None:
        raise HTTPException(404)
    collection = ((title.get("meta") or {}).get("collection") or {}).get("id")
    if not collection:
        return title
    # The other movies of the same series of movies, in the order they came out.
    family = [
        t for t in library_cache["titles"]
        if ((t.get("meta") or {}).get("collection") or {}).get("id") == collection
    ]
    family.sort(key=lambda t: ((t["meta"]["collection"].get("order") or 999), (t.get("meta") or {}).get("year") or t.get("year") or 9999))
    return {**title, "collection": {**title["meta"]["collection"], "titles": [card(t) for t in family]}}


@app.get("/api/title/extras")
async def title_extras(key: str, season: int = 0):
    """What the title page adds once it is open: who plays, and the season's episodes by name."""
    await library_titles()
    t = library_title(key, "") or next((t for t in (await found_titles())["titles"] if t["key"] == key), None)
    m = (t or {}).get("meta") or {}
    if not m.get("id"):
        return {"cast": [], "episodes": {}}
    episodes = {}
    if t["kind"] == "series" and season:
        cast, episodes = await asyncio.gather(meta.cast(m["id"]), meta.episodes(m["id"], season, bool(m.get("on_air"))))
    else:
        cast = await meta.cast(m["id"])
    return {"cast": cast, "episodes": episodes}


def note_on(person: dict, key: str, t: dict | None = None) -> str:
    """The profile's own note on a title, by any key the title had."""
    notes = person.get("notes") or {}
    if not notes:
        return ""
    t = t or library_title(key) or {}
    return next((notes[k]["text"] for k in (key, t.get("key"), *(t.get("aliases") or [])) if k in notes), "")


@app.get("/api/title/mine")
async def title_mine(request: Request, key: str, name: str = ""):
    """What the title page adds about the people of the house: this profile's own note, and how far
    each of the others watched (those who let it be seen)."""
    me, my_id = state.person(request), state.profile_id(request)
    t = await any_title(key, name)
    others = []
    for p in state.data["profiles"] if t else []:
        person = (state.data["people"] or {}).get(p["id"])
        if p["id"] == my_id or not person or not prefs_of(person)["show_seen"]:
            continue
        far = seen_module.how_far(person, t)
        if far is not None:
            others.append({"id": p["id"], **far})
    return {"note": note_on(me, key, t), "seen_by": others}


@app.post("/api/note")
async def save_note(request: Request):
    """A few words of the profile's own on a title. Empty: the note is taken off."""
    body = await request.json()
    if not isinstance(body, dict) or not body.get("key"):
        raise HTTPException(400)
    me, key = state.person(request), str(body["key"])[:300]
    text = str(body.get("text") or "").strip()[:300]
    t = await any_title(key) or {}
    notes = me.setdefault("notes", {})
    for k in (key, t.get("key"), *(t.get("aliases") or [])):
        notes.pop(k, None)
    if text:
        notes[t.get("key") or key] = {"text": text, "at": time.time()}
        for old in list(notes)[:-2000]:
            del notes[old]
    state.save()
    return {"note": text}


more_checked: dict[str, float] = {}


@app.get("/api/title/more")
async def more_of_title(key: str):
    """Opening a show also looks in all the channels for its other episodes: the library reads
    big channels from the newest post back, so older episodes may not be in yet."""
    await library_titles()
    t = library_cache["by_key"].get(key)
    if not t or t["kind"] != "series" or not telegram or not telegram.connected():
        return {"added": 0}
    if time.time() - more_checked.get(key, 0) < 30 * 60:
        return {"added": 0}
    more_checked[key] = time.time()
    m = t.get("meta") or {}
    names = list(dict.fromkeys(n for n in (t["title"], m.get("name"), m.get("original")) if n))
    new: dict[str, dict] = {}
    everything, deep = search_words(names[0], names[1:])
    try:
        found_videos = await telegram.search_many(everything, list(dict.fromkeys(deep + names)))
    except Exception:
        found_videos = []
    for v in found_videos:
        vid = str(v["id"])
        if vid.split(":")[0] in catalog.chats and vid not in catalog.videos and any(relevant(n, v) for n in names):
            new[vid] = v
    if not new:
        return {"added": 0}
    catalog.add(list(new.values()))
    await _rebuild_titles()
    return {"added": len(new), "title": library_cache["by_key"].get(key)}


def title_of_video(vid: str) -> dict | None:
    key = (library_cache.get("by_video") or {}).get(vid)
    if key and library_title(key):
        return library_title(key)
    for t in (library_cache.get("by_key") or {}).values():
        if vid in video_ids(t, set()):
            return t
    return None


def names_of(t: dict) -> list[str]:
    m = t.get("meta") or {}
    return list(dict.fromkeys(n for n in (m.get("original"), m.get("name_en"), t["title"], m.get("name")) if n))


async def add_found(videos: list[dict], names: list[str]) -> int:
    """Videos found by a search that belong in the library (they are in its chats)."""
    new = {}
    for v in videos:
        vid = str(v["id"])
        if vid.split(":")[0] in catalog.chats and vid not in catalog.videos and any(relevant(n, v) for n in names):
            new[vid] = v
    if new:
        catalog.add(list(new.values()))
        await _rebuild_titles()
    return len(new)


class ShowLibrary:
    """What filling in shows (complete.py) may do in the app."""
    searched_at = 0.0  # A person searched: the Mac's own searches wait a little.

    def shows(self) -> list[dict]:
        return [t for t in library_cache.get("titles") or [] if t["kind"] == "series"]

    def show(self, key: str) -> dict | None:
        t = library_title(key)
        return t if t and t["kind"] == "series" else None

    def ready(self) -> bool:
        return bool(telegram and telegram.connected() and library_cache.get("titles"))

    def busy(self) -> bool:
        return time.time() - self.searched_at < 60

    def first(self) -> list[str]:
        """The shows people watch now, the latest first, and then those on their lists."""
        people = list((state.data.get("people") or {}).values())
        progress = sorted((p for person in people for p in (person.get("progress") or {}).values() if p.get("key")), key=lambda p: -p.get("updated", 0))
        return list(dict.fromkeys([p["key"] for p in progress] + [m["key"] for person in people for m in person.get("mylist") or []]))

    def taken(self) -> set:
        return {*catalog.videos, *catalog.hidden, *(state.data.get("gone_videos") or []), *(state.data.get("bad_videos") or [])}

    async def refresh(self, m: dict) -> list[str]:
        before = meta.version
        names = await meta.show_facts(m["id"])
        if meta.version != before:
            await _rebuild_titles()
        return names

    async def search(self, asked, deep, chats, wait):
        return await telegram.search_many(asked, deep, chats=chats, wait=wait)

    def wait_asked(self) -> int:
        return getattr(telegram, "asked_to_wait", 0)

    async def bots(self, query: str):
        return await telegram.bots.search(query, pages=6, minutes=5) if telegram.bots else None

    async def add(self, videos: list[dict], names: list[str] = ()):
        """Those marked for a show, and any other video of its name that is in the library's chats."""
        new = {str(v["id"]): v for v in videos if v.get("show") or (
            str(v["id"]).split(":")[0] in catalog.chats and any(relevant(n, v) for n in names))}
        if new:
            catalog.add(list(new.values()))
            await _rebuild_titles()


completer = Completer(DATA / "complete.json", ShowLibrary())


async def keep_completing():
    await asyncio.sleep(90)  # First the library itself.
    await completer.keep_going()


@app.get("/api/title/complete")
async def completion_of(key: str):
    """What a show has out of what TMDB says there is, and whether it is being looked for now."""
    t = await any_title(key)
    if not t or t["kind"] != "series":
        raise HTTPException(404)
    return {**completer.status(t), "title": t}


async def into_library(t: dict) -> dict | None:
    """A show that only a search found (in a bot, or a chat the library does not read) joins the
    library with the episodes it has, so the ones it lacks can be looked for."""
    whole = {v["id"]: v for v in found.videos()}
    rows = []
    for s in t["seasons"]:
        for e in s["episodes"]:
            for v in e["versions"]:
                if v["id"] in catalog.videos or v["id"] in catalog.hidden:
                    continue
                # Not posted now: such an episode is no news.
                rows.append({**whole.get(v["id"], v), "date": None,
                             "show": {"key": t["key"].split("~")[0], "title": t["title"], "season": s["season"], "episode": e["episode"]}})
    if rows:
        catalog.add(rows)
        await _rebuild_titles()
    by_video = library_cache.get("by_video") or {}
    return next((library_title(by_video[v]) for v in video_ids(t["seasons"], set()) if v in by_video), None)


@app.post("/api/title/complete")
async def complete_now(request: Request):
    """The button "seasons or episodes missing?": this show is checked before all the others."""
    key = str((await request.json()).get("key") or "")
    t = await any_title(key)
    if not t or t["kind"] != "series":
        raise HTTPException(404)
    if not telegram or not telegram.connected():
        raise HTTPException(503)
    if not library_title(t["key"]):
        t = await into_library(t)
        if not t:
            raise HTTPException(404)
    completer.ask(t["key"])
    return {**completer.status(t), "key": t["key"]}


@app.get("/api/complete")
async def completion_overview(request: Request):
    return completer.overview(visible_titles(state.person(request), await library_titles()))


async def video_exists(vid: str) -> bool | None:
    """Whether a video's post is still on Telegram (None: could not tell now)."""
    if telegram.bots and telegram.bots.is_bot_result(vid):
        return None
    try:
        await telegram.message(vid, refresh=True)
        return True
    except KeyError:  # Telegram answered: no such post (or no file in it).
        return False
    except Exception:  # Could not ask (no connection, a chat it cannot reach now): not known.
        return None


@app.get("/api/video/{vid}/exists")
async def exists_now(vid: str):
    """Whether a video that will not play is still on Telegram (a quick look, before converting)."""
    if not telegram or not telegram.connected() or downloads.path(vid):
        return {"exists": None}
    return {"exists": await video_exists(vid)}


@app.get("/api/alternative/{vid}")
async def alternative(request: Request, vid: str, bad: int = 0):
    """A video that will not play: if its post was deleted it leaves the library, and another
    copy of the same episode or movie is offered (checked to be there), else one found anew."""
    await library_titles()
    t = title_of_video(vid)
    exists = await video_exists(vid) if telegram and telegram.connected() else None
    if exists is False:
        forget_video(vid)
        print(f"[gone] {vid} was deleted from Telegram; taken out of the library")
    if bad:
        state.data["bad_videos"] = ([v for v in state.data.get("bad_videos") or [] if v != vid] + [vid])[-500:]
        state.save()
    if bad and vid in catalog.videos and vid.startswith("bot~"):
        forget_video(vid)  # The bot no longer sends it: the episode is missing again, and looked for.
    if not t:
        return {"exists": exists, "alt": None}
    v = await another_copy(vid, t)
    if v and exists is False:
        use_instead(vid, v["id"])
    return {"exists": exists, "alt": v["id"], "label": " · ".join(x for x in [v.get("quality"), v.get("chat")] if x)} if v else {"exists": exists, "alt": None}


async def another_copy(vid: str, t: dict) -> dict | None:
    """Another video of the same movie or episode that is still on Telegram: one the library has,
    else one found by searching again. t: the title as it was with that video in it."""
    skip = {vid, *(state.data.get("bad_videos") or [])}
    versions, season, episode = [], None, None
    if t["kind"] == "movie":
        versions = list(t.get("versions") or [])
    else:
        place = next(((s["season"], e) for s in t.get("seasons") or [] for e in s["episodes"] if any(v["id"] == vid for v in e["versions"])), None)
        if not place:
            return None  # One of the show's extra files: which episode it is, is not known.
        season, episode, versions = place[0], place[1]["episode"], list(place[1]["versions"])
    for v in [v for v in versions if v["id"] not in skip][:4]:
        if await video_exists(v["id"]) is not False:
            return v
        forget_video(v["id"])
    # None left in the library: look again in the chats.
    if not telegram or not telegram.connected():
        return None
    names = names_of(t)
    if season is not None:
        asked = [f"{n} S{season:02d}E{episode:02d}" if not re.search(r"[\u0590-\u05ff]", n) else f"{n} עונה {season} פרק {episode}" for n in names[:3]]
    else:
        asked = names[:3]
    try:
        found_videos = await telegram.search_many(asked, asked[:2])
    except Exception:
        found_videos = []
    await add_found(found_videos, names)
    fresh = library_title(t["key"]) or t
    if t["kind"] == "movie":
        candidates = list(fresh.get("versions") or [])
    else:
        candidates = [v for s in fresh.get("seasons") or [] if s["season"] == season for e in s["episodes"] if e["episode"] == episode for v in e["versions"]]
    for v in [v for v in candidates if v["id"] not in skip][:3]:
        if await video_exists(v["id"]) is not False:
            return v
    return None


def use_instead(old: str, new: str):
    """Everyone in the middle of a deleted video goes on from the same place in its other copy."""
    for person in (state.data.get("people") or {}).values():
        progress = person.get("progress") or {}
        if old in progress:
            p = progress.pop(old)
            if new not in progress:
                progress[new] = {**p, "id": new}
        for p in progress.values():
            if p.get("next") == old:
                p["next"] = new
        watched = person.get("watched") or {}
        if old in watched:
            watched[new] = watched.pop(old)
    state.save()


def forget_video(vid: str):
    """A video deleted from Telegram: out of the library and of every search remembered."""
    catalog.remove(vid)
    found.drop(vid)
    gone = state.data.setdefault("gone_videos", [])
    if vid not in gone:
        gone.append(vid)
        del gone[:-2000]
        state.save()


gone_checked = {"at": 0.0, "running": False}


async def check_ahead():
    """Beside the reading of the channels, which does not wait for it."""
    try:
        await check_gone_videos()
    except Exception as error:
        print(f"Could not check for deleted videos: {error!r}")


def about_to_watch() -> list[str]:
    """The videos people will most likely press next, over all profiles: what they are in the
    middle of and what follows it, then the movies and the next episodes on their lists."""
    going, saved = [], []
    for person in (state.data.get("people") or {}).values():
        when = seen_module.times(person)
        for p in sorted((person.get("progress") or {}).values(), key=lambda p: -p.get("updated", 0))[:30]:
            going += [p["id"], p.get("next")]
        for m in (person.get("mylist") or [])[:60]:
            t = library_title(m["key"], m.get("title") or "")
            if not t:
                continue
            if t["kind"] == "movie":
                saved += [v["id"] for v in t["versions"][:1]]
            else:
                episodes = [e for s in t.get("seasons") or [] for e in s["episodes"]]
                saved += [e["versions"][0]["id"] for e in episodes if not any(v["id"] in when for v in e["versions"])][:2]
    return [i for i in dict.fromkeys(going[:120] + saved) if i and i in catalog.videos][:200]


async def check_gone_videos(pause: float = 1.0) -> dict | None:
    """Once a day, before anyone presses play: are the videos people are about to watch still on
    Telegram? A deleted one leaves the library, and another copy of it takes its place."""
    if gone_checked["running"] or time.time() - gone_checked["at"] < 24 * 3600 or not telegram or not telegram.connected():
        return None
    gone_checked.update(at=time.time(), running=True)
    result = {"at": time.time(), "looked": 0, "gone": 0, "replaced": 0}
    try:
        await library_titles()
        for vid in about_to_watch():
            if vid not in catalog.videos:
                continue  # Left while another copy was looked for.
            t = title_of_video(vid)
            exists = await video_exists(vid)
            result["looked"] += exists is not None
            if exists is False:
                forget_video(vid)
                await _rebuild_titles()
                result["gone"] += 1
                other = await another_copy(vid, t) if t else None
                if other:
                    use_instead(vid, other["id"])
                    result["replaced"] += 1
                print(f"[gone] {(t or {}).get('title')!r} {vid} was deleted from Telegram; " + (f"{other['id']} instead" if other else "no other copy"))
                await asyncio.sleep(3 * pause)
            await asyncio.sleep(pause)
        state.data["checked_ahead"] = result
        state.save()
    finally:
        gone_checked["running"] = False
    return result


@app.get("/api/push")
async def push_status(request: Request):
    pid = state.profile_id(request)
    if not push.available:
        return {"available": False}
    return {"available": True, "key": push.public_key(), "count": len((state.data.get("push") or {}).get(pid) or [])}


@app.post("/api/push")
async def push_subscribe(request: Request):
    """A phone of this profile turned notifications on."""
    body = await request.json()
    sub = body.get("subscription") or {}
    endpoint = str(sub.get("endpoint") or "")
    if not endpoint.startswith("https://") or not isinstance(sub.get("keys"), dict):
        raise HTTPException(400)
    pid = state.profile_id(request)
    subs = [s for s in (state.data.setdefault("push", {}).get(pid) or []) if s.get("endpoint") != endpoint]
    state.data["push"][pid] = (subs + [{"endpoint": endpoint, "keys": sub["keys"]}])[-10:]
    state.save()
    if body.get("test") and push.available:
        arrived = await asyncio.get_running_loop().run_in_executor(None, push.send, sub, {  # Fails aloud: the phone says it did not work.
            "title": "Shay's Time 🍿", "body": "מעולה! מעכשיו תקבלו כאן התראה על פרק חדש בסדרות שברשימה שלכם ועל המלצות שישלחו לכם.", "url": "/#/"})
        if not arrived:
            raise HTTPException(502)
    return {"ok": True}


@app.delete("/api/push")
async def push_unsubscribe(request: Request):
    endpoint = str((await request.json()).get("endpoint") or "")
    pid = state.profile_id(request)
    subs = state.data.setdefault("push", {})
    subs[pid] = [s for s in subs.get(pid) or [] if s.get("endpoint") != endpoint]
    state.save()
    # Another profile on the same phone may still want them.
    return {"ok": True, "used": any(s.get("endpoint") == endpoint for each in subs.values() for s in each)}


@app.get("/api/suggest")
async def suggest(q: str):
    """Titles in the library or found before whose name has what is typed, at once."""
    want = compact(q)
    if len(want) < 2:
        return {"titles": []}
    seen, out = set(), []
    for t in await library_titles() + (await found_titles())["titles"]:
        names = [t["title"], (t.get("meta") or {}).get("name")]
        if t["key"] not in seen and any(want in compact(n or "") for n in names):
            seen.add(t["key"])
            out.append(card(t))
            if len(out) >= 8:
                break
    return {"titles": out, "maybe": None if out else await did_you_mean(q)}


@app.get("/api/settings")
async def get_settings(request: Request):
    address = f"http://{tvlibrary.lan_address() or 'localhost'}:{os.environ.get('PORT', '8080')}/?tv=1"
    if await owner_access(request) != "open":
        return {"tv": {"app_address": address}}
    jellyfin = downloads.jellyfin
    return {
        "tmdb": bool(meta.tmdb_key),
        "tv": {**tv_settings(), "files": tv_status["files"], "error": tv_status["error"],
               "folder": str(downloads.new_folder()), "jellyfin": bool(jellyfin and jellyfin.enabled),
               "jellyfin_address": f"http://{tvlibrary.lan_address() or 'localhost'}:8096",
               "app_address": address},
    }


@app.post("/api/settings/tv")
async def save_tv_settings(request: Request):
    """Turns the library for the TV apps on or off, and the address they play from."""
    body = await request.json()
    saved = state.data.setdefault("tv", {})
    if "enabled" in body:
        saved["enabled"] = bool(body["enabled"])
    if "base" in body:
        base = str(body.get("base") or "").strip().rstrip("/")
        if base and not re.fullmatch(r"https?://[A-Za-z0-9.\-\[\]:]+", base):
            return JSONResponse({"error": "address"}, status_code=400)
        saved["base"] = base
    state.save()
    if saved.get("enabled", True):
        asyncio.create_task(export_tv_library(force=True))
    else:
        folder = downloads.new_folder()
        await asyncio.get_running_loop().run_in_executor(None, tvlibrary.write, folder, {}, DATA / "tv-library.json")
        tv_status.update(version=None, files=0)
    return await get_settings(request)


@app.post("/api/settings")
async def save_settings(request: Request):
    """The TMDB key, pasted on the Settings page. Checked with TMDB before it is kept; then
    every poster and description is looked up again, in Hebrew."""
    body = await request.json()
    key = str(body.get("tmdb_key") or "").strip()
    if not re.fullmatch(r"[0-9a-f]{32}", key):
        return JSONResponse({"error": "format"}, status_code=400)
    try:
        answer = await meta.http.get("https://api.themoviedb.org/3/configuration", params={"api_key": key})
    except Exception:
        return JSONResponse({"error": "network"}, status_code=502)
    if answer.status_code != 200:
        return JSONResponse({"error": "rejected"}, status_code=400)
    state.data["tmdb_key"] = key
    state.save()
    meta.tmdb_key = key
    meta.cache = {}
    meta.dirty = True
    meta.save()
    return {"tmdb": True}


def profile_name(request: Request) -> str:
    me_id = state.profile_id(request)
    return next((p["name"] for p in state.data["profiles"] if p["id"] == me_id), "מישהו")


owner_cache: dict[str, object] = {"login": "", "at": 0.0}


async def is_owner(request: Request) -> bool:
    """Is this the owner himself? Recognized by his Tailscale account: the Tailscale app on the
    Mac (tailscale serve) tells who is asking, and only requests that came through it, from this
    Mac itself, are believed. Anyone else, or the owner at home on the plain address, is asked
    in Telegram as before."""
    login = (request.headers.get("tailscale-user-login") or "").strip().lower()
    client = request.client.host if request.client else ""
    if not login or client not in ("127.0.0.1", "::1"):
        return False
    if not owner_cache["login"] or time.time() - float(owner_cache["at"]) > 3600:
        owner_cache.update(login=await invite_owner_login(), at=time.time())
    return bool(owner_cache["login"]) and login == owner_cache["login"]


def at_the_mac(request: Request) -> bool:
    """Someone at the Mac itself: localhost, and not through tailscale serve."""
    client = request.client.host if request.client else ""
    return client in ("127.0.0.1", "::1") and not any(h in request.headers for h in ("tailscale-user-login", "x-forwarded-for", "x-forwarded-host"))


async def may_restore(request: Request) -> bool:
    """Shay (by his Tailscale account, or by his code), or someone at the Mac itself."""
    return at_the_mac(request) or owner_lock.opened(request.cookies.get(owner_module.COOKIE)) or await is_owner(request)


def owner_profile() -> str:
    return state.data["profiles"][0]["id"] if state.data.get("profiles") else "p1"


async def owner_access(request: Request) -> str:
    """"open": the owner's settings are his to use here; "locked": after the code; "": not his profile."""
    if (request.headers.get("x-profile") or request.query_params.get("profile")) != owner_profile():
        return ""
    if at_the_mac(request) or owner_lock.opened(request.cookies.get(owner_module.COOKIE)):
        return "open"
    login = (request.headers.get("tailscale-user-login") or "").strip()
    if login and not await is_owner(request) and owner_cache["login"]:
        return ""  # Another person's Tailscale account.
    return "locked" if owner_lock.locked else "open"


def remember_owner(request: Request, token: str) -> JSONResponse:
    response = JSONResponse({"ok": True})
    response.set_cookie(owner_module.COOKIE, token, max_age=365 * 86400, httponly=True, samesite="lax")
    return response


@app.get("/api/owner")
async def owner_status(request: Request):
    return {"access": await owner_access(request), "code": owner_lock.locked}


@app.post("/api/owner")
async def set_owner_code(request: Request):
    """The owner's own code (only someone already let in gets here)."""
    try:
        token = await asyncio.get_running_loop().run_in_executor(None, owner_lock.set, str((await request.json()).get("code") or ""))
    except (ValueError, AttributeError):
        raise HTTPException(400)
    return remember_owner(request, token)


@app.delete("/api/owner")
async def clear_owner_code():
    owner_lock.clear()
    return {"ok": True}


@app.post("/api/owner/unlock")
async def unlock_owner(request: Request):
    body = await request.json()
    if await owner_access(request) != "locked" or not isinstance(body, dict):
        raise HTTPException(403)
    if owner_lock.wait():
        return JSONResponse({"error": str(owner_lock.wait())}, status_code=429)
    token = await asyncio.get_running_loop().run_in_executor(None, owner_lock.unlock, str(body.get("code") or ""))
    if not token:
        return JSONResponse({"error": "code"}, status_code=400)
    return remember_owner(request, token)


def mac_status() -> dict:
    parts = [
        {"id": "downloads", "name": "הורדות במק", "size": downloads._used()},
        {"id": "backups", "name": "גיבויים", "size": mac.folder_size(DATA / "backups")},
        {"id": "library", "name": "הספרייה וההגדרות", "size": sum(mac.folder_size(DATA / n) for n in ("library.db", "state.json", "searches.json", "bot_files.json"))},
        {"id": "pictures", "name": "פוסטרים ותמונות", "size": mac.folder_size(POSTERS) + mac.folder_size(DATA / "avatars")},
        {"id": "warm", "name": "פרקים שהוכנו מראש", "size": warm.size(), "clean": True},
        {"id": "converting", "name": "המרות לאייפון", "size": mac.folder_size(transcoder.work), "clean": True},
        {"id": "frames", "name": "תמונות תצוגה מקדימה", "size": mac.folder_size(FRAMES), "clean": True},
        {"id": "log", "name": "יומן פעולות", "size": mac.folder_size(DATA / "background.log"), "clean": True},
    ]
    here = mac.disk(DATA)
    other = None
    folder = downloads.new_folder()
    try:
        if downloads.folder_available(folder) and folder.stat().st_dev != DATA.stat().st_dev:
            other = {**(mac.disk(folder) or {}), "path": str(folder)}
    except OSError:
        pass
    return {
        "disk": here, "downloads_disk": other, "parts": parts, "low": mac.LOW,
        "telegram": bool(telegram and telegram.connected()),
        "uptime": time.time() - mac.STARTED,
        "problems": watch.problems(),
        "auto_clean": auto_clean if auto_clean["at"] else None,
        "warming": len(warm.jobs),
        "ahead": state.data.get("checked_ahead"),
    }


@app.get("/api/mac")
async def get_mac_status():
    return await asyncio.get_running_loop().run_in_executor(None, mac_status)


@app.post("/api/mac/clean")
async def clean_mac_now():
    loop = asyncio.get_running_loop()
    freed = await loop.run_in_executor(None, clean_mac)
    return {"freed": freed, **(await loop.run_in_executor(None, mac_status))}


@app.get("/api/mac/update")
async def update_status():
    return await asyncio.get_running_loop().run_in_executor(None, updater.status)


@app.post("/api/mac/update")
async def update_now(request: Request):
    """{"on": true/false}: install new versions by itself or not. {}: look now, and install."""
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(400)
    if "on" in body:
        state.data["auto_update"] = bool(body["on"])
        state.save()
        return await update_status()
    started = await asyncio.get_running_loop().run_in_executor(None, lambda: updater.turn(now=True))
    return {**(await update_status()), "started": started}


@app.get("/api/backups")
async def list_backups(request: Request):
    items = await asyncio.get_running_loop().run_in_executor(None, backups.list)
    return {"backups": items, "may_restore": await may_restore(request),
            "problems": watch.problems()}


@app.post("/api/backups")
async def backup_now():
    name = await asyncio.get_running_loop().run_in_executor(None, lambda: backups.make("manual"))
    if not name:
        return JSONResponse({"error": "failed"}, status_code=500)
    return {"ok": True, "name": name}


@app.post("/api/backups/restore")
async def restore_backup(request: Request):
    if not await may_restore(request):
        raise HTTPException(403)
    name = str((await request.json()).get("name") or "")
    if not await asyncio.get_running_loop().run_in_executor(None, backups.restore, name):
        raise HTTPException(404)
    catalog.version += 1
    library_cache["version"] = None  # Corrections as they were then.
    await _rebuild_titles()
    return {"ok": True}


async def invite_owner_login() -> str:
    from .invites import owner_login
    return await owner_login()


async def invites_answer(request: Request) -> dict:
    return invites.public(owner=await is_owner(request))


@app.get("/api/invites")
async def list_invites(request: Request):
    invites.remember_host(request.headers.get("host", ""))
    return await invites_answer(request)


@app.post("/api/invites")
async def ask_invite(request: Request):
    """Asks the owner, in Telegram, to let a friend in. Nothing is shared until the owner says
    yes; when the owner asks himself, it is shared at once."""
    invites.remember_host(request.headers.get("host", ""))
    body = await request.json()
    try:
        await invites.request_invite(str(body.get("email") or ""), profile_name(request), owner=await is_owner(request))
    except ValueError as error:
        return JSONResponse({"error": str(error)}, status_code=400)
    except InviteError as error:
        return JSONResponse({"error": "telegram", "message": str(error)}, status_code=503)
    return await invites_answer(request)


@app.post("/api/invites/key")
async def ask_tailscale_key(request: Request):
    """The Tailscale key, pasted once. Kept only after the owner approves it (in Telegram, or
    at once when he pasted it himself)."""
    invites.remember_host(request.headers.get("host", ""))
    body = await request.json()
    try:
        await invites.request_key(str(body.get("key") or ""), profile_name(request), owner=await is_owner(request))
    except ValueError as error:
        return JSONResponse({"error": str(error)}, status_code=400)
    except InviteError as error:
        return JSONResponse({"error": "telegram", "message": str(error)}, status_code=503)
    return await invites_answer(request)


@app.post("/api/invites/{item_id}/answer")
async def answer_invite(request: Request, item_id: str):
    """The owner's yes or no from the app."""
    if not await is_owner(request):
        raise HTTPException(403)
    yes = bool((await request.json()).get("yes"))
    if not await invites.answer_in_app(item_id, yes):
        raise HTTPException(404)
    return await invites_answer(request)


@app.get("/api/invites/shares")
async def list_shares(request: Request):
    """Who the Mac is shared with, for the owner only."""
    if not await is_owner(request):
        raise HTTPException(403)
    if not invites.key:
        return {"shares": [], "ready": False}
    try:
        return {"shares": await invites.tailscale.shares(invites.key, invites.host), "ready": True}
    except InviteError as error:
        return JSONResponse({"error": "tailscale", "message": str(error)}, status_code=502)


@app.delete("/api/invites/shares/{invite_id}")
async def revoke_share(request: Request, invite_id: str):
    if not await is_owner(request):
        raise HTTPException(403)
    try:
        await invites.tailscale.revoke(invites.key, invite_id)
    except InviteError as error:
        return JSONResponse({"error": "tailscale", "message": str(error)}, status_code=502)
    return {"ok": True}


@app.delete("/api/invites/{item_id}")
async def cancel_invite(request: Request, item_id: str, remove: int = 0):
    """Cancel a request that waits, or with remove=1 take it off the list (any request)."""
    if remove:
        invites.remove(item_id)
    else:
        invites.cancel(item_id)
    return await invites_answer(request)


@app.delete("/api/invites")
async def clear_invites(request: Request):
    """Empty the list of requests, to start again."""
    invites.remove()
    return await invites_answer(request)


@app.get("/api/channels")
async def list_channels():
    """The channels and groups the library reads, with how many videos each gave."""
    await library_titles()
    counts: dict[str, int] = {}
    for vid in list(catalog.videos):
        peer = vid.split(":")[0]
        counts[peer] = counts.get(peer, 0) + 1
    titles_of: dict[str, int] = {}
    latest: dict[str, str] = {}
    for t in library_cache.get("titles") or []:
        for chat in t.get("sources") or []:
            titles_of[chat] = titles_of.get(chat, 0) + 1
            latest[chat] = max(latest.get(chat, ""), str(t.get("latest") or ""))
    favorites = set(state.data.get("fav_chats") or [])
    chats = [{"peer": peer, "name": c["name"], "videos": counts.get(peer, 0), "complete": c["complete"],
              "titles": titles_of.get(c["name"], 0), "latest": latest.get(c["name"], ""),
              "read": catalog.read_share(peer), "fav": peer in favorites}
             for peer, c in catalog.chats.items() if peer not in catalog.dropped]
    chats.sort(key=lambda c: -c["videos"])
    removed = [{"peer": peer, "name": (catalog.chats.get(peer) or d).get("name") or peer, "videos": counts.get(peer, 0)}
               for peer, d in sorted(catalog.dropped.items(), key=lambda item: -item[1].get("at", 0))]
    return {"chats": chats, "removed": removed}


@app.post("/api/channels/remove")
async def remove_channel(request: Request):
    """A channel that has nothing to do with the app is taken out of it, for everyone: it is not
    read or searched any more, and what only it has is not shown. Nothing changes in Telegram, and
    on=false brings it back with all that was read from it."""
    body = await request.json()
    peer, on = str(body.get("peer") or ""), body.get("on", True)
    if peer not in (catalog.chats if on else catalog.dropped):
        raise HTTPException(404)
    if on:
        catalog.dropped[peer] = {"name": catalog.chats[peer]["name"], "at": time.time()}
        state.data["fav_chats"] = [p for p in state.data.get("fav_chats") or [] if p != peer]
    else:
        del catalog.dropped[peer]
    state.save()
    catalog.version += 1
    found_cache["version"] = None
    if not on:
        library_wake().set()  # What was posted there meanwhile.
    await _rebuild_titles()
    return {"removed": on}


@app.post("/api/channels/fav")
async def favorite_channel(request: Request):
    """A channel marked as a favorite: read first, and its whole history quickly."""
    body = await request.json()
    peer = str(body.get("peer") or "")
    if peer not in catalog.chats or peer in catalog.dropped:
        raise HTTPException(404)
    favorites = [p for p in state.data.get("fav_chats") or [] if p != peer]
    if body.get("on", True):
        favorites.insert(0, peer)
    state.data["fav_chats"] = favorites[:20]
    state.save()
    library_wake().set()
    return {"fav": peer in favorites}


CHAT_PICTURES = DATA / "chatpics"
chat_picture_failed: dict[str, float] = {}


@app.get("/chatpic/{peer}")
async def chat_picture(peer: str):
    """A channel's or group's picture from Telegram, kept on the Mac after the first time."""
    if not re.fullmatch(r"-?\d{1,20}", peer) or peer not in catalog.chats:
        raise HTTPException(404)
    path = CHAT_PICTURES / f"{peer}.jpg"
    if not path.is_file():
        if time.time() - chat_picture_failed.get(peer, 0) < 6 * 3600 or not telegram.connected():
            raise HTTPException(404)
        chat_picture_failed[peer] = time.time()
        try:
            CHAT_PICTURES.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(f"{peer}.{os.getpid()}-{time.monotonic_ns()}.tmp.jpg")
            saved = await asyncio.wait_for(telegram.client.download_profile_photo(int(peer), file=str(tmp), download_big=False), 15)
            if not saved or not tmp.is_file():
                raise HTTPException(404)
            os.replace(tmp, path)
        except HTTPException:
            raise
        except Exception as error:  # No picture, not reachable, or not connected: a letter is shown instead.
            print(f"No picture for chat {peer}: {error!r}")
            raise HTTPException(404)
        chat_picture_failed.pop(peer, None)
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "max-age=86400"})


@app.get("/api/channels/{peer}/check")
async def check_channel(peer: str):
    """Why posts of one channel are or are not in the library."""
    if not re.fullmatch(r"-?\d{1,20}", peer):
        raise HTTPException(400)
    if not telegram or not telegram.connected():
        return JSONResponse({"error": "offline"}, status_code=503)
    try:
        posts = await telegram.inspect(peer)
    except (ValueError, errors.RPCError):
        raise HTTPException(404)
    await library_titles()
    by_video = library_cache.get("by_video") or {}
    by_key = library_cache.get("by_key") or {}
    wanted = {p["video"]["id"] for p in posts if p.get("video")}
    read = {v["id"]: v for v in catalog._current() if v["id"] in wanted}  # Names read with today's rules.
    for post in posts:
        video = post.pop("video", None)
        if not video:
            continue
        post["name"] = (video.get("file_name") or "")[:90]
        post["title"] = video.get("title")
        if video["id"] in read:
            video = {**video, **read[video["id"]]}
            post["title"] = video.get("title")
        if video["id"] in by_video:
            post["kind"] = "shown"
            shown_in = by_key.get(by_video[video["id"]]) or {}
            post["in"] = {"key": shown_in.get("key"), "name": (shown_in.get("meta") or {}).get("name") or shown_in.get("title")}
        elif video["id"] not in catalog.videos:
            post["kind"] = "not_read"
        elif video.get("kind") == "movie" and not (
            (video.get("duration") or 0) >= catalog_module.MOVIE_MIN_SECONDS
            or (not video.get("duration") and (video.get("size") or 0) >= catalog_module.MOVIE_MIN_BYTES)
        ):
            post["kind"] = "short_movie"
        elif video["id"] in catalog.videos and library_cache.get("by_video") is not None:
            post["kind"] = "copy"  # Another copy of the same episode or movie is shown instead.
        else:
            post["kind"] = "hidden"
    counts: dict[str, int] = {}
    for post in posts:
        counts[post["kind"]] = counts.get(post["kind"], 0) + 1
    chat = catalog.chats.get(peer) or {}
    return {"name": chat.get("name"), "complete": chat.get("complete"), "counts": counts, "posts": posts}


@app.get("/api/profiles")
async def list_profiles(request: Request):
    state.person(request)  # Makes the first profiles.
    return {"profiles": state.data["profiles"]}


PROFILE_COLORS = ["#c49a45", "#b07aa1", "#5b8fb9", "#6aa36f", "#d0785c", "#8a7fd0"]


@app.post("/api/profiles")
async def add_profile(request: Request):
    name = str((await request.json()).get("name") or "").strip()[:20]
    if not name:
        raise HTTPException(400)
    state.person(request)
    profiles = state.data["profiles"]
    pid = "p" + str(max(int(p["id"][1:]) for p in profiles) + 1)
    profiles.append({"id": pid, "name": name, "color": PROFILE_COLORS[len(profiles) % len(PROFILE_COLORS)]})
    state.data["people"][pid] = {"progress": {}, "mylist": [], "recent": []}
    state.save()
    return {"profiles": profiles}


AVATARS = DATA / "avatars"
PROFILE_ID = re.compile(r"^p\d{1,6}$")
COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
MAX_PICTURE = 1_500_000


def avatar_path(pid: str) -> Path:
    return AVATARS / f"{pid}.jpg"


@app.post("/api/profiles/{pid}")
async def edit_profile(request: Request, pid: str):
    """Changes a profile's name, color, emoji or picture. Only the fields sent change."""
    body = await request.json()
    state.person(request)
    profile = next((p for p in state.data["profiles"] if p["id"] == pid), None)
    if not profile or not PROFILE_ID.match(pid):
        raise HTTPException(404)
    if "name" in body:
        name = str(body.get("name") or "").strip()[:20]
        if not name:
            raise HTTPException(400, "name")
        profile["name"] = name
    if "color" in body:
        color = str(body.get("color") or "")
        if not COLOR.match(color):
            raise HTTPException(400, "color")
        profile["color"] = color
    if "emoji" in body:
        emoji = str(body.get("emoji") or "").strip()
        if len(emoji) > 16 or any(c in emoji for c in "<>&\"'"):
            raise HTTPException(400, "emoji")
        if emoji:
            profile["emoji"] = emoji
        else:
            profile.pop("emoji", None)
    if "picture" in body:
        picture = body.get("picture")
        if picture:
            data = str(picture)
            prefix = "data:image/jpeg;base64,"
            if not data.startswith(prefix) or len(data) > MAX_PICTURE * 4 // 3 + 64:
                raise HTTPException(400, "picture")
            try:
                raw = base64.b64decode(data[len(prefix):], validate=True)
            except ValueError:
                raise HTTPException(400, "picture")
            if not raw.startswith(b"\xff\xd8") or len(raw) > MAX_PICTURE:
                raise HTTPException(400, "picture")
            AVATARS.mkdir(parents=True, exist_ok=True)
            tmp = avatar_path(pid).with_name(avatar_path(pid).name + f".{os.getpid()}-{threading.get_ident()}-{time.monotonic_ns()}.tmp")
            tmp.write_bytes(raw)
            os.replace(tmp, avatar_path(pid))
            profile["picture"] = f"/avatars/{pid}.jpg?v={int(time.time())}"
        else:
            avatar_path(pid).unlink(missing_ok=True)
            profile.pop("picture", None)
    state.save()
    return {"profiles": state.data["profiles"]}


POSTERS = DATA / "posters"
POSTER_NAME = re.compile(r"^[0-9a-f]{16}\.jpg$")
MAX_POSTER = 900_000


@app.post("/api/poster")
async def set_poster(request: Request):
    """A picture for a title that has none (or a better one): {key, picture: JPEG data URL}.
    {key, picture: null} puts the found poster back. Kept by video, so it stays when titles merge."""
    body = await request.json()
    state.person(request)
    await library_titles()
    t = library_title(str(body.get("key") or ""))
    if not t:
        await _rebuild_titles()
        t = library_title(str(body.get("key") or ""))
    # A title found only by searching is not in the library's list: its videos come with it.
    vids = sorted(video_ids(t, set())) if t else [str(v)[:80] for v in (body.get("videos") or [])[:400] if v]
    if not vids:
        raise HTTPException(404)
    posters = state.data["fixes"].setdefault("posters", {})
    picture = body.get("picture")
    if picture:
        data = str(picture)
        prefix = "data:image/jpeg;base64,"
        if not data.startswith(prefix) or len(data) > MAX_POSTER * 4 // 3 + 64:
            raise HTTPException(400, "picture")
        try:
            raw = base64.b64decode(data[len(prefix):], validate=True)
        except ValueError:
            raise HTTPException(400, "picture")
        if not raw.startswith(b"\xff\xd8") or len(raw) > MAX_POSTER:
            raise HTTPException(400, "picture")
        name = hashlib.sha256(raw).hexdigest()[:16] + ".jpg"
        POSTERS.mkdir(parents=True, exist_ok=True)
        path = POSTERS / name
        if not path.exists():
            tmp = path.with_name(name + f".{os.getpid()}-{time.monotonic_ns()}.tmp")
            tmp.write_bytes(raw)
            os.replace(tmp, path)
        for vid in vids:
            posters[vid] = {"url": f"/userposter/{name}", "at": time.time()}
    else:
        for vid in vids:
            posters.pop(vid, None)
    # By key too: My List and Continue Watching keep only a title's key.
    by_key = state.data["fixes"].setdefault("poster_keys", {})
    keys = {str(body.get("key") or "")} | ({t["key"], *(t.get("aliases") or [])} if t else set())
    for k in filter(None, keys):
        if picture:
            by_key[k] = posters[vids[0]]["url"]
        else:
            by_key.pop(k, None)
    state.save()
    catalog.version += 1
    found_cache["version"] = None
    await _rebuild_titles()
    by_video = library_cache.get("by_video") or {}
    again = library_title(by_video.get(vids[0], "")) if vids else None
    return {"ok": True, "key": again["key"] if again else str(body.get("key") or ""),
            "poster": ((again or {}).get("meta") or {}).get("poster")}


@app.get("/userposter/{name}")
async def user_poster(name: str):
    if not POSTER_NAME.match(name) or not (POSTERS / name).is_file():
        raise HTTPException(404)
    return FileResponse(POSTERS / name, media_type="image/jpeg", headers={"Cache-Control": "max-age=31536000"})


@app.get("/avatars/{name}")
async def avatar_picture(name: str):
    pid = name[:-4] if name.endswith(".jpg") else ""
    if not PROFILE_ID.match(pid) or not avatar_path(pid).is_file():
        raise HTTPException(404)
    return FileResponse(avatar_path(pid), media_type="image/jpeg", headers={"Cache-Control": "max-age=31536000"})


@app.delete("/api/profiles/{pid}")
async def delete_profile(request: Request, pid: str):
    state.person(request)
    profiles = state.data["profiles"]
    if pid == owner_profile() and await owner_access(request) != "open":
        return JSONResponse({"error": "owner"}, status_code=403)  # It opens the Mac's settings: nobody else removes it.
    if len(profiles) > 1 and any(p["id"] == pid for p in profiles):
        state.data["profiles"] = [p for p in profiles if p["id"] != pid]
        state.data["people"].pop(pid, None)
        if PROFILE_ID.match(pid):
            avatar_path(pid).unlink(missing_ok=True)
        state.save()
    return {"profiles": state.data["profiles"]}


def picked_titles(body: dict, field: str) -> list[dict]:
    """The titles chosen in a gallery: the library's, or, for one found only by a search (a chat
    or a bot outside the library), its videos as the page sent them."""
    sent = body.get("titles") if isinstance(body.get("titles"), dict) else {}
    out = {}
    for key in [str(k) for k in body.get(field) or []][:60]:
        t = library_title(key)
        if not t and isinstance(sent.get(key), dict):
            given = sent[key]
            ids = [str(v) for v in (given.get("videos") or [])[:300]
                   if isinstance(v, str) and (VIDEO_ID.fullmatch(v) or v.startswith("bot~"))]
            if ids and given.get("kind") in ("movie", "series"):
                t = {"key": key, "kind": given["kind"], "title": str(given.get("title") or key)[:200],
                     "year": given.get("year") if isinstance(given.get("year"), int) else None,
                     "versions": [{"id": v} for v in ids]}
        if t:
            out[t["key"]] = t
    return list(out.values())


@app.get("/api/hidden")
async def hidden_titles():
    """What was hidden as "not a movie or a show", to bring back."""
    groups: dict[str, dict] = {}
    for vid, h in catalog.hidden.items():
        g = groups.setdefault(h.get("mark") or vid, {"mark": h.get("mark") or vid, "name": h.get("name") or "", "at": h.get("at") or 0, "count": 0})
        g["count"] += 1
    return {"hidden": sorted(groups.values(), key=lambda g: -g["at"])}


@app.post("/api/fixes")
async def fix_titles(request: Request):
    """Corrections anyone watching can make, for everyone:
    {"join": [key, other]}  the two are one title;
    {"apart": [video ids], "key": key}  these videos are not part of that title;
    {"undo": key}  forget the corrections made to that title."""
    body = await request.json()
    await library_titles()
    keys = [str(k) for field in ("join", "episodes", "collection", "hide") for k in (body.get(field) or [])[:60]]
    if any(library_title(k) is None for k in keys):
        await _rebuild_titles()  # Chosen on a newer page than the list made last.
    fixes = state.data["fixes"]
    if body.get("join"):
        chosen = picked_titles(body, "join")
        if len(chosen) < 2:
            return JSONResponse({"error": "missing"}, status_code=400)
        if len({t["kind"] for t in chosen}) > 1:
            return JSONResponse({"error": "kind"}, status_code=400)
        mark = f"j{int(time.time() * 1000)}"
        old_marks = set()
        for t in chosen:
            for vid in video_ids(t, set()):
                if fixes["together"].get(vid):
                    old_marks.add(fixes["together"][vid])
                fixes["together"][vid] = mark
        # Sets joined before into one of these are part of the new one.
        for vid, m in list(fixes["together"].items()):
            if m in old_marks:
                fixes["together"][vid] = mark
        for vid in [v for v, k in fixes["apart"].items() if k in {t["key"] for t in chosen}]:
            del fixes["apart"][vid]
        body = {**body, "videos": [v for t in reversed(chosen) for v in video_ids(t, set())]}
    elif body.get("collection"):
        chosen = picked_titles(body, "collection")
        if len(chosen) < 2:
            return JSONResponse({"error": "missing"}, status_code=400)
        if any(t["kind"] != "movie" for t in chosen):
            return JSONResponse({"error": "kind"}, status_code=400)
        names = [(t.get("meta") or {}).get("name") or t["title"] for t in chosen]
        name = str(body.get("name") or "").strip()[:80] or common_name(names)
        base = common_name(names)
        shared = base != names[0] or all(n == base for n in names)

        def number(t, n):
            rest = n[len(base):] if shared and n.startswith(base) else n
            found = [int(x) for x in EPISODE_NUMBER.findall(rest) if 0 < int(x) < 100]
            return found[-1] if found else None
        numbers = {t["key"]: number(t, n) for t, n in zip(chosen, names)}
        years = lambda t: (t.get("meta") or {}).get("year") or t.get("year") or 9999
        # "Fast & Furious", "Fast & Furious 2"...: by their number (none is the first), else by year.
        if len({v for v in numbers.values() if v}) == len([v for v in numbers.values() if v]) and any(numbers.values()):
            ordered = sorted(chosen, key=lambda t: (numbers[t["key"]] or 1, years(t)))
        else:
            ordered = sorted(chosen, key=years)
        mark = f"c{int(time.time() * 1000)}"
        for i, t in enumerate(ordered, 1):
            for vid in video_ids(t, set()):
                fixes["collections"][vid] = {"id": mark, "name": name, "order": i}
        body = {**body, "key": ordered[0]["key"], "video": next(iter(video_ids(ordered[0], set())), None)}
    elif body.get("episodes"):
        chosen = list({t["key"]: t for t in (library_title(str(k)) for k in body["episodes"][:200]) if t}.values())
        if len(chosen) < 2:
            raise HTTPException(400)
        target = as_episodes(chosen, fixes)
        body = {**body, "key": target, "video": next(iter(video_ids(chosen[0], set())), None)}
    elif body.get("hide"):
        chosen = picked_titles(body, "hide")
        if not chosen:
            return JSONResponse({"error": "missing"}, status_code=400)
        mark = f"h{int(time.time() * 1000)}"
        for t in chosen:
            name = (t.get("meta") or {}).get("name") or t.get("title") or t["key"]
            for vid in video_ids(t, set()):
                fixes["hidden"][vid] = {"mark": mark + t["key"][:40], "name": name, "at": time.time()}
    elif body.get("unhide"):
        wanted = str(body["unhide"])
        for vid in [v for v, h in fixes["hidden"].items() if h.get("mark") == wanted or v == wanted]:
            del fixes["hidden"][vid]
    elif body.get("apart"):
        t = library_title(str(body.get("key") or ""))
        if not t:
            raise HTTPException(404)
        mine: set = set()
        video_ids(t, mine)
        wanted = [str(v) for v in body["apart"] if str(v) in mine]
        if not wanted or len(wanted) >= len(mine):
            return JSONResponse({"error": "all"}, status_code=400)
        for vid in wanted:
            fixes["apart"][vid] = t["key"]
    elif body.get("undo"):
        t = library_title(str(body["undo"]))
        keys = {str(body["undo"])} | ({t["key"], *(t.get("aliases") or [])} if t else set())
        fixes["joined"] = {k: v for k, v in fixes["joined"].items() if k not in keys and v not in keys}
        catalog.joined = fixes["joined"]
        for vid in [v for v, k in fixes["apart"].items() if k in keys]:
            del fixes["apart"][vid]
        for vid in [v for v, e in fixes["episodes"].items() if e["key"] in keys or e.get("from") in keys]:
            del fixes["episodes"][vid]
        if t:
            for vid in video_ids(t, set()):
                fixes["together"].pop(vid, None)
                fixes["collections"].pop(vid, None)
                (fixes.get("ids") or {}).pop(vid, None)
    else:
        raise HTTPException(400)
    state.save()
    catalog.version += 1
    found_cache["version"] = None  # Searches made before see the corrections too.
    await _rebuild_titles()
    by_video = library_cache.get("by_video") or {}
    shown_in = next((by_video[v] for v in [body.get("video") or "", *(body.get("videos") or [])] if v in by_video), None)
    t = library_title(shown_in or str(body.get("key") or body.get("undo") or ""))
    return {"ok": True, "key": t["key"] if t else None}


TITLE_ID = re.compile(r"tmdb:(?:tv|movie):\d+|tvmaze:\d+|itunes:\d+")


@app.get("/api/identify")
async def identify_options(key: str, q: str = ""):
    """What a title with the wrong name and picture may really be."""
    t = await any_title(key)
    if not t:
        raise HTTPException(404)
    try:
        return {"options": await meta.candidates(q.strip() or t["title"], t["kind"])}
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
        print(f"[identify] {error!r}")
        return JSONResponse({"error": "offline"}, status_code=503)


@app.post("/api/identify")
async def identify(request: Request):
    """{"key", "id"}: this title is really that one, for everyone; "" when none of them is it."""
    body = await request.json()
    ident = str(body.get("id") or "")
    t = await any_title(str(body.get("key") or ""))
    if not t:
        raise HTTPException(404)
    if ident:
        if not TITLE_ID.fullmatch(ident) or ident.startswith("tmdb:movie") and t["kind"] != "movie" or ident.startswith("tmdb:tv") and t["kind"] != "series":
            raise HTTPException(400)
        try:
            right = await meta.by_id(ident)
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
            print(f"[identify] {error!r}")
            return JSONResponse({"error": "offline"}, status_code=503)
        if not right:
            raise HTTPException(404)
    vids = video_ids(t, set())
    state.data["fixes"].setdefault("ids", {}).update({vid: ident for vid in vids})
    state.save()
    catalog.version += 1
    found_cache["version"] = None
    await _rebuild_titles()
    by_video = library_cache.get("by_video") or {}
    fresh = next((library_title(by_video[v]) for v in vids if v in by_video), None)
    if not fresh:
        fresh = next((x for x in (await found_titles())["titles"] if vids & video_ids(x, set())), None)
    return {"ok": True, "key": fresh["key"] if fresh else t["key"]}


EPISODE_NUMBER = re.compile(r"(?<!\d)(\d{1,3})(?!\d)")


def as_episodes(chosen: list[dict], fixes: dict) -> str:
    """Titles someone said are episodes of one show (often each episode was read as a movie of
    its own: "מהפכה במטבח 2", "מהפכה במטבח 3"). Returns the key of the show."""
    shows = [t for t in chosen if t["kind"] == "series"]
    if shows:
        show = max(shows, key=lambda t: (bool(t.get("meta")), t.get("count") or 0))
        key, name = show["key"].split("~")[0], show["title"]
    else:
        name = common_name([t["title"] for t in chosen])
        key = title_key(name)
    taken = {(s["season"], e["episode"]) for t in shows for s in t["seasons"] for e in s["episodes"]}
    season = min((s for s, _ in taken), default=1)
    movies = [t for t in chosen if t["kind"] == "movie"]
    numbered = {}
    for t in movies:
        rest = t["title"][len(common_name([t["title"], name])):] if t["title"] != name else ""
        nums = [int(n) for n in EPISODE_NUMBER.findall(rest) if 0 < int(n) < 1000]
        numbered[t["key"]] = nums[-1] if nums else None
    use = [n for n in numbered.values() if n is not None]
    if len(use) != len(set(use)) or any((season, n) in taken for n in use):
        numbered = {k: None for k in numbered}  # Numbers that clash say nothing: in posting order.
    bare = [k for k, n in numbered.items() if n is None]
    if len(bare) == 1 and use and 1 not in use and (season, 1) not in taken:
        numbered[bare[0]] = 1  # "Show", "Show 2", "Show 3": the one with no number is the first.
    nxt = max([e for _, e in taken] + [n for n in numbered.values() if n] + [0])
    order = sorted(movies, key=lambda t: (numbered[t["key"]] is None, numbered[t["key"]] or 0, t.get("latest") or ""))
    for t in order:
        number = numbered[t["key"]]
        if number is None:
            nxt += 1
            number = nxt
        for vid in video_ids(t, set()):
            fixes["episodes"][vid] = {"key": key, "title": name, "season": season, "episode": number, "from": t["key"]}
    # And all of them one show, whatever its files are called now.
    mark = f"s{int(time.time() * 1000)}"
    for t in chosen:
        for vid in video_ids(t, set()):
            fixes["together"][vid] = mark
    return key


def common_name(names: list[str]) -> str:
    """What names share at their start, without the numbers that tell them apart."""
    first = min(names, key=len)
    n = 0
    while n < len(first) and all(x[n] == first[n] for x in names):
        n += 1
    shared = re.sub(r"[\s\-_.:|]*\d*[\s\-_.:|]*$", "", first[:n]).strip()
    return shared if len(shared) >= 2 else names[0]


def refresh_mylist(me: dict) -> bool:
    """Titles saved in the list under a key the library has since changed (merging duplicates,
    a better name) now point to the title as the library has it. Returns whether any changed."""
    changed = False
    seen = set()
    fresh = []
    for m in me.get("mylist") or []:
        t = library_title(m["key"], m.get("title") or "")
        if t and t["key"] != m["key"]:
            known = (me.get("episodes_known") or {}).pop(m["key"], None)
            if known is not None:
                me["episodes_known"].setdefault(t["key"], known)
            m = {**m, "key": t["key"]}
            changed = True
        if m["key"] in seen:
            changed = True
            continue
        seen.add(m["key"])
        fresh.append(m)
    if changed:
        me["mylist"] = fresh
    return changed


@app.get("/api/home")
async def home(request: Request):
    me = state.person(request)
    if refresh_mylist(me):
        state.save()
    progress = sorted(me["progress"].values(), key=lambda p: p["updated"], reverse=True)
    no = foryou.not_for(me, await library_titles())
    def pictured(item: dict) -> dict:
        # A picture added to the title since this was saved.
        url = own_poster_of({"key": item.get("key"), "id": item.get("id")}) or own_poster_of(library_title(item.get("key") or "") or {})
        return {**item, "poster": url} if url else item
    return {
        "wanted": Wanted.public(me),
        "continue": [pictured(c) for c in continue_watching([p for p in progress if p.get("key") not in no])],
        # How far each video was watched (0 to 1), for the bars on episodes and the "resume" button.
        "seen": {**dict.fromkeys(me.get("watched") or {}, 1), **{p["id"]: round(min(1, p["position"] / p["duration"]), 3) for p in progress if p["duration"]}},
        "mylist": [{**pictured(m), "note": note_on(me, m["key"])} for m in me["mylist"] if m["key"] not in no],
        "recent": me["recent"][:12],
        "downloads": downloads.summary()["items"],
        "online": telegram.connected(),
        "prefs": prefs_of(me),
        "taste": bool((me.get("taste") or {}).get("at")),
        "owner": await owner_access(request),
    }


def finished(p: dict) -> bool:
    return bool(p["duration"]) and p["position"] >= p["duration"] * 0.95


def continue_watching(progress: list[dict]) -> list[dict]:
    """One card per show or movie, newest first: the episode being watched, or the next one
    once an episode was watched to the end."""
    cards, shown = [], set()
    for p in progress:  # Newest first.
        group = p.get("key") or p["id"]
        if group in shown:
            continue
        shown.add(group)
        if p.get("hidden"):
            continue
        if not finished(p):
            cards.append(p)
        elif p.get("next") and p["next"] not in {q["id"] for q in progress if finished(q)}:
            cards.append({**p, "id": p["next"], "subtitle": p.get("next_subtitle") or "הפרק הבא",
                          "position": 0, "duration": 0, "up_next": True, "next": None})
    return cards[:20]


@app.get("/api/downloads")
async def list_downloads():
    return downloads.summary()


@app.post("/api/downloads")
async def add_downloads(request: Request):
    body = await request.json()
    items = body if isinstance(body, list) else [body]
    return {"items": [downloads.add(item) for item in items if item.get("id")]}


@app.post("/api/download-settings")
async def download_settings(request: Request):
    try:
        downloads.update_settings(await request.json())
    except (ValueError, TypeError):
        raise HTTPException(400)
    return downloads.summary()


@app.delete("/api/downloads/{vid}")
async def delete_download(vid: str):
    downloads.remove(vid)
    return {"ok": True}


@app.post("/api/downloads/retry")
async def retry_downloads():
    downloads.requeue(("error", "waiting", "no_space", "no_disk"))
    return {"ok": True}


@app.get("/poster/{vid}")
async def poster(vid: str):
    path = downloads.poster_path(vid)
    if not path:
        raise HTTPException(404)
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "max-age=604800"})


client_errors: list[float] = []


@app.post("/api/client-error")
async def client_error(request: Request):
    """An error on a phone or tablet, written to the Mac's log so it can be found and fixed.
    Short and rate-limited: a page in a loop cannot fill the disk."""
    now = time.time()
    client_errors[:] = [t for t in client_errors if now - t < 60]
    if len(client_errors) >= 20:
        return {"ok": False}
    client_errors.append(now)
    try:
        body = await request.json()
    except Exception:
        return {"ok": False}
    text = " | ".join(str(body.get(k) or "")[:600] for k in ("message", "where", "page", "agent"))
    who = re.sub(r"[^\w-]", "", request.headers.get("x-profile", ""))[:12] or "?"
    print(f"[app error] profile={who} {text}", flush=True)
    return {"ok": True}


@app.post("/api/progress")
async def save_progress(request: Request):
    body = await request.json()
    me = state.person(request)
    vid = str(body["id"])
    me["progress"][vid] = {
        "id": vid,
        "position": float(body.get("position") or 0),
        "duration": float(body.get("duration") or 0),
        "title": str(body.get("title") or "")[:200],
        "subtitle": str(body.get("subtitle") or "")[:200],
        "poster": body.get("poster"),
        "query": str(body.get("query") or "")[:200],
        "key": str(body.get("key") or "")[:200] or None,
        "next": str(body.get("next") or "")[:200] or None,
        "next_subtitle": str(body.get("next_subtitle") or "")[:200] or None,
        "updated": time.time(),
    }
    entry = me["progress"][vid]
    seen_module.remember(me, vid, entry["position"], entry["duration"])
    if entry["duration"] and entry["position"] >= entry["duration"] * 0.95:
        downloads.mark_watched(vid)  # Starts the clock for deleting it automatically.
    if len(me["progress"]) > 500:
        oldest = sorted(me["progress"].values(), key=lambda p: p["updated"])[:100]
        for item in oldest:
            me["progress"].pop(item["id"], None)
    state.save()
    return {"ok": True}


@app.post("/api/watched")
async def mark_watched(request: Request):
    """A whole season marked as watched (or not): each episode as if played to the end. The last
    one points at what comes next, so Continue Watching offers it."""
    body = await request.json()
    me = state.person(request)
    items = [i for i in body.get("items") or [] if i.get("id")][:200]
    if not body.get("watched", True):
        for item in items:
            me["progress"].pop(str(item["id"]), None)
            seen_module.forget(me, str(item["id"]))
        state.save()
        return {"ok": True}
    now = time.time() - len(items)
    for n, item in enumerate(items):
        vid = str(item["id"])
        me["progress"][vid] = {
            "id": vid, "position": 1.0, "duration": 1.0,
            "title": str(body.get("title") or "")[:200], "subtitle": str(item.get("subtitle") or "")[:200],
            "poster": body.get("poster"), "query": "", "key": str(body.get("key") or "")[:200] or None,
            "next": str(item.get("next") or "")[:200] or None, "next_subtitle": str(item.get("next_subtitle") or "")[:200] or None,
            "updated": now + n,
        }
        seen_module.remember(me, vid, 1.0, 1.0)
    state.save()
    return {"ok": True}


FRAMES = DATA / "frames"


@app.get("/frame/{vid}")
async def frame(vid: str, t: float = 0):
    """A small picture of the video at t seconds, for the preview while dragging the seek bar."""
    if not transcoder.available or not (VIDEO_ID.fullmatch(vid) or downloads.path(vid)):
        raise HTTPException(404)
    if not downloads.path(vid) and not (telegram and telegram.connected()):
        raise HTTPException(503, "offline")
    at = max(0, int(t // 10) * 10)  # One picture for every 10 seconds, kept for the next time.
    out = FRAMES / hashlib.sha1(vid.encode()).hexdigest()[:16] / f"{at}.jpg"
    path = await transcoder.frame(convert_source(vid), at, out)
    if path is None:
        raise HTTPException(502)
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "max-age=86400"})


SHARE_HOSTS = ("image.tmdb.org", "static.tvmaze.com", "mzstatic.com")


@app.get("/api/image")
async def share_image(url: str):
    """A poster from TMDB (or TVmaze, iTunes) through the Mac, so the app can share it as a file."""
    host = re.sub(r"^https?://([^/]+)/.*$", r"\1", url)
    if not url.startswith("https://") or not any(host == h or host.endswith("." + h) for h in SHARE_HOSTS):
        raise HTTPException(400)
    try:
        response = await meta.http.get(url)
        response.raise_for_status()
    except Exception:
        raise HTTPException(502)
    return Response(response.content, media_type=response.headers.get("content-type", "image/jpeg"),
                    headers={"Cache-Control": "max-age=86400"})


@app.get("/api/progress/{vid}")
async def get_progress(request: Request, vid: str):
    return state.person(request)["progress"].get(vid) or {}


@app.delete("/api/progress/{vid}")
async def forget_progress(request: Request, vid: str, key: str = ""):
    """Take a video, or the whole show it belongs to, off Continue Watching. How far it was
    watched is kept for the bars on its episodes."""
    for p in state.person(request)["progress"].values():
        if p["id"] == vid or (key and p.get("key") == key):
            p["hidden"] = True
    state.save()
    return {"ok": True}


@app.post("/api/recommend")
async def recommend(request: Request):
    """One profile tells another: "you should watch this". The note waits on the other
    profile's home page until it is watched or dismissed."""
    body = await request.json()
    me_id = state.profile_id(request)
    to = str(body.get("to") or "")
    key = str(body.get("key") or "")
    if to == me_id or not any(p["id"] == to for p in state.data["profiles"]) or not key:
        raise HTTPException(400)
    sender = next(p["name"] for p in state.data["profiles"] if p["id"] == me_id)
    person = state.data["people"].setdefault(to, {"progress": {}, "mylist": [], "recent": []})
    t = await any_title(key, str(body.get("name") or "")[:120])
    name = ((t or {}).get("meta") or {}).get("name") or (t or {}).get("title") or str(body.get("name") or "")[:120]
    inbox = [r for r in person.get("inbox") or [] if r["key"] != key]
    person["inbox"] = [{"key": key, "from": sender, "at": time.time(), "name": name}] + inbox[:29]
    state.save()
    # Who sent it hears whether the other phone was told, and by what.
    job = asyncio.create_task(push_to(to, {
        "title": f"{sender} ממליץ/ה לך 🍿", "body": f"{name} · מחכה לך בדף הבית" if name else "המלצה חדשה מחכה לך בדף הבית",
        "url": "/#/t/" + quote(key, safe=""), "tag": "rec-" + key}))
    background.add(job)
    job.add_done_callback(background.discard)
    try:
        if await asyncio.wait_for(asyncio.shield(job), 12):
            return {"ok": True, "told": "phone"}
    except asyncio.TimeoutError:
        return {"ok": True, "told": "phone"}  # Still on its way.
    if await mybot.tell(to, f"💌 <b>{escape(sender)}</b> ממליץ/ה לך: <b>{escape(name)}</b>\nזה מחכה לך בדף הבית של Shay's Time."):
        return {"ok": True, "told": "bot"}
    return {"ok": True, "told": ""}


@app.get("/api/recommend")
async def new_recommendations(request: Request):
    """What others recommended to this profile and it was not shown yet."""
    me = state.person(request)
    fresh = [(t, note) for t, note in await recommended_to(me) if not note.get("shown") and time.time() - note.get("at", 0) < 30 * 86400]
    return {"new": [{"key": t["key"], "name": (t.get("meta") or {}).get("name") or t["title"], "from": note["from"], "at": note["at"],
                     "poster": (t.get("meta") or {}).get("poster"), "kind": t["kind"]} for t, note in fresh[:5]]}


@app.post("/api/recommend/shown")
async def recommendations_shown(request: Request):
    until = (await request.json()).get("until")
    if not isinstance(until, (int, float)):
        raise HTTPException(400)
    for note in state.person(request).get("inbox") or []:
        if note.get("at", 0) <= until:
            note["shown"] = True
    state.save()
    return {"ok": True}


@app.post("/api/recommend/dismiss")
async def dismiss_recommendation(request: Request):
    key = str((await request.json()).get("key") or "")
    me = state.person(request)
    same = {key} | {note["key"] for t, note in await recommended_to(me) if t["key"] == key}
    me["inbox"] = [r for r in me.get("inbox") or [] if r["key"] not in same]
    state.save()
    return {"ok": True}


HOME_ROWS = ("continue", "downloads", "mylist", "soon", "news", "inbox", "foryou", "story", "because", "top10", "new", "shelves")
PREFS = {
    "player_skin": ("cinema", "capsule", "classic"),
    "accent": ("gold", "red", "blue", "purple", "green", "pink"),
    "auto_dl": ("0", "1", "2", "3"),
    "autoplay": bool, "intro": bool, "pip": bool, "hero_trailer": bool, "kids_only": bool, "show_top10": bool, "show_foryou": bool, "show_new": bool, "show_seen": bool,
    "hide_tags": list, "row_order": list,
}


def prefs_of(person: dict) -> dict:
    return {"player_skin": "cinema", "accent": "gold", "autoplay": True, "intro": True, "pip": True, "hero_trailer": True, "auto_dl": "0", "kids_only": False,
            "show_top10": True, "show_foryou": True, "show_new": True, "show_seen": True, "hide_tags": [], "row_order": [], **(person.get("prefs") or {})}


def own_poster_of(t: dict) -> str | None:
    """The picture someone added to this title, if any: by its videos, else by its key."""
    fixes = state.data["fixes"]
    posters, by_key = fixes.get("posters") or {}, fixes.get("poster_keys") or {}
    if not posters and not by_key:
        return None
    if posters:
        for vid in video_ids(t, set()):
            if vid in posters:
                return posters[vid]["url"]
    for k in (t.get("key"), *(t.get("aliases") or [])):
        if k and k in by_key:
            return by_key[k]
    return None


def with_own_posters(titles: list[dict]) -> list[dict]:
    """The titles, each with the picture added to it (copied, so the lists kept stay as they are)."""
    fixes = state.data["fixes"]
    if not fixes.get("posters") and not fixes.get("poster_keys"):
        return titles
    out = []
    for t in titles:
        url = own_poster_of(t)
        if url and (t.get("meta") or {}).get("poster") != url:
            t = {**t, "meta": {**(t.get("meta") or {}), "poster": url, "own_poster": True}}
        out.append(t)
    return out


def visible_titles(person: dict, titles: list[dict]) -> list[dict]:
    """What this profile wants to see: only children's titles for a kids' profile, and none of
    the kinds it chose to hide."""
    titles = with_own_posters(titles)
    prefs = prefs_of(person)
    hidden = set(prefs["hide_tags"])
    if prefs["kids_only"]:
        titles = [t for t in titles if "kids" in (t.get("tags") or []) and (t.get("meta") or {}).get("age") not in ("adult", "teen")]
    if hidden:
        titles = [t for t in titles if not hidden & set(t.get("tags") or [])]
    return titles


def for_screens(person: dict, titles: list[dict]) -> list[dict]:
    """What the app itself puts in front of a profile: without what it marked "not for me".
    A search, and lists that say what exists (Marvel, a series of movies), still have it."""
    no = foryou.not_for(person, library_cache.get("titles") or [])
    return [t for t in titles if t["key"] not in no] if no else titles


def for_pages(person: dict, titles: list[dict]) -> list[dict]:
    """What the home, series and movies pages offer by themselves: also without what the
    questionnaire asked for less of. The full lists, the shelves and a search still have it."""
    titles = for_screens(person, titles)
    less = foryou.unwanted(person, titles)
    return [t for t in titles if t["key"] not in less] if less else titles


@app.get("/api/prefs")
async def get_prefs(request: Request):
    return prefs_of(state.person(request))


@app.post("/api/prefs")
async def set_prefs(request: Request):
    """The profile's own settings: how the player looks, its color, what the home page shows."""
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(400)
    me = state.person(request)
    prefs = me.setdefault("prefs", {})
    for name, value in body.items():
        allowed = PREFS.get(name)
        if allowed is None:
            continue
        if allowed is bool:
            prefs[name] = bool(value)
        elif allowed is list:
            if not isinstance(value, list):
                raise HTTPException(400)
            known = HOME_ROWS if name == "row_order" else categories.INFO
            prefs[name] = [x for x in dict.fromkeys(str(x) for x in value) if x in known][:40]
        elif value in allowed:
            prefs[name] = value
        else:
            raise HTTPException(400)
    state.save()
    return prefs_of(me)


@app.get("/api/taste")
async def my_taste(request: Request):
    """The questionnaire, and what this profile answered."""
    mine = state.person(request).get("taste") or {}
    return {**quiz.questions(), "mine": {"love": [], "less": [], "kind": "", "liked": [], **{k: v for k, v in mine.items() if k != "at"}},
            "done": bool(mine.get("at"))}


@app.post("/api/taste/titles")
async def taste_titles(request: Request):
    """Titles to point at, by the answers so far."""
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(400)
    me = state.person(request)
    titles = for_screens(me, visible_titles(me, await library_titles()))
    chosen = quiz.to_choose(quiz.clean(body, {t["key"] for t in titles}), titles, foryou.features)
    return {"titles": [{"key": t["key"], "name": t["meta"].get("name") or t["title"], "poster": t["meta"]["poster"], "kind": t["kind"]} for t in chosen]}


@app.post("/api/taste")
async def set_taste(request: Request):
    """Keeps the answers, and shows what fits them."""
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(400)
    me = state.person(request)
    everything = visible_titles(me, await library_titles())
    titles = for_screens(me, everything)
    me["taste"] = {**quiz.clean(body, {t["key"] for t in everything}), "at": time.time()}
    me.setdefault("prefs", {})["show_foryou"] = True  # Someone who answers wants to see what it gives.
    state.save()
    by_key = {t["key"]: t for t in titles}
    every = {t["key"]: t for t in everything}
    liked = [every[k] for k in me["taste"]["liked"] if k in every]
    picks = []
    for key in foryou.for_you(me, titles, limit=60):  # Only those there is something to say about.
        t = by_key[key]
        why = next((quiz.NAMES[i] for i in quiz.hits(me["taste"], foryou.features(t))), "")
        if not why:
            near = max(((foryou.similarity(x, t), x["key"]) for x in liked), default=(0, ""))
            why = f"דומה ל: {(every[near[1]].get('meta') or {}).get('name') or every[near[1]]['title']}" if near[0] >= 1 else ""
        if why:
            picks.append({**card(t), "why": why})
        if len(picks) >= 12:
            break
    return {"picks": picks}


@app.delete("/api/taste")
async def forget_taste(request: Request):
    state.person(request).pop("taste", None)
    state.save()
    return {"ok": True}


@app.post("/api/news/dismiss")
async def dismiss_news(request: Request):
    """"סבבה" on a new episode: its note leaves the home page (the episode stays in the show)."""
    key = str((await request.json()).get("key") or "")
    me = state.person(request)
    for item in me.get("news") or []:
        if item.get("key") == key:
            item["dismissed"] = True
    state.save()
    return {"ok": True}


@app.get("/api/like")
async def more_like(request: Request, key: str):
    """'More like this' for the title page."""
    await library_titles()
    by_key = library_cache.get("by_key") or {}
    if key not in by_key:
        return {"titles": []}
    me = state.person(request)
    titles = [by_key[k] for k in foryou.like(by_key[key], for_screens(me, visible_titles(me, library_cache["titles"])))]
    want_posters(titles)
    return {"titles": [card(t) for t in titles]}


@app.get("/api/upcoming")
async def upcoming(request: Request):
    """Episodes coming soon of the shows on this profile's list or being watched: from TMDB
    (or TVmaze), soonest first."""
    await library_titles()
    by_key = library_cache.get("by_key") or {}
    person = state.person(request)
    keys = [m.get("key") for m in person.get("mylist") or []]
    keys += [p.get("key") for p in sorted((person.get("progress") or {}).values(), key=lambda p: -p.get("updated", 0))]
    shows, seen = [], set()
    no = foryou.not_for(person, library_cache.get("titles") or [])
    found = None
    for k in keys:
        t = by_key.get(k) or (library_title(k) if k else None)
        if t is None and k:  # Saved from a search: not in the library's own list.
            if found is None:
                found = {x["key"]: x for x in (await found_titles())["titles"]}
            t = found.get(k)
        if not t or t["kind"] != "series" or t["key"] in seen or t["key"] in no:
            continue
        # The list made last may be older than the show's details: ask for them as they are now.
        m = t.get("meta") or meta.cached(t["title"], t["kind"], t["year"])[1] or {}
        if m.get("id") and m.get("on_air") is not False:
            seen.add(t["key"])
            shows.append({**t, "meta": m})
    shows = shows[:40]
    gate = asyncio.Semaphore(6)

    async def one(t):
        async with gate:
            return t, await meta.upcoming(t["meta"]["id"])
    answers = await asyncio.gather(*(one(t) for t in shows), return_exceptions=True)
    today = time.strftime("%Y-%m-%d")
    out = []
    for a in answers:
        if isinstance(a, BaseException) or not a[1] or a[1]["date"] < today:
            continue
        t, nxt = a
        out.append({**card(t), "next": nxt})
    out.sort(key=lambda x: x["next"]["date"])
    want_posters([by_key[x["key"]] for x in out if x["key"] in by_key])
    return {"titles": with_own_posters(out)}


# ---------- what to watch tonight ----------
@app.get("/api/tonight")
async def tonight(request: Request, minutes: int = 0, kind: str = "", seed: int = 0, mood: str = ""):
    """One suggestion after another, by the profile's taste, its mood and the time it has."""
    me = state.person(request)
    titles = visible_titles(me, await library_titles())
    by_key = {t["key"]: t for t in titles}
    no = foryou.not_for(me, titles)
    offered = [t for t in titles if t["key"] not in no or t["key"] in foryou.disliked(me)]
    minutes, kind, passed = max(0, min(minutes, 600)), kind if kind in ("movie", "series") else "", passed_over(me)
    mood = mood if mood in foryou.MOODS else ""
    picks = foryou.tonight(me, offered, minutes, kind, seed=seed, skip=passed, mood=mood)
    # Nothing left: because all that fits was passed over, or because nothing fits at all.
    all_passed = not picks and bool(passed and foryou.tonight(me, offered, minutes, kind, limit=1, mood=mood))
    want_posters([by_key[p["key"]] for p in picks])
    name = lambda key: (by_key[key].get("meta") or {}).get("name") or by_key[key]["title"]
    return {"picks": [{**p, "why": name(p["why"]) if p["why"] else None, "title": card(by_key[p["key"]])} for p in picks],
            "taste": bool((me.get("taste") or {}).get("at")), "passed": all_passed}


PASSED_FOR = 30 * 86400  # How long "something else" keeps a title out of the draw.


def passed_over(me: dict) -> set[str]:
    return {k for k, at in (me.get("passed") or {}).items() if time.time() - at < PASSED_FOR}


@app.post("/api/tonight/pass")
async def pass_over(request: Request):
    """"Something else": the title drawn is not drawn again for this profile for a month."""
    key = str((await request.json()).get("key") or "")[:300]
    if not library_title(key):
        raise HTTPException(404)
    me = state.person(request)
    keep = passed_over(me) - {key}
    me["passed"] = {**{k: at for k, at in (me.get("passed") or {}).items() if k in keep}, key: time.time()}
    state.save()
    return {"ok": True}


@app.delete("/api/tonight/pass")
async def draw_all_again(request: Request):
    state.person(request).pop("passed", None)
    state.save()
    return {"ok": True}


# ---------- the phone as a remote ----------
remote = Remote()


@app.get("/api/remote/screens")
async def remote_screens():
    return {"screens": remote.open_screens()}


@app.get("/api/remote/next")
async def remote_next(client: str, name: str = "", after: int = -1):
    """Asked by the screen: what was pressed for it (waits for the next press)."""
    return await remote.presses(client[:40], name, after)


@app.post("/api/remote/showing")
async def remote_showing(request: Request):
    body = await request.json()
    remote.showing(str(body["client"])[:40], str(body.get("name") or ""), body.get("state") or {})
    return {}


@app.post("/api/remote/leave")
async def remote_leave(client: str):
    remote.leave(client[:40])
    return {}


@app.post("/api/remote/press")
async def remote_press(request: Request):
    body = await request.json()
    if not remote.press(str(body["screen"]), str(body.get("do") or ""), body.get("value")):
        raise HTTPException(404)
    return {}


@app.get("/api/remote/watch")
async def remote_watch(screen: str, since: int = 0):
    view = await remote.watch(screen, since)
    if not view:
        raise HTTPException(404)
    return view


# ---------- watching together ----------
# A room per shared viewing, with a four-digit code: what plays, where, and whether it plays.
# Each device asks for the next change (waiting up to 25 seconds for one) and tells its own.
rooms: dict[str, dict] = {}
rooms_changed: dict = {"event": None}


def _room_view(room: dict) -> dict:
    now = time.time()
    position = room["position"] + (now - room["at"] if room["playing"] else 0)
    members = [m for m in room["members"].values() if now - m["seen"] < 45]
    return {"code": room["code"], "id": room["id"], "info": room["info"], "playing": room["playing"],
            "position": position, "version": room["version"], "by": room["by"],
            "people": [m["name"] for m in members], "host": room["host"]}


def _room_changed():
    event = rooms_changed["event"]
    if event:
        event.set()
    rooms_changed["event"] = asyncio.Event()


def _member(room: dict, request: Request, client: str):
    pid = state.profile_id(request)
    name = next((p["name"] for p in state.data.get("profiles") or [] if p["id"] == pid), "")
    fresh = client[:40] not in room["members"] or time.time() - room["members"][client[:40]]["seen"] > 45
    room["members"][client[:40]] = {"name": name, "seen": time.time()}
    room.get("invited", {}).pop(pid, None)  # Came: no need to ask again.
    return fresh


@app.post("/api/together")
async def together_start(request: Request):
    body = await request.json()
    vid = str(body.get("id") or "")
    client = str(body.get("client") or "")
    if not vid or not client:
        raise HTTPException(400)
    for code in [c for c, r in rooms.items() if time.time() - r["touched"] > 6 * 3600]:
        del rooms[code]
    code = next(c for c in (f"{secrets.randbelow(9000) + 1000}" for _ in range(100)) if c not in rooms)
    info = {k: body.get(k) for k in ("title", "subtitle", "poster", "key", "next", "next_subtitle")}
    pid = state.profile_id(request)
    host = next((p["name"] for p in state.data.get("profiles") or [] if p["id"] == pid), "")
    rooms[code] = {"code": code, "id": vid, "info": info, "playing": False, "position": float(body.get("position") or 0),
                   "at": time.time(), "version": 1, "by": client, "members": {}, "touched": time.time(), "host": host}
    _member(rooms[code], request, client)
    return _room_view(rooms[code])


@app.get("/api/together/{code}")
async def together_wait(request: Request, code: str, client: str = "", since: int = 0):
    room = rooms.get(code)
    if not room:
        raise HTTPException(404)
    if client and _member(room, request, client):
        room["version"] += 1  # Someone joined: the others see it.
        _room_changed()
    deadline = time.time() + 25
    while room["version"] <= since and time.time() < deadline and code in rooms:
        if rooms_changed["event"] is None:
            rooms_changed["event"] = asyncio.Event()
        try:
            await asyncio.wait_for(rooms_changed["event"].wait(), timeout=max(0.1, deadline - time.time()))
        except asyncio.TimeoutError:
            break
    if code not in rooms:
        raise HTTPException(404)
    return _room_view(room)


@app.post("/api/together/{code}")
async def together_tell(request: Request, code: str):
    room = rooms.get(code)
    if not room:
        raise HTTPException(404)
    body = await request.json()
    client = str(body.get("client") or "")
    _member(room, request, client)
    if body.get("id") and str(body["id"]) != room["id"]:
        room["id"] = str(body["id"])
        room["info"] = {k: body.get(k) for k in ("title", "subtitle", "poster", "key", "next", "next_subtitle")}
    if "playing" in body:
        room["playing"] = bool(body["playing"])
    if isinstance(body.get("position"), (int, float)):
        room["position"] = max(0.0, float(body["position"]))
    room["at"] = room["touched"] = time.time()
    room["by"] = client
    room["version"] += 1
    _room_changed()
    return _room_view(room)


@app.post("/api/together/{code}/invite")
async def together_invite(request: Request, code: str):
    """Ask another profile to watch along: a notification, and a question in its app. To one's own
    profile: a link that opened in the browser goes on in the installed app."""
    room = rooms.get(code)
    if not room:
        raise HTTPException(404)
    body = await request.json()
    me_id = state.profile_id(request)
    to = str(body.get("to") or me_id)
    names = {p["id"]: p["name"] for p in state.data["profiles"]}
    if to not in names:
        raise HTTPException(400)
    sender = room["host"] if to == me_id else names[me_id]
    room.setdefault("invited", {})[to] = {"from": sender, "at": time.time()}
    if body.get("quiet"):
        return {"ok": True, "told": ""}
    title = str(room["info"].get("title") or "")
    what = " · ".join(str(x) for x in (title, room["info"].get("subtitle")) if x)
    job = asyncio.create_task(push_to(to, {"title": f"{sender} מזמין/ה אותך לצפות ביחד 🍿", "body": what or "לחיצה מצטרפת",
                                           "url": f"/#/together/{code}", "tag": "together-" + code}))
    background.add(job)
    job.add_done_callback(background.discard)
    try:
        if await asyncio.wait_for(asyncio.shield(job), 12):
            return {"ok": True, "told": "phone"}
    except asyncio.TimeoutError:
        return {"ok": True, "told": "phone"}  # Still on its way.
    if to != me_id and await mybot.tell(to, f"🍿 <b>{escape(sender)}</b> מזמין/ה אותך לצפות ביחד: <b>{escape(what)}</b>\nפותחים את Shay's Time, וההזמנה מחכה שם."):
        return {"ok": True, "told": "bot"}
    return {"ok": True, "told": ""}


@app.get("/api/together-invites")
async def together_invites(request: Request):
    """The newest shared viewing this profile was asked to, while someone is still in it."""
    pid = state.profile_id(request)
    asked = [(r["invited"][pid], r) for r in rooms.values()
             if pid in r.get("invited", {}) and r["members"] and time.time() - r["invited"][pid]["at"] < 3 * 3600]
    if not asked:
        return {"invite": None}
    note, room = max(asked, key=lambda x: x[0]["at"])
    return {"invite": {"from": note["from"], "at": note["at"], "room": _room_view(room)}}


@app.delete("/api/together-invites/{code}")
async def decline_together(request: Request, code: str):
    if code in rooms:
        rooms[code].get("invited", {}).pop(state.profile_id(request), None)
    return {"ok": True}


@app.delete("/api/together/{code}")
async def together_leave(code: str, client: str = ""):
    room = rooms.get(code)
    if room:
        room["members"].pop(client[:40], None)
        room["version"] += 1
        _room_changed()
    return {"ok": True}


@app.get("/api/rate")
async def my_ratings(request: Request):
    me = state.person(request)
    titles = await library_titles()
    no = foryou.not_for(me, titles)
    about = me.get("not_for_me") or {}
    marked = [{"key": k, "name": (about.get(k) or {}).get("name") or k, "poster": (about.get(k) or {}).get("poster")}
              for k in foryou.disliked(me)]
    return {"rated": {**(me.get("rated") or {}), **{k: -1 for k in no}}, "hidden": sorted(marked, key=lambda m: m["name"])}


def unmark(me: dict, key: str):
    """Takes back a 👍 or 👎, also one given under a key the title had before."""
    rated, about = me.get("rated") or {}, me.get("not_for_me") or {}
    ident = (about.get(key) or {}).get("id") or ((library_title(key) or {}).get("meta") or {}).get("id")
    for k in [key] + [k for k, a in about.items() if ident and a.get("id") == ident]:
        rated.pop(k, None)
        about.pop(k, None)


@app.post("/api/rate")
async def rate(request: Request):
    """👍 or 👎 on a title (vote 1 or -1; 0 takes it back), for this profile's recommendations."""
    body = await request.json()
    key, vote = str(body.get("key") or "")[:300], body.get("vote")
    if not key or vote not in (1, -1, 0):
        raise HTTPException(400)
    me = state.person(request)
    rated = me.setdefault("rated", {})
    unmark(me, key)
    if vote:
        rated[key] = vote
    title = library_title(key) if vote < 0 else None
    if title:
        me.setdefault("not_for_me", {})[key] = foryou.about_title(title)
    if len(rated) > 2000:
        for k in list(rated)[:len(rated) - 2000]:
            del rated[k]
    state.save()
    return {"ok": True, "vote": vote}


def add_to_list(me: dict, item: dict) -> bool:
    """Puts a title first in My List. False when it is already there."""
    key = str(item["key"])
    if any(m["key"] == key for m in me["mylist"]):
        return False
    title_name = str(item.get("title") or "")[:200]
    me["mylist"].insert(0, {"key": key, "title": title_name, "poster": item.get("poster"), "thumb_id": item.get("thumb_id"),
                            "query": str(item.get("query") or title_name)[:200]})
    # What the show has now is not news; from here on, every new episode is.
    title = library_title(key)
    if title and title.get("kind") == "series":
        me.setdefault("episodes_known", {})[key] = sorted(news.episodes_of(title))
    state.save()
    return True


@app.post("/api/mylist")
async def toggle_mylist(request: Request):
    body = await request.json()
    me = state.person(request)
    key = str(body["key"])
    existing = [m for m in me["mylist"] if m["key"] == key]
    if key in foryou.not_for(me, await library_titles()):
        # Marked "not for me", so the list did not show it: adding it now takes the mark back.
        unmark(me, key)
        added = add_to_list(me, {**body, "key": key}) or True
    elif existing:
        me["mylist"] = [m for m in me["mylist"] if m["key"] != key]
        added = False
    else:
        added = add_to_list(me, {**body, "key": key})
    state.save()
    return {"added": added}


@app.get("/thumb/{vid}")
async def thumb(vid: str):
    local = downloads.thumb_path(vid)
    if local:
        return FileResponse(local, media_type="image/jpeg", headers={"Cache-Control": "max-age=604800"})
    if not telegram.connected():
        raise HTTPException(404)
    try:
        data = await telegram.thumbnail(vid)
    except (KeyError, ValueError):
        data = None
    if not data:
        raise HTTPException(404)
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "max-age=604800"})


RANGE = re.compile(r"bytes=(\d*)-(\d*)")
MIME_BY_EXT = {".mkv": "video/x-matroska", ".mp4": "video/mp4", ".m4v": "video/mp4", ".webm": "video/webm",
               ".mov": "video/quicktime", ".avi": "video/x-msvideo", ".ts": "video/mp2t"}


def mime_for(name: str, fallback: str = "video/mp4") -> str:
    return MIME_BY_EXT.get(Path(name).suffix.lower(), fallback)


@app.api_route("/stream/{vid}", methods=["GET", "HEAD"])
async def stream(vid: str, request: Request, save: int = 0):
    local = downloads.path(vid)
    if local:  # Downloaded: played from the Mac's disk, no internet needed.
        item = downloads.items[vid]
        headers = {"Accept-Ranges": "bytes"}
        filename = None
        if save:
            filename = re.sub(r'[\\/:*?"<>|]+', " ", " ".join(filter(None, [item["title"], item["subtitle"]])) or "video")
            filename = filename.replace("·", "-").strip() + local.suffix
        return FileResponse(local, media_type=mime_for(local.name), headers=headers, filename=filename,
                            content_disposition_type="attachment" if save else "inline")
    if not telegram.connected():
        raise HTTPException(503, "offline")
    try:
        message = await telegram.message(vid)
    except (KeyError, ValueError):
        raise HTTPException(404)
    size = message.document.size
    name = message.file.name or "video.mp4"
    mime = mime_for(name, message.document.mime_type or "video/mp4")

    start, end = 0, size - 1
    status = 200
    match = RANGE.fullmatch(request.headers.get("range", "").strip())
    if match and (match.group(1) or match.group(2)):
        if match.group(1):
            start = int(match.group(1))
            end = int(match.group(2)) if match.group(2) else size - 1
        else:  # bytes=-N: the last N bytes.
            start = max(0, size - int(match.group(2)))
        end = min(end, size - 1)
        if start > end:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
        status = 206

    headers = {
        "Accept-Ranges": "bytes",
        "Content-Length": str(end - start + 1),
        "Content-Disposition": "inline",
    }
    if save:
        ascii_name = re.sub(r"[^A-Za-z0-9._ -]+", "_", name)
        headers["Content-Disposition"] = f'attachment; filename="{ascii_name}"'

    if status == 206:
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    if request.method == "HEAD":
        return Response(status_code=status, headers=headers, media_type=mime)
    return StreamingResponse(warm.read(vid, start, end, size), status_code=status, headers=headers, media_type=mime)


def file_name(vid: str) -> str | None:
    local = downloads.path(vid)
    if local:
        return local.name
    video = catalog.videos.get(vid) or {}
    return video.get("file_name")


def with_token(path: str) -> str:
    return f"{path}?t={PIN_TOKEN}" if PIN else path


def convert_source(vid: str) -> str:
    """Where ffmpeg reads the video: the downloaded file, or this server's own stream."""
    local = downloads.path(vid)
    if local:
        return str(local)
    port = os.environ.get("PORT", "8080")
    return f"http://127.0.0.1:{port}" + with_token(f"/stream/{quote(vid, safe='')}")


@app.post("/api/warm/{vid}")
async def warm_up(vid: str, light: int = 0):
    """Starts fetching the beginning of a video before it is played (see warm.py)."""
    if downloads.path(vid) or not telegram or not telegram.connected():
        return {"started": False}
    space = mac.disk(DATA)
    if space and space["free"] < mac.LOW:
        return {"started": False}  # The Mac is short of room: not now.
    if light and telegram.bots and telegram.bots.is_bot_result(vid):
        return {"started": False}  # Not worth asking a bot for a file only because a page opened.
    try:
        message = await telegram.message(vid)
    except (KeyError, ValueError):
        raise HTTPException(404)
    except Exception:
        return {"started": False}
    return {"started": warm.start(vid, message.document.size, full=not light)}


@app.get("/play/{vid}")
async def play(vid: str, hls: int = 0, force: int = 0):
    """The address the player uses. Safari (hls=1) gets files it cannot play (AVI, MKV...)
    converted on the Mac; everything else, and every other browser, gets the file as it is."""
    name = file_name(vid)
    if name is None and telegram and telegram.connected():
        try:
            name = (await telegram.message(vid)).file.name
        except (KeyError, ValueError):
            pass
    convert = hls and transcoder.available and (force or needs_converting(name))
    target = f"/hls/{quote(vid, safe='')}/index.m3u8" if convert else f"/stream/{quote(vid, safe='')}"
    return Response(status_code=307, headers={"Location": with_token(target), "Cache-Control": "no-store"})


@app.get("/hls/{vid}/index.m3u8")
async def hls_index(vid: str):
    if not transcoder.available or not (VIDEO_ID.fullmatch(vid) or downloads.path(vid)):
        raise HTTPException(404)
    if not downloads.path(vid) and not telegram.connected():
        raise HTTPException(503, "offline")
    duration = await transcoder.duration(vid, convert_source(vid))
    if not duration:
        raise HTTPException(502, "unreadable")
    return Response(hls_playlist(duration, f"?t={PIN_TOKEN}" if PIN else ""),
                    media_type="application/vnd.apple.mpegurl", headers={"Cache-Control": "no-cache"})


@app.get("/hls/{vid}/seg{n:int}.ts")
async def hls_segment(vid: str, n: int):
    if not transcoder.available or n < 0:
        raise HTTPException(404)
    source = convert_source(vid)
    duration = await transcoder.duration(vid, source)
    if not duration or n * SEG >= duration:
        raise HTTPException(404)
    path = await transcoder.segment(vid, source, n)
    if path is None or path.stat().st_size == 0:
        raise HTTPException(502, "conversion failed")
    return FileResponse(path, media_type="video/mp2t", headers={"Cache-Control": "max-age=3600"})


@app.get("/")
async def index():
    # Each file's address carries its date, so a browser never keeps an old copy after an update.
    html = (WEB / "index.html").read_text("utf-8")
    for name in ("updates.js", "app.js", "style.css"):
        html = html.replace(f'"/{name}"', f'"/{name}?v={int((WEB / name).stat().st_mtime)}"')
    return Response(html, media_type="text/html", headers={"Cache-Control": "no-cache"})


app.mount("/", StaticFiles(directory=WEB), name="web")
