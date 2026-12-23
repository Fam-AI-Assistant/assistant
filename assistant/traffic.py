# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""How long a drive takes with the traffic there is, and the two things anybody
can ask for about one. Off until the owner switches it on in setup.

  how long       "How long to the airport?" From home, or from a place they name.
  when to leave  "Tell me when to leave for the dentist, I have to be there at
                 three." A reminder that keeps up with the traffic (drive_watch.py)

The owner's own calendar can be watched the same way, by a switch of its own
(trip_leave.py).

TomTom answers, on the owner's own key (tomtom_key.py). It's sent the words for
the place, where home is, and when the drive would be; never who asked, or
what for. Where home is goes with the saved keys, "traffic-home", because it's
the address: two numbers, in no setting, note or log, and in none of the
backups. Nobody's phone is asked where it is: every drive starts at home unless
they say otherwise.

What comes back is data. The time is a number. A place's name is cut to plain
letters before it's said or kept, and a link is never looked up as a place.

What can go wrong is raised as NoAnswer, in words that can be said. The key is
part of the address TomTom is asked at, so no error from there is ever passed
on or logged as it came.
"""
from __future__ import annotations

import asyncio
import math
import re
import time
import unicodedata
from dataclasses import asdict, dataclass
from datetime import datetime
from urllib.parse import quote

import httpx

from assistant import config, credentials, lockdown, place_lookup, reminders, tomtom_key, weather_here

HOME = "traffic-home"                         # the saved secret
SEARCH = "https://api.tomtom.com/search/2/search/"
ROUTE = "https://api.tomtom.com/routing/1/calculateRoute/"
WAIT_S = 15
FAR_MILES = 150                               # further than this is asked about first: there's a Springfield in every state
MOST_MINUTES = 24 * 60
PLACE_MOST = 120
ONE_PLACE = ("POI", "Point Address", "Address Range")        # and not a whole street or town
HOME_WORDS = ("home", "my home", "our home", "my house", "our house", "the house")
HERE_WORDS = ("here", "where i am", "my location", "current location", "my current location")
_A_LINK = re.compile(r"[<>@\\{}|]|://|\bwww\.|\b[a-z0-9-]+\.(?:com|org|net|gov|edu|io|me|us|app|link|ly)\b", re.I)
STREET = re.compile(r"\b\d{1,6}\s+(?:[NSEW]\.?\s+)?(?:[A-Za-z0-9']+\s+){1,4}(?:St|Street|Rd|Road|Ave|Avenue|Blvd|Boulevard|Dr|Drive|Ln|Lane|"
                    r"Ct|Court|Way|Pkwy|Parkway|Hwy|Highway|Pl|Place|Cir|Circle|Trl|Trail)\b", re.I)


class NoAnswer(Exception):
    """There's no drive time, and why, in words that can be said."""


@dataclass(frozen=True)
class Place:
    name: str                                 # what it's called, or its address
    where: str                                # the address, or as much as there is
    lat: float
    lon: float
    one: bool                                 # whether it's one place, not a whole street or town
    home: bool = False                        # it's the owner's home, whose spot is never kept with a drive

    @property
    def at(self) -> tuple[float, float]:
        return self.lat, self.lon

    @property
    def called(self) -> str:
        return self.name if self.where in ("", self.name) else f"{self.name}, {self.where}"


@dataclass(frozen=True)
class Drive:
    minutes: int                              # with the traffic then
    clear: int                                # with none


# ---- how it's set -----------------------------------------------------------------------------------

def settings() -> dict:
    return config.load()["traffic"]


def on() -> bool:
    return bool(settings()["on"])


def _spot(lat, lon) -> tuple[float, float] | None:
    if any(isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) for x in (lat, lon)):
        return None
    return (float(lat), float(lon)) if abs(lat) <= 90 and abs(lon) <= 180 else None


def home() -> tuple[float, float] | None:
    try:
        lat, _, lon = credentials.get(HOME).partition(",")
        return _spot(float(lat), float(lon))
    except (OSError, ValueError):
        return None


def keep_home(place: Place) -> None:
    credentials.put(HOME, f"{place.lat:.5f},{place.lon:.5f}")


