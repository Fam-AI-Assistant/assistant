# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Who lives here, and what each line may do. The only place that decides it.

Setup writes household.json in the assistant's own folder; everything else asks
this module and keeps no list of its own. A line is one way of reaching the
assistant: the shared Mac in the room, or one person's phone.

  {"version": 1,
   "assistant": "Juniper",
   "kind": "one",                               or "household"
   "people": {"sam": {"name": "Sam Example", "called": ["Sam"], "tier": "owner"}},
   "lines": {"mac": {"shared": true, "device": "the Mac"},
             "sam-phone": {"person": "sam", "device": "Sam's iPhone", "on": ["mail"]}},
   "quiet": {"from": "21:30", "to": "07:00"},
   "mac_use": {"only_owner": true, "mail": "read", "calendar": "off", "people": ["sam"], "owner": "sam"},
   "house": {"odd": ["23:00", "05:00"], "lines": {"mac": {"who": "", "answers": {...}}}, ...}}

What a line may do has two halves, and it needs both: CEILING below, in code,
says which tiers may ever have a thing; "on" in the file says whether it's
switched on there. So no edit to the file can give a child's line the owner's
mail.

"on" for a person's phone is their menu (PHONE_ITEMS): each item on or off.
The shell, the Mac's files and the settings are never a phone's, whatever the
file says.

"house" is apart from that menu, and the same for every line, the Mac's
included: whether what's connected through Home Assistant can be worked from
there. Nobody is kept from it here, because who may is the owner's to say: it's
off on every line until they switch it on for that one (setup_home.py).
What may be done there, by whom and when is in the "house" part, the owner's
own answers, which house_rules.py reads and keeps. They're looked after the way
"mac_use" is, below: saving anything else leaves them as they are. When a line
goes, or is somebody else's, what was answered for it goes too.

"mac_use" is the owner's own answer to how the Mac is used and what of
theirs it may open there, item by item (mac_use.py asks it at the Mac's
keyboard). It sits apart from the Mac's line on purpose: that line always
belongs to nobody, whatever the answer, so nothing that asks "is this the
owner's own line?" ever says yes for it. Each item opened is a grant on that
line, read from the answer (MAC_ITEMS; lockdown.py says what each grant
gives). Whether others use the Mac changes only what setup recommends and how
strongly it warns: the owner decides. With no
answer, a damaged one, or one given when different people were listed or
someone else was the owner, everything stays closed. Saving the file keeps
whatever answer is already on disk unless mac_use.py hands in a new one, so
nothing else that saves the file can open it.

One save at a time, across windows and programs (household.lock). change() reads
the file and saves what's made of it with nobody else's save in between.

Anything that doesn't make sense counts as the least it could mean. A file that
can't be read leaves nobody as the owner, every line a guest's and every switch
off, until it's mended. An unknown line, person or tier is a guest.
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, time
from pathlib import Path

from assistant import json_state, private_logs

OWNER, ADULT, KID, GUEST = "owner", "adult", "kid", "guest"
TIERS = (OWNER, ADULT, KID, GUEST)
MAC = "mac"                                   # the shared line everyone in the room can talk to
VERSION = 1
DEFAULT_NAME = "Assistant"

