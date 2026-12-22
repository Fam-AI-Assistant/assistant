# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Sums up a long conversation before it gets slow.

Replies take longer as a conversation grows: it's the size that does it, not
the number of turns. So once a line's conversation has grown past the
setting ("compaction": {"at": 120000} tokens, measured from what its last
model call really carried) and the line is properly quiet, it's compacted
with Claude Code's own /compact.

  properly quiet   no turn running or waiting, no question waiting on the
                   person's answer, nothing left over from the last turn,
                   nobody looking at the line's screen, and a few minutes
                   with nothing said
  never a wait     anyone wanting the line stops it at once, and so does
                   taking too long; either way the conversation goes on as
                   it was (Brain.compact)
  nothing lost     the summary may leave things out, so the next turn also
                   gets what was said in the last couple of hours
                   (transcript.catch_up)

It touches only that line's own conversation, record and timeline.
"""
from __future__ import annotations

import asyncio
import time

from assistant import config, flight_recorder, usage_gate

IDLE_S = 180
TIMEOUT_S = 150


def settings() -> dict:
    return dict(config.load()["compaction"])


def due(size: int | None, now_settings: dict | None = None) -> bool:
    s = now_settings or settings()
    return bool(s["on"]) and isinstance(size, int) and size >= s["at"]


def why_not_now(*, busy: bool, waiting_answer: bool, unfinished: bool, on_screen: bool, quiet_s: float) -> str:
    """"" when the line is properly quiet; otherwise the first reason it isn't."""
    if busy:
        return "a turn is running or waiting"
    if waiting_answer:
        return "a question is waiting on their answer"
    if unfinished:
        return "the last turn didn't finish cleanly"
    if on_screen:
        return "someone is looking at the line's screen"
    if quiet_s < IDLE_S:
        return "not quiet for long enough"
    return ""


async def run(brain, stop=None, **state) -> str:
    """Compacts `brain`'s conversation if it's due and the line is quiet
    (`state` is why_not_now's). The outcome, or "" if it didn't try. After
    "done", brain.catch_up is True: Brain.ask then hands the next turn what
    was said lately. A compaction is a model call nobody asked for, so it waits
    while the usage gate is holding anything."""
    if not due(brain.size) or why_not_now(**state):
        return ""
    standing = await asyncio.to_thread(usage_gate.assess, None, None, False)
    if standing["level"] not in (usage_gate.OK, usage_gate.OFF, usage_gate.UNKNOWN):
        return ""
    return await at_once(brain, stop)


async def at_once(brain, stop=None) -> str:
    """Compacts it, due or not: `run` once it's due, or because somebody asked
    (console.py). The outcome, as Brain.compact."""
    started = time.monotonic()
    outcome = await brain.compact(TIMEOUT_S, stop)
    flight_recorder.record(brain.line, "compacted" if outcome == "done" else f"compacting {outcome}",
                           f"{time.monotonic() - started:.0f} seconds", alert=outcome == "error")
    if outcome == "done":
        brain.catch_up = True
    return outcome
