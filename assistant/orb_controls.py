# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the orb's buttons ask for, and the alerts the orb shows.

The orb and the assistant are two programs that leave each other small files,
so either can stop without the other (signals.py has the rest of them).

  state/ask.json      {"id", "what", "ts"}: the orb was asked to stop, replay,
                      mute or unmute. The newest one is the one that counts.
  orb/muted.json      whether it's muted, kept through a restart: a voice
                      that comes back by itself at night is the wrong surprise
  orb/window/beat.json {"at", "pid", "seen"}: the orb is up, and whether
                      anybody could see it (not behind a lock, say)
  orb/alerts/         one file for each alert on the orb:
    <id>.json         what it says, left by whichever program had the alert
    <id>.shown        the orb has it on the screen (the "go" it was sent with)
    <id>.closed       somebody closed it there

An alert only counts as shown once the orb says so. If the orb isn't up, or
nobody could see it, or it doesn't say so in a few seconds, alerts.py goes on
to macOS's own notification, and to email. Closing one at the orb marks it
read in the Mac's Messages, the same as opening it there. A security alert
stays on the list of ones the owner hasn't seen, whoever closes it.

The same asks can be typed at the Mac, for when the orb isn't there:

    python -m assistant.orb_controls stop | replay | mute | unmute
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import secrets
import sys
import time

from assistant import household, json_state, messages, private_logs, secret_shapes, signals
from assistant.vlog import log

ASKS = ("stop", "replay", "mute", "unmute")
ASK_FRESH_S = 5                               # one left while the program was starting isn't acted on later
LOOK_EVERY_S = 0.1
BEAT_FRESH_S = 30                             # it's every ten seconds (orb/main.js)
SHOWN_WAIT_S = 4                              # for the orb to say it's on the screen
SWEEP_EVERY_S = 2
KEPT_S = 24 * 3600                            # an alert nobody closed leaves the orb; it's still in Messages
MOST = 20
TITLE_MAX, TEXT_MAX = 100, 600
_ID = re.compile(r"[0-9a-f]{12}")
_said_trouble = False


def _orb():
    return private_logs.HOME / "orb"


# ---- muted or not ----------------------------------------------------------------------------

def was_muted() -> bool:
    got = json_state.read(_orb() / "muted.json", None)
    return isinstance(got, dict) and got.get("muted") is True


def keep_muted(on: bool) -> None:
    try:
        json_state.write(_orb() / "muted.json", {"muted": bool(on)})
    except (OSError, ValueError) as e:
        log(f"[orb] whether it's muted couldn't be saved ({type(e).__name__}); it holds until the next start")


# ---- the orb's buttons --------------------------------------------------------------------------

def _ask_file():
    return signals.folder() / "ask.json"


def ask(what: str) -> None:
    """Leaves the same note the orb's buttons do."""
    private_logs.owner_only(signals.folder())
    json_state.write(_ask_file(), {"id": secrets.token_hex(8), "what": what, "ts": time.time()})


class Asks:
    """The newest thing asked for, once each. One from before this start
    doesn't count."""

    def __init__(self):
        self._last = (self._look() or {}).get("id")

    @staticmethod
    def _look() -> dict | None:
        d = json_state.read(_ask_file(), None)
        if (isinstance(d, dict) and isinstance(d.get("id"), str) and d.get("what") in ASKS
                and isinstance(d.get("ts"), (int, float))):
            return d
        return None

    def next(self) -> str:
        d = self._look()
        if d is None or d["id"] == self._last:
            return ""
        self._last = d["id"]
        return d["what"] if abs(time.time() - d["ts"]) < ASK_FRESH_S else ""


async def serve(line, listening, stop: asyncio.Event, every_s: float = LOOK_EVERY_S) -> None:
    """Does what's asked, and keeps the orb told which of its buttons would do
    anything. `line` is main.MacLine; `listening()` is whether a microphone is
    open: what's said next is on its way then, so nothing is played over it."""
    asks, told, ways = Asks(), None, {"stop": line.stop_talking, "replay": line.replay,
                                      "mute": lambda: line.mute(True), "unmute": lambda: line.mute(False)}
    while not stop.is_set():
        try:
            what = asks.next()
            if what and not (what == "replay" and listening()):
                done = ways[what]()
                if asyncio.iscoroutine(done):
                    await done
            now = line.controls()
            if now != told and signals.set_controls(now):      # one that couldn't be left is tried again
                told = now
        except Exception as e:
            log(f"[orb] something asked for at the orb wasn't done ({type(e).__name__})")
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(stop.wait(), every_s)


# ---- is it up? -------------------------------------------------------------------------------------

def beat() -> dict | None:
    """The orb's last beat, if it makes sense."""
    d = json_state.read(_orb() / "window" / "beat.json", None)
    if (isinstance(d, dict) and isinstance(d.get("at"), (int, float)) and not isinstance(d["at"], bool)
            and type(d.get("pid")) is int and d["pid"] > 1):
        return d
    return None


def _there(pid: int) -> bool:
    try:
        os.kill(pid, 0)                       # 0 asks whether it's there; it sends nothing
        return True
    except PermissionError:
        return True
    except (OSError, OverflowError):
        return False


def up(now: float | None = None) -> bool:
    """The orb's program is running and going round."""
    d, now = beat(), time.time() if now is None else now
    return bool(d and abs(now - d["at"]) <= BEAT_FRESH_S and _there(d["pid"]))


def can_be_seen(now: float | None = None) -> bool:
    d = beat()
    return bool(d and d.get("seen") is True and up(now))


# ---- alerts on the orb --------------------------------------------------------------------------------

def _alerts():
    return _orb() / "alerts"


