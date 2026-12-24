# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The family map: being told that somebody got somewhere, or left.

None is on until a person asks for it, one at a time: one person, one place,
coming or going.

  * About a child: only the grown-ups who look after them can ask, and the
    child's own app lists them.
  * About a grown-up: it's off until that grown-up says yes to that very one on
    their own phone, in a statement it signs. They can end it there too, and
    then it just shows as off to whoever asked.
  * To a child: never.

These come by themselves, to a child's grown-ups who are on the map: the
child's phone began or stopped sharing, had location switched off for the app,
is low on battery away from home, or hasn't been heard from in a day. "Location
was switched off" is only said when the phone itself said so. A phone that's
only quiet is never said to have stopped.

What an alert says stays in the location folder and reaches the app over the
map's own route. Messages, a push and an email only ever get FIXED, and never go
through alerts.owner: a message's words are put in front of the model, kept for
weeks and backed up, and the owner's alerts show on the Mac.

When a child has said which grown-up they're afraid of (family_tools.py), every
alert here about that child is held back from that one for thirty days. When it
couldn't be made out who, from all of them for a day. The dot isn't hidden, since
a child gone from the map would tell them something's going on. Nothing else
here says that anything is held back, or since when: not setup, not the
self-check, not the wall check.

  alerts/rules.json     [{"id", "by": who's told, "about", "place", "when":
                        "came" or "left", "asked": when, "yes": a grown-up's
                        signed statement, "no": they said no or ended it,
                        "hidden": whoever asked took it off}]
  alerts/notices.json   what says nothing of where anybody was: {"id", "at",
                        "to", "about", "kind", "text", "sent", "seen"}
  alerts/watch.json     what each child's phone was doing at the last look
  kept/<person>/told.json   the same as notices.json, for what does say where
                        they were. It's with the rest that's kept about them,
                        so one delete takes it too
  held.json             {"<child>": {"<grown-up>": until when}}

What a yes to one signs is ALERT_SIGNS and this, as JSON: {"alert": its "mark"
from listing(), "me": who and which phone, as the card has it, "at"}.
"""
from __future__ import annotations

import json
import secrets
import threading
from typing import NamedTuple

from assistant import alerts, apns, devices, household, json_state, location, location_sharing as sharing, messages, packets
from assistant.household import ADULT, GUEST, KID, OWNER
from assistant.vlog import log

FIXED, FIXED_MORE = "There's something on the family map.", "Open the map in the app to see it."
TAG = "family-map"
ALERT_SIGNS = "assistant-map-alert-1\n"       # so a yes to the map can't stand for one of these, or the other way round
CAME, LEFT = "came", "left"
ON, WAITING, OFF = "on", "waiting", "off"
EACH_MOST = 20                                # how many one person can have on
LATE_S = 3600                                 # news older than this when it gets here isn't told
AGAIN_S = 900                                 # going in and out at a place's edge is told once in this long
WHERE_S = 86400                               # how long what says where somebody was is kept
NOTICE_S = 7 * 86400                          # and what doesn't
LOW, FINE = 20, 30                            # battery, in percent
VERY_LOW = 10
QUIET_S = 86400                               # a child's phone silent this long is told
AWAKE_S, GAP_S = 2 * 3600, 900                # but not until the Mac has been up this long since it last wasn't looking
ASK_AGAIN_S, ASKS_MOST = 7 * 86400, 6          # one person tells another of the same one once in this long, and of so many at most
HELD_S, UNSURE_S = 30 * 86400, 86400
ANY = "?"                                     # in held.json: it couldn't be made out who
HOME = "home"
_SENDING = threading.Lock()


# ---- the files ----------------------------------------------------------------------------------------------

def rules_path():
    return sharing.folder() / "alerts" / "rules.json"


def _notices_path():
    return sharing.folder() / "alerts" / "notices.json"


def _watch_path():
    return sharing.folder() / "alerts" / "watch.json"


def _told_path(person: str):
    return sharing.kept(person) / "told.json"


def _held_path():
    return sharing.folder() / "held.json"


def _rules() -> list[dict]:
    """Every alert that was asked for. json_state.Unreadable when they're lost."""
    return [r for r in json_state.load_list(rules_path()) if all(isinstance(r.get(k), str) for k in ("id", "by", "about", "place"))
            and r.get("when") in (CAME, LEFT)]


