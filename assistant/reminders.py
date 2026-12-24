# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reminders: the one way the assistant reminds anyone of anything.

Every reminder goes on one list and one runner sends them all, so no reminder
ever has a script of its own that could quietly fail. It's set only once the
runner is running and every way it'll go out is ready; otherwise it isn't set,
and whoever asked hears why.

Two kinds, and the person setting it says which:
  family     For the household. It shows on the Mac's screen and in its alert
             panel, and, when the owner sets it or they've a phone to see it
             on, in the Messages of each named person's phone line too. If the owner picked a speaker in the
             house, it's said there once as well, outside quiet hours
             (home_speaker.py). That's one more way, and never counts as told.
  personal   For one person, somewhere only they see it: their own phone, or
             for the owner, email. Its words are never on the Mac's shared
             screen, in anybody else's email, or said on a speaker. With
             nowhere private to send it, it isn't set, and a family reminder
             is offered instead.

An iPhone app made with a free Apple account can't be pushed to, so a phone is
handed what's coming up (coming), rings each one by itself, and says which it
holds (phone_feed.py). One that no phone of theirs has said it holds is pushed
when it's due, with a paid account (apns.py), and rings even in quiet hours:
somebody set it for then. A personal one's words aren't in the push. One for
the owner that Apple didn't take, or with a free account, is emailed: it's
never left to a phone that may not have it. An email the mail server won't
take is kept and tried again for a day (alert_outbox.py), and the Mac says so.

Somebody else's phone may not have been in touch by the time a personal one is
due, and can't be pushed to. It's in the app for them all the same: an adult
with an email that's proved theirs gets one that says to look in the app, and
otherwise the Mac shows that something's waiting for them on their phone. Never
what it is. Whoever set it for them hears the phone hasn't got it yet.

Whether one goes to somebody else's own phone at all is the owner's answer
(household.may_be_reminded), looked at when it's set and again when it's due.
An adult's gets the family ones that name them unless the owner said none; a
child's or a guest's gets nothing, unless the owner opened it, and then only
what somebody they allow has set. The assistant never starts a conversation
with a child: these are all it ever sends one. A family reminder can always
name anybody; it shows on the Mac.

Gentle unless asked otherwise: it goes once, and a one-time reminder nobody
has opened by the same time the next day goes once more, then it's done.
Urgent, only when asked for: it comes back every five minutes until someone
opens it, six times at most, and then the owner hears nobody did. Opening it
is reading it in Messages or the alert panel, opening it on a phone that rang
it, or saying it's done. An email can't be seen being opened, so a personal
one that was emailed goes once, whichever kind it is.

What goes wrong is never silent: a reminder that couldn't go out, went out
late, was missed while the assistant wasn't running, or that nobody opened,
is an alert to the owner (alerts.py).

A reminder to leave has a drive beside it ("drive"): from where to where, and
when they have to be there. Until it goes, the watch on traffic moves it as the
traffic changes (drive_watch.py), and that's the only thing that moves one. The
owner's own calendar can set one for the owner (trip_leave.py). Either goes
once: by the next day, it's no use to anybody.

Who may set what: the owner's own line, either kind, for anyone in the
household. Every other line, the Mac's included: family reminders, and a
person's own line a personal one for them, or for a child they look after,
where the owner opened that. Each line sees the
reminders it set, the personal ones for its own person and every family one,
and may cancel the ones it set; the owner may cancel any they see. A child's
personal ones are seen by the grown-ups who look after them too, where the
owner said so for that child. Another adult's are nobody else's, the owner's
included: if one doesn't go out, the owner hears only whose it was. When somebody
is taken off, or made a child or an adult, their personal ones end with it
(end_theirs) and the family ones they set stay. One left behind some other way is
the owner's to cancel, unread.

Every change of a reminder is one locked step from a fresh read, and only if
it's still in the state the step expects, so a cancel a second before it goes
out wins, and a repeating one gets exactly one next time. A send is claimed
before anything goes, and each way it reached is saved as it happens, so one
cut off partway is picked up, twice at most and within the hour, without
showing anywhere twice.
"""
from __future__ import annotations

import asyncio
import contextlib
import fcntl
import os
import re
import secrets
import threading
import time
from datetime import date, datetime, timedelta

from assistant import (
    alert_outbox, alerts, apns, devices, heartbeat, home_speaker, household, json_state, location, location_alerts, messages, packets, presence, private_logs,
    secret_shapes)
from assistant.vlog import log

FAMILY, PERSONAL = "family", "personal"
EVERY = ("day", "weekday", "week")
SCHEDULED, FIRING, WAITING = "scheduled", "firing", "waiting"
IN_APP = "app"                                # in their Messages, where a phone that can't be pushed to finds it
ALOUD = "the speaker"                         # what "sent" calls it: no line or person can be called that, with a space in it
OPEN = (SCHEDULED, FIRING, WAITING)           # waiting: a gentle one, for its next-day go
REPEAT_EVERY_S = 5 * 60
MOST_REPEATS = 6
LATE_OK_S = 60 * 60                           # later than this, a missed one isn't sent
LATE_SAYS_S = 3 * 60                          # sent this late is said to be late
HEARTBEAT_S = 3 * 60                          # the runner must have looked this recently
TICK_S = 30
MOST_RECOVERIES = 2
RECOVER_FOR_S = 60 * 60
TROUBLE_AFTER_S = 2 * 60                      # a list unreadable this long is told
TEXT_MAX, TITLE_MAX = 300, 60
KEPT_DAYS = 30                                # finished ones; open ones are never dropped
MOST_OPEN = 200
EMAIL_GOOD_S = 86400                          # an email that won't go is tried this long
HAND_OVER_S, HAND_OVER_MOST = 7 * 86400, 20   # what a phone is handed: iOS keeps at most 64 of an app's own
_EVERYONE = re.compile(r"every ?(?:one|body)|all(?: of us)?|us|the (?:whole )?(?:family|household|house)|both of us")
_ME = ("me", "myself", "i")


# ---- the list ---------------------------------------------------------------------------------------

def _folder():
    return private_logs.owner_only(private_logs.HOME / "reminders")


def path():
    return private_logs.HOME / "reminders" / "reminders.json"


@contextlib.contextmanager
def _held():
    with open(os.open(_folder() / "reminders.lock", os.O_RDWR | os.O_CREAT, 0o600), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield path()


def _save(f, items: list[dict], now: float | None = None) -> None:
    now = time.time() if now is None else now
    json_state.save_list(f, [r for r in items if r.get("status") in OPEN
                             or now - float(r.get("ended") or r.get("due") or 0) <= KEPT_DAYS * 86400])


def everything() -> list[dict]:
    """Every reminder kept. json_state.Unreadable if the list can't be read."""
    with _held() as f:
        return json_state.load_list(f)


