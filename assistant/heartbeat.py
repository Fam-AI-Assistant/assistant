# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Each runner's beat, so one that's stopped looks different from one that's quiet.

The assistant is one program with a handful of loops inside it (RUNNERS
below), plus the watch for dead lines, which runs on its own every minute so
it can still see the program when the program can't see itself. Each one
writes a beat as it goes round: when, and how often it means to. Nothing else
is kept.

A beat older than three of its rounds and a minute means that loop has
stopped. Until the program itself has beaten once, nothing is judged: setup
hasn't started it yet, which isn't trouble.

A loop whose rounds can take a while (fetching, building the briefing, a
background job) beats on its own while it runs (keep_beating), so a slow
round isn't taken for a stopped one. main starts every loop named in RUNNERS;
one that isn't started counts as stopped once the program is running. The
phone's door is judged only while it's switched on, the watch on the house
only while Home Assistant is connected, and the watch on traffic only while
traffic is on (expected).

Never raises: a beat that can't be written is logged once and the loop goes
on.
"""
from __future__ import annotations

import asyncio
import contextlib
import math
import os
import re
import time

from assistant import config, json_state, private_logs
from assistant.vlog import log

PROGRAM, WATCHDOG, PHONE, HOUSE, TRAFFIC = "program", "watchdog", "phone", "house", "traffic"
# name: (what to call it, how often it beats, in seconds)
RUNNERS = {
    PROGRAM: ("the assistant itself", 30),
    "reminders": ("the reminder runner", 30),
    "jobs": ("the background job runner", 30),
    "panels": ("the weather, scores, news and markets refresher", 60),
    "recap": ("the morning recap", 60),
    "backups": ("the backup runner", 60),
    "upkeep": ("the upkeep check", 60),
    PHONE: ("the phone's door", 30),
    HOUSE: ("the watch on the house", 30),
    TRAFFIC: ("the watch on traffic", 60),
    WATCHDOG: ("the watch for dead lines", 60),
}
SLACK_S = 60
OK, STOPPED, NOT_STARTED = "ok", "stopped", "not started"
_NAME = re.compile(r"[a-z]{1,20}")
_failed: set[str] = set()


def _path(name: str):
    return private_logs.HOME / "upkeep" / "beats" / f"{name}.json"


def beat(name: str, now: float | None = None) -> None:
    """This loop went round just now."""
    if name not in RUNNERS:
        return
    try:
        json_state.write(_path(name), {"at": round(time.time() if now is None else now, 1), "pid": os.getpid()})
        _failed.discard(name)
    except (OSError, ValueError) as e:
        if name not in _failed:
            _failed.add(name)
            log(f"[heartbeat] {RUNNERS[name][0]} couldn't write its beat ({type(e).__name__})")


async def keep_beating(name: str, every_s: float | None = None) -> None:
    """Beats for as long as it runs: for a loop that may sit inside one long
    piece of work, like a background job, so a long job isn't read as a
    stopped runner. Cancel it when the loop ends."""
    every_s = every_s or RUNNERS[name][1]
    while True:
        await asyncio.to_thread(beat, name)
        await asyncio.sleep(every_s)


def last(name: str) -> float | None:
    """When it last beat, or None."""
    got = json_state.read(_path(name), None)
    try:
        at = float(got["at"]) if isinstance(got, dict) else None
    except (KeyError, TypeError, ValueError):
        return None
    return at if at and math.isfinite(at) else None


def stale_after(name: str) -> float:
    return 3 * RUNNERS[name][1] + SLACK_S


def state(name: str, now: float | None = None) -> str:
    """OK, STOPPED, or NOT_STARTED for one that has never beaten."""
    now = time.time() if now is None else now
    at = last(name)
    if at is None:
        return NOT_STARTED
    # a beat is kept to a tenth of a second, so one just written can read a moment ahead
    return OK if -1 <= now - at <= stale_after(name) else STOPPED


def program_running(now: float | None = None) -> bool:
    return state(PROGRAM, now) == OK


def expected() -> list[str]:
    """The runners that should be going round on this Mac: all of them, less
    the phone's door and the watches on the house and on traffic while those are off."""
    on = {PHONE: "phone", HOUSE: "home_assistant", TRAFFIC: "traffic"}
    return [n for n in RUNNERS if n not in on or config.load()[on[n]]["on"]]


def stopped_inside(now: float | None = None) -> list[str]:
    """The loops inside a running program that have stopped (or never
    started), by name. Empty while the program itself isn't running: then
    it's the program that's down, not them."""
    if not program_running(now):
        return []
    return [n for n in expected() if n not in (PROGRAM, WATCHDOG) and state(n, now) != OK]


def _ago(seconds: float) -> str:
    s = max(0, int(seconds))
    if s < 90:
        return "just now"
    if s < 90 * 60:
        return f"{s // 60} minutes ago"
    if s < 36 * 3600:
        return f"about {round(s / 3600)} hours ago"
    return f"{s // 86400} days ago"


def report(now: float | None = None) -> list[str]:
    """One plain line per runner."""
    now = time.time() if now is None else now
    prog = state(PROGRAM, now)
    out = []
    for name in expected():
        called = RUNNERS[name][0]
        st, at = state(name, now), last(name)
        if prog == NOT_STARTED and name != WATCHDOG:
            out.append(f"{called[0].upper()}{called[1:]}: hasn't been started on this Mac yet.")
        elif st == OK:
            out.append(f"{called[0].upper()}{called[1:]}: running (last went round {_ago(now - at)}).")
        elif st == NOT_STARTED and (name == WATCHDOG or prog != OK):
            out.append(f"{called[0].upper()}{called[1:]}: hasn't started.")
        elif st == NOT_STARTED:
            out.append(f"{called[0].upper()}{called[1:]}: STOPPED (it never started).")
        elif name != PROGRAM and name != WATCHDOG and prog != OK:
            out.append(f"{called[0].upper()}{called[1:]}: not running, since the assistant itself isn't.")
        else:
            out.append(f"{called[0].upper()}{called[1:]}: STOPPED (last went round {_ago(now - at)}).")
    return out


def problems(now: float | None = None) -> list[str]:
    """What's wrong, in a few words each, for the self-check and the recap."""
    now = time.time() if now is None else now
    prog = state(PROGRAM, now)
    if prog == NOT_STARTED:
        return []
    if prog == STOPPED:
        out = ["the assistant itself isn't running"]
    else:
        out = [f"{RUNNERS[n][0]} has stopped" for n in stopped_inside(now)]
    if state(WATCHDOG, now) == STOPPED:
        out.append(f"{RUNNERS[WATCHDOG][0]} has stopped")
    return out


def forget(name: str) -> None:
    with contextlib.suppress(OSError, ValueError):
        if _NAME.fullmatch(name):
            _path(name).unlink(missing_ok=True)
