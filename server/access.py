"""Who may open, edit and share a paper.

There are no accounts. Every browser makes one long random key and sends it with each request; the server keeps only its
SHA-256 hash. The person who creates a paper owns it. Other people come in through the invite link and can read. The owner
decides for each person: may they edit, and may they invite more people. The rules are checked here, on the server, for
every request and every typed letter. The buttons that a page hides are only for comfort.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import time
from pathlib import Path

RIGHTS = ("edit", "share")
TICKET_DAYS = 7
_cache: dict[str, Access] = {}


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def good_key(key: str | None) -> bool:
    return bool(key and re.fullmatch(r"[0-9a-f]{32,64}", key))


def _name(name: str | None) -> str:
    return " ".join(str(name or "").split())[:40] or "Someone"


def _color(color: str | None) -> str:
    return color if re.fullmatch(r"#[0-9a-fA-F]{6}", str(color or "")) else "#166534"


class Access:
    """The people of one paper. Kept in access.json next to the paper, never inside the zip for Overleaf."""

    def __init__(self, folder: Path):
        self.file = folder / "access.json"
        d = json.loads(self.file.read_text(encoding="utf-8")) if self.file.exists() else {}
        self.owner: str = d.get("owner", "")
        self.link: str = d.get("link") or secrets.token_urlsafe(18)
        self.secret: str = d.get("secret") or secrets.token_hex(32)
        self.people: dict[str, dict] = d.get("people", {})

    def save(self) -> None:
        tmp = self.file.with_suffix(".saving")
        tmp.write_text(json.dumps({k: getattr(self, k) for k in ("owner", "link", "secret", "people")}, indent=1,
                                  ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.file)

    # -------------------------------------------------------------- people
    def find(self, key: str | None) -> str | None:
        """The id of the person with this key."""
        h = _hash(key) if good_key(key) else ""
        return next((i for i, p in self.people.items() if h and hmac.compare_digest(p["key"], h)), None)

    def can(self, pid: str | None, what: str) -> bool:
        p = self.people.get(pid or "")
        return bool(p) and (what == "read" or pid == self.owner or bool(p.get(what)))

    def add(self, key: str, name: str, color: str = "", **rights) -> str:
        pid = self.find(key) or secrets.token_hex(5)
        self.people.setdefault(pid, {"key": _hash(key), "name": _name(name), "color": _color(color), "edit": False,
                                     "share": False, "asks": False, "since": time.time()}).update(rights)
        self.save()
        return pid

    def rename(self, pid: str, name: str, color: str) -> None:
        p = self.people[pid]
        if name and (_name(name), _color(color)) != (p["name"], p["color"]):
            p.update(name=_name(name), color=_color(color))
            self.save()

    def own(self, key: str, name: str, color: str = "") -> str:
        """Make this person the owner. An owner before them stays as a normal person who may edit and share."""
        if self.owner in self.people:
            self.people[self.owner].update(edit=True, share=True)
        self.owner = self.add(key, name, color, asks=False)
        self.save()
        return self.owner

    def allow(self, pid: str, **rights) -> None:
        self.people[pid].update({k: bool(v) for k, v in rights.items() if k in RIGHTS})
        if rights.get("edit") is not None:
            self.people[pid]["asks"] = False
        self.save()

    def remove(self, pid: str) -> None:
        """The person is out, and the old invite link stops working, so they cannot come back with it."""
        self.people.pop(pid)
        self.new_link()

    def new_link(self) -> str:
        self.link = secrets.token_urlsafe(18)
        self.save()
        return self.link

    def link_ok(self, link: str | None) -> bool:
        return bool(link) and hmac.compare_digest(str(link).encode(), self.link.encode())

    # ------------------------------------------------------------- tickets
    def ticket(self, pid: str) -> str:
        """For pictures and downloads, where a browser cannot send the key. It only allows reading this one paper."""
        body = f"{pid}.{int(time.time()) + TICKET_DAYS * 86400}"
        return f"{body}.{self._sign(body)}"

    def _sign(self, body: str) -> str:
        return hmac.new(self.secret.encode(), body.encode(), "sha256").hexdigest()[:32]

    def from_ticket(self, ticket: str | None) -> str | None:
        m = re.fullmatch(r"(([0-9a-f]{10})\.(\d{1,12}))\.([0-9a-f]{32})", ticket or "")
        ok = m and int(m[3]) > time.time() and hmac.compare_digest(self._sign(m[1]), m[4])
        return m[2] if ok and m[2] in self.people else None

    # ----------------------------------------------------------- for pages
    def card(self, pid: str) -> dict:
        p = self.people[pid]
        return {"id": pid, "name": p["name"], "color": p["color"], "owner": pid == self.owner, "asks": bool(p.get("asks")),
                "edit": self.can(pid, "edit"), "share": self.can(pid, "share")}


def of(folder: Path) -> Access:
    """One Access object for each paper, so every request sees a change at once."""
    key = str(folder)
    if key not in _cache:
        _cache[key] = Access(folder)
    return _cache[key]