def _row(rid: str) -> dict | None:
    return next((dict(r) for r in everything() if r.get("id") == rid), None)


def _note(r: dict, what: str) -> None:
    r.setdefault("history", []).append(f"{time.strftime('%m-%d %H:%M:%S')} {what}")
    r["history"] = r["history"][-40:]


def _move(rid: str, expect: tuple, when=None, note: str = "", **fields) -> dict | None:
    """Changes a reminder only if, read fresh under the lock, it's in one of
    `expect` and `when(it)` holds. The fresh reminder, or None: then stop."""
    with _held() as f:
        items = json_state.load_list(f)
        r = next((x for x in items if x.get("id") == rid), None)
        if r is None or r.get("status") not in expect or (when and not when(r)):
            return None
        r.update(fields)
        if note:
            _note(r, note)
        _save(f, items)
        return dict(r)


def _reached(rid: str, where: str, **fields) -> None:
    """Saves how far one way of sending got, whatever state the reminder is in
    now: a send that landed just after a cancel still happened."""
    with _held() as f:
        items = json_state.load_list(f)
        for r in items:
            if r.get("id") == rid:
                r.setdefault("sent", {}).setdefault(where, {}).update(fields)
                _save(f, items)
                return


ONE_TIME_ONLY = ("fired", "fired_for", "ended", "sent", "sending", "repeats", "recoveries", "late", "again_at",
                 "went_again", "last_go", "history", "status", "opened_on_phone")


def _next_time(due: float, every: str, now: float) -> float:
    """The same time of day on the next day, weekday or week after `due` that's
    still ahead of now (a daylight-saving change keeps the time of day)."""
    d = datetime.fromtimestamp(due)
    while True:
        d += timedelta(days=7 if every == "week" else 1)
        while every == "weekday" and d.weekday() >= 5:
            d += timedelta(days=1)
        if d.timestamp() > now:
            return d.timestamp()


def _end(rid: str, expect: tuple, status: str, what: str, when=None, now: float | None = None) -> dict | None:
    """Ends a reminder under _move's rule. A repeating one's next time is made
    in the same save, once, and never after a cancel."""
    now = time.time() if now is None else now
    with _held() as f:
        items = json_state.load_list(f)
        r = next((x for x in items if x.get("id") == rid), None)
        if r is None or r.get("status") not in expect or (when and not when(r)):
            return None
        r.update(status=status, ended=round(now, 1))
        r.pop("sending", None)
        _note(r, what)
        if status == "acknowledged":          # so an email of it that hasn't gone needn't
            alert_outbox.withdraw(_tag(rid))
        if r.get("every") and status != "cancelled" and not any(x.get("after") == rid for x in items):
            nxt = {k: v for k, v in r.items() if k not in ONE_TIME_ONLY}
            nxt.update(id=secrets.token_hex(4), status=SCHEDULED, due=_next_time(r["due"], r["every"], now),
                       after=rid, series=r.get("series") or rid, history=[])
            _note(nxt, f"the next one after {rid}")
            items.append(nxt)
        _save(f, items, now)
        return dict(r)


# ---- when and who ------------------------------------------------------------------------------------

_CLOCK = re.compile(r"(?P<h>\d{1,2})(?::(?P<m>[0-5]\d))?\s*(?P<ap>a\.?m\.?|p\.?m\.?)?")
_IN = re.compile(r"in\s+(?P<n>\d{1,4}|an?|one|two|three|four|five|ten|fifteen|twenty|thirty|forty-five)\s*"
                 r"(?P<u>min(?:ute)?s?|hours?|hrs?|days?)")
_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "ten": 10, "fifteen": 15,
          "twenty": 20, "thirty": 30, "forty-five": 45}


def _on(day: date, h: int, m: int = 0) -> float:
    return datetime(day.year, day.month, day.day, h, m).timestamp()


def _clock_on(text: str, day: date) -> float | None:
    s = text.replace("o'clock", "").strip()
    if s in ("noon", "midday"):
        return _on(day, 12)
    if s == "midnight":
        return _on(day, 0)
    m = _CLOCK.fullmatch(s)
    if not m:
        return None
    h, mins, ap = int(m["h"]), int(m["m"] or 0), (m["ap"] or "").replace(".", "")
    if ap:
        if not 1 <= h <= 12:
            return None
        h = h % 12 + (12 if ap == "pm" else 0)
    elif h > 23 or 1 <= h <= 12:              # "6" or "6:45" could be morning or evening: they say which
        return None
    return _on(day, h, mins)


def parse_time(text, now: float | None = None) -> float | None:
    """When, from "6:45 am", "18:30", "noon", "tomorrow 7 pm", "in 20 minutes"
    or "2026-12-24 08:00". A time of day alone is its next one. None if it
    can't tell."""
    now = time.time() if now is None else now
    s = " ".join(re.sub(r"\bat\b", " ", str(text or "").lower()).split())
    if not s or len(s) > 40:
        return None
    m = _IN.fullmatch(s)
    if m:
        n = int(m["n"]) if m["n"].isdigit() else _WORDS[m["n"]]
        unit = 60 if m["u"].startswith("m") else 3600 if m["u"].startswith("h") else 86400
        return now + n * unit
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}[ t]\d{1,2}:\d{2}", s):
        with contextlib.suppress(ValueError):
            return datetime.fromisoformat(s.replace("t", " ")).timestamp()
        return None
    today = datetime.fromtimestamp(now).date()
    for word, days in (("today ", 0), ("tonight ", 0), ("tomorrow ", 1)):
        if s.startswith(word):
            return _clock_on(s[len(word):], today + timedelta(days=days))
    at = _clock_on(s, today)
    if at is None:
        return None
    return at if at > now + 30 else _clock_on(s, today + timedelta(days=1))


