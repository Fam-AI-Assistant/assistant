# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Hands-free: what's said to a phone without touching it, and what may come of
it while that phone is locked.

A phone says how each thing it sends was heard, in the part of the request
it signs (phone_turns.py, /talk):

  from=wake        after "Hey" and the assistant's name
  from=follow      just after an answer, its name left out
  locked=0 or 1    whether the phone was locked. Left out, it counts as locked
  ago=             seconds since they began to say it
  ears=1           the phone knows its headphones are in somebody's ears

Before a word of it is made out, the Mac decides which way it goes:

  FULL             the line's own conversation, everything on the phone's menu
  LOCKED           a plain question for something with no tools, no notes and
                   no memory of anybody (locked_brain.py)
  UNLOCK           nothing: it's asked to be said again, or sent, unlocked

An unlocked phone is always FULL. A locked one is while a conversation is
open. Switching hands-free on opens one, and so does each thing said to the
phone while it's unlocked: unlocking it is what showed whose it is. It stays
open through the phone locking, and until so many quiet minutes have passed.
Every answer starts those again, a follow-up's too, but not something that
turned out not to be meant for the assistant.

How many minutes, what a locked phone may do outside a conversation, whether
it answers aloud, and whether headphones in the ears count as unlocked are
the owner's to say (settings.json's "hands_free", asked by setup's phone
step). They're read fresh each time, and what a locked phone may do is about
the owner's own: outside an open conversation, anybody else's locked phone never
does more than answer a plain question, headphones or not, and a child's does
nothing until it's unlocked (`settings`).

All of this is in the program's memory and nowhere else. No file can be
edited to open a conversation, and after a restart there's none until the
phone is next used unlocked. What was said to a locked phone is held for two
minutes, so it can be sent once it's unlocked, and is written down nowhere.
"""
from __future__ import annotations

import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field

from assistant import config, devices, household, wake_name

ITEM = "hands_free"                           # on the phone's menu (household.PHONE_ITEMS)
FULL, LOCKED, UNLOCK = "full", "locked", "unlock"
WAKE, FOLLOW = "wake", "follow"
NO_MORE, QUESTIONS, EVERYTHING = "nothing", "questions", "everything"      # what a locked phone may do outside a conversation
START_OLD_S = 120                             # a switching-on heard of later than this opens nothing
AGO_MOST_S = 150                              # what's said is never taken for older than this
HELD_S = 120
STARTS_KEPT = 200                             # switchings-on remembered, so none counts twice
ASIDE = "[[ASIDE]]"                           # what the conversation answers when it wasn't being spoken to
AGAIN = "Sorry, say that again?"
OFF, PAUSED = "off", "paused"                 # what the phone is told to do with its listening
SAYS = {OFF: "Okay, I've stopped listening.", PAUSED: "Okay, I'll wait until you tell me to listen again."}
FOLLOWS = (
    f"[From the program: this was heard just after your last answer, without anybody saying your name, so it may not be meant "
    f"for you. If it's plainly somebody talking to someone else, a television or half a sentence of nothing, answer with only "
    f"{ASIDE} and use no tool. If it could be "
    f"for you, just answer it, but if it might be meant for someone else and you'd be doing something, ask first. "
    f"Somebody who may be hurt, scared or in danger is never talking to someone else: answer them. "
    f"If it's a request to clear the conversation, tell them that one needs your name said first.]\n\n")
_CUE = re.compile(r"(?:(?:okay|ok|please|now|hey) )*(?P<what>stop|pause) listening(?: (?:please|now|for now|to me))*")
_SECONDS = re.compile(r"\d{1,6}(?:\.\d{1,3})?")


@dataclass(frozen=True)
class How:
    """How the phone says this was heard."""
    source: str
    locked: bool = True
    ago: float = 0.0
    ears: bool = False


def how(q: dict) -> How | None:
    """From a request's own words, or None when it's the talk button's. ValueError when it makes no sense."""
    source, locked, ago, ears = q.get("from"), q.get("locked", "1"), q.get("ago", "0"), q.get("ears", "0")
    if source is None:
        if {"locked", "ago", "ears"} & set(q):
            raise ValueError("nothing says how it was heard")
        return None
    if source not in (WAKE, FOLLOW) or locked not in ("0", "1") or ears not in ("0", "1") or not _SECONDS.fullmatch(ago):
        raise ValueError("that's no way of hearing something")
    return How(source, locked == "1", float(ago), ears == "1")


