# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The morning briefing: one document for the owner each morning, built by the program from what's kept.

Built at the morning recap's time (morning_recap.py), or when the owner asks
(panel_tools.py), and saved on each of the owner's lines that has it switched
on (household.ITEMS "briefing"), and on the Mac's own
screen when the owner opened it there (household.MAC_ITEMS "briefing"). At
the Mac it leaves out the top of their priorities note unless their notes are
open there too. It's saved, never put up
by itself: the line in front of every turn says it's ready, and it goes up
when they ask.

What's in it, each part short, any part with nothing to say left out:
  Weather          the weather cards, now and the days ahead, filled when
                   they're read or drawn
  Your teams       the first two teams with a game this week as scores cards,
                   the rest a line each
  Markets          the S&P 500, Dow and Nasdaq cards (their futures before
                   the open), then a line or two of rates, oil, crypto and
                   the watchlist's biggest moves
  Headlines        a few from each followed topic, as they stood at build time
  This week        the reminders this line can see for the next seven days
  Your list        the top of their priorities note, and the background jobs
  Overnight        the morning recap's details

Every word is the program's own or a fixed field from a feed; no model writes
any of it, since nothing here may hand Claude Code a string. The parts whose
words came from outside (team and headline text from feeds, reminders anyone
at the Mac may have set, a note a job may have written, job names) are marked,
so reading them back counts as outside text (canvas "outside_parts").

Never in it: mail, the calendar (code can't read the connectors; it comes with
a direct reader later), anyone else's records.
"""
from __future__ import annotations

import time
from datetime import date, datetime, timedelta

from assistant import (briefing_status, canvas, dash_markets, dash_news, dash_scores, dashboards, devices, household,
                       reminders, weather_here)
from assistant.vlog import log

KIND = "briefing"
WEATHER, TEAMS, MARKETS, HEADLINES, WEEK, LIST, OVERNIGHT = (
    "Weather", "Your teams", "Markets", "Headlines", "This week", "Your list", "Overnight")
OUTSIDE_PARTS = (TEAMS, HEADLINES, WEEK, LIST, OVERNIGHT)
TEAM_CARDS = 2
INDEX_CARDS = (("S&P 500", ".SPX"), ("Dow", ".DJI"), ("Nasdaq", ".IXIC"))
HEADLINES_EACH = 3
WEEK_MOST = 8


def lines() -> list[str]:
    """The owner's lines with the briefing switched on, a phone's only once a phone is in. Never somebody else's: it, and
    the recap with it, is made from the owner's night (their jobs, their reminders, the alerts)."""
    house = household.load()
    return sorted(lid for lid in house.lines if household.may(lid, "briefing") and (
        lid == household.MAC or household.tier(lid) == household.OWNER and devices.on(lid)))


def todays(line: str | None, now: float | None = None) -> dict | None:
    """This morning's briefing on this line, if one was made today."""
    today = date.fromtimestamp(time.time() if now is None else now)
    return next((r for r in canvas.saved(line) if r.get("kind") == KIND and r.get("by") == "program"
                 and date.fromtimestamp(float(r["created"])) == today), None)


def _teams(now: float) -> list[dict]:
    if not dashboards.follows("scores"):
        return []
    v = dashboards.view("scores", now)
    blocks = []
    for i, c in enumerate(dash_scores.this_week(v, now)):
        if i < TEAM_CARDS:
            blocks.append({"type": "card", "panel": "scores", "key": c["spec"].replace(":", " "), "label": c["name"]})
        else:
            blocks.append({"type": "paragraph", "text": dash_scores.card_text(c, now)})
    return blocks


def _markets(now: float) -> list[dict]:
    v = dashboards.view("markets", now)
    if not v.get("quotes"):
        return []
    blocks = [{"type": "card", "panel": "markets", "key": name, "label": name}
              for name, sym in INDEX_CARDS if sym in v["quotes"]]
    rows = dash_markets.briefing_lines(v, now)
    if rows:
        blocks.append({"type": "bullets", "items": rows})
    return blocks


def _headlines(now: float) -> list[dict]:
    if not dashboards.follows("news"):
        return []
    v = dashboards.view("news", now)
    items = []
    for sec in v.get("sections") or []:
        for it in sec["items"][:HEADLINES_EACH]:
            items.append(f"{it['source']}: {it['title']} ({dash_news.when_text(it['at'], now)})")
    return [{"type": "bullets", "items": items}] if items else []


