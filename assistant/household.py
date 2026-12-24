# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Who lives here, and what each line may do. The only place that decides it.

Setup writes household.json in the assistant's own folder; everything else asks
this module and keeps no list of its own. A line is one way of reaching the
assistant: the shared Mac in the room, or one person's phone.

  {"version": 1,
   "assistant": "Juniper",
   "kind": "one",                               or "household"
   "people": {"sam": {"name": "Sam Example", "called": ["Sam"], "tier": "owner"},
              "alex": {"name": "Alex Example", "called": ["Alex"], "tier": "adult", "notes": "alex",
                       "answers": {"as": "adult", "shared": "change", "filtered": false, ...}}},
   "lines": {"mac": {"shared": true, "device": "the Mac"},
             "sam-phone": {"person": "sam", "device": "Sam's iPhone", "on": ["mail"]}},
   "quiet": {"from": "21:30", "to": "07:00"},
   "mac_use": {"only_owner": true, "mail": "read", "calendar": "off", "people": ["sam"], "owner": "sam"},
   "house": {"odd": ["23:00", "05:00"], "lines": {"mac": {"who": "", "answers": {...}}}, ...},
   "notes_folder": {...},                       which folder in the notes setup made (vault_scope.py)
   "help": {"emergency": "...", "helpline": "..."},
   "used": ["alex", "jo", "sam"]}               every id anybody here ever had

What each line may have is the owner's answer, person by person. "on" is the
list of things switched on there (ITEMS), and a person's "answers" are the
rest: how far each goes, who looks after a child, what's filtered (Answers).
What somebody is (adult, child, guest) only picks what setup suggests. Fixed in
code is only what no phone can ever have, whatever the file says (CEILING):
with those, whoever holds the phone could change every answer here. A few
plain things every line has (ALWAYS_ON).

"as" in the answers is what the person was when the owner gave them. If that's
changed since, or nobody has answered for them, they have the plain things and
the few a line could always be given (BEFORE), and nothing else counts.

Someone whose tier changes starts over: their answers go, nothing is on on
their lines, and their notes get a new folder ("notes" is its name). So an
adult who becomes a child doesn't open their old notes to the grown-ups. An id
is never used twice ("used"), so nobody new ever finds the notes or the
conversation of somebody who's gone.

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
answer, a damaged one, or one given when different people were listed,
someone else was the owner, or somebody was an adult who's a child now,
everything stays closed. Saving the file keeps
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
from dataclasses import dataclass, field, replace
from datetime import datetime, time
from pathlib import Path

from assistant import json_state, private_logs

OWNER, ADULT, KID, GUEST = "owner", "adult", "kid", "guest"
TIERS = (OWNER, ADULT, KID, GUEST)
MAC = "mac"                                   # the shared line everyone in the room can talk to
VERSION = 1
DEFAULT_NAME = "Assistant"

