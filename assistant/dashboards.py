# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The panels behind the cards: scores, news and markets, fetched on a schedule and kept, and the weather beside them.

Each panel's module (dash_scores, dash_news, dash_markets) knows its own
feeds: what to fetch for what's followed (`sources`), how to read each answer
strictly (`parse`), and how to lay what's kept out (`build`). This file does
the rest for all of them:

  refresh(panel)   fetches every source the panel needs at once; one that
                   fails keeps its last good copy and its time
  run_due()        the schedule: each panel when it's due, the weather too
  view(panel)      what's kept, laid out, with how old it is
  the fillers      what a card shows (cards.py), read from what's kept, never
                   fetched, so a card can't make the program go anywhere
  page(panel)      the whole panel in rows of plain words, for a phone's screen,
                   from what's kept; words(page) is the same for the assistant

What's followed is the household's, set by the owner (settings "follow": the
teams, the news topics, the watchlist), since only the owner makes the
documents cards sit in. Everything fetched is public data; nothing about
anyone in the household is sent anywhere, only fixed feed addresses and what
the owner chose to follow.

Kept in the assistant's own folder (panels/), owner-only.

    python -m assistant.dashboards refresh [scores|news|markets|weather]
    python -m assistant.dashboards show <panel> [key]    # what a card would say
    python -m assistant.dashboards find <league> <name>  # a team's id, to follow it
    python -m assistant.dashboards follow teams|topics|tickers <a,b,...>
"""
from __future__ import annotations

import asyncio
import contextlib
import datetime
import fcntl
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import httpx

from assistant import (
    cards, config, dash_markets, dash_news, dash_scores, heartbeat, household, json_state, private_logs,
    weather_here)
from assistant.vlog import log

PANELS = {"scores": (dash_scores, "teams"), "news": (dash_news, "topics"), "markets": (dash_markets, "tickers")}
UA = "home-assistant-panels/1.0 (household use)"
WAIT_S = 10
TEXT_MOST = 3_000_000                         # a feed bigger than this is refused
TICK_S = 60
FAILED_RETRY_S = 300


def _folder():
    return private_logs.owner_only(private_logs.HOME / "panels")


def follows(panel: str, cfg: dict | None = None) -> list[str]:
    """What the household follows on this panel: only what its module would
    take, nothing twice."""
    mod, key = PANELS[panel]
    got = ((cfg if cfg is not None else config.load()).get("follow") or {}).get(key)
    got = list(mod.DEFAULT_FOLLOW) if got is None else got
    return list(dict.fromkeys(str(x).strip() for x in got if mod.FOLLOW_RE.match(str(x).strip())))


def _path(panel: str):
    return _folder() / f"{panel}.json"


def kept(panel: str) -> dict:
    """{"got": source -> parsed, "at": source -> when, "errors", "next", "attempt"}."""
    try:
        c = json_state.read(_path(panel), {})
    except OSError:
        c = {}
    c = c if isinstance(c, dict) else {}
    for k in ("got", "at", "errors"):
        c[k] = c[k] if isinstance(c.get(k), dict) else {}
    return c


# ---- fetching -----------------------------------------------------------------------------------

def _fetch(url: str, params: dict, text: bool):
    with httpx.stream("GET", url, params=params, timeout=WAIT_S, follow_redirects=False,
                      headers={"User-Agent": UA}) as r:
        r.raise_for_status()
        body = b""
        for chunk in r.iter_bytes():
            body += chunk
            if len(body) > TEXT_MOST:
                raise ValueError("too big")
    raw = body.decode(r.encoding or "utf-8", errors="replace")
    if text:
        return raw
    data = json_state.strict(raw)
    if not isinstance(data, dict):
        raise ValueError("not a JSON object")
    return data


def refresh(panel: str, now: float | None = None) -> dict:
    """Fetches what the panel needs for what's followed, all at once. A source
    whose good copy is still within its own keep time isn't fetched again.
    {"ok", "failed"} or {"skipped": why}."""
    mod, _key = PANELS[panel]
    with open(os.open(_folder() / f".{panel}.lock", os.O_RDWR | os.O_CREAT, 0o600), "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return {"skipped": "another refresh is running"}
        now = time.time() if now is None else now
        c = kept(panel)
        srcs = mod.sources(follows(panel))
        ttl = getattr(mod, "source_ttl", None)
        due = {k: v for k, v in srcs.items() if not (ttl and k in c["at"] and k not in c["errors"]
                                                    and now - float(c["at"][k]) < ttl(k, now))}

        def one(item):
            key, src = item
            try:
                return key, mod.parse(key, _fetch(src[0], src[1], src[2:] == ("text",))), None
            except Exception as e:
                return key, None, type(e).__name__

        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(one, due.items()))
        ok = failed = 0
        for key, parsed, err in results:
            if err is None:
                c["got"][key], c["at"][key] = parsed, now
                c["errors"].pop(key, None)
                ok += 1
            else:
                c["errors"][key] = {"at": now, "error": err}
                failed += 1
        for k in [k for k in c["got"] if k not in srcs]:          # what nobody follows any more
            c["got"].pop(k, None)
            c["at"].pop(k, None)
        c["errors"] = {k: v for k, v in c["errors"].items() if k in srcs}
        try:
            wait = float(mod.next_due(c["got"], now))
        except Exception:
            wait = 1800.0
        c["attempt"], c["next"] = now, now + (wait if not failed else min(wait, FAILED_RETRY_S))
        json_state.write(_path(panel), c)
        if failed:
            log(f"[panels] {panel}: {failed} of {len(due)} sources didn't answer; their last good copies are kept")
        return {"ok": ok, "failed": failed}


_WANTED: dict[str, float] = {}                # panel -> when a card last asked for it, in this program


def wanted(panel: str, now: float | None = None) -> None:
    _WANTED[panel] = time.time() if now is None else now


def in_use(panel: str, now: float, cfg: dict | None = None) -> bool:
    """Fetched on the schedule only while it's used: the morning is on, or a
    card asked for it in the last day. Nothing is fetched for nobody."""
    cfg = cfg if cfg is not None else config.load()
    if panel in ("scores", "news") and not follows(panel, cfg):       # markets always has the indexes
        return False
    return bool((cfg.get("morning") or {}).get("on")) or now - _WANTED.get(panel, -1e18) < 86400


def run_due(now: float | None = None) -> dict:
    """The schedule's one pass: each panel in use, when it's due, and the
    weather when home is set and it's in use."""
    now = time.time() if now is None else now
    cfg = config.load()
    done = {}
    for panel in PANELS:
        try:
            if in_use(panel, now, cfg) and now >= float(kept(panel).get("next") or 0):
                done[panel] = refresh(panel, now)
        except Exception as e:                # one panel's trouble never holds up the others
            done[panel] = {"failed": type(e).__name__}
            log(f"[panels] {panel}: the refresh went wrong ({type(e).__name__})")
    try:
        if weather_here.home(cfg) and in_use("weather", now, cfg):
            got = weather_here.saved(now)
            if not got or now - got["at"] >= weather_here.EVERY_S or got["stale"]:
                done["weather"] = weather_here.refresh(now)
    except Exception as e:
        done["weather"] = {"failed": type(e).__name__}
        log(f"[panels] weather: the refresh went wrong ({type(e).__name__})")
    return done


