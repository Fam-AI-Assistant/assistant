# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The way out to the web. Every address the assistant opens by itself comes
through here first, and anything in doubt stays closed.

  an ordinary address   https, a real site name, nothing odd built into it
  not the house         never this Mac, the home network or a private one
  not closed            the owner's own list of closed sites, and adult sites
                        where it's filtered for a child (household.filtered)
  checked right then    Google Safe Browsing said it's clean; no answer is a no

A redirect starts again at the top. The page is then fetched from the very
address that was checked, so a site can't answer one way for the check and
another for the visit.
"""
from __future__ import annotations

import html
import ipaddress
import json
import re
import socket
import ssl
import threading
import time
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

from assistant import credentials, json_state, private_logs

SAFE_BROWSING = "https://safebrowsing.googleapis.com/v4/threatMatches:find"
THREATS = ("MALWARE", "SOCIAL_ENGINEERING", "UNWANTED_SOFTWARE", "POTENTIALLY_HARMFUL_APPLICATION")
AGENT = "Mozilla/5.0 (Macintosh) home-assistant-for-your-mac"
CLEAN_FOR_S = 1800                            # how long one clean answer is good for, for that exact address
LONGEST = 4096
HOPS = 5
WAIT_S = 8
PAGE_S = 25                                   # a whole page, redirects and all

NOT_A_PAGE = "it isn't an ordinary web address"
NOT_PUBLIC = "it isn't on the public internet"
CLOSED = "the owner has closed that site"
ADULT = "it's an adult site"
FLAGGED = "Google Safe Browsing warns about that site"
UNCHECKED = "the safety check couldn't run"
NO_KEY = "the safety check isn't set up (it needs the owner's free Google Safe Browsing key)"

# Names that only mean something inside a house or a company.
_PRIVATE = ("local", "localhost", "internal", "intranet", "lan", "home", "corp", "private", "arpa",
            "ts.net", "test", "invalid", "example", "onion")
_LABEL = re.compile(r"[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?")
_TOP = re.compile(r"[a-z]{2,63}|xn--[a-z0-9-]{1,59}")

# Where it's filtered (household.filtered). A short list on top of the search's own strict filter.
_ADULT_IN_NAME = re.compile(
    r"porn|xxx|xvideo|xnxx|xhamster|redtube|spankbang|brazzers|hentai|rule34|nsfw|onlyfans|fansly|chaturbate|"
    r"stripchat|livejasmin|bongacams|camsoda|literotica|erotic|fetish|adultfriendfinder|motherless|tnaflix")
_ADULT_LABEL = frozenset({"sex", "sexy", "nude", "nudes", "naked", "milf", "camgirls", "escorts"})
_ADULT_TOP = frozenset({"xxx", "porn", "sex", "adult", "sexy", "cam"})

_lock = threading.Lock()
_clean: dict[str, float] = {}


class Refused(Exception):
    """Why a page wasn't opened. `unsafe` means a check said no, so it isn't
    to be opened some other way either; without it the site just didn't work."""

    def __init__(self, why: str, unsafe: bool = False):
        super().__init__(why)
        self.unsafe = unsafe


@dataclass(frozen=True)
class Page:
    url: str                                  # where it ended up
    kind: str                                 # text/html and the like
    body: bytes
    charset: str = "utf-8"

    @property
    def text(self) -> str:
        try:
            return self.body.decode(self.charset, errors="replace")
        except LookupError:
            return self.body.decode("utf-8", errors="replace")


# ---- the address itself ------------------------------------------------------------------

def under(host: str, sites) -> bool:
    """The host is one of these sites, or part of one."""
    return any(host == s or host.endswith("." + s) for s in sites)