# Everything a line can have. An answer about anything else isn't one we know.
ITEMS = (
    "reminders", "weather", "shared_lists", "web_search",
    "screen",                                 # reading back what's on the line's own screen, nobody else's
    "mail", "calendar",                       # the owner's own: the connectors are on their Claude account
    "notes",                                  # which ones each person reaches: vault_scope.py
    "files",                                  # the shell and the Mac's own files
    "jobs", "browser", "documents", "briefing", "usage",
    "other_services",                         # connectors they added to their own Claude account, besides mail and calendar
    "paid",                                   # may ask for a paid tool; each use still needs a yes
    "settings",
    "upkeep",                                 # the self-check: whether the assistant itself is working
    "house",                                  # the owner's own answer for each line; off until they give it
    "hands_free",                             # talking to a phone without touching it (handsfree.py)
    "deep_model",                             # choosing the stronger model or the effort out loud
    # family_tools.py
    "my_day",                                 # adding to their own day's note
    "about_child",                            # asking about a child they look after
    "tell_grown_up",                          # a child's own way to reach theirs: always there, and nobody else's
    "location",                               # asking where somebody is (location_tool.py)
)
# What no phone can ever have, whoever's it is and whatever its file says.
# Taking one out of here is a change to the walls: it gets its own review.
CEILING = frozenset({"files", "settings"})
ALWAYS_ON = frozenset({"reminders", "weather", "screen"})    # the plain things any line needs
OWNERS_ALWAYS = frozenset({"upkeep", "deep_model", "about_child", "shared_lists"})     # and the owner's own line
A_CHILDS = "tell_grown_up"                    # goes by who has the line, never by a switch: it's a safety net
THE_MAP = "location"                          # goes by who said yes on their own phone (location_sharing.py), never by a switch
# The family tools that only make sense for some, whatever's switched on. Looking after somebody goes one way, down.
ONLY_FOR = {"my_day": (ADULT, KID), "about_child": (OWNER, ADULT), A_CHILDS: (KID,), THE_MAP: (OWNER, ADULT, KID)}
# What "on" gives a line that belongs to nobody (the Mac: the owner's own
# things open there only by "mac_use"), or to somebody nobody has answered for.
BEFORE = frozenset({"shared_lists", "web_search", "house"})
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
_EMAIL = re.compile(r"[\w.+-]{1,64}@[\w-]+(?:\.[\w-]+)+", re.A)
# What a child's grown-ups can be let see, which alerts an adult can hear, and
# who may put a reminder on a phone. ALARM (smoke, gas, water, the house's
# alarm) isn't one to pick: every adult hears it, answered for or not.
NOTES, SEARCHES, REMINDERS, USAGE = CAN_SEE = ("notes", "searches", "reminders", "usage")
SECURITY, HOUSE_USE, TROUBLE = CAN_HEAR = ("security", "house", "trouble")
ALARM = "alarm"
BY_OWNER, BY_GROWN_UPS, BY_SELF = MAY_REMIND = ("owner", "grown_ups", "self")
MOST_SEARCHES, MOST_DAYS = 10_000, 3650


class Problem(ValueError):
    """The household file can't be used, and why, in words for its owner."""


@dataclass(frozen=True)
class Answers:
    """What the owner answered for one person, or for the Mac. Each starts as
    the least it could mean, which is what a missing or a damaged one is."""
    given_as: str = ""                        # what they were when it was given; "" for not answered
    # How far the owner's own things go, once they're switched on there.
    mail: str = READ
    calendar: str = READ
    # Notes: the folder everybody shares, and the owner's other notes.
    shared: str = OFF
    owners_notes: str = OFF
    # A child's: which adults look after them besides the owner, and what a grown-up can ask about.
    grown_ups: tuple[str, ...] = ()
    grown_ups_see: frozenset[str] = frozenset()
    # The web.
    filtered: bool = True
    searches_a_day: int | None = 40           # None: as many as they like
    log_days: int = 90                        # how long their searches are kept; 0 is no log
    mild_pictures: bool = True
    # The three switches that are each person's own (choices.py has the owner's).
    ask_first: bool = True
    outside_is_data: bool = True
    fresh_words: bool = True
    # Reminders: private ones of their own, whether any reach their phone, and whose may.
    own_reminders: bool = False
    phone_reminders: bool = False
    reminded_by: frozenset[str] = frozenset()
    daily_note: bool = False
    own_phone: bool = False                   # whether they're to have a phone of their own; a child's is never paired without it
    run_now: bool = False                     # letting a job past the plan's hold and quiet hours
    # Which alerts they hear besides the ones every adult does, and where.
    hears: frozenset[str] = frozenset()
    email: str = ""                           # an adult's own: used only once it's proved theirs (alerts.py)


@dataclass(frozen=True)
class Person:
    id: str
    name: str
    tier: str
    called: tuple[str, ...] = ()
    notes: str = ""                           # the name of their own folder in the notes; "" is none
    answers: Answers = Answers()


@dataclass(frozen=True)
class Line:
    id: str
    person: Person | None                     # None: the shared Mac, or nobody we know
    device: str = ""
    on: frozenset[str] = frozenset()
    card: Answers = Answers()                 # the Mac's own; a person's are theirs, whichever line it is

    @property
    def tier(self) -> str:
        return self.person.tier if self.person else GUEST

    @property
    def answers(self) -> Answers:
        return self.person.answers if self.person else self.card


