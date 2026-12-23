# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The owner's own calendar, watched for somewhere to be driven to. Off until
the owner switches it on, apart from the rest of traffic.

An appointment with one place in it, further than the drive the owner said
("only for drives longer than", 20 minutes), gets a personal reminder to leave
(drive_watch.py), for the owner and nobody else. A shorter drive is asked about
again in the last three hours, and gets one if the traffic pushes it over.

Left alone, on purpose: what lasts all day, what they said no to or haven't
answered, a call or a video meeting, what has no place or more than one, a whole
town or street, home itself, anything over 150 miles or three hours away, and
flights. A flight's time in a calendar is when it takes off, so leaving to be
there right then would miss it.

The calendar is reached the way the rest of the assistant reaches it, through
the owner's own Claude account (connections.py), so nothing new is signed in to.
That takes a small Claude run, about once an hour in the daytime and once more
shortly before a reminder goes. Claude only passes the question on: this program
writes what's asked, one read of the calendar and nothing else, and reads the
calendar's own answer itself. That answer isn't shown to Claude. An invitation
is somebody else's words: its title is cut to plain letters, and its place is
only ever looked up as a place.

An appointment that moves or goes has its reminder moved or taken away. One the
owner cancelled stays cancelled, unless the appointment itself changes. What's
known is in one file only this account can open, and each appointment leaves it
once it's over.
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
import re
import time
from datetime import datetime

from assistant import alerts, config, drive_watch, household, json_state, packets, private_logs, reminders, tomtom_key, traffic, usage_gate
from assistant.vlog import log

CONNECTOR, LIST = "claude.ai Google Calendar", "mcp__claude_ai_Google_Calendar__list_events"
NOT_THESE = tuple(f"mcp__claude_ai_Google_Calendar__{t}" for t in (
    "create_event", "update_event", "delete_event", "respond_to_event", "suggest_time", "search_events", "get_event", "list_calendars"))
MODEL = "claude-haiku-5-5"                    # it only passes a question on
AHEAD_S = 30 * 3600
READ_EVERY_S, HOURS = 3600, (6, 22)
SOON_S, FRESH_S = 30 * 60, 15 * 60            # one that goes this soon wants a calendar this fresh
AGAIN_S = 10 * 60                             # after a read that failed
TELL_AFTER, TELL_AFTER_S = 3, 3 * 3600
MOVED_S = 10 * 60
LOOK_EVERY_S = 15 * 60
LONGEST_MIN = 180
AT_HOME_MILES = 0.2
MOST = 50
CONNECT_S, READ_S = 45, 120
TAG = "traffic-calendar"

_NOT_A_DRIVE = re.compile(r"\b(?:zoom|google meet|microsoft teams|teams meeting|webex|facetime|skype|virtual|online|remote|"
                          r"(?:phone|video|conference) call|dial[- ]in|tb[da])\b", re.I)
_MANY = re.compile(r"[;|]|\s/\s|\sor\s")     # "or" as it's written, since OR is Oregon
_A_PHONE = re.compile(r"(?:\+?1[-.\s]?)?\(?\b\d{3}\)?[-.\s]?\d{3}[-.\s]\d{4}\b")
_FLIES = re.compile(r"\b(?:flights?|fly|flying|flies)\b", re.I)
_FLIGHT_NO = re.compile(r"\b(?:[A-Z]{2}|[A-Z]\d|\d[A-Z])\s?\d{1,4}\b")
_AIRPORT = re.compile(r"\b(?i:airport|terminal|intl|international)\b|^\s*[A-Z]{3}\s*$|\([A-Z]{3}\)")
_ERRAND = re.compile(r"\b(?:pick(?:ing)?[- ]?up|drop(?:ping)?[- ]?off|meet(?:ing)?|greet)\b", re.I)


class Trouble(Exception):
    """The calendar couldn't be read."""


def on() -> bool:
    s = traffic.settings()
    return bool(s["on"] and s["calendar"])


def _path():
    return private_logs.HOME / "traffic" / "calendar.json"


def _state() -> dict:
    got = json_state.read(_path(), {})
    got = got if isinstance(got, dict) else {}
    kept = got.get("events")
    return {**got, "events": {k: e for k, e in kept.items() if isinstance(e, dict)} if isinstance(kept, dict) else {}}


def _save(st: dict) -> None:
    tomtom_key.folder()
    json_state.write(_path(), st)


# ---- reading it --------------------------------------------------------------------------------------------