def site(url: str) -> str:
    """The site's name, for saying and for logs: no "www.", never the whole address."""
    try:
        host = (urlsplit(str(url)).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""
    return host.removeprefix("www.")


def tidy(url: str) -> tuple[str, str]:
    """(the address to use, its host). Raises Refused. Nothing is looked up."""
    url = str(url or "").strip()
    if not url or len(url) > LONGEST or re.search(r"[\s\\\x00-\x1f\x7f]", url):
        raise Refused(NOT_A_PAGE, True)
    try:
        p = urlsplit(url)
        port, host = p.port, (p.hostname or "").lower().rstrip(".")
        host = host if host.isascii() else host.encode("idna").decode("ascii")
    except (ValueError, UnicodeError):
        raise Refused(NOT_A_PAGE, True) from None
    if p.scheme not in ("http", "https") or "@" in p.netloc or port not in (None, 80 if p.scheme == "http" else 443):
        raise Refused(NOT_A_PAGE, True)
    labels = host.split(".")
    if len(labels) < 2 or ":" in host or under(host, _PRIVATE):
        raise Refused(NOT_PUBLIC, True)
    if not _TOP.fullmatch(labels[-1]) or not all(_LABEL.fullmatch(x) for x in labels):
        raise Refused(NOT_PUBLIC if re.fullmatch(r"(?:0x)?[0-9a-f]+", labels[-1]) else NOT_A_PAGE, True)
    return urlunsplit(("https", host, p.path or "/", p.query, "")), host


def is_adult(host: str) -> bool:
    labels = re.split(r"[.-]", host.lower())
    return labels[-1] in _ADULT_TOP or bool(_ADULT_IN_NAME.search(host.lower())) or not _ADULT_LABEL.isdisjoint(labels)


def _closed_file():
    return private_logs.HOME / "web" / "closed-sites.json"


def closed_sites() -> list[str]:
    """The sites the owner has closed, for everybody. A list that can't be read
    raises: it might have held the very site being asked about."""
    f = _closed_file()
    if not f.exists():
        return []
    got = json.loads(f.read_text(encoding="utf-8"))
    if not isinstance(got, list) or not all(isinstance(s, str) for s in got):
        raise ValueError("the list of closed sites is damaged")
    return got


def close_site(name: str, closed: bool = True) -> list[str]:
    """Closes a site, or opens it again. ValueError if it isn't a site's name."""
    name = str(name or "").strip()
    try:
        host = tidy(name if "://" in name else "https://" + name)[1].removeprefix("www.")
    except Refused as e:
        raise ValueError(str(e)) from None
    with _lock:
        json_state.write(_closed_file(), sorted(set(closed_sites()) - {host} | ({host} if closed else set())))
        return closed_sites()


# ---- looking things up ----------------------------------------------------------------------

def _public(text: str) -> bool:
    ip = ipaddress.ip_address(text.split("%")[0])
    if ip.version == 6:                       # an ordinary address can be wrapped in one of these
        inside = ip.ipv4_mapped or ip.sixtofour or (ip.teredo or (None, None))[1]
        if inside is None and int(ip) >> 32 == 0x64_FF9B << 64:
            inside = ipaddress.ip_address(int(ip) & 0xFFFFFFFF)
        if inside is not None:
            ip = inside
    return ip.is_global and not ip.is_multicast


def addresses(host: str) -> list[str]:
    """Where the site is. Empty if any of it is private, or it can't be found."""
    try:
        found = list(dict.fromkeys(str(a[4][0]) for a in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)))
        return sorted(found, key=lambda a: ":" in a) if all(_public(a) for a in found) else []
    except (OSError, ValueError, UnicodeError):
        return []


def flagged(urls: list[str]) -> set[str]:
    """Which of these Google Safe Browsing warns about. Raises Refused if it
    can't say, so nobody takes silence for clean."""
    now = time.monotonic()
    with _lock:
        ask = [u for u in dict.fromkeys(urls) if now - _clean.get(u, -CLEAN_FOR_S) >= CLEAN_FOR_S]
    if not ask:
        return set()
    try:
        key = credentials.get("safe-browsing")
    except OSError:
        key = ""
    if not key:
        raise Refused(NO_KEY, True)
    bad = set()
    try:
        for i in range(0, len(ask), 500):
            r = httpx.post(SAFE_BROWSING, headers={"X-Goog-Api-Key": key}, timeout=5, trust_env=False, json={
                "client": {"clientId": "assistant-for-your-mac", "clientVersion": "1"},
                "threatInfo": {"threatTypes": THREATS, "platformTypes": ["ANY_PLATFORM"],
                               "threatEntryTypes": ["URL"], "threatEntries": [{"url": u} for u in ask[i:i + 500]]}})
            if r.status_code != 200:
                raise ValueError
            matches = r.json().get("matches", [])
            named = {m["threat"]["url"] for m in matches}
            if not named <= set(ask):         # it warned about something we can't match up
                raise ValueError
            bad |= named
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        raise Refused(UNCHECKED, True) from None
    with _lock:
        _clean.update({u: now for u in ask if u not in bad})
        for u in sorted(_clean, key=_clean.get)[:-5000]:
            del _clean[u]
    return bad


