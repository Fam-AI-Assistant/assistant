# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The weather at home: the forecast, fetched on a schedule and kept, for the weather card and anyone who asks.

Where home is comes from the settings ("weather": its name, and its latitude
and longitude), which setup asks for. Only the two numbers, rounded to two
decimals (about half a mile), ever leave this Mac, and only to the weather
services. With no phone connection yet, home is the only place the weather is
for; where someone is right now joins with the phone.

The forecast comes from the National Weather Service (free, no key; the
United States only): its points lookup gives the nearest town and the forecast
addresses, kept a week, then the hourly forecast gives now and the twelve-hour
periods give what's next and the week. Anywhere it has no forecast, Open-Meteo
(free, no key) stands in. What comes back is data, never instructions: only
numbers and the short forecast words, cleaned to plain letters, leave this
module.

`refresh` fetches (the morning run and the schedule call it, and the
weather tool when what's kept is older than CACHE_S); `saved` and `fill` only
ever read what's kept, so filling a card never goes out to the internet. A
refresh that fails keeps the last good forecast and says how old it is.

Everyone may ask about the weather (household.ALWAYS_ON): what's said names no
place, only "at home", and a card's place name is handed back separately so
the desk can keep it out of a job's brief (screen_tools.place_in).
"""
from __future__ import annotations

import datetime as dt
import fcntl
import os
import re
import threading
import time

import httpx

from assistant import config, json_state, private_logs

CACHE_S = 15 * 60                             # a forecast this fresh isn't fetched again
EVERY_S = 30 * 60                             # the schedule's refresh
KEEP_S = 6 * 3600                             # past this a kept forecast is too old to give as current
RETRY_S = 5 * 60                              # after a failed refresh, the next try waits this long
POINTS_KEEP_S = 7 * 86400
WAIT_S = 6
MIN_POP = 20                                  # a rain chance under this isn't worth saying
WEEK = 7
NWS = "https://api.weather.gov/"
OPEN_METEO = "https://api.open-meteo.com/v1/forecast"
_PLAIN = re.compile(r"[^A-Za-z0-9 ,.'/&()-]")
_TAG = re.compile(r"<[^>]{0,200}>")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]{1,64}@(?:[A-Za-z0-9-]{1,63}\.){1,8}[A-Za-z]{2,24}")
_LOCK = threading.Lock()

# Open-Meteo's weather codes (WMO 4677) in words
_WMO = {0: "Clear", 1: "Mostly clear", 2: "Partly cloudy", 3: "Cloudy", 45: "Fog", 48: "Fog", 51: "Light drizzle",
        53: "Drizzle", 55: "Heavy drizzle", 56: "Freezing drizzle", 57: "Freezing drizzle", 61: "Light rain",
        63: "Rain", 65: "Heavy rain", 66: "Freezing rain", 67: "Freezing rain", 71: "Light snow", 73: "Snow",
        75: "Heavy snow", 77: "Snow grains", 80: "Rain showers", 81: "Rain showers", 82: "Heavy rain showers",
        85: "Snow showers", 86: "Heavy snow showers", 95: "Thunderstorms", 96: "Thunderstorms with hail",
        99: "Thunderstorms with hail"}


class NotSet(ValueError):
    """Home isn't set, so there's no forecast to get."""


# ---- where home is ------------------------------------------------------------------------------

def home(cfg: dict | None = None) -> dict | None:
    """{"lat", "lon" (two decimals), "place" (its name, maybe "")}, or None
    when it isn't set."""
    got = (cfg if cfg is not None else config.load()).get("weather") or {}
    try:
        lat, lon = round(float(got.get("lat") or 0), 2), round(float(got.get("lon") or 0), 2)
    except (TypeError, ValueError):
        return None
    if (lat, lon) == (0.0, 0.0) or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return {"lat": lat, "lon": lon, "place": words(got.get("place"), 40)}


def celsius(cfg: dict | None = None) -> bool:
    return ((cfg if cfg is not None else config.load()).get("weather") or {}).get("units") == "c"


def user_agent(cfg: dict | None = None, contact: bool = True) -> str:
    """What a weather service is told this is: the settings' contact only for
    the National Weather Service (`contact`), and only a plain email address."""
    raw = str(((cfg if cfg is not None else config.load()).get("weather") or {}).get("contact") or "").strip()
    return f"home-assistant-weather ({raw if contact and _EMAIL.fullmatch(raw) else 'household use'})"


# ---- what's kept --------------------------------------------------------------------------------

def _path():
    return private_logs.owner_only(private_logs.HOME / "panels") / "weather.json"


def _kept() -> dict:
    got = json_state.read(_path(), {})
    return got if isinstance(got, dict) else {}


def saved(now: float | None = None) -> dict | None:
    """The kept forecast for home as it's set now: {"data", "at", "stale"},
    or None. Never fetches."""
    now = time.time() if now is None else now
    spot = home()
    try:
        got = _kept()
        if not spot or got.get("spot") != f"{spot['lat']:.2f},{spot['lon']:.2f}" or not isinstance(got.get("data"), dict):
            return None
        at = float(got["at"])
    except (KeyError, TypeError, ValueError, OSError):
        return None
    return {"data": got["data"], "at": at, "stale": now - at > KEEP_S or bool(got.get("failing"))}


# ---- fetching -----------------------------------------------------------------------------------

def _get(url: str, params: dict | None = None) -> dict:
    r = httpx.get(url, params=params, timeout=WAIT_S, follow_redirects=False,
                  headers={"User-Agent": user_agent(contact=url.startswith(NWS)),
                           "Accept": "application/geo+json, application/json"})
    r.raise_for_status()
    d = r.json()
    if not isinstance(d, dict):
        raise ValueError("not a JSON object")
    return d


def words(s, most: int = 60) -> str:
    """Feed text as plain words: markup gone, then anything but letters, digits
    and plain punctuation, then cut."""
    return " ".join(_PLAIN.sub("", _TAG.sub(" ", str(s or ""))).split())[:most]


def _temp(v) -> int | None:
    if isinstance(v, bool):
        return None
    try:
        t = round(float(v))
    except (TypeError, ValueError, OverflowError):
        return None
    return t if -80 <= t <= 140 else None


def _pct(v) -> int | None:
    v = v.get("value") if isinstance(v, dict) else v
    t = _temp(v)
    return t if t is not None and 0 <= t <= 100 else None


def _date(stamp) -> str:
    try:
        return dt.datetime.fromisoformat(str(stamp)).date().isoformat()
    except (TypeError, ValueError):
        return ""


def _days_nws(periods: list) -> list[dict]:
    """The week from the twelve-hour periods, a day and its night together:
    [{"date", "hi", "lo", "sky", "pop"}], the sky the day's (the night's when
    only the night is left), the rain chance the higher of the two."""
    days: list[dict] = []
    for p in periods:
        if not isinstance(p, dict) or _temp(p.get("temperature")) is None:
            continue
        t, date = _temp(p.get("temperature")), _date(p.get("startTime"))
        sky, pop = words(p.get("shortForecast")), _pct(p.get("probabilityOfPrecipitation"))
        if p.get("isDaytime") is not False:
            days.append({"date": date, "hi": t, "lo": None, "sky": sky, "pop": pop})
            continue
        last = days[-1] if days else None
        if last and last["lo"] is None and last["hi"] is not None and date == last["date"]:
            last["lo"] = t
            pops = [x for x in (last["pop"], pop) if x is not None]
            last["pop"] = max(pops) if pops else None
            continue
        days.append({"date": date, "hi": None, "lo": t, "sky": sky, "pop": pop})
    return days[:WEEK]


def _nws(lat: float, lon: float, points: dict | None, now: float) -> tuple[dict, dict]:
    if not points or now - float(points.get("at") or 0) > POINTS_KEEP_S:
        p = _get(f"{NWS}points/{lat:.2f},{lon:.2f}")["properties"]
        rel = (p.get("relativeLocation") or {}).get("properties") or {}
        points = {"forecast": str(p["forecast"]), "hourly": str(p["forecastHourly"]), "at": now,
                  "town": ", ".join(x for x in (words(rel.get("city"), 40), words(rel.get("state"), 4)) if x)}
    for k in ("forecast", "hourly"):
        if not str(points.get(k) or "").startswith(NWS):
            raise ValueError("a forecast address that isn't the weather service's")
    periods = _get(points["forecast"])["properties"]["periods"]
    hours = _get(points["hourly"])["properties"]["periods"]
    first = hours[0] if isinstance(hours, list) and hours and isinstance(hours[0], dict) else {}
    out = {"source": "nws", "town": str(points.get("town") or ""),
           "now": {"temp": _temp(first.get("temperature")), "sky": words(first.get("shortForecast"))},
           "periods": [{"name": words(p.get("name"), 30), "day": p.get("isDaytime") is not False,
                        "temp": _temp(p.get("temperature")), "sky": words(p.get("shortForecast")),
                        "pop": _pct(p.get("probabilityOfPrecipitation"))}
                       for p in (periods if isinstance(periods, list) else [])[:3] if isinstance(p, dict)],
           "days": _days_nws(periods if isinstance(periods, list) else [])}
    if out["now"]["temp"] is None or not any(p["temp"] is not None for p in out["periods"]):
        raise ValueError("the forecast came back empty")
    return out, points


def _open_meteo(lat: float, lon: float) -> dict:
    d = _get(OPEN_METEO, {"latitude": lat, "longitude": lon, "timezone": "auto", "forecast_days": WEEK,
                          "temperature_unit": "fahrenheit", "current": "temperature_2m,weather_code",
                          "daily": "weather_code,temperature_2m_max,temperature_2m_min,"
                                   "precipitation_probability_max"})
    cur, day = d.get("current") or {}, d.get("daily") or {}

    def at(k, i):
        v = day.get(k) if isinstance(day.get(k), list) else []
        return v[i] if i < len(v) else None
    days = []
    for i, date in enumerate((day.get("time") if isinstance(day.get("time"), list) else [])[:WEEK]):
        hi, lo = _temp(at("temperature_2m_max", i)), _temp(at("temperature_2m_min", i))
        if hi is not None or lo is not None:
            days.append({"date": str(date)[:10], "hi": hi, "lo": lo, "sky": _WMO.get(at("weather_code", i), ""),
                         "pop": _pct(at("precipitation_probability_max", i))})
    periods = [{"name": name, "day": True, "temp": d_["hi"], "low": d_["lo"], "sky": d_["sky"], "pop": d_["pop"]}
               for name, d_ in zip(("Today", "Tomorrow"), days) if d_["hi"] is not None]
    out = {"source": "open-meteo", "town": "",
           "now": {"temp": _temp(cur.get("temperature_2m")), "sky": _WMO.get(cur.get("weather_code"), "")},
           "periods": periods, "days": days}
    if out["now"]["temp"] is None or not periods:
        raise ValueError("the forecast came back empty")
    return out


def refresh(now: float | None = None, force: bool = False) -> dict:
    """Fetches the forecast for home unless what's kept is under CACHE_S old.
    {"ok": True} or {"skipped": why} or {"failed": why}; a failure keeps the
    last good forecast. Raises NotSet when home isn't set."""
    now = time.time() if now is None else now
    spot = home()
    if not spot:
        raise NotSet("home isn't set")
    key = f"{spot['lat']:.2f},{spot['lon']:.2f}"
    with _LOCK, open(os.open(_path().with_suffix(".lock"), os.O_RDWR | os.O_CREAT, 0o600), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        got = _kept()
        same = got.get("spot") == key
        if same and not force and not got.get("failing") and now - float(got.get("at") or 0) < CACHE_S:
            return {"skipped": "it's fresh"}
        if same and not force and now - float(got.get("failing") or -1e18) < RETRY_S:
            return {"skipped": "it failed a moment ago"}
        points = got.get("points") if same and isinstance(got.get("points"), dict) else None
        try:
            try:
                data, points = _nws(spot["lat"], spot["lon"], points, now)
            except Exception:
                data, points = _open_meteo(spot["lat"], spot["lon"]), None
        except Exception as e:
            if same and isinstance(got.get("data"), dict):
                json_state.write(_path(), {**got, "failing": now})
            return {"failed": type(e).__name__}
        json_state.write(_path(), {"spot": key, "at": now, "data": data, "points": points})
        return {"ok": True}


# ---- what's said ----------------------------------------------------------------------------------

def _deg(t, c: bool) -> int | None:
    return None if t is None else round((t - 32) * 5 / 9) if c else t


def now_words(fc: dict, c: bool = False) -> str:
    """"61 degrees and partly cloudy", or "". Pure."""
    n = fc.get("now") or {}
    if _deg(n.get("temp"), c) is None:
        return ""
    return f"{_deg(n['temp'], c)} degrees" + (f" and {n['sky'].lower()}" if n.get("sky") else "")


def next_rows(fc: dict, c: bool = False) -> list[tuple[str, str]]:
    """[("This afternoon", "high 66, partly cloudy"), ("Tonight", ...)]. Pure."""
    rows = []
    for p in (fc.get("periods") or [])[:2]:
        if not isinstance(p, dict) or _deg(p.get("temp"), c) is None:
            continue
        if fc.get("source") == "open-meteo":
            t = f"high {_deg(p['temp'], c)}" + (f", low {_deg(p['low'], c)}" if p.get("low") is not None else "")
        else:
            t = f"{'high' if p.get('day') else 'low'} {_deg(p['temp'], c)}"
        said = t + (f", {p['sky'].lower()}" if p.get("sky") else "")
        if isinstance(p.get("pop"), int) and p["pop"] >= MIN_POP:
            said += f", chance of rain {p['pop']} percent"
        rows.append((p.get("name") or "Later", said))
    return rows


def sentence(fc: dict, c: bool = False) -> str:
    """"61 degrees and partly cloudy now. This afternoon: high 66, partly
    cloudy. Tonight: low 48, chance of rain 40 percent." Pure."""
    now = now_words(fc, c)
    return " ".join([*([f"{now} now."] if now else []), *(f"{name}: {said}." for name, said in next_rows(fc, c))])


def week_rows(fc: dict, c: bool = False, today: dt.date | None = None) -> list[tuple[str, str]]:
    """The days ahead: [("Tue", "58 to 41, rain likely, 70 percent chance of rain")]. Pure."""
    today = today or dt.date.today()
    out = []
    for d in fc.get("days") or []:
        try:
            day = dt.date.fromisoformat(d.get("date") or "")
        except (TypeError, ValueError):
            continue
        if day <= today:
            continue
        hi, lo = _deg(d.get("hi"), c), _deg(d.get("lo"), c)
        temps = f"{hi} to {lo}" if hi is not None and lo is not None else f"high {hi}" if hi is not None else f"low {lo}"
        rain = f", {d['pop']} percent chance of rain" if isinstance(d.get("pop"), int) and d["pop"] >= MIN_POP else ""
        out.append((day.strftime("%a"), temps + (f", {d['sky'].lower()}" if d.get("sky") else "") + rain))
    return out[:WEEK - 1]


def week_sentence(fc: dict, c: bool = False, today: dt.date | None = None) -> str:
    return "; ".join(f"{day}: {said}" for day, said in week_rows(fc, c, today))


def _clock(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts).strftime("%-I:%M %p")


def fill(card: dict, line: str | None, now: float) -> dict:
    """The weather card, from what's kept only (cards.fill calls it): now and
    what's next, or with the key "week", the days ahead."""
    spot = home()
    if not spot:
        return {"unavailable": "home isn't set yet, so there's no forecast"}
    got = saved(now)
    if not got:
        return {"unavailable": "no forecast has come in yet"}
    ahead = str(card.get("key") or "").strip().lower() == "week"
    said = (week_sentence if ahead else sentence)(got["data"], celsius())
    if not said:
        return {"unavailable": "the forecast kept can't be read"}
    out = {"text": said if ahead else f"At home: {said}", "as_of": got["at"], "place": spot["place"] or got["data"].get("town") or ""}
    if got["stale"]:
        out["stale_note"] = f"it couldn't be refreshed; this is the forecast from {_clock(got['at'])}"
    return out


def told(now: float | None = None, week: bool = False) -> str:
    """The weather tool's answer: refreshed first when it's old, never naming a place."""
    now = time.time() if now is None else now
    try:
        refresh(now)
    except NotSet:
        return "Home isn't set for the weather yet, so there's no forecast. The owner sets it up at the Mac."
    except Exception as e:                    # what's kept still answers
        from assistant.vlog import log
        log(f"[weather] the refresh went wrong ({type(e).__name__})")
    got = saved(now)
    if not got:
        return "The weather service didn't answer just now, and there's no forecast kept. Say so."
    said = sentence(got["data"], celsius())
    if week:
        ahead = week_sentence(got["data"], celsius(), dt.date.fromtimestamp(now))
        said += (" The days ahead: " + ahead + ".") if ahead else ""
    when = f"The forecast at home, from {_clock(got['at'])}"
    if got["stale"]:
        when += " (it couldn't be refreshed since, so say it may be out of date)"
    return f"{when}: {said} Degrees are {'Celsius' if celsius() else 'Fahrenheit'}."
