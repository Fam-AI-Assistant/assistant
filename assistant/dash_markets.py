# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Markets: the U.S. indexes, the household's own watchlist, rates, oil and crypto, from free public feeds.

Where the numbers come from, all free and keyless:
  quotes   CNBC's public quote service, the one its own site reads: indexes,
           index futures, any U.S. stock and oil. Unofficial, so it's
           read strictly and may change.
  crypto   CoinGecko's public API.
  yields   the U.S. Treasury's own daily yield curve, once a day.

Only a name, a number shaped like a number and a time leave this module.
Market data only: nobody's holdings or accounts, and no buy or sell words.
The watchlist is the owner's own pick (settings "follow" "tickers"), empty
until they choose.

Before the open on a weekday morning the indexes only have yesterday's
close, so an index card shows its futures instead, with the close beside it.
"""
from __future__ import annotations

import csv
import io
import re
from datetime import datetime, time as dtime, timedelta
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")             # the market's own clock
CNBC = "https://quote.cnbc.com/quote-html-webservice/restQuote/symbolType/symbol"
COINGECKO = "https://api.coingecko.com/api/v3/simple/price"
TREASURY = "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/{year}/all"

INDEXES = ((".SPX", "S&P 500"), (".DJI", "Dow"), (".IXIC", "Nasdaq"), (".RUT", "Russell 2000"), (".VIX", "VIX"))
FUTURES = (("@SP.1", "S&P 500 futures"), ("@DJ.1", "Dow futures"), ("@ND.1", "Nasdaq 100 futures"))
PRE_OPEN = {".SPX": "@SP.1", ".DJI": "@DJ.1", ".IXIC": "@ND.1"}
COMMODITIES = (("@CL.1", "Oil"),)
CRYPTO = (("bitcoin", "Bitcoin"), ("ethereum", "Ethereum"))
YIELDS = (("2 Yr", "2-year Treasury"), ("10 Yr", "10-year Treasury"), ("30 Yr", "30-year Treasury"))
FOLLOW_RE = re.compile(r"^[A-Z][A-Z0-9]{0,5}(?:\.[A-Z])?$")
DEFAULT_FOLLOW: tuple = ()
MOST = 20
OPEN_S, CLOSED_S, CURVE_S = 300, 1800, 3 * 3600
_NUM = re.compile(r"^[+-]?[0-9][0-9,]{0,12}(?:\.[0-9]{1,6})?%?$")
# what a card's key may call each fixed row
NAMES = {**{n.casefold(): s for s, n in INDEXES + COMMODITIES + CRYPTO + YIELDS},
         **{s.lstrip(".@").casefold(): s for s, _ in INDEXES + COMMODITIES},
         "s&p": ".SPX", "sp500": ".SPX", "s&p500": ".SPX", "dow jones": ".DJI", "nasdaq composite": ".IXIC",
         "btc": "bitcoin", "eth": "ethereum", "10-year": "10 Yr", "10 year": "10 Yr", "2-year": "2 Yr",
         "30-year": "30 Yr", "crude": "@CL.1", "oil": "@CL.1"}


class FeedChanged(ValueError):
    """A feed's answer didn't have the shape this reads."""


def sources(tickers: list[str], now: datetime | None = None) -> dict[str, tuple]:
    now = now or datetime.now(ET)
    fixed = [s for s, _ in INDEXES + FUTURES + COMMODITIES]
    symbols = fixed + [t for t in dict.fromkeys(tickers) if FOLLOW_RE.match(str(t)) and t not in fixed][:MOST]
    out = {
        "quotes": (CNBC, {"symbols": "|".join(symbols), "requestMethod": "itv", "noform": "1", "partnerId": "2",
                          "fund": "1", "exthrs": "1", "output": "json"}),
        "crypto": (COINGECKO, {"ids": ",".join(i for i, _ in CRYPTO), "vs_currencies": "usd",
                               "include_24hr_change": "true", "include_last_updated_at": "true"}),
        "curve": _curve(now.year),
    }
    if now.month == 1 and now.day <= 20:      # a new year's file has a day or two, or none
        out["curve_last_year"] = _curve(now.year - 1)
    return out


def _curve(year: int) -> tuple:
    return (TREASURY.format(year=year), {"type": "daily_treasury_yield_curve", "field_tdr_date_value": str(year),
                                         "_format": "csv"}, "text")


def source_ttl(key: str, now: float) -> float:
    return CURVE_S if key.startswith("curve") else 0


def num(v) -> float:
    s = str(v if v is not None else "").strip()
    if not _NUM.match(s):
        raise FeedChanged("a number that isn't one")
    return float(s.replace(",", "").replace("%", ""))


def change(v) -> float:
    """A change, where the quote service says UNCH (or nothing) for none."""
    return 0.0 if str(v if v is not None else "").strip().upper() in ("", "UNCH") else num(v)


def _ts(raw) -> tuple[float, bool]:
    """(when, whether it has a time of day). A bare date is that day's close."""
    raw = str(raw or "").strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        d = datetime.strptime(raw, "%Y-%m-%d").date()
        return datetime.combine(d, dtime(16, 0), ET).timestamp(), False
    try:
        return datetime.strptime(raw, "%Y-%m-%dT%H:%M:%S.%f%z").timestamp(), True
    except ValueError:
        raise FeedChanged("a time that can't be read") from None


