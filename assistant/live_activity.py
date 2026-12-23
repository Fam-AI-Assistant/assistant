# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The card on a phone's lock screen for a background job, kept true while the app is closed.

The app puts the card up itself, while it's open and a job is running, and
says where Apple takes a push for it (phone_feed.py, POST /card). From then on
this Mac moves it along, so it needs a paid Apple account, like every push
(apns.py). With a free one there are no cards: they'd stand there saying
something old.

A card has the job's short name, how it's going and since when, and never
what it found: anybody can read a lock screen.

It isn't told of each change as it happens. Every few seconds each card that's
up is held against its job, and one that's behind is pushed. So a restart, a
push that didn't go or a job somebody cancelled all come right by themselves.
One that's still true is said again now and then, since iOS greys out a card
nobody has confirmed in a quarter of an hour. When the job ends, its card says
how and goes from the lock screen an hour later.
"""
from __future__ import annotations

import asyncio
import re
import time

from assistant import apns, deferred, devices, household, job_names
from assistant.vlog import log

LOOK_S = 5
SURE_S = 15 * 60                              # past this with no word, iOS shows it as old (JobCards.sure in the app)
AGAIN_S = 10 * 60
STAYS_S = 3600
RETRY_S = (30, 60, 120, 300, 600)
GIVE_UP_S = 4 * 3600                          # iOS ends one itself after eight hours; this long after the job, it's no use
MOST = 8
_JOB = re.compile(r"[0-9a-f]{12}")


def _bound(phone: devices.Phone) -> str:
    return f"{phone.person}.{phone.tier}"


def _beside(line: str, bound: str, job_id: str) -> int:
    return sum(j.get("state") == deferred.RUNNING and j["id"] != job_id for j in deferred.jobs(line, bound))


def says(job: dict, beside: int = 0) -> dict:
    """What its card shows, by the names the app reads. The times are seconds since 1970."""
    over = job.get("state") in deferred.ENDED
    out = {"name": job_names.label(job), "state": str(job.get("state")),
           "since": round(devices.number(job.get("started_at")) or devices.number(job.get("asked_at"))),
           "more": 0 if over else beside}
    if over:
        out["ended"] = round(devices.number(job.get("ended_at")) or time.time())
    return out


def working(line: str, bound: str) -> dict | None:
    """The job that's running, for an app that's open to put a card up for."""
    job = next((j for j in deferred.jobs(line, bound) if j.get("state") == deferred.RUNNING), None)
    if job is None:
        return None
    now = says(job, _beside(line, bound, job["id"]))
    return {"id": job["id"], **{k: now[k] for k in ("name", "since", "more")}}


# ---- the cards that are up, with the rest of what's noted about a phone --------------------------------

def _cards(phone: devices.Phone) -> dict:
    """{job id: {"address", "said": what it shows now or None, "at": when that went, "tries", "next": not before}}"""
    got = devices.notes(phone.id).get("cards")
    return {k: v for k, v in got.items() if isinstance(v, dict)} if isinstance(got, dict) else {}


def _keep(phone: devices.Phone, job_id: str, where: str, **now) -> None:
    """Notes this about a card, or with nothing to note forgets it. Not if the
    app gave another address for it meanwhile."""
    def change(notes: dict) -> None:
        cards = notes.get("cards")
        if not isinstance(cards, dict) or (cards.get(job_id) or {}).get("address") != where:
            return
        if now:
            cards[job_id].update(now)
        else:
            del cards[job_id]
    devices.alter(phone.id, change)


def given(phone: devices.Phone, job_id: str, where: str, now: float | None = None) -> bool:
    """The app put a card up for this job. False if it isn't a job of theirs."""
    now = time.time() if now is None else now
    bound = _bound(phone)
    job = deferred.get(phone.line, job_id, bound) if _JOB.fullmatch(job_id) else None
    if job is None:
        return False
    # It was put up as running. Anything else, one that has ended meanwhile included, goes at the next look.
    said = says(job, _beside(phone.line, bound, job_id)) if job.get("state") == deferred.RUNNING else None

    def change(notes: dict) -> None:
        cards = notes.get("cards") if isinstance(notes.get("cards"), dict) else {}
        cards.pop(job_id, None)
        cards[job_id] = {"address": where, "said": said, "at": now, "tries": 0, "next": 0}
        notes["cards"] = dict(list(cards.items())[-MOST:])
    devices.alter(phone.id, change)
    return True


# ---- holding them against their jobs ----------------------------------------------------------------------

def _payload(state: dict, now: float) -> dict:
    aps = {"timestamp": int(now), "event": "end" if "ended" in state else "update", "content-state": state}
    aps["dismissal-date" if "ended" in state else "stale-date"] = int(now + (STAYS_S if "ended" in state else SURE_S))
    return {"aps": aps}


def _one(phone: devices.Phone, job_id: str, card: dict, now: float) -> bool:
    """Whether a push went for this card."""
    where, bound = str(card.get("address") or ""), _bound(phone)
    job = deferred.get(phone.line, job_id, bound)
    if job is None or not apns.ADDRESS.fullmatch(where):
        _keep(phone, job_id, where)
        return False
    state = says(job, _beside(phone.line, bound, job_id))
    if not household.may(phone.line, "jobs") and "ended" not in state:
        state = {**state, "state": deferred.CANCELLED, "more": 0, "ended": round(now)}     # its menu has them off: nothing more is shown
    over, new = "ended" in state, state != card.get("said")
    at, wait = devices.number(card.get("at")), devices.number(card.get("next")) - now
    if over and now - state["ended"] > GIVE_UP_S:
        _keep(phone, job_id, where)
        return False
    if not new and 0 <= now - at < AGAIN_S or 0 < wait <= RETRY_S[-1]:
        return False
    got = apns.post(where, apns.address(phone).get("test") is not False, _payload(state, now), kind=apns.CARD,
                    priority=10 if new else 5, good_for_s=GIVE_UP_S, now=now)
    if got.gone or got and over:
        _keep(phone, job_id, where)
    elif got:
        _keep(phone, job_id, where, said=state, at=now, tries=0, next=0)
    else:
        tries = int(devices.number(card.get("tries"))) + 1
        _keep(phone, job_id, where, tries=tries, next=now + RETRY_S[min(tries, len(RETRY_S)) - 1])
    return bool(got)


def look(now: float | None = None) -> int:
    """Every card that's up, once. How many pushes went."""
    now, went = time.time() if now is None else now, 0
    try:
        phones = [(p, _cards(p)) for p in devices.every()]
    except devices.Damaged:
        return 0                              # said where the phone's door is (system_check.py)
    if not any(cards for _, cards in phones) or not apns.ready():
        return 0
    for phone, cards in phones:
        if not cards or not devices.standing(phone.id)[1] or apns.shut(phone.line):      # it comes right once the line's open again
            continue
        for job_id, card in cards.items():
            try:
                went += _one(phone, job_id, card, now)
            except Exception as e:
                log(f"[cards] one went wrong ({type(e).__name__})")
    return went


async def keep(every_s: float = LOOK_S) -> None:
    """Looks for as long as it runs (deferred.Runner starts it). Cancel it to stop."""
    while True:
        try:
            await asyncio.to_thread(look)
        except Exception as e:
            log(f"[cards] a look went wrong ({type(e).__name__}); it carries on")
        await asyncio.sleep(every_s)
