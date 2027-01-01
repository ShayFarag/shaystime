"""Studios, channels and genres: which shelves a title belongs on, from what TMDB/TVmaze/iTunes
say about it (studios, networks, genres, language) and from words in its name, files and chats."""

from __future__ import annotations

import re

from .parse import compact

# Words that services use for genres, made into one small vocabulary.
GENRE_WORDS = [
    ("anime", "anime"), ("anim", "animation"), ("cartoon", "animation"),
    ("action", "action"), ("adventure", "adventure"), ("comedy", "comedy"), ("crime", "crime"),
    ("docu", "documentary"), ("drama", "drama"), ("soap", "drama"), ("famil", "family"), ("kid", "kids"),
    ("children", "kids"), ("fantasy", "fantasy"), ("sci", "scifi"), ("horror", "horror"),
    ("romance", "romance"), ("thriller", "thriller"), ("mystery", "thriller"), ("espionage", "thriller"),
    ("supernatural", "fantasy"), ("reality", "reality"), ("talk", "talk"), ("variety", "talk"),
    ("game show", "talk"), ("news", "news"), ("food", "food"), ("war", "war"), ("history", "history"),
    ("music", "music"), ("sport", "sports"), ("western", "western"), ("nature", "documentary"),
]

TMDB_GENRES = {
    28: "action", 12: "adventure", 16: "animation", 35: "comedy", 80: "crime", 99: "documentary",
    18: "drama", 10751: "family", 14: "fantasy", 36: "history", 27: "horror", 10402: "music",
    9648: "mystery", 10749: "romance", 878: "science fiction", 10770: "drama", 53: "thriller",
    10752: "war", 37: "western", 10759: "action adventure", 10762: "kids", 10763: "news",
    10764: "reality", 10765: "sci-fi fantasy", 10766: "soap", 10767: "talk", 10768: "war",
}


def normalize_genres(names) -> list[str]:
    """['Action & Adventure', 'Kids & Family'] → ['action', 'adventure', 'kids', 'family']."""
    out: list[str] = []
    for name in names or []:
        if isinstance(name, int):
            name = TMDB_GENRES.get(name, "")
        low = str(name).lower()
        for word, genre in GENRE_WORDS:
            if word in low and genre not in out:
                if word == "anim" and "anime" in low:
                    continue
                out.append(genre)
    return out


def _words(pattern: str) -> re.Pattern:
    """A pattern for whole words, in Hebrew too (\\b does not see Hebrew letters as letters)."""
    return re.compile(rf"(?<![\w֐-׿])(?:{pattern})(?![\w֐-׿])", re.IGNORECASE)


# id, name on the shelf, color, studios/networks pattern, words in names pattern, words in chat names.
STUDIOS = [
    ("marvel", "מארוול", "#c8102e", r"marvel", r"מארוול|מארבל|marvel", None),
    ("disney", "דיסני ופיקסאר", "#1d4fb8", r"disney|pixar", r"דיסני|פיקסאר|disney|pixar", r"דיסני|disney"),
    ("dc", "די.סי", "#0476f2", r"dc comics|dc entertainment|dc films|dc studios|^dc$", r"dc comics|די ?סי קומיקס", None),
    ("starwars", "מלחמת הכוכבים", "#2b2b2b", r"lucasfilm", r"מלחמת הכוכבים|star wars", None),
    ("netflix", "נטפליקס", "#b20710", r"netflix", r"נטפליקס|netflix", None),
    ("hbo", "אייץ׳ בי או", "#5b2bd6", r"hbo|^max$|^hbo max$", r"hbo", None),
    ("apple", "אפל טי.וי+", "#3a3a3c", r"apple tv", r"apple tv\+?|אפל טיוי", None),
    ("amazon", "פריים וידאו", "#0f79af", r"prime video|amazon", r"פריים וידאו|prime video|amazon prime", None),
    ("keshet", "קשת 12", "#e8a317", r"keshet|קשת|channel 12", r"קשת 12|קשת|ערוץ 12|מאקו|mako", r"קשת|ערוץ 12"),
    ("reshet", "רשת 13", "#e4002b", r"reshet|רשת|channel 13", r"רשת 13|ערוץ 13", r"רשת 13|ערוץ 13"),
    ("kan", "כאן 11", "#2f6db5", r"^kan\b|kan 11|כאן|israeli public broadcasting", r"כאן 11|כאן חינוכית", r"כאן 11|כאן חינוכית"),
    ("yes", "יס", "#13a538", r"^yes\b|yes studios|yes tv|yes drama|yes oh", r"yes סטודיוס|yes studios", None),
    ("hot", "הוט", "#d6001c", r"^hot\b|hot 3|hot studios|hot8|hot zone", r"הוט 3|hot 3", None),
    ("bbc", "בי.בי.סי", "#3d3d3d", r"\bbbc\b", r"bbc", None),
    ("natgeo", "נשיונל ג׳יאוגרפיק", "#c99a00", r"national geographic|nat geo", r"נשיונל ג'?יאוגרפיק|national geographic", None),
    ("nick", "ניקלודיאון", "#f26a00", r"nickelodeon|nick jr", r"ניקלודיאון|nickelodeon", r"ניקלודיאון"),
    ("cartoonnetwork", "קרטון נטוורק", "#1c1c1c", r"cartoon network", r"קרטון נטוורק|cartoon network", None),
]

