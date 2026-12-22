# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The voices in the owner's own ElevenLabs account, for setup: which there
are, and hearing one before picking it.

The key is the owner's own, typed in setup. Asking which voices there are is
free; hearing one uses a little of the account's monthly allowance, so it's
only ever for somebody who has just pressed Listen. What comes back is data:
an id, a name and a few words about it, cleaned.

Speaking with one all the time is mouth.py's.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable

import httpx
import numpy as np
import sounddevice as sd

from assistant import audio_guard, mouth, orb_controls, voice_samples
from assistant.setup_engine import Problem

URL = "https://api.elevenlabs.io/v2/voices"
WAIT_S = 15
MOST = 100                                    # voices offered
PAGES = 5                                     # of a hundred each
SAMPLE = "Hi, I'm {name}. It's going to rain around four, so take a coat. And the library books are due on Friday."
_ID = re.compile(r"[A-Za-z0-9]{10,40}")
_THEIRS = "premade"                           # the ones every account has


class NoVoices(Exception):
    """Which voices there are couldn't be learned, and why, in words for the owner."""


@dataclass(frozen=True)
class Voice:
    id: str
    name: str
    says: str


def _words(s, most: int) -> str:
    kept = "".join(c for c in str(s or "") if c.isprintable() and c not in "<>`\\")
    kept = " ".join(kept.split())
    return kept if len(kept) <= most else kept[:most].rsplit(" ", 1)[0].rstrip(" ,;:-")


def _why(r: httpx.Response) -> str:
    """What they said was wrong with it: their own short code, or ""."""
    try:
        detail = r.json().get("detail")
        return str((detail.get("code") or detail.get("status") or "") if isinstance(detail, dict) else "")[:60]
    except (ValueError, AttributeError):
        return ""


def _refused(r: httpx.Response) -> str:
    if r.status_code in (401, 403):
        if "permission" in _why(r):
            return ("That key works, but it isn't allowed to do this. Where you made it, give it access to Voices (read) "
                    "and Text to Speech.")
        return "ElevenLabs doesn't know that key. Copy it again, whole, from their API keys page."
    return f"ElevenLabs answered with an error ({r.status_code}). Try again in a bit."


def _page(key: str, after: str) -> tuple[list, str]:
    """A page of them, and what to ask for the next one with ("" after the last)."""
    try:
        r = httpx.get(URL, params={"page_size": 100, "include_total_count": "false", **({"next_page_token": after} if after else {})},
                      headers={"xi-api-key": key}, timeout=WAIT_S, follow_redirects=False)
    except (httpx.HTTPError, ValueError):
        raise NoVoices("ElevenLabs couldn't be reached. Is this Mac online?") from None
    if r.status_code != 200:
        raise NoVoices(_refused(r))
    try:
        got = r.json()
        rows, after = got["voices"], got.get("next_page_token") if got.get("has_more") is True else ""
    except (ValueError, KeyError, TypeError, AttributeError):
        rows, after = None, ""
    if not isinstance(rows, list):
        raise NoVoices("ElevenLabs answered with something this doesn't understand.")
    return rows, after if isinstance(after, str) and len(after) < 2000 else ""


def voices(key: str) -> list[Voice]:
    """The account's own voices first, then the ones everybody has: MOST at
    most. Raises NoVoices."""
    rows, after = _page(key, "")
    for _ in range(PAGES - 1):
        if not after:
            break
        more, after = _page(key, after)
        rows = rows + more
    rows = [v for v in rows if isinstance(v, dict) and _ID.fullmatch(str(v.get("voice_id") or ""))]
    found = {}
    for v in sorted(rows, key=lambda v: v.get("category") == _THEIRS):
        labels = v["labels"] if isinstance(v.get("labels"), dict) else {}
        about = ", ".join(x for x in (_words(labels.get(k), 30).lower() for k in ("gender", "accent", "descriptive")) if x)
        own = "" if v.get("category") == _THEIRS else "yours"
        name = _words(v.get("name"), 40) or "no name"
        found.setdefault(v["voice_id"], Voice(v["voice_id"], name, ", ".join(x for x in (own, about) if x)))
    if not found:
        raise NoVoices("There's no voice in that account yet. Add one at elevenlabs.io, then look again.")
    return list(found.values())[:MOST]


def play(voice: str, key: str, text: str, stopped: Callable[[], bool] = lambda: False) -> None:
    """Says it once in that voice. Problem, in words for the owner, if it can't."""
    if orb_controls.was_muted():
        raise Problem(voice_samples.MUTED)
    try:
        parts = list(mouth.stream_elevenlabs(text, key, stopped, voice))
        if parts and not stopped():
            voice_samples.to_the_speaker(np.concatenate(parts), stopped, mouth.EL_RATE)
    except httpx.HTTPStatusError as e:
        code = e.response.status_code
        raise Problem("ElevenLabs wouldn't say it: the key isn't allowed to use Text to Speech, or this month's allowance is "
                      "used up." if code == 401 else "Your ElevenLabs plan doesn't include that voice. Try another."
                      if code in (402, 403) else f"ElevenLabs wouldn't say it ({code}). Try another.") from None
    except (sd.PortAudioError, audio_guard.Gone):
        raise Problem(voice_samples.NO_SPEAKER) from None
    except Exception as e:                    # their answer broken off, or ffmpeg not running
        raise Problem(f"ElevenLabs couldn't be heard ({type(e).__name__}).") from None
