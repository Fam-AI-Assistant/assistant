# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Who may do what in the house: the owner's own answers, and keeping to them.

There's one table. For each line (the Mac, and each person's phone) and each
row of ROWS there's an answer, one of four: yes; yes, and tell me; no, and
tell me; no. Any of the four can be given for anybody. Each answer can differ
by moment: usually, at the odd hours the owner set, on a locked phone, and
while the owner is out. A moment left blank goes by the usual answer. When two
apply at once, any no beats any yes, and "tell me" in either tells. Whether
they're out comes from presence.py, and not knowing counts as out. A no for
that reason never says so: somebody could be asking to find out.

Nothing here decides for the owner. suggested() is what setup offers, and it
counts for nothing until they've said yes to it. Until a line has an answer
for something, that's closed there, and it says so. The answers are kept in
the household file ("house"), given in setup at the keyboard (setup_home.py)
and changed nowhere else. If that part of the file is damaged, the house is
closed on every line until it's answered again.

Three more answers are kept beside them, for others to go by: which of the
house's own alarms the owner is told about (ha_events.py), the speaker they
picked (home_speaker.py), and which sensors say where they are and what
they're doing (device_picture.py).

judge() is the one lookup every house tool asks, once when it's asked for
something and once more as it's sent (home_assistant.py).

