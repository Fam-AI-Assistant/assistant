# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the assistant wants a phone to do with its screen, on its way there.

A phone can't be reached from here: it asks, and holds the request open. So a
command waits here for the phone to fetch it, and the phone says what came of
it. Three things keep that straight:

  - A command is for one phone, the one in the person's hand, and for that
    person: if the phone's line goes to someone else first, it's gone.
  - One that acts (a press, a word typed into a box) is handed over once and
    never again. If the answer to it is lost, nobody knows whether it
    happened, and the assistant says that. Doing it twice is the one thing
    that mustn't happen.
  - One that only shows something is handed over again until the phone says it
    has it, and the phone does each id once. It waits ten minutes for the app
    to be opened, and a newer one of its kind takes its place.

It's all in memory. A restart forgets what was on its way, which is right: a
person who asked before it wouldn't expect a page to jump up after.
"""
from __future__ import annotations

import concurrent.futures
import dataclasses
import secrets
import threading
import time

SHOW_S, ACT_S = 600, 20
GIVEN_S = 120                                 # one that acts, once the phone has it: longer than anybody waits for its word
AGAIN_S = 10                                  # one that shows is handed over again after this long with no word
MOST = 5                                      # waiting for one phone
HOLD_S = 25                                   # Tailscale's serve carried one of 28 seconds (its proof, 2026-12-22)
OPEN_S = 45                                   # the app counts as open this long after it last asked


def whose(phone) -> str:
    return f"{phone.line}.{phone.person}.{phone.tier}"


@dataclasses.dataclass(eq=False)
class Command:
    phone: str                                # the phone's id
    whose: str
    do: str
    what: dict
    until: float
    once: bool
    id: str = dataclasses.field(default_factory=lambda: secrets.token_hex(8))
    given_at: float | None = None             # when it was last handed over
    answer: concurrent.futures.Future = dataclasses.field(default_factory=concurrent.futures.Future)

    def over(self, how: dict | None) -> None:
        """What came of it: the phone's own word, or None if it never had it."""
        if not self.answer.done():
            self.answer.set_result(how)


class Queue:
    def __init__(self, now=time.monotonic):
        self.now = now
        self._changed = threading.Condition()
        self._waiting: dict[str, list[Command]] = {}
        self._newest: dict[str, int] = {}     # one waiting request for each phone: the newest
        self._asked: dict[str, float] = {}    # when each phone last asked
        self._showing: dict[str, dict] = {}

    @staticmethod
    def _late(c: Command, now: float) -> bool:
        """Its time has passed. One that acts and has been handed over is with the
        phone, and whoever sent it is still waiting: they take it back themselves."""
        return now >= (c.until if c.given_at is None or not c.once else c.given_at + GIVEN_S)

    # ---- the assistant's side -----------------------------------------------------------------------

    def _drop(self, which, phone: str) -> None:
        keep = []
        for c in self._waiting.get(phone, []):
            if which(c):
                c.over(None if c.given_at is None else {"ok": False, "why": "no_answer"})
            else:
                keep.append(c)
        self._waiting[phone] = keep

    def put(self, phone, do: str, what: dict | None = None, *, once: bool = False,
            stopped: threading.Event | None = None) -> Command:
        """In line for the phone, unless whoever wanted it has `stopped` by now."""
        now = self.now()
        command = Command(phone.id, whose(phone), do, dict(what or {}), now + (ACT_S if once else SHOW_S), once)
        with self._changed:
            if stopped and stopped.is_set():
                command.over(None)
                return command
            if do == "close":                 # what's put away mustn't open again from an older "show"
                self._withdraw(phone.id, command.what.get("what"))
            self._drop(lambda c: self._late(c, now) or not once and not c.once and c.do == do, phone.id)
            here = self._waiting[phone.id]
            for old in here[:max(0, len(here) - MOST + 1)]:
                self._drop(lambda c, old=old: c is old, phone.id)
            self._waiting[phone.id].append(command)
            self._changed.notify_all()
        return command

    def _withdraw(self, phone: str, what: str | None) -> bool:
        those = [c for c in self._waiting.get(phone, []) if c.do == "show" and (what is None or c.what.get("what") == what)]
        self._drop(lambda c: c in those, phone)
        return any(c.given_at is not None for c in those)

    def withdraw(self, phone: str, what: str) -> bool:
        """Nothing still on its way opens this any more. Whether the phone may
        already have been told to."""
        with self._changed:
            return self._withdraw(phone, what)

    def take_back(self, command: Command) -> None:
        """Nobody is waiting for this one any more."""
        with self._changed:
            self._drop(lambda c: c is command, command.phone)

    def is_open(self, phone: str) -> bool:
        with self._changed:
            return phone in self._asked and self.now() - self._asked[phone] < OPEN_S

    def showing(self, phone: str) -> dict:
        """What the phone last said it has on, if its app is still open."""
        return dict(self._showing.get(phone) or {}) if self.is_open(phone) else {}

    # ---- the phone's side ----------------------------------------------------------------------------

    def _for(self, phone) -> list[Command]:
        now, theirs = self.now(), whose(phone)
        self._drop(lambda c: self._late(c, now) or c.whose != theirs, phone.id)
        return [c for c in self._waiting[phone.id]
                if c.given_at is None or not c.once and now - c.given_at >= AGAIN_S]

    def hand_over(self, phone, wait_s: float = 0, still=None) -> list[dict]:
        """What this phone is to do now, waiting up to `wait_s` for something.
        A newer request from the same phone ends an older one, and so does
        `still` saying it's no longer theirs."""
        with self._changed:
            self._newest[phone.id] = n = self._newest.get(phone.id, 0) + 1
            self._changed.notify_all()
            self._asked[phone.id] = self.now()
            end = time.monotonic() + wait_s
            while True:
                if self._newest[phone.id] != n or still and not still():
                    return []
                got, left = self._for(phone), end - time.monotonic()
                if got or left <= 0:
                    break
                self._changed.wait(min(left, 1.0))
            now = self._asked[phone.id] = self.now()
            for c in got:
                c.given_at = now
            return [{**c.what, "id": c.id, "do": c.do} for c in got]

    def answered(self, phone, command_id: str, how: dict) -> bool:
        """What came of one. Only the first word on it counts, and only from
        the phone it was handed to."""
        with self._changed:
            self._asked[phone.id] = self.now()
            for c in self._waiting.get(phone.id, []):
                if c.id == command_id and c.given_at is not None and c.whose == whose(phone):
                    c.over(how)
                    self._drop(lambda x, c=c: x is c, phone.id)
                    return True
        return False

    def shows(self, phone, what: dict) -> None:
        with self._changed:
            self._asked[phone.id] = self.now()
            self._showing[phone.id] = dict(what)