def miles(a: tuple[float, float], b: tuple[float, float]) -> float:
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 3958.8 * 2 * math.asin(min(1.0, math.sqrt(h)))


# ---- asking TomTom ------------------------------------------------------------------------------------

def _get(what: str, url: str, params: dict, key: str = "") -> dict:
    """TomTom's answer. `key`: one that's being tried, before it's saved; what
    it's told about that one isn't about the one that's kept."""
    trying = bool(key)
    try:
        if not trying:
            key = tomtom_key.get()
            tomtom_key.spend(what)
    except tomtom_key.Enough:
        raise NoAnswer("Traffic can't be looked up: that's as many as are asked in a day.") from None
    except tomtom_key.NoKey:
        tomtom_key.went_wrong(tomtom_key.MISSING)
        raise NoAnswer("Traffic can't be looked up: there's no TomTom key saved.") from None
    try:
        r = httpx.get(url, params={**params, "key": key}, timeout=WAIT_S, follow_redirects=False,
                      headers={"User-Agent": "home-assistant-traffic (household use)"})
    except httpx.HTTPError:                   # its words can have the key in them
        raise NoAnswer("TomTom couldn't be reached just now.") from None
    wrong = tomtom_key.kind_of(r.status_code, r.text[:500])
    if wrong:
        if not trying:
            tomtom_key.went_wrong(wrong)
        raise NoAnswer("TomTom turned down the key." if wrong == tomtom_key.REFUSED else "TomTom says the key is over its limit for now.")
    if r.status_code == 400 and what == "route":
        if not trying:
            tomtom_key.answered()             # it's the drive it can't do; the key is good
        raise NoAnswer("TomTom knows no way to drive there.")
    try:
        got = r.json() if r.status_code == 200 else None
    except ValueError:
        got = None
    if not isinstance(got, dict):
        raise NoAnswer("TomTom didn't give an answer that makes sense.")
    if not trying:
        tomtom_key.answered()
    return got


def plain(s, most: int = 60) -> str:
    """Letters, digits and plain marks only, without their accents."""
    return weather_here.words(unicodedata.normalize("NFKD", str(s or "").translate(place_lookup._LETTERS)), most)


def place_words(said) -> str:
    """What they called the place, as it's looked up, or "" for what isn't one."""
    got = "".join(c for c in " ".join(str(said or "").split()) if c.isprintable())
    return got if got and len(got) <= PLACE_MOST and re.search(r"\w", got) and not _A_LINK.search(got) else ""


def _place(row) -> Place | None:
    if not isinstance(row, dict):
        return None
    poi, address, at = (row.get(k) if isinstance(row.get(k), dict) else {} for k in ("poi", "address", "position"))
    spot, where = _spot(at.get("lat"), at.get("lon")), plain(address.get("freeformAddress"), 80)
    name = plain(poi.get("name")) or where
    return Place(name, where, *spot, row.get("type") in ONE_PLACE) if spot and name else None


def _the_address(words: str, rows: list) -> list:
    """An address that was asked for comes before anything TomTom put above it.
    It can put a statue or a park on the same street first, and a place nobody
    named, with another number or none, isn't what was asked for."""
    numbers = set(re.findall(r"\b\d+[a-z]?\b", words.lower()))

    def its_number(row) -> bool:
        return str((row.get("address") or {}).get("streetNumber") or "").lower() in numbers

    def named(row) -> bool:
        poi = row.get("poi") if isinstance(row.get("poi"), dict) else {}
        return bool(plain(poi.get("name"))) and plain(poi.get("name")).lower() in plain(words, PLACE_MOST).lower()
    rows = [r for r in rows if isinstance(r, dict) and isinstance(r.get("address") or {}, dict)]
    theirs = [r for r in rows if its_number(r)]
    others = [r for r in rows if not its_number(r) and (named(r) or not STREET.search(words) or r.get("type") != "POI")]
    return theirs + others