def _some_rules() -> list[dict]:
    """The same, or none while they can't be read. reminders.py tells the owner the list is damaged."""
    try:
        return _rules()
    except json_state.Unreadable:
        return []


def _rows(path) -> list[dict]:
    got = json_state.read(path, [])
    return [r for r in got if isinstance(r, dict) and all(isinstance(r.get(k), str) for k in ("id", "to", "about", "kind", "text"))
            and location._number(r.get("at"), 0, 1e12) is not None] if isinstance(got, list) else []


def _dict(path) -> dict:
    got = json_state.read(path, {})
    return got if isinstance(got, dict) else {}


# ---- a child who's afraid of one of them ---------------------------------------------------------------------

def hold_back(child: str, who, unsure: bool, at: float) -> None:
    """From now on nothing here about this child goes to these grown-ups. Kept
    whether or not there's a map, which may be turned on later. OSError if it can't be."""
    with sharing.held():
        kept = _held_now()
        if kept is None:                      # it can't say about whom any more, so it's everybody's
            kept = {p.id: {ANY: at + HELD_S} for p in household.load().people.values() if p.tier == KID}
        mine = {**(kept.get(child) if isinstance(kept.get(child), dict) else {}), **{w: at + HELD_S for w in who}}
        if unsure:
            mine[ANY] = max(mine.get(ANY, 0), at + UNSURE_S)
        elif mine.get(ANY, 0) <= at + UNSURE_S:
            mine.pop(ANY, None)
        json_state.write(_held_path(), {**kept, child: mine})
    if not sharing.house().on:                # turning the map on does this, and it may never have been
        try:
            sharing._out_of_time_machine()
        except (sharing.CantTurnOn, OSError):
            log("[map] the map's folder couldn't be left out of Time Machine")


def held_from(child: str, who: str, at: float) -> bool:
    """Whether alerts about this child are held back from this grown-up. A
    file that's there and can't be read may say so about anybody."""
    kept = _held_now()
    return kept is None or any(at < kept.get(child, {}).get(k, 0) for k in (who, ANY))


def _held_now() -> dict[str, dict[str, float]] | None:
    """What's in held.json. {} when there's none, None when it can't be read."""
    f = _held_path()
    try:
        got = json_state.strict(f.read_text(encoding="utf-8")) if f.exists() else {}
        ok = all(location._number(t, 0, 1e12) is not None for who in got.values() for t in who.values())
        return got if ok else None
    except (OSError, ValueError, TypeError, AttributeError, RecursionError):
        return None


def still_seen_by(child: str, who, at: float | None = None) -> list[str] | None:
    """Which of these can see where this child's phone is. None: it can't be told just now."""
    try:
        if not sharing.folder().exists():
            return []
        now = sharing.Now(at)
        return None if now.damaged else [w for w in who if now.sees(w, child)]
    except (OSError, ValueError):
        return None


# ---- who may be told what ---------------------------------------------------------------------------------------

def _grown_ups(now: sharing.Now, child: str) -> list[household.Person]:
    """This child's grown-ups who are on the map themselves."""
    return [p for p in household.grown_ups_of(now.home, child) if now.yes.get(p.id)]


def mark(now: sharing.Now, rule: dict) -> str:
    """What a yes to this one stands for: who's told, about whom, which place, and which way."""
    by = now.home.people[rule["by"]]
    return sharing._short("alert", rule["id"], by.id, sharing.stamp(by), rule["about"], rule["place"], rule["when"])


def _signed(now: sharing.Now, rule: dict, given) -> dict | None:
    """A statement of theirs about this very alert, from the phone their own sharing is on. Else None."""
    yes = now.yes.get(rule["about"])
    phone = now.phones.get(yes.phone) if yes else None
    try:
        text = given["said"]
        d = json_state.strict(text) if isinstance(text, str) and len(text) <= 1000 else None
        if phone is None or not isinstance(d, dict) or set(d) != {"alert", "me", "at"} or type(d["at"]) is not int:
            return None
        ok = d["alert"] == mark(now, rule) and d["me"] == now.me(phone) and devices.signed(
            phone.key, given.get("signature"), (ALERT_SIGNS + text).encode())
        return d if ok else None
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return None