def parse_quotes(data: dict) -> dict:
    try:
        rows = data["FormattedQuoteResult"]["FormattedQuote"]
    except (KeyError, TypeError):
        raise FeedChanged("no quotes in it") from None
    if not isinstance(rows, list) or not rows:
        raise FeedChanged("no quotes in it")
    out = {}
    for q in rows:
        if not isinstance(q, dict):
            raise FeedChanged("a quote that isn't one")
        if q.get("code") != 0:
            continue                          # a ticker it doesn't know: left off
        sym = str(q.get("symbol") or "")
        if not re.fullmatch(r"[.@]?[A-Z0-9]{1,8}(?:\.[A-Z0-9]{1,2})?", sym):
            raise FeedChanged("an odd symbol")
        try:
            at, clock = _ts(q.get("last_time"))
            out[sym] = {"last": num(q.get("last")), "change": change(q.get("change")),
                        "pct": change(q.get("change_pct")), "at": at, "clock": clock}
        except FeedChanged:
            continue                          # one odd row is left off; the rest still count
    if not out:
        raise FeedChanged("no symbols it knows")
    return out


def parse_crypto(data: dict) -> dict:
    out = {}
    for cid, _name in CRYPTO:
        row = data.get(cid) if isinstance(data, dict) else None
        vals = [row.get(k) for k in ("usd", "usd_24h_change", "last_updated_at")] if isinstance(row, dict) else []
        if len(vals) != 3 or not all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in vals):
            raise FeedChanged(f"odd numbers for {cid}")
        if not (0 < vals[0] < 1e9 and -100 < vals[1] < 1000):
            raise FeedChanged(f"numbers out of range for {cid}")
        out[cid] = {"last": float(vals[0]), "pct": float(vals[1]), "at": float(vals[2])}
    return out


def parse_curve(text) -> dict:
    """A year's yield curve file: its newest two days, {"days": [[date, {column: yield}]]}.
    A new year's file may have one day or none."""
    if not isinstance(text, str) or not text.startswith("Date,"):
        raise FeedChanged("not the yield curve")
    reader = csv.DictReader(io.StringIO(text))
    if any(col not in (reader.fieldnames or []) for col, _ in YIELDS):
        raise FeedChanged("not the yield curve")
    days = []
    for r in reader:
        try:
            days.append((datetime.strptime(r["Date"], "%m/%d/%Y").date().isoformat(), {c: num(r[c]) for c, _ in YIELDS}))
        except (ValueError, KeyError):
            raise FeedChanged("a day that can't be read") from None
    days.sort(reverse=True)
    return {"days": [list(d) for d in days[:2]]}


def curve(got: dict) -> dict:
    """The newest two days across this year's file and, early in January, last
    year's: {"at", "yields": {column: {"last", "change"}}}, or {}."""
    days = sorted({d: y for k in ("curve_last_year", "curve") for d, y in (got.get(k) or {}).get("days") or []}.items(),
                  reverse=True)
    if len(days) < 2:
        return {}
    (d0, y0), (_d1, y1) = days[:2]
    return {"at": datetime.combine(datetime.fromisoformat(d0).date(), dtime(16, 0), ET).timestamp(),
            "yields": {c: {"last": y0[c], "change": round(y0[c] - y1[c], 3)} for c, _ in YIELDS}}


def parse(key: str, data):
    readers = {"quotes": parse_quotes, "crypto": parse_crypto, "curve": parse_curve, "curve_last_year": parse_curve}
    if key not in readers:
        raise FeedChanged("a source this doesn't know")
    return readers[key](data)


# ---- the market's hours -------------------------------------------------------------------------

def session(now: float) -> str:
    """"pre" (weekdays 4 to 9:30 AM Eastern), "regular" (to 4 PM), "post" (to 8 PM), else "closed"."""
    d = datetime.fromtimestamp(now, ET)
    if d.weekday() >= 5:
        return "closed"
    t = d.time()
    if dtime(4) <= t < dtime(9, 30):
        return "pre"
    if dtime(9, 30) <= t < dtime(16):
        return "regular"
    return "post" if dtime(16) <= t < dtime(20) else "closed"


def before_open(now: float) -> bool:
    """A weekday before 9:30 AM Eastern: the indexes only have yesterday's close."""
    d = datetime.fromtimestamp(now, ET)
    return d.weekday() < 5 and d.time() < dtime(9, 30)


