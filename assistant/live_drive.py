# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The family map: drives, only in a house that shares those, and only of
somebody whose own yes said so.

  kept/<person>/drives/<when it began>.json
        {"began", "last": when, in seconds, "days": how long it's kept,
         "metres", "top": the fastest, "speed": the newest, in metres a second,
         "line": [[when, lat, lon], ...]}

The phone says when it's in a car, by its own motion chip, and sends where it is
as it goes. Ten quiet minutes end a drive, so a stop for petrol doesn't. One
under way is a line on the map. One that's over can be looked at by whoever sees
that person's drives, but none from before they agreed to be seen by them. It's
deleted a set number of days after it ended: what the person's own card said, or
fewer if the owner has made it fewer since.

A speed is a number, never a verdict: there are no scores, and nothing here says
anybody drove too fast. A phone can't tell who's driving from who's sitting beside
them, and the app says so. A speed one reading alone claims isn't believed.

It's all in what's kept about that person (location_sharing.kept), so stopping
takes the drives with it. Hold sharing.held() for all of it but past, one and words.
"""
from __future__ import annotations

import contextlib
import re
import shutil
from pathlib import Path

from assistant import json_state, location, location_sharing as sharing

OVER_S = 10 * 60                              # this long without the car, and the drive is over
VAGUE_M = 100                                 # a spot vaguer than this isn't on the line
EVERY_S = 10                                  # how close together its points are kept
POINTS_MOST = 3000
SHOWN_MOST = 300                              # and of one under way, how many the map gets
FASTEST = 90                                  # metres a second: no car is faster than this
BELIEVED_S = 60                               # two speeds this close together back each other up
SHORT_M, SHORT_S = 400, 120                   # less than this isn't a drive
_NAME = re.compile(r"\d{9,12}")


def folder(person: str) -> Path:
    return sharing.kept(person) / "drives"


def _ids(person: str) -> list[str]:
    """Their drives, oldest first."""
    try:
        return sorted((f.stem for f in folder(person).glob("*.json") if _NAME.fullmatch(f.stem)), key=int)
    except OSError:
        return []


def _read(person: str, drive: str) -> dict | None:
    """One drive, or None when it can't be used."""
    if not isinstance(drive, str) or not _NAME.fullmatch(drive):
        return None
    try:
        d = json_state.strict((folder(person) / f"{drive}.json").read_text(encoding="utf-8"))
        ok = (all(location._number(d[k], 0, 1e12) is not None for k in ("began", "last", "metres", "top", "speed"))
              and type(d["days"]) is int and d["days"] in sharing.KEEPS and d["line"] and all(
                  location._number(t, 0, 1e12) is not None and location._number(la, -90, 90) is not None
                  and location._number(lo, -180, 180) is not None for t, la, lo in d["line"]))
        return d if ok else None
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return None


def _newest(person: str) -> dict | None:
    ids = _ids(person)
    return _read(person, ids[-1]) if ids else None


def taken(person: str, points: list[dict], days: int) -> None:
    """What their phone just said (location._point), with any of it that was in a
    car put on a drive. One that came before, or is older than what's on it, changes nothing."""
    drive, changed = _newest(person), False
    for p in points:
        if "spot" not in p or not p["moving"]["car"] or not p["spot"]["precise"] or p["spot"]["acc"] > VAGUE_M:
            continue
        at, here = p["at"], (p["spot"]["lat"], p["spot"]["lon"])
        speed = min(p["moving"]["speed"] or 0, FASTEST)
        if drive and at <= drive["last"]:
            continue
        if drive is None or at - drive["last"] > OVER_S:
            if changed:
                _save(person, drive)
            drive = {"began": at, "last": at, "days": days, "metres": 0, "top": 0, "speed": speed, "line": [[at, *here]]}
        else:
            kept = drive["line"]
            if at - kept[-1][0] >= EVERY_S and len(kept) < POINTS_MOST:
                drive["metres"] = round(drive["metres"] + location.metres(kept[-1][1:], here))
                kept.append([at, *here])
            if at - drive["last"] <= BELIEVED_S:
                drive["top"] = max(drive["top"], min(drive["speed"], speed))
            drive |= {"last": at, "speed": speed}
        changed = True
    if changed:
        _save(person, drive)


def _save(person: str, drive: dict) -> None:
    json_state.write(folder(person) / f"{int(drive['began'])}.json", drive)


# ---- what's shown --------------------------------------------------------------------------------------------

