"""Every movie of one series of movies, in order: "סדרת הסרטים של מהיר ועצבני", "all harry potter
movies", "סדר הצפייה של מלחמת הכוכבים". The lists are TMDB's collections; the movies that TMDB
keeps outside a collection though they belong with it (Hobbs & Shaw, Rogue One) are added here."""
from __future__ import annotations

import asyncio
import re
import time
from datetime import date

from .categories import _mcu_key as name_key
from .meta import HEBREW, TMDB_IMAGE
from .parse import compact

KEEP = 7 * 86400  # A list, or the lists a name leads to, is asked again after a week.
KEEP_NOTHING = 86400
API = "https://api.themoviedb.org/3/"

# ---------- What was asked for ----------

POLITE = re.compile(r"^(?:(?:אני\s+)?(?:רוצה|מחפש|מחפשת|צריך|צריכה)(?:\s+(?:לראות|לצפות\s+ב))?|(?:תראה|תראי|תביא|תביאי|תן|תני|הראה|תמצא|תמצאי|חפש|תחפש)(?:\s+לי)?"
                    r"|מה|מהי|מהו|את|בבקשה|show\s+me|give\s+me|find(?:\s+me)?|i\s+want(?:\s+to\s+(?:see|watch))?|please|the)\s+", re.I)
SURE_BEFORE = re.compile(r"^(?:(?:סדרת|רשימת|כל|אוסף|סדר)\s+(?:ה)?סרט(?:ים|י)|(?:ה)?סרט(?:ים|י)(?=\s)|(?:סדר|איך)\s+(?:ה)?(?:צפיי?ה|צופים|לראות|לצפות)(?:\s+(?:של|את))?"
                         r"|(?:ב|מה\s+)?(?:איזה\s+)?(?:ה)?סדר\s+(?:של|רואים|לראות|צופים)(?:\s+את)?|(?:ה)?טרילוגי(?:ית|ת|ה)|(?:ה)?סאג(?:ת|ה)"
                         r"|(?:all\s+)?(?:the\s+)?(?:movies|films)\s+(?:of|from|in)|watch(?:ing)?\s+order\s+(?:of|for)|order\s+of)(?:\s+של)?\s+", re.I)
MAYBE_BEFORE = re.compile(r"^(?:כל|סדרת|רשימת|אוסף|all(?:\s+of)?|every)(?:\s+(?:של|the))?\s+", re.I)
SURE_AFTER = re.compile(r"\s+(?:לפי\s+(?:ה)?סדר(?:\s+הנכון)?|בסדר\s+הנכון|סדר\s+(?:ה)?צפיי?ה|(?:כל\s+)?(?:סדרת\s+)?(?:ה)?סרטים|"
                        r"in\s+(?:the\s+right\s+)?order|(?:watch|viewing|movie|chronological)\s+order|(?:all\s+)?movies?\s+(?:series|list)|movies|films|franchise|saga|collection|trilogy|טרילוגיה)$", re.I)
OF = re.compile(r"^(?:של|of)\s+", re.I)

MARVEL = {"מארוול", "מרוול", "מארבל", "marvel", "mcu", "marvelcinematicuniverse", "היקוםהקולנועישלמארוול", "marvelstudios"}
# Kinds and studios, not a series of movies: "סרטי אימה", "כל הסרטים של דיסני".
KINDS = {compact(w) for w in """אימה פעולה אקשן קומדיה דרמה מתח ילדים משפחה מלחמה רומנטיים רומנטי רומנטיקה אנימציה מצוירים דיסני פיקסאר מדע בדיוני מדעבדיוני פנטזיה
    הרפתקאות מערבונים תיעודיים דוקומנטרי דוקו ישראליים ישראלים חדשים חדש ישנים מדובבים מדובב טובים מומלצים קצרים פשע ביוגרפיה ספורט מוזיקה נטפליקס טורקיים הודיים
    קוריאניים אנימה חג חנוכה כריסמס פסח קיץ כל all the הסרטים סרטים הסדרות סדרות העונות הפרקים הכל horror action comedy drama kids family war romance animation disney pixar new old netflix""".split()}
