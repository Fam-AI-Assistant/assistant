# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The upkeep checks: one loop inside the program that keeps an eye on everything around it.

Once a minute (main starts it, like the other loops):
  * the family map (location.py): what's past its time is deleted, and what
    was kept for somebody whose yes has ended;
  * the wall check (line_walls_check.py), when the household file has changed,
    once a day, and every fifteen minutes after one that failed: whether each
    line has only what the owner gave it. The owner hears when it fails;
  * the outside services' status pages, each when it's due (vendor_status.py);
  * the Claude sign-in's end date, every hour (signin_expiry.py);
  * the Mac's free space, every hour: under 20 gigabytes the owner hears
    once a day, or again if it drops another 5; under 8, where the
    assistant's records and notes stop saving, at once; back over 25, a quiet
    note in the alert's place;
  * the backups (backups.py makes them), every hour: the owner hears once when
    one isn't working, again after a week, and gets a quiet note once it is;
  * the restart the owner said they'd make to end setup, if they did
    (closing_check.py): whether everything came back by itself;
  * the family map's own alerts (location_alerts.py): what changed with a
    child's phone, and what's waiting to be told. The owner hears once if their
    answers about the map can't be read, since nobody sees anybody then;
  * the alerts still on their way (alert_outbox.py), each tried again when
    it's due;
  * the app on the owner's phone, when it's about to run out (phone_feed.py);
  * the two dates that would shut the phone out, every hour while it's switched
    on: this Mac's Tailscale sign-in, and the certificate for its address
    (tailscale_watch.py);
  * the watch for dead lines (line_watchdog.py), which watches this program
    from outside: if it has stopped, the owner hears once, and again when
    it's back. So each of the two watches the other.

