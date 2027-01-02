"""What only the owner of the Mac may change: its keys, backups, bot and disks.

The owner's settings open only in the owner's profile (the first one made). A friend signed in to
Tailscale with another account never gets in, whatever profile is chosen. Whoever shares the
owner's account or home network could choose that profile, so the owner can also lock them with a
code: each device types it once. A forgotten code is taken off at the Mac itself."""
from __future__ import annotations

import hashlib
import re
import secrets
import time

COOKIE = "owner"
ONLY = [(methods, re.compile(path)) for methods, path in (
    ("*", r"/api/mac(?:/.*)?"), ("*", r"/api/backups(?:/.*)?"), ("*", r"/api/hidden"), ("*", r"/api/complete"),
    ("POST", r"/api/settings(?:/.*)?"), ("POST DELETE", r"/api/mybot"), ("POST", r"/api/download-settings"),
    ("*", r"/api/invites/(?:key|shares(?:/.*)?)"), ("GET", r"/api/channels/[^/]+/check"), ("POST", r"/api/channels/remove"), ("POST DELETE", r"/api/owner"),
)]


def owners_only(method: str, path: str) -> bool:
    return any((m == "*" or method in m.split()) and p.fullmatch(path) for m, p in ONLY)


class OwnerLock:
    def __init__(self, state):
        self.state = state
        self.failed, self.until = 0, 0.0

    @property
    def data(self) -> dict:
        return self.state.data.get("owner") or {}

    @property
    def locked(self) -> bool:
        return bool(self.data.get("hash"))

    @staticmethod
    def _hash(code: str, salt: str) -> str:
        return hashlib.pbkdf2_hmac("sha256", code.encode(), bytes.fromhex(salt), 200_000).hex()

    def opened(self, token: str | None) -> bool:
        """Did this device type the code (since it was last changed)?"""
        kept = self.data.get("token")
        return bool(token and kept) and secrets.compare_digest(hashlib.sha256(token.encode()).hexdigest(), kept)

    def _token(self) -> str:
        # One for all the owner's devices, made from the code's own record, so that it can be given again.
        return hashlib.sha256(f"{self.data['salt']}:{self.data['hash']}:{self.data['seed']}".encode()).hexdigest()

    def set(self, code: str) -> str:
        code = code.strip()
        if not 4 <= len(code) <= 64:
            raise ValueError("code")
        salt = secrets.token_hex(16)
        self.state.data["owner"] = {"salt": salt, "hash": self._hash(code, salt), "seed": secrets.token_hex(16)}
        token = self._token()
        self.state.data["owner"]["token"] = hashlib.sha256(token.encode()).hexdigest()
        self.state.save()
        return token

    def clear(self):
        self.state.data.pop("owner", None)
        self.state.save()

    def wait(self) -> int:
        """Seconds until another try is allowed, after too many wrong codes."""
        return max(0, round(self.until - time.time()))

    def unlock(self, code: str) -> str | None:
        if self.wait() or not self.locked:
            return None
        if secrets.compare_digest(self._hash(code.strip()[:64], self.data["salt"]), self.data["hash"]):
            self.failed = 0
            return self._token()
        self.failed += 1
        if self.failed >= 5:
            self.until = time.time() + min(3600, 30 * 2 ** (self.failed - 5))
        return None
