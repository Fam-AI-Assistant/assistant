# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setup's machinery: its questions as data, and one setup at a time.

A step is a small generator (setup_steps.py): it gives a Question, waits for
the answer, and goes on from there. A Question is plain data, so whatever is
asking draws it its own way: a Terminal window (setup.py), or the orb's setup
window (setup_window.py). The answer is checked here, the same for both.

  Question   what's asked, what may be answered, and what no answer means. One
             kind isn't asked but watched (WATCH): a key being tried, say
  Step       one part of setup, and the items in it that can be opened alone
  Session    one time through: every step that's left, or one opened alone

A step opened alone asks only its own questions. If the answers undo another
step that was finished (who's in the household undoes how the Mac is used),
that one is asked right after.

The record is setup.json in the assistant's own folder: {"version", "done",
"when", "answers", "saved"}. Each step is written down as it's finished, so
stopping loses only the step it was on. Whoever has a session open holds
setup.lock, so two windows can't answer at once and undo each other. That goes
for the commands that ask one step by themselves too (mac_use.py, choices.py).
Closing everything at the Mac never waits for it.

Nothing here decides who may answer. Whatever starts a session checks that it's
the owner, at the Mac (setup.py, setup_window.py).
"""
from __future__ import annotations

import fcntl
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Generator

from assistant import json_state, private_logs

VERSION = 1
TEXT, ONE_OF, YES_NO, HIDDEN, WATCH = "text", "one of", "yes or no", "hidden", "watch"
DONE = "done"                                 # what a step gets when a WATCH came to its end (Session.watched)
YES = {"y", "yes", "yeah", "yep", "sure", "ok", "okay"}
NO = {"n", "no", "nope", "not now"}


class Problem(Exception):
    """Setup can't go on, and why, in words for the owner."""


class DoesntFit(Exception):
    """That isn't an answer to this question. What to say about it."""


# ---- a question ---------------------------------------------------------------------------

class Now(str):
    """Something to read that says how things are now, or who's in the
    household. It's for whoever is answering, so the assistant, which anyone in
    the room can ask, is never told it (setup_window.py)."""


@dataclass(frozen=True)
class Pick:
    """One of the answers to choose from. `word` is what's typed or shown,
    `value` what the step gets, and `also` other words for it."""
    value: str
    word: str = ""
    says: str = ""
    also: tuple[str, ...] = ()
    plays: bool = False                       # it can be heard first (Question.play)

    def words(self) -> tuple[str, ...]:
        return (self.word or self.value, *self.also)