def state(now: sharing.Now, rule: dict) -> str:
    """on, waiting for their yes, or off."""
    by, about = now.home.people.get(rule["by"]), now.home.people.get(rule["about"])
    if by is None or about is None or by.tier not in (OWNER, ADULT) or by == about or not now.sees(by.id, about.id):
        return OFF
    if about.tier == KID:
        return ON if household.looks_after(now.home, by.id, about.id) else OFF
    if rule.get("no"):
        return OFF
    d = _signed(now, rule, rule.get("yes"))
    began = now.said[about.id].get("began")
    return ON if d and d["at"] >= max(began if type(began) is int else now.yes[about.id].at, now.since(by.id, about.id)) else WAITING


def standing(now: sharing.Now) -> list[dict]:
    """The ones that would be told right now."""
    return [r for r in _some_rules() if not r.get("hidden") and state(now, r) == ON]


# ---- asking for one, and answering ---------------------------------------------------------------------------------

def _on_the_map(now: sharing.Now, phone) -> household.Person:
    if not now.looks(phone):
        raise sharing.No("not offered")
    return now.home.people[phone.person]


def add(phone, about, place, when, at: float | None = None) -> None:
    """Somebody asks to be told. sharing.No says why not."""
    with sharing.held():
        now = sharing.Now(at)
        me, them = _on_the_map(now, phone), now.home.people.get(about) if isinstance(about, str) else None
        if me.tier not in (OWNER, ADULT):
            raise sharing.No("not offered")
        if them is None or them == me or when not in (CAME, LEFT) or not any(p["id"] == place for p in location.places()):
            raise sharing.No("made no sense")
        if not now.sees(me.id, them.id) or them.tier == KID and not household.looks_after(now.home, me.id, them.id):
            raise sharing.No("not yours")
        rules = _rules()
        one = next((r for r in rules if (r["by"], r["about"], r["place"], r["when"]) == (me.id, them.id, place, when)), None)
        if one and not one.get("hidden"):
            return
        if sum(r["by"] == me.id and not r.get("hidden") for r in rules) >= EACH_MOST:
            raise sharing.No("full")
        if one is None:
            one = {"id": secrets.token_hex(8), "by": me.id, "about": them.id, "place": place, "when": when}
            rules.append(one)
        one.pop("hidden", None)
        if them.tier in (ADULT, OWNER):
            theirs = [r for r in rules if (r["by"], r["about"]) == (me.id, them.id) and _lately(r, now.at)]
            if not one.get("no") and one not in theirs and len(theirs) < ASKS_MOST:
                one["asked"] = now.at         # they aren't nagged: taken off and asked again, it only shows in their list
                name = next(p["name"] for p in location.places() if p["id"] == place)
                _note(now, _notices_path(), "ask", me.id, [them.id], f"{me.name} asks to be told when you "
                      f"{'get to' if when == CAME else 'leave'} {name}. It's off unless you say yes to it here.")
        json_state.save_list(rules_path(), rules)


def _lately(rule: dict, at: float) -> bool:
    """Whether whoever it's about was told of this one not long ago."""
    asked = location._number(rule.get("asked"), 0, 1e12)
    return asked is not None and at - asked < ASK_AGAIN_S


def agree(phone, rule, said, signature, at: float | None = None) -> None:
    """A grown-up says yes to one about themselves, from the phone their sharing is on."""
    with sharing.held():
        now, rules = sharing.Now(at), _rules()
        me = _on_the_map(now, phone)
        one = next((r for r in rules if r["id"] == rule and r["about"] == me.id and not r.get("hidden")), None)
        if one is None or me.tier == KID or not now.sees(one["by"], me.id):
            raise sharing.No("not offered")
        given = {"said": said, "signature": signature}
        d = _signed(now, one, given)
        if d is None or now.yes[me.id].phone != phone.id:
            raise sharing.No("not signed")
        if abs(now.at - d["at"]) > sharing.CLOCK_S or type(one.get("ended")) is int and d["at"] <= one["ended"]:
            raise sharing.No("too old")
        one["yes"] = given
        one.pop("no", None)
        json_state.save_list(rules_path(), rules)


