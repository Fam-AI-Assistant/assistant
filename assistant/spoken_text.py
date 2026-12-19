# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What to say for a piece of text: no web addresses, file paths or long codes.

Heard letter by letter they're no use to anyone. An address becomes "the link",
a path becomes the file's name, a long code becomes "the code", and right after
a word that already says so ("the link: ...") it's left out. Only what's spoken
changes; the written message keeps the real thing. Prices, phone numbers and
short codes are still read out.
"""
from __future__ import annotations

import re

_SITE = r"(?:[a-z0-9-]{1,63}\.){1,5}(?:com|net|org|io|ly|co|us|uk|ca|gov|edu|dev|ai|gg|tv)"
_WORDS_LINK = re.compile(r"\[([^\]\n]{1,200})\]\(\s{0,3}<?(?:https?://|www\.)[^)\s]{1,2000}\s{0,3}\)", re.I)
# A bare site is fine to say ("example.com"); one with a page after it isn't.
_LINK = re.compile(rf"<?(?:\b(?:https?|ftp|file|ssh|wss?)://|\bwww\.)[^\s>]+>?|\b{_SITE}/[^\s>]*", re.I)
_PATH = re.compile(r"(?<![\w/.~])(?:(?:~|\.{1,2})?/(?:[\w.@+-]+/)+[\w.@+-]*"
                   r"|(?:[\w.@+-]+/)+[\w@+-]+(?:\.[A-Za-z]\w{0,5})+(?!\w))")
_CODE = re.compile(r"(?<![\w/@.-])[A-Za-z0-9_-]{10,}(?![\w/@-])")
_ENDS = ".,;:!?)]}>'\"\u2019\u201d"
_LINK_MARK, _CODE_MARK = "\1", "\2"           # never in real text


def _ending(s: str) -> tuple[str, str]:
    """The thing itself, and the punctuation of the sentence round it."""
    core = s.rstrip(_ENDS)
    while len(core) < len(s) and s[len(core)] == ")" and core.count("(") > core.count(")"):
        core += ")"                           # part of the address
    return core, s[len(core):]


def _link(m: re.Match) -> str:
    return _LINK_MARK + _ending(m.group())[1].replace(">", "")


def _path(m: re.Match) -> str:
    core, end = _ending(m.group())
    name = core.rstrip("/").rsplit("/", 1)[-1]
    return (name.replace("_", " ") if name.strip("~.") else "the folder") + end


def _code(m: re.Match) -> str:
    """Letters and digits mixed up together. "follow-up-2026" is words, and so
    is anything with its digits all in one place."""
    s = m.group()
    if sum(c.isalpha() for c in s) < 2 or len(re.findall(r"\d+", s)) < 2:
        return s
    parts = re.split(r"[-_]", s)
    if len(parts) > 1 and all(len(p) <= 8 for p in parts) and not all(re.fullmatch("[0-9a-f]+", p) for p in parts):
        return s
    return _CODE_MARK


def _named(text: str, mark: str, already: str, one: str) -> str:
    """Puts the words in where the marks are."""
    text = re.sub(rf"{mark}(?:(?:\s*,)?\s*(?:and|or|&)?\s*{mark})+", mark * 2, text)
    text = re.sub(rf"(\b{already})(?:\s*[:#\u2013\u2014-])?\s*\(?{mark}{{1,2}}\)?", r"\1", text, flags=re.I)
    text = re.sub(rf"\b(the|an?|this|that|these|those|your|my)\s+({mark}{{1,2}})",
                  lambda m: f"{m.group(1)} {one}{'s' * (len(m.group(2)) - 1)}", text, flags=re.I)
    return text.replace(mark * 2, f"the {one}s").replace(mark, f"the {one}")


def for_speech(text: str) -> str:
    s = re.sub("[\1\2]", "", str(text or ""))
    s = _WORDS_LINK.sub(r"\1", s)
    s = _LINK.sub(_link, s)
    s = _PATH.sub(_path, s)
    s = _CODE.sub(_code, s)
    if _LINK_MARK in s or _CODE_MARK in s:
        s = _named(s, _LINK_MARK, r"(?:links?|url|address|page|site|website|here)", "link")
        s = _named(s, _CODE_MARK, r"(?:code|ids?|job|item|token|key|number|ref|reference)", "code")
        s = re.sub(r"\(\s*\)", "", s)         # tidy up round what went
        s = re.sub(r"\s*[:\u2013\u2014-]\s*(?=[.!?]|$)", "", s)
        s = re.sub(r"\s+([.,;:!?])", r"\1", re.sub(r"[ \t]{2,}", " ", s))
    return s.strip()
