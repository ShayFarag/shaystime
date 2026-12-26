"""A search that describes instead of naming: "קומדיה ישראלית משנות ה-90", "סרט אימה עם דירוג
מעל 7", "korean series". No AI: every word has to be one that is known here, so the name of a
movie is never taken for a description."""
from __future__ import annotations

import math
import re
import time

W = r"(?<![\w])"
E = r"(?![\w])"
PRE = r"(?:[והבלמש]|וה|של|מה|בה)?"  # "ומצחיק", "הישראליות", "בצרפתית".

# (id, name shown, words, TMDB's genres for movies, for series; None: TMDB has no such series)
GENRES = [
    ("horror", "אימה", r"אימה|הפחדה|מפחיד(?:ה|ים|ות)?|horror", 27, None),
    ("comedy", "קומדיה", r"קומדי(?:ה|ות|ת)|קומי(?:ת|ים|ות)?|מצחיק(?:ה|ים|ות)?|comed(?:y|ies)|funny", 35, 35),
    ("scifi", "מדע בדיוני", r"מדע\s+בדיוני|מד[\"״]ב|sci-?\s?fi|science\s+fiction", 878, 10765),
    ("action", "אקשן", r"אקשן|פעולה|action", 28, 10759),
    ("adventure", "הרפתקאות", r"הרפתק(?:ה|אות|ני|נית)|adventures?", 12, 10759),
    ("thriller", "מתח", r"מתח|מותח(?:ת|ים|ות)?|מותחנ?(?:ן|ים)|מסתורין|thrillers?|mystery", 53, 9648),
    ("crime", "פשע", r"פשע|crime", 80, 80),
    ("drama", "דרמה", r"דרמ(?:ה|ות|ת|טי|טית|טיים|טיות)|dramas?", 18, 18),
    ("fantasy", "פנטזיה", r"פנטזי(?:ה|ות|ת)|fantasy", 14, 10765),
    ("romance", "רומנטי", r"רומנטי(?:ת|ים|ות|קה)?|אהבה|romantic|romance", 10749, None),
    ("anime", "אנימה", r"אנימה|anime", 16, 16),
    ("animation", "מצויר", r"אנימציה|מצויר(?:ת|ים|ות)?|מונפש(?:ת|ים|ות)?|animated|animation|cartoons?", 16, 16),
    ("kids", "לילדים", r"ילדים|kids", 10751, 10762),
    ("family", "למשפחה", r"משפח(?:ה|תי|תית|תיים|תיות)|family", 10751, 10751),
    ("war", "מלחמה", r"מלחמ(?:ה|תי|תיים)|war", 10752, 10768),
    ("history", "היסטורי", r"היסטורי(?:ה|ת|ים|ות)?|historical", 36, 10768),
    ("documentary", "דוקו", r"דוקו(?:מנטרי(?:ת|ים|ות)?)?|תיעודי(?:ת|ים|ות)?|documentar(?:y|ies)", 99, 99),
    ("music", "מוזיקלי", r"מוזיקלי(?:ת|ים|ות)?|מחזמר|מחזות\s+זמר|musicals?", 10402, None),
    ("western", "מערבון", r"מערבו(?:ן|נים)|westerns?", 37, 37),
    ("reality", "ריאליטי", r"ריאליטי|reality", None, 10764),
]
# (language or country, name shown, words)
ORIGINS = [
    ("lang:he", "ישראלי", r"ישראלי(?:ת|ים|ות)?|israeli|hebrew"), ("lang:fr", "צרפתי", r"צרפתי(?:ת|ים|ות)?|french"),
    ("lang:es", "ספרדי", r"ספרדי(?:ת|ים|ות)?|spanish"), ("lang:tr", "טורקי", r"טורקי(?:ת|ים|ות)?|turkish"),
    ("lang:ko", "קוריאני", r"קוריאני(?:ת|ים|ות)?|korean"), ("lang:ja", "יפני", r"יפני(?:ת|ים|ות)?|japanese"),
    ("lang:hi", "הודי", r"הודי(?:ת|ים|ות)?|בוליווד|indian|bollywood"), ("lang:it", "איטלקי", r"איטלקי(?:ת|ים|ות)?|italian"),
    ("lang:de", "גרמני", r"גרמני(?:ת|ים|ות)?|german"), ("lang:zh", "סיני", r"סיני(?:ת|ים|ות)?|chinese"),
    ("lang:ru", "רוסי", r"רוסי(?:ת|ים|ות)?|russian"), ("lang:ar", "ערבי", r"ערבי(?:ת|ים|ות)?|arabic"),
    ("country:US", "אמריקאי", r"אמריקא?(?:י|ית|ים|יים|יות|אי|אית|אים|איות)|american"), ("country:GB", "בריטי", r"בריטי(?:ת|ים|ות)?|british"),
]
DECADES = {"השלושים": 1930, "הארבעים": 1940, "החמישים": 1950, "השישים": 1960, "השבעים": 1970, "השמונים": 1980, "התשעים": 1990, "האלפיים": 2000}
YEAR = r"((?:19|20)\d\d)"
FILLER = re.compile(rf"{W}(?:של|עם|את|על|לי|אני|רוצה|מחפש|מחפשת|לראות|תראה|תראי|תביא|תביאי|תן|תני|חפש|תמצא|תמצאי|כל|ה|ב|מ|איזה|איזו|משהו|יש|בבקשה|"
                    rf"the|a|an|with|from|in|of|all|show|me|find|some|please|that|are|is){E}", re.I)