def under_way(now: sharing.Now, who: str, whom: str) -> list[list[float]]:
    """The line of the drive they're on, as this person may see it. [] when there's none."""
    drive = _newest(whom) if now.sees(who, whom) == sharing.DRIVES else None
    if drive is None or now.at - drive["last"] > OVER_S or drive["began"] < now.since(who, whom):
        return []
    line = [[la, lo] for _, la, lo in drive["line"]]
    step = -(-len(line) // SHOWN_MOST)
    return line[:-1:step] + line[-1:]


def _over(now: sharing.Now, who: str, whom) -> list[tuple[str, dict]]:
    """(its id, the drive) for each that's over and this person may see, newest first."""
    if not isinstance(whom, str) or whom not in now.home.people or now.sees(who, whom) != sharing.DRIVES:
        return []
    since, keep = now.since(who, whom), now.yes[whom].days * 86400
    got = [(i, _read(whom, i)) for i in reversed(_ids(whom))]
    return [(i, d) for i, d in got if d and now.at - d["last"] > OVER_S and d["began"] >= since and _long(d)
            and now.at - d["last"] <= min(keep, d["days"] * 86400)]


def _long(d: dict) -> bool:
    return d["metres"] >= SHORT_M and d["last"] - d["began"] >= SHORT_S


def _told(drive: str, d: dict) -> dict:
    return {"id": drive, "began": d["began"], "ended": d["last"], "metres": d["metres"], "top": d["top"]}


def past(phone, whom, at: float | None = None) -> list[dict]:
    """Their drives that are over, for this phone. [] alike for somebody with none and for somebody it may not see."""
    with sharing.held():
        now = sharing.Now(at)
        return [_told(i, d) for i, d in _over(now, phone.person, whom)] if now.looks(phone) else []


def one(phone, whom, drive, at: float | None = None) -> dict | None:
    """One of those, with its line."""
    with sharing.held():
        now = sharing.Now(at)
        d = next((d for i, d in _over(now, phone.person, whom) if i == drive), None) if now.looks(phone) else None
        return {**_told(drive, d), "line": [[la, lo] for _, la, lo in d["line"]]} if d else None


# ---- out loud ------------------------------------------------------------------------------------------------

NOT_KEPT = "Drives aren't kept for you here."
NONE_YET = "I don't have a drive of yours."
NOT_OVER = "That drive isn't over yet. Ask me again once it is."


def _far(metres: float, metric: bool) -> str:
    n, unit = (metres / 1000, "kilometer") if metric else (metres / 1609.344, "mile")
    said = f"{n:.0f}" if n >= 10 else f"{n:.1f}".removesuffix(".0")
    return f"{said} {unit}{'' if said == '1' else 's'}"


def words(now: sharing.Now, me: str, metric: bool, clock) -> str:
    """"How was my drive?": the newest of their own, in numbers. `clock` says a time (location_tool.since)."""
    if now.sees(me, me) != sharing.DRIVES:
        return NOT_KEPT
    newest = _newest(me)
    if newest and now.at - newest["last"] <= OVER_S:
        return NOT_OVER
    d = next((d for _, d in _over(now, me, me)), None)
    if d is None:
        return NONE_YET
    minutes = max(1, round((d["last"] - d["began"]) / 60))
    fast = round(d["top"] * (3.6 if metric else 2.23694))
    top = f" The fastest was {fast} {'kilometers' if metric else 'miles'} an hour." if fast else ""
    return (f"Your last drive was {_far(d['metres'], metric)} in {minutes} minute{'' if minutes == 1 else 's'}, and ended at "
            f"{clock(d['last'], now.at)}.{top}")


# ---- deleting on time ------------------------------------------------------------------------------------------

def tidy(now: sharing.Now) -> int:
    """Deletes each drive that's past its days, can't be read, or was too short
    to be one, and all of somebody's who doesn't share them any more. Whether
    they do can't be told while something's damaged, but its days still count."""
    gone = 0
    for person in sharing.names(sharing.folder() / "kept"):
        if not folder(person).exists():
            continue
        yes = now.yes.get(person)
        if not now.damaged and (now.given.size != sharing.DRIVES or yes and yes.size != sharing.DRIVES):
            shutil.rmtree(folder(person))
            gone += 1
            continue
        for drive in _ids(person):
            d = _read(person, drive)
            quiet = now.at - d["last"] if d else 0
            days = min([d["days"]] + ([] if now.damaged else [now.given.days]) + ([yes.days] if yes else [])) if d else 0
            if d is None or quiet > days * 86400 or quiet > OVER_S and not _long(d):
                (folder(person) / f"{drive}.json").unlink(missing_ok=True)
                gone += 1
        with contextlib.suppress(OSError):    # once it's empty
            folder(person).rmdir()
    return gone