EVERYONE = frozenset(TIERS)
ONLY_OWNER = frozenset({OWNER})
# Each thing a line can have, and who may ever have it. Widening a row is a
# change to the walls: it gets its own review. Adults and kids get only what
# the shared Mac gets until a household's own rules are built.
CEILING = {
    "reminders": EVERYONE,
    "weather": EVERYONE,
    "shared_lists": EVERYONE,
    "web_search": EVERYONE,                   # filtered for everyone but the owner
    "screen": EVERYONE,                       # reading back what's on the line's own screen, nobody else's
    "mail": ONLY_OWNER,
    "calendar": ONLY_OWNER,
    "notes": ONLY_OWNER,
    "files": ONLY_OWNER,                      # the shell and the Mac's own files
    "jobs": ONLY_OWNER,
    "browser": ONLY_OWNER,
    "documents": ONLY_OWNER,
    "briefing": ONLY_OWNER,
    "usage": ONLY_OWNER,
    "other_services": ONLY_OWNER,             # connectors they added to their own Claude account, besides mail and calendar
    "paid": ONLY_OWNER,                       # may ask for a paid tool; each use still needs a yes
    "settings": ONLY_OWNER,
    "upkeep": ONLY_OWNER,                     # the self-check: whether the assistant itself is working
    "house": EVERYONE,                        # the owner's own answer for each line; off until they give it
    "hands_free": ONLY_OWNER,                 # talking to a phone without touching it (handsfree.py)
}
ALWAYS_ON = frozenset({"reminders", "weather", "screen", "upkeep"})
# What the owner's phone can have besides those, and whether we recommend it.
PHONE_ITEMS = {
    "mail": True, "calendar": True, "notes": True, "jobs": True, "documents": True, "briefing": True,
    "web_search": True,                       # pictures too
    "browser": True,                          # the one inside the phone's app (browse_gate.py)
    "usage": True,
    "other_services": False, "paid": False,
    "hands_free": False,                      # only offered once the app can listen (wake_word.items)
}
HOUSE = "house"                               # switched line by line (set_house_lines), never by the menu
NEVER_BY_PHONE = frozenset({"files", "settings"})   # no person's line can have these, whatever its file says
OFF, READ, CHANGE, ON = "off", "read", "change", "on"
# Everything of the owner's their answer about the Mac can ever open there,
# and how far each goes. Settings never: they're changed at the keyboard only.
MAC_ITEMS = {
    "mail": (OFF, READ, CHANGE),
    "calendar": (OFF, READ, CHANGE),
    "notes": (OFF, READ, CHANGE),
    "jobs": (OFF, ON),
    "documents": (OFF, ON),
    "briefing": (OFF, ON),
    "upkeep": (OFF, ON),                      # the self-check
    "paid": (OFF, ON),                        # each paid use still asks
    "files": (OFF, ON),                       # the shell and the Mac's own files
}
# The ones whose grant on the Mac's line is built, so an answer opens them:
# every item now. Adding one is a change to the walls, and gets its own review.
AT_THE_MAC = tuple(MAC_ITEMS)
CONNECTED = ("mail", "calendar")              # the owner's account connectors, of those
_HOW_FAR = {OFF: 0, READ: 1, CHANGE: 2, ON: 2}

_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
_CLOCK = re.compile(r"([01]\d|2[0-3]):([0-5]\d)")
_BOUND = re.compile(rf"nobody|shared|{_ID.pattern}\.(?:{'|'.join(TIERS)})")


class Problem(ValueError):
    """The household file can't be used, and why, in words for its owner."""


@dataclass(frozen=True)
class Person:
    id: str
    name: str
    tier: str
    called: tuple[str, ...] = ()


@dataclass(frozen=True)
class Line:
    id: str
    person: Person | None                     # None: the shared Mac, or nobody we know
    device: str = ""
    on: frozenset[str] = frozenset()

    @property
    def tier(self) -> str:
        return self.person.tier if self.person else GUEST


@dataclass(frozen=True)
class Household:
    assistant: str = DEFAULT_NAME
    kind: str = "one"
    people: dict[str, Person] = field(default_factory=dict)
    lines: dict[str, Line] = field(default_factory=dict)
    quiet: tuple[time, time] | None = None
    mac_use: dict = field(default_factory=dict)   # the owner's answer, as written; see mac_level()
    house: object = None                      # their answers about the house, as written; see house_rules.py
    problem: str = ""                         # why the file wasn't used, if it wasn't


# ---- reading the file -------------------------------------------------------------------

def _need(ok, why: str) -> None:
    if not ok:
        raise Problem(why)


def _words(value, what: str) -> str:
    _need(isinstance(value, str) and value.strip() and value.isprintable() and len(value) <= 60,
          f"{what} is missing, or isn't plain words")
    return value.strip()


def _clock(value) -> time:
    m = _CLOCK.fullmatch(value) if isinstance(value, str) else None
    _need(m, "quiet hours need two times like 21:30")
    return time(int(m.group(1)), int(m.group(2)))


def _person(pid, d) -> Person:
    _need(isinstance(pid, str) and _ID.fullmatch(pid) and isinstance(d, dict), "a person's entry is damaged")
    _need(d.get("tier") in TIERS, "a person has no tier, or one that doesn't exist")
    called = d.get("called", [])
    _need(isinstance(called, list), "what someone is called should be a list")
    return Person(pid, _words(d.get("name"), "a person's name"), d["tier"],
                  tuple(_words(c, "what someone is called") for c in called))


