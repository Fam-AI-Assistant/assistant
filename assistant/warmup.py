# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Gets a line ready before anyone asks.

Opening a conversation takes a while, and the first question after a start
used to wait for it. So each line opens its own conversation a little after
it starts (START_DELAY_S), and again when someone opens its screen after it
closed for being idle. Opening sends nothing to a model, so it costs nothing
("warm_up" in the settings, on).

The prompt cache is the second half ("keep_cache_warm", off to start). The
model keeps the conversation it has already read for about an hour; after
that a reply has to read it all again, which is slower and uses more of the
plan. Two small hidden turns keep it:

  prime   when someone opens the line's screen and its last model call was
          nearly an hour ago, one tiny turn fills the cache before they ask.
          One per quiet spell: no second until a real question has used it
  ping    after a question, while the line is quiet, a one-word turn every
          50 minutes, for up to three hours after the last question; never in
          the household's quiet hours, never once the cache has already gone
          (that would be a full read for nothing), and never while the usage
          gate is holding anything (nothing billable runs that nobody asked for)

A hidden turn runs on the line's own conversation, with its own walls; no
tool runs in it, nobody sees or hears it or its answer, and it never goes in
the transcript. If someone wants the line it's given a few seconds to finish
(stopping it costs more than letting it end), then stopped.
"""
from __future__ import annotations

import asyncio
import time

from assistant import config, household, usage_gate
from assistant.vlog import log

START_DELAY_S = 20
APP_OPEN_GAP_S = 60                           # a screen opening warms a closed conversation at most this often
CACHE_S = 60 * 60                             # how long the prompt cache lasts
PRIME_AFTER_S = 55 * 60
PING_EVERY_S = 50 * 60
PING_FOR_S = 3 * 60 * 60
STOP_GRACE_S = 5.0
TURN_TIMEOUT_S = 60
MESSAGE = ("[Not from the person: a message only to keep this conversation ready. Nobody sees or hears it or your "
           "answer. Use no tool, don't mention it later, and reply with just: ok]")


def opens() -> bool:
    return bool(config.load()["warm_up"])


def keeps_warm() -> bool:
    return bool(config.load()["keep_cache_warm"])


def why_not_open(*, open_already: bool, busy: bool) -> str:
    if not opens():
        return "warming up is switched off"
    if open_already:
        return "the conversation is already open"
    if busy:
        return "the line is busy"
    return ""


def ping_due(*, now: float, last_call: float | None, last_ask: float | None) -> str:
    """"" when a ping is due; otherwise why not."""
    if not keeps_warm():
        return "keeping warm is switched off"
    if last_ask is None:
        return "nobody has asked anything yet"
    if now - last_ask > PING_FOR_S:
        return "it's been over three hours since anyone asked"
    if household.is_quiet():
        return "it's the household's quiet hours"
    if last_call is None:
        return "there's no model call to keep warm"
    gap = now - last_call
    if gap < PING_EVERY_S:
        return "the cache is still fresh"
    if gap >= CACHE_S:
        return "the cache has already gone"
    return ""


def prime_due(*, now: float, last_call: float | None, last_prime: float | None, last_ask: float | None) -> str:
    """"" when a screen opening should fill the cache; otherwise why not."""
    if not keeps_warm():
        return "keeping warm is switched off"
    if last_call is not None and now - last_call < PRIME_AFTER_S:
        return "the cache is still warm"
    if last_prime is not None and (last_ask is None or last_ask <= last_prime):
        return "the last one hasn't been used by a question yet"
    return ""


class StopAfterGrace:
    """For a hidden turn: once someone wants the line, a few seconds' grace, then stop."""

    def __init__(self, wanted, grace: float = STOP_GRACE_S, clock=time.monotonic):
        self.wanted, self.grace, self.clock = wanted, grace, clock
        self.since: float | None = None

    def __call__(self) -> bool:
        try:
            want = bool(self.wanted())
        except Exception:
            want = False
        if not want:
            self.since = None
            return False
        if self.since is None:
            self.since = self.clock()
        return self.clock() - self.since >= self.grace


async def keep_warm(brain, kind: str, wanted) -> str:
    """One hidden turn ("prime" or "ping") on `brain`'s conversation, unless
    the usage gate is holding anything. `wanted()` is true once someone wants
    the line. The outcome, or why it didn't run."""
    standing = await asyncio.to_thread(usage_gate.assess, None, None, False)
    if standing["level"] not in (usage_gate.OK, usage_gate.OFF, usage_gate.UNKNOWN):
        return "skipped: the plan is running low"
    outcome = await brain.quiet_turn(MESSAGE, TURN_TIMEOUT_S, StopAfterGrace(wanted))
    log(f"[warmup] {kind} on {brain.line}: {outcome}")
    return outcome
