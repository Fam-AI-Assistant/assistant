# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Cards: the live figures in a document, filled in by the program, never written by a model.

A card names a panel (the weather, a team's scores, a few headlines, a market)
and which one of it. The screen and the assistant both fill it the same way,
from what the panel's own module has already saved: filling a card never goes
out to the internet, so a card can't be used to make the program fetch
something, and reading one twice gives the same figures until the panel's own
module refreshes them.

Each panel's filler is in dashboards.py (the weather's in weather_here.py),
loaded the first time a card is filled. A panel with nothing saved yet, or
nothing set up (no home for the weather, no team followed), says so.

Two panels carry words that need care:
  weather   names where the person is: never into a job's brief or a note
  news      headlines are other people's words: reading one is outside text
"""
from __future__ import annotations

import re
import threading
import time
from typing import Callable

from assistant import secret_shapes

PANELS = {
    "weather": "the weather where they are",
    "scores": "a team's scores",
    "news": "a few headlines on a topic",
    "markets": "a market or a stock",
}
OUTSIDE = frozenset({"news"})                 # words written outside the house
WHERE = frozenset({"weather"})                # says where someone is
STALE_S = {"weather": 3 * 3600, "scores": 24 * 3600, "news": 12 * 3600, "markets": 24 * 3600}
TEXT_MAX = 400
_KEY = re.compile(r"[\w .&'-]{1,40}")

# panel -> fill(card, line, now) -> {"text", "as_of", optional "stale_note", and for the
# weather "place": the name of where it is, so the desk can keep it out of a job's brief},
# or {"unavailable": why} when there's nothing to fill it with. A filler reads only what
# its panel already saved, and raises nothing it can help. _BUILT_IN are the program's own
# (dashboards.py puts them there); register() stands one in, for a test.
_FILLERS: dict[str, Callable] = {}
_BUILT_IN: dict[str, Callable] = {}
_LOADING = threading.Lock()
_tried_at = 0.0
RETRY_S = 60


def register(panel: str, fill: Callable) -> None:
    if panel not in PANELS:
        raise ValueError(f"there's no {panel!r} panel")
    _FILLERS[panel] = fill


def unregister(panel: str) -> None:
    _FILLERS.pop(panel, None)


def built_in(panel: str, fill: Callable) -> None:
    if panel not in PANELS:
        raise ValueError(f"there's no {panel!r} panel")
    _BUILT_IN[panel] = fill


def _filler(panel: str) -> Callable | None:
    global _tried_at
    if not _BUILT_IN and time.time() - _tried_at > RETRY_S:
        with _LOADING:                        # a second card waits for the first to finish loading them
            if not _BUILT_IN:
                try:
                    import assistant.dashboards  # noqa: F401  (puts the program's own fillers in _BUILT_IN)
                except Exception as e:        # a card that can't be filled says so; a turn never breaks
                    _tried_at = time.time()   # and it's tried again in a minute
                    from assistant.vlog import log
                    log(f"[cards] the panels didn't load ({type(e).__name__})")
    return _FILLERS.get(panel) or _BUILT_IN.get(panel)


def key_ok(key) -> bool:
    """Which team, topic or ticker: a few plain words, or none."""
    return key in (None, "") or isinstance(key, str) and bool(_KEY.fullmatch(key.strip()))


def fill(card: dict, line: str | None, now: float | None = None) -> dict:
    """A card's figures right now: {"text", "as_of" (when its data is from, or
    None), "stale" and "stale_note", or "unavailable" (why there's nothing)}.
    Never raises, never fetches."""
    now = time.time() if now is None else now
    panel = str(card.get("panel") or "")
    label = str(card.get("label") or PANELS.get(panel, "A card")).strip()
    filler = _filler(panel)
    if filler is None:
        return {"text": f"{label}: not set up yet.", "as_of": None, "stale": False,
                "unavailable": "its panel isn't set up yet"}
    try:
        got = filler(card, line, now)
        why = " ".join(str(got.get("unavailable") or "").split())[:120]
        if why:
            return {"text": f"{label}: {why}.", "as_of": None, "stale": False, "unavailable": why}
        text = secret_shapes.cut(" ".join(str(got.get("text") or "").split()), TEXT_MAX)
        place = " ".join(str(got.get("place") or "").split())[:60] if panel in WHERE else ""
        as_of = got.get("as_of")
        as_of = float(as_of) if isinstance(as_of, (int, float)) and not isinstance(as_of, bool) and as_of > 0 else None
    except Exception as e:
        return {"text": f"{label}: can't be filled right now.", "as_of": None, "stale": False,
                "unavailable": f"its panel didn't answer ({type(e).__name__})"}
    if not text:
        return {"text": f"{label}: nothing to show.", "as_of": as_of, "stale": False,
                "unavailable": "its panel has nothing saved"}
    note = str(got.get("stale_note") or "") if isinstance(got, dict) else ""
    stale = as_of is None or now - as_of > STALE_S.get(panel, 12 * 3600) or bool(note)
    return {"text": text, "as_of": as_of, "stale": stale, "place": place,
            "stale_note": note or ("" if not stale else "when its data is from isn't known" if as_of is None
                                   else "its data hasn't been refreshed lately")}