def refresh_all(now: float | None = None) -> dict:
    """Everything, now (the morning run, before it builds the briefing)."""
    now = time.time() if now is None else now
    done = {}
    for panel in PANELS:
        try:
            done[panel] = refresh(panel, now)
        except Exception as e:
            done[panel] = {"failed": type(e).__name__}
    try:
        done["weather"] = weather_here.refresh(now)
    except weather_here.NotSet:
        pass
    except Exception as e:
        done["weather"] = {"failed": type(e).__name__}
    return done


class Runner:
    """The schedule, for as long as the program runs (main starts it)."""

    def __init__(self, every_s: float = TICK_S):
        self.every_s = every_s
        self._stop = asyncio.Event()

    def stop(self) -> None:
        self._stop.set()

    async def run(self) -> None:
        beating = asyncio.ensure_future(heartbeat.keep_beating("panels"))   # a slow pass isn't a stopped one
        try:
            await self._loop()
        finally:
            beating.cancel()
            with contextlib.suppress(BaseException):
                await beating

    async def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                await asyncio.to_thread(run_due)
            except Exception as e:
                log(f"[panels] the schedule went wrong this time ({type(e).__name__})")
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._stop.wait(), self.every_s)


# ---- what's kept, laid out -----------------------------------------------------------------------

def view(panel: str, now: float | None = None) -> dict:
    """The panel from what's kept, plus "as_of" (when the oldest source it
    used last answered, or None) and "failing" (sources not answering now)."""
    now = time.time() if now is None else now
    mod, _key = PANELS[panel]
    c = kept(panel)
    used = list(mod.sources(follows(panel)))
    try:
        out = mod.build(c["got"], follows(panel), now)
    except Exception as e:                    # a kept copy from an older shape: nothing to show
        log(f"[panels] {panel}: what's kept can't be laid out ({type(e).__name__})")
        out = {}
    times = [float(c["at"][k]) for k in used if k in c["at"]]
    ttl = getattr(mod, "source_ttl", None)
    live = [float(c["at"][k]) for k in used if k in c["at"] and not (ttl and ttl(k, now))]
    out["as_of"] = min(live or times) if times else None
    out["failing"] = [k for k in used if k in c["errors"]]
    return out