KIND = [("series", rf"{W}{PRE}(?:סדרה|סדרת|סדרות|tv\s+(?:shows?|series)|series|shows)(?:\s+(?:ה)?(?:טלוויזיה|טלויזיה)){{0,1}}{E}"),
        ("movie", rf"{W}{PRE}(?:סרט|סרטי|סרטים|movies?|films?){E}")]


def read(query: str) -> dict | None:
    """What was described, or None when any word of it is not a description:
    {kind, genres, origin, since, until, rating, dubbed, best, new, sure, label}."""
    text = " ".join(re.sub(r"[?!.,](?=\s|$)|[()־]", " ", query or "").split()).lower()
    if not text or len(text) > 120:
        return None
    out = {"kind": None, "genres": [], "origin": None, "since": None, "until": None, "rating": None, "dubbed": False, "best": False, "new": False}
    labels: list[str] = []
    this_year = time.localtime().tm_year

    def take(pattern: str):
        nonlocal text
        m = re.search(pattern, text, re.I)
        if m:
            text = f"{text[:m.start()]} , {text[m.end():]}"
        return m

    # A rating: "עם דירוג מעל 7", "דירוג 8 ומעלה", "rated over 7.5", "imdb 7+".
    m = take(rf"{W}(?:[בו]?דירוג|ציון|[בו]?ציון|rated|rating|imdb)\s*(?:של\s+)?(?:מעל|גבוה\s+מ|יותר\s+מ|לפחות|מ|above|over|at\s+least|of)?[\s-]*(\d(?:\.\d)?|10)(?:\s*\+|\s+(?:ומעלה|או\s+יותר|and\s+up)|{E})") \
        or take(rf"{W}(?:מעל|over|above)\s*(\d(?:\.\d)?)(?:\s+(?:דירוג|rating)|(?=\s*$))")
    if m:
        out["rating"] = float(m.group(1))
    elif take(rf"{W}(?:ב?דירוג|מדורג(?:ת|ים|ות)?|ציון)\s+גבוה{E}|{W}highly\s+rated{E}"):
        out["rating"] = 7.5
    # Years: a span first, then a decade, then a single year.
    m = take(rf"{W}(?:בין|מ|from|between)?[\s-]*{YEAR}\s*(?:-|–|ל|עד|to|and|until)[\s-]*{YEAR}{E}")
    if m:
        out["since"], out["until"] = sorted((int(m.group(1)), int(m.group(2))))
        labels.append(f"{out['since']}–{out['until']}")
    if not out["since"] and not out["until"]:
        m = take(rf"{W}[מבו]?(?:שנות)\s+(?:ה[\s-]*(\d{{4}}|\d\d)|({'|'.join(DECADES)})){E}") or take(rf"{W}(?:the\s+)?['’]?(\d{{4}}|\d\d)['’]?s()(?![\w])")
        if m:
            n = DECADES.get(m.group(2) or "") or int(m.group(1))
            n = n if n > 100 else 2000 + n if n < 30 else 1900 + n
            if n % 10 or not 1900 <= n <= this_year:
                return None
            out["since"], out["until"] = n, n + 9
            labels.append(f"שנות ה-{str(n)[2:] if n < 2000 else n}")
    if not out["since"] and not out["until"]:
        m = take(rf"{W}(?:אחרי|מאז|החל\s+מ|since|after)[\s-]*{YEAR}{E}") or take(rf"{W}מ?[\s-]*{YEAR}\s*(?:ומעלה|והלאה|\+)")
        if m:
            out["since"] = int(m.group(1))
            labels.append(f"מ-{m.group(1)}")
        m = take(rf"{W}(?:לפני|עד|before|until)[\s-]*{YEAR}{E}")
        if m:
            out["until"] = int(m.group(1))
            labels.append(f"עד {m.group(1)}")
    if not out["since"] and not out["until"]:
        m = take(rf"{W}(?:משנת|בשנת|שנת|משנה|מ|ב|from|in)?[\s-]*{YEAR}{E}")
        if m:
            out["since"] = out["until"] = int(m.group(1))
            labels.append(m.group(1))
    if (out["since"] or 0) > this_year + 1:
        return None

    names = []
    for gid, name, words, *_ in GENRES:
        if take(rf"{W}{PRE}(?:{words}){E}"):
            out["genres"].append(gid)
            names.append(name)
    for ident, name, words in ORIGINS:
        if take(rf"{W}{PRE}(?:{words}){E}"):
            if out["origin"]:
                return None  # Two languages: not something one list answers.
            out["origin"] = ident
            names.append(name)
    for kind, pattern in KIND:
        if take(pattern):
            if out["kind"]:
                out["kind"] = "both"
            else:
                out["kind"] = kind
    if take(rf"{W}{PRE}(?:מדובב(?:ת|ים|ות)?|dubbed){E}"):
        out["dubbed"] = True
        names.append("מדובב")
    if take(rf"{W}(?:הכי\s+)?{PRE}(?:טוב(?:ה|ים|ות)?|מומלצ?(?:ץ|ת|ים|ות)|מדורג(?:ת|ים|ות)?|best|top|good){E}(?:\s+ביותר)?"):
        out["best"] = True
        names.append("הכי מדורגים")
    if take(rf"{W}(?:הכי\s+)?{PRE}(?:חדש(?:ה|ים|ות)?|אחרונ(?:ים|ות)|new|latest|recent){E}(?:\s+ביותר)?"):
        out["new"] = True
        names.append("חדש")
        out["since"] = out["since"] or this_year - 1
    if re.sub(r"[\s,+-]+", "", FILLER.sub(" ", text)):
        return None  # A word that says nothing here: it is a name.
    when = bool(out["since"] or out["until"])
    exact = bool(out["origin"] or when and not out["new"] or out["rating"] or out["dubbed"])
    said = len(out["genres"]) + bool(out["origin"]) + when + bool(out["rating"]) + out["dubbed"] + out["best"]
    if not said:
        return None
    if out["kind"] == "both":
        out["kind"] = None
        out["sure"] = True
    else:
        # "אימה" or "אהבה ומלחמה" may be a name; with "movies", or a year or a language, it is not.
        out["sure"] = bool(out["kind"]) or bool(out["genres"]) and exact
    if not out["sure"] and not out["genres"]:
        return None  # "1917", "ישראלי": only a name.
    if out["rating"]:
        labels.append(f"דירוג {out['rating']:g} ומעלה")
    out["label"] = " · ".join([{"movie": "סרטים", "series": "סדרות", None: "סרטים וסדרות"}[out["kind"]], *names, *labels])
    return out


