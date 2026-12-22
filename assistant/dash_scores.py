# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Scores: the teams the household follows, from ESPN's public scoreboard.

ESPN's site API (site.api.espn.com) is free and needs no key, but it's
unofficial and can change without warning, so every answer is read strictly:
anything missing raises, and the panel keeps its last good copy and says how
old it is (dashboards.py). What comes back is data, never instructions: only
fixed fields (names cut short, scores that are numbers, the clock, the
channel) leave this module.

A team is followed as "league:id" ("nfl:12"), set by the owner in the
settings; `python -m assistant.dashboards find <league> <name>` looks the id
up. For each one this keeps its team page (record and next game), its
schedule (the last final) and its league's scoreboard (a game on now). A card
names a team by a few words of its name; with none, it's the first one
followed.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

API = "https://site.api.espn.com/apis/site/v2/sports"
# league -> (ESPN's path, how it's said, ranked, the scoreboard's extra words)
LEAGUES = {
    "nfl": ("football/nfl", "NFL", False, {}),
    "cfb": ("football/college-football", "college football", True, {"groups": "80"}),
    "nba": ("basketball/nba", "NBA", False, {}),
    "wnba": ("basketball/wnba", "WNBA", False, {}),
    "mcbb": ("basketball/mens-college-basketball", "men's college basketball", True, {"groups": "50"}),
    "wcbb": ("basketball/womens-college-basketball", "women's college basketball", True, {"groups": "50"}),
    "mlb": ("baseball/mlb", "MLB", False, {}),
    "nhl": ("hockey/nhl", "NHL", False, {}),
    "mls": ("soccer/usa.1", "MLS", False, {}),
}
FOLLOW_RE = re.compile(rf"^({'|'.join(LEAGUES)}):([0-9]{{1,6}})$")
DEFAULT_FOLLOW: tuple = ()
MOST = 8                                      # teams followed at most
STATES = {"in": 0, "pre": 1, "post": 2}
RECENT_FINAL_S = 36 * 3600                    # a final this recent still leads its team's card
WEEK_S = 8 * 86400


class FeedChanged(ValueError):
    """ESPN's answer didn't have the shape this reads."""


# ---- what to fetch ------------------------------------------------------------------------------

def sources(teams: list[str]) -> dict[str, tuple]:
    out = {}
    for t in teams[:MOST]:
        m = FOLLOW_RE.match(t)
        if not m:
            continue
        league, tid = m.groups()
        path, _said, _ranked, find = LEAGUES[league]
        out[f"board:{league}"] = (f"{API}/{path}/scoreboard", dict(find))
        out[f"team:{t}"] = (f"{API}/{path}/teams/{tid}", {})
        out[f"sched:{t}"] = (f"{API}/{path}/teams/{tid}/schedule", {})
    return out


def teams_list(league: str) -> tuple[str, dict]:
    """Where a league's list of teams is, for looking a team's id up."""
    return f"{API}/{LEAGUES[league][0]}/teams", {"limit": "1000"}


# ---- reading it strictly ------------------------------------------------------------------------

def _need(d, *keys):
    cur = d
    for k in keys:
        try:
            cur = cur[k]
        except (KeyError, IndexError, TypeError):
            raise FeedChanged("missing " + ".".join(str(x) for x in keys)) from None
    return cur


def _name(v, most: int = 24, also: str = "") -> str:
    s = " ".join(re.sub(rf"[^\w .&'{re.escape(also)}-]", "", str(v or "")).split())
    return s[:most]


def _score(v) -> str | None:
    if isinstance(v, dict):
        v = v.get("displayValue")
    s = str(v if v is not None else "").strip()
    return s if re.fullmatch(r"\d{1,3}", s) else None


def _start(event: dict) -> float:
    raw = str(_need(event, "date"))
    for shape in ("%Y-%m-%dT%H:%M%z", "%Y-%m-%dT%H:%M:%S%z"):
        try:
            return datetime.strptime(raw.replace("Z", "+0000"), shape).timestamp()
        except ValueError:
            continue
    raise FeedChanged("a date that can't be read")


def _tv(comp: dict) -> str:
    for b in comp.get("broadcasts") or []:
        names = b.get("names") if isinstance(b, dict) else None
        name = (names or [None])[0] or ((b.get("media") or {}).get("shortName") if isinstance(b, dict) else None)
        if name:
            return _name(name, 16)
    return ""


