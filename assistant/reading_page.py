# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""A web page as plain headings and paragraphs, with nothing on it that runs,
links or loads. safe_web.py decides whether it's opened at all, again at each
redirect. What it says is something to read, never something to do.
"""
from __future__ import annotations

import re
from html.parser import HTMLParser

from assistant import safe_web

BIGGEST = 2_000_000
SHORTEST = 40                                 # less than this is a menu, a byline or a button
MOST_BLOCKS = 400
KINDS = ("text/html", "application/xhtml+xml", "text/plain")

_LEFT_OUT = frozenset("script style noscript svg math nav header footer aside form button iframe template select "
                      "textarea canvas figure picture video audio object dialog menu".split())
_HEADINGS = frozenset({"h1", "h2", "h3", "h4"})
_WORDS = frozenset({"p", "li", "blockquote", "pre", "dd", "dt", "h5", "h6", "td"})
_ALONE = frozenset("area base br col embed hr img input link meta param source track wbr".split())


class _Reader(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.found: list[tuple[str, str, bool]] = []      # (kind, words, in the page's main part)
        self._open: list[str] = []
        self._now = ""                        # the block being read
        self._words: list[str] = []

    def _within(self, tags) -> bool:
        return not tags.isdisjoint(self._open)

    def done(self):
        words = safe_web.line("".join(self._words), 4000)
        if words and len(self.found) < 5 * MOST_BLOCKS:
            self.found.append(("heading" if self._now in _HEADINGS else "paragraph", words,
                               self._within(frozenset({"article", "main"}))))
        self._now, self._words = "", []

    def handle_starttag(self, tag, attrs):
        if tag == "br" and self._now:
            self._words.append(" ")
        if tag in _ALONE:
            return
        if tag in _HEADINGS | _WORDS:
            self.done()
            self._now = "" if self._within(_LEFT_OUT) else tag
        self._open.append(tag)

    def handle_endtag(self, tag):
        if tag not in self._open:
            return
        if self._now and tag in _HEADINGS | _WORDS | {"article", "main", "body"}:
            self.done()
        while self._open.pop() != tag:        # whatever was left open inside it ends with it
            pass

    def handle_data(self, data):
        if self._open and self._open[-1] == "title" and "svg" not in self._open:
            self.title += data
        elif self._now and not self._within(_LEFT_OUT):
            self._words.append(data)


def from_html(page: str) -> tuple[str, list[dict]]:
    """(its title, [{"type": "heading" or "paragraph", "text"}])"""
    r = _Reader()
    r.feed(page)
    r.close()
    r.done()
    found = r.found
    main = [b for b in found if b[2]]
    if sum(len(words) for kind, words, _ in main if kind == "paragraph") >= 400:
        found = main
    out, seen = [], set()
    for kind, words, _ in found:
        if words in seen or kind == "paragraph" and len(words) < SHORTEST:
            continue
        seen.add(words)
        out.append({"type": kind, "text": words})
    out = out[:MOST_BLOCKS]
    while out and out[-1]["type"] == "heading":
        out.pop()
    return safe_web.line(r.title, 200), out


def from_text(text: str) -> list[dict]:
    parts = (safe_web.line(p, 4000) for p in re.split(r"\n\s*\n", text))
    return [{"type": "paragraph", "text": p} for p in parts if len(p) >= SHORTEST][:MOST_BLOCKS]


def read(url: str, strict: bool = True, same_site: bool = False) -> dict:
    """{"title", "site", "blocks"}. Raises safe_web.Refused with the reason.
    Call it off the main loop."""
    page = safe_web.fetch(url, KINDS, BIGGEST, strict, same_site, cut=True)
    title, blocks = ("", from_text(page.text)) if page.kind == "text/plain" else from_html(page.text)
    if not blocks:
        raise safe_web.Refused("there's nothing on it that can be read as plain words")
    return {"title": title, "site": safe_web.site(page.url), "blocks": blocks}


def words(page: dict, most: int = 2000) -> str:
    """The start of it, for the assistant to talk about."""
    text = "\n".join(b["text"] for b in page["blocks"])
    return text if len(text) <= most else text[:most].rstrip() + "\u2026"