def _called(word: str, house: household.Household) -> list[household.Person]:
    return [p for p in house.people.values()
            if word in (p.id, p.name.lower(), p.name.split()[0].lower(), *(c.lower() for c in p.called))]


def resolve(line: str | None, who) -> tuple[list[str], str]:
    """The people a reminder is for, by their ids in the household file, or
    ([], why not)."""
    house = household.load()
    here = house.lines.get(line or "")
    if isinstance(who, str):
        who = re.split(r",|\band\b|&", who)
    out = []
    for w in who if isinstance(who, (list, tuple)) else []:
        w = " ".join(str(w).split()).lower()
        if not w:
            continue
        if w in _ME:
            if here is None or here.person is None:
                return [], "Anybody could be talking at the Mac, so say who it's for by name."
            out.append(here.person.id)
        elif _EVERYONE.fullmatch(w):
            out += sorted(house.people)
        else:
            found = _called(w, house)
            if len(found) != 1:
                return [], ("Nobody in the household is called that." if not found
                            else "More than one person could be meant; say which.")
            out.append(found[0].id)
    out = list(dict.fromkeys(out))
    return (out, "") if out else ([], "Say who the reminder is for.")


def _clock(ts: float) -> str:
    d, today = datetime.fromtimestamp(ts), datetime.now().date()
    said = d.strftime("%-I:%M %p").replace(":00 ", " ")
    if d.date() == today:
        return said
    if d.date() == today + timedelta(days=1):
        return f"tomorrow at {said}"
    return d.strftime("%A, %B %-d, at ") + said


def _names(ids: list[str]) -> str:
    house = household.load()
    names = [house.people[i].name.split()[0] if i in house.people else "someone" for i in ids]
    return " and ".join(names) if len(names) < 3 else ", ".join(names[:-1]) + " and " + names[-1]


# ---- where it goes ----------------------------------------------------------------------------------

def _own_lines(r: dict, person: str) -> list[str]:
    """This person's own lines, if this reminder may go to them."""
    house = household.load()
    if not household.may_be_reminded(house, person, r.get("set_by"), r["scope"] == PERSONAL):
        return []
    return sorted(lid for lid, ln in house.lines.items() if ln.person and ln.person.id == person)


def _phone_lines(r: dict, person: str) -> list[str]:
    return [line for line in _own_lines(r, person) if devices.on(line)]


def _private_way(r: dict, person: str, going: bool = False) -> str:
    """How this one reaches this person with nobody else seeing it: "phone",
    "email" (the owner's), IN_APP for a phone that has to come and get it, or ""
    for no way yet. One that's `going` now is emailed even if the sign-in
    doesn't work this minute: it's kept until it goes."""
    lines = _phone_lines(r, person)
    if lines and all(alerts.can_push(line) for line in lines):
        return "phone"
    return _by_email(person, going) or (IN_APP if lines and not _is_owner(person) else "")


def private_way(person: str) -> str:
    """How one they set for themselves would reach this person privately, or ""."""
    tier = household.load().people[person].tier if person in household.load().people else ""
    return _private_way({"scope": PERSONAL, "set_by": f"{person}.{tier}"}, person)


def _is_owner(person: str) -> bool:
    owner = household.owner()
    return owner is not None and owner.id == person


def _by_email(person: str, going: bool) -> str:
    if _is_owner(person) and (alerts.email_chosen() if going else alerts.email_ready()):
        return "email"
    return ""


def key(r: dict, due: float | None = None) -> str:
    """What a phone calls one time of a reminder: the same whichever of a
    repeating one's entries it's read from."""
    return f"{r.get('series') or r['id']}-{round(r['due'] if due is None else due)}"


def coming(person: str, now: float | None = None) -> list[dict]:
    """What this person's phone can ring by itself: what's for them in the next
    week, soonest first, each time of a repeating one by itself, and one whose
    time has just come. Only what may go to them. json_state.Unreadable if the
    list can't be read."""
    now, out = time.time() if now is None else now, []
    for r in everything():
        if r.get("status") != SCHEDULED or person not in r["who"] or not _own_lines(r, person):
            continue
        due, n = float(r["due"]), 0
        while due <= now + HAND_OVER_S and n < HAND_OVER_MOST:
            if due > now or due == r["due"]:  # one whose moment has come stays until the runner has got to it
                out.append({"key": key(r, due), "at": round(due), "title": r["title"], "text": r["text"],
                            "kind": r["scope"], "urgent": bool(r.get("urgent"))})
                n += 1
            if not r.get("every"):
                break
            due = _next_time(due, r["every"], due)
    return sorted(out, key=lambda o: (o["at"], o["key"]))[:HAND_OVER_MOST]


def opened_on_phone(person: str, which: str, now: float | None = None) -> bool:
    """The one a phone rang by itself was opened there, so it stops coming
    back, and an email of it that hasn't gone needn't."""
    now = time.time() if now is None else now
    for r in everything():
        at = float(r.get("fired_for") or r["due"])
        if person in r["who"] and key(r, at) == which and at <= now + 120:
            alert_outbox.withdraw(_tag(r["id"]))
            return _move(r["id"], OPEN, opened_on_phone=person, note="opened on their phone") is not None
    return False


def _tag(rid: str) -> str:
    return f"reminder:{rid}"


def _rang(r: dict, now: float) -> list[str]:
    """Whose own phones rang this one by themselves, whatever the Mac was doing."""
    due = float(r.get("fired_for") or r["due"])
    return [p for p in r["who"] if p == r.get("opened_on_phone") or devices.holds(p, key(r, due), due, now)]


def _heartbeat():
    return private_logs.HOME / "reminders" / "heartbeat.json"


def runner_problem(now: float | None = None) -> str:
    now = time.time() if now is None else now
    got = json_state.read(_heartbeat(), {})
    try:
        at = float(got.get("at") or 0) if isinstance(got, dict) else 0.0
    except (TypeError, ValueError):
        at = 0.0
    # either way: `now` can be from before a look at the traffic or the calendar, and the runner went on meanwhile
    return "" if abs(now - at) <= HEARTBEAT_S else "the reminder runner isn't running"


