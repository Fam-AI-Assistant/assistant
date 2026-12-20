# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""A timeline of what happened, written the moment it happens.

Conversations start and stop, a model is switched, a job starts and ends, a
turn breaks, a reply is cut off. Each is one line here as it happens, so a
fresh conversation can find out what just went on even if the last one never
got the chance to write it down. Facts only: what was decided and why
belongs in the notes.

Each line keeps its own timeline (lines/<line>/timeline.jsonl). The program's
own events (it started, it stopped) go in the house timeline (timeline.jsonl
in the assistant's own folder). Someone else's line starting, stopping or
breaking is copied there as a bare line, with no detail, so the owner can see
a line in trouble without anything said on it reaching them. That's the only
crossing: a line reads its own timeline, and the owner's also reads the
house's.

Never raises: a timeline that can't be written is no reason to stop.
"""
from __future__ import annotations

import re
import time
from datetime import datetime
from pathlib import Path

from assistant import household, json_state, private_logs, secret_shapes

KEPT_DAYS = 30
EVENT_MAX, DETAIL_MAX = 80, 240
# The events copied into the house timeline when they happen on a line. Only
# the event's name goes, never its detail or device.
COPIED = frozenset({"started", "stopped", "restarted", "turn broke", "couldn't sign in", "plan used up",
                    "job started", "job finished", "job failed"})
_COORDS = re.compile(r"-?\d{1,3}\.\d{3,}\s*,\s*-?\d{1,3}\.\d{3,}")


def path(line: str | None) -> Path:
    return household.folder(line) / "timeline.jsonl" if line else private_logs.HOME / "timeline.jsonl"


def _clean(text, most: int) -> str:
    """One line, no secrets, no positions, no longer than it should be."""
    s = _COORDS.sub("[a place]", secret_shapes.redact(" ".join(str(text or "").split())))
    return s if len(s) <= most else s[:most - 3].rstrip() + "..."


def record(line: str | None, event: str, detail: str = "", device: str = "", alert: bool = False) -> None:
    """One fact on this line's timeline (the house's, for None). `alert`
    marks one that went wrong."""
    try:
        event = _clean(event, EVENT_MAX)
        if not event:
            return
        row = {"event": event, **({"detail": _clean(detail, DETAIL_MAX)} if detail else {}),
               **({"device": _clean(device, 60)} if device else {}), **({"alert": True} if alert else {})}
        json_state.append_log(path(line), row, KEPT_DAYS)
        if line and event in COPIED:
            json_state.append_log(path(None), {"event": event, "line": line, **({"alert": True} if alert else {})},
                                  KEPT_DAYS)
    except Exception:
        pass


def _says(r: dict) -> str:
    when = datetime.fromtimestamp(r["at"]).strftime("%I:%M:%S %p").lstrip("0")
    event = str(r.get("event") or "")
    if r.get("line"):
        here = household.load().lines.get(str(r["line"]))
        event = f"{here.device if here and here.device else 'a line'}: {event}"
    bits = [b for b in (str(r.get("device") or ""), f"ALERT: {event}" if r.get("alert") else event,
                        str(r.get("detail") or "")) if b]
    return f"{when} · " + " · ".join(bits)


def recent(line: str | None, most: int = 12, hours: float = 24, now: float | None = None) -> list[str]:
    """This line's newest events, oldest first. The owner's own line also gets the house's."""
    now = time.time() if now is None else now
    found = [r for r in json_state.read_log(path(line)) if now - r["at"] <= hours * 3600]
    owners = household.tier(line) == household.OWNER and not household.shared(line)
    if owners:
        found += [r for r in json_state.read_log(path(None)) if now - r["at"] <= hours * 3600]
    found.sort(key=lambda r: r["at"])
    return [_says(r) for r in found[-most:]] if most else [_says(r) for r in found]
