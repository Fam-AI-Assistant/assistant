# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The family map: who said yes, and who sees whom. The only place that decides it.

Off until the owner turns it on for the house, and then off for each grown-up
until they say yes themselves, on their own phone, to people they tick by name.
Only setup turns it on, at the Mac's keyboard (setup_location.py).

  * Two grown-ups see each other only when each has ticked the other.
  * A child's is turned on by the owner, and starts once the child's own phone
    has shown them who can see it. The grown-ups who look after them see it
    (household.looks_after), and anybody else only if the owner picked them.
  * A child sees the grown-ups who ticked them, if the owner said they may look.
  * A guest and the shared Mac: never, either way.

It's all in `location/` in the assistant's own folder, closed to every
conversation, job and command (hooks.py) and left out of every backup:

  house.json          the owner's answers. One that's damaged means off
  people/<id>.json    what one person said, and what ended it
  places.json, kept/  location.py's, and live_drive.py's drives
  alerts/, held.json  location_alerts.py's

A yes is a statement the phone signed with its own key, kept as it came and
checked each time it's read, so nobody can type one in. What it signs is
"assistant-location-1", a line feed, and this as JSON:

  {"kind": "yes", or "child" for a child's card that was shown,
   "me":   who this is, on which phone, as the card had it (Now.me),
   "with": {"<id>": "<mark>"}: who was ticked, or who a child was told of,
   "share": whether this phone's place is shared; no is for only looking,
   "phones": this person's other phones that may look too, as the card had them,
   "size", "days": how much, and how long drives are kept, as the card said,
   "again": the phone's reminder was opened and nothing was added,
   "at": when, in whole seconds}

A yes is one phone's. It ends when that phone is taken off or paired again, when
the owner says a child isn't to have one, when the person's tier changes, when
the owner stops it, and when the phone's own reminder ("Check your sharing
settings", the day after and then every 30 days) isn't opened for two weeks. A
mark says which yes of theirs was ticked, so once somebody's is on another
phone, everybody who had ticked them is asked again.

If the owner makes the map share more, or keep it longer, than somebody's card
said, theirs stays at what they agreed to until they say yes to more.

What this doesn't stop: whoever owns the Mac can change this program and its
files. The card says whose Mac it is.
"""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import os
import re
import secrets
import shutil
import subprocess
import time
from dataclasses import dataclass, field, replace
from pathlib import Path

from assistant import devices, household, json_state, private_logs
from assistant.household import ADULT, GUEST, KID, OWNER
from assistant.vlog import log

VERSION = 1
SIZES = WHERE, DRIVES = ("where", "drives")
KEEPS = (1, 7, 30)                            # days a drive can be kept
YES, CHILD = "yes", "child"
SIGNS = "assistant-location-1\n"              # so nothing else a phone signs can stand for one
CLOCK_S = 300                                 # how far a phone's clock may be from this Mac's
FIRST_LOOK_S, LOOK_EVERY_S, LOOK_WITHIN_S = 86400, 30 * 86400, 14 * 86400      # the phone's reminder
SAID_MOST = 8000
TMUTIL = "/usr/bin/tmutil"
FDESETUP = "/usr/bin/fdesetup"
UNREADABLE = ("The answers about the family map can't be read, so it's off for now: nobody sees anybody, and nothing new is kept. Answer "
              "again to turn it on: ./setup.sh open family map.")
_PERSON = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
_MARK = re.compile(r"[0-9a-f]{16}")


class No(ValueError):
    """Why something a phone said isn't taken, in a plain word or two for its app."""


class CantTurnOn(Exception):
    """Why the map can't be switched on, in words for the owner."""


# ---- the folder --------------------------------------------------------------------------------------

def folder() -> Path:
    return private_logs.HOME / "location"


def kept(person: str) -> Path:
    """Where everything kept about where this person is goes, so one delete is all of it."""
    return folder() / "kept" / _known(person)


def _path(person: str) -> Path:
    return folder() / "people" / f"{_known(person)}.json"


