# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The first screen of the phone's app: what's worth a look right now.

A few tiles, each a line or two made here from what's already kept: nothing is
fetched, and no model is asked. In the order they matter: the document that's
up, documents waiting on an answer, this morning's briefing, messages nobody
has read, the next reminder, background jobs, the weather, a team, and how
full the Claude plan is, for the owner; anybody else with that on their menu
sees how much they've asked instead (usage_view.py). One with nothing to say isn't there, and neither is
anything the line's menu leaves out.

  {"kind", "title", "text", "open": {"what", "id" if it's a document}}

`open` names one of the app's own screens (ui_control.PLACES), or a document.

Two of those screens are made here too, in the same shape as the weather's or
the scores' (dashboards.page): the plan's meters and the background jobs.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time

from assistant import canvas, dashboards, deferred, household, job_names, messages, reminders, usage_gate, usage_meters, usage_view
from assistant.vlog import log

PLAN_OLD_S = 10 * 60                          # then it's read again behind the screen, and the next look has it
ASKING_MOST, JOBS_MOST = 3, 20
ENDED_S = 86400
OPEN_JOBS = (deferred.RUNNING, deferred.WAITING, deferred.PAUSED)
_reading = threading.Lock()


def _count(n: int, what: str) -> str:
    return f"{n} {what}{'' if n == 1 else 's'}"


def _day_clock(at: float, now: float) -> str:
    """"3:00 PM", "tomorrow at 9:00 AM" or "Friday at 9:00 AM": something still to come, within the week."""
    said, day = time.strftime("%-I:%M %p", time.localtime(at)), time.localtime(at)[:3]
    if day == time.localtime(now)[:3]:
        return said
    if day == time.localtime(now + 86400)[:3]:
        return f"tomorrow at {said}"
    return time.strftime("%A at ", time.localtime(at)) + said


# ---- the plan's meters and the jobs, as screens of their own ------------------------------------------

def _read_again() -> None:
    try:
        usage_meters.fresh()
    except Exception as e:
        log(f"[phone] the plan's meters weren't read ({type(e).__name__})")
    finally:
        _reading.release()


def _keep_plan_fresh(now: float) -> None:
    """Reads the meters again on a thread of their own if they're old. One at a time."""
    have = usage_meters.latest(now)
    if have and have.get("age_s", 0) < PLAN_OLD_S or not _reading.acquire(blocking=False):
        return
    threading.Thread(target=_read_again, name="phone-plan", daemon=True).start()


def _page(panel: str, title: str, rows: list[dict], *, when: str = "", old: str = "", none: str = "", note: str = "") -> dict:
    return {"panel": panel, "title": title, "when": when, "old": old, "none": none if not rows else "", "note": note,
            "sections": [{"title": "", "rows": rows}] if rows else []}


def plan_page(now: float) -> dict:
    _keep_plan_fresh(now)
    have, rows = usage_meters.latest(now), []
    for key, (pct, resets) in (usage_gate._meters(have, now) if have else {}).items():
        name = usage_gate.NAMES[key]
        rows.append({"name": name[:1].upper() + name[1:], "text": f"{pct:.0f}% used" + (
            f", starts again {_day_clock(resets, now)}" if resets and resets > now else ""), "full": round(min(1, pct / 100), 3)})
    return _page("plan", "The Claude plan", rows, when=f"From {canvas.clock(have['at'], now)}" if rows else "",
                 old="It couldn't be read lately, so it may be out of date." if rows and have.get("stale") else "",
                 none="The plan's meters haven't been read yet. Look again in a minute.")


def own_page(line: str, bound: str, now: float) -> dict:
    """The same screen for anybody but the owner: their own counts, never the plan's."""
    return _page("plan", "How much you've asked", usage_view.rows(line, bound, now))


def _jobs(line: str, bound: str, now: float) -> list[dict]:
    """Newest first: what's still going, and what ended in the last day."""
    them = [j for j in deferred.jobs(line, bound) if j.get("state") in OPEN_JOBS or now - float(j.get("ended_at") or 0) < ENDED_S]
    return sorted(them, key=lambda j: (j.get("state") not in OPEN_JOBS, -float(j.get("asked_at") or 0)))[:JOBS_MOST]


def jobs_page(line: str, bound: str, now: float) -> dict:
    them = _jobs(line, bound, now)
    standing = usage_gate.assess(now, look=False) if any(j.get("state") == deferred.WAITING for j in them) else None
    rows = []
    for j in them:
        state = j.get("state")
        why = deferred.waits_because(j, standing, household.sees_plan(line), now) if state == deferred.WAITING else ""
        how = {deferred.RUNNING: "Running now", deferred.WAITING: "Waiting its turn", deferred.PAUSED: "Paused at the plan's limit",
               deferred.DONE: "Finished", deferred.BLOCKED: "Stopped short", deferred.FAILED: "Didn't finish",
               deferred.CANCELLED: "Stopped, as you asked"}.get(state, "")
        rows.append({"name": job_names.label(j), "state": state, "text": how + (f": {why}" if why else ""), "when": canvas.clock(
            float((j.get("ended_at") if state in deferred.ENDED else j.get("asked_at")) or 0), now)})
    return _page("jobs", "Background jobs", rows, none="No background jobs right now.")


def panel(which: str, line: str, bound: str, now: float | None = None) -> dict | None:
    """One of the app's panels, or None if there isn't one by that name on this line."""
    now = time.time() if now is None else now
    if which in dashboards.TITLES and (which not in dashboards.FOLLOWED or household.sees_followed(line)):
        return dashboards.page(which, now)
    if which == "plan" and household.may(line, "usage"):
        return plan_page(now) if household.sees_plan(line) else own_page(line, bound, now)
    if which == "jobs" and household.may(line, "jobs"):
        return jobs_page(line, bound, now)
    return None


# ---- the tiles ------------------------------------------------------------------------------------------

def _documents(line: str, bound: str, now: float) -> list[dict]:
    out, up = [], canvas.on_screen(line, bound)
    there = up[0]["id"] if up else ""

    def tile(kind, rec, text):
        return {"kind": kind, "title": rec["title"], "text": text, "open": {"what": "document", "id": rec["id"]}}
    if up:
        out.append(tile("up", up[0], f"Up now, updated {canvas.clock(float(up[0]['saved']), now)}"))
    out += [tile("questions", r, _count(len(canvas.open_asks(r)), "question") + " waiting for your answer")
            for r in canvas.waiting(line, bound, now)[:ASKING_MOST] if r["id"] != there]
    today = time.localtime(now)[:3]
    brief = next((r for r in canvas.saved(line, bound) if r.get("kind") == "briefing" and r.get("by") == "program"
                  and time.localtime(float(r["created"]))[:3] == today), None)
    if brief and brief["id"] != there:
        out.append(tile("briefing", brief, f"Ready since {canvas.clock(float(brief['created']), now)}"))
    return out


def _messages(line: str, bound: str, _now: float) -> list[dict]:
    new = [m for m in messages.all_of(line, bound) if not m.get("read")]
    return [{"kind": "messages", "title": _count(len(new), "new message"), "text": new[0].get("title") or "",
             "open": {"what": "messages"}}] if new else []


def _reminder(person: str, now: float) -> list[dict]:
    nxt = next((r for r in reminders.coming(person, now) if r["at"] > now), None)
    return [{"kind": "reminder", "title": nxt["title"] or "A reminder", "text": _day_clock(nxt["at"], now),
             "open": {"what": "messages"}}] if nxt else []


def _working(line: str, bound: str, now: float) -> list[dict]:
    them = [j for j in _jobs(line, bound, now) if j.get("state") in OPEN_JOBS]
    if not them:
        return []
    going = next((j for j in them if j["state"] == deferred.RUNNING), None)
    waiting = len(them) - bool(going)
    text = ", ".join(([f"{job_names.label(going)} is running"] if going else []) + ([f"{waiting} waiting"] if waiting else []))
    return [{"kind": "jobs", "title": _count(len(them), "background job"), "text": text, "open": {"what": "jobs"}}]


def _first_row(which: str, now: float) -> list[dict]:
    """The weather now, or how the first team is doing."""
    page = dashboards.page(which, now)
    row = page["sections"][0]["rows"][0] if page["sections"] else None
    if row is None:
        return []
    text = row["text"] if which == "weather" else f"{row['name']}: {row['text']}"
    return [{"kind": which, "title": page["title"], "text": text[:1].upper() + text[1:] + (", from earlier" if page["old"] else ""),
             "open": {"what": which}}]


def _plan(line: str, bound: str, now: float) -> list[dict]:
    if not household.sees_plan(line):
        today = own_page(line, bound, now)["sections"][0]["rows"][0]
        return [{"kind": "plan", "title": "How much you've asked", "text": f"{today['name']}: {today['text']}", "open": {"what": "plan"}}]
    rows = [r for s in plan_page(now)["sections"] for r in s["rows"]]
    return [{"kind": "plan", "title": "The Claude plan", "text": "; ".join(
        f"{r['name'].lower()} {r['text'].partition(',')[0]}" for r in rows), "open": {"what": "plan"}}] if rows else []


def home(line: str, person: str, bound: str, now: float | None = None) -> dict:
    """{"mark", "tiles"}. One that can't be made is left out, and the rest still show."""
    now = time.time() if now is None else now
    wanted = (("documents", lambda: _documents(line, bound, now)), (None, lambda: _messages(line, bound, now)),
              ("reminders", lambda: _reminder(person, now)), ("jobs", lambda: _working(line, bound, now)),
              ("weather", lambda: _first_row("weather", now)), (None, lambda: _first_row("scores", now) if household.sees_followed(line) else []),
              ("usage", lambda: _plan(line, bound, now)))
    tiles = []
    for item, make in wanted:
        if item and not household.may(line, item):
            continue
        try:
            tiles += make()
        except Exception as e:                # one damaged file never empties the screen
            log(f"[phone] a tile couldn't be made ({type(e).__name__})")
    return {"mark": hashlib.sha256(json.dumps(tiles, sort_keys=True).encode()).hexdigest()[:24], "tiles": tiles}