def end(phone, rule, at: float | None = None) -> bool:
    """Ends one: whoever asked for it, or a grown-up it's about. Any phone of
    theirs can. False when it isn't theirs to end."""
    with sharing.held():
        now, rules = sharing.Now(at), _rules()
        one = next((r for r in rules if r["id"] == rule), None)
        if one is None:
            return True
        about, mine = now.home.people.get(one["about"]), one["by"] == phone.person
        if not sharing._is_theirs(phone) or not mine and (one["about"] != phone.person or about is None or about.tier == KID):
            return False
        one.pop("yes", None)
        one["ended"] = int(now.at)            # a yes signed before this that got held up on the way doesn't undo it
        if not mine:
            one["no"] = True
            rows = _rows(_told_path(phone.person))       # nor is what it had already said kept, told or not
            if len(keep := [r for r in rows if r.get("rule") != one["id"]]) != len(rows):
                json_state.write(_told_path(phone.person), keep)
        elif about is None or about.tier == KID:
            rules.remove(one)
        else:
            one["hidden"] = True
        json_state.save_list(rules_path(), rules)
        return True


def listing(phone, at: float | None = None) -> dict:
    """What the app shows about alerts, on this phone:

      "mine"   what they asked for: {"id", "about", "name", "place", "when", "state"}
      "of_me"  what others are told about them, or, for a grown-up, asked to be:
               {"id", "name": who, "place", "when", "state", "mark": what a yes signs}
      "can"    who they can ask about: {"id", "name", "child"}
      "me"     who and which phone, as a yes has it
      "news"   what they were told, newest first: {"id", "at", "text", "new"}

    A child who may not look at the map still sees who's told about them, on the phone that shares.
    """
    with sharing.held():
        now = sharing.Now(at)
        yes, me = now.yes.get(phone.person), now.home.people.get(phone.person)
        if me is None or me.tier != KID or not now.shares(me.id) or yes.phone != phone.id:
            me = _on_the_map(now, phone)
        people, called = now.home.people, {p["id"]: p["name"] for p in location._places() or ()}
        mine, of_me = [], []
        for r in _some_rules():
            if r.get("hidden") or r["place"] not in called or r["by"] not in people or r["about"] not in people:
                continue
            row = {"id": r["id"], "place": called[r["place"]], "when": r["when"], "state": state(now, r)}
            if r["by"] == me.id:
                mine.append({**row, "about": r["about"], "name": people[r["about"]].name})
            elif r["about"] == me.id and now.sees(r["by"], me.id):
                of_me.append({**row, "name": people[r["by"]].name, **({} if me.tier == KID else {"mark": mark(now, r)})})
        can = [{"id": p.id, "name": p.name, "child": p.tier == KID} for p in people.values()
               if me.tier in (OWNER, ADULT) and p != me and now.sees(me.id, p.id) and (
                   p.tier != KID or household.looks_after(now.home, me.id, p.id))]
        return {"mine": mine, "of_me": of_me, "can": can, "me": now.me(phone), "news": [
            {"id": r["id"], "at": r["at"], "text": r["text"], "new": not r.get("seen")} for r in _news(now, me.id)]}


# ---- what's told ------------------------------------------------------------------------------------------------------

def _may_have(now: sharing.Now, r: dict, where: bool) -> bool:
    """Whether whoever this was written for may still have it: seeing where somebody was goes by what stands now."""
    to, about = now.home.people.get(r["to"]), now.home.people.get(r["about"])
    if to is None or about is None or to.tier not in (OWNER, ADULT):
        return False
    if where:
        return bool(now.sees(to.id, about.id))
    return about.tier != KID or household.looks_after(now.home, to.id, about.id)


def _news(now: sharing.Now, who: str) -> list[dict]:
    """What this person has been told and may still have, newest first."""
    got = [r for r in _rows(_notices_path()) if _may_have(now, r, False)]
    for person in sharing.names(sharing.folder() / "kept"):
        got += [r for r in _rows(_told_path(person)) if r["about"] == person and _may_have(now, r, True)]
    return sorted((r for r in got if r["to"] == who and now.at - r["at"] <= NOTICE_S and (r.get("sent") or not _held(now, r))),
                  key=lambda r: -r["at"])