EPISODES = re.compile(r"(?<![\w\u0590-\u05FF])(?:עונה|עונות|העונות|פרק|פרקים|הפרקים|season|episodes?|s\d\d?(?:e\d\d?)?)(?![\w\u0590-\u05FF])", re.I)


def read(query: str) -> tuple[str, str]:
    """The name in a request, and how sure it is that a whole list was asked for: "list",
    "maybe" ("כל הארי פוטר", but also "כל החיים לפניו") or "" (only a name was typed)."""
    text = " ".join(re.sub(r"[?!.,\"״”“]+(?=\s|$)|(?<!\S)[\"״”“]+", " ", query or "").split())
    if not text or len(text) > 100 or EPISODES.search(text):
        return "", ""
    text = re.sub(r"\s+(?:בבקשה|please)$", "", text, flags=re.I)
    said, how = text, ""
    for _ in range(8):
        before = text
        for pattern, means in ((SURE_BEFORE, "list"), (SURE_AFTER, "list"), (MAYBE_BEFORE, "maybe"), (POLITE, None)):
            cut = pattern.sub("", text, count=1).strip()
            if cut and cut != text:
                text = cut
                if means:
                    how = "list" if "list" in (how, means) else "maybe"
                break
        if text == before:
            break
    if how:
        text = OF.sub("", text)
    else:
        text = said  # "The Matrix", "מה קרה ב…": polite words are only that in front of a request.
    if len(compact(text)) < 2 or compact(text) in KINDS or all(compact(w) in KINDS for w in text.split()):
        return "", ""
    return text, how


def is_marvel(name: str) -> bool:
    return compact(name) in MARVEL


# ---------- Movies TMDB keeps outside the collection ----------

# By the English name of the collection, without "the" and "of". "story": every movie in the order of the plot, with its
# year; "also": the ones to add, when the plot has no agreed order.
MORE = {
    "fastandfurious": {"story": [
        ("The Fast and the Furious", 2001), ("2 Fast 2 Furious", 2003), ("Fast & Furious", 2009), ("Fast Five", 2011), ("Fast & Furious 6", 2013),
        ("The Fast and the Furious: Tokyo Drift", 2006), ("Furious 7", 2015), ("The Fate of the Furious", 2017),
        ("Fast & Furious Presents: Hobbs & Shaw", 2019), ("F9", 2021), ("Fast X", 2023)]},
    "starwars": {"story": [
        ("Star Wars: Episode I - The Phantom Menace", 1999), ("Star Wars: Episode II - Attack of the Clones", 2002),
        ("Star Wars: Episode III - Revenge of the Sith", 2005), ("Solo: A Star Wars Story", 2018), ("Rogue One: A Star Wars Story", 2016),
        ("Star Wars", 1977), ("The Empire Strikes Back", 1980), ("Return of the Jedi", 1983), ("The Mandalorian and Grogu", 2026),
        ("Star Wars: The Force Awakens", 2015), ("Star Wars: The Last Jedi", 2017), ("Star Wars: The Rise of Skywalker", 2019)]},
    "harrypotter": {"story": [
        ("Fantastic Beasts and Where to Find Them", 2016), ("Fantastic Beasts: The Crimes of Grindelwald", 2018),
        ("Fantastic Beasts: The Secrets of Dumbledore", 2022), ("Harry Potter and the Philosopher's Stone", 2001),
        ("Harry Potter and the Chamber of Secrets", 2002), ("Harry Potter and the Prisoner of Azkaban", 2004),
        ("Harry Potter and the Goblet of Fire", 2005), ("Harry Potter and the Order of the Phoenix", 2007),
        ("Harry Potter and the Half-Blood Prince", 2009), ("Harry Potter and the Deathly Hallows: Part 1", 2010),
        ("Harry Potter and the Deathly Hallows: Part 2", 2011)]},
    "lordrings": {"story": [
        ("The Lord of the Rings: The War of the Rohirrim", 2024), ("The Hobbit: An Unexpected Journey", 2012),
        ("The Hobbit: The Desolation of Smaug", 2013), ("The Hobbit: The Battle of the Five Armies", 2014),
        ("The Lord of the Rings: The Fellowship of the Ring", 2001), ("The Lord of the Rings: The Two Towers", 2002),
        ("The Lord of the Rings: The Return of the King", 2003)]},
    "conjuring": {"story": [
        ("The Nun", 2018), ("Annabelle: Creation", 2017), ("The Nun II", 2023), ("Annabelle", 2014), ("The Conjuring", 2013),
        ("Annabelle Comes Home", 2019), ("The Conjuring 2", 2016), ("The Conjuring: The Devil Made Me Do It", 2021),
        ("The Conjuring: Last Rites", 2025)]},
    "despicableme": {"also": [("Minions", 2015), ("Minions: The Rise of Gru", 2022)]},
    "shrek": {"also": [("Puss in Boots", 2011), ("Puss in Boots: The Last Wish", 2022)]},
    "johnwick": {"also": [("Ballerina", 2025)]},
    "transformers": {"also": [("Bumblebee", 2018)]},
    "xmen": {"also": [("X-Men Origins: Wolverine", 2009), ("The Wolverine", 2013), ("Logan", 2017)]},
    "rocky": {"also": [("Creed", 2015), ("Creed II", 2018), ("Creed III", 2023)]},
    "alien": {"also": [("Prometheus", 2012), ("Alien: Covenant", 2017), ("Alien: Romulus", 2024)]},
    "madagascar": {"also": [("Penguins of Madagascar", 2014)]},
    "oceans": {"also": [("Ocean's Eight", 2018)]},
    "toystory": {"also": [("Lightyear", 2022)]},
}


