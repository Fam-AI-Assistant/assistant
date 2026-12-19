# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Whether somebody said yes. Anything in doubt isn't one.

"Okay, how much is that?" starts with okay and is a question. "Yes but not
tonight" starts with yes and isn't a plain one. Both come back as no, and the
assistant asks again or takes the words as an answer.
"""
from __future__ import annotations

import re

_UM = r"(?:um|uh|oh|well|hmm)"
_YES = (r"(?:yes|yeah|yep|yup|sure|ok|okay|alright|all right|absolutely|definitely|of course|correct|"
        r"that's right|that's fine|that is fine|sounds good|i approve|approved?|confirm(?:ed)?|"
        r"go ahead|go for it|do it|send it|please do)")
_AFTER = r"(?:please|thanks|thank you|now)"
_PLAIN_YES = re.compile(rf"(?:{_UM} )*{_YES}(?: {_YES}| why not)*(?: {_AFTER})*")
_LEAD = re.compile(rf"(?:(?:{_YES}|{_UM}|{_AFTER}|so|and|but|then)(?: |$))*")
_ASKING = re.compile(r"(?:how|what|what's|whats|why|when|where|who|who's|whose|which|wait|"
                     r"(?:is|are|can|could|does|do|did|will|would|should|was|were|has|have) "
                     r"(?:i|it|it's|that|this|there|they|you|we|he|she))\b")
# What a plain yes is written with. Anything else, another alphabet or a
# thumbs down, says something this can't read.
_READABLE = re.compile(r"[A-Za-z0-9'\s.,!;:\u2026-]*")


def _plain(text: str) -> str:
    """Lower case words with single spaces, and no marks."""
    return " ".join(re.sub(r"[^a-z0-9' ]+", " ", str(text or "").lower().replace("\u2019", "'")).split())


def is_question(text: str) -> bool:
    """They asked something, whatever they said first."""
    if any(mark in str(text or "") for mark in "?\uff1f\u061f"):
        return True
    t = _plain(text)
    rest = t[_LEAD.match(t).end():]
    return bool(_ASKING.match(rest)) and not re.match(r"why not$", rest)


def is_yes(text: str) -> bool:
    """A yes and nothing but a yes."""
    text = str(text or "").replace("\u2019", "'")
    return bool(_READABLE.fullmatch(text) and _PLAIN_YES.fullmatch(_plain(text)) and not is_question(text))
