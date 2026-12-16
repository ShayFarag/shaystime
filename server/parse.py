"""Turn a Telegram file name or caption into a title, year, season and episode."""

from __future__ import annotations

import re
import unicodedata

# Words that describe the file, not the title. Everything from the first of them on is dropped.
NOISE = re.compile(
    r"\b(2160p|1080p|720p|576p|480p|360p|4k|uhd|hdr10?|dv|web[- ]?dl|web[- ]?rip|webrip|web|bluray|blu[- ]?ray|"
    r"brrip|bdrip|dvdrip|hdtv|hdrip|x264|x265|h\.?264|h\.?265|hevc|avc|aac\d?|ac3|ddp?\d?(\.\d)?|dts|atmos|"
    r"10bit|8bit|remux|proper|repack|extended|unrated|imax|multi|dubbed|subbed|hebsub|hebsubs|"
    r"amzn|nf|dsnp|hmax|atvp|yts|rarbg|"
    # Hebrew words about the copy, not the title: dubbed, subtitled, watch online, full movie.
    r"מדובבת|מדובב|מתורגמת|מתורגם|לעברית|תרגום מובנה|עם תרגום|כתוביות|לצפייה ישירה|לצפייה|צפייה ישירה|סרט מלא|באיכות|איכות|"
    r"full ?hd|fhd|hd)\b",
    re.IGNORECASE,
)

LEADING_NOISE = re.compile(r"^(?:[\s\[\(\-_.|]*(?:" + NOISE.pattern + r")[\s\]\)\-_.|]*)+", re.IGNORECASE)

EPISODE_PATTERNS = [
    re.compile(r"(?<![A-Za-z0-9])S(?P<s>\d{1,2})[ ._-]*EP?[ ._-]*(?P<e>\d{1,3})(?![A-Za-z0-9])", re.IGNORECASE),
    re.compile(r"(?<![A-Za-z0-9])(?P<s>\d{1,2})x(?P<e>\d{2,3})(?![A-Za-z0-9])", re.IGNORECASE),
    re.compile(r"(?<![A-Za-z0-9])Season[ ._-]*(?P<s>\d{1,2})[ ,._-]*(?:Episode|Ep)[ ._-]*(?P<e>\d{1,3})(?![A-Za-z0-9])", re.IGNORECASE),
    # "עונה 5 פרק 7", "ע5 פ7", "ע'5 פ'7", "ע5פ7".
    re.compile(r"(?<![^\W\d_])(?:עונה|ע)['׳\"]?[ ._-]*(?P<s>\d{1,2})[ ,._-]*(?:פרק|פ)['׳\"]?[ ._-]*(?P<e>\d{1,3})(?!\d)"),
    # "פרק 7 עונה 5", "פ7 ע5": episode first.
    re.compile(r"(?<![^\W\d_])(?:פרק|פ)['׳\"]?[ ._-]*(?P<e>\d{1,3})[ ,._-]*(?:עונה|ע)['׳\"]?[ ._-]*(?P<s>\d{1,2})(?!\d)"),
    re.compile(r"(?<![A-Za-z0-9])EP?(?P<e>\d{1,3})(?![A-Za-z0-9])(?P<s>)", re.IGNORECASE),
    re.compile(r"פרק[ ._-]*(?P<e>\d{1,3})(?P<s>)"),
]

YEAR = re.compile(r"[\(\[ ._-]((?:19|20)\d{2})[\)\] ._-]|[\(\[ ._-]((?:19|20)\d{2})$")
HEBREW_LETTER = re.compile(r"[\u05D0-\u05EA]")
EXTENSION = re.compile(r"\.(mkv|mp4|avi|mov|m4v|webm|ts|wmv|flv)$", re.IGNORECASE)
CHANNEL_TAG = re.compile(r"^\s*(\[[^\]]*\]|@\w+)\s*|\s*(\[[^\]]*\]|@\w+)\s*$")


GENERIC_NAME = re.compile(r"(video|vid|img|file|movie|telegram|tg|clip)?[\W_\d]*", re.IGNORECASE)
TAG_ONLY = re.compile(r"(@\w+|#\w+|https?://\S+|t\.me/\S+|[\W_]+)(\s+(@\w+|#\w+|https?://\S+|t\.me/\S+))*", re.IGNORECASE)