def more_for(name: str) -> dict:
    return MORE.get(compact(re.sub(r"\s+(?:collection|universe|saga)\b", "", _words(name)))) or {}


def _year(day: str | None) -> int | None:
    return int(day[:4]) if (day or "")[:4].isdigit() else None


def _tail(name: str) -> str:
    """"Star Wars: The Mandalorian and Grogu" and "The Mandalorian and Grogu" are one movie."""
    return name_key(re.split(r":\s+", name or "")[-1])


def same_movie(name: str, year: int | None, other: str, other_year: int | None) -> bool:
    if year and other_year and abs(year - other_year) > 1:
        return False
    return bool(name_key(name)) and (name_key(name) == name_key(other) or (year == other_year and _tail(name) == _tail(other)))


def with_order(parts: list[dict], more: dict) -> list[dict]:
    """The movies by the day they came out, each with its place in the plot when it is known."""
    parts = sorted(parts, key=lambda p: p["date"] or "9999")
    story = more.get("story") or []
    if story:
        placed = {}
        for place, (name, year) in enumerate(story):
            fits = [p for p in parts if p["id"] not in placed and p["year"] == year]
            exact = [p for p in fits if same_movie(name, year, p["en"], p["year"])]
            if exact or len(fits) == 1:
                placed[(exact or fits)[0]["id"]] = place
        for p in parts:
            p["story"] = placed.get(p["id"], len(story) + parts.index(p))  # A new one: after all of them.
    return parts


# ---------- Does a list answer a name ----------

def _words(text: str) -> str:
    text = re.sub(r"['’׳`]", "", (text or "").lower()).replace("&", " and ")
    return " ".join(w for w in re.split(r"[\W_]+", text) if w and w not in ("the", "of"))


def fit(name: str, saga: dict) -> int:
    """2: the list or one of its movies begins with the name; 1: the name is a whole word in it."""
    want = _words(name)
    if len(want) < 2:
        return 0
    best = 0
    for text in [saga["name"], saga["en"], *(n for p in saga["parts"] for n in (p["name"], p["en"]))]:
        have = _words(text)
        if have == want or have.startswith(want + " "):
            return 2
        if re.search(r"(?:^| )[ובהלמש]?" + re.escape(want) + r"(?: |$)", have):
            best = 1
    return best


