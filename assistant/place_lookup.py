# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Where a town is, for the weather: from its name or its postal code.

Setup asks which town, and this looks it up with Open-Meteo's place search
(free, no key), the service that also stands in for the forecast. The town or
the postal code is all it's sent: setup refuses a street address, and a state
or country typed after a comma is only used here, to put the right one first.
What comes back is data: a name, a region, a country and two numbers, cleaned
to plain letters.

The two numbers are the middle of the town, rounded like every other place the
weather services are told (weather_here.py).
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

import httpx

from assistant import weather_here

URL = "https://geocoding-api.open-meteo.com/v1/search"
MOST = 8
# The short names of states and provinces, but for the ones of two words: those are their first letters.
_SHORT = {"US": """al alabama|ak alaska|az arizona|ar arkansas|ca california|co colorado|ct connecticut|de delaware
|dc district of columbia|fl florida|ga georgia|hi hawaii|id idaho|il illinois|in indiana|ia iowa|ks kansas|ky kentucky
|la louisiana|me maine|md maryland|ma massachusetts|mi michigan|mn minnesota|ms mississippi|mo missouri|mt montana|ne nebraska
|nv nevada|oh ohio|ok oklahoma|or oregon|pa pennsylvania|tn tennessee|tx texas|ut utah|vt vermont|va virginia|wa washington
|wi wisconsin|wy wyoming""",
          "CA": """ab alberta|mb manitoba|nl newfoundland and labrador|nt northwest territories|nu nunavut|on ontario
|pe prince edward island|qc quebec|sk saskatchewan|yt yukon"""}
SHORT = {code: dict(row.strip().split(" ", 1) for row in rows.split("|")) for code, rows in _SHORT.items()}
# Letters that aren't a plain one with a mark on it, so taking marks off would lose them.
_LETTERS = str.maketrans({"\u0142": "l", "\u0141": "L", "\u00f8": "o", "\u00d8": "O", "\u0131": "i", "\u00df": "ss",
                          "\u00e6": "ae", "\u00c6": "Ae", "\u0153": "oe", "\u0152": "Oe", "\u0111": "d", "\u0110": "D",
                          "\u00f0": "d", "\u00d0": "D", "\u00fe": "th", "\u00de": "Th"})
_COUNTRIES = {"uk": "united kingdom", "england": "united kingdom", "scotland": "united kingdom", "wales": "united kingdom",
              "usa": "united states", "us": "united states", "holland": "netherlands"}


class NoAnswer(Exception):
    """The place search couldn't be reached, or didn't make sense."""


@dataclass(frozen=True)
class Place:
    name: str
    region: str                               # the state, or whatever that country has
    county: str
    country: str
    code: str                                 # the country's two letters
    lat: float
    lon: float

    @property
    def called(self) -> str:
        return ", ".join(x for x in (self.name, self.region or self.country) if x)

    @property
    def more(self) -> str:
        """What tells two of the same name apart."""
        return ", ".join(x for x in (self.county if self.county != self.name else "", self.country) if x)


def _plain(s) -> str:
    """Without its accents, so a town keeps its letters where only plain ones are kept."""
    return weather_here.words(unicodedata.normalize("NFKD", str(s or "").translate(_LETTERS)), 40)


def _same(s: str) -> str:
    """For comparing: plain, small letters and single spaces, whatever was between the words."""
    return " ".join(re.sub(r"[^a-z0-9]+", " ", _plain(s).lower().replace(".", "")).split())


def a_street(typed: str) -> bool:
    """Whether it looks like more than a town or a postal code: a number beside
    a word, or in front of anything with a letter in it ("5 E 4th"). "75001
    Paris" does too: either half does by itself."""
    town = typed.partition(",")[0].strip()
    if re.fullmatch(r"\d{4} ?[A-Za-z]{2}", town):       # a Dutch postal code
        return False
    return bool(re.search(r"^\d+\w?\s.*[^\W\d]|\d\w?\s+[^\W\d]{3,}|[^\W\d]{3,}\.?\s+#?\d", town))


def _ask(name: str) -> list[dict]:
    try:
        r = httpx.get(URL, params={"name": name, "count": 100, "language": "en", "format": "json"}, timeout=weather_here.WAIT_S,
                      follow_redirects=False, headers={"User-Agent": weather_here.user_agent(contact=False)})
        r.raise_for_status()
        got = r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise NoAnswer(type(e).__name__) from None
    rows = got.get("results", []) if isinstance(got, dict) else None
    if not isinstance(rows, list):
        raise NoAnswer("not a list of places")
    return [r for r in rows if isinstance(r, dict)]


def _place(row: dict) -> Place | None:
    lat, lon = row.get("latitude"), row.get("longitude")
    if any(isinstance(x, bool) or not isinstance(x, (int, float)) for x in (lat, lon)) or not (abs(lat) <= 90 and abs(lon) <= 180):
        return None
    name, region, county, country = (_plain(row.get(k)) for k in ("name", "admin1", "admin2", "country"))
    code = str(row.get("country_code") or "").upper()
    return Place(name, region, county, country, code if re.fullmatch(r"[A-Z]{2}", code) else "", round(float(lat), 2),
                 round(float(lon), 2)) if name else None


def _in(p: Place, where: str) -> bool:
    """Whether that's its state or country, however it's written."""
    where, region, county, country = map(_same, (where, p.region, p.county, p.country))
    if p.code in SHORT and where and (region == SHORT[p.code].get(where) or where == "".join(w[0] for w in region.split())
                                      and len(where) == 2):
        return True
    return where == p.code.lower() or country == _COUNTRIES.get(where) or len(where) > 2 \
        and any(x.startswith(where) for x in (region, county, country))


def _towns(name: str, where: str) -> tuple[list[Place], str]:
    """The places of that name, those in the state or country first asked for
    if there are any, and what of `where` none of them is in."""
    rows = _ask(name)
    towns = [r for r in rows if str(r.get("feature_code") or "").startswith("PPL")]      # not its airport or its park
    found, missed = list(dict.fromkeys(p for p in map(_place, towns or rows) if p)), ""
    for part in (x.strip() for x in where.split(",") if x.strip()):
        there = [p for p in found if _in(p, part)]
        missed = missed or ("" if there else part)
        found = there or found
    return found, missed if found else ""


def find(typed: str) -> tuple[list[Place], str]:
    """The places it could be, the likeliest first, and the state or country
    they typed that none of them is in, or "". Raises NoAnswer."""
    name, _, where = (x.strip() for x in typed.partition(","))
    if re.fullmatch(r"\d{5}-\d{4}", name):    # the last four say which street
        name = name[:5]
    found, missed = _towns(name, where)
    words = name.split()
    for n in range(1, min(4, len(words))) if not found and not where else ():      # "Springfield Illinois", with no comma
        there, not_there = _towns(" ".join(words[:-n]), " ".join(words[-n:]))
        if there and not not_there:
            found = there
            break
    return found[:MOST], missed
