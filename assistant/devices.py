# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The phones that may use the assistant: one key each, and whose line it is.

A phone makes its own key, in its security chip, and never sends it. The Mac
keeps only the public half, here: nothing in this file lets anybody in. Each
request a phone makes is signed with its key, and this is where that's
checked. Any phone can be taken off by itself, and it holds from its next
request.

  {"version": 1,
   "phones": {"<id>": {"name", "line", "person", "tier", "key", "login", "paired", "seen"}}}

The id is worked out from the public key. `person` and `tier` are who the line
belonged to when the phone was paired: if the line is somebody else's now, or
they were given another tier, the phone is refused until it's paired again.
`login` is a fingerprint of the Tailscale login it was paired under.

What a phone signs, so its app can do the same: these six lines, joined by a
line feed, with ECDSA on the P-256 curve over their SHA-256.

    assistant-phone-1
    the method, in capitals
    the whole path, with anything after a "?"
    the SHA-256 of the body, in small hex (of nothing, when there's none)
    the time, in whole seconds since 1970
    a number used once: 16 random bytes in base64url, without the "="

It sends them as X-Phone (its id), X-Phone-Time, X-Phone-Once and
X-Phone-Signature (the signature in DER, in ordinary base64). Its key goes to
the Mac once, when it's paired: the 65 bytes of the uncompressed point, in
ordinary base64. Its id is the first 20 hex digits of those bytes' SHA-256.

A file that can't be read lets nobody in, and isn't written over: see
start_over().

What a phone's app says about itself is kept beside that list, one small file
each: the reminders it holds and will ring by itself, when the app runs out,
where Apple takes a push for it, and which job cards it has up. Nothing there
lets anybody in either.
"""
from __future__ import annotations

import base64
import binascii
import contextlib
import fcntl
import hashlib
import json
import os
import re
import time
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

from assistant import household, json_state, private_logs
from assistant.vlog import log

VERSION = 1
SEEN_EVERY_S = 600                            # how old "last seen" may get before it's written again
NAME_MAX = 30
_ID = re.compile(r"[0-9a-f]{20}")
_WORDS = ("name", "line", "person", "tier", "key", "login")


class Damaged(Exception):
    """The list of phones is there and can't be used."""


@dataclass(frozen=True)
class Phone:
    id: str
    name: str
    line: str
    person: str
    tier: str
    key: str
    login: str
    paired: float
    seen: float


def folder() -> Path:
    return private_logs.HOME / "phone"


def path() -> Path:
    return folder() / "devices.json"


# ---- keys -------------------------------------------------------------------------------------------

def _bytes(text, most: int) -> bytes | None:
    try:
        return base64.b64decode(text, validate=True) if isinstance(text, str) and len(text) <= most else None
    except (binascii.Error, ValueError):
        return None


def _point(key) -> ec.EllipticCurvePublicKey | None:
    raw = _bytes(key, 100)
    try:
        return ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw) if raw and len(raw) == 65 else None
    except ValueError:                        # not on the curve
        return None


def id_of(key) -> str:
    """The id of the phone with this public key, or "" when it isn't one."""
    return hashlib.sha256(_bytes(key, 100)).hexdigest()[:20] if _point(key) else ""


def message(method: str, where: str, body: bytes, at: str, once: str) -> bytes:
    return "\n".join(("assistant-phone-1", method, where, hashlib.sha256(body).hexdigest(), at, once)).encode()


def signed(key, signature, what: bytes) -> bool:
    point, sig = _point(key), _bytes(signature, 200)
    if point is None or not sig:
        return False
    try:
        point.verify(sig, what, ec.ECDSA(hashes.SHA256()))
        return True
    except InvalidSignature:
        return False


def login_mark(device: str, login: str) -> str:
    return hashlib.sha256(f"{device}|{login.strip().lower()}".encode()).hexdigest()


def plain_name(said) -> str:
    """What a phone calls itself, cut to short plain characters."""
    kept = "".join(c if c.isalnum() or c in "-.'\u2019" else " " for c in str(said or "")[:200])
    return " ".join(kept.split())[:NAME_MAX].strip() or "A phone"


# ---- the list ---------------------------------------------------------------------------------------

def _one(pid, d) -> Phone:
    one = Phone(id=pid, **{k: d[k] for k in _WORDS}, paired=float(d["paired"]), seen=float(d["seen"]))
    if not all(isinstance(getattr(one, k), str) for k in ("id", *_WORDS)) or not _ID.fullmatch(pid) or id_of(one.key) != pid:
        raise ValueError("a phone's entry is damaged")
    return one