@dataclass(frozen=True)
class Household:
    assistant: str = DEFAULT_NAME
    kind: str = "one"
    people: dict[str, Person] = field(default_factory=dict)
    lines: dict[str, Line] = field(default_factory=dict)
    quiet: tuple[time, time] | None = None
    mac_use: dict = field(default_factory=dict)   # the owner's answer, as written; see mac_level()
    house: object = None                      # their answers about the house, as written; see house_rules.py
    notes_folder: dict = field(default_factory=dict)      # which folder setup made, as written; see vault_scope.py
    help: dict[str, str] = field(default_factory=dict)    # the emergency number and a children's helpline
    used: frozenset[str] = frozenset()        # every id anybody here ever had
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


def _one_of(*names):
    return lambda v: v if isinstance(v, str) and v in names else None


def _some_of(*names):
    return lambda v: frozenset(v) if isinstance(v, list) and all(isinstance(x, str) and x in names for x in v) else None


def _yes_or_no(v):
    return v if isinstance(v, bool) else None


def _a_number(most: int):
    return lambda v: v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= most else None


def _ids(v) -> tuple[str, ...]:
    """The ids in a list, each once; what isn't one is left out."""
    return tuple(dict.fromkeys(x for x in v if isinstance(x, str) and _ID.fullmatch(x))) if isinstance(v, list) else ()


# How each answer reads; None is one that makes no sense.
_ANSWERS = {
    "mail": _one_of(READ, CHANGE), "calendar": _one_of(READ, CHANGE),
    "shared": _one_of(OFF, READ, CHANGE), "owners_notes": _one_of(OFF, READ, CHANGE),
    "grown_ups": lambda v: _ids(v) if isinstance(v, list) and len(_ids(v)) == len(v) else None,
    "grown_ups_see": _some_of(*CAN_SEE), "filtered": _yes_or_no,
    "searches_a_day": _a_number(MOST_SEARCHES), "log_days": _a_number(MOST_DAYS), "mild_pictures": _yes_or_no,
    "ask_first": _yes_or_no, "outside_is_data": _yes_or_no, "fresh_words": _yes_or_no,
    "own_reminders": _yes_or_no, "phone_reminders": _yes_or_no, "reminded_by": _some_of(*MAY_REMIND),
    "daily_note": _yes_or_no, "own_phone": _yes_or_no, "run_now": _yes_or_no, "hears": _some_of(*CAN_HEAR),
    "email": lambda v: v if isinstance(v, str) and (not v or len(v) <= 200 and _EMAIL.fullmatch(v)) else None}


def _answers(d, now: str) -> Answers:
    """The owner's answers for somebody who is `now` this. Given for something
    else, they don't count; one that makes no sense is the least it could be."""
    if not isinstance(d, dict) or d.get("as") != now:
        return Answers()
    good = {"given_as": now}
    for name, read in _ANSWERS.items():
        if name == "searches_a_day" and name in d and d[name] is None:
            good[name] = None                 # as many as they like, said outright
        elif (value := read(d.get(name))) is not None:
            good[name] = value
    return Answers(**good)


def _person(pid, d) -> Person:
    _need(isinstance(pid, str) and _ID.fullmatch(pid) and isinstance(d, dict), "a person's entry is damaged")
    _need(d.get("tier") in TIERS, "a person has no tier, or one that doesn't exist")
    called = d.get("called", [])
    _need(isinstance(called, list), "what someone is called should be a list")
    notes = d.get("notes", pid)
    return Person(pid, _words(d.get("name"), "a person's name"), d["tier"],
                  tuple(_words(c, "what someone is called") for c in called),
                  notes if isinstance(notes, str) and _ID.fullmatch(notes) else "", _answers(d.get("answers"), d["tier"]))