GENRES = [
    ("israeli", "ישראלי", "#2f6db5"),
    ("dubbed", "מדובב לעברית", "#c49a45"),
    ("kids", "ילדים ומשפחה", "#f2a33a"),
    ("animation", "מצוירים", "#4fb3b0"),
    ("anime", "אנימה", "#e5487f"),
    ("reality", "ריאליטי", "#d0785c"),
    ("cooking", "בישול ואוכל", "#8c6b3f"),
    ("shows", "תוכניות ובידור", "#8a7fd0"),
    ("documentary", "דוקו", "#5b7f5b"),
    ("comedy", "קומדיה", "#e0c068"),
    ("action", "אקשן והרפתקאות", "#b8442f"),
    ("crime", "פשע ומתח", "#4a4a5e"),
    ("scifi", "מדע בדיוני ופנטזיה", "#3c5aa6"),
    ("horror", "אימה", "#5a1414"),
    ("romance", "רומנטיקה", "#b07aa1"),
    ("drama", "דרמה", "#6a5d7b"),
    ("true", "מבוסס על סיפור אמיתי", "#7a6a3a"),
    ("book", "מבוסס על ספר", "#6b5a4a"),
    ("korean", "קוריאני", "#3a7ca5"),
    ("turkish", "טורקי", "#a33a3a"),
    ("spanish", "ספרדית", "#c4703a"),
]

_STUDIO_RULES = [
    (sid, re.compile(studio, re.IGNORECASE), _words(words), _words(chats) if chats else None)
    for sid, _name, _color, studio, words, chats in STUDIOS
]
DUBBED = _words(r"מדובב|מדובבת|מדובבים|בדיבוב|דיבוב|dubbed|heb ?dub")
ANIME = _words(r"אנימה|anime")
CARTOONS = _words(r"מצויר|מצוירת|מצוירים|אנימציה|animated|cartoons?")
KIDS = _words(r"ילדים|לילדים|לפעוטות|kids")
COOKING = _words(r"בישול|מבשלים|מטבח|שף|שפים|מאסטר ?שף|אפייה|קונדיטור|cook(?:ing)?|chef|bak(?:e|ing)|kitchen")
REALITY = _words(r"ריאליטי|האח הגדול|הישרדות|האחת|חתונה ממבט ראשון|הכוכב הבא|reality")

TRUE_STORY = re.compile(r"(?:סיפור(?:ו|ה|ם|ם של)?|מקרה|אירועים|מקרים)\s+ה?אמית(?:י|יים)(?!\w)|true (?:story|events)|based on real", re.IGNORECASE)
FROM_BOOK = re.compile(r"(?:מבוסס(?:ת|ים|ות)?|עיבוד(?: קולנועי| טלוויזיוני)?)\s+(?:על|ל)\s*(?:פי\s+)?(?:ה?ספר|ספר[וה]|ה?רומן|רב[- ־]?ה?מכר)|based on (?:the|a) (?:\w+ )?(?:novel|book)", re.IGNORECASE)

NOT_ABOUT_IT = re.compile(r"[#@]\S+|https?://\S+|t\.me/\S+")

INFO = {sid: (name, color, "studio") for sid, name, color, *_ in STUDIOS} | {
    gid: (name, color, "genre") for gid, name, color in GENRES
}