Every "tell me" is an alert sent from here, by code, never left to the model.
The first goes at once; the same thing done again to it from one line within
ten minutes becomes one more alert with a count (Teller, a loop in the main
program). Changing an answer so that it opens something or tells the owner
less sends them one too, by the ways that were set before the change.

  home/told.json   {"line|thing|what was done|used": what's being counted}
"""
from __future__ import annotations

import asyncio
import contextlib
import copy
import re
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime

from assistant import alerts, device_picture, household, json_state, presence, private_logs, protected_devices as pd
from assistant.vlog import log

YES, YES_TELL, NO_TELL, NO = "yes", "yes, tell", "no, tell", "no"
ANSWERS = {YES: "yes", YES_TELL: "yes, and tell me", NO_TELL: "no, and tell me", NO: "no"}
USUAL, ODD, LOCKED, OUT = "usual", "odd", "locked", "out"
MOMENTS = {USUAL: "", ODD: "at odd hours", LOCKED: "on a locked phone", OUT: "while you're out"}
LESS, ALL, NOTHING = "less", "all", "nothing"  # what the Mac's shared screen says of an alert about the house
ODD_HOURS = ("23:00", "05:00")                # suggested
COLDEST, HOTTEST = 35, 100                    # what a limit can be at all, in °F
TRIES, WITHIN_S = 4, 30                       # the fourth try on one thing in half a minute
TOGETHER_S, TELL_EVERY_S = 600, 20


@dataclass(frozen=True)
class Row:
    title: str                                # on its card
    can: str                                  # "who may ... from here"
    needs: frozenset                          # the kinds of thing it's about: with none of them in the house it isn't asked
    risk: str = ""                            # on its card, at the Mac
    risk_phone: str = ""                      # and for somebody's phone


_OPENS = "Anyone in the room can open it, a visitor included."
_OPENS_PHONE = "Whoever holds that phone, unlocked, can open it."
_PLAIN = frozenset({pd.LIGHT, pd.FAN, pd.SWITCH, pd.BLIND})
_IN = frozenset({pd.LOCK, *pd.WAYS})
ROWS = {
    "everyday": Row("Lights, fans, switches and blinds", "work the lights, fans, switches and blinds", _PLAIN),
    "temperature": Row("The thermostat's temperature", "set the temperature", frozenset({pd.THERMOSTAT})),
    "mode": Row("The thermostat's mode: heat, cool, off", "change the thermostat's mode", frozenset({pd.THERMOSTAT}),
                "Off in winter can freeze the pipes.", "Off in winter can freeze the pipes."),
    "secure": Row("Lock a lock, or close a way in", "lock or close anything", _IN,
                  "With no, they can't ask it to lock up. The lock itself still works.",
                  "With no, they can't ask it to lock up. The lock itself still works."),
    "unlock": Row("Unlock a lock", "unlock a lock", frozenset({pd.LOCK}),
                  "Anyone in the room can unlock it, a visitor included. With no, a key and the lock itself still work.",
                  "Whoever holds that phone, unlocked, can unlock it. With no, a key and the lock itself still work."),
    "garage": Row("Open a garage door", "open a garage door", frozenset({pd.GARAGE}), _OPENS, _OPENS_PHONE),
    "gate": Row("Open a gate", "open a gate", frozenset({pd.GATE}), _OPENS, _OPENS_PHONE),
    "door": Row("Open another door, or a motorized window", "open a door or a window", frozenset({pd.DOOR}), _OPENS, _OPENS_PHONE),
    "ask_house": Row("Ask what's on, locked or open", "ask what's on, locked or open", _PLAIN | _IN | {pd.THERMOSTAT},
                     "Anyone in the room can hear whether a door is unlocked."),
    "ask_guard": Row("Ask whether the cameras or the alarm are on", "ask about the cameras or the alarm", pd.GUARDED,
                     "Anyone in the room can hear whether the alarm is on."),
    "camera": Row("Change a camera in any way", "change a camera", frozenset({pd.CAMERA}),
                  "Anyone in the room could turn a camera off.", "Whoever holds that phone, unlocked, could turn a camera off."),
    "arm": Row("Arm the alarm", "arm the alarm", frozenset({pd.ALARM})),
    "disarm": Row("Disarm the alarm, or quiet a siren", "disarm the alarm or quiet a siren",
                  frozenset({pd.ALARM, pd.SIREN, pd.GUARD}),
                  "Somebody who got into the house could tell the Mac to disarm it.",
                  "Whoever holds that phone, unlocked, could disarm it."),
    "alarm": Row("Set off the alarm or a siren", "set off the alarm", frozenset({pd.ALARM, pd.SIREN}),
                 "A mistake, or a child, could bring the police.", "A mistake, or a child, could bring the police."),
}


def rows_for(kinds, do: str) -> list[str]:
    """Every row that has to be yes for this to be done to a thing of these kinds."""
    out = set()
    for kind in kinds:
        if do == "look":
            out.add("ask_guard" if kind in pd.GUARDED else "ask_house")
        elif kind in _PLAIN:
            out.add("everyday")
        elif kind == pd.THERMOSTAT:
            out.add("mode" if do == "mode" else "temperature")
        elif kind == pd.LOCK:
            out.add("secure" if do == "lock" else "unlock")
        elif kind in pd.WAYS:                 # for a switch the owner put back in as a way in, on and off both count as opening it
            out.add("secure" if do == "close" else kind)
        elif kind == pd.CAMERA:
            out.add("camera")
        elif kind == pd.GUARD:
            out.add("disarm")
        elif kind == pd.SIREN:
            out.add("alarm" if do == "on" else "disarm")
        else:
            out.add({"arm": "arm", "disarm": "disarm"}.get(do, "alarm"))
    return sorted(out, key=list(ROWS).index)


def rows_here(kinds) -> list[str]:
    """The rows a house with these kinds of thing in it is asked about."""
    return [row for row, r in ROWS.items() if r.needs & set(kinds)]


def suggested(who: str) -> dict:
    """What we'd answer for a person of this tier, or for household.MAC. Only a
    suggestion: {"answers", "limits", "often", "check"}, with every row in it.
    Nothing is suggested to differ while they're out: that's theirs to add."""
    grown, mac = who in (household.OWNER, household.ADULT), who == household.MAC
    later = {} if mac else {LOCKED: NO}
    opening = {USUAL: YES, **({} if grown else {ODD: YES_TELL}), **later}
    guarding = {USUAL: YES, **later} if grown else {USUAL: NO_TELL}
    limits = {USUAL: [50, 90], LOCKED: [62, 78]} if grown else {USUAL: [62, 78]}
    return {"answers": {
        "everyday": {USUAL: YES}, "temperature": {USUAL: YES}, "mode": {USUAL: NO},
        "secure": {USUAL: YES, **({} if grown else {ODD: YES_TELL})},
        **{row: dict(opening) for row in ("unlock", "garage", "gate", "door")},
        "ask_house": {USUAL: YES, **later}, "ask_guard": {USUAL: YES, **later},
        **{row: dict(guarding) for row in ("camera", "arm", "disarm")}, "alarm": {USUAL: NO}},
        "limits": limits, "often": not grown, "check": False}


# ---- the answers as they're written ------------------------------------------------------------------

@dataclass(frozen=True)
class Rules:
    odd: tuple = ODD_HOURS
    screen: str = LESS
    back: dict = field(default_factory=dict)  # {which: how it's treated}: what the owner put back in
    lines: dict = field(default_factory=dict)
    damaged: bool = False
    alarms: dict | None = None                # {"on", "left": the ones they left out}, or None: not answered yet
    speaker: dict | None = None               # {"which", "voice", "name", "heard": the day they heard it, or ""}
    you: dict = field(default_factory=dict)   # {one of device_picture.WHATS: which sensor says it}


_CLOCK = re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d")


def _line_ok(d) -> bool:
    if not isinstance(d, dict) or not isinstance(d.get("who"), str) or not isinstance(d.get("answers"), dict):
        return False
    answers = all(row in ROWS and isinstance(by, dict) and USUAL in by and all(m in MOMENTS and a in ANSWERS for m, a in by.items())
                  for row, by in d["answers"].items())
    limits = d.get("limits", {})
    return (answers and isinstance(limits, dict) and all(m in MOMENTS and _limits_ok(v) for m, v in limits.items())
            and all(isinstance(d.get(k, False), bool) for k in ("often", "check"))
            and isinstance(d.get("people", []), list))


def _limits_ok(v) -> bool:
    return (isinstance(v, list) and len(v) == 2 and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in v)
            and COLDEST <= v[0] <= v[1] <= HOTTEST)


def _is_id(x, *domains: str) -> bool:
    return isinstance(x, str) and bool(pd.ID.fullmatch(x)) and (not domains or x.partition(".")[0] in domains)


def _extras_ok(raw: dict) -> bool:
    alarms, one, you = raw.get("alarms"), raw.get("speaker"), raw.get("you", {})
    return ((alarms is None or isinstance(alarms, dict) and isinstance(alarms.get("on"), bool) and isinstance(alarms.get("left", []), list)
             and all(map(_is_id, alarms.get("left", []))))
            and (one is None or isinstance(one, dict) and _is_id(one.get("which"), "media_player") and _is_id(one.get("voice"), "tts")
                 and isinstance(one.get("name"), str) and isinstance(one.get("heard", ""), str))
            and isinstance(you, dict) and all(k in device_picture.WHATS and _is_id(v) for k, v in you.items()))


def parse(raw) -> Rules:
    """The answers in this. All of them or none: what doesn't make sense closes the house."""
    if raw is None:
        return Rules()
    try:
        ok = (isinstance(raw, dict) and isinstance(raw.get("lines"), dict) and all(_line_ok(d) for d in raw["lines"].values())
              and isinstance(raw.get("back", {}), dict)
              and all(pd.ID.fullmatch(k) and v in pd.PUT_BACK for k, v in raw.get("back", {}).items())
              and raw.get("screen", LESS) in (LESS, ALL, NOTHING)
              and isinstance(raw.get("odd", list(ODD_HOURS)), list) and len(raw.get("odd", ODD_HOURS)) == 2
              and all(_CLOCK.fullmatch(t) for t in raw.get("odd", ODD_HOURS)) and _extras_ok(raw))
    except TypeError:                         # something in it isn't even the right kind of thing
        ok = False
    if not ok:
        return Rules(damaged=True)
    return Rules(tuple(raw.get("odd", ODD_HOURS)), raw.get("screen", LESS), dict(raw.get("back", {})), dict(raw["lines"]),
                 alarms=raw.get("alarms"), speaker=raw.get("speaker"), you=dict(raw.get("you", {})))


def read() -> Rules:
    return parse(household.load().house)


def back() -> dict:
    return read().back


def _whose(line: str | None) -> str:
    person = household.line(line).person
    return person.id if person else ""


def _of(rules: Rules, line: str | None) -> dict | None:
    got = rules.lines.get(line or "")
    return got if got is not None and got["who"] == _whose(line) else None


def answered(line: str | None) -> bool:
    return _of(read(), line) is not None


def missing(line: str | None, kinds) -> list[str]:
    """The rows this house needs that haven't been answered for this line."""
    mine = _of(read(), line)
    return [row for row in rows_here(kinds) if mine is None or row not in mine["answers"]]


def others_at_the_mac() -> bool:
    """Somebody joined or left the household since the Mac's answers were given. They still count until the owner has seen them again."""
    mine, house = read().lines.get(household.MAC), household.load()
    return mine is not None and household.may(household.MAC, "house") and mine.get("people", []) != sorted(house.people)


# ---- the one lookup ---------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Verdict:
    ok: bool
    tell: bool = False
    row: str = ""                             # the one that decided it
    why: str = ""                             # to say, when it isn't ok
    locked: bool = False                      # it's only no because the phone is locked


def is_odd(rules: Rules, now: datetime | None = None) -> bool:
    start, end = rules.odd
    t = f"{now or datetime.now():%H:%M}"
    return start <= t < end if start <= end else t >= start or t < end


def _moments(rules: Rules, locked: bool, now: datetime | None, by: dict) -> list[str]:
    """Which moments it is for this answer. Being out is one only where they answered for that, so it's asked only then."""
    out = OUT in by and presence.counts_as_out()
    return [m for m, on in ((ODD, is_odd(rules, now)), (LOCKED, locked), (OUT, out)) if on] or [USUAL]


def _combined(by: dict, moments: list[str]) -> tuple[bool, bool]:
    said = [by.get(m, by[USUAL]) for m in moments]
    return all(a in (YES, YES_TELL) for a in said), any(a in (YES_TELL, NO_TELL) for a in said)


def owners_name() -> str:
    owner = household.owner()
    return (owner.called[0] if owner.called else owner.name) if owner else "The owner"


def _own(line: str | None) -> bool:
    return household.tier(line) == household.OWNER and not household.shared(line)


def judge(line: str | None, kinds, do: str, *, locked: bool = False, now: datetime | None = None) -> Verdict:
    """Whether this may be done from this line right now, by the owner's
    answers, and whether they're told."""
    rules, me = read(), "You haven't" if _own(line) else f"{owners_name()} hasn't"
    here = "at this Mac" if line == household.MAC else "on this phone"
    if not household.may(line, "house"):
        return Verdict(False, why="The house can't be worked from here.")
    mine = _of(rules, line)
    if rules.damaged:
        return Verdict(False, why="The answers about who may do what in the house can't be read, so all of it is closed until "
                                  "they're answered again in setup.")
    if mine is None:
        return Verdict(False, why=f"{me} set up the house for this {'Mac' if line == household.MAC else 'phone'} yet, so nothing in it "
                                  "can be worked from here.")
    rows = rows_for(kinds, do)
    if not rows:
        return Verdict(False, why="That can't be done from here.")
    tell = False
    for row in rows:
        by = mine["answers"].get(row)
        if by is None:
            return Verdict(False, row=row, why=f"{me} said yet who may {ROWS[row].can} {here}, so it's closed.")
        when = _moments(rules, locked, now, by)
        ok, told = _combined(by, when)
        tell = tell or told
        if not ok:
            only_locked = locked and _combined(by, [m for m in when if m != LOCKED] or [USUAL])[0]
            told = told or any(_combined(b, _moments(rules, locked, now, b))[1] for r in rows if (b := mine["answers"].get(r)))
            if only_locked:
                return Verdict(False, told, row, "That needs the phone unlocked.", True)
            at = ("" if not _combined(by, [USUAL])[0] else " at this hour" if ODD in when and not _combined(by, [ODD])[0]
                  else " right now")          # which is all that's said when it's because the owner is out
            return Verdict(False, told, row, f"The owner's answer{at} is no: nobody may {ROWS[row].can} {here}{at}." if not _own(line) else
                           f"Your own answer in setup{at} is no: {ROWS[row].can}.")
    return Verdict(True, tell, rows[0])


def limits(line: str | None, *, locked: bool = False, now: datetime | None = None) -> tuple[float, float] | None:
    """How low and how high the temperature may be set from here right now, in °F. None if nobody has said."""
    rules = read()
    mine = _of(rules, line)
    by = mine.get("limits", {}) if mine else {}
    if USUAL not in by:
        return None
    said = [by.get(m, by[USUAL]) for m in _moments(rules, locked, now, by)]
    return max(x[0] for x in said), min(x[1] for x in said)


def always_check(line: str | None) -> bool:
    """The owner's switch: ask before every unlock and opening, even when they asked plainly."""
    mine = _of(read(), line)
    return bool(mine and mine.get("check"))


_tries: dict[tuple, deque] = {}
_lock = threading.Lock()


def too_often(line: str | None, thing: str, do: str, now: float | None = None) -> bool:
    """The fourth try on one thing in half a minute, where the owner has that
    on. Locking and closing are never counted."""
    mine = _of(read(), line)
    if not (mine and mine.get("often")) or do in ("lock", "close", "look"):
        return False
    now = time.monotonic() if now is None else now
    with _lock:
        tries = _tries.setdefault((line, thing), deque())
        while tries and now - tries[0] > WITHIN_S:
            tries.popleft()
        tries.append(now)
        return len(tries) >= TRIES


# ---- changing them -------------------------------------------------------------------------------------------

def looser(now: str, was: str) -> bool:
    """Whether `now` lets more happen than `was`, or tells the owner less."""
    may, told = (YES, YES_TELL), (YES_TELL, NO_TELL)
    return now in may and was not in may or was in told and now not in told


def _loosened(was: Rules, now: Rules) -> list[str]:
    """What a change opened or made quieter, in words. What's answered for the first time isn't a change."""
    out = []
    for lid, new in now.lines.items():
        old = was.lines.get(lid)
        if old is None or old["who"] != new["who"]:
            continue
        here = "at the Mac" if lid == household.MAC else f"on {household.speaker(lid)}'s phone"
        for row in ROWS:
            a, b = old["answers"].get(row), new["answers"].get(row)
            if a and b:
                out += [" ".join(x for x in (ROWS[row].title, here, MOMENTS[m]) if x) + f": {ANSWERS[b.get(m, b[USUAL])]}"
                        for m in MOMENTS if (m == USUAL or m in a or m in b) and looser(b.get(m, b[USUAL]), a.get(m, a[USUAL]))]
        a, b = old.get("limits", {}), new.get("limits", {})
        if USUAL in a and USUAL in b and any(b.get(m, b[USUAL])[0] < a.get(m, a[USUAL])[0] or b.get(m, b[USUAL])[1] > a.get(m, a[USUAL])[1]
                                             for m in MOMENTS):
            out.append(f"How far the temperature may go {here}")
        if old.get("often") and not new.get("often"):
            out.append(f"The same thing over and over {here}: no longer refused")
        if old.get("check") and not new.get("check"):
            out.append(f"Checking before every unlock or opening {here}: off")
    if was.lines and was.odd != now.odd:
        out.append(f"The odd hours: {now.odd[0]} to {now.odd[1]}")
    if was.lines and was.screen != now.screen:
        out.append("What the Mac's screen says about the house")
    if was.lines and any(was.back.get(k) != v for k, v in now.back.items()):
        out.append("A switch or light that had been left out was put back in")
    if was.alarms and was.alarms["on"]:
        if not (now.alarms and now.alarms["on"]):
            out.append("Smoke, gas and water alarms, and the house's own alarm going off: you're no longer told")
        elif set(now.alarms.get("left", [])) - set(was.alarms.get("left", [])):
            out.append("One of the house's alarms: you're no longer told")
    if was.you.get(device_picture.WHERE) != now.you.get(device_picture.WHERE) and any(
            OUT in by for d in was.lines.values() for by in (*d["answers"].values(), d.get("limits", {}))):
        out.append("Which sensor says you're out")
    return out


def save(change) -> Rules:
    """The owner's new answers, from setup: `change(dict)` gives what they are
    now, out of what they were. Raises ValueError if they don't make sense."""
    kept = {}

    def made(raw):
        kept["was"] = parse(raw)
        new = change({"lines": {}} if raw is None or kept["was"].damaged else copy.deepcopy(raw))
        kept["now"] = parse(new)
        if kept["now"].damaged:
            raise ValueError("those answers don't make sense")
        return new
    household.change(lambda data: data, house=made)
    more = _loosened(kept["was"], kept["now"])
    if more:
        _send("Your house answers changed", "This was opened up, or tells you less than it did: " + "; ".join(more)
              + ". If that wasn't you, somebody else was at the Mac's keyboard. Change it back in setup, Home Assistant.",
              kept["was"].screen, "An answer about the house was changed.")
    return kept["now"]


# ---- telling the owner ------------------------------------------------------------------------------------------

def _send(title: str, text: str, screen: str, on_the_mac: str, who: str | None = None) -> None:
    """By every way the owner has, in a thread, since an email can take a while.
    `who` did it, for how the house was used: another adult who hears of that
    needn't hear of their own."""
    elsewhere = bool(alerts.owners_phone_lines()) or alerts.email_chosen()
    threading.Thread(target=alerts.owner, args=(title, text), name="house-alert", kwargs={
        "security": True, "on_screen": None if screen == ALL else on_the_mac,
        "not_on_the_mac": screen == NOTHING and elsewhere,
        **({} if who is None else {"kind": household.HOUSE_USE, "but": who})}).start()


def _place(line: str | None) -> str:
    return "the Mac" if line == household.MAC else f"{household.speaker(line)}'s phone"


def tell(line: str | None, thing: str, name: str, did: str, used: bool, now: float | None = None) -> None:
    """The alert behind a "tell me". `did` is what was done or asked, in words
    ("unlocked"). Never raises, and never holds up what it's about for long."""
    now, person = time.time() if now is None else now, household.line(line).person
    who = person.id if person else ""
    key, over = f"{line}|{thing}|{did}|{'used' if used else 'refused'}", None      # an unlock is never counted in with a lock
    try:
        with _told() as told:
            had = told.get(key)
            if isinstance(had, dict) and 0 <= now - had["at"] < TOGETHER_S:
                told[key] = {**had, "more": had["more"] + 1, "last": now}
                return
            over = had                        # its ten minutes ran out and Teller hasn't come by yet
            told[key] = {"at": now, "more": 0, "last": now, "name": name, "did": did, "place": _place(line), "used": used,
                         "who": who}
    except (OSError, KeyError, TypeError, ValueError) as e:
        log(f"[house] an alert wasn't counted ({type(e).__name__}); it's sent all the same")
    with contextlib.suppress(Exception):
        _count_out(over)
    try:
        at = f"{datetime.fromtimestamp(now):%-I:%M %p}"
        _send("Your house", f"{name} was {did} from {_place(line)} at {at}." if used else
              f"Somebody on {_place(line)} asked to have {name} {did} at {at}. It was refused, as you answered in setup.", read().screen,
              "Something in the house was used." if used else "Something about the house was refused.", who)
    except Exception as e:
        log(f"[house] an alert about the house didn't go ({type(e).__name__})")


@contextlib.contextmanager
def _told():
    f = private_logs.HOME / "home" / "told.json"
    with _lock:
        got = json_state.read(f, {})
        told = dict(got) if isinstance(got, dict) else {}
        yield told
        json_state.write(f, told)


def _count_out(had) -> None:
    more = had.get("more") if isinstance(had, dict) else 0
    if not isinstance(more, int) or more < 1:
        return
    used = had.get("used") is True
    times, at = "once more" if more == 1 else f"{more} more times", f"{datetime.fromtimestamp(had['last']):%-I:%M %p}"
    _send("Your house", f"{had.get('name')} was {had.get('did')} {times} from {had.get('place')}, the last at {at}." if used else
          f"Somebody on {had.get('place')} asked {times} to have {had.get('name')} {had.get('did')}, the last at {at}. It was refused.", read().screen,
          "Something in the house was used again." if used else "Something about the house was refused again.", str(had.get("who") or ""))


class Teller:
    """Sends the count of what came again within ten minutes of an alert."""

    def once(self, now: float | None = None) -> None:
        now = time.time() if now is None else now
        if not (private_logs.HOME / "home" / "told.json").exists():
            return
        over = []
        with _told() as told:
            for key, had in list(told.items()):
                if not isinstance(had, dict) or not isinstance(had.get("at"), (int, float)) or not 0 <= now - had["at"] < TOGETHER_S:
                    over.append(told.pop(key))
        for had in over:                      # only once it's saved that they're counted, or a full disk would send them again and again
            with contextlib.suppress(KeyError, TypeError, ValueError):
                _count_out(had)

    async def run(self, stop: asyncio.Event, every_s: float = TELL_EVERY_S) -> None:
        while not stop.is_set():
            try:
                await asyncio.to_thread(self.once)
            except Exception as e:
                log(f"[house] the alerts weren't counted ({type(e).__name__})")
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(stop.wait(), every_s)


# ---- saying them back ----------------------------------------------------------------------------------------------

def phrase(by: dict) -> str:
    """One answer, with the moments it differs: "yes (on a locked phone: no)"."""
    also = "; ".join(f"{MOMENTS[m]}: {ANSWERS[by[m]]}" for m in MOMENTS if m != USUAL and m in by and by[m] != by[USUAL])
    return ANSWERS[by[USUAL]] + (f" ({also})" if also else "")


def _degrees(f: float) -> str:
    return f"{f:g} °F"


def listed(answers: dict, far: dict, show=_degrees) -> str:
    """Answers in words, the same ones said together. `show` puts a temperature in the home's own unit."""
    said: dict[str, list[str]] = {}
    for row in ROWS:
        if row in answers:
            said.setdefault(phrase(answers[row]), []).append(ROWS[row].title)
    out = [f"{'; '.join(titles)}: {how}." for how, titles in said.items()]
    if USUAL in far and "temperature" in answers:
        out.append("The temperature stays between " + ", and ".join(
            f"{MOMENTS[m]} between {show(far[m][0])} and {show(far[m][1])}".replace(" between", "", m == USUAL).strip()
            for m in MOMENTS if m in far) + ".")
    return " ".join(out)


def in_words(line: str, show=_degrees) -> str:
    """What this line may do, for the owner to hear or see."""
    rules, mine = read(), _of(read(), line)
    where = "At the Mac" if line == household.MAC else f"On {household.speaker(line)}'s phone"
    if not household.may(line, "house"):
        return f"{where}: the house is off."
    if rules.damaged or mine is None:
        return f"{where}: nothing in the house, until it's answered in setup."
    return f"{where}: {listed(mine['answers'], mine.get('limits', {}), show)}"