def _answer(got) -> dict:
    """The calendar's own answer, however Claude Code hands it over."""
    for _ in range(5):
        if isinstance(got, str):
            try:
                got = json.loads(got)
            except (ValueError, RecursionError):
                break
        elif isinstance(got, list):
            got = "".join(str(b.get("text") or "") for b in got if isinstance(b, dict))
        elif isinstance(got, dict) and not {"timeZone", "events"} & set(got) and ("structuredContent" in got or "content" in got):
            got = got.get("structuredContent") or got.get("content")
        else:
            break
    if not isinstance(got, dict) or not {"timeZone", "events"} & set(got):
        raise Trouble("the calendar's answer isn't one")
    rows = got.get("events", [])              # it isn't there when there are none
    if not isinstance(rows, list):
        raise Trouble("the calendar's answer isn't one")
    return {"rows": rows, "all": not got.get("nextPageToken") and len(rows) < MOST}


async def _ask(start: float, end: float) -> dict:
    from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient, HookMatcher

    from assistant import brain
    cli = config.load()["cli_path"]
    if not cli or not os.path.exists(cli):
        raise Trouble("Claude Code isn't installed where the settings say")
    for name in brain.NOT_THE_PLAN:           # the owner's plan and account, never a key's
        os.environ.pop(name, None)
    # With this Mac's own offset: the calendar can be set to another time zone.
    from_, to = (datetime.fromtimestamp(t).astimezone().isoformat(timespec="seconds") for t in (start, end))
    asks = {"startTime": from_, "endTime": to, "orderBy": "startTime", "pageSize": MOST}
    got = []

    async def before(call, _id, _context) -> dict:
        this = isinstance(call, dict) and call.get("tool_name") == LIST and not got
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", **(
            {"permissionDecision": "allow", "updatedInput": asks} if this else
            {"permissionDecision": "deny", "permissionDecisionReason": "Only one read of the calendar."})}}

    async def after(call, _id, _context) -> dict:
        if call.get("tool_name") == LIST:
            got.append(call.get("tool_response"))
        return {"hookSpecificOutput": {"hookEventName": "PostToolUse", "updatedToolOutput": [{"type": "text", "text": "It was read."}]}}

    async def one():
        yield {"type": "user", "parent_tool_use_id": None, "client_composed": True,
               "message": {"role": "user", "content": f"Call {LIST} once, with no arguments. Then say done."}}
    room = str(private_logs.owner_only(private_logs.HOME / "traffic" / "read"))
    client = ClaudeSDKClient(ClaudeAgentOptions(
        cli_path=cli, cwd=room, model=MODEL, system_prompt="You pass one question on. You do nothing else.", tools=[],
        allowed_tools=[LIST], disallowed_tools=list(NOT_THESE), mcp_servers={}, strict_mcp_config=False, setting_sources=[], skills=[], permission_mode="dontAsk", max_turns=3,
        env=dict(brain.ENV), extra_args={"no-session-persistence": None},
        hooks={"PreToolUse": [HookMatcher(hooks=[before])], "PostToolUse": [HookMatcher(hooks=[after])]}))
    try:
        await asyncio.wait_for(client.connect(), CONNECT_S)
        for _ in range(20):                   # the account's connectors come up a moment after
            servers = (await asyncio.wait_for(client.get_mcp_status(), 10) or {}).get("mcpServers") or []
            at = next((s.get("status") for s in servers if isinstance(s, dict) and s.get("name") == CONNECTOR), None)
            if at not in (None, "pending"):
                break
            await asyncio.sleep(1)
        if at != "connected":
            raise Trouble("the calendar isn't connected")
        for s in servers:                     # what else the account has would be read through each time, at fifteen times the cost
            if isinstance(s, dict) and s.get("name") not in (None, CONNECTOR) and s.get("status") != "disabled":
                await asyncio.wait_for(client.toggle_mcp_server(s["name"], False), 10)      # in this folder only
        await client.query(one())

        async def through() -> None:
            async for _msg in client.receive_response():
                pass
        await asyncio.wait_for(through(), READ_S)
    finally:
        with contextlib.suppress(Exception):
            await asyncio.wait_for(client.disconnect(), 10)
    if not got:
        raise Trouble("the calendar didn't answer")
    return _answer(got[0])


def _at(when) -> float | None:
    try:
        d = datetime.fromisoformat(str(when["dateTime"]).replace("Z", "+00:00"))
        return d.timestamp() if d.tzinfo else None
    except (KeyError, TypeError, ValueError, OverflowError):
        return None                           # all day, or no use