def settings(line: str | None = None) -> dict:
    """The owner's answers, as they hold on this line; as they were given without
    one. While any of them can't be read, a locked phone may
    do nothing: what we'd suggest could be more than they allowed."""
    now = config.load()
    if any(ITEM in p or config.ALL_DEFAULTS in p for p in now["problems"]):
        return {"minutes": 0, "follow_up_s": 0, "locked": NO_MORE, "aloud": False, "ears": False}
    theirs, tier = dict(now["hands_free"]), household.tier(line)
    if line is not None and tier != household.OWNER:
        theirs["ears"] = False
        if tier == household.KID or theirs["locked"] == EVERYTHING:
            theirs["locked"] = NO_MORE if tier == household.KID else QUESTIONS
    return theirs


def counts_as_locked(heard: How | None, line: str | None) -> bool:
    """Whether this was said to a locked phone, for what differs there: a conversation being open doesn't change
    that. In the owner's own ears it isn't, if they said headphones count as unlocked."""
    return heard is not None and heard.locked and not (heard.ears and settings(line)["ears"])


def without_mark(text: str) -> str:
    """An answer to something that was plainly meant for it, should the mark be in it all the same."""
    return text if ASIDE not in text else text.replace(ASIDE, "").strip() or AGAIN


# ---- their words -------------------------------------------------------------------------------------

def after_the_name(heard: str, name: str) -> str:
    """What was said after "Hey" and the name, or all of it when it doesn't begin with them."""
    said, wanted = heard.split(), wake_name.words(name)
    one = "".join(wanted)
    if not one:
        return heard
    for hey in (1, 0):
        if hey and (not said or "".join(wake_name.words(said[0])) not in wake_name.HEYS):
            continue
        for n in range(1, len(wanted) + 2):
            took = "".join(wake_name.words(" ".join(said[hey:hey + n])))
            if hey and took and wake_name.same(took, one) or not hey and took in (one, wake_name.HEY + one):
                return " ".join(said[hey + n:])
    return heard


def cue(text: str, closing: bool = False) -> tuple[str, str]:
    """(what's left to answer, OFF, PAUSED or ""). "Stop listening" and "pause
    listening" count as the whole message, or (`closing`) its last sentence."""
    whole = " ".join(text.split())
    begins, last = "", whole
    if closing and (parts := re.split(r"(?<=[.!?])\s+", whole))[1:]:
        begins, last = " ".join(parts[:-1]), parts[-1]
    m = _CUE.fullmatch(" ".join(re.sub(r"[^a-z ]+", " ", last.lower()).split()))
    return (begins, OFF if m["what"] == "stop" else PAUSED) if m else (whole, "")


# ---- the conversations that are open --------------------------------------------------------------------

@dataclass
class _Talk:
    whose: tuple[str, str, str]
    last: float = float("-inf")               # when its quiet minutes began
    going: set[str] = field(default_factory=set)      # messages being answered in it