def sample_text(t: dict, limit: int = 60) -> str:
    """File names and captions of a title, up to a limit (a show can have thousands)."""
    versions = list(t.get("versions") or [])
    for season in t.get("seasons") or []:
        for episode in season.get("episodes") or []:
            versions.extend(episode.get("versions") or [])
            if len(versions) >= limit:
                break
    text = " ".join(f"{v.get('file_name') or ''} {v.get('caption') or ''}" for v in versions[:limit])
    return NOT_ABOUT_IT.sub(" ", text)  # Hashtags, @channels and links say little about the video.


def tags_for(t: dict) -> list[str]:
    """The shelves a title is on, studios first, then genres."""
    m = t.get("meta") or {}
    genres = set(m.get("genres") or [])
    studios = [s.lower() for s in m.get("studios") or []]
    lang = m.get("lang") or ""
    countries = set(m.get("countries") or [])
    names = " ".join(filter(None, [t.get("title"), m.get("name"), m.get("original")]))
    files = sample_text(t)
    chats = " ".join(t.get("sources") or [])
    about = f"{names} {m.get('overview') or ''}"
    tags: list[str] = []

    for sid, studio, words, chat_words in _STUDIO_RULES:
        if any(studio.search(s) for s in studios) or words.search(names) or words.search(files) or (
            chat_words and chat_words.search(chats)
        ):
            tags.append(sid)

    israeli = lang == "he" or "IL" in countries or any(s in tags for s in ("keshet", "reshet", "kan", "yes", "hot"))
    if israeli:
        tags.append("israeli")
    if DUBBED.search(files) or DUBBED.search(names) or DUBBED.search(chats):
        tags.append("dubbed")
    anime = "anime" in genres or ("animation" in genres and lang in ("ja", "zh")) or ANIME.search(names) or ANIME.search(chats)
    age = m.get("age")
    grown_up = age in ("adult", "teen")
    for_children = "kids" in genres or "family" in genres or KIDS.search(chats) or KIDS.search(names) or any(
        s in tags for s in ("nick", "cartoonnetwork")
    )
    # Cartoons for grown-ups (Family Guy, Rick and Morty…) are not on the cartoons shelf: a
    # cartoon is there when it is rated for children, or made for families, or dubbed to Hebrew.
    cartoon = not anime and ("animation" in genres or CARTOONS.search(names) or CARTOONS.search(chats)) and not grown_up and (
        age in ("kids", "all") or for_children or "dubbed" in tags or "disney" in tags or (t.get("kind") == "movie" and age is None)
    )
    if for_children and age != "adult":
        tags.append("kids")
    if cartoon:
        tags.append("animation")
    if anime:
        tags.append("anime")
    if "reality" in genres or REALITY.search(names):
        tags.append("reality")
    if "food" in genres or COOKING.search(about) or COOKING.search(chats):
        tags.append("cooking")
    if genres & {"talk", "news"}:
        tags.append("shows")
    if "documentary" in genres:
        tags.append("documentary")
    if "comedy" in genres:
        tags.append("comedy")
    if genres & {"action", "adventure", "war", "western"}:
        tags.append("action")
    if genres & {"crime", "thriller"}:
        tags.append("crime")
    if genres & {"scifi", "fantasy"}:
        tags.append("scifi")
    if "horror" in genres:
        tags.append("horror")
    if "romance" in genres:
        tags.append("romance")
    if "drama" in genres:
        tags.append("drama")
    themes, overview = m.get("themes") or [], m.get("overview") or ""
    if "true" in themes or TRUE_STORY.search(overview):
        tags.append("true")
    if "book" in themes or FROM_BOOK.search(overview):
        tags.append("book")
    if lang == "ko":
        tags.append("korean")
    if lang == "tr":
        tags.append("turkish")
    if lang == "es":
        tags.append("spanish")
    return tags


def shelves(titles: list[dict]) -> list[dict]:
    """Every shelf that has titles, with how many and a few posters for its tile."""
    counts: dict[str, list[dict]] = {}
    for t in titles:
        for tag in t.get("tags") or []:
            counts.setdefault(tag, []).append(t)
    out = []
    for sid in [s[0] for s in STUDIOS] + [g[0] for g in GENRES]:
        members = counts.get(sid) or []
        if not members:
            continue
        name, color, group = INFO[sid]
        posters = [m["meta"]["poster"] for m in members if m.get("meta") and m["meta"].get("poster")][:3]
        out.append({"id": sid, "name": name, "color": color, "group": group, "count": len(members), "posters": posters})
    if any(sid == "marvel" for sid in counts):
        out.insert(0, {"id": "marvel-order", "name": "מארוול: סדר הצפייה", "color": "#8e0b1f", "group": "studio",
                       "count": None, "posters": []})
    return out


