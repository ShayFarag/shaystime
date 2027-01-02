"""The short questionnaire "what do you like to watch": what it asks, and what an answer says
about a title. An answer is the profile's own word, so it counts from the first day, when there
is nothing watched to learn from, and keeps tipping the choice later."""
from __future__ import annotations

import math
import re

# What a story is about, from TMDB's keywords (always English).
THEMES = {
    "true": r"^(?:based on )?(?:a )?true stor(?:y|ies)|^(?:based on|inspired by) (?:a |actual |real |true )+(?:story|stories|events?|life|person|crime)|^true crime|^biography$|^biographical|^based on memoir|^biopic",
    "book": r"^based on (?:a |an )?(?:[\w' ]+ )?(?:novel|book|short story|memoir)",
    "spy": r"\bspy\b|espionage|secret agent|\bcia\b|mossad|undercover|\bmi6\b|\bkgb\b",
    "heist": r"heist|robbery|con artist|con man|\bthief\b|\bthieves\b|bank robber|scam",
    "hero": r"superhero|based on comic",
    "survival": r"survival|stranded|shipwreck|plane crash|castaway|disaster",
    "time": r"time travel|time loop|parallel (?:world|universe)|alternate (?:reality|timeline)",
    "law": r"courtroom|lawyer|\btrial\b|law firm|legal (?:drama|thriller)|\bjudge\b",
    "killer": r"serial killer|murder investigation|detective|whodunit|murder mystery",
    "doctors": r"\bdoctor\b|hospital|surgeon|medical (?:drama|examiner)",
    "growing": r"coming of age|high school|teenage|friendship",
    "end": r"dystopia|apocalypse|apocalyptic|zombie|end of the world|pandemic",
    "sport": r"\bsports?\b|football|basketball|boxing|\bboxer\b|\bracing\b|athlete",
    "music": r"\bmusic\b|musical|musician|\bsinger\b|rock band",
    "revenge": r"revenge|vengeance|vigilante",
    "history": r"world war|historical (?:fiction|drama|event)|period drama|holocaust|ancient rome|19th century",
}
_THEMES = {t: re.compile(p) for t, p in THEMES.items()}

GENRES = [
    ("comedy", "😂 קומדיה", {"tag:comedy"}), ("drama", "🎭 דרמה", {"tag:drama"}), ("action", "💥 אקשן והרפתקאות", {"tag:action"}),
    ("crime", "🔎 פשע ומתח", {"tag:crime"}), ("scifi", "🚀 מדע בדיוני ופנטזיה", {"tag:scifi"}), ("horror", "👻 אימה", {"tag:horror"}),
    ("romance", "❤️ רומנטיקה", {"tag:romance"}), ("documentary", "🎥 דוקו", {"tag:documentary"}), ("reality", "🏆 ריאליטי", {"tag:reality"}),
    ("cooking", "🍳 בישול ואוכל", {"tag:cooking"}), ("animation", "🎨 מצוירים", {"tag:animation"}), ("anime", "🌸 אנימה", {"tag:anime"}),
    ("kids", "👨‍👩‍👧 ילדים ומשפחה", {"tag:kids"}), ("shows", "🎤 תוכניות ובידור", {"tag:shows"}),
]
STORIES = [
    ("true", "📰 מבוסס על סיפור אמיתי", {"tag:true"}), ("book", "📚 מבוסס על ספר", {"tag:book"}),
    ("history", "🏰 היסטוריה ומלחמות", {"genre:history", "genre:war", "theme:history"}), ("killer", "🕵️ חקירות ורוצחים", {"theme:killer"}),
    ("spy", "🕶️ ריגול", {"theme:spy"}), ("heist", "💰 שוד ועוקצים", {"theme:heist"}), ("law", "⚖️ בתי משפט", {"theme:law"}),
    ("hero", "🦸 גיבורי על", {"theme:hero", "tag:marvel", "tag:dc"}), ("survival", "🏝️ הישרדות ואסונות", {"theme:survival"}),
    ("time", "⏳ מסע בזמן", {"theme:time"}), ("end", "🧟 סוף העולם", {"theme:end"}), ("revenge", "🗡️ נקמה", {"theme:revenge"}),
    ("doctors", "🩺 רופאים ובתי חולים", {"theme:doctors"}), ("growing", "🎒 חברות והתבגרות", {"theme:growing"}),
    ("sport", "⚽ ספורט", {"theme:sport", "genre:sports"}), ("music", "🎵 מוזיקה", {"theme:music", "genre:music"}),
]
ORIGINS = [
    ("israeli", "🇮🇱 ישראלי", {"tag:israeli"}), ("english", "🇺🇸 אמריקאי ובריטי", {"lang:en"}), ("korean", "🇰🇷 קוריאני", {"tag:korean"}),
    ("turkish", "🇹🇷 טורקי", {"tag:turkish"}), ("spanish", "🇪🇸 ספרדי", {"tag:spanish", "lang:es"}), ("french", "🇫🇷 צרפתי", {"lang:fr"}),
]
KINDS = [("", "גם וגם"), ("movie", "🎬 יותר סרטים"), ("series", "📺 יותר סדרות")]
MEANS = {i: f for group in (GENRES, STORIES, ORIGINS) for i, _, f in group}
NAMES = {i: name.split(" ", 1)[1] for group in (GENRES, STORIES, ORIGINS) for i, name, _ in group}
STORY_IDS, GENRE_IDS, ORIGIN_IDS = ({i for i, *_ in g} for g in (STORIES, GENRES, ORIGINS))