def _house_path() -> Path:
    return folder() / "house.json"


def _known(person) -> str:
    if not isinstance(person, str) or not _PERSON.fullmatch(person):
        raise ValueError("that isn't anybody's id")
    return person


@contextlib.contextmanager
def held():
    """One at a time, across the assistant and setup: a stop and a report never cross."""
    at = private_logs.owner_only(folder()) / "location.lock"
    with open(os.open(at, os.O_RDWR | os.O_CREAT, 0o600), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _out_of_time_machine() -> None:
    """Marks the folder so Time Machine leaves it out, or CantTurnOn."""
    at = str(private_logs.owner_only(folder()))
    try:
        done = subprocess.run([TMUTIL, "addexclusion", at], capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        done = False
    if not done:
        raise CantTurnOn("this Mac wouldn't leave the map's folder out of Time Machine, so the map stays off")


def filevault() -> bool | None:
    """Whether this Mac's disk is locked while it's off (FileVault). None when it can't be told."""
    try:
        said = subprocess.run([FDESETUP, "isactive"], capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return {"true": True, "false": False}.get(said)


# ---- the owner's answers --------------------------------------------------------------------------------

@dataclass(frozen=True)
class Child:
    """What the owner said about one child."""
    on: bool = False
    also: tuple[str, ...] = ()                # who else sees them, besides the grown-ups who look after them
    may_look: bool = False
    stamp: str = ""                           # what they were when it was answered (stamp)


@dataclass(frozen=True)
class House:
    on: bool = False
    size: str = WHERE
    days: int = 7
    offered: dict[str, str] = field(default_factory=dict)      # which adults it's offered to, and what each was
    children: dict[str, Child] = field(default_factory=dict)
    problem: bool = False


def stamp(person: household.Person) -> str:
    """What this person is, so an answer about them as something else never
    counts: a changed tier gives them a new folder for their notes too, so
    changing it back doesn't bring an old one to life."""
    return f"{person.tier}.{person.notes}"


def house() -> House:
    """The owner's answers, read fresh. None yet is off; damaged ones are off, and say so."""
    f = _house_path()
    try:
        if not f.exists():
            return House()
        d = json_state.strict(f.read_text(encoding="utf-8"))
        if not (private_logs.is_private(f) and d["version"] == VERSION and isinstance(d["on"], bool) and d["size"] in SIZES
                and type(d["days"]) is int and d["days"] in KEEPS and all(isinstance(v, str) for v in d["offered"].values())):
            raise ValueError("it isn't one we know")
        children = {}
        for pid, c in d["children"].items():
            if not (isinstance(c["on"], bool) and isinstance(c["may_look"], bool) and isinstance(c["as"], str)
                    and isinstance(c["also"], list) and all(isinstance(x, str) for x in c["also"])):
                raise ValueError("a child's answers are damaged")
            children[pid] = Child(c["on"], tuple(c["also"]), c["may_look"], c["as"])
        return House(d["on"], d["size"], d["days"], dict(d["offered"]), children)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return House(problem=True)


def answer(*, on: bool | None = None, size: str | None = None, days: int | None = None, offered: list[str] | None = None,
           children: dict[str, dict] | None = None) -> dict[str, str]:
    """Saves the owner's answers; what isn't given stays as it was. `children`:
    {"robin": {"on", "also", "may_look"}}. Gives back whose sharing a grown-up
    had stopped and is on again now, and who had stopped it: they're to be told.
    Only setup, with the owner at the Mac, is to call this. ValueError for an
    answer that makes no sense."""
    people = household.load().people
    if size not in (None, *SIZES) or days not in (None, *KEEPS) or on not in (None, True, False):
        raise ValueError("that isn't an answer we know")
    if any(p not in people or people[p].tier != ADULT for p in offered or ()):
        raise ValueError("it's only offered to another adult who lives here")
    again = {}
    if on:
        _out_of_time_machine()
    with held():
        was = house()
        now = replace(was, problem=False, on=was.on if on is None else on, size=size or was.size, days=days or was.days,
                      offered=was.offered if offered is None else {p: stamp(people[p]) for p in offered}, children=dict(was.children))
        for pid, given in (children or {}).items():
            child = people.get(pid)
            before = now.children.get(pid, Child())
            before = before if child and before.stamp == stamp(child) else Child()
            new = Child(given.get("on", before.on), tuple(given.get("also", before.also)), given.get("may_look", before.may_look),
                        stamp(child) if child else "")
            if not child or child.tier != KID or not isinstance(new.on, bool) or not isinstance(new.may_look, bool) or any(
                    x == pid or x not in people or people[x].tier not in (ADULT, KID) for x in new.also):
                raise ValueError("that isn't an answer we know about a child")
            now.children[pid] = new
        json_state.write(_house_path(), {
            "version": VERSION, "on": now.on, "size": now.size, "days": now.days, "offered": now.offered, "children": {
                pid: {"on": c.on, "also": list(c.also), "may_look": c.may_look, "as": c.stamp} for pid, c in now.children.items()}})
        for pid, given in (children or {}).items():
            said = _said_by(pid)
            if given.get("on") is True and said.get("stopped"):
                again[pid] = str(said.pop("stopped"))
                _keep(pid, said)
        _tidy(Now())
    return again


# ---- what each person said --------------------------------------------------------------------------------

def _said_by(person: str) -> dict:
    """{"yes": {"said", "signature"}, "asked": their card was answered, either
    way, "turn": part of their mark, "last": which phone it was, as `me`, "at":
    when they last said anything, a stop too, so nothing signed before it still
    counts, "began": when they started sharing, "since": when each person they
    share with was first ticked, "without": who they stopped sharing with since, "leave": the phone whose
    data was left to run out by itself, "stopped": which grown-up stopped a
    child's, "adult": "I'm 18 or older" was pressed, once and for good}. One
    that can't be used is {"damaged": True}, and stays so when it's changed: a
    child's is off from then on, since nobody knows if they'd said they were
    grown, and a grown-up's next yes takes its place."""
    f = _path(person)
    try:
        if not f.exists():
            return {}
        d = json_state.strict(f.read_text(encoding="utf-8"))
        if not isinstance(d, dict) or not private_logs.is_private(f):
            raise ValueError
        return d
    except (OSError, ValueError, RecursionError):
        return {"damaged": True}


def _keep(person: str, said: dict) -> None:
    json_state.write(_path(person), said)


def _stopped(said: dict, at: float | None) -> dict:
    """With when it was stopped, so a yes that was signed before then and got held up on the way doesn't undo it."""
    last = said.get("at")
    return {**said, "at": max(last if type(last) is int else 0, int(time.time() if at is None else at))}


@dataclass(frozen=True)
class Yes:
    """A yes that stands: what it said, less what was stopped since."""
    phone: str
    ticked: dict[str, str]
    share: bool
    phones: tuple[str, ...]
    size: str
    days: int
    at: int
    again: bool

    @property
    def look_by(self) -> int:
        """When their reminder's due next."""
        return self.at + (LOOK_EVERY_S if self.again else FIRST_LOOK_S)

    @property
    def ends(self) -> int:
        return self.look_by + LOOK_WITHIN_S


def _parsed(said) -> dict:
    """What a statement says, every part of it as it should be, or ValueError."""
    if not isinstance(said, str) or len(said) > SAID_MOST:
        raise ValueError("it's too long, or isn't one")
    d = json_state.strict(said)
    if not isinstance(d, dict) or set(d) != {"kind", "me", "with", "share", "phones", "size", "days", "again", "at"}:
        raise ValueError("it isn't one we know")
    names = d["with"]
    if not (d["kind"] in (YES, CHILD) and isinstance(d["me"], str) and isinstance(names, dict)
            and all(_PERSON.fullmatch(k) and isinstance(v, str) and _MARK.fullmatch(v) for k, v in names.items())
            and isinstance(d["share"], bool) and isinstance(d["again"], bool)
            and isinstance(d["phones"], list) and all(isinstance(p, str) for p in d["phones"]) and d["size"] in SIZES
            and type(d["days"]) is int and d["days"] in (0, *KEEPS) and type(d["at"]) is int):
        raise ValueError("a part of it makes no sense")
    return d


def least(*sizes: str) -> str:
    return SIZES[min(SIZES.index(s) for s in sizes)]


def _short(*parts: str) -> str:
    """Stands for these on a card, so a phone isn't told what they are."""
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]


class Now:
    """Everything it takes to say who sees whom, as it stands at this moment.
    Made fresh for each question, never kept."""

    def __init__(self, at: float | None = None):
        self.at = time.time() if at is None else at
        self.home, self.given = household.load(), house()
        self.phones: dict[str, devices.Phone] = {}
        self.damaged = bool(self.home.problem or self.given.problem)      # off for now, and nothing's ended by it
        try:
            self.phones = {p.id: p for p in devices.every() if self._let_in(p)}
        except devices.Damaged:
            self.damaged = True
        self.on = self.given.on and not self.damaged
        self.said = {pid: _said_by(pid) for pid in self.home.people}
        self.yes = {pid: self._stands(p) for pid, p in self.home.people.items()}

    # ---- who's who

    def _let_in(self, phone: devices.Phone) -> bool:
        """Whether its line is still the one it was paired to (devices.standing), going by the household
        already read: one that couldn't be read a second time would look like every phone taken off.
        A child's that the owner has said no to since is turned away at the door, so it's off the map too."""
        line = self.home.lines.get(phone.line)
        person = line.person if line else None
        return person is not None and (person.id, person.tier) == (phone.person, phone.tier) and (
            person.tier != KID or bool(person.answers.given_as) and person.answers.own_phone)

    def me(self, phone: devices.Phone) -> str:
        """This person on this phone, as it was paired and as they are now."""
        person = self.home.people.get(phone.person)
        return _short("me", phone.id, repr(phone.paired), person.id, stamp(person)) if person else ""

    def mark(self, person: household.Person) -> str:
        """What a grown-up's tick beside this person stands for."""
        return _short("tick", person.id, stamp(person), str(self.said[person.id].get("turn") or ""))

    @staticmethod
    def told(person: household.Person) -> str:
        """What this person's name on a child's card stands for."""
        return _short("told", person.id, stamp(person))

    def child(self, person: household.Person) -> Child:
        """The owner's answers about this child, if they still count."""
        got = self.given.children.get(person.id, Child())
        return got if person.tier == KID and got.stamp == stamp(person) else Child()

    def may_be_on(self, person: household.Person | None) -> bool:
        """Whether it's this person's to say yes to, or, for a child, whether the owner turned theirs on."""
        if person is None or not self.on:
            return False
        if person.tier == KID:
            said = self.said[person.id]
            return self.child(person).on and not (said.get("stopped") or said.get("adult") or said.get("damaged"))
        return person.tier == OWNER or person.tier == ADULT and self.given.offered.get(person.id) == stamp(person)

    def viewers(self, child: household.Person) -> list[household.Person]:
        """Everybody the owner lets see this child."""
        also = self.child(child).also
        return [p for p in self.home.people.values() if p.id != child.id and (
            household.looks_after(self.home, p.id, child.id) or p.id in also and p.tier in (ADULT, KID))]

    def offers(self, person: household.Person) -> list[household.Person]:
        """Who's on this person's card: for a grown-up, who they can tick; for a child, who can see them."""
        if person.tier == KID:
            return self.viewers(person)
        return [p for p in self.home.people.values() if p.id != person.id and self.may_be_on(p)
                and (p.tier != KID or self.child(p).may_look)]

    # ---- a yes

    def read(self, person: household.Person, given) -> tuple[dict, devices.Phone] | None:
        """(what a kept statement says, its phone), if it's really that phone's
        and about this person as they are now. Whether it still counts is _stands."""
        try:
            d = _parsed(given["said"])
        except (ValueError, KeyError, TypeError, RecursionError):
            return None
        phone = next((p for p in self.phones.values() if p.person == person.id and self.me(p) == d["me"]), None)
        if phone is None or d["kind"] != (CHILD if person.tier == KID else YES) or not devices.signed(
                phone.key, given.get("signature"), (SIGNS + given["said"]).encode()):
            return None
        return d, phone

    def _stands(self, person: household.Person) -> Yes | None:
        got = self.read(person, self.said[person.id].get("yes")) if self.may_be_on(person) else None
        if got is None:
            return None
        d, phone = got
        without = self.said[person.id].get("without")
        without = without if isinstance(without, list) else []
        size = least(self.given.size, d["size"])
        yes = Yes(phone.id, {k: v for k, v in d["with"].items() if k not in without}, d["share"], tuple(d["phones"]), size,
                  min(self.given.days, d["days"]) if size == DRIVES else 0, d["at"], d["again"])
        return None if person.tier != KID and yes.share and self.at > yes.ends else yes

    # ---- the questions

    def looks(self, phone: devices.Phone) -> bool:
        """Whether this phone may show the map: the one that said yes, or another of theirs that it approved."""
        yes, person = self.yes.get(phone.person), self.home.people.get(phone.person)
        if yes is None or phone.id not in self.phones or person.tier == KID and not self.child(person).may_look:
            return False
        return phone.id == yes.phone or self.me(phone) in yes.phones

    def asks(self, person: str) -> bool:
        """Whether any phone of theirs may show the map, so whether they can ask about it at all."""
        return any(p.person == person and self.looks(p) for p in self.phones.values())

    def shares(self, person: str) -> bool:
        """Whether this person's place is kept at all."""
        yes = self.yes.get(person)
        return yes is not None and yes.share

    def sees(self, who: str, whom: str) -> str:
        """How much of `whom` this person sees: "", WHERE or DRIVES. No more
        than either of them agreed to, so nobody hides their speed and sees
        somebody else's."""
        mine, theirs = self.yes.get(who), self.yes.get(whom)
        if mine is None or theirs is None or not theirs.share:
            return ""
        me, them = self.home.people[who], self.home.people[whom]
        if me.tier == KID and not self.child(me).may_look:
            return ""

        def ticked(yes: Yes, person: household.Person) -> bool:
            return yes.ticked.get(person.id) == self.mark(person)
        if who == whom:
            ok = True
        elif them.tier == KID:                # they were told, on their own phone, that this person can
            ok = theirs.ticked.get(who) == self.told(me) and any(p.id == who for p in self.viewers(them)) and (
                household.looks_after(self.home, who, whom) or mine.share)
        elif me.tier == KID:
            ok = ticked(theirs, me)
        else:
            ok = mine.share and ticked(mine, them) and ticked(theirs, me)
        return least(mine.size, theirs.size) if ok else ""

    def since(self, who: str, whom: str) -> float:
        """From when on `whom` agreed that this person sees them, so no drive from before it is ever shown."""
        if who == whom:
            return 0
        got = self.said[whom].get("since")
        at = got.get(who) if isinstance(got, dict) else None
        return at if type(at) is int else self.yes[whom].at if self.yes.get(whom) else self.at

    def card(self, phone: devices.Phone) -> dict | None:
        """What this phone's card says, and what its yes has to carry. None when it isn't theirs to answer."""
        person = self.home.people.get(phone.person)
        if not self.may_be_on(person) or phone.id not in self.phones:
            return None
        child = person.tier == KID
        return {"kind": CHILD if child else YES, "me": self.me(phone), "size": self.given.size,
                "days": self.given.days if self.given.size == DRIVES else 0,
                "names": [{"id": p.id, "name": p.name, "child": p.tier == KID, "mark": self.told(p) if child else self.mark(p)}
                          for p in self.offers(person)]}

    def told_enough(self, person: household.Person) -> bool:
        """Whether the card this child was shown still says who can see them, and how much."""
        got = self.read(person, self.said[person.id].get("yes"))
        if got is None:
            return False
        d, _ = got
        return (all(d["with"].get(p.id) == self.told(p) for p in self.viewers(person))
                and least(self.given.size, d["size"]) == self.given.size and (self.given.size != DRIVES or d["days"] >= self.given.days))


def asks(person: str) -> bool:
    """Now.asks, read fresh. No while anything it goes by can't be read."""
    try:
        return house().on and Now().asks(person)
    except OSError:
        return False


# ---- what a phone says ---------------------------------------------------------------------------------------

def take(phone: devices.Phone, said, signature, at: float | None = None) -> None:
    """A yes, or a child's card that was shown, from this phone. No for one that
    doesn't fit what the card has right now: the app shows it again."""
    with held():
        now = Now(at)
        card, person = now.card(phone), now.home.people.get(phone.person)
        if card is None:
            raise No("not offered")
        try:
            d = _parsed(said)
        except (ValueError, KeyError, TypeError, RecursionError) as e:
            raise No("made no sense") from e
        was, before = now.said[person.id], now.yes[person.id]
        if now.read(person, {"said": said, "signature": signature}) is None or d["me"] != card["me"]:
            raise No("not signed")
        last = was.get("at")
        if abs(now.at - d["at"]) > CLOCK_S or isinstance(last, int) and d["at"] <= last:
            raise No("too old")
        if before and before.phone != phone.id:
            raise No("another phone")
        if d["again"]:                        # no card and no Face ID: it can only be as much as before, or less
            if before is None or not (
                    d["with"].items() <= before.ticked.items() and set(d["phones"]) <= set(before.phones) and d["share"] <= before.share
                    and least(before.size, d["size"]) == d["size"] and d["days"] <= before.days):
                raise No("changed")
        else:
            names, own = {n["id"]: n["mark"] for n in card["names"]}, {now.me(p) for p in now.phones.values() if p.person == person.id}
            if not (d["with"].items() <= names.items() and set(d["phones"]) <= own - {card["me"]}
                    and (d["size"], d["days"]) == (card["size"], card["days"])):
                raise No("changed")
        if d["kind"] == CHILD and (not d["share"] or d["again"] or d["with"] != {n["id"]: n["mark"] for n in card["names"]}):
            raise No("changed")
        if not d["share"] and d["with"]:
            raise No("made no sense")
        if before is None:                    # what was left to run out by itself isn't for whoever's ticked now
            _forget(person.id)
        moved = was.get("damaged") or was.get("last") not in (None, d["me"])
        had = was.get("since") if before and isinstance(was.get("since"), dict) else {}
        since = {i: had[i] if type(had.get(i)) is int and before.ticked.get(i) == mark else d["at"] for i, mark in d["with"].items()}
        _keep(person.id, {"yes": {"said": said, "signature": signature}, "asked": True, "last": d["me"], "at": d["at"],
                          "began": was.get("began", d["at"]) if before and before.share else d["at"],
                          "since": since, "turn": secrets.token_hex(4) if moved else was.get("turn") or "",
                          **({"adult": True} if was.get("adult") else {})})
        _tidy(Now(at))


def not_now(phone: devices.Phone, at: float | None = None) -> None:
    """Their card was answered with a no. It doesn't come back by itself, and the owner can't send it again."""
    with held():
        if _is_theirs(phone):
            _keep(phone.person, _stopped({**_said_by(phone.person), "asked": True}, at))


def stop(phone: devices.Phone, whom: str = "", forget: bool = True, at: float | None = None) -> bool:
    """This grown-up stops sharing: with everyone, or with one person. Any of
    their phones can. `forget`: what's kept goes now, else it runs out by
    itself, seen by nobody. False when it isn't theirs to stop: a child's
    isn't, from the app."""
    with held():
        person = household.load().people.get(phone.person)
        if person is None or person.tier == KID or not _is_theirs(phone):
            return False
        said, given = _said_by(person.id), house()
        if not said and (person.tier == GUEST or not (given.on or given.problem)):
            return True                       # nothing's there, and nothing can be on its way
        said = _stopped(said, at)
        if whom:
            _known(whom)
            without = said.get("without") if isinstance(said.get("without"), list) else []
            _keep(person.id, {**said, "without": sorted({*without, whom})})
            return True
        said.pop("yes", None)
        said.pop("leave", None)
        if not forget and said.get("last"):
            said["leave"] = said["last"]
        _keep(person.id, said)
        if forget:
            _forget(person.id)
        return True


def is_an_adult(phone: devices.Phone, at: float | None = None) -> bool:
    """"I'm 18 or older", pressed on a child's phone: it stops at once, and from
    then on only a grown-up's own yes can start it."""
    with held():
        person = household.load().people.get(phone.person)
        if person is None or person.tier != KID or not _is_theirs(phone):
            return False
        said = _stopped(_said_by(person.id), at)
        said.pop("yes", None)
        _keep(person.id, {**said, "adult": True})
        _forget(person.id)
        return True


def stop_child(phone: devices.Phone, child: str, at: float | None = None) -> bool:
    """One of a child's grown-ups stops it for that child, from their own phone."""
    with held():
        if not _is_theirs(phone) or not household.looks_after(household.load(), phone.person, child):
            return False
        _keep(child, _stopped({**_said_by(child), "stopped": phone.person}, at))
        _forget(child)
        return True


def end(person: str, at: float | None = None) -> None:
    """The owner stops it for somebody, at the Mac: they'd have to say yes again.
    A child's is turned off with answer()."""
    with held():
        said = _stopped(_said_by(person), at)
        said.pop("yes", None)
        _keep(person, said)
        _forget(person)


def _is_theirs(phone: devices.Phone) -> bool:
    now, stands = devices.standing(phone.id)
    return stands and now.person == phone.person


# ---- ending what no longer stands ------------------------------------------------------------------------------

def _forget(person: str) -> None:
    """Everything kept about where they are, gone now."""
    at = kept(person)
    if at.exists():
        shutil.rmtree(at)


def names(at: Path) -> list[str]:
    """Whose files are in this folder."""
    try:
        return sorted(p.name.removesuffix(".json") for p in at.iterdir() if _PERSON.fullmatch(p.name.removesuffix(".json")))
    except FileNotFoundError:
        return []


def heard_from() -> bool:
    """Whether any phone's place is kept just now, so whether one has got here. Not whose, or where."""
    return any((folder() / "kept" / who / "spot.json").exists() for who in names(folder() / "kept"))


def _tidy(now: Now) -> int:
    """Takes out every yes that ended and whatever was kept for it. Hold `held`.
    While something can't be read nothing is ended by it: nobody sees anything then."""
    if now.damaged:
        return 0
    gone = 0
    for pid in names(folder() / "people"):
        person = now.home.people.get(pid)
        if person is None:
            _path(pid).unlink(missing_ok=True)
            gone += 1
            continue
        said = now.said[pid]
        if said.get("yes") is not None and now.yes[pid] is None and (
                person.tier != KID or not now.on or now.read(person, said["yes"]) is None):
            _keep(pid, _stopped({k: v for k, v in said.items() if k != "yes"}, now.at))
            gone += 1
    for pid in names(folder() / "kept"):
        person = now.home.people.get(pid)
        left = person is not None and now.may_be_on(person) and now.said[pid].get("leave") in {
            now.me(p) for p in now.phones.values() if p.person == pid}
        if not now.shares(pid) and not left:
            _forget(pid)
            gone += 1
    if not now.on:
        (folder() / "places.json").unlink(missing_ok=True)
        for more in ("keep", "alerts"):       # the spare copy of them (json_state.save_list), and who asked to be told what
            if (folder() / more).exists():
                shutil.rmtree(folder() / more)
    return gone


def tidy(at: float | None = None) -> int:
    """What ended since the last look. How many things went. devices.py asks
    when a phone's taken off, and location.py on every round."""
    if not folder().exists():
        return 0
    with held():
        gone = _tidy(Now(at))
    if gone:
        log(f"[map] {gone} thing(s) that ended were deleted")
    return gone