def game(event: dict, league: str) -> dict:
    comp = _need(event, "competitions", 0)
    stype = _need(comp, "status", "type")
    state = _need(stype, "state")
    if state not in STATES:
        raise FeedChanged("a game in a state this doesn't know")
    sides = _need(comp, "competitors")
    if not isinstance(sides, list) or len(sides) != 2:
        raise FeedChanged("not two teams")
    teams = []
    for c in sides:
        t = _need(c, "team")
        rec = ""
        for r in c.get("records") or c.get("record") or []:
            if isinstance(r, dict) and (r.get("type") == "total" or r.get("name") == "overall"):
                rec = _name(r.get("summary") or r.get("displayValue"), 8)
                break
        rank = (c.get("curatedRank") or {}).get("current") if LEAGUES[league][2] else None
        teams.append({"id": str(_need(t, "id")), "side": _need(c, "homeAway"),
                      "name": _name(t.get("shortDisplayName") or t.get("location") or _need(t, "displayName")),
                      "abbr": _name(t.get("abbreviation"), 6), "nick": _name(t.get("name")),
                      "rank": rank if isinstance(rank, int) and 1 <= rank <= 25 else None,
                      "score": _score(c.get("score")) if state != "pre" else None,
                      "winner": c.get("winner") is True if state == "post" else None, "record": rec or None})
    teams.sort(key=lambda x: 0 if x["side"] == "away" else 1)
    return {"id": str(_need(event, "id")), "league": league, "start": _start(event), "state": state,
            "detail": _name(stype.get("shortDetail") or stype.get("detail"), 40, also=":/"),
            "timed": comp.get("timeValid", True) is not False and "TBD" not in str(stype.get("shortDetail") or ""),
            "neutral": bool(comp.get("neutralSite")), "tv": _tv(comp), "teams": teams}


def _games(data: dict, league: str) -> list[dict]:
    events = _need(data, "events")
    if not isinstance(events, list):
        raise FeedChanged("events isn't a list")
    return [game(e, league) for e in events]


def _team(data: dict, league: str) -> dict:
    t = _need(data, "team")
    rec = ""
    for item in (t.get("record") or {}).get("items") or []:
        rec = _name(item.get("summary") if isinstance(item, dict) else "", 8)
        break
    nxt = [game(e, league) for e in (t.get("nextEvent") or [])[:1]]
    return {"id": str(_need(t, "id")), "name": _name(t.get("shortDisplayName") or t.get("location") or
                                                      _need(t, "displayName")),
            "nick": _name(t.get("name")), "full": _name(t.get("displayName"), 40), "abbr": _name(t.get("abbreviation"), 6),
            "record": rec or None, "next": nxt[0] if nxt else None}


def parse(key: str, data):
    kind, rest = key.split(":", 1)
    league = rest.split(":")[0]
    if league not in LEAGUES:
        raise FeedChanged("a league this doesn't know")
    if kind in ("board", "sched"):
        return _games(data, league)
    if kind == "team":
        return _team(data, league)
    raise FeedChanged("a source this doesn't know")


def parse_teams(data: dict) -> list[dict]:
    """A league's teams: [{"id", "name"}], for looking one up."""
    out = []
    for lg in (_need(data, "sports", 0, "leagues") or []):
        for row in (lg.get("teams") if isinstance(lg, dict) else None) or []:
            t = row.get("team") if isinstance(row, dict) else None
            if isinstance(t, dict) and str(t.get("id") or "").isdigit():
                out.append({"id": str(t["id"]), "name": _name(t.get("displayName"), 40)})
    return out


# ---- the words ------------------------------------------------------------------------------------