def unread(now: sharing.Now, who: str) -> int:
    """How many of those they haven't looked at."""
    return sum(not r.get("seen") for r in _news(now, who))


def seen(phone, ids, at: float | None = None) -> None:
    """They've looked at these."""
    wanted = {i for i in ids if isinstance(i, str)} if isinstance(ids, list) else set()

    def change(r):
        if r["id"] in wanted and r["to"] == phone.person:
            r["seen"] = True
    with sharing.held():
        _change(change)


def _files() -> list:
    return [_notices_path(), *(_told_path(p) for p in sharing.names(sharing.folder() / "kept"))]


def _change(f) -> None:
    """Goes over every row there is. Hold sharing.held()."""
    for path in _files():
        rows = _rows(path)
        was = json.dumps(rows)
        for r in rows:
            f(r)
        if json.dumps(rows) != was:
            json_state.write(path, rows)


def _held(now: sharing.Now, r: dict) -> bool:
    about = now.home.people.get(r["about"])
    return about is not None and about.tier == KID and held_from(about.id, r["to"], now.at)


def _note(now: sharing.Now, path, kind: str, about: str, to: list[str], text: str, **more) -> None:
    """Writes it down for each of them. It's sent at the next look. Hold sharing.held()."""
    new = [{"id": secrets.token_hex(8), "at": now.at, "to": who, "about": about, "kind": kind, "text": text, **more} for who in to]
    if new := [r for r in new if not _held(now, r)]:
        json_state.write(path, [*_rows(path), *new])


def noticed(now: sharing.Now, person: str, moves: list, spot: dict | None, known: list[dict] | None) -> None:
    """A phone just said where it is (location.report): who's to be told of it. Hold sharing.held()."""
    from assistant.location_tool import since  # it needs what needs this
    them = now.home.people[person]
    lately = [m for m in moves if now.at - m[2] <= LATE_S]
    if lately:
        called = {p["id"]: p["name"] for p in known or ()}
        about = [r for r in standing(now) if r["about"] == person]
        for way, place, when in lately:
            for rule in about:
                kind, who = f"{way}:{place}", rule["by"]
                if (rule["place"], rule["when"]) != (place, way) or place not in called or any(
                        r["kind"] == kind and r["to"] == who and now.at - r["at"] < AGAIN_S for r in _rows(_told_path(person))):
                    continue
                if them.tier != KID and when < _signed(now, rule, rule["yes"])["at"]:
                    continue                  # it was before they said yes to this, and only got here now
                _note(now, _told_path(person), kind, person, [who],
                      f"{them.name} {'got to' if way == CAME else 'left'} {called[place]} at {since(when, now.at)}.", rule=rule["id"])
    if them.tier == KID and spot:
        _battery(now, them, spot, known)


def _battery(now: sharing.Now, child: household.Person, spot: dict, known: list[dict] | None) -> None:
    """Told once, until it's been charged. Only away from home, when there's a saved place by that name."""
    level, watch = spot.get("battery"), _dict(_watch_path())
    mine = watch.get(child.id) if isinstance(watch.get(child.id), dict) else {}
    if level is None or now.at - spot["heard"] > LATE_S:
        return
    if mine.get("low") and (spot.get("charging") or level >= FINE):
        json_state.write(_watch_path(), {**watch, child.id: {**mine, "low": False}})
    here = location.place_of(spot, known)
    if level > LOW or spot.get("charging") or mine.get("low") or here and here["name"].casefold() == HOME:
        return
    to = [p.id for p in _grown_ups(now, child.id) if now.sees(p.id, child.id)]
    _note(now, _told_path(child.id), "battery", child.id, to, f"{child.name}'s phone is at {level:.0f} percent, and it isn't charging.")
    json_state.write(_watch_path(), {**watch, child.id: {**mine, "low": True}})


