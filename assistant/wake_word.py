# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the Mac tells a phone about hands-free, and what a phone tells back
about how its listening goes.

The listening is the phone's own: it hears "Hey" and the name, and only then
sends anything here (wake_name.py says how a listener for the name is made).
Hands-free is an item on the phone's menu, the owner's phone only for now, off
until they pick it. It isn't offered at all until the app can listen.

  settings()    what the app gets with the rest of what it shows about itself
                (/me), while hands-free is on for that line
  POST /wake    {"events": [...]}: how often it woke, nearly woke or was wrong,
                to tell whether the name works in their own rooms. Each is a
                few fixed words and numbers, checked one by one, so nothing
                anybody said can be in it. Kept 30 days with the line's records

  python -m assistant.wake_word      how the owner's phones have been doing
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

from assistant import handsfree, household, json_state, wake_name

KEPT_DAYS = 30
MOST = 100                                    # events in one go
WHAT = {"woke": "woke", "nearly": "nearly woke", "wrong": "woke when nobody meant it", "missed": "missed being called"}
CHECK = ("name", "like it", "other", "none")  # what the phone's second check heard
AHEAD_S = 300                                 # a phone's clock may be this far off


def items() -> list[str]:
    """What setup and the app list on the phone's menu: all of it, once the app can listen for a name."""
    return [w for w in household.PHONE_ITEMS if w != handsfree.ITEM or wake_name.app_here()]


def settings(line: str | None = None) -> dict:
    ours = handsfree.settings(line)
    return {"minutes": ours["minutes"], "follow_up_s": ours["follow_up_s"], "locked": ours["locked"], "aloud": ours["aloud"],
            "ears": ours["ears"],
            "listener": str(wake_name.record().get("sha256") or "")[:12] if wake_name.for_the_app() else ""}


# ---- how it's been going ---------------------------------------------------------------------------------

def path(line: str) -> Path:
    return household.folder(line) / "wake.jsonl"


def _event(e, now: float) -> dict:
    """The event, if it's nothing but what one has. ValueError otherwise."""
    if not isinstance(e, dict) or set(e) != {"at", "what", "sure", "check", "locked"}:
        raise ValueError
    at, sure = e["at"], e["sure"]
    if any(isinstance(n, bool) or not isinstance(n, (int, float)) for n in (at, sure)):
        raise ValueError
    if e["what"] not in tuple(WHAT) or e["check"] not in CHECK or not isinstance(e["locked"], bool) or not 0 <= sure <= 1 \
            or not now - KEPT_DAYS * 86400 <= at <= now + AHEAD_S:
        raise ValueError
    return {"heard_at": round(float(at)), "what": e["what"], "sure": round(float(sure), 2), "check": e["check"], "locked": e["locked"]}


def note(line: str, events, now: float | None = None) -> int:
    """Keeps these. ValueError, and none is kept, if any isn't just what it should be."""
    now = time.time() if now is None else now
    if not isinstance(events, list) or not 0 < len(events) <= MOST:
        raise ValueError
    good = [_event(e, now) for e in events]
    for e in good:
        json_state.append_log(path(line), e, KEPT_DAYS)
    return len(good)


def report(line: str, now: float | None = None) -> str:
    now = time.time() if now is None else now
    rows = [r for r in json_state.read_log(path(line)) if now - r["at"] <= KEPT_DAYS * 86400]
    if not rows:
        return "Nothing has been heard from a phone's listening yet."
    counts = {w: sum(r.get("what") == w for r in rows) for w in WHAT}
    return (f"In the last {KEPT_DAYS} days: " + ", ".join(f"{WHAT[w]} {n} time{'' if n == 1 else 's'}" for w, n in counts.items() if n)
            + f". Locked for {sum(r.get('locked') is True for r in rows)} of them.")


def main() -> int:
    me = household.owner()
    print(report(household.phone_line_id(me.id)) if me else "The household isn't set up yet.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
