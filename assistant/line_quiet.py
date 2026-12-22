# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Is the assistant quiet enough to restart?

Every line lives inside the one program, and so do the background jobs, so a
restart in the middle of something cuts it off. This is the one answer to
"may it restart now?", for the watch for dead lines and for anything else
that wants to restart it (an update, say). It's busy while:

  * a background job is running, on any line (a restart would end it). One
    marked running while the job runner itself has stopped isn't: nothing
    is really running it, and the restart is what sorts it out;
  * anyone said something, or the assistant answered, in the last three
    minutes on any line. An answer counts until it's had time to be said
    aloud, so a long one still playing is never cut off;
  * a phone's message is still being answered, or its answer spoken, however
    long that has been going on (phone_replies.py).

A job that's waiting, held or paused isn't: it's kept on disk and starts
after the restart just the same.

    python -m assistant.line_quiet      prints "quiet" (exit 0) or "busy: why; why" (exit 1)
"""
from __future__ import annotations

import sys
import time

from assistant import deferred, heartbeat, household, job_names, phone_replies, transcript

QUIET_S = 180
CHARS_PER_S = 13.0                            # a little slower than the voice really talks
FIRST_SOUND_S = 5.0
LOOK_BACK = 50


def speaking_s(text: str) -> float:
    """About how long this takes to say, the first sound included."""
    return FIRST_SOUND_S + len(text or "") / CHARS_PER_S


def last_activity(line: str | None) -> float | None:
    """When the last thing said on this line ended, or None."""
    latest = None
    for e in transcript.recent(line, LOOK_BACK):
        try:
            at = float(e["at"])
        except (KeyError, TypeError, ValueError):
            continue
        end = at + (speaking_s(str(e.get("text") or "")) if e.get("from_assistant") else 0)
        latest = end if latest is None else max(latest, end)
    return latest


def _named(jobs: list[dict]) -> str:
    names = [f"{job_names.label(j)} ({str(j.get('id') or '')[:6]})" for j in jobs[:3]]
    return ", ".join(names) + (f" and {len(jobs) - 3} more" if len(jobs) > 3 else "")


def busy_reasons(now: float | None = None, quiet_s: float = QUIET_S) -> list[str]:
    """Why a restart should wait; empty means it's safe. A line whose records
    can't be read counts as busy: better to wait than to guess."""
    now = time.time() if now is None else now
    out, running, talking = [], [], []
    house = household.load()
    runner_alive = heartbeat.state("jobs", now) == heartbeat.OK
    for line, ln in house.lines.items():
        try:
            for who in household.kept_bindings(line) if runner_alive else ():
                running += [j for j in deferred.jobs(line, who) if j.get("state") == deferred.RUNNING]
            end = last_activity(line)
        except Exception as e:
            out.append(f"{ln.device or 'a line'}'s records couldn't be read ({type(e).__name__})")
            continue
        if end is not None and now - end < quiet_s:
            talking.append((ln.device or "a line", max(0, int(now - end))))
    if running:
        out.append(f"{len(running)} background job{'s' if len(running) != 1 else ''} running: {_named(running)}")
    try:
        answering = phone_replies.working(now)
    except OSError as e:
        answering = 0
        out.append(f"the phone's messages couldn't be looked at ({type(e).__name__})")
    if answering:
        out.append(f"{answering} phone message{'s are' if answering != 1 else ' is'} being answered")
    for device, ago in talking:
        out.append(f"{device} was in use {ago} seconds ago (it needs {int(quiet_s)} seconds quiet)")
    return out


def quiet(now: float | None = None) -> bool:
    return not busy_reasons(now)


def main(argv: list[str]) -> int:
    reasons = busy_reasons()
    print("busy: " + "; ".join(reasons) if reasons else "quiet")
    return 1 if reasons else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
