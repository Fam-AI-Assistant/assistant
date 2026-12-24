# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What each paired phone's app is, and what it can draw.

The app and this Mac are updated at different times, so neither may guess what
the other knows. When the app opens it says its version and what it can do
(POST /app), and this Mac says which kinds of block a document may hold. What
an app hasn't said it can do is never sent to it: the assistant says so and
tells the person instead.

It's kept with the phone's own notes (devices.py), so it goes when the phone
is taken off.
"""
from __future__ import annotations

import contextlib
import re
import time

from assistant import browse_gate, canvas, config, devices, phone_turns

CAN = {"documents": "show documents", "pictures": "show pictures", "panels": "show the scores, news, markets and weather",
       "browser": "open web pages", "map": "show the family map"}
OURS = re.compile(r'^version = "([^"]+)"', re.M)
_VERSION = re.compile(r"\d{1,4}(?:\.\d{1,4}){0,3}")
BUILD_MOST = 10 ** 9
SAID_MOST = 50


def said(asked):
    """The app has opened, and this is what it is."""
    try:
        got = phone_turns._said(asked.body)
        version, build, can = got.get("version"), got.get("build"), got.get("can", [])
        if not isinstance(version, str) or not _VERSION.fullmatch(version) or type(build) is not int \
                or not 1 <= build <= BUILD_MOST or not isinstance(can, list) or len(can) > SAID_MOST \
                or not all(isinstance(c, str) for c in can):
            raise ValueError
    except ValueError:
        return phone_turns.NO_SENSE
    now = {"version": version, "build": build, "can": sorted(set(can) & set(CAN))}
    was = of(asked.phone.id)
    if {k: was.get(k) for k in now} != now:
        devices.note(asked.phone.id, app={**now, "at": round(time.time(), 3)})
    browse_gate.closed(asked.line, asked.phone.id)      # an app that's only just opened has no page open
    return {"ok": True, "blocks": sorted({*canvas.BLOCK_TYPES, canvas.SECTION})}


def of(device: str) -> dict:
    got = devices.notes(device).get("app")
    return got if isinstance(got, dict) else {}


def can(device: str, what: str) -> bool:
    got = of(device).get("can")
    return isinstance(got, list) and what in got


def words(device: str) -> str:
    """"app 1.2 (7)", or nothing if it has never said."""
    got = of(device)
    return f"app {got['version']} ({got['build']})" if got.get("version") and got.get("build") else ""


def behind(version: str) -> bool:
    """Whether an app of this version is another one than this folder makes."""
    with contextlib.suppress(OSError):
        ours = OURS.search((config.REPO / "pyproject.toml").read_text())
        return bool(ours and version and version != ours[1])
    return False
