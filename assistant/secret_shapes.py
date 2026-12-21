# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Spots passwords, keys and tokens in ordinary text, by their shape.

Used before anything is written to a note, put in a log, or read back from a
log or the clipboard. Standard library only, so a hook can run it on its own.

  found(text)         what kind of secret it looks like, or None
  in_a_note(text)     the same, but it lets a note say where one is kept
  surely(text)        only the kinds nothing else looks like, for commands and code
  looks_secret(text)  found, plus a single word shaped like a password
  redact(text)        the text with each one blanked out
  said(text)          redact, and a message that's only a password blanked whole:
                      for what someone said, wherever it's kept or passed on
  scrub(value)        redact on every string inside a record (its keys are left)
  cut(text, most)     redact, cut to `most`, and redact what the cut left

Every log line goes through it, so no pattern may search from each place to
the end of the text: that's what the limits like {0,500} are for.
"""
from __future__ import annotations

import re

BLANK = "[redacted]"

_LINK = "a web address that signs someone in"
_VALUE = "a password, key or token"
_PASS = r"pass(?:word|wd|code|phrase)|pwd"
_IS = r"[\"']?[ \t]*[:=][ \t]*"
_QUOTED = r"\"(?P<v>[^\"\n]{4,})\"|'(?P<w>[^'\n]{4,})'"
# A group called v, w or x is the secret itself; without one, it's the whole match.
SHAPES = [(kind, re.compile(rx)) for kind, rx in (
    ("a private key", r"-----BEGIN [A-Z ]{0,40}PRIVATE KEY-----(?:[^-]*(?:-----END [A-Z ]{0,40}PRIVATE KEY-----)?)"),
    ("an Anthropic key", r"\bsk-ant-[\w-]{20,}"),
    ("an API key", r"\bsk-[\w-]{20,}|\bxox[a-z]-[\w-]{10,}|\b[sr]k_(?:live|test)_\w{16,}"),
    ("a GitHub token", r"\bgh[a-z]_[A-Za-z0-9]{20,}|\bgithub_pat_\w{30,}"),
    ("an AWS key", r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    ("a Google key", r"\bAIza[\w-]{35}|\bya29\.[\w-]{20,}|(?<![A-Za-z0-9])1//[\w-]{30,}|\bGOCSPX-[\w-]{20,}"),
    ("a Brave Search key", r"\bBSA[\w-]{25,}"),
    ("a sign-in token", r"(?<![\w-])eyJ[\w-]{15,}\.eyJ[\w-]{15,}\.[\w-]{10,}"),
    ("a sign-in token", r"(?i)\bbearer\s{1,20}(?P<v>[\w.~+/=-]{8,})"),
    ("a sign-in token", rf"(?i)\bauthorization{_IS}[\"']?\w{{1,20}} (?P<v>[^\s\"',]{{6,}})"),
    (_LINK, r"(?i)\bhttps?://[^\s/:@\"']{0,100}:(?P<v>[^\s/\"']{1,300})@"),
    (_LINK, r"(?i)\bhttps?://[^\s\"'<>]{0,500}?[?&#](?:[a-z_]{0,20}token|code|key|api_?key|sig|signature|auth|"
            r"password|otp|reset|session(?:id)?|ticket)=(?P<v>[^\s&#\"'<>]{6,})"),
    (_LINK, r"(?i)\bhttps?://[^\s\"'<>]{0,500}?/(?:reset|reset-password|password-reset|verify|magic|login|signin|"
            r"invite|activate|confirm)[/-](?P<v>[\w-]{16,})"),
    # A password can hold spaces and any mark, so without quotes it runs to the end of the line.
    (_VALUE, rf"(?i)(?:{_PASS}){_IS}(?:{_QUOTED}|(?P<x>[^\s\"'][^\n]{{3,}}))"),
    (_VALUE, rf"(?i)(?:secret|token|api[_-]?key|access[_-]?key|(?<![a-z])key){_IS}"
             rf"(?:{_QUOTED}|(?P<x>[^\s\"',;&]{{6,}}))"),
    (_VALUE, rf"(?i)\b(?:{_PASS}|secret)\s{{1,9}}is:?\s{{1,9}}[\"']?"
             r"(?P<v>(?=[^\s\"',;&]{0,200}[\d!@#$%^&*])[^\s\"',;&]{4,})"),
    (_VALUE, rf"(?i)\bpin(?:[ \t]+(?:code|number))?(?:{_IS}|[ \t]+is:?[ \t]+)[\"']?(?P<v>\d{{4,12}})(?!\d)"),
)]
# A long run with capitals, small letters and digits, that isn't a path.
_RUN = re.compile(r"(?<![\w+/=.@-])[\w+/=-]{32,}(?![\w+/=@-])")
_UPPER, _LOWER, _DIGIT, _OTHER = (re.compile(r) for r in (r"[A-Z]", r"[a-z]", r"\d", r"[^A-Za-z0-9]"))


def _random(run: str) -> bool:
    return (not run.startswith("/") and run.count("/") <= 2
            and all(r.search(run) for r in (_UPPER, _LOWER, _DIGIT)))


def found(text: str) -> str | None:
    text = str(text or "")
    for kind, rx in SHAPES:
        if rx.search(text):
            return kind
    return "a long random key" if any(_random(m.group()) for m in _RUN.finditer(text)) else None


def surely(text: str) -> str | None:
    """Found, leaving out the ones code is full of: "token=" and web addresses."""
    return next((kind for kind, rx in SHAPES if kind not in (_VALUE, _LINK) and rx.search(str(text or ""))), None)


_WHERE = re.compile(r"\b(?:in|on|under|inside|with|from|see|ask|kept|saved|stored|manager|keychain|remember)\b", re.I)


def in_a_note(text: str) -> str | None:
    """Found, but "password: it's in the password manager" is how a note should
    say it, so after a word like "password" the rest has to look like one."""
    text = str(text or "")
    for kind, rx in SHAPES:
        for m in rx.finditer(text):
            if kind != _VALUE:
                return kind
            value = next(m.group(g) for g in ("v", "w", "x") if g in rx.groupindex and m.group(g))
            first = value.split()[0].strip(".,;:()'\u2019\"")
            if _DIGIT.search(first) or re.search(r"[^\w'\u2019-]", first) or not _WHERE.search(value) and (
                    re.match(rf"(?i)(?:{_PASS})", m.group())):
                return kind
    return "a long random key" if any(_random(m.group()) for m in _RUN.finditer(text)) else None


def looks_secret(text: str) -> str | None:
    """A copied password is often one word with nothing around it. One made of
    ordinary words still gets past."""
    kind = found(text)
    if kind:
        return kind
    word = str(text or "").strip()
    if (not 8 <= len(word) <= 128 or re.search(r"\s", word) or "://" in word
            or word.startswith(("/", "~", "./")) or re.fullmatch(r"[^@]+@[^@]+\.[A-Za-z]{2,}", word)):
        return None
    kinds = sum(bool(r.search(word)) for r in (_UPPER, _LOWER, _DIGIT, _OTHER))
    return "what looks like a password" if kinds >= 3 else None


_ENDS = "\"'()[]{}.,!?;:\u2018\u2019\u201c\u201d\u2026"
_STRONG = re.compile(r"[^\w'\u2019.-]")       # a mark inside a word, besides a dash, dot, apostrophe or underscore
_PIECE = re.compile(r"\d{1,2}(?::\d\d)?(?:am|pm)|\d+(?:st|nd|rd|th|s|k|m|g|gb|mb|tb|x|p|hz|d)", re.I)
_SITE = re.compile(r"(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}")


def alone(text: str) -> bool:
    """A whole message that's one word shaped like a password, as when someone
    types or reads one out by itself: capitals, small letters and digits mixed
    (Fake2049Pass), letters with a mark like # or ! (Fake#Pass), or a piece
    mixing letters and digits between dashes (zq7-xk2). Whole words and
    numbers between dashes (Plain_Fake_2049) get past, like Route-66. Not one: a plain word
    with a full stop after it, a hyphenated word or code with whole pieces
    (COVID-19, Route-66, 8am-10am), a web site's name (Amazon.com), a number,
    a path or an email address. One made only of small letters and digits gets
    past, and so does a product name like iPhone15 the other way."""
    word = str(text or "").strip().strip(_ENDS)
    if (not 8 <= len(word) <= 128 or re.search(r"\s", word) or "://" in word or _SITE.fullmatch(word)
            or word.startswith(("/", "~", "./")) or re.fullmatch(r"[^@]+@[^@]+\.[A-Za-z]{2,}", word)):
        return False
    upper, lower, digit, strong = (bool(r.search(word)) for r in (_UPPER, _LOWER, _DIGIT, _STRONG))
    if not (upper or lower):
        return False
    if strong:
        return digit or upper and lower
    pieces = re.split(r"[-_.]", word)
    if len(pieces) == 1:
        return digit and upper and lower
    return any(re.search(r"[A-Za-z]", x) and _DIGIT.search(x) and not _PIECE.fullmatch(x) for x in pieces)


def said(text: str) -> str:
    """Something a person said or typed, or the assistant said back, as it may
    be kept or passed on: redact, and a message that's nothing but a password
    is blanked whole. Every place that keeps what was said uses this one."""
    text = str(text or "")
    return BLANK if alone(text) else redact(text)


def _blank(m: re.Match) -> str:
    for name in ("v", "w", "x"):
        if name in m.re.groupindex and m.group(name):
            a, b = (i - m.start() for i in m.span(name))
            return m.group()[:a] + BLANK + m.group()[b:]
    return BLANK


def redact(text: str) -> str:
    """Blank before cutting, never after: a cut can leave half a key that no
    longer looks like one."""
    text = str(text or "")
    for _, rx in SHAPES:
        text = rx.sub(_blank, text)
    return _RUN.sub(lambda m: BLANK if _random(m.group()) else m.group(), text)


def cut(text: str, most: int, tail: bool = False, spoken: bool = False) -> str:
    """Blanked, then cut to `most` characters (the last ones with `tail`), then
    blanked again, since a cut can leave half a blank that grows back the next
    time: what comes out is the same however often it's blanked. `spoken` is
    for what someone said: it blanks with `said`."""
    blank = said if spoken else redact
    text = blank(text)
    return blank(text[-most:] if tail else text[:most])


def scrub(value):
    """A record with redact on every string in it, however deep. Keys are the
    program's own names and are left as they are."""
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {k: scrub(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [scrub(v) for v in value]
    return value