Each one is on its own: one that goes wrong never stops the rest.
"""
from __future__ import annotations

import asyncio
import contextlib
import time

from assistant import alert_outbox, alerts, backups, closing_check, heartbeat, household, json_state, line_walls_check, location
from assistant import location_alerts, location_sharing, packets, phone_feed, private_logs, signin_expiry, system_check, tailscale_watch, vendor_status
from assistant.vlog import log

TICK_S = 60
SIGNIN_EVERY_S = 3600
DISK_EVERY_S = 3600
LOW_GB, CLEAR_GB, DANGER_GB, STEP_GB = 20.0, 25.0, 8.0, 5.0
LOW_AGAIN_S = 24 * 3600
DISK_TAG, WATCH_TAG, MAP_TAG = "disk", "watchdog-watch", "family-map-answers"
BACKUPS_EVERY_S = 3600
BACKUP_AGAIN_S = 7 * 86400
TAILSCALE_EVERY_S = 3600


def _state_path():
    return private_logs.HOME / "upkeep" / "upkeep.json"


def _state() -> dict:
    got = json_state.read(_state_path(), {})
    return got if isinstance(got, dict) else {}


def _save(st: dict) -> None:
    json_state.write(_state_path(), st)


def _packet(what: str, sender: str) -> dict:
    return packets.make(what, origin="code", sender=sender, source="the upkeep checks")


def _quiet(title: str, text: str, tag: str, sender: str) -> None:
    alerts.settled(title, text, tag=tag, packet=_packet(text, sender))


# ---- the disk ---------------------------------------------------------------------------------------

def disk_decide(free: float, st: dict, now: float) -> str | None:
    """"low", "danger", "clear" or None. Pure, apart from reading st."""
    last, last_gb = float(st.get("disk_told") or 0), st.get("disk_told_gb")
    if free < DANGER_GB and not st.get("disk_danger"):
        return "danger"
    if free < LOW_GB:
        dropped = isinstance(last_gb, (int, float)) and free <= last_gb - STEP_GB
        return "low" if (not last or now - last >= LOW_AGAIN_S or dropped) else None
    if st.get("disk_told") and free >= CLEAR_GB:
        return "clear"
    return None


def check_disk(now: float, st: dict, free: float | None = None) -> str | None:
    free = system_check._free_gb() if free is None else free
    if free is None:
        return None
    what = disk_decide(free, st, now)
    if what in ("low", "danger"):
        text = (f"The Mac is almost out of space, {free:.0f} gigabytes left. Below about {DANGER_GB:.0f}, the "
                "assistant's records and notes stop saving. Emptying the Trash and clearing old downloads is the "
                "quickest help." if what == "danger" else
                f"The Mac is down to {free:.0f} gigabytes of free space. Below about {DANGER_GB:.0f}, the "
                "assistant's records and notes stop saving, so it's worth clearing some room soon.")
        if alerts.in_hand(alerts.owner("The Mac is low on space", text, tag=DISK_TAG, kind=household.TROUBLE,
                                       packet=_packet(text, "disk check"))):
            st.update(disk_told=now, disk_told_gb=round(free, 1), disk_danger=st.get("disk_danger") or
                      what == "danger")
    elif what == "clear":
        _quiet("The Mac has room again", f"The Mac has {free:.0f} gigabytes free again.", DISK_TAG, "disk check")
        for k in ("disk_told", "disk_told_gb", "disk_danger"):
            st.pop(k, None)
    return what


# ---- the watch for dead lines -------------------------------------------------------------------------

def check_watchdog(now: float, st: dict) -> str | None:
    """Only once the watch has run here at least once (setup installs it)."""
    state = heartbeat.state(heartbeat.WATCHDOG, now)
    if state == heartbeat.STOPPED and not st.get("watch_told"):
        text = ("The watch that restarts the assistant if it stops isn't running, so a stop wouldn't be noticed or "
                "fixed by itself. Running the self-check at the Mac shows more.")
        if alerts.in_hand(alerts.owner("The watch for dead lines stopped", text, tag=WATCH_TAG, kind=household.TROUBLE,
                              packet=_packet(text, "upkeep checks"))):
            st["watch_told"] = now
        return "stopped"
    if state == heartbeat.OK and st.get("watch_told"):
        _quiet("The watch for dead lines is back", "The watch that restarts the assistant is running again.",
               WATCH_TAG, "upkeep checks")
        st.pop("watch_told", None)
        return "back"
    return None


# ---- the family map ------------------------------------------------------------------------------------------

def check_map(now: float, st: dict) -> str | None:
    """Whether the owner's answers about it can be read. It says nothing of who's on it."""
    if location_sharing.house().problem:
        if not st.get("map_told"):
            text = location_sharing.UNREADABLE
            if alerts.in_hand(alerts.owner("The family map is off", text, tag=MAP_TAG, kind=household.TROUBLE,
                                           packet=_packet(text, "upkeep checks"))):
                st["map_told"] = now
        return "damaged"
    if st.pop("map_told", None):
        _quiet("The family map can be read again", "The answers about the family map can be read again.", MAP_TAG, "upkeep checks")
        return "back"
    return None


# ---- the backups -----------------------------------------------------------------------------------------

def check_backups(now: float, st: dict) -> dict:
    """{kind: "told" or "back"} for those with something to tell. Said once a
    week, or at once when it's urgent and isn't what they were told."""
    told, did, going = dict(st.get("backup_told") or {}), {}, backups.on()
    for kind in (backups.DRIVE, backups.GITHUB):
        tag, why = f"backup-{kind}", backups.trouble(kind, now) if kind in going else ""
        at, said = told.get(kind) or (0, "")
        if why and (now - at >= BACKUP_AGAIN_S or why != said and backups.known(kind).get("urgent")):
            text = f"{why[0].upper()}{why[1:]}. Running the self-check at the Mac shows more."
            if alerts.in_hand(alerts.owner("A backup needs you", text, tag=tag, kind=household.TROUBLE,
                                           packet=_packet(text, "backups"))):
                told[kind], did[kind] = (now, why), "told"
        elif not why and told.pop(kind, None) and kind in going:
            _quiet("Backups are working again", f"The {backups.called(kind)} is working again.", tag, "backups")
            did[kind] = "back"
    st["backup_told"] = told
    return did


# ---- one pass ----------------------------------------------------------------------------------------

def tick(now: float | None = None) -> dict:
    now = time.time() if now is None else now
    heartbeat.beat("upkeep", now)
    st, did = _state(), {}
    steps = [("walls", lambda: line_walls_check.look(now)),
             ("family map", lambda: location.tidy(now)),
             ("services", lambda: vendor_status.run(now)),
             ("watchdog", lambda: check_watchdog(now, st)),
             ("restart", lambda: closing_check.look(now))]
    if now - float(st.get("signin_at") or 0) >= SIGNIN_EVERY_S - 30:
        st["signin_at"] = now
        steps.append(("signin", lambda: signin_expiry.run(now)))
    if now - float(st.get("disk_at") or 0) >= DISK_EVERY_S - 30:
        st["disk_at"] = now
        steps.append(("disk", lambda: check_disk(now, st)))
    if now - float(st.get("backups_at") or 0) >= BACKUPS_EVERY_S - 30:
        st["backups_at"] = now
        steps.append(("backups", lambda: check_backups(now, st)))
    if now - float(st.get("tailscale_at") or 0) >= TAILSCALE_EVERY_S - 30:
        st["tailscale_at"] = now
        steps.append(("tailscale", lambda: tailscale_watch.look(now)))
    # last, since a mail server that doesn't answer can take a while
    steps += [("map's answers", lambda: check_map(now, st)), ("map alerts", lambda: location_alerts.look(now)),
              ("phone app", lambda: phone_feed.look(now)), ("alerts waiting", lambda: alert_outbox.flush(now))]
    for name, step in steps:
        try:
            did[name] = step()
        except Exception as e:
            log(f"[upkeep] the {name} check went wrong this time ({type(e).__name__})")
    try:
        _save(st)
    except (OSError, ValueError) as e:
        log(f"[upkeep] couldn't keep what it saw ({type(e).__name__})")
    return did


class Runner:
    """The upkeep checks, once a minute, for as long as the program runs (main starts it)."""

    def __init__(self, every_s: float = TICK_S):
        self.every_s = every_s
        self._stop = asyncio.Event()

    def stop(self) -> None:
        self._stop.set()

    async def run(self) -> None:
        beating = asyncio.ensure_future(heartbeat.keep_beating("upkeep"))   # a slow pass isn't a stopped one
        try:
            await self._loop()
        finally:
            beating.cancel()
            with contextlib.suppress(BaseException):
                await beating

    async def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                await asyncio.to_thread(tick)
            except Exception as e:
                log(f"[upkeep] the checks went wrong this time ({type(e).__name__})")
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._stop.wait(), self.every_s)
