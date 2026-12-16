"""Invites: anyone using the app can ask to let a friend in, and only the owner approves.

A request is written to the owner's Telegram "Saved Messages", the one chat that only the
owner can write in. The owner answers it there ("כן" or "לא", as a reply to that message).
Once approved, Tailscale shares this Mac, and only this Mac, with the friend's email.
Connecting a Tailscale key goes through the same approval, so nobody else can swap it.
"""

from __future__ import annotations

import asyncio
import json
import re
import secrets
import shutil
import socket
import time

import httpx

TS_API = "https://api.tailscale.com/api/v2"
EMAIL = re.compile(r"[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,24}")
KEY = re.compile(r"tskey-api-[A-Za-z0-9_\-]{10,200}")
YES = {"כן", "אשר", "מאשר", "אישור", "בסדר", "yes", "y", "ok", "👍", "✅"}
NO = {"לא", "דחה", "דוחה", "no", "n", "👎", "❌"}
MAX_PENDING = 5


def answer_of(text: str) -> bool | None:
    """True for yes, False for no, None for anything else."""
    word = re.sub(r"[\s.!?,]+", " ", (text or "").strip().lower()).strip()
    if word in YES:
        return True
    if word in NO:
        return False
    return None


def valid_email(email: str) -> bool:
    return bool(EMAIL.fullmatch(email or ""))


