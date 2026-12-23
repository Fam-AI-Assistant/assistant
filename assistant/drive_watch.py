# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reminders to leave, kept up with the traffic until they go.

One is an ordinary reminder (reminders.py) with a drive beside it: from where,
to where, and when they have to be there. So it's set, shown, cancelled and
sent like any other, by every way a reminder already goes, with the same walls.
It's due ten minutes before they have to leave, and says when that is.

From three hours before, the drive is asked about again every fifteen minutes,
and every five in the last three quarters of an hour. It moves when they'd
have to leave three minutes sooner. It's only put off while it's still an hour
away, and by ten minutes or more, so nobody who's been told a time finds that
it has slipped. What it says always has the newest drive in it.

When the traffic can't be looked up, nothing moves: it goes at the last time
that was known, and says so. A phone that can't be pushed to rings by itself
from what it was last handed (reminders.py), so one that hasn't been in touch
since the time moved rings at the old one.

The same rounds look at the owner's calendar when that's switched on
(trip_leave.py), and see once a day that the key still works.
"""
from __future__ import annotations

import asyncio
import contextlib
import time
from datetime import datetime

from assistant import heartbeat, reminders, tomtom_key, traffic
from assistant.vlog import log

TITLE = "Time to leave"
BEFORE_S = 10 * 60                            # how long before they have to leave it goes off
WATCH_S, CLOSE_S = 3 * 3600, 45 * 60          # it's looked at again from here, and more often from here
EVERY_S, CLOSE_EVERY_S = 15 * 60, 5 * 60
SOONER_S, LATER_S, SETTLED_S = 3 * 60, 10 * 60, 3600
OLD_S = 30 * 60                               # a drive time older than this is said to be
TICK_S = 60


def clock(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%-I:%M %p").replace(":00 ", " ")


# ---- one reminder ------------------------------------------------------------------------------------

def plan(start: tuple, to: tuple, arrive: float, early_min: int, now: float) -> dict:
    """When to leave to be there on time. The drive is asked for as if they left
    then, so a drive in the rush hour is a rush-hour drive. traffic.NoAnswer if it can't be."""
    leave = arrive - (30 + early_min) * 60
    for _ in range(2):
        asked = leave
        d = traffic.drive(start, to, max(asked, now), now)
        leave = arrive - (early_min + d.minutes) * 60
        if abs(leave - asked) < 15 * 60:
            break
    return {"leave": round(leave), "minutes": d.minutes, "clear": d.clear, "checked": round(now), "tried": round(now)}


def words(drive: dict, now: float, old: bool = False) -> str:
    """What the reminder says. It goes off up to ten minutes before they leave."""
    to = traffic.Place("home", "", 0, 0, True, True) if drive["to"] == "home" else traffic.from_kept(drive["to"])
    late, there = drive["leave"] <= now + 60, now + drive["minutes"] * 60
    said = f"{'Leave now' if late else f'Leave by {clock(drive['leave'])}'} for {drive.get('what') or to.name}. "
    said += f"From {drive['from']} to {to.called} is {traffic.much(traffic.Drive(drive['minutes'], drive['clear']))}. "
    said += f"That gets you there about {clock(there)}." if late and there > drive["arrive"] else f"It's for {clock(drive['arrive'])}."
    return said + (" The traffic couldn't be looked up lately, so allow a little more." if old else "")


def make(w: traffic.Way, arrive: float, what: str, now: float) -> dict:
    """The drive that's kept beside a reminder. Home isn't written in it, only that it's from there."""
    early = int(traffic.settings()["early_min"])
    return {"to": traffic.as_kept(w.to), "start": None if w.start_called == "home" else list(w.start), "from": w.start_called,
            "arrive": round(arrive), "early": early, "what": traffic.plain(what), **plan(w.start, w.to.at, arrive, early, now)}


def add(line: str | None, who, kind: str, w: traffic.Way, arrive: float, what: str = "", now: float | None = None) -> str:
    """Sets one from `line`, and says how it went. traffic.NoAnswer when there's no drive time."""
    now = time.time() if now is None else now
    if arrive <= now:
        return "It isn't set. That time has already gone by."
    d = make(w, arrive, what, now)
    due = d["leave"] - BEFORE_S
    if due < now + 60:
        there = now + d["minutes"] * 60
        return (f"From {w.start_called} to {w.to.called} is {traffic.much(traffic.Drive(d['minutes'], d['clear']))}, so "
                + (f"leaving right now gets there about {clock(there)}." if there > arrive else f"it's time to leave: by {clock(d['leave'])}.")
                + " That's too soon for a reminder, so none is set.")
    res = reminders.add(line, who, words(d, now), None, scope=kind, title=TITLE, now=now, due=due, drive=d)
    if not res["ok"]:
        return res["said"]
    spare = f" That leaves {traffic.long(d['early'])} to spare." if d["early"] else ""
    return (res["said"] + spare + " It's looked at again until then, and comes sooner if the traffic gets worse. "
            "Say which place it is, in case it's the wrong one.")