@dataclass(frozen=True)
class Question:
    key: str                                  # the same every time it's asked
    ask: str
    kind: str = TEXT
    about: tuple[str, ...] = ()               # what to read first, a paragraph each
    card: tuple[tuple[str, str], ...] = ()    # an item on the menu: what it does, takes and risks
    title: str = ""                           # the card's
    picks: tuple[Pick, ...] = ()
    keep: str | None = None                   # what no answer means; None: it has to be answered
    keep_says: str = ""                       # that, in words ("leaves it closed")
    no: str = ""                              # what to say when the answer doesn't fit
    fits: Callable[[str], str | None] | None = field(default=None, repr=False, compare=False)
    # WATCH: something that's happening, looked at again and again: (what to
    # show now, and whether it's over: then the step gets DONE). The picks are buttons.
    look: Callable[[], tuple[tuple[str, ...], bool]] | None = field(default=None, repr=False, compare=False)
    # Picks that can be heard first: plays that one (its value) until it's done
    # or the second thing it's given says stop. Problem if it can't.
    play: Callable[[str, Callable[[], bool]], None] | None = field(default=None, repr=False, compare=False)
    # It may be said out loud in the orb's window. That only fills it in: a click still answers it.
    say_it: bool = False
    short: bool = False                       # a name, so "call it" in front of it isn't part of it
    picture: tuple[str, ...] = ()             # a square code to scan: a row of 1s (dark) and 0s to a line

    def __post_init__(self):
        if self.kind == ONE_OF and self.keep is not None and self.keep not in [p.value for p in self.picks]:
            raise ValueError(f"{self.key}: what's kept isn't one of the answers")

    def hint(self) -> str:
        if self.no:
            return self.no
        if self.kind == YES_NO:
            return "Type yes or no."
        if self.kind in (ONE_OF, WATCH):
            words = sorted(w for p in self.picks for w in p.words())
            return "Type one of: " + ", ".join(words) + (", or press Return." if self.keep is not None else ".")
        return "That doesn't fit. Try again."

    def read(self, typed: str) -> Any:
        """The answer this makes: True or False for yes or no, a pick's value,
        or the words. Raises DoesntFit."""
        got = str(typed).strip()
        if self.kind in (YES_NO, ONE_OF, WATCH):
            got = " ".join(got.lower().split()).rstrip(".!")
            if not got:
                if self.keep is None:
                    raise DoesntFit(self.hint())
                return self.keep == "yes" if self.kind == YES_NO else self.keep
            if self.kind == YES_NO:
                if got in YES or got in NO:
                    return got in YES
            for p in self.picks:
                if got in (w.lower() for w in p.words()):
                    return p.value
            raise DoesntFit(self.hint())
        if not got and self.kind == HIDDEN and self.keep is not None:
            return ""
        got = got or self.keep or ""
        value = (self.fits(got) if self.fits else got) if got else None
        if not value:
            raise DoesntFit(self.hint())
        return value

    def heard(self, said: str) -> str:
        """What these words, said out loud, would fill in: one of the picks, or
        the words themselves. DoesntFit if it's neither. Plain matching, so
        nothing decides for the owner."""
        said = " ".join(said.split()).strip(" .,!?")
        if self.kind == ONE_OF:
            spoken = f" {' '.join(re.findall(r'[a-z0-9]+', said.lower()))} "
            named = [p for p in self.picks if any(f" {w.lower()} " in spoken for w in p.words())]
            if len(named) == 1:
                return named[0].words()[0]
            raise DoesntFit(f"I heard \u201c{said}\u201d, which isn't one of these. Say one by its name, or click it."
                            if len(said) < 200 else "That isn't one of these. Say one by its name, or click it.")
        said = re.sub(r"(?i)^(?:(?:let's |i'll |please )?call (?:it|you|her|him|them)|(?:its|it's|your|the) name (?:is|should be)"
                      r"|name it|how about|it's)\s+", "", said) if self.short else said
        if not said or self.fits and not self.fits(said):
            raise DoesntFit("I didn't catch that. " + self.hint())
        return said

    def shown(self) -> dict:
        """All of it that's for showing, as plain data. Never what's saved
        behind a hidden one."""
        return {"key": self.key, "ask": self.ask, "kind": self.kind, "about": list(self.about), "title": self.title,
                "card": [list(row) for row in self.card],
                "picks": [{"word": p.words()[0], "says": p.says, "plays": p.plays} for p in self.picks],
                "keep": self._kept(), "keep_says": self.keep_says, "must": self.keep is None,
                "say_it": self.say_it, "picture": list(self.picture)}

    def _kept(self) -> str:
        if self.keep is None or self.kind == HIDDEN:
            return ""
        return next((p.words()[0] for p in self.picks if p.value == self.keep), self.keep)


def yes_no(key: str, ask: str, keep: bool | None = None, **more) -> Question:
    return Question(key, ask, YES_NO, keep=None if keep is None else "yes" if keep else "no", **more)


def plain_words(most: int = 60) -> dict:
    """For a name or the like: printable, not too long, one line."""
    def fits(typed: str) -> str | None:
        got = " ".join(typed.split())
        return got if got.isprintable() and len(got) <= most else None
    return {"fits": fits, "no": f"That needs to be plain words, {most} letters at most."}