def _line(lid, d, people: dict[str, Person]) -> Line:
    _need(isinstance(lid, str) and _ID.fullmatch(lid) and isinstance(d, dict), "a line's entry is damaged")
    on = d.get("on", [])
    _need(isinstance(on, list) and all(isinstance(f, str) and f in CEILING for f in on),
          "a line has something switched on that doesn't exist")
    device = _words(d.get("device"), "a line's device")
    if lid == MAC or d.get("shared"):         # whoever is in the room, so nobody in particular
        _need(lid == MAC and d.get("shared") is True and "person" not in d,
              "only the Mac's own line is shared, and it belongs to nobody")
        return Line(lid, None, device, frozenset(on))
    who = d.get("person")
    _need(isinstance(who, str) and who in people, "a line belongs to somebody who isn't listed")
    return Line(lid, people[who], device, frozenset(on))


def parse(data) -> Household:
    """The household in this, or a Problem. All of it or none of it."""
    _need(isinstance(data, dict) and data.get("version") == VERSION, "it isn't a household file we know")
    _need(data.get("kind") in ("one", "household"), "it doesn't say one person or a household")
    people, lines, quiet = data.get("people"), data.get("lines"), data.get("quiet")
    _need(isinstance(people, dict) and isinstance(lines, dict), "it has no people or no lines")
    folk = {pid: _person(pid, d) for pid, d in people.items()}
    _need(sum(p.tier == OWNER for p in folk.values()) == 1, "there has to be exactly one owner")
    _need(data["kind"] == "household" or len(folk) == 1, "it's set up for one person but lists more")
    _need(MAC in lines, "it has no line for the Mac itself")
    if quiet is not None:
        _need(isinstance(quiet, dict), "quiet hours need two times like 21:30")
        quiet = (_clock(quiet.get("from")), _clock(quiet.get("to")))
    mac_use = data.get("mac_use")
    return Household(_words(data.get("assistant"), "the assistant's name"), data["kind"], folk,
                     {lid: _line(lid, d, folk) for lid, d in lines.items()}, quiet,
                     dict(mac_use) if isinstance(mac_use, dict) else {}, data.get("house"))


def path() -> Path:
    return private_logs.HOME / "household.json"


def load() -> Household:
    """Read fresh every time, so a change holds from the next question on.
    Never raises: see `problem` for why a file wasn't used."""
    f = path()
    try:
        if not f.exists():
            return Household(problem="setup hasn't made the household file yet")
        _need(private_logs.is_private(f), "other accounts on this Mac can open it")
        return parse(json_state.strict(f.read_text(encoding="utf-8")))
    except Problem as e:
        return Household(problem=str(e))
    except (OSError, ValueError, TypeError, RecursionError) as e:
        return Household(problem=f"it can't be read ({type(e).__name__})")


_KEEP = object()