def when_text(at: float, clock: bool, now: float) -> str:
    d, today = datetime.fromtimestamp(at, ET), datetime.fromtimestamp(now, ET).date()
    if not clock:
        return "today's close" if d.date() == today else f"{d.strftime('%a')} close"
    local = datetime.fromtimestamp(at)
    return local.strftime("%-I:%M %p") if d.date() == today else local.strftime("%a %-I:%M %p")


# ---- the words ------------------------------------------------------------------------------------

def _signed(v: float) -> str:
    return f"{'+' if v > 0 else ''}{v:,.2f}"


def _move(pct: float) -> str:
    return "flat" if abs(pct) < 0.005 else f"{'up' if pct > 0 else 'down'} {abs(pct):.2f}%"


def build(got: dict, tickers: list[str], now: float) -> dict:
    return {"quotes": got.get("quotes") or {}, "crypto": got.get("crypto") or {}, "curve": curve(got),
            "tickers": [t for t in tickers if FOLLOW_RE.match(str(t))][:MOST]}


def symbol_for(key: str, view: dict) -> str | None:
    """What a card's key names: a fixed row by name or symbol, or a ticker on the watchlist."""
    k = " ".join(str(key or "").split()).casefold()
    if not k:
        return ".SPX"
    if k in NAMES:
        return NAMES[k]
    up = k.upper()
    return up if up in (view.get("tickers") or []) else None


def row(sym: str, view: dict, now: float) -> dict | None:
    """One row: {"name", "text", "pct" (its move, for up or down), "at" (when its
    number is from)}, or None with no number for it."""
    names = dict(INDEXES + FUTURES + COMMODITIES)
    q, crypto, curve = view.get("quotes") or {}, view.get("crypto") or {}, view.get("curve") or {}
    if sym in dict(CRYPTO):
        c = crypto.get(sym)
        return c and {"name": dict(CRYPTO)[sym], "text": f"{c['last']:,.2f}, {_move(c['pct'])} in a day", "pct": c["pct"],
                      "at": c["at"]}
    if sym in dict(YIELDS):
        y = (curve.get("yields") or {}).get(sym)
        return y and {"name": dict(YIELDS)[sym], "text": f"{y['last']:.2f}%, {_signed(y['change'])} points, "
                      f"{when_text(curve['at'], False, now)}", "pct": y["change"], "at": curve["at"]}
    if sym in PRE_OPEN and before_open(now) and PRE_OPEN[sym] in q:
        f, idx = q[PRE_OPEN[sym]], q.get(sym)
        said = f"{f['last']:,.2f}, {_move(f['pct'])} ({when_text(f['at'], f['clock'], now)})"
        if idx:
            said += f"; the {names[sym]} at {when_text(idx['at'], False, now)} {idx['last']:,.2f}"
        return {"name": names[PRE_OPEN[sym]], "text": said, "pct": f["pct"], "at": f["at"]}
    x = q.get(sym)
    return x and {"name": names.get(sym, sym), "text": f"{x['last']:,.2f}, {_move(x['pct'])} "
                  f"({when_text(x['at'], x['clock'], now)})", "pct": x["pct"], "at": x["at"]}


def line_for(sym: str, view: dict, now: float) -> tuple[str, float | None]:
    """(one row in words, when its number is from), or ("", None)."""
    got = row(sym, view, now)
    return (f"{got['name']} {got['text']}", got["at"]) if got else ("", None)


def briefing_lines(view: dict, now: float, skip=()) -> list[str]:
    """The briefing's lines under its index cards: the other big numbers,
    then the watchlist's biggest movers. Code's own words."""
    rows = [line_for(s, view, now)[0] for s in (".RUT", "10 Yr", "@CL.1", "bitcoin") if s not in skip]
    out = [r for r in rows if r]
    q = view.get("quotes") or {}
    mine = sorted((t for t in view.get("tickers") or [] if t in q), key=lambda t: -abs(q[t]["pct"]))
    if mine:
        head = "Watchlist, biggest moves at the last close" if before_open(now) else "Watchlist, biggest moves"
        out.append(f"{head}: " + ", ".join(f"{t} {_move(q[t]['pct'])}" for t in mine[:3]))
    return out


def next_due(got: dict, now: float) -> float:
    """Every five minutes on weekdays 4 AM to 8:15 PM Eastern, else half an hour."""
    d = datetime.fromtimestamp(now, ET)
    if d.weekday() < 5 and dtime(4) <= d.time() < dtime(20, 15):
        return OPEN_S
    nxt = datetime.combine(d.date(), dtime(4), ET)
    if nxt <= d:
        nxt += timedelta(days=1)
    while nxt.weekday() >= 5:
        nxt += timedelta(days=1)
    return max(60, min(CLOSED_S, nxt.timestamp() - now))
