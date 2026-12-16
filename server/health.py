"""Notices when something is stuck, and tells Shay: in Telegram, and on his phone (a phone
banner still arrives when it is Telegram that is stuck). Once for each problem, and once more
when it works again."""

from __future__ import annotations

import time

# How long a problem lasts before Shay hears about it: a short break fixes itself.
GRACE = {"telegram": 10 * 60, "library": 0, "disk": 0, "downloads_disk": 5 * 60}

TEXT = {
    "telegram": ("טלגרם לא מחובר", "Shay's Time לא מצליח להתחבר לטלגרם כבר 10 דקות. סרטונים שהורדו עדיין מתנגנים. כדאי לבדוק את האינטרנט במק."),
    "library": ("הספרייה לא מתעדכנת", "הספרייה לא התעדכנה כבר יותר מ-3 שעות. אם זה נמשך, כדאי להפעיל מחדש: cd ~/shaystime && bash background.command restart"),
    "disk": ("המק כמעט מלא", "נשארו פחות מ-3 ג׳יגה פנויים במק. הורדות ייעצרו עד שיתפנה מקום."),
    "downloads_disk": ("הדיסק של ההורדות מנותק", "תיקיית ההורדות לא נמצאת. אם זה דיסק חיצוני, בדקו שהוא מחובר."),
}
FIXED = "✅ {name}: חזר לעבוד."


class Watch:
    def __init__(self, tell):
        self.tell = tell  # async (title, text) -> None
        self.since: dict[str, float] = {}  # Each problem seen now, and since when.
        self.told: set[str] = set()

    def problems(self) -> list[dict]:
        now = time.time()
        return [{"id": p, "name": TEXT[p][0], "text": TEXT[p][1], "since": t, "told": p in self.told}
                for p, t in self.since.items() if now - t >= GRACE.get(p, 0)]

    async def check(self, seen: set[str], now: float | None = None):
        """seen: the problems there are right now."""
        now = now or time.time()
        for p in seen:
            self.since.setdefault(p, now)
        for p in list(self.since):
            if p not in seen:
                del self.since[p]
                if p in self.told:
                    self.told.discard(p)
                    await self._tell("עובד שוב", FIXED.format(name=TEXT[p][0]))
        for p, t in self.since.items():
            if p not in self.told and now - t >= GRACE.get(p, 0):
                self.told.add(p)
                await self._tell(f"⚠️ {TEXT[p][0]}", TEXT[p][1])

    async def _tell(self, title: str, text: str):
        try:
            await self.tell(title, text)
        except Exception as error:  # Telling must never stop the watching.
            print(f"Could not tell about a problem: {error!r}")