def card(what: str, needs: str, recommended: str, risk: str) -> tuple[tuple[str, str], ...]:
    """One item on the menu, the same shape everywhere it's shown."""
    rows = (("What it does", what), ("What it takes", needs), ("We recommend", recommended), ("The risk", risk))
    return tuple((label, text) for label, text in rows if text)


Asking = Generator[Question, Any, bool]       # a step's questions; it ends with whether it's finished


@dataclass(frozen=True)
class Part:
    """One item in a step that can be opened by itself."""
    key: str                                  # what the step knows it by
    name: str                                 # what the owner calls it
    now: Callable[[], str]                    # how it's set, in a few words
    there: Callable[[], bool] = lambda: True  # whether there's such a thing here to open


@dataclass(frozen=True)
class Step:
    name: str
    ask: Callable[["Session", str], Asking]   # given the session, and the part to ask alone, or ""
    now: Callable[[dict], str] | None = None  # how it's set, in a few words, from setup's own answers
    parts: tuple[Part, ...] = ()
    # Whether it takes a click or a typed answer from the owner, never one said out loud. So unless it says not.
    owner_only: bool = True
    alone: bool = True                        # whether it can be opened by itself
    stands: Callable[[dict], bool] | None = None  # whether what was answered before still counts, from setup's answers
    waits: bool = True                        # whether it can be left for later (Session.later)


# ---- the record ------------------------------------------------------------------------------

def path() -> Path:
    return private_logs.HOME / "setup.json"


def progress(steps: tuple[Step, ...]) -> dict:
    """{"done", "when", "answers"}. A record that's gone or damaged is an empty
    one: the steps are asked again, with what they saved as the answer to keep.
    Problem if a newer version of the program wrote it."""
    got = json_state.read(path(), {})
    got = got if isinstance(got, dict) else {}
    version = got.get("version", VERSION)
    if isinstance(version, int) and version > VERSION:
        raise Problem("Setup's record was written by a newer version of the assistant than this one. ./update.sh "
                      "brings this one up to date.")
    done = got["done"] if isinstance(got.get("done"), list) else []
    when, answers = (got[k] if isinstance(got.get(k), dict) else {} for k in ("when", "answers"))
    done = [s.name for s in steps if s.name in done and (not s.stands or s.stands(answers))]
    return {"done": done, "when": {s: str(when[s])[:40] for s in done if s in when}, "answers": answers}


