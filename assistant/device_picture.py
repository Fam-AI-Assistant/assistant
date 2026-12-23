# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the owner's own devices say about where they are, as last heard.

Four things, each only once the owner has picked in setup which of Home
Assistant's sensors says it:

  where   whether their phone is at home
  call    whether they're on a call
  focus   whether a Focus is on. Never which one
  ears    where their phone's sound goes

ha_events.py puts in what Home Assistant says. It's kept in memory only, one
word for each, with no history: nothing is written down, and it's forgotten
when the connection is lost. What it means is in presence.py.
"""
from __future__ import annotations

import threading

WHERE, CALL, FOCUS, EARS = "where", "call", "focus", "ears"
WHATS = (WHERE, CALL, FOCUS, EARS)
# How long each can be gone by without being said again. Home Assistant only says it when it changes, so these are
# hours. Where the phone is has no end: one that went flat still counts as being where it last was.
GOOD_S = {CALL: 3 * 3600, FOCUS: 12 * 3600, EARS: 3 * 3600}
NOTHING = ("", "unknown", "unavailable", "none")

_now: dict[str, tuple[str, float]] = {}
_lock = threading.Lock()


def heard(what: str, state: str | None, at: float) -> None:
    """Home Assistant said this, at this time. None: the same as before, said again."""
    if what not in WHATS:
        return
    with _lock:
        was = _now.get(what)
        if was and at < was[1]:
            return
        if state is not None:
            _now[what] = str(state).strip().lower()[:80], at
        elif was:
            _now[what] = was[0], at


def forget() -> None:
    with _lock:
        _now.clear()


def reading(what: str, now: float) -> str | None:
    """What it says, or None when it doesn't, or said it too long ago."""
    with _lock:
        got = _now.get(what)
    if got is None or got[0] in NOTHING or what in GOOD_S and now - got[1] > GOOD_S[what]:
        return None
    return got[0]