class Sagas:
    def __init__(self, meta):
        self.meta = meta

    async def _get(self, path: str, **params) -> dict:
        response = await self.meta.http.get(API + path, params={"api_key": self.meta.tmdb_key, **params})
        response.raise_for_status()
        body = response.json()
        return body if isinstance(body, dict) else {}

    def _known(self, key: str):
        entry = self.meta.cache.get(key)
        if isinstance(entry, dict) and time.time() - entry.get("at", 0) < (KEEP if entry.get("value") else KEEP_NOTHING):
            return entry
        return None

    def _keep(self, key: str, value):
        self.meta.cache[key] = {"at": time.time(), "value": value}
        self.meta.dirty = True
        return value

    async def saga(self, ident) -> dict | None:
        """One list: {id, name, en, votes, story, parts: [{id, name, en, year, date, poster, extra, story}]}."""
        if not self.meta.tmdb_key or not str(ident).isdigit():
            return None
        key = f"saga|{ident}"
        known = self._known(key)
        if known:
            return known["value"]
        he, en = await asyncio.gather(self._get(f"collection/{ident}", language="he-IL"), self._get(f"collection/{ident}", language="en-US"))
        english = {p.get("id"): p.get("title") or "" for p in en.get("parts") or []}
        parts = [self._part(p, english.get(p.get("id"))) for p in he.get("parts") or [] if p.get("id") and not p.get("adult")]
        more = more_for(en.get("name") or "")
        wanted = [(n, y) for n, y in (more.get("also") or more.get("story") or []) if not any(
            same_movie(n, y, p["en"], p["year"]) for p in parts)]
        if more.get("story"):  # A movie of that year that is in already is that one, under another name.
            wanted = [(n, y) for n, y in wanted if not any(p["year"] == y for p in parts)]
        for extra in await asyncio.gather(*(self._movie(n, y) for n, y in wanted)):
            if extra and extra["id"] not in {p["id"] for p in parts}:
                parts.append({**extra, "extra": True})
        parts = [p for p in parts if p["name"]]
        if len(parts) < 2:
            return self._keep(key, None)
        name = re.sub(r"\s*[-–:]?\s*(?:אוסף|סדרת הסרטים|collection)\s*$|^(?:אוסף|סדרת)\s+", "", he.get("name") or "", flags=re.I).strip()
        name_en = re.sub(r"\s+collection\s*$", "", en.get("name") or "", flags=re.I).strip()
        return self._keep(key, {"id": int(ident), "name": name or name_en, "en": name_en, "votes": sum(p.pop("votes") for p in parts),
                                "story": bool(more.get("story")), "parts": with_order(parts, more)})

    @staticmethod
    def _part(p: dict, english: str | None = None) -> dict:
        original = p.get("original_title") or ""
        return {"id": f"tmdb:movie:{p['id']}", "name": p.get("title") or original, "en": english or original or p.get("title") or "",
                "date": p.get("release_date") or "", "year": _year(p.get("release_date")), "votes": p.get("vote_count") or 0,
                "poster": TMDB_IMAGE + "w185" + p["poster_path"] if p.get("poster_path") else None}

    async def _movie(self, name: str, year: int) -> dict | None:
        """A movie by its exact English name and year; never one that is only alike."""
        body = await self._get("search/movie", query=name, language="he-IL", include_adult="false", primary_release_year=year)
        for r in body.get("results") or []:
            if same_movie(name, year, r.get("original_title") or "", _year(r.get("release_date"))):
                return self._part(r)
        return None

    async def find(self, name: str, english: list[str] = (), sure: bool = True) -> list[dict]:
        """The lists a name leads to, the best known first. Not sure that a list was asked for:
        only those that begin with the name and that many people know."""
        if not self.meta.tmdb_key:
            return []
        key = f"sagas|{_words(name)}"
        known = self._known(key)
        ids = known["value"] if known else self._keep(key, await self._ids([name, *english[:1]]))
        found = [s for s in await asyncio.gather(*(self.saga(i) for i in ids or [])) if s]
        scored = [(max(fit(n, s) for n in [name, *english[:1]]), s) for s in found]
        kept = [s for score, s in scored if score >= (1 if sure else 2) and (sure or s["votes"] >= 1000)]
        kept.sort(key=lambda s: -s["votes"])
        return [s for i, s in enumerate(kept) if i == 0 or s["votes"] >= max(300, kept[0]["votes"] / 50)][:5]

    async def _ids(self, names: list[str]) -> list[int]:
        """The collections whose name, or one of whose movies' names, is like one of these."""
        ids: list[int] = []
        for name in names:
            language = "he-IL" if HEBREW.search(name) else "en-US"
            lists, movies = await asyncio.gather(self._get("search/collection", query=name, language=language, include_adult="false"),
                                                 self._get("search/movie", query=name, language=language, include_adult="false"))
            top = sorted((movies.get("results") or [])[:10], key=lambda m: -(m.get("vote_count") or 0))[:3]
            details = await asyncio.gather(*(self._get(f"movie/{m['id']}", language=language) for m in top if m.get("id")))
            ids += [(d.get("belongs_to_collection") or {}).get("id") for d in details]
            ids += [c.get("id") for c in (lists.get("results") or [])[:6] if not c.get("adult")]
        return list(dict.fromkeys(i for i in ids if i))[:10]