def _take_the_lock():
    private_logs.owner_only(private_logs.HOME)
    lock = open(os.open(private_logs.HOME / "setup.lock", os.O_RDWR | os.O_CREAT, 0o600), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close()
        raise Problem("Setup is open in another window already. Finish it there, or close it, then try again.") from None
    except BaseException:
        lock.close()
        raise
    return lock


class Session:
    """One time through setup. Use it with `with`, call start(), then answer()
    each `question` until there are none.

    `only` opens one step by itself, and `part` one item of it. `again` asks
    every step, done or not. `say` is told what there is to read along the way,
    and `began` each step's name as it starts."""

    def __init__(self, steps: tuple[Step, ...], say: Callable[[str], None], began: Callable[[str], None] = lambda _: None,
                 again: bool = False, only: str = "", part: str = ""):
        self.steps, self.say, self._began, self.only, self._part = steps, say, began, only, part
        names = [s.name for s in steps]
        self._at = names.index(only) if only else 0
        self._lock = _take_the_lock()
        try:
            got = progress(steps)
        except BaseException:
            self._lock.close()
            raise
        self.answers, self.done, self.when = got["answers"], [] if again else got["done"], got["when"]
        self._done_before = tuple(self.done)
        self.finished: list[str] = []         # this time
        self.left: list[str] = []             # asked this time, and left for later
        self.partly: list[str] = []           # left after something in it was saved already
        self.kept = 0                         # how many times something has been saved
        self._kept_then = 0                   # and by the time this step began
        self.step: Step | None = None
        self.question: Question | None = None
        self._asking: Asking | None = None
        self._some = False                    # whether only one item of the step is being asked

    def __enter__(self) -> "Session":
        return self

    def __exit__(self, *_) -> None:
        self.close()

    def close(self) -> None:
        if self._asking:
            self._asking.close()
        self._asking = self.question = None
        self._lock.close()

    # ---- going through it

    def start(self) -> None:
        """On to the first question."""
        self._next()

    def answer(self, typed: str) -> None:
        """This is the answer to `question`; on to the next one. DoesntFit if it
        isn't one, and nothing has moved then."""
        value = self.question.read(typed)
        if not self._go(value):
            self._next()

    def watched(self) -> None:
        """What was being watched (WATCH) came to its end by itself. Never something typed."""
        if not self._go(DONE):
            self._next()

    def later(self) -> None:
        """Leaves the step it's on for later, as it is; on to the next one. What
        it has saved already stays (`partly`), and one that was finished before
        still is."""
        name = self.step.name
        if not self.step.waits:
            raise ValueError(f"{name} can't be left for later")
        self._stop_asking()
        if name not in self.done:
            self.left.append(name)
        self._next()

    def leave(self) -> None:
        """Stops here, for something opened alone that's to stay as it is."""
        self._stop_asking()
        self.step = None

    def _stop_asking(self) -> None:
        self._asking.close()
        self.question = None
        if self.kept > self._kept_then:
            self.partly.append(self.step.name)

    def _wanted(self, name: str) -> bool:
        if self.only:                         # that one, then any finished one it undid
            return name == self.only and name not in self.finished or name in self._done_before and name not in self.done
        return name not in self.done

    def _next(self) -> None:
        for n in range(self._at, len(self.steps)):
            step = self.steps[n]
            if self._wanted(step.name):
                self._at, self.step, self._kept_then = n + 1, step, self.kept
                self._began(step.name)
                part = self._part if step.name == self.only else ""
                self._some = bool(part)
                self._asking = step.ask(self, part)
                if self._go(None):
                    return
        self.step = self.question = None

    def _go(self, value: Any) -> bool:
        """Whether the step has a question now. Whatever stops it stops here."""
        self.question = None
        try:
            self.question = self._asking.send(value)
            return True
        except StopIteration as end:
            self._ended(self.step.name, bool(end.value))
            return False

    def _ended(self, name: str, finished: bool) -> None:
        if not self._some:                    # one item doesn't finish a step, or undo it
            done = {*self.done, name} if finished else {*self.done} - {name}
            self.done = [s.name for s in self.steps if s.name in done]
        if finished:
            self.when[name] = time.strftime("%Y-%m-%d %H:%M")
            self.finished.append(name)
        else:
            self.left.append(name)
        self.save()

    # ---- for the steps

    def all_of_it(self) -> None:
        """One item was opened, but the whole step is being asked after all."""
        self._some = False

    def undo(self, name: str) -> None:
        """What was just answered means that step has to be asked again: later this
        time if it's still to come, or else it's left for the next."""
        at = next((n for n, s in enumerate(self.steps) if s.name == name), self._at)
        if name in self.done and at < self._at and name not in self.left and (self.step is None or self.step.name != name):
            self.left.append(name)
        self.done = [s for s in self.done if s != name]
        self.save()

    def also_done(self, name: str) -> None:
        """This step has just asked all of that one, so it needn't be asked again."""
        self.done = [s.name for s in self.steps if s.name in {*self.done, name}]
        self.when[name] = time.strftime("%Y-%m-%d %H:%M")
        self.save()

    def save(self) -> None:
        json_state.write(path(), {"version": VERSION, "done": self.done,
                                  "when": {s: t for s, t in self.when.items() if s in self.done},
                                  "answers": self.answers, "saved": time.strftime("%Y-%m-%d %H:%M")})
        self.kept += 1