# ---- the fillers (cards.py) ---------------------------------------------------------------------

def _stale(v: dict) -> str:
    return "some of its feeds aren't answering, so it may be out of date" if v.get("failing") else ""


FOLLOWED = ("scores", "news", "markets")      # what the owner picked. The weather is only home's
NOT_HERE = {"unavailable": "what's followed isn't shown on this line"}


def fill_scores(card: dict, line, now: float) -> dict:
    if not household.sees_followed(line):
        return dict(NOT_HERE)
    wanted("scores", now)
    if not follows("scores"):
        return {"unavailable": "no team is followed yet"}
    v = view("scores", now)
    c = dash_scores.pick(v, card.get("key"))
    if c is None:
        return {"unavailable": "that isn't a team that's followed" if card.get("key") else "nothing has come in yet"}
    return {"text": dash_scores.card_text(c, now), "as_of": v["as_of"], "stale_note": _stale(v)}


def fill_news(card: dict, line, now: float) -> dict:
    if not household.sees_followed(line):
        return dict(NOT_HERE)
    wanted("news", now)
    if not follows("news"):
        return {"unavailable": "no news topic is followed"}
    v = view("news", now)
    sec = dash_news.pick(v, card.get("key"))
    if sec is None:
        return {"unavailable": "that isn't a topic that's followed"}
    text = dash_news.card_text(sec)
    return {"text": text, "as_of": v["as_of"], "stale_note": _stale(v)} if text else \
        {"unavailable": "no headlines have come in yet"}


def fill_markets(card: dict, line, now: float) -> dict:
    if not household.sees_followed(line):
        return dict(NOT_HERE)
    wanted("markets", now)
    v = view("markets", now)
    sym = dash_markets.symbol_for(card.get("key"), v)
    if sym is None:
        return {"unavailable": "that isn't an index, a rate or a ticker on the watchlist"}
    text, at = dash_markets.line_for(sym, v, now)
    if not text:
        return {"unavailable": "no quote for it has come in yet"}
    return {"text": text + ". Market data only, not advice.", "as_of": at or v["as_of"], "stale_note": _stale(v)}


cards.built_in("scores", fill_scores)
cards.built_in("news", fill_news)
cards.built_in("markets", fill_markets)
def fill_weather(card: dict, line, now: float) -> dict:
    wanted("weather", now)
    return weather_here.fill(card, line, now)


cards.built_in("weather", fill_weather)


# ---- a whole panel, for a phone's screen ----------------------------------------------------------

TITLES = {"weather": "The weather at home", "scores": "Scores", "news": "News", "markets": "Markets"}


def _scores_page(v: dict, now: float) -> list[dict]:
    rows = [dash_scores.row(c, now) for c in v.get("teams") or []]
    return [{"title": "", "rows": [{"name": head, "text": said} for head, said in rows]}]


def _news_page(v: dict, now: float) -> list[dict]:
    return [{"title": s["title"], "rows": [{"name": it["source"], "text": it["title"], "when": dash_news.when_text(it["at"], now)}
                                           for it in s["items"]]} for s in v.get("sections") or []]


def _markets_page(v: dict, now: float) -> list[dict]:
    m = dash_markets
    groups = (("Indexes", [k for k, _n in m.INDEXES]), ("Your list", v.get("tickers") or []), ("Rates", [k for k, _n in m.YIELDS]),
              ("Prices", [k for k, _n in m.COMMODITIES + m.CRYPTO]))
    out = []
    for title, syms in groups:
        rows = [r for r in (m.row(s, v, now) for s in syms) if r]
        out.append({"title": title, "rows": [{"name": r["name"], "text": r["text"],
                                              "move": "flat" if abs(r["pct"]) < 0.005 else "up" if r["pct"] > 0 else "down"}
                                             for r in rows]})
    return out


def _weather_page(now: float) -> dict:
    if not weather_here.home():
        return {"none": "Home isn't set for the weather yet. That's done in setup, at the Mac."}
    got = weather_here.saved(now)
    if not got:
        return {"none": "No forecast has come in yet."}
    fc, c = got["data"], weather_here.celsius()
    today = weather_here.now_words(fc, c)
    first = [("Now", today)] if today else []
    return {"at": got["at"], "old": "It couldn't be refreshed, so it may be out of date." if got["stale"] else "", "sections": [
        {"title": "", "rows": [{"name": n, "text": t} for n, t in first + weather_here.next_rows(fc, c)]},
        {"title": "The days ahead", "rows": [{"name": n, "text": t} for n, t in weather_here.week_rows(
            fc, c, datetime.date.fromtimestamp(now))]}],
        "note": f"Degrees are {'Celsius' if c else 'Fahrenheit'}."}