def _line(lid, d, people: dict[str, Person]) -> Line:
    _need(isinstance(lid, str) and _ID.fullmatch(lid) and isinstance(d, dict), "a line's entry is damaged")
    on = d.get("on", [])
    _need(isinstance(on, list) and all(isinstance(f, str) and f in ITEMS for f in on),
          "a line has something switched on that doesn't exist")
    device = _words(d.get("device"), "a line's device")
    if lid == MAC or d.get("shared"):         # whoever is in the room, so nobody in particular
        _need(lid == MAC and d.get("shared") is True and "person" not in d,
              "only the Mac's own line is shared, and it belongs to nobody")
        return Line(lid, None, device, frozenset(on), _answers(d.get("answers"), MAC))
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
    theirs = [p.notes for p in folk.values()]
    folk = {pid: p if theirs.count(p.notes) == 1 else replace(p, notes="") for pid, p in folk.items()}   # two in one is nobody's
    _need(sum(p.tier == OWNER for p in folk.values()) == 1, "there has to be exactly one owner")
    _need(data["kind"] == "household" or len(folk) == 1, "it's set up for one person but lists more")
    _need(MAC in lines, "it has no line for the Mac itself")
    if quiet is not None:
        _need(isinstance(quiet, dict), "quiet hours need two times like 21:30")
        quiet = (_clock(quiet.get("from")), _clock(quiet.get("to")))
    mac_use, notes_folder, numbers = (d if isinstance(d, dict) else {}
                                      for d in (data.get("mac_use"), data.get("notes_folder"), data.get("help")))
    return Household(_words(data.get("assistant"), "the assistant's name"), data["kind"], folk,
                     {lid: _line(lid, d, folk) for lid, d in lines.items()}, quiet,
                     dict(mac_use), data.get("house"), dict(notes_folder),
                     {k: v.strip() for k, v in numbers.items() if k in ("emergency", "helpline") and isinstance(v, str)
                      and v.strip() and v.isprintable() and len(v) <= 80},
                     frozenset(_ids(data.get("used"))))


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
    was = raw()
    data, changed = _fresh_starts({k: v for k, v in data.items() if k not in ("mac_use", "house")}, was)
    if mac_use is _KEEP:
        mac_use = was.get("mac_use")
        if isinstance(mac_use, dict) and "tiers" not in mac_use:
            mac_use = {**mac_use, "tiers": _tiers(was)}      # from before this was kept: what everybody was until now
    elif isinstance(mac_use, dict):
        mac_use = {**mac_use, "tiers": _tiers(data)}
    if isinstance(mac_use, dict):
        data["mac_use"] = mac_use
    answers = house(was.get("house")) if house else was.get("house")
    if answers is not None:                   # a damaged one stays as it is: closed, until it's answered again
        data["house"] = _still_theirs(answers, data.get("lines"), changed)
    text = json.dumps(data, indent=1, ensure_ascii=False)
    saved = parse(json_state.strict(text))
    private_logs.write(path(), text + "\n")
    return saved


def _folk(data) -> dict[str, dict]:
    """The people written in this, whatever state it's in."""
    people = data.get("people") if isinstance(data, dict) else None
    return {pid: d for pid, d in people.items() if _ID.fullmatch(pid) and isinstance(d, dict)} if isinstance(people, dict) else {}


def _tiers(data) -> dict[str, str]:
    return {pid: d["tier"] for pid, d in sorted(_folk(data).items()) if isinstance(d.get("tier"), str)}


def _answered_as(entry: dict):
    answers = entry.get("answers")
    return answers.get("as") if isinstance(answers, dict) else None