def problems(r: dict, now: float | None = None) -> list[str]:
    """What would stop this reminder going out, checked the way the runner
    will send it. Nothing is set until this is empty."""
    out = [why for why in (runner_problem(now),) if why]
    if r["scope"] == PERSONAL and not _private_way(r, r["who"][0]):
        out.append(f"{_names(r['who'])} has nowhere private to get a reminder yet ("
                   + ("email alerts aren't on" if _is_owner(r["who"][0]) else "their phone isn't connected")
                   + "). A family reminder shows on the Mac's screen instead")
    return out


# ---- setting one --------------------------------------------------------------------------------

def add(line: str | None, who, text: str, at, *, scope: str = "", urgent: bool = False, every: str | None = None,
        title: str = "", now: float | None = None, due: float | None = None, drive: dict | None = None) -> dict:
    """Sets one reminder from `line`. {"ok", "id", "said"}: `said` is the plain
    sentence to tell them. Nothing is set unless every check passes. `due` and
    `drive` are for a reminder to leave: when, worked out from the drive."""
    now = time.time() if now is None else now

    def no(why: str) -> dict:
        return {"ok": False, "said": why}

    house = household.load()
    here = house.lines.get(line or "")
    if here is None or not household.may(line, "reminders"):
        return no("Reminders can't be set from here.")
    scope = str(scope or "").strip().lower()
    if scope not in (FAMILY, PERSONAL):
        return no("Ask whether it's a family reminder, shown on the Mac's screen, or a personal one, just for "
                  "one person.")
    people, why = resolve(line, who)
    if not people:
        return no(why)
    owners_line = here.person is not None and here.person.tier == household.OWNER
    if scope == PERSONAL:
        if len(people) != 1:
            return no("A personal reminder is for one person. For more than one, make it a family reminder.")
        me = here.person.id if here.person else ""
        if not owners_line and people != [me] and not household.looks_after(house, me, people[0]):
            return no("From here a personal reminder can only be for this line's own person, or a child they look after. A "
                      "family reminder shows on the Mac's screen instead.")
        if not household.may_be_reminded(house, people[0], household.binding(line), True):
            return no(f"The owner hasn't opened personal reminders for {_names(people)} from here, and only they can. "
                      "A family reminder shows on the Mac's screen instead.")
    from assistant import family_tools        # it asks this module about a child's
    if family_tools._afraid(line) is not None:
        return no(f"It isn't set: {family_tools.NOT_WRITTEN}.")
    text = secret_shapes.redact(" ".join(str(text or "").split()))[:TEXT_MAX]
    if not text:
        return no("Say what the reminder should say.")
    due = parse_time(at, now) if due is None else due
    if due is None:
        return no("I couldn't tell when. Say a time like 6:45 PM, tomorrow at 8 AM, or in 20 minutes.")
    if due < now + 30:
        return no("That time has already gone by.")
    if due > now + 400 * 86400:
        return no("That's more than a year away.")
    every = str(every or "").strip().lower() or None
    if every not in (None, *EVERY):
        return no("A reminder can repeat every day, every weekday or every week.")
    if every == "weekday" and datetime.fromtimestamp(due).weekday() >= 5:
        due = _next_time(due, "weekday", due)                     # the first one is a weekday too
    r = {"id": secrets.token_hex(4), "created": round(now, 1), "set_on": line, "set_by": household.binding(line),
         "by_owner": owners_line, "scope": scope, "who": people, "text": text, "due": due, "every": every,
         "title": " ".join(secret_shapes.redact(str(title or "")).split())[:TITLE_MAX] or "Reminder",
         "urgent": bool(urgent), "status": SCHEDULED, "history": [], **({"drive": drive} if drive else {})}
    why = _put(r, now)
    if why:
        return no(why)
    way = describe_way(r)
    if urgent and _opens_seen(r):
        how = "urgent: it comes back every five minutes until someone opens it"
    elif drive or not _opens_seen(r):
        how = "it goes once"
    else:
        how = "gentle: it goes once" + ("" if every else ", and once more tomorrow if nobody opens it")
    repeat = f", every {every}" if every else ""
    return {"ok": True, "id": r["id"],
            "said": f"Reminder set for {_names(people)}, {_clock(due)}{repeat}, {way}: \"{text}\" ({how})."}


def _put(r: dict, now: float) -> str:
    """Puts a new one on the list, if everything it needs to go out is ready. Why not, or ""."""
    trouble = problems(r, now)
    if trouble:
        return "It isn't set: " + "; ".join(trouble) + "."
    _note(r, f"set for {_clock(r['due'])} from {r['set_on'] or 'the calendar'}")
    try:
        with _held() as f:
            items = json_state.load_list(f)
            if sum(x.get("status") in OPEN for x in items) >= MOST_OPEN:
                return "There are already too many reminders waiting. Cancel some first."
            items.append(r)
            _save(f, items, now)
    except OSError:
        return "I can't read the reminder list right now, so nothing was set. Nothing was erased."
    return ""


# ---- a reminder to leave ----------------------------------------------------------------------------

def add_from_calendar(which: str, text: str, due: float, title: str, drive: dict, now: float | None = None) -> tuple[str, str]:
    """A personal one for the owner, for something in their own calendar (`which`). Its id, or "" and why not."""
    now, me = time.time() if now is None else now, household.owner()
    if me is None:
        return "", "There's no owner yet."
    r = {"id": secrets.token_hex(4), "created": round(now, 1), "set_on": None, "set_by": f"{me.id}.{household.OWNER}",
         "by_owner": True, "from_calendar": which, "scope": PERSONAL, "who": [me.id],
         "text": secret_shapes.redact(" ".join(text.split()))[:TEXT_MAX], "due": due, "every": None, "title": title[:TITLE_MAX],
         "urgent": False, "status": SCHEDULED, "history": [], "drive": drive}
    why = _put(r, now)
    return ("", why) if why else (r["id"], "")


def from_calendar(which: str = "") -> list[dict]:
    """Those the calendar set that haven't gone yet: all of them, or the one for this appointment."""
    return [r for r in everything() if r.get("status") == SCHEDULED and r.get("from_calendar") and which in ("", r["from_calendar"])]