def _has(t: dict, genre: str) -> bool:
    genres, tags = set((t.get("meta") or {}).get("genres") or []), set(t.get("tags") or [])
    if genre == "kids":
        return "kids" in genres or "kids" in tags
    if genre == "animation":
        return "animation" in genres or "animation" in tags
    if genre in ("anime", "reality"):
        return genre in genres or genre in tags
    return genre in genres


def fits(t: dict, asked: dict) -> bool:
    m = t.get("meta") or {}
    if asked["kind"] and t["kind"] != asked["kind"]:
        return False
    if not all(_has(t, g) for g in asked["genres"]):
        return False
    if asked["origin"]:
        what, _, code = asked["origin"].partition(":")
        here = m.get("lang") == code if what == "lang" else code in (m.get("countries") or [])
        if not here and not (code == "he" and "israeli" in (t.get("tags") or [])):
            return False
    if asked["since"] or asked["until"]:
        year = m.get("year") or t.get("year")
        if not year or year < (asked["since"] or 0) or year > (asked["until"] or 9999):
            return False
    if asked["rating"] and not (m.get("rating") or 0) >= asked["rating"]:
        return False
    return not asked["dubbed"] or "dubbed" in (t.get("tags") or [])


def matching(titles: list[dict], asked: dict) -> list[dict]:
    def order(t):
        m = t.get("meta") or {}
        year = m.get("year") or t.get("year") or 0
        # A rating of 10 by three people is worth less than an 8 that everybody knows.
        score = (m.get("rating") or 0) + (0.4 if asked["best"] else 1.2) * math.log10(1 + (m.get("popularity") or 0))
        return (year if asked["new"] else 0, score)
    return sorted((t for t in titles if "~apart" not in t["key"] and fits(t, asked)), key=order, reverse=True)


