# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""How the orb looks: its color, its size, how see-through it is and how fast
it moves.

It's one small file, orb/looks.json, that the orb looks at twice a second, so
a change shows right away and needs no restart. Whoever makes one writes it:
the orb's own sliders (orb/looks.html), a few exact phrases said out loud
(console.py), or setup's step for it (setup_extras.py).

  color    where it is on the color wheel, in degrees. Only from lime round to
           pink: amber means it's thinking and red is an alert, and neither
           changes, so no pick can look like one of them
  size     percent of its usual size
  clear    how see-through, in percent. An alert is never see-through
  speed    how fast it moves, in percent of the usual

It's only a picture, so anyone at the Mac may change it. Anything in the file
that doesn't fit is as usual.
"""
from __future__ import annotations

from assistant import json_state, private_logs

USUAL = {"color": 214, "size": 100, "clear": 0, "speed": 100}
LIMITS = {"color": (90, 320), "size": (80, 160), "clear": (0, 70), "speed": (25, 250)}      # state.js has the same
COLORS = {"lime": 95, "green": 140, "teal": 175, "blue": 214, "violet": 265, "pink": 315}
ALSO = {"purple": "violet", "turquoise": "teal"}
SIZES = {"smaller": 85, "usual": 100, "bigger": 125}
SIZE_STEP, CLEAR_STEP, SPEED_TIMES = 15, 20, 1.5


def _file():
    return private_logs.HOME / "orb" / "looks.json"


def _fitted(part: str, value) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        return USUAL[part]
    low, high = LIMITS[part]
    return round(max(low, min(high, value)))


def now() -> dict[str, int]:
    got = json_state.read(_file(), {})
    got = got if isinstance(got, dict) else {}
    return {part: _fitted(part, got.get(part)) for part in USUAL}


def save(**parts) -> dict[str, int]:
    """Changes these and leaves the rest as they are."""
    new = now() | {part: _fitted(part, value) for part, value in parts.items() if part in USUAL}
    private_logs.owner_only(_file().parent)
    json_state.write(_file(), new)
    return new


def do(what: str) -> dict[str, int]:
    """One change asked for out loud: "color:green", "size:up", "clear:down",
    "speed:up" or "usual"."""
    if what == "usual":
        return save(**USUAL)
    part, _, how = what.partition(":")
    if part == "color":
        return save(color=COLORS[ALSO.get(how, how)])
    if part not in ("size", "clear", "speed") or how not in ("up", "down"):
        raise ValueError(f"nothing to do for {what}")
    was, up = now()[part], how == "up"
    if part == "speed":
        return save(speed=was * SPEED_TIMES if up else was / SPEED_TIMES)
    step = SIZE_STEP if part == "size" else CLEAR_STEP
    return save(**{part: was + (step if up else -step)})


def color_name(color: int) -> str:
    """The nearest one with a name."""
    return min(COLORS, key=lambda name: abs(COLORS[name] - color))


def words() -> str:
    """How it is now, in a few words."""
    it = now()
    size = "the usual size" if it["size"] == 100 else f"{it['size']} percent of its usual size"
    said = [color_name(it["color"]), size]
    if it["clear"]:
        said.append(f"{it['clear']} percent see-through")
    if it["speed"] != 100:
        said.append("moving faster than usual" if it["speed"] > 100 else "moving slower than usual")
    return ", ".join(said)
