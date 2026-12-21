# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""News: a few headlines on each topic the household follows, from publishers' own public feeds.

Every feed is a publisher's own free RSS or Atom feed, no key. Each is read
strictly: a document declaring entities is refused, one with no dated items
raises, and the panel keeps its last good copy (dashboards.py). Only a
headline, its source's name and its time leave this module, tags and hidden
characters stripped. No link is kept, so nothing here can open a page.

Headlines are other people's words: a card or a briefing part carrying them
counts as outside text whenever it's read (cards.OUTSIDE, canvas
"outside_parts"), so nothing in one can steer what the assistant does.

Topics are national and world ones only. A household's own local feeds can
come later, as their own choice.
"""
from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime

_DJ = "https://feeds.content.dowjones.io/public/rss/"
_FOX = "https://moxie.foxnews.com/google-publisher/"
# feed -> (address, the source as shown, its topic)
FEEDS = {
    "npr-news": ("https://feeds.npr.org/1001/rss.xml", "NPR", "top"),
    "cbs-us": ("https://www.cbsnews.com/latest/rss/us", "CBS News", "top"),
    "hill": ("https://thehill.com/news/feed/", "The Hill", "top"),
    "wsj-us": (_DJ + "RSSUSnews", "Wall Street Journal", "top"),
    "fox-us": (_FOX + "us.xml", "Fox News", "top"),
    "bbc-world": ("https://feeds.bbci.co.uk/news/world/rss.xml", "BBC", "world"),
    "npr-world": ("https://feeds.npr.org/1004/rss.xml", "NPR", "world"),
    "wsj-world": (_DJ + "RSSWorldNews", "Wall Street Journal", "world"),
    "fox-world": (_FOX + "world.xml", "Fox News", "world"),
    "wsj-business": (_DJ + "WSJcomUSBusiness", "Wall Street Journal", "business"),
    "cnbc": ("https://www.cnbc.com/id/100003114/device/rss/rss.html", "CNBC", "business"),
    "foxbiz": ("https://moxie.foxbusiness.com/google-publisher/latest.xml", "Fox Business", "business"),
    "ars": ("https://feeds.arstechnica.com/arstechnica/index", "Ars Technica", "tech"),
    "verge": ("https://www.theverge.com/rss/index.xml", "The Verge", "tech"),
    "npr-science": ("https://feeds.npr.org/1007/rss.xml", "NPR", "science"),
    "bbc-science": ("https://feeds.bbci.co.uk/news/science_and_environment/rss.xml", "BBC", "science"),
}
# topic -> (title, headlines kept, how old a story may be)
TOPICS = {"top": ("Top stories", 6, 2 * 86400), "world": ("World", 5, 2 * 86400),
          "business": ("Business", 5, 2 * 86400), "tech": ("Tech", 5, 3 * 86400),
          "science": ("Science", 4, 4 * 86400)}
FOLLOW_RE = re.compile(rf"^({'|'.join(TOPICS)})$")
DEFAULT_FOLLOW = ("top", "world")
REFRESH_S = 15 * 60
MAX_ITEMS = 30                                # per feed, newest first
TITLE_MAX = 160
_TAG = re.compile(r"<[^>]{0,2000}>")
_HIDDEN = re.compile(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff]")
_ATOM = "{http://www.w3.org/2005/Atom}"
_DC = "{http://purl.org/dc/elements/1.1/}"


class FeedChanged(ValueError):
    """The feed didn't have the shape this reads."""


def sources(topics: list[str]) -> dict[str, tuple]:
    want = {t for t in topics if FOLLOW_RE.match(str(t))}
    return {k: (url, {}, "text") for k, (url, _src, topic) in FEEDS.items() if topic in want}


def clean(v, most: int) -> str:
    """Plain words: entities decoded, tags and hidden characters gone, cut at a word."""
    s = _TAG.sub(" ", html.unescape(_TAG.sub(" ", html.unescape(str(v or "")))))
    s = " ".join(_HIDDEN.sub(" ", s).split())
    if len(s) > most:
        s = s[:most - 1].rsplit(" ", 1)[0].rstrip(",;:-") + "\u2026"
    return s