def _first_line(text: str) -> str:
    """The first caption line that is not just a channel tag, hashtag or link."""
    for line in (text or "").splitlines():
        line = line.strip()
        if line and not TAG_ONLY.fullmatch(line):
            return line
    return ""


def clean_title(raw: str) -> str:
    text = raw.replace("_", " ").replace(".", " ")
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"[\[\(\{]\s*[\]\)\}]", " ", text)
    text = re.sub(r"[-–—|:,]+\s*$", "", text.strip())
    text = re.sub(r"^\s*[-–—|:,]+", "", text)
    text = re.sub(r"^[^\w(\[\"']+|[^\w)\]\"'!?.]+$", "", text)  # Emoji and marks around the name.
    return re.sub(r"\s+", " ", text).strip(" -–—|:,")


def compact(text: str) -> str:
    """Letters and digits only: "Spider-Man", "Spider Man" and "spiderman" are the same."""
    text = unicodedata.normalize("NFKD", text or "").lower()
    text = "".join(c for c in text if not unicodedata.combining(c))  # Accents and Hebrew vowel marks.
    return re.sub(r"[\W_]+", "", text)


def title_key(title: str) -> str:
    """A form of the title used to group files of the same show or movie."""
    text = unicodedata.normalize("NFKD", title).lower()
    text = re.sub(r"[^\w֐-׿]+", " ", text)
    text = re.sub(r"^(the|a|an) ", "", text.strip())
    return compact(text)


def name_source(file_name: str | None, caption: str | None = None) -> str:
    """The text that names a video: its file name, or the caption when the file name says nothing."""
    source = EXTENSION.sub("", (file_name or "").strip())
    # A file named only "480p" or "video_123" says nothing: the caption names it.
    if not source or GENERIC_NAME.fullmatch(source) or not LEADING_NOISE.sub("", source).strip(" -_.|()[]"):
        source = _first_line(caption or "") or source
    return EXTENSION.sub("", source)


def parse_name(file_name: str | None, caption: str | None = None) -> dict:
    """Return {title, key, year, season, episode, kind} for a video message."""
    source = name_source(file_name, caption)
    while True:
        stripped = CHANNEL_TAG.sub("", source)
        if stripped == source:
            break
        source = stripped

    # Quality words before the title ("480p ספיידרמן ...") are dropped, not cut at, and so is
    # a leading "the movie" or "the series" ("הסרט ספיידרמן", "סדרת הבורר").
    source = LEADING_NOISE.sub("", source)
    source = re.sub(r"^\s*(?:הסרט|סרט|הסדרה|סדרת|סדרה)\s*[:\-–|]?\s+(?=\S)", "", source)

    season = episode = None
    cut = len(source)
    for pattern in EPISODE_PATTERNS:
        match = pattern.search(source)
        if match:
            episode = int(match.group("e"))
            season = int(match.group("s")) if match.group("s") else 1
            cut = min(cut, match.start())
            break

    year = None
    year_match = YEAR.search(" " + source[: cut if season is None else len(source)])
    if year_match:
        year = int(year_match.group(1) or year_match.group(2))
        if season is None:
            cut = min(cut, max(0, year_match.start() - 1))

    noise = NOISE.search(source)
    if noise:
        cut = min(cut, noise.start())

    title = clean_title(source[:cut]) or clean_title(source) or "ללא שם"
    if " " not in title and title.count("-") >= 2:
        title = title.replace("-", " ")  # "kitchen-nightmares-israel": a name written as a web address.
    # An episode named in English whose post names the show in Hebrew, for the same season
    # ("kitchen-nightmares-israel.S1E1" posted as "מהפכה במטבח עונה 1 פרק 1"): the Hebrew name,
    # so it is one show with the files that are named only in Hebrew.
    if episode is not None and file_name and caption and not HEBREW_LETTER.search(title):
        named = parse_name(None, _first_line(caption))
        if named["episode"] is not None and named["season"] == season and HEBREW_LETTER.search(named["title"]):
            title = named["title"]
    trailing_year = re.search(r"\s\(?((?:19|20)\d{2})\)?$", title)
    if trailing_year and len(title) > 6:
        year = year or int(trailing_year.group(1))
        title = title[: trailing_year.start()].strip()
    return {
        "title": title,
        "key": title_key(title),
        "year": year,
        "season": season,
        "episode": episode,
        "kind": "series" if episode is not None else "movie",
    }