# Marvel's own watching order: "MCU Complete Timeline" of marvel.com and Disney+
# (marvel.com/articles/movies/mcu-timeline-order-disney-plus), each season of a show in its place.
# (name, the day it came out, kind, season); "short" is a Marvel One-Shot, a film of a few minutes.
MARVEL_STORY = [
    ("Eyes of Wakanda", "2025-08-01", "series", 1),
    ("Captain America: The First Avenger", "2011-07-22", "movie", None),
    ("Agent Carter", "2013-09-03", "short", None),
    ("Captain Marvel", "2019-03-08", "movie", None),
    ("Iron Man", "2008-05-02", "movie", None),
    ("Iron Man 2", "2010-05-07", "movie", None),
    ("The Incredible Hulk", "2008-06-13", "movie", None),
    ("A Funny Thing Happened on the Way to Thor's Hammer", "2011-10-25", "short", None),
    ("Thor", "2011-05-06", "movie", None),
    ("The Consultant", "2011-09-13", "short", None),
    ("The Avengers", "2012-05-04", "movie", None),
    ("Item 47", "2012-09-25", "short", None),
    ("Thor: The Dark World", "2013-11-08", "movie", None),
    ("Iron Man 3", "2013-05-03", "movie", None),
    ("All Hail the King", "2014-02-04", "short", None),
    ("Captain America: The Winter Soldier", "2014-04-04", "movie", None),
    ("Guardians of the Galaxy", "2014-08-01", "movie", None),
    ("Guardians of the Galaxy Vol. 2", "2017-05-05", "movie", None),
    ("I Am Groot", "2022-08-10", "series", 1),
    ("I Am Groot", "2023-09-06", "series", 2),
    ("Daredevil", "2015-04-10", "series", 1),
    ("Jessica Jones", "2015-11-20", "series", 1),
    ("Avengers: Age of Ultron", "2015-05-01", "movie", None),
    ("Ant-Man", "2015-07-17", "movie", None),
    ("Daredevil", "2016-03-18", "series", 2),
    ("Luke Cage", "2016-09-30", "series", 1),
    ("Iron Fist", "2017-03-17", "series", 1),
    ("The Defenders", "2017-08-18", "series", 1),
    ("Captain America: Civil War", "2016-05-06", "movie", None),
    ("Black Widow", "2021-07-09", "movie", None),
    ("Black Panther", "2018-02-16", "movie", None),
    ("Spider-Man: Homecoming", "2017-07-07", "movie", None),
    ("The Punisher", "2017-11-17", "series", 1),
    ("Doctor Strange", "2016-11-04", "movie", None),
    ("Jessica Jones", "2018-03-08", "series", 2),
    ("Luke Cage", "2018-06-22", "series", 2),
    ("Iron Fist", "2018-09-07", "series", 2),
    ("Daredevil", "2018-10-19", "series", 3),
    ("Thor: Ragnarok", "2017-11-03", "movie", None),
    ("The Punisher", "2019-01-18", "series", 2),
    ("Jessica Jones", "2019-06-14", "series", 3),
    ("Ant-Man and the Wasp", "2018-07-06", "movie", None),
    ("Avengers: Infinity War", "2018-04-27", "movie", None),
    ("Avengers: Endgame", "2019-04-26", "movie", None),
    ("Loki", "2021-06-09", "series", 1),
    ("What If...?", "2021-08-11", "series", 1),
    ("Marvel Zombies", "2025-09-24", "series", 1),
    ("WandaVision", "2021-01-15", "series", 1),
    ("Shang-Chi and the Legend of the Ten Rings", "2021-09-03", "movie", None),
    ("The Falcon and the Winter Soldier", "2021-03-19", "series", 1),
    ("Spider-Man: Far From Home", "2019-07-02", "movie", None),
    ("Eternals", "2021-11-05", "movie", None),
    ("Spider-Man: No Way Home", "2021-12-17", "movie", None),
    ("Doctor Strange in the Multiverse of Madness", "2022-05-06", "movie", None),
    ("Hawkeye", "2021-11-24", "series", 1),
    ("Moon Knight", "2022-03-30", "series", 1),
    ("Black Panther: Wakanda Forever", "2022-11-11", "movie", None),
    ("Echo", "2024-01-09", "series", 1),
    ("She-Hulk: Attorney at Law", "2022-08-18", "series", 1),
    ("Ms. Marvel", "2022-06-08", "series", 1),
    ("Thor: Love and Thunder", "2022-07-08", "movie", None),
    ("Ironheart", "2025-06-24", "series", 1),
    ("Werewolf by Night", "2022-10-07", "movie", None),
    ("The Guardians of the Galaxy Holiday Special", "2022-11-25", "movie", None),
    ("Ant-Man and the Wasp: Quantumania", "2023-02-17", "movie", None),
    ("Guardians of the Galaxy Vol. 3", "2023-05-05", "movie", None),
    ("Secret Invasion", "2023-06-21", "series", 1),
    ("The Marvels", "2023-11-10", "movie", None),
    ("Loki", "2023-10-05", "series", 2),
    ("What If...?", "2023-12-22", "series", 2),
    ("Deadpool & Wolverine", "2024-07-26", "movie", None),
    ("Agatha All Along", "2024-09-18", "series", 1),
    ("What If...?", "2024-12-22", "series", 3),
    ("Daredevil: Born Again", "2025-03-04", "series", 1),
    ("Captain America: Brave New World", "2025-02-14", "movie", None),
    ("Thunderbolts*", "2025-05-02", "movie", None),
    ("The Fantastic Four: First Steps", "2025-07-25", "movie", None),
    ("Wonder Man", "2026-01-27", "series", 1),
]
# Out since Marvel last updated its list: at its end, by the day they came out.
MARVEL_SINCE = [
    ("Daredevil: Born Again", "2026-03-24", "series", 2),
    ("The Punisher: One Last Kill", "2026-05-12", "movie", None),
    ("Spider-Man: Brand New Day", "2026-07-31", "movie", None),
    ("VisionQuest", "2026-10-13", "series", 1),
    ("Avengers: Doomsday", "2026-12-18", "movie", None),
]


