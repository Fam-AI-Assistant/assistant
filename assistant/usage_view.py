# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""How much one person has used the assistant, for anybody but the owner.

The Claude plan, its meters and what things cost are the owner's
(usage_log.report, usage_gate.py). Somebody else with "usage" on gets their own
counts: how many things they've asked and how many background turns that took.
So does a grown-up asking about a child they look after (family_tools.py). A
count never says what was asked, and never counts whoever had the phone before.
"""
from __future__ import annotations

import time

from assistant import json_state, usage_log

DAYS = (1, 7, 30)


def counts(line: str | None, days: float, now: float | None = None, bound: str | None = None) -> dict[str, int]:
    """{"asks", "jobs"} for whoever has this line now."""
    now = time.time() if now is None else now
    kinds = [r.get("kind") for r in json_state.read_log(usage_log.path(line, bound))
             if 0 <= now - r["at"] <= days * 86400]
    return {"asks": kinds.count("ask"), "jobs": kinds.count("job")}


def _n(n: int, what: str) -> str:
    return f"{n} {what}{'' if n == 1 else 's'}"


def _said(got: dict[str, int]) -> str:
    return _n(got["asks"], "thing") + (f", with {_n(got['jobs'], 'background turn')}" if got["jobs"] else "")


def words(line: str | None, days: int = 7, now: float | None = None) -> str:
    """Theirs, said to them."""
    got = counts(line, days, now)
    if not any(got.values()):
        return f"Nothing has been used in the last {days} days."
    return f"In the last {days} days you've asked {_said(got)}."


def about(lines: list[str], name: str, days: int = 7, now: float | None = None) -> str:
    """A child's, said to a grown-up of theirs, over every phone the child has."""
    each = [counts(lid, days, now) for lid in lines]
    got = {k: sum(c[k] for c in each) for k in ("asks", "jobs")}
    return f"In the last {_n(days, 'day')} {name} asked {_said(got)}."


def rows(line: str | None, bound: str | None = None, now: float | None = None) -> list[dict]:
    """Theirs, for the phone's own screen (phone_home.py)."""
    out = []
    for days in DAYS:
        got = counts(line, days, now, bound)
        out.append({"name": "The last day" if days == 1 else f"The last {days} days", "text": f"{_n(got['asks'], 'thing')} asked"
                    + (f", {_n(got['jobs'], 'background turn')}" if got["jobs"] else "")})
    return out
