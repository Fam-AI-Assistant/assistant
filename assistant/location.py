# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The family map: where everybody is, and the house's saved places.

What's kept is each person's latest spot and when they got there, never where
they were before, but for drives where the house shares those (live_drive.py)
and an alert's own words for a day (location_alerts.py). Whether anything is kept at all, and who's shown it, is
location_sharing.py's to say, asked again each time.

  kept/<person>/spot.json   {"at", "lat", "lon", "acc", "precise": where they
                            were last, and when,
                            "since", "from": when they got there, and the spot
                            that's counted from,
                            "place": the saved place they were at, or "",
                            "heard": when their phone last said anything,
                            "battery", "charging", "low": low power is on,
                            "speed", "car": only when the house shares drives,
                            "sure": the place the last spot that wasn't vague was at,
                            and which places there were then}
  places.json               [{"id", "name", "lat", "lon", "radius", "by"}]

iOS wakes the phone when it moves, so one that sits still says nothing, and
that's no news. At a saved place a dot never goes old for being quiet. Anywhere
else it does after half an hour, and an old dot has no speed and no car. After
three silent days the spot is deleted. The program looks every minute, so a Mac
that slept past it does it when it wakes.

Nothing here knows a street, a town or a shop, or asks anybody for one.
"""
from __future__ import annotations

import contextlib
import math
import secrets
import time

from assistant import json_state, location_sharing as sharing
from assistant.household import ADULT, GUEST, OWNER
from assistant.vlog import log

OLDEST_S = 86400                              # a report older than this is refused
OLD_S = 30 * 60                               # a dot that isn't at a place goes old after this
SPEED_S = 3 * 60                              # and its speed counts for this long
GONE_S = 3 * 86400                            # silence, and then the last spot is deleted
SAME_M = 150                                  # moving less than this is still being there
STAY_M = 100                                  # how far past a place's edge still counts, once they're in it
SURE_M = 200                                  # a spot vaguer than this says nothing of any other place
VAGUE_M = 1000                                # and one vaguer than this, nothing at all
POINTS_MOST = 200
PLACES_MOST = 10
NAME_MOST = 40
RADIUS = (50, 1000)

GO, STOP, NOT_NOW = "go", "stop", "not_now"   # what a phone is told to do


# ---- numbers ------------------------------------------------------------------------------------------

def _number(value, low: float, high: float) -> float | None:
    """It, if it's a number between these, which "not a number" never is."""
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and low <= value <= high else None


def metres(a, b) -> float:
    """How far apart two spots are, each (lat, lon)."""
    (la, lo), (lb, lp) = [[math.radians(x) for x in spot] for spot in (a, b)]
    h = math.sin((lb - la) / 2) ** 2 + math.cos(la) * math.cos(lb) * math.sin((lp - lo) / 2) ** 2
    return 2 * 6_371_000 * math.asin(min(1.0, math.sqrt(h)))


# ---- saved places ----------------------------------------------------------------------------------------

def places_path():
    return sharing.folder() / "places.json"


def places() -> list[dict]:
    """The house's saved places. json_state.Unreadable when they're lost. Hold sharing.held()."""
    return [p for p in json_state.load_list(places_path()) if _sound(p)]


def _places() -> list[dict] | None:
    """The same, or None: who's where goes on without them. reminders.py tells the owner the list is damaged."""
    try:
        return places()
    except json_state.Unreadable:
        return None


def _sound(p: dict) -> bool:
    return (all(isinstance(p.get(k), str) for k in ("id", "name", "by")) and _number(p.get("lat"), -90, 90) is not None
            and _number(p.get("lon"), -180, 180) is not None and _number(p.get("radius"), *RADIUS) is not None)


def add_place(phone, name, lat, lon, radius=150, at: float | None = None) -> None:
    """Saves a place, for everybody on the map. By the owner or another adult,
    from a phone that has the map. sharing.No says why not."""
    plain = "".join(c if c.isalnum() or c in " -.'&\u2019" else " " for c in name[:200]) if isinstance(name, str) else ""
    plain = " ".join(plain.split())[:NAME_MOST].strip()
    if not plain or _number(lat, -90, 90) is None or _number(lon, -180, 180) is None or _number(radius, *RADIUS) is None:
        raise sharing.No("made no sense")
    with sharing.held():
        _may_change(sharing.Now(at), phone)
        have = places()
        if len(have) >= PLACES_MOST:
            raise sharing.No("full")
        if any(p["name"].casefold() == plain.casefold() for p in have):
            raise sharing.No("same name")
        json_state.save_list(places_path(), [*have, {
            "id": secrets.token_hex(4), "name": plain, "lat": round(lat, 6), "lon": round(lon, 6), "radius": round(radius),
            "by": phone.person}])


def drop_place(phone, place, at: float | None = None) -> None:
    """Takes one off: whoever added it, or the owner."""
    with sharing.held():
        now = sharing.Now(at)
        _may_change(now, phone)
        have = places()
        one = next((p for p in have if p["id"] == place), None)
        if one is None:
            return
        if now.home.people[phone.person].tier != OWNER and one["by"] != phone.person:
            raise sharing.No("not yours")
        json_state.save_list(places_path(), [p for p in have if p is not one])