class Talks:
    """Each phone's hands-free conversation and the words held for it. Any thread."""

    def __init__(self, now=time.time):
        self._now, self._lock = now, threading.Lock()
        self._open: dict[str, _Talk] = {}
        self._starts: OrderedDict[tuple[str, str], None] = OrderedDict()
        self._ended: dict[str, float] = {}
        self._held: dict[str, tuple[tuple, float, str]] = {}

    @staticmethod
    def _whose(phone: devices.Phone) -> tuple[str, str, str]:
        return phone.line, phone.person, phone.tier

    def _is_open(self, phone: devices.Phone, at: float) -> _Talk | None:
        """The conversation that was open then, if one was."""
        talk, minutes = self._open.get(phone.id), settings(phone.line)["minutes"]
        if talk is None or not minutes:
            return None
        quiet = at - talk.last
        # A clock that was put back says nothing about how long it's been, so it's over then too.
        if talk.whose != self._whose(phone) or not talk.going and not (
                self._now() >= talk.last and quiet < minutes * 60):
            return None
        return talk

    def start(self, phone: devices.Phone, start: str, ago: float) -> bool:
        """Hands-free was switched on, on an unlocked phone, that long ago. Each
        one counts once: sent again it neither fails nor adds any time."""
        with self._lock:
            now = self._now()
            if (phone.id, start) in self._starts:
                return self._is_open(phone, now) is not None
            # One that was held up on its way doesn't undo a switching-off that came after it.
            if ago > START_OLD_S or now - ago <= self._ended.get(phone.id, float("-inf")) <= now:
                return False
            self._starts[phone.id, start] = None
            while len(self._starts) > STARTS_KEPT:
                self._starts.popitem(last=False)
            talk = self._open.get(phone.id)
            if talk is None or talk.whose != self._whose(phone):
                talk = self._open[phone.id] = _Talk(self._whose(phone))
            talk.last = now - ago if talk.last > now else max(talk.last, now - ago)
            return True

    def end(self, phone: devices.Phone) -> None:
        with self._lock:
            self._ended[phone.id] = self._now()
            self._open.pop(phone.id, None)
            self._held.pop(phone.id, None)

    def left(self, phone: devices.Phone) -> int:
        """Seconds until a locked phone needs unlocking, if nothing more is said. 0 when it already does."""
        with self._lock:
            now = self._now()
            talk = self._is_open(phone, now)
            if talk is None:
                return 0
            return round(settings(phone.line)["minutes"] * 60 - (0 if talk.going else now - talk.last))

    def side(self, phone: devices.Phone, said: How) -> str:
        """Which way this goes. Changes nothing."""
        theirs = settings(phone.line)
        if not said.locked or theirs["locked"] == EVERYTHING or said.ears and theirs["ears"]:
            return FULL
        with self._lock:
            if self._is_open(phone, self._now() - min(said.ago, AGO_MOST_S)):
                return FULL
        return LOCKED if theirs["locked"] == QUESTIONS else UNLOCK

    def begun(self, phone: devices.Phone, message: str, said: How) -> None:
        """This is being answered in full: its conversation is open until it's over, however long that takes."""
        with self._lock:
            talk = self._is_open(phone, self._now() - min(said.ago, AGO_MOST_S))
            if talk is None:
                if not self._shows_whose(said, phone.line):
                    return                    # a locked phone that may do everything still opens no conversation
                talk = self._open[phone.id] = _Talk(self._whose(phone))
            talk.going.add(message)

    def over(self, phone: devices.Phone, message: str, answered: bool) -> None:
        """How that ended. Only an answer starts the quiet minutes again, and
        never in a conversation that was ended meanwhile."""
        with self._lock:
            talk = self._open.get(phone.id)
            if talk is None or message not in talk.going:
                return
            talk.going.discard(message)
            if answered:
                talk.last = self._now()

    @staticmethod
    def _shows_whose(said: How, line: str) -> bool:
        return not said.locked or said.ears and settings(line)["ears"]

    # ---- "unlock to finish" --------------------------------------------------------------------------

    def hold(self, phone: devices.Phone, words: str) -> None:
        with self._lock:
            self._let_go()
            if words:
                self._held[phone.id] = (self._whose(phone), self._now(), words)

    def held(self, phone: devices.Phone, forget: bool = False) -> str:
        """What a locked phone couldn't do, for the person to send or drop. Only the newest."""
        with self._lock:
            self._let_go()
            got = self._held.pop(phone.id, None) if forget else self._held.get(phone.id)
            return got[2] if got and got[0] == self._whose(phone) else ""

    def tidy(self) -> None:
        with self._lock:
            self._let_go()

    def _let_go(self) -> None:
        now = self._now()
        for k in [k for k, (_, at, _) in self._held.items() if not 0 <= now - at < HELD_S]:
            del self._held[k]