def change_drive(rid: str, was_due: float, due: float, text: str, drive: dict) -> bool:
    """The drive was looked at again: what it says now, and when it goes. Only
    if it hasn't gone, and nothing else has moved it."""
    moved = abs(due - was_due) >= 1
    return _move(rid, (SCHEDULED,), when=lambda x: x["due"] == was_due and bool(x.get("drive")), due=due,
                 text=secret_shapes.redact(" ".join(text.split()))[:TEXT_MAX], drive=drive,
                 note=f"moved to {_clock(due)} by the traffic" if moved else "") is not None


def withdraw(rid: str, what: str, now: float | None = None) -> bool:
    """One the calendar set isn't needed any more, and hasn't gone."""
    return _end(rid, (SCHEDULED,), "cancelled", what, when=lambda x: bool(x.get("from_calendar")), now=now) is not None


def describe_way(r: dict) -> str:
    """Where it'll show, in words."""
    if r["scope"] == PERSONAL:
        person = r["who"][0]
        way = _private_way(r, person)
        if way == IN_APP:
            return "to their phone, and if it hasn't picked it up by then, " + (
                "an email tells them to look in the app" if alerts.email_chosen() and alerts.address_of(person) else
                "the Mac's screen says something is waiting for them there")
        if way != "email":
            return "to their phone"
        return "on their phone, or by email if it hasn't picked it up" if devices.of(person) else "by email"
    copied = [p for p in r["who"] if _in_their_messages(r, p)]
    aloud = home_speaker.called() if not household.is_quiet(datetime.fromtimestamp(r["due"])) else ""
    aloud = f", and out loud on {aloud}" if aloud else ""
    if not copied:
        return "on the Mac's screen" + aloud
    whose = " and ".join(f"{_names([p])}'s" for p in copied)
    return f"on the Mac's screen and in {whose} Messages{aloud}"


def _in_their_messages(r: dict, person: str) -> list[str]:
    """The lines whose Messages a family reminder is copied to: their own, if it
    may go there, when the owner set it or they have a phone to see it on."""
    return _own_lines(r, person) if r.get("by_owner") or devices.of(person) else []


def _opens_seen(r: dict) -> bool:
    """Whether opening it can be seen: on the Mac or a phone, but not an email."""
    if r["scope"] == FAMILY:
        return True
    went = ((r.get("sent") or {}).get(r["who"][0]) or {}).get("way")
    return went not in ("email", IN_APP) and _private_way(r, r["who"][0]) == "phone"


# ---- what a line sees and may change ------------------------------------------------------------------

def _owners_line(line: str | None) -> bool:
    ln = household.load().lines.get(line or "")
    return bool(ln and ln.person and ln.person.tier == household.OWNER)


def _sees(line: str | None, r: dict) -> bool:
    house = household.load()
    ln = house.lines.get(line or "")
    if ln is None:
        return False
    return (r["scope"] == FAMILY or _set_here(line, r) or ln.person is not None and _theirs(house, ln.person.id, r)
            or _nobodys(house, r) and _owners_line(line))


def _nobodys(house: household.Household, r: dict) -> bool:
    """A personal one whose person isn't in the household any more. The owner may
    end it, since nobody else can."""
    return r["scope"] == PERSONAL and not any(pid in house.people for pid in r["who"])


def _quoted(r: dict) -> str:
    return f"\"{r['text']}\"" if _owner_may_read(r) or not _nobodys(household.load(), r) else "(its words were only theirs)"


def _theirs(house: household.Household, pid: str, r: dict) -> bool:
    """A personal reminder that's this person's own, or a child's they look
    after and may ask about."""
    if r["who"] == [pid]:
        return True
    kid = house.people.get(r["who"][0]) if len(r["who"]) == 1 else None
    return kid is not None and household.looks_after(house, pid, kid.id) and household.REMINDERS in kid.answers.grown_ups_see


def _owner_may_read(r: dict) -> bool:
    """Whether the owner hears this reminder's own words when something goes
    wrong with it: any family one, and a personal one they'd see or set."""
    house = household.load()
    owner = next((p for p in house.people.values() if p.tier == household.OWNER), None)
    return r["scope"] == FAMILY or owner is not None and (
        r.get("set_by") == f"{owner.id}.{household.OWNER}" or _theirs(house, owner.id, r))


def _set_here(line: str | None, r: dict) -> bool:
    return r.get("set_on") == line and r.get("set_by") == household.binding(line)


def upcoming(line: str | None) -> list[dict]:
    """The open reminders this line may see, soonest first."""
    return sorted((r for r in everything() if r.get("status") in OPEN and _sees(line, r)), key=lambda r: r["due"])


def describe(r: dict) -> str:
    rep = f", every {r['every']}" if r.get("every") else ""
    return (f"{r['id']}: {_clock(r['due'])}{rep}, {r['scope']}, for {_names(r['who'])}"
            + (", urgent" if r.get("urgent") else "") + f": {_quoted(r)}")