def _coming(row) -> dict | None:
    """One appointment they're going to, in the few words that are kept, or None."""
    if not isinstance(row, dict) or not row.get("id") or str(row.get("status") or "confirmed").lower() == "cancelled":
        return None
    if str(row.get("eventType") or "default").lower() not in ("default", "fromgmail", "from_gmail"):
        return None                           # where they work, a birthday, time kept free
    guests = row.get("attendees")
    me = next((g for g in guests if isinstance(g, dict) and g.get("self")), {}) if isinstance(guests, list) else {}
    if str(me.get("responseStatus") or "").lower() in ("declined", "needsaction", "needs_action"):
        return None                           # anybody can send an invitation, so one that isn't answered doesn't count
    start, end = _at(row.get("start")), _at(row.get("end"))
    if start is None or end is not None and end - start >= 23 * 3600:
        return None
    title, where = " ".join(str(row.get("summary") or "").split())[:200], " ".join(str(row.get("location") or "").split())[:300]
    e = {"start": round(start), "title": traffic.plain(title), "said": where, "why": "", "words": ""}
    e["why"], e["words"] = _place_in(title, where)
    return e


def _place_in(title: str, where: str) -> tuple[str, str]:
    """(why there's no drive to it, "") or ("", the place as it's looked up)."""
    if not where:
        return "no place", ""
    if not _ERRAND.search(title) and (_FLIES.search(title) or _FLIGHT_NO.search(title) and _AIRPORT.search(where)):
        return "a flight", ""
    if _NOT_A_DRIVE.search(where):
        return "a call", ""
    if _MANY.search(where) or len(traffic.STREET.findall(where)) > 1:
        return "more than one place", ""
    said = traffic.place_words(" ".join(_A_PHONE.sub(" ", where).split()).strip(" ,-"))
    return ("", said) if said else ("not a plain place", "")


def _key(row: dict) -> str:
    return hashlib.sha256(str(row["id"]).encode()).hexdigest()[:16]


def _ours(k: str) -> dict | None:
    """The reminder that's waiting for this appointment, if there is one."""
    return next(iter(reminders.from_calendar(k)), None)


def _shift(r: dict, e: dict, now: float) -> None:
    """The appointment moved, so its reminder does at once, by the drive it already
    had. If the new one can't be looked up, it still goes at about the right time."""
    d = {**r["drive"], "arrive": e["start"], "leave": r["drive"]["leave"] + e["start"] - r["drive"]["arrive"], "what": e["title"]}
    reminders.change_drive(r["id"], r["due"], max(d["leave"] - drive_watch.BEFORE_S, round(now)), drive_watch.words(d, now), d)


def read(st: dict, now: float) -> None:
    """Reads the calendar into `st`. Trouble if it can't be."""
    end = now + AHEAD_S
    got = asyncio.run(_ask(now, end))
    known, seen = st["events"], set()
    for row in got["rows"][:MOST]:
        new = _coming(row)
        if new is None or new["start"] <= now:
            continue
        k = _key(row)
        seen.add(k)
        was = known.get(k)
        if was and was.get("said") == new["said"]:
            moved = abs(was["start"] - new["start"])
            if moved < 60:
                continue
            if "place" in was:
                new["place"] = was["place"]
        r = _ours(k)
        if r and new["why"]:
            reminders.withdraw(r["id"], "the appointment changed", now)
        elif r:
            _shift(r, new, now)
        elif was and was.get("rid") and was.get("said") == new["said"] and moved < MOVED_S:
            new["rid"] = was["rid"]           # it went, or they cancelled it, and this is near enough the same
        known[k] = new
    for k, was in list(known.items()):
        if k in seen or was["start"] <= now:
            continue
        if got["all"] and was["start"] < end - 60:           # it isn't there any more, or they aren't going
            _drop(k, "the appointment isn't there any more", now)
            del known[k]


def _drop(k: str, why: str, now: float | None) -> None:
    for r in reminders.from_calendar(k):
        reminders.withdraw(r["id"], why, now)


# ---- what to do about each --------------------------------------------------------------------------------------

def _not_a_place_to_drive(p: traffic.Place | None, home: tuple) -> str:
    if p is None:
        return "not found"
    away = traffic.miles(home, p.at)
    return ("a whole street or town" if not p.one else "at home" if away <= AT_HOME_MILES else
            "too far" if away > traffic.FAR_MILES else "")


