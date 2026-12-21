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
   "quiet": {"from": "21:30", "to": "07:00"}}

What a line may do has two halves, and it needs both: CEILING below, in code,
says which tiers may ever have a thing; "on" in the file says whether it's
switched on there. So no edit to the file can give a child's line the owner's
mail.

Anything that doesn't make sense counts as the least it could mean. A file that
can't be read leaves nobody as the owner, every line a guest's and every switch
off, until it's mended. An unknown line, person or tier is a guest.
"""
from __future__ import annotations

import json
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
    "paid": ONLY_OWNER,                       # may ask for a paid tool; each use still needs a yes
    "settings": ONLY_OWNER,
    "upkeep": ONLY_OWNER,                     # the self-check: whether the assistant itself is working
}
ALWAYS_ON = frozenset({"reminders", "weather", "screen", "upkeep"})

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
    return Household(_words(data.get("assistant"), "the assistant's name"), data["kind"], folk,
                     {lid: _line(lid, d, folk) for lid, d in lines.items()}, quiet)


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


def save(data: dict) -> Household:
    """Checks it first, so what's on disk was always good when it was written.
    Only setup and the owner's approved changes call this."""
    text = json.dumps(data, indent=1, ensure_ascii=False)
    house = parse(json_state.strict(text))
    private_logs.write(path(), text + "\n")
    return house


# ---- the questions everything else asks ------------------------------------------------------

def line(line_id: str | None) -> Line:
    """This line, or a guest's with nothing on when nobody has it."""
    return load().lines.get(line_id or "") or Line(line_id or "", None)


def tier(line_id: str | None) -> str:
    return line(line_id).tier


def may(line_id: str | None, what: str) -> bool:
    """Whether this line has this, right now."""
    here = load().lines.get(line_id or "")
    if here is None or here.tier not in CEILING.get(what, ()):
        return False
    return what in ALWAYS_ON or what in here.on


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