@contextlib.contextmanager
def _alone():
    private_logs.owner_only(private_logs.HOME)
    with open(os.open(private_logs.HOME / "household.lock", os.O_RDWR | os.O_CREAT, 0o600), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def raw() -> dict:
    """What's written in the file, good or not; {} if it can't be read."""
    try:
        got = json_state.strict(path().read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    return got if isinstance(got, dict) else {}


def save(data: dict, mac_use=_KEEP) -> Household:
    """Checks it first, so what's on disk was always good when it was written.
    Only setup and the owner's approved changes call this. The owner's answer
    about the Mac is kept as it is on disk (none, if the file can't be read)
    unless `mac_use` is given, which only mac_use.py does; so are their answers
    about the house."""
    with _alone():
        return _save(data, mac_use)


def change(what, mac_use=_KEEP, house=None) -> Household:
    """Saves what `what` makes of the file as it stands right now. `house` makes
    the new answers about the house out of the ones there; only house_rules.py
    gives it."""
    with _alone():
        return _save(what(raw()), mac_use, house)


def _save(data: dict, mac_use, house=None) -> Household:
    data, was = {k: v for k, v in data.items() if k not in ("mac_use", "house")}, raw()
    if mac_use is _KEEP:
        mac_use = was.get("mac_use")
    if isinstance(mac_use, dict):
        data["mac_use"] = mac_use
    answers = house(was.get("house")) if house else was.get("house")
    if answers is not None:                   # a damaged one stays as it is: closed, until it's answered again
        data["house"] = _still_theirs(answers, data.get("lines"))
    text = json.dumps(data, indent=1, ensure_ascii=False)
    saved = parse(json_state.strict(text))
    private_logs.write(path(), text + "\n")
    return saved


def _still_theirs(house, lines):
    """The answers about the house, without those for a line that's gone or that somebody else has now. One that makes no
    sense stays, so the house stays closed until the owner answers again."""
    if not (isinstance(house, dict) and isinstance(house.get("lines"), dict) and isinstance(lines, dict)):
        return house
    return {**house, "lines": {lid: d for lid, d in house["lines"].items() if isinstance(lines.get(lid), dict) and
                               (not isinstance(d, dict) or d.get("who") in (str(lines[lid].get("person") or ""), None))}}


# ---- the questions everything else asks ------------------------------------------------------

def line(line_id: str | None) -> Line:
    """This line, or a guest's with nothing on when nobody has it."""
    return load().lines.get(line_id or "") or Line(line_id or "", None)


def tier(line_id: str | None) -> str:
    return line(line_id).tier


def may(line_id: str | None, what: str) -> bool:
    """Whether this line has this, right now. At the Mac, what the owner opened
    there follows their own answer (mac_level), whoever is talking."""
    house = load()
    here = house.lines.get(line_id or "")
    if here is None:
        return False
    if line_id == MAC and what in AT_THE_MAC:
        return _mac_level(house, what) != OFF
    if here.tier not in CEILING.get(what, ()) or here.person and what in NEVER_BY_PHONE:
        return False
    return what in ALWAYS_ON or what in here.on


def _mac_level(house: Household, what: str) -> str:
    answer = house.mac_use
    if house.problem or what not in AT_THE_MAC or not isinstance(answer.get("only_owner"), bool):
        return OFF
    # Given when these same people were listed: someone added or taken off
    # since puts it back to closed until the owner answers again.
    if answer.get("people") != sorted(house.people) or answer.get("owner") != _owner_id(house):
        return OFF
    level = answer.get(what)
    return level if isinstance(level, str) and level in MAC_ITEMS[what] else OFF


def mac_level(what: str, then: str | None = None) -> str:
    """How far the owner opened one of their things at the Mac: "off", "read"
    or "change" (mail, calendar, notes), "off" or "on" (the rest). Off until
    they've answered, and for anything whose grant isn't built yet. `then` is
    what was open when a background job was asked for (mac_state, kept with
    the job): the job gets the lesser of then and now."""
    now = _mac_level(load(), what)
    if then is None:
        return now
    was = was_open(then).get(what, OFF)
    return now if _HOW_FAR[now] <= _HOW_FAR[was] else was


def was_open(state) -> dict[str, str]:
    """mac_state's few letters read back: {"mail": "read", ...}. Anything that
    doesn't make sense is closed."""
    out = {}
    for part in str(state or "").split():
        what, _, level = part.partition(":")
        if what in MAC_ITEMS and level in MAC_ITEMS[what]:
            out[what] = level
    return out


def mac_answered() -> bool:
    """Whether the owner's answer about the Mac still stands (it lapses when the
    people listed change)."""
    house = load()
    answer = house.mac_use
    return (not house.problem and isinstance(answer.get("only_owner"), bool)
            and answer.get("people") == sorted(house.people) and answer.get("owner") == _owner_id(house))


def only_owners_mac() -> bool:
    """Whether the owner's standing answer is that nobody else uses this Mac."""
    return mac_answered() and load().mac_use.get("only_owner") is True


def mac_state() -> str:
    """What's open at the Mac right now, in a few letters ("mail:read calendar:off"),
    so a conversation there can tell when it changed."""
    house = load()
    return " ".join(f"{what}:{_mac_level(house, what)}" for what in AT_THE_MAC)


def _owner_id(house: Household) -> str | None:
    return next((p.id for p in house.people.values() if p.tier == OWNER), None)


def shared(line_id: str | None) -> bool:
    """Anyone might be listening: the Mac in the room, and any line nobody has."""
    return line(line_id).person is None


def binding(line_id: str | None) -> str:
    """Whose this line's records are right now: the person and their tier
    ("sam.owner"), "shared" for the Mac, or "nobody" for a line that isn't in
    the file (or any line, while the file can't be used). A line handed to
    someone else, or a person given another tier, is a new binding."""
    here = load().lines.get(line_id or "")
    if here is None:
        return "nobody"
    return f"{here.person.id}.{here.person.tier}" if here.person else "shared"


def folder(line_id: str | None, bound: str | None = None) -> Path:
    """Where one line's own records are kept, apart from every other line's and
    from whoever had the line before: lines/<line>/<binding>. So a phone handed
    from one person to another starts with nothing of the last one's (their
    conversation, saved sessions, jobs and notices stay where they were, and
    come back only if the line goes back to them). `bound` is a binding taken
    earlier, for a record that must land with the person it was made for. A
    name no line could have isn't made into a folder."""
    ok = isinstance(line_id, str) and _ID.fullmatch(line_id)
    bound = bound if isinstance(bound, str) and _BOUND.fullmatch(bound) else binding(line_id)
    return private_logs.records() / (line_id if ok else "_nobody") / bound


def kept_bindings(line_id: str | None) -> list[str]:
    """Everyone this line has kept records for (household.binding names), the
    one who has it now included if they have any."""
    try:
        return sorted(p.name for p in folder(line_id).parent.iterdir() if p.is_dir() and _BOUND.fullmatch(p.name))
    except OSError:
        return []


def owner() -> Person | None:
    return next((p for p in load().people.values() if p.tier == OWNER), None)


def phone_line_id(person: str) -> str:
    return f"{person[:34].rstrip('-')}-phone"


def phone_line(person: str, on: list[str] | None = None) -> str:
    """The line this person's phones use, made the first time with what we
    recommend. All their phones share it. `on`: the items of PHONE_ITEMS the
    owner picked, in place of what was on. Only the owner at the Mac gets here:
    pairing, after their yes (phone_pair.py), and setup's phone step."""
    lid = phone_line_id(person)
    picked = [w for w, ours in PHONE_ITEMS.items() if (ours if on is None else w in on)]

    def with_it(data: dict) -> dict:
        lines = data.get("lines") if isinstance(data.get("lines"), dict) else {}
        had = lines.get(lid)
        if had is not None:
            _need(isinstance(had, dict) and had.get("person") == person, "that phone's line belongs to somebody else")
            kept = [HOUSE] if HOUSE in (had.get("on") or ()) else []      # that isn't the menu's to change
            return data if on is None else {**data, "lines": {**lines, lid: {**had, "on": picked + kept}}}
        # "their phone" on purpose: the assistant is told this, and never what the phone is called.
        new = {"person": person, "device": "their phone", "on": picked}
        return {**data, "lines": {**lines, lid: new}}
    change(with_it)
    return lid


def house_lines() -> list[str]:
    """The lines the house can be worked from."""
    return sorted(lid for lid, here in load().lines.items() if HOUSE in here.on)


def set_house_lines(wanted) -> None:
    """The owner's answer, from setup: the house can be worked from these lines
    and no others. One that isn't there is a Problem."""
    wanted = set(wanted)

    def with_it(data: dict) -> dict:
        lines = data.get("lines") if isinstance(data.get("lines"), dict) else {}
        _need(wanted <= set(lines), "that line isn't there")
        return {**data, "lines": {lid: {**d, "on": [f for f in d.get("on", []) if f != HOUSE] + [HOUSE] * (lid in wanted)}
                                  for lid, d in lines.items()}}
    change(with_it)


def assistant_name() -> str:
    return load().assistant


def speaker(line_id: str | None) -> str:
    """Who to say is talking."""
    p = line(line_id).person
    return p.name if p else "someone at the Mac" if line_id == MAC else "someone"


def is_quiet(now: datetime | None = None) -> bool:
    """Inside quiet hours, which usually run past midnight."""
    hours = load().quiet
    if not hours:
        return False
    start, end = hours
    t = (now or datetime.now()).time()
    return start <= t < end if start <= end else t >= start or t < end