def _may_change(now: sharing.Now, phone) -> None:
    if not now.looks(phone) or now.home.people[phone.person].tier not in (OWNER, ADULT):
        raise sharing.No("not offered")


def place_of(spot: dict, known: list[dict] | None) -> dict | None:
    """The saved place this spot is at: the nearest one it's inside, or the
    one they were in already and have only just drifted out of. A vague spot
    can't put them at a place, or say they left the one they were in."""
    if not spot["precise"] or spot["acc"] > VAGUE_M:
        return None
    inside, vague = [], spot["acc"] > SURE_M
    for p in known or ():
        far, was = metres((spot["lat"], spot["lon"]), (p["lat"], p["lon"])), p["id"] == spot.get("place")
        if (was or not vague) and far <= p["radius"] + (STAY_M if was else 0) + (spot["acc"] if vague else 0):
            inside.append((far, p["id"], p))
    return min(inside)[2] if inside else None


# ---- what a phone reports ----------------------------------------------------------------------------------

def _spot_path(person: str):
    return sharing.kept(person) / "spot.json"


def _spot(person: str) -> dict | None:
    """Their latest spot. None when there isn't one, or it can't be used."""
    try:
        d = json_state.strict(_spot_path(person).read_text(encoding="utf-8"))
        sure = d.get("sure")
        if not (isinstance(sure, dict) and isinstance(sure.get("at"), str) and isinstance(sure.get("of"), list)):
            d.pop("sure", None)
        ok = all(_number(d[k], 0, 1e12) is not None for k in ("at", "acc", "since", "heard")) and isinstance(d["precise"], bool) and all(
            _number(lat, -90, 90) is not None and _number(lon, -180, 180) is not None for lat, lon in ((d["lat"], d["lon"]), d["from"]))
        return d if ok else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return None


def _point(given, at: float, began: float) -> dict | None:
    """One thing the phone said, with only what makes sense in it. None for one
    that's too old, ahead of the clock, from before they began sharing, or no use."""
    when = _number(given.get("at"), at - OLDEST_S, at + sharing.CLOCK_S) if isinstance(given, dict) else None
    if when is None or when < began:
        return None
    one = {"at": min(when, at), "battery": _number(given.get("battery"), 0, 100),
           "charging": given.get("charging") is True, "low": given.get("low") is True}
    if "lat" in given or "lon" in given:
        lat, lon = _number(given.get("lat"), -90, 90), _number(given.get("lon"), -180, 180)
        acc = _number(given.get("acc"), 0, 100_000)
        if None in (lat, lon, acc):
            return None
        one["spot"] = {"lat": round(lat, 6), "lon": round(lon, 6), "acc": round(acc), "precise": given.get("precise") is True}
        one["moving"] = {"speed": _number(given.get("speed"), 0, 150), "car": given.get("car") is True}
    return one


def report(phone, points, at: float | None = None) -> dict:
    """What a phone says about where it is: a list of
    {"at", "lat", "lon", "acc", "precise", "speed": metres a second, "car",
    "battery", "charging", "low"}, or with no "lat" and "lon" for "still here".
    Kept only for somebody who's sharing, from the phone that said so. Only the
    newest spot is, so one sent twice changes nothing, and nothing from before
    their yes: the app looks afresh right after it. Gives back what the phone is
    to do and, when that's to go on, what to watch for. With no "places" in it,
    their list can't be read just now, and the phone keeps the ones it has."""
    if not isinstance(points, list) or len(points) > POINTS_MOST:
        raise ValueError("that isn't a report")
    at = time.time() if at is None else at
    with sharing.held():
        now = sharing.Now(at)
        if now.damaged:
            return {"do": NOT_NOW}
        yes = now.yes.get(phone.person)
        if yes is None or not yes.share or yes.phone != phone.id:
            return {"do": STOP}
        known, was = _places(), _spot(phone.person)
        spot, began = was, now.said[phone.person].get("began")
        began, moves = began if type(began) is int else yes.at, []
        good = sorted(filter(None, (_point(p, at, began) for p in points)), key=lambda p: p["at"])
        for one in good:
            before, spot = spot, _next(spot, one, known, yes.size == sharing.DRIVES)
            moves += _moved(before, spot)
        from assistant import live_drive, location_alerts      # they ask this module where people are
        location_alerts.noticed(now, phone.person, moves, spot, known)       # first: once the spot's kept, the same points are no news
        if spot != was:
            json_state.write(_spot_path(phone.person), spot)
        if yes.size == sharing.DRIVES:
            live_drive.taken(phone.person, good, yes.days)
        return {"do": GO, "size": yes.size, **({} if known is None else {
            "places": [{k: p[k] for k in ("id", "lat", "lon", "radius")} for p in known]})}