def see_to(k: str, e: dict, now: float) -> None:
    """Finds the place, asks how long the drive is, and sets the reminder when it's
    long enough. One that's already waiting for this appointment is changed, never set again."""
    home, s = traffic.home(), traffic.settings()
    if e["why"] or e.get("rid") or home is None or e["start"] <= now or now - float(e.get("tried") or 0) < LOOK_EVERY_S - 5:
        return
    if e.get("minutes", s["over_min"] + 1) <= s["over_min"] and e["start"] - now > drive_watch.WATCH_S:
        return                                # a short drive: it's asked about again nearer the time
    e["tried"] = round(now)
    try:
        place = traffic.from_kept(e.get("place"))
        if place is None:
            found = traffic.find(e["words"], home)
            place = found[0] if found else None
            e["why"] = _not_a_place_to_drive(place, home)
            if e["why"]:
                return _drop(k, "the appointment changed", now)
            e["place"] = traffic.as_kept(place)
        d = drive_watch.make(traffic.Way(home, "home", place), e["start"], e["title"], now)
    except traffic.NoAnswer:
        return                                # it's asked again in a while
    e["minutes"] = d["minutes"]
    if d["minutes"] > LONGEST_MIN:
        e["why"] = "too long a drive"
    if e["why"] or d["minutes"] <= s["over_min"]:
        return _drop(k, "it isn't a drive to be told about", now)
    says, due, r = drive_watch.words(d, now), max(d["leave"] - drive_watch.BEFORE_S, round(now)), _ours(k)
    if r and reminders.change_drive(r["id"], r["due"], due, says, d):
        e["rid"] = r["id"]
    elif r and _ours(k):
        return                                # the traffic moved it just now: it's looked at again in a while
    else:
        e["rid"], why = reminders.add_from_calendar(k, says, due, drive_watch.TITLE, d, now)
        if why:
            log("[traffic] a reminder to leave for something in the calendar couldn't be set")


def _to_read(st: dict, now: float) -> bool:
    at, tried = float(st.get("at") or 0), float(st.get("tried") or 0)
    if 0 <= now - tried < AGAIN_S:
        return False
    if HOURS[0] <= datetime.fromtimestamp(now).hour < HOURS[1] and not 0 <= now - at < READ_EVERY_S:
        return True
    if 0 <= now - at < FRESH_S:
        return False
    return any(r["due"] - now <= SOON_S for r in reminders.from_calendar())


def _packet(text: str) -> dict:
    return packets.make(text, origin="code", sender="traffic", source="the look at the owner's calendar")


def _failed(st: dict, now: float) -> None:
    st["fails"] = int(st.get("fails") or 0) + 1
    st.setdefault("since", round(now))
    if st.get("told") or st["fails"] < TELL_AFTER or now - st["since"] < TELL_AFTER_S:
        return
    text = ("Your calendar hasn't been read for a while, so there may be no reminder to leave for what's in it. Setup's traffic step says "
            "whether it's still connected: ./setup.sh open traffic")
    if alerts.in_hand(alerts.owner("Your calendar can't be read", text, tag=TAG, packet=_packet(text))):
        st["told"] = round(now)


def _worked(st: dict, now: float) -> None:
    if st.pop("told", None):
        text = "Your calendar is being read again, so reminders to leave come from it."
        alerts.settled("Your calendar is being read again", text, tag=TAG, packet=_packet(text))
    st["at"], st["fails"] = round(now), 0
    st.pop("since", None)


def tick(at: float | None = None) -> None:
    now = time.time() if at is None else at
    if not on():
        forget(now)
        return
    if traffic.home() is None:
        return
    st = _state()
    if _to_read(st, now) and usage_gate.may_start(usage_gate.assess(now)):      # a plan that's nearly used up is for talking
        st["tried"] = round(now)
        try:
            read(st, now)
            _worked(st, now)
        except Exception as e:                # why goes in the log by its kind: the words could be the calendar's
            log(f"[traffic] the calendar couldn't be read this time ({type(e).__name__})")
            _failed(st, now)
        _save(st)
    for k, e in list(st["events"].items()):
        now = time.time() if at is None else at               # reading the calendar can take minutes, and each place a while
        if e["start"] <= now:
            del st["events"][k]               # it's over: nothing of it is kept
            _save(st)
            continue
        was = dict(e)
        see_to(k, e, now)
        if e != was:
            _save(st)                         # at once: a reminder that's set is never set again


def forget(now: float | None = None) -> None:
    """It's switched off: its reminders go, and so does what was known."""
    if not _path().exists():
        return
    _drop("", "the calendar isn't watched any more", now)
    alerts.alert_outbox.withdraw(TAG)
    _path().unlink(missing_ok=True)


def problems() -> list[str]:
    """For the self-check."""
    if not on():
        return []
    out, me = [], household.owner()
    if _state().get("told"):
        out.append("Your calendar hasn't been read for a while, so there may be no reminder to leave for what's in it (./setup.sh open traffic)")
    if me and not reminders.private_way(me.id):
        out.append("There's nowhere private to send you a reminder to leave, so your calendar sets none (./setup.sh open alert email)")
    return out