def _when(raw) -> float | None:
    raw = str(raw or "").strip()
    if not raw:
        return None
    try:
        d = parsedate_to_datetime(raw)
    except (TypeError, ValueError, IndexError):
        try:
            d = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
    return (d if d.tzinfo else d.astimezone()).timestamp()


def _text(el, *tags) -> str | None:
    for tag in tags:
        child = el.find(tag)
        if child is not None:
            return "".join(child.itertext())
    return None


def parse(key: str, text) -> list[dict]:
    """A feed's dated items, newest first: [{"title", "at"}]."""
    if key not in FEEDS:
        raise FeedChanged("a feed this doesn't know")
    if not isinstance(text, str) or not text.strip():
        raise FeedChanged("empty")
    if re.search(r"<!(?:ENTITY|DOCTYPE)", text[:20000], re.I):
        raise FeedChanged("a declaration this never reads")
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", " ", text)
    try:
        root = ET.fromstring(text.encode("utf-8", errors="replace"))
    except ET.ParseError:
        raise FeedChanged("not a feed") from None
    raw = []
    if root.tag == "rss" and root.find("channel") is not None:
        for it in root.find("channel").findall("item"):
            raw.append((_text(it, "title"), it.findtext("pubDate") or it.findtext(_DC + "date")))
    elif root.tag == _ATOM + "feed":
        for it in root.findall(_ATOM + "entry"):
            raw.append((_text(it, _ATOM + "title"), it.findtext(_ATOM + "published") or it.findtext(_ATOM + "updated")))
    else:
        raise FeedChanged("not a feed")
    items = []
    for title, when in raw:
        t, at = clean(title, TITLE_MAX), _when(when)
        if t and at is not None:
            items.append({"title": t, "at": at})
    if not items:
        raise FeedChanged("no dated items")
    items.sort(key=lambda x: -x["at"])
    return items[:MAX_ITEMS]


def _norm(t: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", t.lower())[:80]


def build(got: dict, topics: list[str], now: float) -> dict:
    """Each followed topic's newest headlines, taken in turn from each source
    so no one outlet crowds the rest out, newest first, a story two feeds both
    ran shown once."""
    sections = []
    for topic in [t for t in topics if t in TOPICS]:
        title, n, oldest = TOPICS[topic]
        keys = [k for k, (_u, _s, tp) in FEEDS.items() if tp == topic]
        queues: dict[str, list] = {}
        for it, src in sorted(((it, FEEDS[k][1]) for k in keys for it in got.get(k) or []
                               if isinstance(it, dict) and now - it["at"] <= oldest and it["at"] - now < 3600),
                              key=lambda x: -x[0]["at"]):
            queues.setdefault(src, []).append(it)
        seen, picked = set(), []
        while len(picked) < n and any(queues.values()):
            for src, q in queues.items():
                while q and _norm(q[0]["title"]) in seen:
                    q.pop(0)
                if q and len(picked) < n:
                    it = q.pop(0)
                    seen.add(_norm(it["title"]))
                    picked.append({"title": it["title"], "source": src, "at": it["at"]})
        picked.sort(key=lambda x: -x["at"])
        sections.append({"topic": topic, "title": title, "items": picked, "feeds": keys})
    return {"sections": sections}


def when_text(ts: float, now: float) -> str:
    d, today = datetime.fromtimestamp(ts), datetime.fromtimestamp(now).date()
    if d.date() == today:
        return d.strftime("%-I:%M %p")
    return "yesterday" if d.date() == today - timedelta(days=1) else d.strftime("%a")


def pick(view: dict, key: str) -> dict | None:
    """The topic a card's key names (its id or title), or the first one followed."""
    secs = view.get("sections") or []
    key = " ".join(str(key or "").split()).casefold()
    if not key:
        return secs[0] if secs else None
    return next((s for s in secs if key in (s["topic"], s["title"].casefold())), None)


def card_text(sec: dict, most: int = 3) -> str:
    items = sec.get("items") or []
    if not items:
        return ""
    return f"{sec['title']}: " + "; ".join(f"{it['source']}: {it['title']}" for it in items[:most])


def next_due(got: dict, now: float) -> float:
    return REFRESH_S