def _read() -> dict[str, Phone]:
    f = path()
    try:
        if not f.exists():
            return {}
        if not private_logs.is_private(f):
            raise ValueError("other accounts on this Mac can open it")
        got = json_state.strict(f.read_text(encoding="utf-8"))
        if got["version"] != VERSION:
            raise ValueError("it isn't a list we know")
        return {pid: _one(pid, d) for pid, d in got["phones"].items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as e:
        raise Damaged("the list of phones can't be used, so no phone gets in. To start it over, and then add each phone again, "
                      "type .venv/bin/python -m assistant.phone_pair start-over") from e


def _write(phones: dict[str, Phone]) -> None:
    json_state.write(path(), {"version": VERSION, "phones": {
        p.id: {k: v for k, v in asdict(p).items() if k != "id"} for p in phones.values()}})


@contextlib.contextmanager
def held(what: str = "devices"):
    """One at a time, across the assistant and setup."""
    path_ = private_logs.owner_only(folder()) / (what + ".lock")
    with open(os.open(path_, os.O_RDWR | os.O_CREAT, 0o600), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def every() -> list[Phone]:
    """All of them, the first one paired first. Damaged if the list can't be used."""
    return sorted(_read().values(), key=lambda p: (p.paired, p.id))


def add(key: str, name: str, line: str, login: str, now: float | None = None) -> Phone:
    """A phone the owner said yes to at the Mac. Only phone_pair.py calls this.
    `login` is the login's fingerprint (login_mark)."""
    here, pid = household.line(line), id_of(key)
    if not pid or here.person is None:
        raise ValueError("that isn't a phone's key, or nobody has that line")
    now = time.time() if now is None else now
    one = Phone(pid, plain_name(name), line, here.person.id, here.person.tier, key, login, now, now)
    with held():
        _write({**_read(), pid: one})
    return one


def remove(device: str) -> bool:
    """Takes one off. It's refused from its next request on, and one that's
    under way is dropped (phone_door.py)."""
    with held():
        phones = _read()
        gone = phones.pop(device, None)
        if gone:
            _write(phones)
            _notes_path(device).unlink(missing_ok=True)
    if gone:
        _off_the_map()
    return gone is not None


def start_over() -> None:
    """An empty list in place of one that can't be used. Every phone is paired again."""
    with held():
        _write({})
    _off_the_map()


def _off_the_map() -> None:
    """What was said on a phone that's off now, and what was kept from it, goes
    with it. Nobody sees it already, and the program tries again every minute."""
    from assistant import location_sharing    # it asks this module about the phones
    try:
        location_sharing.tidy()
    except Exception as e:
        log(f"[map] what a phone left couldn't be deleted yet ({type(e).__name__})")


def standing(device) -> tuple[Phone | None, bool]:
    """(the phone, whether its line is still the one it was paired to), read
    fresh every time. (None, False) for one nobody paired."""
    try:
        one = _read().get(device) if isinstance(device, str) else None
    except Damaged as e:
        log(f"[phone] {e}")
        one = None
    if one is None:
        return None, False
    here = household.line(one.line)
    return one, here.person is not None and (here.person.id, here.person.tier) == (one.person, one.tier)


def saw(phone: Phone, now: float | None = None) -> None:
    """It was here just now. Its first time is always written down: that's what says
    pairing worked. Never raises: this is only for the owner to look at."""
    now = time.time() if now is None else now
    if now - phone.seen < SEEN_EVERY_S and phone.seen > phone.paired:
        return
    with contextlib.suppress(OSError, Damaged):
        with held():
            phones = _read()
            if phone.id in phones:            # not taken off meanwhile
                _write({**phones, phone.id: replace(phones[phone.id], seen=now)})


def on(line: str) -> bool:
    """Whether a phone is in on this line, so that something sent to it is read.
    True when the list can't be used: then nobody knows."""
    try:
        return any(p.line == line and standing(p.id)[1] for p in every())
    except Damaged:
        return True


def of(person: str) -> list[Phone]:
    """This person's phones that would be let in right now. None if the list can't be used."""
    try:
        return [p for p in every() if p.person == person and standing(p.id)[1]]
    except Damaged:
        return []


# ---- what a phone's app has said about itself ---------------------------------------------------------

HOLDS_GOOD_S = 3 * 86400                      # one not heard from for longer may not have the app any more


def _notes_path(device: str) -> Path:
    if not _ID.fullmatch(device):
        raise ValueError("that isn't a phone's id")
    return folder() / "notes" / f"{device}.json"


def notes(device: str) -> dict:
    """{"holds": [reminder keys], "held_at", "ends": when the app runs out, or
    0, "told": the "ends" the owner was warned of, "shown": [message ids],
    "push": where Apple takes a push for it (apns.py), "cards": the job cards
    it has up (live_activity.py)}."""
    got = json_state.read(_notes_path(device), {})
    return got if isinstance(got, dict) else {}


def alter(device: str, change) -> None:
    """change(what's noted), which alters it in place, with nobody else at it.
    Not for one that was taken off meanwhile."""
    with held():
        if device in _read():
            was = notes(device)
            now = json.loads(json.dumps(was))
            change(now)
            if now != was:                    # a phone's waiting request looks at when it was saved
                json_state.write(_notes_path(device), now)


def note(device: str, **now) -> None:
    """Changes these."""
    alter(device, lambda notes: notes.update(now))


def number(value) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


def holds(person: str, key: str, due: float, now: float) -> bool:
    """One of this person's phones has said it holds this reminder, for that
    time, and will still be able to ring it."""
    for phone in of(person):
        got = notes(phone.id)
        ends, at = number(got.get("ends")), number(got.get("held_at"))
        if key in (got.get("holds") or ()) and now - at <= HOLDS_GOOD_S and (not ends or ends > due):
            return True
    return False