def _fresh_starts(data: dict, was: dict) -> tuple[dict, frozenset[str]]:
    """What's about to be saved, with every id anybody ever had kept in "used",
    and with whoever's tier changed starting over: a new folder for their notes,
    none of their old answers, and nothing on on their lines, but for what's
    answered for them in this same save. Also who that was."""
    folk, before = _folk(data), _folk(was)
    used = {x for d in (was, data) for x in _ids(d.get("used"))} | (set() if was else used_ids())
    for them in (before, folk):
        used |= set(them) | {d["notes"] for d in them.values() if isinstance(d.get("notes"), str) and _ID.fullmatch(d["notes"])}
    changed, afresh = {}, set()
    for pid, d in folk.items():
        old = before.get(pid)
        if old is None or old.get("tier") == d.get("tier") and _answered_as(old) in (None, d.get("tier")):
            continue
        name = free_id(pid, used | used_ids())
        used.add(name)
        changed[pid] = {**d, "notes": name}
        if _answered_as(d) is not None and _answered_as(d) == d.get("tier") and d["answers"] != old.get("answers"):
            afresh.add(pid)
        else:
            changed[pid].pop("answers", None)
    data = {**data, "used": sorted(used)}
    if changed:
        data["people"] = {**data["people"], **changed}
        if isinstance(data.get("lines"), dict):
            data["lines"] = {lid: {**d, "on": []} if isinstance(d, dict) and d.get("person") in set(changed) - afresh else d
                             for lid, d in data["lines"].items()}
    return data, frozenset(changed)


def free_id(like: str, taken) -> str:
    """An id like this one that isn't taken: "alex", then "alex-2"."""
    like = like if _ID.fullmatch(like) else "person"
    name, n = like, 1
    while name in taken:
        n += 1
        name = f"{like[:34].rstrip('-')}-{n}"
    return name


def used_ids() -> frozenset[str]:
    """Every id anybody here ever had, as far as anything still shows it: the
    file, the kept records and the folders in the notes. Someone new never gets
    one of these, a damaged household file or not."""
    was = raw()
    found = set(_ids(was.get("used"))) | set(_folk(was))
    with contextlib.suppress(OSError):
        for kept in private_logs.records().iterdir():
            with contextlib.suppress(OSError):
                found |= {b.name.rpartition(".")[0] for b in kept.iterdir() if "." in b.name and _BOUND.fullmatch(b.name)}
    from assistant import vault_scope         # it asks this module who's who
    return frozenset(found | set(vault_scope.names()))


def owner_before() -> str | None:
    """The owner's id while the file can't be used, from what's still written or
    their kept records, so setting up again leaves them who they were. None when
    it can't be told."""
    ids = {pid for pid, tier_ in _tiers(raw()).items() if tier_ == OWNER}
    if not ids:
        with contextlib.suppress(OSError):
            ids = {b.name.rpartition(".")[0] for kept in private_logs.records().iterdir() if kept.is_dir()
                   for b in kept.iterdir() if b.name.endswith(f".{OWNER}") and _BOUND.fullmatch(b.name)}
    return next(iter(ids)) if len(ids) == 1 else None