def _find(line: str | None, ref: str, items: list[dict]) -> dict | None:
    ref = str(ref or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{3,8}", ref):
        return None
    hits = [r for r in items if r.get("status") in OPEN and r["id"].startswith(ref) and _sees(line, r)]
    return hits[0] if len(hits) == 1 else None


def cancel(line: str | None, ref: str, now: float | None = None) -> str:
    """Cancels an open reminder, and a repeating one's series with it. Found and
    changed in one locked step, so a send that hasn't started never goes."""
    now = time.time() if now is None else now
    try:
        with _held() as f:
            items = json_state.load_list(f)
            r = _find(line, ref, items)
            if r is None:
                return "No reminder of yours matches that. List them to see their numbers."
            if not (_owners_line(line) or _set_here(line, r)):
                return "Only whoever set that reminder, or the owner, can cancel it."
            going = bool(r.get("sending"))
            r.update(status="cancelled", every=None, ended=round(now, 1))
            r.pop("sending", None)
            _note(r, f"cancelled from {line}")
            _save(f, items, now)
            alert_outbox.withdraw(_tag(r["id"]))
    except OSError:
        return "I can't read the reminder list right now, so nothing changed."
    return (f"Cancelled the {_clock(r['due'])} reminder: {_quoted(r)}."
            + (" It was going out right then, so it may still show once." if going else ""))


def end_theirs(person: str, now: float | None = None) -> int:
    """Ends every personal reminder for this person, or that they set for
    somebody, because the owner took them off or changed what they are. The
    family ones they set stay. How many. OSError if the list can't be used."""
    now, n = time.time() if now is None else now, 0
    with _held() as f:
        items = json_state.load_list(f)
        for r in items:
            if r.get("status") in OPEN and r.get("scope") == PERSONAL and (
                    person in r["who"] or str(r.get("set_by") or "").rpartition(".")[0] == person):
                r.update(status="cancelled", every=None, ended=round(now, 1))
                r.pop("sending", None)
                _note(r, "ended with whose it was")
                alert_outbox.withdraw(_tag(r["id"]))
                n += 1
        if n:
            _save(f, items, now)
    return n


def done(line: str | None, ref: str) -> str:
    """Someone says they've seen it: it stops coming back."""
    try:
        r = _find(line, ref, everything())
    except OSError:
        return "I can't read the reminder list right now, so nothing changed."
    if r is None:
        return "No reminder of yours matches that."
    if r["status"] == SCHEDULED:
        return "That one hasn't gone out yet. Cancel it if it isn't needed."
    if _end(r["id"], (FIRING, WAITING), "acknowledged", f"marked done from {line}") is None:
        return "That reminder has already finished."
    return f"Marked done: {_quoted(r)}."


# ---- sending --------------------------------------------------------------------------------------

def _packet(r: dict) -> dict:
    who = ("the owner" if r.get("by_owner") else "someone at the Mac" if r.get("set_on") == household.MAC
           else "a person on their own line")
    if r.get("from_calendar"):                # an invitation's words are whoever sent it's
        return packets.make(f"A reminder for {_names(r['who'])} to leave, due {_clock(r['due'])}.", origin="outside", sender="reminders",
                            why="It's for something in the owner's own calendar, and names it as it is there.", source="the owner's calendar")
    return packets.make(f"A {r['scope']} reminder for {_names(r['who'])}, due {_clock(r['due'])}.", origin="person",
                        sender="reminders", why=f"Its words are what {who} asked for when setting it.",
                        source="a reminder")


def _late(r: dict, now: float) -> str:
    at = float(r.get("fired_for") or r["due"])
    return f" (late: this was for {_clock(at)})" if now - at > LATE_SAYS_S else ""


def _go(r: dict, now: float, again: str = "") -> None:
    """Every way this reminder goes that hasn't already gone, each saved the
    moment it happens. `again` is a repeat: the notification only, on the Mac
    and on the phones that can be pushed to, since the entry it went with is
    still there, unread."""
    rid, sent, late = r["id"], r.get("sent") or {}, _late(r, now)
    title = r["title"] + (f" ({again})" if again else "")
    heading = f"{household.assistant_name()}: {title}"
    if r["scope"] == FAMILY:
        mac = sent.get("mac") or {}
        if again:                             # closing it at the orb is opening it, so it stops coming back
            alerts.notify(heading, r["text"], entry=mac.get("message"), gentle=True)
            for person in r["who"]:
                _pushed(r, person, title, r["text"])
            return
        if not mac.get("shown"):
            if not mac.get("message"):
                _reached(rid, "mac", message=messages.record(household.MAC, title, r["text"] + late,
                                                             packet=_packet(r), tag=f"reminder:{rid}"))
            entry = ((_row(rid) or {}).get("sent") or {}).get("mac", {}).get("message")
            _reached(rid, "mac", shown=alerts.notify(heading, r["text"] + late, entry=entry, gentle=True),
                     at=round(now, 1))
        for person in r["who"]:
            _in_messages(r, _in_their_messages(r, person), title, r["text"] + late)
            # With no phone, the Mac is where it shows. Only the owner has an email to fall back on.
            if devices.of(person) and (_is_owner(person) or _private_way(r, person) == "phone"):
                _privately(r, person, title, r["text"] + late, now)
        _in_the_room(r, late)
        return
    person = r["who"][0]
    if again:
        _pushed(r, person, title, r["text"])
        return
    _in_messages(r, _own_lines(r, person), title, r["text"] + late)
    _privately(r, person, title, r["text"] + late, now)


def _in_the_room(r: dict, late: str) -> None:
    """A family reminder on the speaker the owner picked, once. Not when it's
    for the owner alone, their phone has it, and they wouldn't hear it there."""
    sent = (_row(r["id"]) or r).get("sent") or {}
    if (sent.get(ALOUD) or {}).get("tried") or household.is_quiet() or not home_speaker.called():
        return
    phones = [sent.get(p) or {} for p in r["who"]]
    if presence.wouldnt_hear_the_room(r["who"]) and all(p.get("way") == "phone" and p.get("went") for p in phones):
        return
    _reached(r["id"], ALOUD, tried=True)      # first: twice out loud would be worse than not
    threading.Thread(target=home_speaker.remind, args=(f"A reminder for {_names(r['who'])}. {r['text']}{late}",), daemon=True, name="house-speaker").start()


def _in_messages(r: dict, lines: list[str], title: str, text: str) -> None:
    for line in lines:
        if not ((r.get("sent") or {}).get(line) or {}).get("message"):
            saved = messages.record(line, title, text, packet=_packet(r), tag=f"reminder:{r['id']}",
                                    reminder=key(r, r.get("fired_for")))
            _reached(r["id"], line, message=saved)


def _pushed(r: dict, person: str, title: str, text: str) -> bool:
    """Pushes it to this person's phones. Whether Apple took it for every one.
    A lock screen is there for anybody to read, so a personal one's words wait
    in the app."""
    if r["scope"] == PERSONAL:
        title, text = "A personal reminder", "Open the app to read it."
    sent = (_row(r["id"]) or r).get("sent") or {}
    took = [apns.message(line, (sent.get(line) or {}).get("message"), title or "Reminder", text, sound=True)
            for line in _phone_lines(r, person)]
    return bool(took) and all(took)


def _privately(r: dict, person: str, title: str, text: str, now: float) -> None:
    """To this person alone: their phone rings it by itself if it said it holds
    it. Otherwise it's pushed, or emailed to the owner when it can't be. A
    personal one for somebody else is left in their app, and they're told so."""
    was = (r.get("sent") or {}).get(person) or {}
    if was.get("went") or was.get("kept"):
        return
    due = float(r.get("fired_for") or r["due"])
    if person in _rang(r, now):
        _reached(r["id"], person, went=True, at=round(now, 1), way="phone")
        return
    way, went, kept = _private_way(r, person, going=True), False, False
    if way == "phone":
        went = _pushed(r, person, title, text)
        way = "phone" if went else _by_email(person, going=True) or ("" if _is_owner(person) else IN_APP)
    if way == "email":
        went, kept = alerts.post(f"{household.assistant_name()}: {title}", text, tag=_tag(r["id"]), good_for_s=EMAIL_GOOD_S)
    if way == IN_APP and r["scope"] == PERSONAL:
        went, kept = _in_their_app(r, person, due)
    _reached(r["id"], person, went=went, kept=kept, at=round(now, 1), way=way)
    if kept and way == "email":
        said = (f"The {_clock(due)} reminder ({'a personal one' if r['scope'] == PERSONAL else 'a family one'} for "
                f"{_names([person])}) couldn't be emailed just now. It's tried again until it goes, for a day.")
        alerts.on_the_mac("A reminder hasn't been emailed yet", said, tag=f"reminder-late:{r['id']}",
                          packet=_code_packet(said))


def _in_their_app(r: dict, person: str, due: float) -> tuple[bool, bool]:
    """A personal one that's in this person's Messages, and nothing has told
    them so: an email that says to look, or the Mac says something is waiting.
    Never what. (they've been told that much, it's kept until they are)"""
    sent = (_row(r["id"]) or r).get("sent") or {}
    if not any((sent.get(line) or {}).get("message") for line in _phone_lines(r, person)):
        return False, False
    went, kept = alerts.look_in_the_app(person, tag=_tag(r["id"]), good_for_s=EMAIL_GOOD_S)
    if not went and not kept:
        said = f"Something's waiting for {_names([person])} on their phone."
        went = alerts.on_the_mac("Something's waiting", said, tag=f"reminder-waiting:{r['id']}", packet=_code_packet(said))["shown"]
    setter, _, was = str(r.get("set_by") or "").rpartition(".")
    if setter != person:
        said = (f"{_names([person])}'s phone hasn't picked up the {_clock(due)} personal reminder you set for them. It's in the app "
                "for when they open it.")
        how = {"tag": f"reminder-late:{r['id']}", "packet": _code_packet(said)}
        if was == household.OWNER:
            alerts.owner("A reminder isn't on their phone yet", said, not_on_the_mac=True, **how)
        else:
            alerts.adult(setter, "A reminder isn't on their phone yet", said, **how)
    return went, kept


def _got_there(r: dict) -> bool:
    sent = r.get("sent") or {}
    if r["scope"] == FAMILY:
        return bool((sent.get("mac") or {}).get("shown"))
    theirs = sent.get(r["who"][0]) or {}
    return bool(theirs.get("went") or theirs.get("kept"))


def _opened(r: dict) -> bool:
    """Someone read it in Messages or the alert panel, or opened it on a phone that rang it."""
    if r.get("opened_on_phone"):
        return True
    lines = household.load().lines
    for where, how in (r.get("sent") or {}).items():
        line = household.MAC if where == "mac" else where
        if how.get("message") and line in lines and messages.is_read(line, how["message"]):
            return True
    return False


def _tell(r: dict, title: str, says) -> None:
    """Tells the owner about this reminder. `says(what)` words it around how
    the reminder is named: its own words for the owner's own channels, if
    they're the owner's to read, and for a personal one only "a personal one for
    <name>" on the Mac's shared screen, since its words are that person's alone."""
    shared = says(f"(a personal one for {_names(r['who'])})") if r["scope"] == PERSONAL else None
    if not _owner_may_read(r):
        alerts.owner(title, shared.replace("Please pass it on.", "Please let them know."), packet=packets.make(
            "Trouble with a personal reminder.", origin="person", sender="reminders", source="a reminder"))
        return
    alerts.owner(title, says(f"\"{r['text']}\""), on_screen=shared,
                 packet=packets.make(f"Trouble with a {r['scope']} reminder.", origin="outside" if r.get("from_calendar") else "person",
                                     sender="reminders", why="It quotes the reminder's own words, which " + (
                                         "name something in the owner's calendar." if r.get("from_calendar") else "a person gave it."),
                                     source="a reminder"))


def _fire(r: dict, now: float) -> None:
    due = r["due"]
    r = _move(r["id"], (SCHEDULED,), when=lambda x: x["due"] == due, status=FIRING, fired=round(now, 1),
              fired_for=due, sending=round(now, 1), last_go=round(now, 1), note="going out")
    if r is None:
        return
    _go(r, now)
    _settle(r["id"], now)


def _settle(rid: str, now: float) -> None:
    r = _row(rid)
    if r is None or r.get("status") != FIRING:
        return
    at = float(r.get("fired_for") or r["due"])
    if not _got_there(r):
        if _end(rid, (FIRING,), "failed", "it didn't get through", now=now):
            where = "the Mac's screen" if r["scope"] == FAMILY else _names(r["who"])
            _tell(r, "A reminder didn't go out", lambda what: f"The {_clock(at)} reminder {what} didn't reach "
                  f"{where}. Please pass it on.")
        return
    if now - at > LATE_SAYS_S and _move(rid, (FIRING,), when=lambda x: not x.get("late"), late=True) \
            and set(_rang(r, now)) != set(r["who"]):
        _tell(r, "A reminder went out late", lambda what: f"The {_clock(at)} reminder {what} went out "
              f"{int((now - at) // 60)} minutes late, because the assistant wasn't running at its time.")
    if r.get("urgent") and _opens_seen(r):
        _move(rid, (FIRING,), sending=None)
    elif _opens_seen(r) and not r.get("every") and not r.get("drive"):
        again = _next_time(at, "day", now)
        _move(rid, (FIRING,), status=WAITING, again_at=again, sending=None,
              note=f"sent; once more at {_clock(again)} if nobody opens it")
    else:
        _end(rid, (FIRING,), "sent", "sent", now=now)


def _recover(r: dict, now: float) -> None:
    """A send that was cut off partway: picked up again, twice at most and within the hour."""
    rid, n = r["id"], int(r.get("recoveries") or 0)
    if n >= MOST_RECOVERIES or now - float(r.get("fired") or r["due"]) > RECOVER_FOR_S:
        reached = _got_there(r)
        if _end(rid, (FIRING,), "sent" if reached else "failed", "cut off while going out; given up",
                now=now) and not reached:
            at = float(r.get("fired_for") or r["due"])
            _tell(r, "A reminder may not have gone out", lambda what: f"The {_clock(at)} reminder {what} may not "
                  f"have reached {_names(r['who'])}: sending it kept being cut off. Please pass it on.")
        return
    r = _move(rid, (FIRING,), recoveries=n + 1, sending=round(now, 1), note=f"picked up again ({n + 1})")
    if r is not None:
        _go(r, now)
        _settle(rid, now)


def _nag(r: dict, now: float) -> None:
    rid = r["id"]
    if _opened(r):
        _end(rid, (FIRING,), "acknowledged", "opened", now=now)
        return
    if now - float(r.get("last_go") or r.get("fired") or now) < REPEAT_EVERY_S - 5:
        return
    was = int(r.get("repeats") or 0)
    if was >= MOST_REPEATS:
        if _end(rid, (FIRING,), "unopened", f"nobody opened it after {MOST_REPEATS} repeats", now=now):
            _tell(r, "Nobody opened a reminder", lambda what: f"Nobody opened the {_clock(r['due'])} reminder "
                  f"{what} after {MOST_REPEATS} repeats over half an hour.")
        return
    r = _move(rid, (FIRING,), when=lambda x: int(x.get("repeats") or 0) == was, repeats=was + 1,
              last_go=round(now, 1), note=f"again ({was + 1})")
    if r is not None:
        _go(r, now, again="again")


def _follow_up(r: dict, now: float) -> None:
    rid = r["id"]
    if _opened(r):
        _end(rid, (WAITING,), "acknowledged", "opened", now=now)
        return
    at = float(r.get("again_at") or 0)
    if now < at:
        return
    if r.get("went_again") or now - at > LATE_OK_S:
        _end(rid, (WAITING,), "sent", "not opened; its second go was skipped", now=now)
        return
    r = _move(rid, (WAITING,), when=lambda x: not x.get("went_again"), went_again=round(now, 1))
    if r is not None:
        _go(r, now, again="from yesterday")
        _end(rid, (WAITING,), "sent", "not opened by the next day, so it went once more", now=now)


def _one(rid: str, now: float) -> None:
    r = _row(rid)
    if r is None:
        return
    status = r.get("status")
    if status == SCHEDULED and r["due"] <= now:
        due = r["due"]
        if now - due > LATE_OK_S:
            rang = _rang(r, now)
            left = [p for p in r["who"] if p not in rang]
            if not left:
                _end(rid, (SCHEDULED,), "acknowledged" if r.get("opened_on_phone") else "sent",
                     "their own phone rang it", when=lambda x: x["due"] == due, now=now)
            elif _end(rid, (SCHEDULED,), "missed", "over an hour late, so never sent", when=lambda x: x["due"] == due,
                      now=now):
                _tell(r, "A reminder was missed", lambda what: f"The {_clock(due)} reminder {what} for "
                      f"{_names(left)} never went out: the assistant wasn't running then, and it was over an hour "
                      "late, so it wasn't sent.")
        else:
            _fire(r, now)
    elif status == FIRING:
        if r.get("sending"):
            _recover(r, now)
        else:
            _nag(r, now)
    elif status == WAITING:
        _follow_up(r, now)


def tick(now: float | None = None) -> None:
    """One pass over every open reminder. One that goes wrong never stops the
    rest. A list that can't be read stops the pass (json_state.Unreadable)."""
    now = time.time() if now is None else now
    json_state.write(_heartbeat(), {"at": round(now, 1)})
    heartbeat.beat("reminders", now)
    for rid in [r["id"] for r in everything() if r.get("status") in OPEN]:
        try:
            _one(rid, now)
        except json_state.Unreadable:
            raise
        except Exception as e:
            log(f"[reminders] {rid} went wrong this time ({type(e).__name__})")


def _code_packet(what: str) -> dict:
    return packets.make(what, origin="code", sender="reminders", source="the reminder runner")


def tell_list_trouble(now: float | None = None) -> None:
    """A list that couldn't be read, or was put back from its last good copy,
    is told to the owner once: which list, never what's in it."""
    now = time.time() if now is None else now
    lists = [(path(), "The reminder list"), (alert_outbox.path(), "The list of alerts still to send"),
             (location.places_path(), "The family map's list of saved places"),
             (location_alerts.rules_path(), "The family map's list of alerts")]
    for lid, ln in household.load().lines.items():
        lists.append((messages.path(lid), "The Mac's alert panel" if ln.person is None else f"The Messages on {ln.device}"))
    for f, name in lists:
        note = json_state.trouble(f)
        if not note or note.get("told"):
            continue
        if note.get("state") == "restored":
            alerts.owner("A list was mended", f"{name} was damaged, so the last good copy was put back. The newest "
                         "change may be missing.", kind=household.TROUBLE, packet=_code_packet("A list was put back from its last good copy."))
            json_state.settled(f)
        elif now - float(note.get("at") or now) >= TROUBLE_AFTER_S:
            alerts.owner("A list can't be read", f"{name} can't be read, so nothing new can be saved in it until "
                         "it's mended. Nothing was erased.", kind=household.TROUBLE, packet=_code_packet("A list can't be read."))
            json_state.told(f)


class Runner:
    """Looks at the list every half minute, for as long as the program runs."""

    def __init__(self, every_s: float = TICK_S):
        self.every_s = every_s
        self._stop = asyncio.Event()

    def stop(self) -> None:
        self._stop.set()

    async def run(self) -> None:
        while not self._stop.is_set():
            now = time.time()
            try:
                await asyncio.to_thread(tick, now)
            except json_state.Unreadable as e:
                log(f"[reminders] nothing sent this time: {e}")
            except Exception as e:
                log(f"[reminders] the runner went wrong this time ({type(e).__name__})")
            try:
                await asyncio.to_thread(tell_list_trouble, now)
            except Exception as e:
                log(f"[reminders] a list's trouble wasn't told ({type(e).__name__})")
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._stop.wait(), self.every_s)
