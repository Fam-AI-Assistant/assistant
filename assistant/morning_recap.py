# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The morning recap: once a day, a short word to the owner about the night, with the briefing beside it.

At the settings' time ("morning" "at", after quiet hours if they run later)
the owner gets one message instead of a scatter of them:
  * a few short sentences: the weather at home, what the background jobs did
    overnight and whether one needs them, what's waiting unread, today's
    reminders, and that the briefing is ready
  * every item in full, as the briefing's last part ("Overnight")

Where it goes: the Messages of each of the owner's lines with the briefing
switched on (told at that line's next turn). A phone that can be pushed to
hears that it's there, and not what's in it (apns.py); otherwise it's emailed,
if the settings' "email" is on and email works. The Mac's
shared screen gets it only when the owner opened the briefing there, and then
only about the Mac's own jobs, messages and reminders (the self-check's
findings only if that's open there too); never what the owner's own lines did.

Every word is the program's own: job names and counts, never a job's report,
and no model. It reads only the owner's own lines' jobs and Messages, the
Mac's alert panel's count of security alerts still waiting for the owner, and
the reminders.

If the Mac was asleep at the time, it goes when it wakes, up to LATE_S
after; past that it skips the day and says so in the log. Off until setup
turns it on.

    python -m assistant.morning_recap preview    # what it would say, saving and sending nothing
    python -m assistant.morning_recap send       # now, whatever the time
"""
from __future__ import annotations

import asyncio
import contextlib
import re
import sys
import time
from datetime import date, datetime

from assistant import (alerts, apns, canvas, config, dashboards, deferred, heartbeat, household, job_names, json_state,
                       messages, morning_briefing, private_logs, reminders, weather_here)
from assistant.vlog import log

TITLE = "Morning recap"
TAG = "morning-recap"
LATE_S = 4 * 3600
EMAIL_GOOD_S = 6 * 3600                       # an email of it that won't go is tried this long
NIGHT_S = 18 * 3600                           # what counts as overnight when there's no last recap
TICK_S = 60
_AT = re.compile(r"([01]\d|2[0-3]):([0-5]\d)")
ENDED_WORDS = {deferred.DONE: "finished", deferred.BLOCKED: "stopped short", deferred.FAILED: "didn't finish",
               deferred.CANCELLED: "was stopped"}


def _state_path():
    return private_logs.owner_only(private_logs.HOME / "morning") / "state.json"


def _state() -> dict:
    got = json_state.read(_state_path(), {})
    return got if isinstance(got, dict) else {}


def settings(cfg: dict | None = None) -> dict:
    return dict(((cfg if cfg is not None else config.load()).get("morning") or {}))


def time_today(now: float, cfg: dict | None = None) -> float | None:
    """When today's recap is due: the settings' time, or the end of quiet
    hours if that's later the same day. None when the time doesn't make
    sense, or it falls in quiet hours that don't end until tomorrow."""
    m = _AT.fullmatch(str(settings(cfg).get("at") or ""))
    if not m:
        return None
    day = date.fromtimestamp(now)
    at = datetime.combine(day, datetime.min.time()).replace(hour=int(m.group(1)), minute=int(m.group(2)))
    hours = household.load().quiet
    if hours and household.is_quiet(at):
        if hours[1] <= at.time():
            return None                       # quiet until tomorrow: never sent in the middle of them
        at = datetime.combine(day, hours[1])  # it waits for quiet hours to end
    return at.timestamp()


def due(now: float | None = None, cfg: dict | None = None) -> bool:
    now = time.time() if now is None else now
    cfg = cfg if cfg is not None else config.load()
    if not settings(cfg).get("on"):
        return False
    at = time_today(now, cfg)
    if at is None:
        if _state().get("unset") != date.fromtimestamp(now).isoformat():
            json_state.write(_state_path(), {**_state(), "unset": date.fromtimestamp(now).isoformat()})
            log("[morning] no recap today: its time isn't a time of day, or falls in the night's quiet hours")
        return False
    if now < at or _state().get("day") == date.fromtimestamp(now).isoformat():
        return False
    if now - at > LATE_S:
        if _state().get("skipped") != date.fromtimestamp(now).isoformat():
            json_state.write(_state_path(), {**_state(), "skipped": date.fromtimestamp(now).isoformat()})
            log("[morning] today's recap was skipped: the Mac wasn't running at its time")
        return False
    return True


# ---- what happened ----------------------------------------------------------------------------------

def gather(now: float | None = None, lines: list[str] | None = None) -> dict:
    """The night, for the owner: {"ended": [(name, how, needs_you)], "running": n,
    "unread": n, "security": n, "today": [(clock, words)], "runner": problem}.
    `lines` are the ones to read: the owner's own lines with the briefing, or
    the Mac's alone."""
    now = time.time() if now is None else now
    since = float(_state().get("at") or now - NIGHT_S)
    owned = morning_briefing.lines() if lines is None else lines
    ended, running, unread = [], 0, 0
    for line in owned:
        try:
            for j in deferred.jobs(line):
                if j.get("state") in deferred.ENDED and float(j.get("ended_at") or 0) > since:
                    ended.append((job_names.label(j), ENDED_WORDS[j["state"]],
                                  bool(j.get("needs_you")) or j["state"] in (deferred.FAILED, deferred.BLOCKED)))
                elif j.get("state") in (deferred.RUNNING, deferred.WAITING, deferred.PAUSED):
                    running += 1
        except Exception as e:
            log(f"[morning] a line's jobs couldn't be read ({type(e).__name__})")
        with contextlib.suppress(Exception):
            unread += sum(1 for m in messages.all_of(line) if not m.get("read") and m.get("tag") != TAG)
    try:
        security = len(messages.waiting_for_owner())
    except Exception:
        security = 0
    today, seen = [], set()
    midnight = datetime.combine(date.fromtimestamp(now), datetime.min.time()).timestamp()
    for line in owned:
        try:
            rows = reminders.upcoming(line)
        except Exception:
            continue
        for r in rows:
            due_at = float(r.get("due") or 0)
            if midnight <= due_at < midnight + 86400 and r.get("id") not in seen:   # overdue ones aren't today's
                seen.add(r.get("id"))
                today.append((due_at, datetime.fromtimestamp(due_at).strftime("%-I:%M %p"), str(r.get("text") or "")))
    today = [(clock, words) for _at, clock, words in sorted(today)]
    try:
        from assistant import system_check
        upkeep = [] if household.MAC in owned and not household.may(household.MAC, "upkeep") \
            else system_check.recap_problems(now)
    except Exception as e:
        upkeep = []
        log(f"[morning] the upkeep checks couldn't be read ({type(e).__name__})")
    return {"ended": ended, "running": running, "unread": unread, "security": security, "today": today,
            "runner": reminders.runner_problem(now), "upkeep": upkeep}


_NUMS = ("no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")


def _n(n: int, one: str, many: str) -> str:
    return f"{_NUMS[n] if n < len(_NUMS) else n} {one if n == 1 else many}"


def overview(got: dict, weather: str = "", briefing: str = "") -> str:
    """What's said: a few short sentences of counts, never item by item."""
    bits = [f"Good morning. {weather}".strip() if weather else "Good morning."]
    ended = got["ended"]
    if ended:
        need = [name for name, _how, needs in ended if needs]
        said = f"Overnight, {_n(len(ended), 'background job', 'background jobs')} ended"
        fine = ", and it went fine." if len(ended) == 1 else ", all of them fine."
        bits.append(said + (f", and {_n(len(need), 'needs', 'need')} you." if need else fine))
    else:
        bits.append("Nothing ran overnight.")
    if got["security"]:
        bits.append(f"{_n(got['security'], 'security alert is', 'security alerts are')} waiting for you at the Mac.")
    if got["unread"]:
        bits.append(f"{_n(got['unread'], 'message is', 'messages are')} waiting unread.")
    if got["today"]:
        bits.append(f"{_n(len(got['today']), 'reminder', 'reminders')} today, the first at {got['today'][0][0]}.")
    if got["runner"]:
        bits.append("Reminders aren't going out right now: " + got["runner"] + ".")
    upkeep = [p for p in got.get("upkeep") or [] if p != "the reminder runner has stopped" or not got["runner"]]
    if upkeep:
        bits.append("Worth a look: " + "; ".join(upkeep[:3]) + (f", and {len(upkeep) - 3} more" if len(upkeep) > 3
                                                               else "") + ".")
    if briefing:
        bits.append(briefing)
    return " ".join(b[:1].upper() + b[1:] for b in bits)


def details(got: dict) -> list[dict]:
    """Every item, for the briefing's Overnight part."""
    out = []
    if got["ended"]:
        out += [{"type": "heading", "text": "Background jobs that ended"},
                {"type": "bullets", "items": [f"{name} {how}" + (", and needs you" if needs else "")
                                              for name, how, needs in got["ended"][:30]]}]
    if got["running"]:
        out.append({"type": "paragraph", "text": f"Still going or waiting: {got['running']}."})
    if got["today"]:
        out += [{"type": "heading", "text": "Today's reminders"},
                {"type": "bullets", "items": [f"{at}: {words}" for at, words in got["today"][:20]]}]
    if got.get("upkeep"):
        out += [{"type": "heading", "text": "Worth a look"},
                {"type": "bullets", "items": [p[:1].upper() + p[1:] + "." for p in got["upkeep"][:10]]}]
    if got["security"] or got["unread"]:
        out.append({"type": "paragraph", "text": f"Waiting for you: {got['security']} security alerts at the Mac, "
                                                 f"{got['unread']} unread messages."})
    return out or [{"type": "paragraph", "text": "A quiet night."}]


# ---- sending it -------------------------------------------------------------------------------------

def _weather_line(now: float) -> str:
    got = weather_here.saved(now)
    if not got or got["stale"]:
        return ""
    n = got["data"].get("now") or {}
    deg = weather_here._deg(n.get("temp"), weather_here.celsius())
    return f"It's {deg} degrees at home" + (f" and {n['sky'].lower()}" if n.get("sky") else "") + "." \
        if deg is not None else ""


def compose(now: float | None = None, fetch: bool = True, lines: list[str] | None = None) -> dict:
    """{"said", "details", "got"}: everything but the sending. `lines` as gather."""
    now = time.time() if now is None else now
    if fetch:
        with contextlib.suppress(Exception):
            dashboards.refresh_all(now)
    got = gather(now, lines)
    return {"got": got, "details": details(got), "said": overview(got, _weather_line(now))}


def send(now: float | None = None) -> dict:
    """Builds the briefings and sends the recap. What happened, for the log."""
    now = time.time() if now is None else now
    everyone = morning_briefing.lines()
    own = [line for line in everyone if line != household.MAC]
    out = compose(now, lines=own)
    mac = compose(now, fetch=False, lines=[household.MAC]) if household.MAC in everyone else None
    made, made_mac = [], None
    for line in everyone:
        try:
            rec = morning_briefing.make(line, now, details=(mac if line == household.MAC else out)["details"])
            if line == household.MAC:
                made_mac = rec
            else:
                made.append(rec)
        except (canvas.Refused, ValueError, OSError) as e:
            log(f"[morning] a briefing wasn't made ({type(e).__name__})")
    json_state.write(_state_path(), {"day": date.fromtimestamp(now).isoformat(), "at": now})  # first: never twice
    said = out["said"] + (" " + morning_briefing.summary(made[0], now) if made else "")
    ids = {line: messages.record(line, TITLE, said, tag=TAG) for line in own}
    saved = [line for line, mid in ids.items() if mid]
    phones = [line for line in alerts.owners_phone_lines() if line in ids]      # a lock screen isn't for what's in it
    pushed = bool(phones) and all([bool(ids[line]) and apns.message(line, ids[line], TITLE, "It's in the app.") for line in phones])
    if mac is not None:
        said_mac = mac["said"] + (" " + morning_briefing.summary(made_mac, now) if made_mac else "")
        said = said if own else said_mac      # the owner's email: the Mac's night when it's their only briefing
        if messages.record(household.MAC, TITLE, said_mac, tag=TAG):
            saved.append(household.MAC)
            made += [made_mac] if made_mac else []
    emailed = None
    try:
        if settings().get("email") and not pushed and alerts.email_ready():
            emailed = alerts.email_owner(f"{household.assistant_name()}: {TITLE}", said, good_for_s=EMAIL_GOOD_S)
    except Exception as e:
        emailed = False
        log(f"[morning] the recap's email didn't go ({type(e).__name__})")
    if not saved and not emailed:
        log("[morning] the recap reached nobody: no line of the owner's has the briefing, and email isn't set up")
    return {"briefings": len(made), "lines": len(saved), "push": pushed, "email": emailed}


class Runner:
    """Checks once a minute whether today's recap is due (main starts it)."""

    def __init__(self, every_s: float = TICK_S):
        self.every_s = every_s
        self._stop = asyncio.Event()

    def stop(self) -> None:
        self._stop.set()

    async def run(self) -> None:
        beating = asyncio.ensure_future(heartbeat.keep_beating("recap"))   # a slow pass isn't a stopped one
        try:
            await self._loop()
        finally:
            beating.cancel()
            with contextlib.suppress(BaseException):
                await beating

    async def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                if await asyncio.to_thread(due):
                    await asyncio.to_thread(send)
            except Exception as e:
                log(f"[morning] the recap went wrong this time ({type(e).__name__})")
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._stop.wait(), self.every_s)


def main(argv: list[str]) -> int:
    if argv == ["preview"]:
        out = compose(fetch=False)
        print(out["said"])
        return 0
    if argv == ["send"]:
        print(send())
        return 0
    print(__doc__.split("\n\n")[-1])
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