def find(said: str, near: tuple[float, float] | None = None, most: int = 1, key: str = "") -> list[Place]:
    """The places it could be, the likeliest first. `near`: those by there come first."""
    words = place_words(said)
    if not words:
        raise NoAnswer("That isn't a place that can be looked up. A name or an address, please.")
    params = {"limit": max(most, 5), "language": "en-US"}
    if near:
        params |= {"lat": f"{near[0]:.3f}", "lon": f"{near[1]:.3f}"}
    rows = _get("place", f"{SEARCH}{quote(words, safe='')}.json", params, key).get("results")
    return [p for p in map(_place, _the_address(words, rows if isinstance(rows, list) else [])) if p][:most]


def _minutes(seconds) -> int | None:
    fits = isinstance(seconds, (int, float)) and not isinstance(seconds, bool) and 0 <= seconds <= MOST_MINUTES * 60
    return max(1, math.ceil(seconds / 60)) if fits else None


def drive(start: tuple[float, float], to: tuple[float, float], leaving: float | None = None, now: float | None = None,
          key: str = "") -> Drive:
    """The quickest way, leaving then, or now."""
    now = time.time() if now is None else now
    params = {"traffic": "true", "routeType": "fastest", "travelMode": "car", "computeTravelTimeFor": "all",
              "routeRepresentation": "summaryOnly"}
    if leaving and leaving > now + 300:
        params["departAt"] = datetime.fromtimestamp(leaving).astimezone().isoformat(timespec="seconds")
    got = _get("route", f"{ROUTE}{start[0]:.5f},{start[1]:.5f}:{to[0]:.5f},{to[1]:.5f}/json", params, key)
    try:
        said = got["routes"][0]["summary"]
        minutes, clear = _minutes(said["travelTimeInSeconds"]), _minutes(said.get("noTrafficTravelTimeInSeconds"))
    except (KeyError, IndexError, TypeError, AttributeError):
        minutes = clear = None
    if minutes is None:
        raise NoAnswer("TomTom didn't give an answer that makes sense.")
    return Drive(minutes, min(clear or minutes, minutes))


# ---- in words -------------------------------------------------------------------------------------------

def long(minutes: int) -> str:
    if minutes < 60:
        return f"{minutes} minute{'s' * (minutes != 1)}"
    hours, rest = divmod(minutes, 60)
    return f"{hours} hour{'s' * (hours != 1)}" + (f" and {rest} minute{'s' * (rest != 1)}" if rest else "")


def much(d: Drive) -> str:
    """How long it is, and what the traffic adds when that's worth saying."""
    more = d.minutes - d.clear
    return f"about {long(d.minutes)}" + (f", {long(more)} of it from traffic" if more >= 5 else "")


# ---- a drive somebody asks about ---------------------------------------------------------------------

@dataclass(frozen=True)
class Way:
    start: tuple[float, float]
    start_called: str                         # "home", or the place they named
    to: Place


def way(place: str, start: str = "", far_is_right: bool = False) -> Way:
    """From where to where. NoAnswer when it can't be told, or is worth asking about first."""
    at_home = home()
    if at_home is None:
        raise NoAnswer("It doesn't know where home is yet. The owner says that in setup: ./setup.sh open traffic")
    start, called, spot = " ".join(str(start or "").split()), "home", at_home
    going_home = " ".join(str(place or "").split()).lower() in HOME_WORDS
    if start.lower() in HERE_WORDS or going_home and start.lower() in ("", *HOME_WORDS):
        raise NoAnswer("It doesn't know where anybody is. Ask where they're starting from.")
    if start and start.lower() not in HOME_WORDS:
        found = find(start, at_home)
        if not found:
            raise NoAnswer("The place to start from wasn't found. Ask for its street and town.")
        called, spot = found[0].called, found[0].at
    found = [Place("home", "", *at_home, True, True)] if going_home else find(place, at_home)
    if not found:
        raise NoAnswer("No such place was found. Ask for its street and town.")
    to = found[0]
    away = max(miles(at_home, to.at), miles(at_home, spot))
    if away > FAR_MILES and not far_is_right:
        raise NoAnswer(f"The nearest match is {round(away)} miles from home: {to.called}"
                       + (f", starting from {called}" if called != "home" else "")
                       + ". Ask whether that's the one. If it is, ask again with far_is_right.")
    return Way(spot, called, to)


