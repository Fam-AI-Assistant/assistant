# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What a background job is called wherever it's listed.

A list shows a few words ("Gutter quotes", "Trip packing list"), never the
opening of the job's brief: a brief is long, and it may say more than belongs
on a screen. A name is only letters, numbers and a little punctuation, so it
can't dress itself up as anything more. The front desk names every job it
hands off. A job with no usable name is shown as "A job".

There's no model run to name one afterward: it would mean handing Claude Code
a bare string, which nothing in this program does.
"""
from __future__ import annotations

import re

MOST_WORDS = 5
MOST_CHARS = 32
NO_NAME = "A job"

_OTHER = re.compile(r"[^\w '&-]|_")             # a name is letters, numbers and a little punctuation
# A sentence about who asked isn't a name.
_WHO_ASKED = re.compile(r"^(?:he|she|they|someone|the owner|the person|i|we|you)\b.{0,40}?"
                        r"\b(?:asked|approved|wants?|said|decided|needs?)\b", re.I)


def clean(raw) -> str:
    """A name fit for a list: one line, a few plain words, a capital first
    letter. "" when it isn't one."""
    text = " ".join(str(raw or "").split())
    if not text.isprintable():
        return ""
    text = " ".join(_OTHER.sub(" ", text).split()).strip(" '&-")
    if not text or _WHO_ASKED.match(text) or len(text.split(" ")) > MOST_WORDS:
        return ""
    text = text[:1].upper() + text[1:]
    if len(text) > MOST_CHARS:
        cut = text[:MOST_CHARS]
        text = (cut.rsplit(" ", 1)[0] if " " in cut else cut).rstrip(" ,.;:-")
    return text


def label(job: dict | None) -> str:
    """How a list shows this job."""
    return clean((job or {}).get("name")) or NO_NAME