def discover(asked: dict) -> list[tuple[str, dict]]:
    """What to ask TMDB for the same: [("movie" or "tv", parameters)]; nothing when it cannot
    say it (whether there is a Hebrew dubbing)."""
    if asked["dubbed"]:
        return []
    out = []
    known = {g[0]: g for g in GENRES}
    for kind, path, place in (("movie", "movie", 3), ("series", "tv", 4)):
        if asked["kind"] not in (None, kind):
            continue
        ids = [known[g][place] for g in asked["genres"]]
        if None in ids:
            continue
        day = "primary_release_date" if path == "movie" else "first_air_date"
        q = {"sort_by": "vote_average.desc" if asked["best"] else "popularity.desc", "include_adult": "false"}
        if ids:
            q["with_genres"] = ",".join(str(i) for i in dict.fromkeys(ids))
        what, _, code = (asked["origin"] or "").partition(":")
        if "anime" in asked["genres"] and not what:
            what, code = "lang", "ja"
        if what:
            q["with_original_language" if what == "lang" else "with_origin_country"] = code
        if asked["since"]:
            q[f"{day}.gte"] = f"{asked['since']}-01-01"
        q[f"{day}.lte"] = min(f"{asked['until'] or 9999}-12-31", time.strftime("%Y-%m-%d"))
        if asked["rating"]:
            q["vote_average.gte"] = asked["rating"]
        few = what == "lang" and code != "en"
        q["vote_count.gte"] = (20 if few else 300) if asked["best"] else (10 if few else 50) if asked["rating"] else 3
        out.append((path, q))
    return out
