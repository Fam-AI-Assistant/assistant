# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Where everything in a diagram goes.

A document's diagram is only what's in it: layers of boxes from the top down,
and which box leads to which. Nobody gives it places, sizes or colors. This
works those out once, here, for a narrow screen and a wide one, so the orb and
the phone draw the same thing and neither has to think about it.

The promises it keeps, which the tests hold it to: no box is outside the
picture or over another, every word is inside its box, and an arrow is only
drawn where its way is clear: between a box and one in the next layer, with
nothing in between. Each has its own height to turn at, so no two lie on each
other. A connection that can't be drawn that way isn't left out: it's said in
words underneath.
"""
from __future__ import annotations

import textwrap

NARROW, WIDE = 360, 800                       # an ordinary phone held upright, and lying down or a Mac
EDGE = 12
GAP = 12                                      # between boxes, and between two rows of a layer
LEAST, MOST = 146, 250                        # how wide a box may be
IN = 10                                       # from a box's edge to its words
LABEL, NOTE = (7.6, 18), (6.7, 16)            # a letter's width and a line's height; the drawing uses 14 and 12
TITLE = 22
CLEAR = 14                                    # between a box and the nearest turn of an arrow
LANE, LANE_NAMED = 9, 18                      # from one arrow's turn to the next, and with words on it
APART = 7                                     # two arrows never leave a box closer than this


def _lines(text: str, wide: float, letter: float) -> list[str]:
    return textwrap.wrap(text, max(4, int(wide / letter))) if text else []


def _rows(layer: dict, across: float) -> list[list[dict]]:
    """The layer's boxes, as many beside each other as fit, their words broken into lines."""
    boxes = layer["boxes"]
    fit = max(1, int((across + GAP) // (LEAST + GAP)))
    side = min(fit, len(boxes))
    slim = (across - 2 * GAP) / 3
    if side == 2 and len(boxes) == 3 and all(len(w) * LABEL[0] <= slim - 2 * IN for b in boxes for w in b["label"].split()):
        side = 3                              # three short names stay side by side, so arrows reach them all
    if len(boxes) > side and len(boxes) % side == 1 and side > 2:
        side -= 1                             # rather than one left over by itself
    wide = min(MOST, (across - GAP * (side - 1)) / side)
    out = []
    for i in range(0, len(boxes), side):
        row = [{"w": wide, "lines": _lines(b["label"], wide - 2 * IN, LABEL[0]),
                "note": _lines(b.get("note") or "", wide - 2 * IN, NOTE[0]), "tone": b.get("tone") or "plain",
                "label": b["label"]} for b in boxes[i:i + side]]
        high = max(2 * IN + LABEL[1] * len(b["lines"]) + NOTE[1] * len(b["note"]) for b in row)
        all_wide = wide * len(row) + GAP * (len(row) - 1)
        for n, b in enumerate(row):
            b.update(h=high, x=EDGE + (across - all_wide) / 2 + n * (wide + GAP))
        out.append(row)
    return out


def _ports(ends: list[tuple[dict, float, int]], over: dict[int, float]) -> dict[int, float]:
    """Where on their boxes' edges these arrows are: spread along each, in the
    order of where they go, and never in line with another. `over` is where
    each one already is on its other box: straight across from it is best."""
    out: dict[int, float] = {}
    for box in {id(b): b for b, _, _ in ends}.values():
        here = sorted((toward, n) for b, toward, n in ends if b is box)
        low, high = box["x"] + 4, box["x"] + box["w"] - 4
        for i, (_, n) in enumerate(here, 1):
            others = [*out.values(), *(x for k, x in over.items() if k != n)]
            x = box["x"] + box["w"] * i / (len(here) + 1)
            tries = [over[n]] if n in over else []
            tries += [x + s * k * APART / 2 for k in range(int(2 * box["w"] / APART) + 1) for s in ((1, -1) if k else (1,))]
            out[n] = next((t for t in tries if low <= t <= high and all(abs(t - o) >= APART for o in others)), x)
    return out


def _clear_of(ways: list[float], long: float, width: int) -> float:
    """How far in a layer's name starts, so no arrow runs through it."""
    x = float(EDGE)
    for way in sorted(ways):
        if x - 4 < way < x + long + 4:
            x = way + 8
    return x if x + long <= width - EDGE else EDGE


def layout(diagram: dict, width: int) -> dict:
    """{"width", "height", "bands": [{title, x, y}], "boxes": [{x, y, w, h,
    lines, note, tone}], "arrows": [{points, label, x, y}], "also": [words]}.
    An arrow's points go from its tail to its head; `x`, `y` is the middle of
    its words, on the line they stand on. `also` is what couldn't be drawn, for under the picture."""
    layers = [{"title": la.get("title") or "", "rows": _rows(la, width - 2 * EDGE)} for la in diagram["layers"]]
    at = {b["label"].casefold(): (i, r, b) for i, la in enumerate(layers) for r, row in enumerate(la["rows"]) for b in row}
    between: list[list[dict]] = [[] for _ in layers]        # the arrows in the gap under each layer
    also = []
    for link in diagram.get("links") or []:
        a, b = at[link["from"].casefold()], at[link["to"].casefold()]
        top, low = (a, b) if a[0] < b[0] else (b, a)
        if low[0] - top[0] == 1 and top[1] == len(layers[top[0]]["rows"]) - 1 and low[1] == 0:
            between[top[0]].append({"top": top[2], "low": low[2], "down": top is a, "label": link.get("label") or ""})
        else:
            also.append(_led(a[2]["label"], b[2]["label"], link.get("label")))
    y, bands, boxes, arrows = float(EDGE), [], [], []
    for i, la in enumerate(layers):
        above = [w["x2"] for w in between[i - 1]] if i else []
        if la["title"]:
            bands.append({"title": la["title"], "x": round(_clear_of(above, len(la["title"]) * NOTE[0], width)), "y": round(y)})
            y += TITLE
        for a in between[i - 1] if i else []:
            way = [(a["x1"], a["from_y"]), (a["x1"], a["turn"]), (a["x2"], a["turn"]), (a["x2"], y)]
            way = [[round(px), round(py)] for px, py in way]
            way = [way[0], way[-1]] if a["x1"] == a["x2"] else way
            half = min(len(a["label"]) * NOTE[0] / 2, width / 2 - EDGE)
            arrows.append({"points": way if a["down"] else way[::-1], "label": a["label"],
                           "x": round(min(max((a["x1"] + a["x2"]) / 2, EDGE + half), width - EDGE - half)),
                           "y": round(a["turn"] - 6)})
        for r, row in enumerate(la["rows"]):
            y += GAP if r else 0
            for b in row:
                b["y"] = y
                boxes.append(b)
            y += row[0]["h"]
        here = between[i]
        if here:
            tops = _ports([(a["top"], a["low"]["x"] + a["low"]["w"] / 2, n) for n, a in enumerate(here)], {})
            lows = _ports([(a["low"], tops[n], n) for n, a in enumerate(here)], tops)
            turn = y + CLEAR
            for n, a in enumerate(here):
                turn += LANE_NAMED if a["label"] else LANE
                a.update(x1=tops[n], x2=lows[n], from_y=y, turn=turn)
            y = turn + CLEAR
        elif i + 1 < len(layers):
            y += 2 * GAP
    return {"width": width, "height": round(y + EDGE), "bands": bands, "arrows": arrows, "also": also,
            "boxes": [{k: round(b[k]) if k in "xywh" else b[k] for k in ("x", "y", "w", "h", "lines", "note", "tone")}
                      for b in boxes]}


def said(diagram: dict) -> list[str]:
    """Every connection in words, for reading the diagram back."""
    return [_led(k["from"], k["to"], k.get("label")) for k in diagram.get("links") or []]


def _led(one: str, two: str, label: str | None) -> str:
    return f"{one} leads to {two}" + (f" ({label})" if label else "")