def how_long(line: str | None, given: dict) -> str:
    if lockdown.refused(line, "mcp__traffic__drive_time"):
        return "Traffic isn't on this line."
    if not on():
        return "Traffic is off. The owner switches it on in setup."
    try:
        w = way(given.get("to"), given.get("start"), given.get("far_is_right") is True)
        d = drive(w.start, w.to.at)
    except NoAnswer as e:
        return str(e)
    return f"From {w.start_called} to {w.to.called}, leaving now: {much(d)}. Say which place that is, in case it's the wrong one."


def leave_alert(line: str | None, turn, given: dict) -> str:
    from assistant import drive_watch         # it asks this module for the drive
    if lockdown.refused(line, "mcp__traffic__set_leave_alert"):
        return "Traffic isn't on this line."
    if not str(turn()[0] or "").strip():
        return ("Not done: nothing the person said in this turn asked for it. Tell them, and if they want it, they'll say so.")
    if not on():
        return "Traffic is off. The owner switches it on in setup."
    kind = str(given.get("kind") or "").strip().lower()
    if kind not in (reminders.FAMILY, reminders.PERSONAL):
        return ("Ask whether it's a family reminder, shown on the Mac's screen, or a personal one, just for one person.")
    arrive = reminders.parse_time(given.get("arrive_by"))
    if arrive is None:
        return "I couldn't tell when they have to be there. Say a time like 6:45 PM, or tomorrow at 8 AM."
    try:
        w = way(given.get("to"), given.get("start"), given.get("far_is_right") is True)
        return drive_watch.add(line, given.get("who"), kind, w, arrive, what=str(given.get("what_for") or ""))
    except NoAnswer as e:
        return f"It isn't set. {e}"


def server(line: str | None, turn) -> dict:
    """{"traffic": ...} for one line's conversation, or nothing while it's off."""
    if not on():
        return {}
    from claude_agent_sdk import create_sdk_mcp_server, tool

    def reply(text: str) -> dict:
        return {"content": [{"type": "text", "text": text}]}
    where = {"to": {"type": "string", "description": "The place as they said it, with its town if they gave one"},
             "start": {"type": "string", "description": "Only if they aren't starting from home"},
             "far_is_right": {"type": "boolean", "description": "Only after they've said a far-off place is the right one"}}

    @tool("drive_time", "How long a drive takes right now, with the traffic. From home, unless they say otherwise. It doesn't know "
          "where anybody is.", {"type": "object", "required": ["to"], "properties": where})
    async def time_tool(given):
        return reply(await asyncio.to_thread(how_long, line, given or {}))

    @tool("set_leave_alert", "Set a reminder that tells them when to leave to be somewhere on time. It keeps up with the traffic until then. "
          "Ask first whether it's a family reminder or a personal one, unless they said. It shows with their other "
          "reminders, and is cancelled like one.", {
              "type": "object", "required": ["to", "arrive_by", "who", "kind"], "properties": {
                  **where,
                  "arrive_by": {"type": "string", "description": "When they have to be there, like 6:45 pm or tomorrow 8 am"},
                  "who": {"type": "array", "items": {"type": "string"},
                          "description": "Who it's for: their names as said, or me, or everyone"},
                  "kind": {"type": "string", "enum": [reminders.FAMILY, reminders.PERSONAL]},
                  "what_for": {"type": "string", "description": "What it's for, in a word or two, like the dentist"}}})
    async def alert_tool(given):
        return reply(await asyncio.to_thread(leave_alert, line, turn, given or {}))

    return {"traffic": create_sdk_mcp_server(name="traffic", version="1.0.0", tools=[time_tool, alert_tool])}


def as_kept(place: Place) -> dict | str:
    return "home" if place.home else asdict(place)


def from_kept(got) -> Place | None:
    """A place as it was kept, or None if it's no use any more."""
    if got == "home":
        at = home()
        return Place("home", "", *at, True, True) if at else None
    try:
        spot = _spot(got["lat"], got["lon"])
        return Place(str(got["name"]), str(got["where"]), *spot, got["one"] is True) if spot else None
    except (KeyError, TypeError):
        return None