def themes_of(keywords: list[str]) -> list[str]:
    """What the story is about, from its keywords."""
    low = [str(k).strip().lower() for k in keywords]
    return [t for t, p in _THEMES.items() if any(p.search(k) for k in low)]


def questions() -> dict:
    def listed(group):
        return [{"id": i, "name": name} for i, name, *_ in group]
    return {"genres": listed(GENRES), "stories": listed(STORIES), "origins": listed(ORIGINS), "kinds": listed(KINDS)}


def clean(body: dict, keys: set[str]) -> dict:
    """An answer as it is kept: only what was asked, and titles that exist."""
    def some(name, known, limit=40):
        value = body.get(name)
        out = [x for x in dict.fromkeys(x for x in value if isinstance(x, str)) if x in known] if isinstance(value, list) else []
        return out[:limit]
    love = some("love", MEANS)
    return {"love": love, "less": [x for x in some("less", GENRE_IDS) if x not in love],
            "kind": body.get("kind") if body.get("kind") in ("movie", "series") else "", "liked": some("liked", keys, 30)}


def hits(answer: dict, features: set[str]) -> list[str]:
    """What the profile said it loves that this title has, stories first: they say the most."""
    got = [i for i in answer.get("love") or [] if MEANS.get(i, set()) & features]
    return sorted(got, key=lambda i: (i not in STORY_IDS, i in ORIGIN_IDS))


# What a title simply is: a cartoon is a cartoon, whatever else it may be. The other genres come in
# mixtures, and a mixture with something loved in it is still wanted.
PLAIN = {"animation", "anime", "kids", "horror", "documentary", "reality", "cooking", "shows"}
STORY_GENRES = {i: f"tag:{i}" for i in ("comedy", "action", "crime", "scifi", "romance", "horror", "documentary")}


def _less(answer: dict, features: set[str]) -> list[str]:
    """What the profile wanted less of that this title has."""
    love, less = set(answer.get("love") or []), set(answer.get("less") or [])
    got = [i for i in less if MEANS.get(i, set()) & features]
    # Cartoons for grown-ups are on no shelf of cartoons, and anime is drawn too.
    if "animation" in less and "animation" not in got and features & {"genre:animation", "tag:anime"} and not ("anime" in love and "tag:anime" in features):
        got.append("animation")
    return got


def unwanted(answer: dict, features: set[str]) -> bool:
    """Is this what the profile asked for less of? Then no page offers it by itself."""
    got = _less(answer, features)
    if not got:
        return False
    if PLAIN & set(got):
        return True
    if any(i in STORY_IDS or i in GENRE_IDS for i in hits(answer, features)):
        return False
    # Nearly everything is a drama as well: one counts as such when it is nothing else.
    return got != ["drama"] or not any(tag in features for tag in STORY_GENRES.values())


def score(answer: dict, features: set[str]) -> float:
    """How well a title fits the answers: about 0 to 2.5, below 0 for what was wanted less."""
    got = hits(answer, features)
    stories = sum(1 for i in got if i in STORY_IDS)
    genres = sum(1 for i in got if i in GENRE_IDS)
    out = 0.8 * min(2, stories) + 0.4 * min(2, genres) + 0.25 * any(i in ORIGIN_IDS for i in got)
    if got and answer.get("kind") and f"kind:{answer['kind']}" in features:
        out += 0.2
    less = len(_less(answer, features))
    if unwanted(answer, features):
        return min(-0.1, out - 0.9 * less)
    return max(0.05, out - 0.3 * less) if less and out > 0 else out


def to_choose(answer: dict, titles: list[dict], features, limit: int = 18) -> list[dict]:
    """Well-known titles of the library to point at: "which of these did you love?". Those that
    fit the answers so far come first, a few of each kind, and one from every series of movies."""
    liked = set(answer.get("liked") or [])

    def rank(t):
        m = t.get("meta") or {}
        known = m.get("popularity") if isinstance(m.get("popularity"), (int, float)) else 0
        rating = m.get("rating") if isinstance(m.get("rating"), (int, float)) else 0
        return math.log1p(max(0, known)) + rating / 2 + 1.5 * score(answer, features(t))

    out, collections, shelves, seen = [], set(), {}, set()
    for t in sorted((t for t in titles if (t.get("meta") or {}).get("poster")), key=lambda t: (t["key"] not in liked, -rank(t))):
        m = t["meta"]
        cid = (m.get("collection") or {}).get("id")
        shelf = next(iter(t.get("tags") or []), "")
        if t["key"] not in liked and ((cid and cid in collections) or shelves.get(shelf, 0) >= max(4, limit // 3) or (m.get("id") and m["id"] in seen)):
            continue
        collections.add(cid)
        seen.add(m.get("id"))
        shelves[shelf] = shelves.get(shelf, 0) + 1
        out.append(t)
        if len(out) >= limit:
            break
    return out