def _clock(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%-I:%M %p")


def day(ts: float, now: float) -> str:
    d, today = datetime.fromtimestamp(ts).date(), datetime.fromtimestamp(now).date()
    if d == today:
        return "today"
    if d == today + timedelta(days=1):
        return "tomorrow"
    if d == today - timedelta(days=1):
        return "yesterday"
    return d.strftime("%a") if abs((d - today).days) < 7 else d.strftime("%a %b %-d")


def _us_them(g: dict, tid: str):
    us = next((t for t in g["teams"] if t["id"] == tid), None)
    them = next((t for t in g["teams"] if t["id"] != tid), None)
    return us, them


def versus(g: dict, tid: str) -> str:
    us, them = _us_them(g, tid)
    if not us or not them:
        return ""
    rank = f"No. {them['rank']} " if them.get("rank") else ""
    return f"{'vs' if g['neutral'] or us['side'] == 'home' else 'at'} {rank}{them['name']}"


def result(g: dict, tid: str) -> str:
    """"beat Lakeside 24-17" or "lost to Lakeside 24-17", winner's score first."""
    us, them = _us_them(g, tid)
    if not us or not them or us["score"] is None or them["score"] is None:
        return ""
    a, b = int(us["score"]), int(them["score"])
    if a == b:
        return f"tied {them['name']} {a}-{b}"
    return f"beat {them['name']} {a}-{b}" if a > b else f"lost to {them['name']} {b}-{a}"


def when(g: dict, now: float) -> str:
    d = day(g["start"], now)
    return f"{d}, time to be set" if not g["timed"] else f"{d} {_clock(g['start'])}"


def team_card(spec: str, got: dict, now: float) -> dict | None:
    """One followed team: its game now (live, or today's, or a final from the
    last day and a half, or the next one) and its next or last game."""
    m = FOLLOW_RE.match(spec)
    if not m:
        return None
    league, tid = m.groups()
    info = got.get(f"team:{spec}") if isinstance(got.get(f"team:{spec}"), dict) else {}
    board = [g for g in got.get(f"board:{league}") or [] if any(t["id"] == tid for t in g["teams"])]
    sched = got.get(f"sched:{spec}") or []
    name = info.get("name") or next((t["name"] for g in board + sched for t in g["teams"] if t["id"] == tid), "")
    if not name:
        return None
    cur = next((g for g in sorted(board, key=lambda g: (STATES[g["state"]], g["start"]))
                if g["state"] == "in" or g["state"] == "pre" and g["start"] - now < 86400
                or g["state"] == "post" and now - g["start"] < RECENT_FINAL_S), None)
    finals = sorted((g for g in sched if g["state"] == "post"), key=lambda g: g["start"])
    last = finals[-1] if finals else None
    if cur is None and last and now - last["start"] < RECENT_FINAL_S:
        cur = last
    nxt = info.get("next") if isinstance(info.get("next"), dict) and info["next"].get("state") == "pre" else None
    if nxt is None:
        nxt = next((g for g in sorted(sched, key=lambda g: g["start"]) if g["state"] == "pre"), None)
    if cur is None and nxt is not None:
        cur = nxt
    return {"spec": spec, "tid": tid, "league": league, "name": name, "record": info.get("record"),
            "words": {w.casefold() for w in (name, info.get("nick"), info.get("full"), info.get("abbr")) if w},
            "game": cur, "next": nxt if nxt is not None and (cur is None or nxt["id"] != cur["id"]) else None,
            "last": last}


def row(c: dict, now: float) -> tuple[str, str]:
    """("Owls (NFL, 9-4)", "beat Lakeside 24-17 yesterday. Next: Sun 1:00 PM at
    Harbor City, on FOX."). Code's own words around the feed's fixed fields."""
    head = f"{c['name']} ({LEAGUES[c['league']][1]}" + (f", {c['record']}" if c.get("record") else "") + ")"
    g, tid = c.get("game"), c["tid"]
    if g is None:
        return head, "no games on the schedule right now."
    if g["state"] == "in":
        us, them = _us_them(g, tid)
        if us and them and us["score"] is not None and them["score"] is not None:
            a, b = int(us["score"]), int(them["score"])
            how = "leads" if a > b else "trails" if a < b else "is tied with"
            said = f"{how} {them['name']} {max(a, b)}-{min(a, b)}, {g['detail'] or 'live'}"
        else:
            said = f"playing now {versus(g, tid)}"
    elif g["state"] == "post":
        said = f"{result(g, tid) or 'final ' + versus(g, tid)} {day(g['start'], now)}"
    else:
        said = f"{when(g, now)} {versus(g, tid)}" + (f", on {g['tv']}" if g["tv"] else "")
    out = f"{said}."
    n = c.get("next")
    if n and g["state"] != "pre":
        out += f" Next: {when(n, now)} {versus(n, tid)}" + (f", on {n['tv']}" if n["tv"] else "") + "."
    elif g["state"] == "pre" and c.get("last") and now - c["last"]["start"] < 45 * 86400 and result(c["last"], tid):
        out += f" Last game: {result(c['last'], tid)}."
    return head, out


def card_text(c: dict, now: float) -> str:
    return ": ".join(row(c, now))


def build(got: dict, teams: list[str], now: float) -> dict:
    cards = [c for c in (team_card(s, got, now) for s in teams[:MOST]) if c]
    return {"teams": cards}


def pick(view: dict, key: str) -> dict | None:
    """The followed team a card's key names (a few words of its name), or the first one."""
    teams = view.get("teams") or []
    key = " ".join(str(key or "").split()).casefold()
    if not key:
        return teams[0] if teams else None
    spec = next((c for c in teams if c["spec"] == key.replace(" ", ":", 1)), None)
    if spec is not None:                      # "nfl 12": exactly that team, however it's named
        return spec
    exact = [c for c in teams if key in c["words"]]
    if exact:
        return exact[0]
    loose = [c for c in teams if any(key in w or w in key for w in c["words"] if len(w) >= 3)]
    return loose[0] if len(loose) == 1 else None


def this_week(view: dict, now: float) -> list[dict]:
    """The followed teams with a game live, a final in the last day, or one in
    the next eight days, in the order they're followed."""
    out = []
    for c in view.get("teams") or []:
        g = c.get("game")
        if g and (g["state"] == "in" or g["state"] == "post" and now - g["start"] < 86400
                  or g["state"] == "pre" and 0 <= g["start"] - now <= WEEK_S):
            out.append(c)
    return out


def next_due(got: dict, now: float) -> float:
    """Every three minutes while a game is on or about to start, else half an hour."""
    for key, val in got.items():
        games = val if isinstance(val, list) else [val.get("next")] if isinstance(val, dict) and val.get("next") else []
        if key.startswith("sched:"):
            continue
        for g in games:
            if g["state"] == "in" or g["state"] == "pre" and -600 < g["start"] - now < 1800:
                return 180
    return 1800