# ---------- What of it is here ----------

def with_library(saga: dict, titles: list[dict], today: str | None = None) -> list[dict]:
    """Each movie with the title of the library (or found by a search) that is it, if any."""
    today = today or date.today().isoformat()
    by_id, by_name = {}, {}
    for t in titles:
        if t["kind"] != "movie" or "~apart" in t["key"]:
            continue
        m = t.get("meta") or {}
        ident = str(m.get("id") or "")
        by_id.setdefault(ident, t)
        if not ident.startswith("tmdb:"):  # TMDB knows which movie it is: the name is not asked.
            for n in {m.get("original"), m.get("name_en"), m.get("name"), t.get("title")}:
                if n:
                    by_name.setdefault(name_key(n), []).append(t)
    out = []
    for p in saga["parts"]:
        t = by_id.get(p["id"])
        if not t:
            for n in dict.fromkeys((name_key(p["en"]), name_key(p["name"]))):
                for one in by_name.get(n, []):
                    year = (one.get("meta") or {}).get("year") or one.get("year")
                    if n and year and p["year"] and abs(year - p["year"]) <= 1:
                        t = t or one
        out.append({**p, "key": t["key"] if t else None, "out": bool(p["date"]) and p["date"] <= today})
    return out


class Hunt:
    """Searching Telegram for everything missing from a list, one movie at a time."""

    PAUSE = 4  # Seconds between two movies, so Telegram is never asked in a burst.

    def __init__(self, look, waits):
        """look(part) -> whether it is here now; waits() -> seconds Telegram asked to wait."""
        self.look, self.waits = look, waits
        self.jobs: dict[int, dict] = {}
        self.lock: asyncio.Lock | None = None

    def start(self, saga: dict, missing: list[dict]) -> dict:
        job = self.jobs.get(saga["id"])
        if job and job["running"]:
            return job
        job = self.jobs[saga["id"]] = {"running": True, "total": len(missing), "done": 0, "found": 0, "now": None, "none": [], "stopped": False}
        job["task"] = asyncio.create_task(self._run(job, missing))
        return job

    async def _run(self, job: dict, missing: list[dict]):
        if self.lock is None:
            self.lock = asyncio.Lock()
        try:
            async with self.lock:
                failed = 0
                for i, part in enumerate(missing):
                    if i:
                        await asyncio.sleep(self.PAUSE)
                    job["now"] = part["name"]
                    try:
                        here = await self.look(part)
                        failed = 0
                    except Exception as error:
                        print(f"[saga] could not search for {part['en']!r}: {error!r}")
                        failed += 1
                        if failed >= 2:  # Telegram is away: what was not asked is not "not found".
                            job["stopped"] = True
                            return
                        continue
                    wait = self.waits() or 0
                    if wait > 120:
                        job["stopped"] = True
                    elif wait:
                        await asyncio.sleep(wait)
                    job["done"] += 1
                    if here:
                        job["found"] += 1
                    elif not wait:
                        job["none"].append(part["id"])
                    if job["stopped"]:
                        return
        finally:
            job["running"], job["now"] = False, None

    def public(self, ident) -> dict | None:
        job = self.jobs.get(int(ident))
        return {k: v for k, v in job.items() if k != "task"} if job else None