def _next(was: dict | None, one: dict, known: list[dict] | None, drives: bool) -> dict | None:
    """Their spot once this is taken in."""
    before = was or {}
    spot = was
    if "spot" in one and one["at"] > before.get("at", 0):
        new = {**one["spot"], "at": one["at"], "place": before.get("place", "")}
        here = place_of(new, known)
        new["place"] = here["id"] if here else ""
        stayed = was and new["place"] == was.get("place", "") and (
            new["place"] or metres((new["lat"], new["lon"]), was["from"]) <= max(SAME_M, new["acc"]))
        new |= {k: was[k] for k in ("since", "from")} if stayed else {"since": one["at"], "from": [new["lat"], new["lon"]]}
        if known is not None and new["precise"] and new["acc"] <= SURE_M:
            sure = place_of({**new, "place": before.get("sure", {}).get("at", "")}, known)
            new["sure"] = {"at": sure["id"] if sure else "", "of": sorted(p["id"] for p in known)}
        spot = {"heard": 0, **{k: before[k] for k in ("heard", "battery", "charging", "low", "sure") if k in before}, **new,
                **(one["moving"] if drives else {})}
    if spot is None or one["at"] < spot["heard"]:
        return spot
    return {**spot, "heard": one["at"], **({k: one[k] for k in ("battery", "charging", "low")} if one["battery"] is not None else {})}


def _moved(was: dict | None, spot: dict | None) -> list[tuple[str, str, float]]:
    """(whether they came or left, which place, when), going only by spots that
    weren't vague. A place that was just saved or taken off, where they are, is no move."""
    a, b = (was or {}).get("sure"), (spot or {}).get("sure")
    if not a or not b or a["at"] == b["at"]:
        return []
    return [("left", a["at"], spot["at"])] * (a["at"] in b["of"]) + [("came", b["at"], spot["at"])] * (b["at"] in a["of"])


# ---- what's shown --------------------------------------------------------------------------------------------

def dot(now: sharing.Now, who: str, whom: str, known: list[dict] | None) -> dict | None:
    """Where `whom` is, as this person may see it. None alike for somebody who
    isn't sharing, isn't sharing with them, or whose phone has said nothing in days."""
    size = now.sees(who, whom)
    spot = _spot(whom) if size else None
    if spot is None or now.at - spot["heard"] > GONE_S:
        return None
    here = place_of(spot, known)
    old = here is None and now.at - spot["heard"] > OLD_S
    shown = {**{k: spot[k] for k in ("lat", "lon", "acc", "precise", "at", "since", "heard")},
             **{k: spot.get(k) for k in ("battery", "charging", "low")}, "place": here["name"] if here else "", "old": old}
    if size == sharing.DRIVES and now.at - spot["at"] <= SPEED_S:
        from assistant import live_drive      # it needs this module
        shown |= {"speed": spot.get("speed"), "car": spot.get("car") is True, "line": live_drive.under_way(now, who, whom)}
    return shown


def view(phone, at: float | None = None) -> dict | None:
    """The map, for this phone. None when it may not show it."""
    with sharing.held():
        return shown(sharing.Now(at), phone)


def shown(now: sharing.Now, phone) -> dict | None:
    """view(), as it stood then. Hold sharing.held()."""
    if not now.looks(phone):
        return None
    known, me = _places(), now.home.people[phone.person]
    return {"people": [{"id": p.id, "name": p.name, "me": p.id == me.id, "dot": dot(now, me.id, p.id, known)}
                       for p in now.home.people.values() if p.tier != GUEST],
            "places": [{**{k: p[k] for k in ("id", "name", "lat", "lon", "radius")}, "mine": me.tier == OWNER or p["by"] == me.id}
                       for p in known or ()]}


# ---- deleting on time ------------------------------------------------------------------------------------------

def tidy(at: float | None = None) -> None:
    """Deletes what's past its time, whatever else is damaged, and everything
    whose yes has ended. Every minute (upkeep.py), so also every night and
    right after a sleep."""
    at = time.time() if at is None else at
    if not sharing.folder().exists():
        return
    try:
        sharing.tidy(at)
    finally:
        with sharing.held():
            gone = 0
            for stray in sharing.folder().rglob(".*"):        # half written when the power went: every write here is held
                if stray.is_file():
                    stray.unlink()
                    gone += 1
            for person in sharing.names(sharing.folder() / "kept"):
                f = _spot_path(person)
                spot = _spot(person)
                if f.exists() and (spot is None or at - spot["heard"] > GONE_S):     # a damaged one can't say how old it is
                    f.unlink()
                    gone += 1
            from assistant import live_drive, location_alerts      # they need this module
            now = sharing.Now(at)
            for step in (live_drive.tidy, location_alerts.tidy):
                try:
                    gone += step(now)
                except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
                    log(f"[map] something past its time couldn't be deleted ({type(e).__name__})")
            for person in sharing.names(sharing.folder() / "kept"):
                with contextlib.suppress(OSError):        # once it's empty
                    sharing.kept(person).rmdir()
        if gone:
            log(f"[map] {gone} thing(s) past their time deleted")