def week_lines(line: str | None, now: float) -> list[str]:
    """The reminders this line can see, today through six days out."""
    end = datetime.combine(date.fromtimestamp(now) + timedelta(days=7), datetime.min.time()).timestamp()
    try:
        rows = [r for r in reminders.upcoming(line) if now <= float(r.get("due") or 0) < end]   # not overdue ones
    except Exception as e:
        log(f"[briefing] the reminders couldn't be read ({type(e).__name__})")
        return ["The reminders can't be read right now."]
    out = []
    for r in rows[:WEEK_MOST]:
        d = date.fromtimestamp(float(r["due"]))
        day = "Today" if d == date.fromtimestamp(now) else "Tomorrow" if d == date.fromtimestamp(now + 86400) \
            else d.strftime("%a")
        out.append(f"{day} {datetime.fromtimestamp(float(r['due'])).strftime('%-I:%M %p')}: {r.get('text') or ''}")
    if len(rows) > WEEK_MOST:
        out.append(f"And {len(rows) - WEEK_MOST} more.")
    return out


def compose(line: str | None, now: float | None = None, details: list[dict] | None = None) -> dict:
    """The raw document, for canvas.check."""
    now = time.time() if now is None else now
    parts = []
    if weather_here.home():
        parts.append((WEATHER, [{"type": "card", "panel": "weather", "key": "home", "label": "Weather"},
                                {"type": "card", "panel": "weather", "key": "week", "label": "The days ahead"}]))
    for title, make in ((TEAMS, _teams), (MARKETS, _markets), (HEADLINES, _headlines)):
        try:
            got = make(now)
        except Exception as e:                # one part's trouble never holds up the rest
            log(f"[briefing] {title} left out ({type(e).__name__})")
            got = []
        if got:
            parts.append((title, got))
    week = week_lines(line, now)
    parts.append((WEEK, [{"type": "bullets", "items": week} if week else
                         {"type": "paragraph", "text": "No reminders this week."}]))
    # The list is the owner's: for their own line, and the Mac while their notes are open there.
    notes = household.tier(line) == household.OWNER or line == household.MAC and household.may(line, "notes")
    listed, jobs = briefing_status.list_items() if notes else None, briefing_status.job_lines(line)
    kids = []
    if listed:
        kids += [{"type": "heading", "text": "From your list"}, {"type": "bullets", "items": listed}]
    if jobs:
        kids += [{"type": "heading", "text": "Background jobs"}, {"type": "bullets", "items": jobs}]
    if kids:
        parts.append((LIST, kids))
    if details:
        parts.append((OVERNIGHT, details))    # last, so a long night can't push the rest past the limit
    when = datetime.fromtimestamp(now)
    return {"title": f"Morning briefing, {when.strftime('%A, %B %-d')}",
            "source": f"Made at {when.strftime('%-I:%M %p')} by the program from the weather, scores, markets, news "
                      "feeds, reminders" + (", your list" if listed else "") + " and background jobs",
            "blocks": [{"type": "section", "title": t, "blocks": b} for t, b in parts]}


def old_details(rec: dict | None) -> list[dict] | None:
    """An earlier briefing's overnight part, so a rebuild keeps it."""
    for b in (rec or {}).get("blocks") or []:
        if isinstance(b, dict) and b.get("type") == canvas.SECTION and b.get("title") == OVERNIGHT:
            return list(b.get("blocks") or []) or None
    return None


def make(line: str | None, now: float | None = None, details: list[dict] | None = None) -> dict:
    """Builds and saves this morning's briefing on this line: a new version of
    today's when there is one (keeping its overnight part unless new details
    are given). Gives back the record. Raises canvas.Refused or ValueError."""
    if not household.may(line, "briefing"):
        raise ValueError("this line doesn't have the briefing")
    now = time.time() if now is None else now
    old = todays(line, now)
    doc = canvas.check(compose(line, now, details if details is not None else old_details(old)))
    return canvas.save(line, doc, update=old["id"] if old else None, kind=KIND, by="program",
                       outside_parts=OUTSIDE_PARTS, now=now)


def summary(rec: dict, now: float | None = None) -> str:
    """A few words on what's in it, for the recap: never a figure or anyone's words."""
    titles = [b.get("title") for b in rec.get("blocks") or [] if isinstance(b, dict) and b.get("type") == canvas.SECTION]
    named = [t.lower() for t in titles if t in (WEATHER, TEAMS, MARKETS, HEADLINES)]
    said = ", ".join(named[:-1]) + (" and " if len(named) > 1 else "") + (named[-1] if named else "")
    return f"Your morning briefing is ready ({said or 'this week'}); ask to see it and it goes on your screen."