def _cut(text, most: int) -> str:
    s = str(text or "").strip()
    return s if len(s) <= most else s[:most - 3].rstrip() + "..."


def _all() -> dict[str, dict]:
    """What's on the orb now, by id."""
    try:
        names = [p.stem for p in _alerts().glob("*.json")]
    except OSError:
        return {}
    got = {n: json_state.read(_alerts() / f"{n}.json", None) for n in names if _ID.fullmatch(n)}
    return {n: d for n, d in got.items() if isinstance(d, dict)}


def _drop(entry: str) -> None:
    # The note that it was closed goes last: until then it's still to be marked read.
    for end in ("json", "shown", "closed"):
        with contextlib.suppress(OSError):
            (_alerts() / f"{entry}.{end}").unlink(missing_ok=True)


def leave_alert(title: str, text: str, *, entry: str | None = None, tag: str = "", security: bool = False,
                gentle: bool = False) -> tuple[str, str] | None:
    """Puts one where the orb looks. `entry` is its id in the Mac's Messages,
    so closing it can mark it read; `gentle` (a reminder) doesn't turn the orb
    red. Gives back its id and this showing's own mark, or None if it couldn't
    be left. One with the same tag takes the place of the last."""
    global _said_trouble
    entry = entry if entry and _ID.fullmatch(entry) else secrets.token_hex(6)
    go = secrets.token_hex(6)
    try:
        folder = private_logs.owner_only(_alerts())
        for old, d in _all().items():
            if tag and d.get("tag") == tag and old != entry and not d.get("security"):
                _drop(old)
        for end in ("shown", "closed"):
            (folder / f"{entry}.{end}").unlink(missing_ok=True)
        json_state.write(folder / f"{entry}.json", {
            "id": entry, "go": go, "at": time.time(), "title": _cut(secret_shapes.scrub(str(title or "")), TITLE_MAX),
            "text": _cut(secret_shapes.scrub(str(text or "")), TEXT_MAX),
            "tag": tag, "security": bool(security), "gentle": bool(gentle)})
        _said_trouble = False
        return entry, go
    except (OSError, ValueError, TypeError) as e:
        if not _said_trouble:
            _said_trouble = True
            log(f"[orb] an alert couldn't be left for the orb ({type(e).__name__})")
        return None


def show_alert(title: str, text: str, *, wait_s: float | None = None, **how) -> bool:
    """Shows it at the orb. True only once the orb says it's on the screen.
    Left there either way: an orb that opens later, or a screen that's
    unlocked later, still shows it."""
    wait_s = SHOWN_WAIT_S if wait_s is None else wait_s
    if _just_closed(how.get("entry")):        # a reminder's repeat, as somebody closed the last one
        return True
    could = can_be_seen()
    left = leave_alert(title, text, **how)
    if left is None or not could:
        return False
    entry, go = left
    end = time.monotonic() + wait_s
    while time.monotonic() < end:
        with contextlib.suppress(OSError, ValueError):
            if (_alerts() / f"{entry}.shown").read_text(encoding="utf-8").strip() == go:
                return True
        time.sleep(0.05)
    log("[orb] the orb didn't say an alert was on the screen")
    return False


def _just_closed(entry: str | None) -> bool:
    """Closed at the orb a moment ago, and not marked read yet: it is now."""
    if not entry or not _ID.fullmatch(entry) or not (_alerts() / f"{entry}.closed").exists():
        return False
    messages.set_read(household.MAC, [entry])
    if not messages.is_read(household.MAC, entry):
        return False
    _drop(entry)
    return True


def sweep(now: float | None = None) -> int:
    """Marks what was closed at the orb as read, and takes off it what was
    closed, read somewhere else, or has been there a day. How many went."""
    now, gone = time.time() if now is None else now, 0
    try:
        closed = {p.stem for p in _alerts().glob("*.closed") if _ID.fullmatch(p.stem)}
    except OSError:
        return 0
    there = _all()
    if not closed and not there:
        return 0
    try:
        messages.all_of(household.MAC, strict=True)
    except OSError:
        return 0                              # the list can't be read just now: all of it is tried again
    for entry in closed:
        messages.set_read(household.MAC, [entry])
        if messages.is_read(household.MAC, entry) is False:
            continue                          # the list couldn't be saved: it's tried again
        _drop(entry)
        gone += 1
    # Too many: the oldest go, and a security alert only after everything else.
    left = sorted((e for e in there if e not in closed),
                  key=lambda e: (there[e].get("security") is True, _at(there[e])), reverse=True)
    for n, entry in enumerate(left):
        if n >= MOST or not -60 <= now - _at(there[entry]) <= KEPT_S or messages.is_read(household.MAC, entry):
            _drop(entry)
            gone += 1
    return gone


def _at(d: dict) -> float:
    at = d.get("at")
    return float(at) if isinstance(at, (int, float)) else 0.0


async def keep_swept(stop: asyncio.Event, every_s: float = SWEEP_EVERY_S) -> None:
    while not stop.is_set():
        try:
            await asyncio.to_thread(sweep)
        except Exception as e:
            log(f"[orb] what was closed at the orb wasn't looked at ({type(e).__name__})")
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(stop.wait(), every_s)


# ---- at the Mac ----------------------------------------------------------------------------------------

def main(argv: list[str]) -> int:
    if len(argv) != 1 or argv[0] not in ASKS:
        print("usage: python -m assistant.orb_controls " + " | ".join(ASKS))
        return 2
    if argv[0] in ("mute", "unmute"):         # so it holds even with the assistant stopped
        keep_muted(argv[0] == "mute")
    try:
        ask(argv[0])
    except (OSError, ValueError) as e:
        print(f"That couldn't be passed on ({type(e).__name__}).")
        return 1
    print("Asked.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