def lost(phone, at: float | None = None) -> None:
    """The phone says location was switched off for the app on it. A grown-up's
    last spot goes, since they don't want it known. A child's grown-ups are told, at the next look."""
    with sharing.held():
        now = sharing.Now(at)
        yes, person = now.yes.get(phone.person), now.home.people.get(phone.person)
        if now.damaged or yes is None or not yes.share or yes.phone != phone.id:
            return
        if person.tier != KID:
            location._spot_path(person.id).unlink(missing_ok=True)
            return
        watch = _dict(_watch_path())
        mine = watch.get(person.id) if isinstance(watch.get(person.id), dict) else {}
        if location._number(mine.get("lost"), 0, 1e12) is None:
            _note(now, _notices_path(), "lost", person.id, [p.id for p in _grown_ups(now, person.id)],
                  f"Location was switched off for the app on {person.name}'s phone, so it can't say where it is.")
            json_state.write(_watch_path(), {**watch, person.id: {**mine, "lost": now.at}})


# ---- every minute --------------------------------------------------------------------------------------------------------

def look(at: float | None = None) -> int:
    """What changed with each child's phone, and then sends whatever's waiting. How many people were told."""
    from assistant import line_walls_check    # it tries what nearly every module lets a line do
    if not sharing.folder().exists() or not sharing.house().on:
        return 0
    shut = {line for line, here in household.load().lines.items() if here.person and here.person.tier == KID
            and line_walls_check.closed(line, "location")}       # it may run its check first, which waits for the map's own lock
    with sharing.held():
        now = sharing.Now(at)
        if now.damaged or not now.on:
            return 0
        _watch(now, shut)
    return _send(now.at)


def _watch(now: sharing.Now, shut: set[str]) -> None:
    was = _dict(_watch_path())
    looked, awake = (location._number(was.get(k), 0, now.at) for k in ("looked at", "awake since"))
    if looked is None or awake is None or now.at - looked > GAP_S:
        awake = now.at
    new = {"looked at": now.at, "awake since": awake}
    for child in (p for p in now.home.people.values() if p.tier == KID):
        mine = was.get(child.id) if isinstance(was.get(child.id), dict) else {}
        shares, spot, grown = now.shares(child.id), location._spot(child.id), _grown_ups(now, child.id)
        if shares != bool(mine.get("on")):
            stopper = now.said[child.id].get("stopped")
            to = [p.id for p in grown if shares or p.id != stopper and not (p.tier == OWNER and not now.child(child).on)]
            _note(now, _notices_path(), "began" if shares else "stopped", child.id, to,
                  f"{child.name}'s phone shares where it is now, with the people its card names." if shares else
                  f"{child.name}'s phone doesn't share where it is any more.")
            mine = {"low": bool(mine.get("low"))} if shares else {}
        mine = {**mine, "on": shares}
        if spot and mine.get("lost") and spot["at"] > mine["lost"]:
            mine.pop("lost")
        if shares and not mine.get("lost") and not any(p.line in shut for p in now.phones.values() if p.person == child.id):
            began = now.said[child.id].get("began")
            last = max(spot["heard"] if spot else 0, began if type(began) is int else now.yes[child.id].at)
            if now.at - last > QUIET_S and now.at - awake >= AWAKE_S and mine.get("silent", 0) < last:
                _note(now, _told_path(child.id), "silent", child.id, [p.id for p in grown if now.sees(p.id, child.id)],
                      _silent(now, child, last, spot))
                mine["silent"] = last
        new[child.id] = mine
    json_state.write(_watch_path(), new)


def _silent(now: sharing.Now, child: household.Person, last: float, spot: dict | None) -> str:
    """With what's known about why, and never that it was switched off."""
    from assistant.location_tool import since
    said = f"{child.name}'s phone hasn't been heard from since {since(last, now.at)}."
    if spot and spot.get("battery") is not None and spot["battery"] <= VERY_LOW and not spot.get("charging"):
        said += f" Its battery was at {spot['battery']:.0f} percent then."
    ends = devices.number(devices.notes(now.yes[child.id].phone).get("ends"))
    if ends and ends <= now.at:
        said += " The app on it has run out, as one made with a free Apple account does after seven days."
    return said


class _Waiting(NamedTuple):
    ids: set[str]
    by_mail: bool                             # nothing goes by email about a child who's afraid of the owner: it leaves from their account