def _still_theirs(house, lines, changed=()):
    """The answers about the house, without those for a line that's gone, that somebody else has now, or whose person isn't
    what they were. One that makes no sense stays, so the house stays closed until the owner answers again."""
    if not (isinstance(house, dict) and isinstance(house.get("lines"), dict) and isinstance(lines, dict)):
        return house
    return {**house, "lines": {lid: d for lid, d in house["lines"].items() if isinstance(lines.get(lid), dict) and
                               lines[lid].get("person") not in changed and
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
    if here is None or what not in ITEMS:
        return False
    if here.person is None:
        return _mac_level(house, what) != OFF if what in AT_THE_MAC else what in ALWAYS_ON or what in here.on & BEFORE
    if what in CEILING:
        return False
    owners = here.person.tier == OWNER
    if here.person.tier not in ONLY_FOR.get(what, TIERS):
        return False
    if what == THE_MAP:
        from assistant import location_sharing     # it needs this module, so not at the top
        return location_sharing.asks(here.person.id)
    if what in ALWAYS_ON or what == A_CHILDS or owners and what in OWNERS_ALWAYS:
        return True
    return what in here.on and bool(owners or here.answers.given_as or what in BEFORE)


def level(line_id: str | None, what: str) -> str:
    """How far the owner's mail or calendar (CONNECTED) goes on this line: off,
    reading, or changing too."""
    if line_id == MAC:
        return mac_level(what)
    if what not in CONNECTED or not may(line_id, what):
        return OFF
    here = line(line_id)
    return CHANGE if here.tier == OWNER else getattr(here.answers, what)


def filtered(line_id: str | None) -> bool:
    """Whether what's looked up here is filtered for a child: the search, the
    pictures, the browser and any page that's read. Never on the owner's own
    line; everywhere else as the owner answered, and until they have, it is. The
    check for dangerous pages isn't this: that one's on for everybody."""
    here = line(line_id)
    return here.tier != OWNER and here.answers.filtered


def rule(line_id: str | None, which: str) -> bool:
    """Whether one of the three switches that are each person's own is on for
    this line: "ask_first", "outside_is_data" or "fresh_words". The owner's
    (choices.py) are for their own line and the Mac; anybody else's are what the
    owner answered for them, and on until they have."""
    from assistant import choices             # it brings in setup, which asks this module
    here = line(line_id)
    return choices.is_on(which) if line_id == MAC or here.tier == OWNER else getattr(here.answers, which)


def sees_plan(line_id: str | None) -> bool:
    """Whether the plan's own meters and its dollars are said here: on the owner's
    line only. Usage switched on for somebody else is their own counts."""
    return may(line_id, "usage") and tier(line_id) == OWNER


def sees_followed(line_id: str | None) -> bool:
    """Whether the teams, news and stocks the owner follows are shown here: on
    their own line and the Mac, and with somebody else once the owner has given
    them the briefing, which is made of the same."""
    return line_id == MAC or tier(line_id) == OWNER or may(line_id, "briefing")


def looks_after(house: Household, who: str, child: str) -> bool:
    """Whether this person is one of that child's grown-ups: the owner, and any
    adult the owner named for them. One who isn't an adult any more isn't one."""
    person, kid = house.people.get(who), house.people.get(child)
    if not person or not kid or kid.tier != KID:
        return False
    return person.tier == OWNER or person.tier == ADULT and who in kid.answers.grown_ups


def hears(house: Household, kind: str) -> list[Person]:
    """The other adults who hear this kind of alert, besides the owner, who hears
    them all: the ones the owner picked for it, and for an alarm every one. Never
    a child or a guest."""
    return [p for p in house.people.values()
            if p.tier == ADULT and (kind == ALARM or kind in CAN_HEAR and kind in p.answers.hears)]


def grown_ups_of(house: Household, child: str) -> list[Person]:
    return [p for p in house.people.values() if looks_after(house, p.id, child)]


def may_be_reminded(house: Household, who: str, set_by: str, personal: bool) -> bool:
    """Whether a reminder may go to this person's own phone. `set_by` is the
    binding of the line it was set from. The owner's always may, and an adult's
    unless the owner said none. A child's or a guest's only where the owner opened it,
    and only from somebody they said may: them, a grown-up who looks after that
    child, or the child. One set at the Mac could be anybody's. A `personal` one,
    for anybody but the owner, is something the owner opened too. An adult they
    haven't answered for has their own, and what the owner sets them."""
    person = house.people.get(who)
    if person is None:
        return False
    if person.tier == OWNER:
        return True
    given = person.answers
    unanswered = person.tier == ADULT and not given.given_as      # reminders are one of the plain things
    if person.tier == ADULT and not personal:
        return given.phone_reminders or unanswered
    if not unanswered and not (given.phone_reminders and (given.own_reminders or not personal)):
        return False
    pid, _, was = str(set_by or "").rpartition(".")
    setter = house.people.get(pid)
    if setter is None or setter.tier != was:      # gone, or not what they were when they set it
        return False
    by = BY_SELF if pid == who else BY_OWNER if was == OWNER else BY_GROWN_UPS if looks_after(house, pid, who) else ""
    return bool(by) if unanswered else by in given.reminded_by


# ---- what the owner answers for each person ----------------------------------------------------

def suggested(who: str) -> tuple[list[str], dict]:
    """What we'd switch on, and answer, for someone of this tier or for the Mac.
    Only a suggestion: nothing's anybody's until the owner says so. The house has
    suggestions of its own (house_rules.py)."""
    alike = {"filtered": True, "searches_a_day": 40, "log_days": 90, "mild_pictures": False, "ask_first": True,
             "outside_is_data": True, "fresh_words": True}
    if who == ADULT:
        return (["shared_lists", "web_search", "notes", "jobs", "documents", "browser", "usage", "my_day", "about_child"],
                {**alike, "filtered": False, "searches_a_day": None, "log_days": 0, "shared": CHANGE, "owners_notes": OFF,
                 "own_reminders": True, "phone_reminders": True, "reminded_by": list(MAY_REMIND), "daily_note": True,
                 "own_phone": True})
    if who == KID:                            # a phone of a child's own is never suggested: the owner reads the terms first
        return (["shared_lists", "web_search", "notes", "my_day"],
                {**alike, "mild_pictures": True, "shared": READ, "owners_notes": OFF, "grown_ups": [],
                 "grown_ups_see": list(CAN_SEE), "own_reminders": False, "phone_reminders": True,
                 "reminded_by": list(MAY_REMIND), "daily_note": True})
    return ["shared_lists", "web_search"], alike       # a guest, and the Mac


def answer(who: str, on: list[str] | None = None, then: str = "", **given) -> Household:
    """Saves the owner's answers for one person, or for the Mac (household.MAC).
    What isn't given stays as it was, or is the least it could mean. `on` is what
    their line has switched on, in place of what it had; the house, and what the
    Mac opens of the owner's, aren't answered here. `then` is what they were
    when it was asked: if they're something else by now, nothing is saved. An
    answer that makes no sense is a Problem. Only the owner at the Mac gets here."""
    for name, value in given.items():
        _need(name in _ANSWERS and (name == "searches_a_day" and value is None or _ANSWERS[name](value) is not None),
              "that isn't an answer we know")

    def new(data: dict) -> dict:
        people = data.get("people") if isinstance(data.get("people"), dict) else {}
        lines = data.get("lines") if isinstance(data.get("lines"), dict) else {}
        mac = who == MAC
        entry = lines.get(MAC) if mac else people.get(who)
        _need(isinstance(entry, dict), "nobody here by that name")
        now = MAC if mac else entry.get("tier")
        _need(now != OWNER, "the owner's own answers are their settings, not these")
        _need(then in ("", now), "the household was changed somewhere else while you were answering")
        adults = {pid for pid, tier_ in _tiers(data).items() if tier_ == ADULT}
        _need(not given.get("grown_ups") or now == KID and set(given["grown_ups"]) <= adults,
              "only an adult here can look after a child")
        stands = _answered_as(entry) == now
        entry = {**entry, "answers": {**(entry["answers"] if stands else {}), **given, "as": now}}
        lid = MAC if mac else phone_line_id(who)
        had = entry if mac else lines.get(lid)
        _need(had is None or isinstance(had, dict) and (mac or had.get("person") == who),
              "that phone's line belongs to somebody else")
        if had is not None or on is not None:
            had = had or {"person": who, "device": "their phone"}
            ours = (BEFORE if mac else frozenset(ITEMS) - CEILING) - ALWAYS_ON - {HOUSE, A_CHILDS, THE_MAP}
            was_on = had.get("on") if isinstance(had.get("on"), list) else []
            kept = [f for f in was_on if f == HOUSE or on is None and (stands or f in BEFORE)]
            lines = {**lines, lid: {**had, "on": kept + [f for f in on or () if f in ours]}}
        return {**data, "lines": lines, **({} if mac else {"people": {**people, who: entry}})}
    return change(new)


def _somebody_else(data: dict, who: str) -> dict:
    """The people written in this, once it's sure `who` is one of them and isn't the owner."""
    folk = _folk(data)
    _need(who in folk, "nobody here by that name")
    _need(folk[who].get("tier") != OWNER, "the owner can't be changed or taken off here")
    return folk


def _not_looking_after(folk: dict, who: str) -> dict:
    """These people, with this one no longer named as any child's grown-up."""
    out = {}
    for pid, d in folk.items():
        given = d.get("answers")
        if isinstance(given, dict) and isinstance(given.get("grown_ups"), list) and who in given["grown_ups"]:
            d = {**d, "answers": {**given, "grown_ups": [x for x in given["grown_ups"] if x != who]}}
        out[pid] = d
    return out


def take_off(who: str) -> Household:
    """Somebody doesn't live here any more: they, their lines and every child's
    word that they look after them go in one save. What was kept for them stays
    where it is, closed to every line, and nobody ever gets their id again. Only
    the owner at the Mac gets here (setup_people.py, which ends the rest)."""
    def without(data: dict) -> dict:
        folk = _not_looking_after(_somebody_else(data, who), who)
        folk.pop(who)
        lines = data.get("lines") if isinstance(data.get("lines"), dict) else {}
        return {**data, "people": folk,
                "lines": {lid: d for lid, d in lines.items() if not (isinstance(d, dict) and d.get("person") == who)}}
    return change(without)


def alter(who: str, name: str, called: list[str], tier_: str, then: str) -> Household:
    """Another name for somebody, or what they are. When that changes they start
    over (_fresh_starts), and look after nobody until it's answered again. `then`
    is what they were when it was asked. Only the owner at the Mac gets here."""
    _need(tier_ in TIERS and tier_ != OWNER, "there's one owner, and it isn't changed here")

    def new(data: dict) -> dict:
        folk = _somebody_else(data, who)
        was = folk[who].get("tier")
        _need(was == then, "the household was changed somewhere else while you were answering")
        folk = folk if was == tier_ else _not_looking_after(folk, who)
        return {**data, "people": {**folk, who: {**folk[who], "name": name, "called": list(called), "tier": tier_}}}
    return change(new)


def set_help(emergency: str, helpline: str) -> Household:
    """The numbers a child is given when something's wrong (family_tools.py). One left empty isn't given."""
    numbers = {k: v.strip() for k, v in (("emergency", emergency), ("helpline", helpline)) if v.strip()}
    _need(all(v.isprintable() and len(v) <= 80 for v in numbers.values()), "that number is too long, or isn't plain words")
    return change(lambda data: {**{k: v for k, v in data.items() if k != "help"}, **({"help": numbers} if numbers else {})})


# ---- the Mac -------------------------------------------------------------------------------------

def _mac_level(house: Household, what: str) -> str:
    if what not in AT_THE_MAC or not _stands(house):
        return OFF
    how_far = house.mac_use.get(what)
    return how_far if isinstance(how_far, str) and how_far in MAC_ITEMS[what] else OFF


def _stands(house: Household) -> bool:
    """Whether the owner's answer about the Mac still counts. It was given when
    these same people were listed, each what they are now: someone added, taken
    off or made a child since puts it back to closed until the owner answers
    again. One from before that was kept with it goes by who's listed."""
    given, now = house.mac_use, {p.id: p.tier for p in house.people.values()}
    return (not house.problem and isinstance(given.get("only_owner"), bool) and given.get("people") == sorted(now)
            and given.get("owner") == _owner_id(house) and given.get("tiers", now) == now)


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
    people listed change, or what one of them is)."""
    return _stands(load())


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
    """The line this person's phones use, made the first time: the owner's with
    what we recommend, anybody else's with nothing on until the owner has
    answered for them (answer; a child's is only paired once the owner has said
    it may be, phone_pair.py). All their phones share it. `on`: what the owner picked, in place of what was
    on. Only the owner at the Mac gets here: pairing, after their yes
    (phone_pair.py), and setup's phone step."""
    lid = phone_line_id(person)

    def with_it(data: dict) -> dict:
        now = _tiers(data).get(person)
        menu = (PHONE_ITEMS if now == OWNER else
                {f: False for f in ITEMS if f not in CEILING | ALWAYS_ON | {HOUSE, A_CHILDS, THE_MAP} and now in ONLY_FOR.get(f, TIERS)})
        picked = [w for w, ours in menu.items() if (ours if on is None else w in on)]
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