# ---- keeping up with the traffic --------------------------------------------------------------------------

def _to_look(r: dict, now: float) -> bool:
    left = r["due"] - now
    every = CLOSE_EVERY_S if left <= CLOSE_S else EVERY_S
    return left <= WATCH_S and now - float(r["drive"].get("tried") or 0) >= every - 5


def look_again(r: dict, now: float) -> str:
    """"moved", "same", or "no answer"."""
    was, due = r["drive"], r["due"]
    to, start = traffic.from_kept(was["to"]), was["start"] or traffic.home()
    try:
        if to is None or start is None:
            raise traffic.NoAnswer("home, or the place, isn't known any more")
        d = traffic.drive(tuple(start), to.at, max(was["leave"], now), now)
    except traffic.NoAnswer:
        old = due - now <= EVERY_S and now - was["checked"] > OLD_S
        reminders.change_drive(r["id"], due, due, words(was, now, old=True) if old else r["text"], {**was, "tried": round(now)})
        return "no answer"
    leave = round(was["arrive"] - (was["early"] + d.minutes) * 60)
    found = {**was, "minutes": d.minutes, "clear": d.clear, "checked": round(now), "tried": round(now)}
    sooner = was["leave"] - leave
    if sooner >= SOONER_S or -sooner >= LATER_S and due - now > SETTLED_S:
        found["leave"] = leave
        reminders.change_drive(r["id"], due, max(leave - BEFORE_S, round(now)), words(found, now), found)
        return "moved"
    reminders.change_drive(r["id"], due, due, words(found, now), found)
    return "same"


def look_at_the_key(now: float) -> None:
    """Nothing has been asked of TomTom for a day, so a short drive by home is."""
    at = traffic.home()
    if at is None or not tomtom_key.due(now):
        return
    tomtom_key.looked(now)
    with contextlib.suppress(traffic.NoAnswer):       # what's wrong with a key was told as it was found
        traffic.drive(at, (at[0] - 0.02 if at[0] > 0 else at[0] + 0.02, at[1]), None, now)


def tick(now: float | None = None) -> dict:
    """One round. How many were looked at, and how each went."""
    now, went = time.time() if now is None else now, {}
    if not traffic.on():
        return went
    for r in reminders.everything():
        if r.get("status") != reminders.SCHEDULED or not isinstance(r.get("drive"), dict):
            continue
        try:
            if _to_look(r, now):
                how = look_again(r, now)
                went[how] = went.get(how, 0) + 1
        except Exception as e:                # one that goes wrong never stops the rest, and still goes at its time
            log(f"[traffic] a reminder to leave couldn't be looked at again ({type(e).__name__})")
    look_at_the_key(now)
    return went


def problems() -> list[str]:
    """For the self-check."""
    if not traffic.on():
        return []
    from assistant import trip_leave          # it sets its reminders from what's here
    home = [] if traffic.home() else ["Traffic is on, but it doesn't know where home is, so there are no drive times. To say: "
                                      "./setup.sh open traffic"]
    return [x for x in (tomtom_key.problem(),) if x] + home + trip_leave.problems()


class Runner:
    """A look every minute, for as long as the program runs (main starts it).
    The calendar is read in a round of its own: that can take a minute."""

    def __init__(self, every_s: float = TICK_S):
        self.every_s = every_s
        self._stop = asyncio.Event()

    def stop(self) -> None:
        self._stop.set()

    async def run(self) -> None:
        from assistant import trip_leave
        beating = asyncio.ensure_future(heartbeat.keep_beating(heartbeat.TRAFFIC))
        try:
            await asyncio.gather(self._round(tick, "the traffic"), self._round(trip_leave.tick, "the calendar"))
        finally:
            beating.cancel()
            with contextlib.suppress(BaseException):
                await beating

    async def _round(self, look, what: str) -> None:
        while not self._stop.is_set():
            try:
                await asyncio.to_thread(look)
            except Exception as e:
                log(f"[traffic] a look at {what} went wrong this time ({type(e).__name__})")
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._stop.wait(), self.every_s)