def _mcu_key(name: str) -> str:
    name = re.sub(r"^marvel(?:['’]s| studios['’]?| one-shot:?)\s+", "", name or "", flags=re.IGNORECASE)
    name = re.sub(r"^the\s+", "", name, flags=re.IGNORECASE).replace("&", "and")
    return compact(re.sub(r"\bfantastic 4\b", "Fantastic Four", name, flags=re.IGNORECASE))


def marvel_order(titles: list[dict], order: str = "story") -> list[dict]:
    """The MCU in watching order: each entry with the library title that is it, if there is one,
    and for a season of a show, whether that season is in. Matched by the original (English)
    name and year, or by an English file name."""
    by_name: dict[str, list[dict]] = {}
    for t in titles:
        m = t.get("meta") or {}
        for name in {m.get("original"), m.get("name_en"), m.get("name"), t.get("title")}:
            if name:
                by_name.setdefault(_mcu_key(name), []).append(t)
    everything = MARVEL_STORY + MARVEL_SINCE
    started = {}  # A show goes by the year of its first season.
    for name, released, kind, season in everything:
        if kind == "series":
            started[name] = min(started.get(name, 9999), int(released[:4]))
    entries = []
    for position, (name, released, kind, season) in enumerate(everything, 1):
        year = int(released[:4])
        found = None
        for t in by_name.get(_mcu_key(name), []):
            t_year = (t.get("meta") or {}).get("year") or t.get("year")
            if kind == "series":
                # Files of a later season may carry its own year.
                same_year = not t_year or started[name] - 1 <= t_year <= year + 1
            else:
                same_year = not t_year or abs(t_year - year) <= 1
            if t["kind"] == ("series" if kind == "series" else "movie") and same_year:
                found = t
                break
        here = bool(found) and (season is None or any(s["season"] == season for s in found.get("seasons") or []))
        entries.append({"position": position, "name": name, "year": year, "released": released, "kind": kind, "season": season,
                        "since": position > len(MARVEL_STORY), "key": found["key"] if found else None, "here": here})
    if order == "release":
        entries.sort(key=lambda e: e["released"])
    return entries