async def local_name() -> str:
    """This Mac's own name in Tailscale (name.tailnet.ts.net), from the Tailscale app on it."""
    cli = shutil.which("tailscale") or "/Applications/Tailscale.app/Contents/MacOS/Tailscale"
    try:
        proc = await asyncio.create_subprocess_exec(cli, "status", "--self", "--json", stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(proc.communicate(), 10)
        return ((json.loads(out or b"{}").get("Self") or {}).get("DNSName") or "").rstrip(".").lower()
    except (OSError, ValueError, asyncio.TimeoutError):
        return ""


class TailscaleError(Exception):
    """A failure with a message in Hebrew for the owner and the app."""


class Tailscale:
    def __init__(self, http: httpx.AsyncClient | None = None):
        self.http = http or httpx.AsyncClient(timeout=20)

    async def _call(self, method: str, path: str, key: str, **kwargs):
        try:
            answer = await self.http.request(method, TS_API + path, headers={"Authorization": f"Bearer {key}"}, **kwargs)
        except httpx.HTTPError:
            raise TailscaleError("אין חיבור ל-Tailscale כרגע. נסו שוב עוד מעט.")
        if answer.status_code in (401, 403):
            raise TailscaleError("Tailscale לא קיבל את המפתח (אולי פג תוקפו). צריך לחבר מפתח חדש בעמוד ההזמנות.")
        if answer.status_code >= 400:
            raise TailscaleError(f"Tailscale החזיר שגיאה ({answer.status_code}).")
        return answer.json()

    async def check(self, key: str) -> None:
        await self._call("GET", "/tailnet/-/devices", key)

    async def find_mac(self, key: str, host: str | None) -> dict:
        """This Mac in the list of the account's devices: by the address the app was opened
        on (name.tailnet.ts.net), or else by the computer's own name."""
        devices = (await self._call("GET", "/tailnet/-/devices", key)).get("devices") or []
        host = (host or "").lower().rstrip(".") or await local_name()
        mine = socket.gethostname().lower().split(".")[0]
        for test in (
            lambda d: host and (d.get("name") or "").lower().rstrip(".") == host,
            lambda d: host and (d.get("hostname") or "").lower() == host.split(".")[0],
            lambda d: (d.get("hostname") or "").lower() == mine,
        ):
            for device in devices:
                if test(device):
                    return device
        raise TailscaleError("לא מצאתי את המק ברשימת המכשירים ב-Tailscale.")

    async def share(self, key: str, host: str | None, email: str) -> str:
        """Shares only this Mac with the email; Tailscale emails the invite too.
        Returns the invite link, to send by WhatsApp as well."""
        device = await self.find_mac(key, host)
        device_id = device.get("nodeId") or device.get("id")
        made = await self._call("POST", f"/device/{device_id}/device-invites", key,
                                json=[{"email": email, "multiUse": False, "allowExitNode": False}])
        invite = made[0] if isinstance(made, list) and made else made
        url = (invite or {}).get("inviteUrl")
        if not url:
            raise TailscaleError("Tailscale לא החזיר קישור הזמנה.")
        return url


class Invites:
    """The requests and the owner's answers. Kept in the app's state file."""

    def __init__(self, state, telegram_getter, tailscale: Tailscale | None = None):
        self.state = state
        self.telegram = telegram_getter
        self.tailscale = tailscale or Tailscale()

    # -- stored data --
    @property
    def items(self) -> list[dict]:
        return self.state.data.setdefault("invites", [])

    @property
    def key(self) -> str:
        return (self.state.data.get("tailscale") or {}).get("key") or ""

    @property
    def host(self) -> str:
        return (self.state.data.get("tailscale") or {}).get("host") or ""

    def remember_host(self, host: str):
        """The secure address (name.tailnet.ts.net) the app is opened on, to find this Mac."""
        host = (host or "").split(":")[0].lower()
        if host.endswith(".ts.net") and host != self.host:
            self.state.data.setdefault("tailscale", {})["host"] = host
            self.state.save()

    def public(self) -> dict:
        shown = []
        for item in self.items[-30:][::-1]:
            if item["kind"] == "invite":
                one = {k: item.get(k) for k in ("id", "email", "by", "status", "at", "url", "error")}
                if item.get("url"):
                    one["share"] = guest_message(item["url"], self.host)
                shown.append(one)
        key_wait = any(i["kind"] == "key" and i["status"] == "pending" for i in self.items)
        return {"items": shown, "ready": bool(self.key), "key_pending": key_wait, "host": self.host,
                "telegram": bool(self.telegram() and self.telegram().connected())}

    # -- asking --
    async def _ask_owner(self, item: dict, text: str):
        tg = self.telegram()
        if not tg or not tg.connected():
            raise TailscaleError("טלגרם לא מחובר כרגע, אז אי אפשר לבקש אישור. נסו שוב עוד מעט.")
        item["msg"] = await tg.tell_owner(text)

    async def request_invite(self, email: str, by: str) -> dict:
        email = email.strip().lower()
        if not valid_email(email):
            raise ValueError("email")
        pending = [i for i in self.items if i["status"] == "pending"]
        if len(pending) >= MAX_PENDING:
            raise ValueError("too_many")
        same = next((i for i in pending if i["kind"] == "invite" and i["email"] == email), None)
        if same:
            return same
        item = {"id": secrets.token_hex(4), "kind": "invite", "email": email, "by": by,
                "status": "pending", "at": time.time()}
        await self._ask_owner(item,
            "📨 בקשת הזמנה ל-Shay's Time\n\n"
            f"מי ביקש: {by}\n"
            f"להזמין את: {email}\n\n"
            "המוזמן יקבל גישה רק למק הזה, לא לשאר המכשירים שלך.\n"
            "לאישור: השיבו להודעה הזו (Reply) במילה כן. לדחייה: לא.")
        self.items.append(item)
        del self.items[:-60]
        self.state.save()
        return item

    async def request_key(self, key: str, by: str) -> dict:
        key = key.strip()
        if not KEY.fullmatch(key):
            raise ValueError("format")
        try:
            await self.tailscale.check(key)
        except TailscaleError:
            raise ValueError("rejected")
        for old in self.items:
            if old["kind"] == "key" and old["status"] == "pending":
                old["status"] = "replaced"
                old.pop("key", None)
        item = {"id": secrets.token_hex(4), "kind": "key", "key": key, "by": by, "status": "pending", "at": time.time()}
        await self._ask_owner(item,
            "🔑 חיבור Tailscale ל-Shay's Time\n\n"
            f"{by} הדביק/ה מפתח Tailscale שמסתיים ב-…{key[-4:]}.\n"
            "בזכותו תוכל לאשר הזמנות לחברים ישר מכאן.\n\n"
            "לאישור: השיבו להודעה הזו (Reply) במילה כן. לדחייה: לא.")
        self.items.append(item)
        self.state.save()
        return item

    def cancel(self, item_id: str) -> bool:
        for item in self.items:
            if item["id"] == item_id and item["status"] == "pending":
                item["status"] = "cancelled"
                item.pop("key", None)
                self.state.save()
                return True
        return False

    # -- the owner's answer, from Telegram --
    async def on_owner_message(self, text: str, reply_to: int | None):
        """Called for every message the owner writes in Saved Messages."""
        answer = answer_of(text)
        if answer is None:
            return
        pending = [i for i in self.items if i["status"] == "pending"]
        item = next((i for i in pending if reply_to and i.get("msg") == reply_to), None)
        if item is None and not reply_to and len(pending) == 1:
            item = pending[0]  # A plain "כן" when only one request waits.
        if item is None:
            return
        tg = self.telegram()
        if not answer:
            item["status"] = "declined"
            item.pop("key", None)
            self.state.save()
            await tg.tell_owner("❌ נדחה.", reply_to=item.get("msg"))
            return
        if item["kind"] == "key":
            self.state.data.setdefault("tailscale", {})["key"] = item.pop("key")
            item["status"] = "approved"
            self.state.save()
            await tg.tell_owner("✅ Tailscale מחובר. מעכשיו הזמנות שתאשר יישלחו מיד.", reply_to=item.get("msg"))
            await self.key_connected()
            return
        await self.approve_invite(item)

    async def approve_invite(self, item: dict):
        tg = self.telegram()
        if not self.key:
            item["status"] = "waiting_key"
            self.state.save()
            await tg.tell_owner("ℹ️ אושר, אבל עוד לא חובר מפתח Tailscale. חברו אותו בעמוד ההזמנות באפליקציה, "
                                "וההזמנה תישלח מיד אחרי שתאשרו גם אותו.", reply_to=item.get("msg"))
            return
        if not self.host:
            self.remember_host(await local_name())
        try:
            url = await self.tailscale.share(self.key, self.host, item["email"])
        except TailscaleError as error:
            item["status"] = "failed"
            item["error"] = str(error)
            self.state.save()
            await tg.tell_owner(f"⚠️ ההזמנה לא נשלחה: {error}", reply_to=item.get("msg"))
            return
        item.update(status="approved", url=url, error=None)
        self.state.save()
        await tg.tell_owner(
            f"✅ ההזמנה נשלחה ל-{item['email']}.\n\nאפשר להעביר לו/ה גם את ההודעה הזו:\n\n" + guest_message(url, self.host),
            reply_to=item.get("msg"))

    async def key_connected(self):
        """After a key is approved: send the invites that were approved while it was missing."""
        for item in [i for i in self.items if i["status"] == "waiting_key"]:
            await self.approve_invite(item)


def guest_message(url: str, host: str) -> str:
    address = f"https://{host}" if host else "הכתובת ששי ישלח"
    return ("הוזמנת ל-Shay's Time 🍿\n"
            "1. מתקינים את Tailscale: https://apps.apple.com/app/tailscale/id1470499037\n"
            "2. נכנסים לאפליקציה (עם חשבון גוגל או אפל).\n"
            f"3. פותחים את ההזמנה ומאשרים: {url}\n"
            f"4. פותחים בספארי: {address}\n"
            "5. לוחצים על כפתור השיתוף ← הוספה למסך הבית.")