def _send(at: float) -> int:
    """Lets each person know there's something for them, in the same words whatever it is."""
    with _SENDING:                            # never two at once, or somebody hears twice
        with sharing.held():
            now, waiting = sharing.Now(at), {}
            boss = next((p.id for p in now.home.people.values() if p.tier == OWNER), "")
            for path in _files():
                for r in _rows(path):
                    if r.get("sent") or _held(now, r) or not _may_have(now, r, path != _notices_path()):
                        continue
                    was = waiting.get(r["to"], _Waiting(set(), True))
                    about = now.home.people[r["about"]]
                    waiting[r["to"]] = _Waiting(was.ids | {r["id"]}, was.by_mail and not (about.tier == KID and held_from(about.id, boss, at)))
        told = 0
        for who, them in waiting.items():
            if not _tell(who, them.by_mail):
                continue
            told += 1

            def sent(r, ids=them.ids):
                if r["id"] in ids:
                    r["sent"] = True
            with sharing.held():
                _change(sent)
    if told:
        log(f"[map] {told} told there's something on it")
    return told


def _tell(who: str, by_mail: bool) -> bool:
    """FIXED, to every phone of theirs, and an email with less than that when no push took it. False: it's tried again."""
    try:
        person, pushed, saved = household.load().people[who], False, False
        for line in alerts.lines_of(who):
            if apns.shut(line):
                continue
            mid = messages.record(line, FIXED, FIXED_MORE, tag=TAG, packet=packets.make(
                FIXED, origin="code", sender="the family map", source="the family map"))
            saved = saved or mid is not None
            pushed = apns.message(line, mid, FIXED, FIXED_MORE) or pushed
        if saved and not pushed and by_mail:
            how = {"tag": TAG, "good_for_s": WHERE_S}
            if person.tier == OWNER:
                alerts.post(f"{household.assistant_name()}: something for you", alerts.IN_THE_APP, **how)
            else:
                alerts.look_in_the_app(who, **how)
        return saved
    except Exception as e:                    # one person's trouble never keeps it from the next
        log(f"[map] somebody couldn't be told there's something on it ({type(e).__name__})")
        return False


# ---- deleting on time -------------------------------------------------------------------------------------------------------

def tidy(now: sharing.Now) -> int:
    """What's past its time, and what nobody may have any more. While something's damaged only time counts. Hold sharing.held()."""
    gone = 0
    for path in _files():
        where = path != _notices_path()
        rows = _rows(path)
        keep = [r for r in rows if now.at - r["at"] <= (WHERE_S if where and r["kind"] != "silent" else NOTICE_S)
                and (now.damaged or _may_have(now, r, where))]
        if path.exists() and (not keep or len(keep) != len(rows)):
            gone += len(rows) - len(keep)
            if keep:
                json_state.write(path, keep)
            else:
                path.unlink()
    if _held_path().exists():
        kept = _held_now()
        if kept is None:                      # it may be about anybody, so it stays as long as it could count
            left = {} if now.at - _held_path().stat().st_mtime > HELD_S else None
        else:
            left = {c: m for c, who in kept.items() if (now.home.problem or c in now.home.people) and (m := {w: t for w, t in who.items() if t > now.at})}
        if left == {}:
            _held_path().unlink()
        elif left != kept:
            json_state.write(_held_path(), left)
    if now.damaged or not now.on:
        return gone
    known = location._places()
    try:
        rules = _rules()
    except json_state.Unreadable:
        return gone
    was, keep = json.dumps(rules), []
    for r in rules:
        by, about = now.home.people.get(r["by"]), now.home.people.get(r["about"])
        if by is None or about is None or by.tier == GUEST or about.tier == GUEST:
            continue
        there = known is None or any(p["id"] == r["place"] for p in known)
        if there and now.sees(by.id, about.id) and (about.tier != KID or household.looks_after(now.home, by.id, about.id)):
            keep.append(r)
        elif about.tier != KID and (there and r.get("no") or _lately(r, now.at)):
            r.pop("yes", None)                # it's over, but a no still stands, and they aren't asked again any sooner for it
            keep.append({**r, "hidden": True})
    if json.dumps(keep) != was:
        json_state.save_list(rules_path(), keep)
        gone += len(rules) - len(keep)
    return gone