def _gate(url: str, strict: bool) -> tuple[str, str, list[str]]:
    url, host = tidy(url)
    try:
        if under(host, closed_sites()):
            raise Refused(CLOSED, True)
    except (OSError, ValueError):
        raise Refused(UNCHECKED, True) from None
    if strict and is_adult(host):
        raise Refused(ADULT, True)
    where = addresses(host)
    if not where:
        raise Refused(NOT_PUBLIC + ", or it can't be found", True)
    if flagged([url]):
        raise Refused(FLAGGED, True)
    return url, host, where


def problem(url: str, strict: bool = True) -> str:
    """Why this address stays closed, or "". `strict` closes adult sites
    too (household.filtered). Looks things up, so call it off the main loop."""
    try:
        _gate(url, strict)
        return ""
    except Refused as e:
        return str(e)


# ---- fetching -------------------------------------------------------------------------------

def _send(client: httpx.Client, url: str, host: str, at: str, accept: str) -> httpx.Response:
    """Asks the checked address for the page, under the site's own name and certificate."""
    p = urlsplit(url)
    there = urlunsplit(("https", f"[{at}]" if ":" in at else at, p.path, p.query, ""))
    return client.send(client.build_request("GET", there, extensions={"sni_hostname": host}, headers={
        "Host": host, "User-Agent": AGENT, "Accept": accept}), stream=True)


def fetch(url: str, kinds: tuple[str, ...], limit: int, strict: bool = True, same_site: bool = False,
          cut: bool = False) -> Page:
    """The page, or Refused. `kinds` are the content types wanted ("image/" for
    any picture). Past `limit` bytes it's refused, or cut short with `cut`.
    `same_site` refuses to be sent to a different site."""
    end, home = time.monotonic() + PAGE_S, site(url)
    with httpx.Client(timeout=WAIT_S, trust_env=False, follow_redirects=False) as client:
        for _ in range(HOPS):
            url, host, where = _gate(url, strict)
            if same_site and site(url) != home:
                raise Refused("it tried to send us to another site", True)
            r = None
            for at in where[:2]:
                try:
                    r = _send(client, url, host, at, ",".join(k + "*" if k.endswith("/") else k for k in kinds))
                    break
                except (httpx.HTTPError, ssl.SSLError, OSError, ValueError):
                    continue
            if r is None:
                raise Refused("the site didn't answer")
            try:
                if r.status_code in (301, 302, 303, 307, 308):
                    url = urljoin(url, r.headers.get("location", ""))
                    continue
                if r.status_code != 200:
                    raise Refused(f"the site said {r.status_code}")
                kind = r.headers.get("content-type", "").split(";")[0].strip().lower()
                if not any(kind == k or k.endswith("/") and kind.startswith(k) for k in kinds):
                    raise Refused("it isn't the kind of page that can be read here")
                body = bytearray()
                for piece in r.iter_bytes():
                    body += piece
                    if time.monotonic() > end:
                        raise Refused("the site was too slow")
                    if len(body) > limit:
                        if not cut:
                            raise Refused("it's too big")
                        break
                return Page(url, kind, bytes(body[:limit]), r.charset_encoding or "utf-8")
            except (httpx.HTTPError, ssl.SSLError, OSError, ValueError):
                raise Refused("the site stopped answering") from None
            finally:
                r.close()
    raise Refused("it kept sending us somewhere else")


# ---- text off a page --------------------------------------------------------------------------

def plain(text, longest: int) -> str:
    """One line of plain words from something with a website's marks still in it."""
    return line(html.unescape(re.sub(r"</?[a-zA-Z!][^<>]{0,500}>", "", str(text or "")[:20_000])), longest)


def line(text, longest: int) -> str:
    """One line of it, cut to fit. "<" and "&" in it are only that."""
    text = str(text or "")[:20_000]
    text = " ".join("".join(c if c.isprintable() else " " for c in text).split())
    return text if len(text) <= longest else text[:longest - 1].rstrip() + "\u2026"
