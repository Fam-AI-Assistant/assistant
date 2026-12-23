# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""How a phone hears about alerts and reminders, with Apple's push or without.

An app made with a free Apple account can't be pushed to, so it asks. While
it's open it keeps one request waiting here, answered the moment there's
something new. What's coming up it's handed ahead, to ring by itself. And an
email carries every alert, and every reminder no phone has said it holds
(alerts.py, reminders.py), so nothing depends on the app being open. With a
paid account it does all the same, and what comes up while it's closed is
pushed (apns.py).

What the app asks for, each through every wall of the door (phone_door.py):

  GET /feed?since=&wait=1
                  its line as it is now, once that's something else than the
                  "mark" it had last, or {"mark", "same": true} after a while:
                  it asks again at once. wait=0 answers right away, for the
                  check iOS lets a closed app make now and then
                    "mark"       what to send as `since` next time
                    "messages"   the newest: {"id", "at", "title", "body",
                                 "read"}, and where they're true "security", "alert"
                                 (one to the owner),
                                 "only_at_the_mac" (it can't be cleared here),
                                 "new" (this phone hasn't shown it), and
                                 "reminder" (the key of the one it's about: if
                                 the phone rang that itself, it isn't news)
                    "reminders"  what to ring by itself, all of it, in place of
                                 what it had: {"key", "at", "title", "text",
                                 "kind", "urgent"}. Not there at all when the
                                 list can't be read: it keeps what it has. One
                                 whose time has just gone by stays a moment: it
                                 isn't rung again, or taken on if it's new
                    "finished"   jobs that ended and weren't told yet: {"id",
                                 "name", "state"}. POST /finished tells them
                    "working"    only when this Mac can push: the job that's
                                 running, {"id", "name", "since", "more": how
                                 many beside it}, to put a card up for
  POST /holding   {"reminders": [keys], "ends"}: the ones it holds now, all of
                  them, and when the app itself runs out (0 if it doesn't),
                  both in whole seconds. Sent after each change, and each time
                  the app wakes: one that hasn't for three days doesn't count
  POST /shown     {"messages": [ids]}: it has shown these, so they aren't new
  POST /seen      {"messages": [ids], "reminders": [keys]}: the owner opened
                  these. An alert is then cleared everywhere, but for one about
                  the phones: those come back in "at_the_mac". A reminder stops
                  coming back
  POST /push      {"address", "test"}: where Apple takes a push for it, in hex,
                  and whether through its test server. "" when iOS won't show
                  any, so nothing is left to a push nobody would see. Only for
                  a Mac that says it can push ("push" in GET /me)
  POST /card      {"job", "address"}: the same for a job's card on the lock
                  screen (live_activity.py)

While the wall check (line_walls_check.py) has somebody else's line shut, all
that's in the feed is a house alarm: smoke, gas, water, the alarm. What the
phone already holds to ring by itself, it keeps.

Whose line it is, is who had it when the phone was let in, all through a
request that waits: if the line changes hands meanwhile, nothing of the next
person's is in the answer.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from datetime import datetime

from assistant import (
    alert_outbox, alerts, apns, deferred, devices, household, job_names, line_walls_check, live_activity, messages, packets,
    phone_door, phone_turns, private_logs, reminders)
from assistant.vlog import log

HOLD_S = 25                                   # Tailscale's serve carried one of 28 seconds (its proof, 2026-12-22)
LOOK_S = 0.5
MESSAGES_MOST, BODY_MOST = 50, 1500
HOLDS_MOST, IDS_MOST, SHOWN_KEPT = 64, 200, 400
RANG_KEPT_S = 86400                           # one it held up to its time counts as rung this long, though it's let go
ENDS_MOST_S = 400 * 86400
FROM_HOUR = 9
TAG = "phone-app"
_MARK = re.compile(r"[0-9a-f]{24}")
_MESSAGE = re.compile(r"[0-9a-f]{12}")
_KEY = re.compile(r"[0-9a-f]{8}-\d{9,11}")


# ---- how a line is now --------------------------------------------------------------------------------

def _bound(phone: devices.Phone) -> str:
    return f"{phone.person}.{phone.tier}"


def now_for(phone: devices.Phone) -> dict:
    """The line as this phone may see it. OSError if its Messages can't be read."""
    bound, shown = _bound(phone), set(devices.notes(phone.id).get("shown") or ())
    shut, rows = phone.tier != household.OWNER and line_walls_check.closed(phone.line), []
    kept = messages.all_of(phone.line, bound, strict=True)
    for m in [m for m in kept if not shut or m.get("house_alarm")][:MESSAGES_MOST]:
        row = {"id": m["id"], "at": m["at"], "title": m.get("title") or "", "body": str(m.get("body") or "")[:BODY_MOST],
               "read": bool(m.get("read"))}
        row.update({k: m[k] for k in ("security", "only_at_the_mac", "reminder") if m.get(k)})
        if m.get("alert"):
            row["alert"] = True               # its mark ties the copies together, and is nobody else's to have
        if not m.get("read") and m["id"] not in shown and float(m["at"]) >= phone.paired:
            row["new"] = True
        rows.append(row)
    out = {"messages": rows}
    if shut:
        return _marked(out)
    try:
        out["reminders"] = reminders.coming(phone.person)
    except OSError:
        log("[phone] the reminders couldn't be read, so the phone keeps the ones it has")
    if household.may(phone.line, "jobs"):
        out["finished"] = [{"id": j["id"], "name": job_names.label(j), "state": j["state"]}
                           for j in deferred.undelivered(phone.line, bound)]
        going = live_activity.working(phone.line, bound) if apns.ready() else None
        if going:
            out["working"] = going
    return _marked(out)


def _marked(out: dict) -> dict:
    return {"mark": hashlib.sha256(json.dumps(out, sort_keys=True).encode()).hexdigest()[:24], **out}


def _stamps(phone: devices.Phone) -> tuple:
    """Changes whenever anything a phone sees may have. Only looks at when files were saved."""
    bound = _bound(phone)
    out = []
    for path in (messages.path(phone.line, bound), reminders.path(), household.path(), line_walls_check.path(),
                 household.folder(phone.line, bound) / "jobs", devices.folder() / "notes" / f"{phone.id}.json"):
        try:
            st = path.stat()
            out.append((st.st_mtime_ns, st.st_ino))
        except OSError:
            out.append(None)
    return tuple(out)


class Waiting:
    """The requests that are waiting: one for each phone, the newest."""

    def __init__(self):
        self._lock, self._newest = threading.Lock(), {}

    def begin(self, device: str) -> int:
        with self._lock:
            self._newest[device] = n = self._newest.get(device, 0) + 1
            return n

    def still(self, device: str, n: int) -> bool:
        with self._lock:
            return self._newest.get(device) == n


# ---- what the door hands over ----------------------------------------------------------------------------

def _feed(asked, waiting: Waiting):
    try:
        q = phone_turns._asked(asked.query)
        since, wait = q.get("since", ""), q.get("wait", "1")
        if set(q) - {"since", "wait"} or since and not _MARK.fullmatch(since) or wait not in ("0", "1"):
            raise ValueError
    except ValueError:
        return phone_turns.NO_SENSE
    phone, n = asked.phone, waiting.begin(asked.phone.id)
    stamps, now = _stamps(phone), now_for(phone)
    end = time.monotonic() + HOLD_S
    while now["mark"] == since and wait == "1" and time.monotonic() < end and waiting.still(phone.id, n):
        time.sleep(LOOK_S)
        got = _stamps(phone)
        if got != stamps:
            stamps, now = got, now_for(phone)
    return {"mark": since, "same": True} if now["mark"] == since else now


def _list(said: dict, name: str, shape: re.Pattern, most: int) -> list[str]:
    got = said.get(name, [])
    if not isinstance(got, list) or len(got) > most or not all(isinstance(g, str) and shape.fullmatch(g) for g in got):
        raise ValueError
    return list(dict.fromkeys(got))


def _holding(asked):
    now = time.time()
    try:
        said = phone_turns._said(asked.body)
        held, ends = _list(said, "reminders", _KEY, HOLDS_MOST), said.get("ends", 0)
        if type(ends) is not int or ends and not now - ENDS_MOST_S <= ends <= now + ENDS_MOST_S:
            raise ValueError
    except ValueError:
        return phone_turns.NO_SENSE
    was = devices.notes(asked.phone.id)
    ended = devices.number(was.get("ends"))
    if ends != ended:
        alert_outbox.withdraw(_tag(asked.phone))   # it was built again, so what's still on its way about that is old
    # It lets one go once it has rung, maybe before the runner here has got to it.
    rang = [k for k in was.get("holds") or () if k not in held
            and 0 <= now - int(k.rpartition("-")[2]) < RANG_KEPT_S and (not ended or ended > int(k.rpartition("-")[2]))]
    devices.note(asked.phone.id, holds=[*held, *rang[:HOLDS_MOST]], held_at=now, ends=ends)
    return {"ok": True}


def _shown(asked):
    try:
        ids = _list(phone_turns._said(asked.body), "messages", _MESSAGE, IDS_MOST)
    except ValueError:
        return phone_turns.NO_SENSE
    was = devices.notes(asked.phone.id).get("shown") or []
    if set(ids) - set(was):
        devices.note(asked.phone.id, shown=[*was, *(i for i in ids if i not in was)][-SHOWN_KEPT:])
    return {"ok": True}


def _seen(asked):
    try:
        said = phone_turns._said(asked.body)
        ids, keys = _list(said, "messages", _MESSAGE, IDS_MOST), _list(said, "reminders", _KEY, HOLDS_MOST)
    except ValueError:
        return phone_turns.NO_SENSE
    for k in keys:
        reminders.opened_on_phone(asked.phone.person, k)
    if ids:                                   # a reminder read there needn't be emailed any more
        for m in messages.all_of(asked.line, _bound(asked.phone), strict=True):
            if m["id"] in ids and m.get("reminder"):
                reminders.opened_on_phone(asked.phone.person, m["reminder"])
    return {"ok": True, "at_the_mac": messages.seen_by_owner(asked.line, ids, _bound(asked.phone)) if ids else []}


NO_PUSH = (404, {"error": "this Mac doesn't push"})
NO_JOB = (404, {"error": "there's no job like that"})


def _where(said: dict, or_none: bool = False) -> str:
    got = said.get("address")
    if not isinstance(got, str) or not (apns.ADDRESS.fullmatch(got) or or_none and not got):
        raise ValueError
    return got


def _push(asked):
    try:
        said = phone_turns._said(asked.body)
        where, test = _where(said, or_none=True), said.get("test", False)
        if type(test) is not bool:
            raise ValueError
    except ValueError:
        return phone_turns.NO_SENSE
    if where and not apns.ready():
        return NO_PUSH
    apns.given(asked.phone, where, test)
    return {"ok": True}


def _card(asked):
    try:
        said = phone_turns._said(asked.body)
        where, job = _where(said), said.get("job")
        if not isinstance(job, str):
            raise ValueError
    except ValueError:
        return phone_turns.NO_SENSE
    if not apns.ready():
        return NO_PUSH
    return {"ok": True} if live_activity.given(asked.phone, job, where) else NO_JOB


def routes() -> tuple[phone_door.Route, ...]:
    waiting = Waiting()

    def route(method, path, name, do, **more):
        return phone_door.Route(method, path, name, phone_turns.safely(name, do), **more)
    return (
        route("GET", "/feed", "what's new", lambda asked: _feed(asked, waiting), often=True, shut=True),
        route("POST", "/holding", "the reminders it holds", _holding, often=True, shut=True),
        route("POST", "/shown", "shown", _shown, shut=True),
        route("POST", "/seen", "seen", _seen, shut=True),
        route("POST", "/push", "where to push", _push, shut=True),
        route("POST", "/card", "a job's card", _card, needs="jobs"),
    )


# ---- an app that's about to run out ------------------------------------------------------------------------

PUT_ON = ("To put it on again, plug the iPhone in to this Mac, right-click the orb, choose \"Change how it's set up\", then \"Put "
       "the app on a phone\". Or in Terminal, in the assistant's folder, type: .venv/bin/python tools/build_app.py. Then open the "
       "app once. An app made with a free Apple account lasts seven days.")
HOW = PUT_ON + " If it runs out, alerts and reminders still come by email."


HOW_THEIRS = "{owner} can put it on again, at the Mac. Nothing from the assistant reaches a phone whose app has run out."


def _tag(phone: devices.Phone) -> str:
    return f"{TAG}:{phone.id}"


def _when(ends: float) -> str:
    return f"{datetime.fromtimestamp(ends):%A, %B %-d at %-I:%M %p}"


def _ending(phone: devices.Phone, now: float) -> tuple[float, int] | None:
    """(when its app runs out, how many days off that is), if it's tomorrow or sooner, or past."""
    ends = devices.number(devices.notes(phone.id).get("ends"))
    days = (datetime.fromtimestamp(ends).date() - datetime.fromtimestamp(now).date()).days if ends else 9
    return (ends, days) if days <= 1 else None


def _tell_them(house: household.Household, phone: devices.Phone, title: str, text: str) -> None:
    """Whoever else an app running out is for: an adult whose phone it is, or a
    child's grown-ups. Never the child, or a guest."""
    their = house.people.get(phone.person)
    for p in house.people.values():
        if p.tier == household.ADULT and (p.id == phone.person or their and household.looks_after(house, p.id, their.id)):
            alerts.adult(p.id, title, text, tag=_tag(phone), packet=packets.make(
                text, origin="code", sender="phone app", source="the date the app gave"))


def look(now: float | None = None) -> int:
    """Warns the owner the day before the app on anybody's phone runs out, once
    for each time it's built, and whoever else it's for. How many it told."""
    now, told = time.time() if now is None else now, 0
    at = datetime.fromtimestamp(now)
    if at.hour < FROM_HOUR or household.is_quiet(at):
        return 0
    try:
        phones = devices.every()
    except devices.Damaged:
        return 0                              # said where the phone's door is (system_check.py)
    for phone in phones:
        got = _ending(phone, now)
        if got is None or devices.number(devices.notes(phone.id).get("told")) == got[0]:
            continue
        ends, days = got
        house = household.load()
        theirs, boss = house.people.get(phone.person), next((p for p in house.people.values() if p.tier == household.OWNER), None)
        one = theirs is not None and sum(p.person == phone.person for p in phones) == 1

        def says(whose: str) -> str:
            app = f"The app on {whose}" if one else f"The app on {phone.name}"
            return f"{app} has run out" if ends <= now else f"{app} runs out {'tomorrow' if days == 1 else 'today'}"
        mine = theirs is not None and theirs.tier == household.OWNER
        name = theirs.name.split()[0] if theirs else ""
        # A push to the phone whose own app is running out may never be seen.
        elsewhere = alerts.email_chosen() or not mine and any(alerts.can_push(line) for line in alerts.owners_phone_lines())
        when = f"{'It ran out' if ends <= now else 'It stops opening'} on {_when(ends)}."
        title, text = says("your iPhone" if mine else f"{name}'s phone"), f"{when} {HOW if mine else PUT_ON}"
        if alerts.in_hand(alerts.owner(title, text, tag=_tag(phone), not_on_the_mac=elsewhere, email_too=mine, packet=packets.make(
                text, origin="code", sender="phone app", source="the date the app gave"))):
            if not mine and theirs:
                how = HOW_THEIRS.format(owner=boss.name.split()[0] if boss else "The owner")
                own = theirs.tier == household.ADULT
                _tell_them(house, phone, says("your phone") if own else title, f"{when} {how}")
            devices.note(phone.id, told=ends)
            told += 1
    return told


def problems(now: float | None = None) -> list[str]:
    now = time.time() if now is None else now
    try:
        phones = devices.every() if private_logs.HOME.exists() else []
    except devices.Damaged as e:
        return [str(e)]
    return [f"the app on the phone {'ran out' if got[0] <= now else 'runs out'} on {_when(got[0])}, and has to be made again"
            for p in phones for got in [_ending(p, now)] if got]