def _public_page(panel: str, now: float) -> dict:
    if panel != "markets" and not follows(panel):
        return {"none": "No team is followed yet." if panel == "scores" else "No news topic is followed yet."}
    v = view(panel, now)
    made = {"scores": _scores_page, "news": _news_page, "markets": _markets_page}[panel](v, now)
    return {"at": v["as_of"], "old": "Some of its feeds aren't answering, so it may be out of date." if v["failing"] else "",
            "sections": made, "note": "Market data only, not advice." if panel == "markets" else ""}


def page(panel: str, now: float | None = None) -> dict:
    """The whole panel from what's kept, never fetched: {"panel", "title",
    "when", "old", "none", "note", "sections": [{"title", "rows": [{"name",
    "text", "when" or "move" if it has one}]}]}. `none` says why there's
    nothing in it. ValueError for a panel there isn't."""
    if panel not in TITLES:
        raise ValueError(f"there's no {panel} panel")
    now = time.time() if now is None else now
    wanted(panel, now)
    got = _weather_page(now) if panel == "weather" else _public_page(panel, now)
    sections = [s for s in got.get("sections") or [] if s["rows"]]
    at = got.get("at")
    return {"panel": panel, "title": TITLES[panel], "when": f"From {_when(at, now)}" if at else "", "old": got.get("old") or "",
            "none": got.get("none") or ("" if sections else "Nothing has come in yet."), "note": got.get("note") or "",
            "sections": sections}


def _when(at: float, now: float) -> str:
    said, today = time.strftime("%-I:%M %p", time.localtime(at)), time.localtime(now)[:3]
    return said if time.localtime(at)[:3] == today else time.strftime("%a ", time.localtime(at)) + said


def words(got: dict) -> str:
    """A page as the assistant reads it: the same rows the phone shows."""
    out = [f"{got['title']}" + (f" ({got['when'][:1].lower() + got['when'][1:]})" if got["when"] else "") + "."]
    out += [got[k] for k in ("none", "old", "note") if got[k]]
    for s in got["sections"]:
        out += [f"{s['title']}:"] if s["title"] else []
        out += [f"  {r['name']}: {r['text']}" + (f" ({r['when']})" if r.get("when") else "") for r in s["rows"]]
    return "\n".join(out)


# ---- at the command line ------------------------------------------------------------------------

def find_team(league: str, words: str) -> list[dict]:
    """Teams in a league whose name has these words: [{"id", "name", "follow"}]."""
    url, params = dash_scores.teams_list(league)
    teams = dash_scores.parse_teams(_fetch(url, params, False))
    want = words.casefold().split()
    return [{**t, "follow": f"{league}:{t['id']}"} for t in teams if all(w in t["name"].casefold() for w in want)]


def main(argv: list[str]) -> int:
    if argv[:1] == ["refresh"] and len(argv) <= 2:
        which = argv[1:] or [*PANELS, "weather"]
        for p in which:
            if p == "weather":
                try:
                    print("weather:", weather_here.refresh(force=True))
                except weather_here.NotSet:
                    print("weather: home isn't set (settings: weather.lat and weather.lon)")
            elif p in PANELS:
                print(f"{p}:", refresh(p))
            else:
                print(f"there's no {p} panel")
                return 2
        return 0
    if argv[:1] == ["show"] and len(argv) in (2, 3) and argv[1] in cards.PANELS:
        got = cards.fill({"panel": argv[1], "key": argv[2] if len(argv) == 3 else ""}, household.MAC)
        print(got["text"])
        return 0 if not got.get("unavailable") else 1
    if argv[:1] == ["find"] and len(argv) >= 3 and argv[1] in dash_scores.LEAGUES:
        for t in find_team(argv[1], " ".join(argv[2:]))[:20]:
            print(f"{t['follow']:12} {t['name']}")
        return 0
    if argv[:1] == ["follow"] and len(argv) == 3 and argv[1] in ("teams", "topics", "tickers"):
        panel = {"teams": "scores", "topics": "news", "tickers": "markets"}[argv[1]]
        mod = PANELS[panel][0]
        picks = [x.strip() for x in argv[2].split(",") if x.strip()]
        bad = [x for x in picks if not mod.FOLLOW_RE.match(x)]
        if bad:
            print(f"Not something the {panel} follow: {', '.join(bad)}")
            return 2
        config.change(follow={argv[1]: picks})
        print(f"Following {argv[1]}: {', '.join(picks) or 'nothing'}")
        return 0
    print(__doc__.split("\n\n")[-1])
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
