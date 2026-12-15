"""'Did you mean…': when a search finds little, the closest name in the library.

Names are compared letters-only (see parse.compact), as a whole and word by word, so
"spidermen" finds "Spider-Man: No Way Home" and "הבית של הדרקן" finds "בית הדרקון"."""
from __future__ import annotations

import difflib
import re

from .parse import compact

ENOUGH = 0.75  # How alike two names must be; below it a guess is more likely wrong than right.


def _pieces(name: str, words: int) -> list[str]:
    """The name, and every run of as many words as the query has, letters only."""
    parts = [w for w in re.split(r"[\s:\-–—,.!?()]+", name) if w]
    runs = [compact(" ".join(parts[i:i + words])) for i in range(max(1, len(parts) - words + 1))]
    return [compact(name)] + runs


def closest(query: str, names) -> str | None:
    """The name most like the query, if one is like enough and is not what was typed."""
    want = compact(query)
    if len(want) < 3:
        return None
    words = max(1, len(query.split()))
    best, best_score = None, ENOUGH
    for name in names:
        if not name:
            continue
        for piece in _pieces(name, words):
            if not piece or piece == want:
                if piece == want:
                    return None  # It is spelled right; nothing to suggest.
                continue
            if abs(len(piece) - len(want)) > max(2, len(want) // 3):
                continue
            score = difflib.SequenceMatcher(None, want, piece).ratio()
            if score > best_score:
                best, best_score = name, score
    return best
