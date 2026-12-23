# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""A record of what each turn used, kept across restarts.

One line per turn, in that line's own folder (lines/<line>/usage.jsonl), so
"how much did we use this month" has an answer after a restart, and so one
line's record is never mixed into another's file. Numbers only: never a word
anybody said.

The dollars are estimates at Anthropic's list prices, worked out by Claude
Code itself. On a Claude plan nothing here is a bill; the plan's own meters
(usage_meters.py) are the exact numbers. Claude Code reports a running total
for the conversation, not each turn's cost, so a turn's dollars are the step
since the last turn of the same conversation. After a conversation is picked
up again the running total may not start from nothing, so that first turn's
dollars aren't known and are left out rather than guessed.

Who may see it: the owner, and nobody else (household.py, "usage").
"""
from __future__ import annotations

import time
from pathlib import Path

from assistant import household, json_state, private_logs
from assistant.vlog import log

KEPT_DAYS = 400
KINDS = ("ask", "job", "command", "compact", "warm")


def path(line: str | None) -> Path:
    return household.folder(line) / "usage.jsonl"


def size_of(msg) -> int | None:
    """How big the conversation was at this model call: everything the call
    carried. None for a helper's call, or no numbers."""
    if getattr(msg, "parent_tool_use_id", None):
        return None
    u = getattr(msg, "usage", None)
    if not isinstance(u, dict):
        return None
    n = sum(_int(u, k) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens",
                                  "output_tokens"))
    return n or None


def _int(u: dict, key: str) -> int:
    v = u.get(key)
    try:
        return max(0, int(v)) if v is not None and not isinstance(v, bool) else 0
    except (TypeError, ValueError, OverflowError):
        return 0


def _number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v


class Meter:
    """One for each conversation. The brain hands it every message, and says
    when the conversation was opened and what kind of turn is running."""

    def __init__(self, line: str | None, job: bool = False):
        self.line, self.job = line, job
        self.kind = "job" if job else "ask"
        self.model = self.effort = ""
        self.size: int | None = None          # the conversation's size at its last model call
        self.last_call: float | None = None   # when that was
        self.first_call: dict | None = None   # this turn's first call: what the prompt cache did
        self._base: float | None = None       # the running total after the last turn

    def opened(self, how: str) -> None:
        """A new conversation's total starts at nothing; one carried on may not."""
        self._base = 0.0 if how == "fresh" else None
        if how == "fresh":
            self.size = None

    def turn(self, kind: str) -> None:
        self.kind = kind if kind in KINDS else "job" if self.job else "ask"
        self.first_call = None

    def saw(self, msg) -> None:
        name = type(msg).__name__
        if name == "AssistantMessage" and not getattr(msg, "parent_tool_use_id", None):
            u = getattr(msg, "usage", None)
            size = size_of(msg)
            if size:
                self.size = size
            self.last_call = time.time()
            if self.first_call is None and isinstance(u, dict):
                self.first_call = {"read": _int(u, "cache_read_input_tokens"),
                                   "written": _int(u, "cache_creation_input_tokens"), "fresh": _int(u, "input_tokens")}
        elif name == "ResultMessage":
            self._ended(msg)

    def _ended(self, msg) -> None:
        u = msg.usage if isinstance(getattr(msg, "usage", None), dict) else {}
        running, dollars = getattr(msg, "total_cost_usd", None), None
        if _number(running):
            if self._base is not None and running >= self._base:
                dollars = round(running - self._base, 6)
            self._base = float(running)
        record(self.line, self.kind, dollars=dollars, model=self.model, effort=self.effort, size=self.size,
               tokens_in=_int(u, "input_tokens") + _int(u, "cache_read_input_tokens"),
               tokens_out=_int(u, "output_tokens"), cache_written=_int(u, "cache_creation_input_tokens"))


def record(line: str | None, kind: str, *, dollars: float | None, model: str = "", effort: str = "",
           size: int | None = None, tokens_in: int = 0, tokens_out: int = 0, cache_written: int = 0,
           took_s: float | None = None, outcome: str = "") -> None:
    """One turn, or one compaction. Never raises."""
    try:
        row = {"kind": kind if kind in KINDS else "ask", "dollars": dollars if _number(dollars) else None,
               "model": str(model or "")[:40], "effort": str(effort or "")[:8], "size": size, "in": tokens_in,
               "out": tokens_out, "written": cache_written}
        if took_s is not None:
            row["took_s"] = round(float(took_s), 1)
        if outcome:
            row["outcome"] = str(outcome)[:12]
        json_state.append_log(path(line), row, KEPT_DAYS)
    except Exception as e:
        log(f"[usage] a turn wasn't recorded ({type(e).__name__})")


def rows(lines=None, days: float | None = None, now: float | None = None) -> list[dict]:
    """Every line's records (or these lines'), oldest first, each with its "line"."""
    now = time.time() if now is None else now
    try:
        names = sorted(p.name for p in private_logs.records().iterdir()) if lines is None else list(lines)
    except OSError:
        names = []
    found = []
    for name in names:
        # Each person who has had the line keeps their own folder in it; the plan counts them all.
        for f in sorted(household.folder(name).parent.glob("*/usage.jsonl")):
            for r in json_state.read_log(f):
                if days is None or now - r["at"] <= days * 86400:
                    found.append({**r, "line": name})
    return sorted(found, key=lambda r: r["at"])


def summary(days: float = 7, lines=None, now: float | None = None) -> dict:
    """{line: {"asks", "jobs", "other", "dollars", "unknown", "in", "out"}}.
    "unknown" counts the turns whose dollars couldn't be told."""
    out: dict = {}
    for r in rows(lines, days, now):
        s = out.setdefault(r["line"], {"asks": 0, "jobs": 0, "other": 0, "dollars": 0.0, "unknown": 0, "in": 0,
                                       "out": 0})
        s["asks" if r.get("kind") == "ask" else "jobs" if r.get("kind") == "job" else "other"] += 1
        if _number(r.get("dollars")):
            s["dollars"] = round(s["dollars"] + r["dollars"], 6)
        elif r.get("kind") != "compact":
            s["unknown"] += 1
        s["in"] += _int(r, "in")
        s["out"] += _int(r, "out")
    return out


def dollars_between(start: float, end: float, every: list[dict] | None = None) -> float:
    """What every line logged in that stretch, for sizing work to the plan."""
    return sum(r["dollars"] for r in (rows() if every is None else every)
               if start <= r["at"] <= end and _number(r.get("dollars")))


def money(x: float) -> str:
    """Said the way a person says it: "4 dollars and 10 cents", "35 cents"."""
    whole, cents = divmod(int(round(max(0.0, float(x)) * 100)), 100)
    if not whole:
        return f"{cents} cent{'s' if cents != 1 else ''}"
    dollars = f"{whole} dollar{'s' if whole != 1 else ''}"
    return dollars + (f" and {cents} cent{'s' if cents != 1 else ''}" if cents else "")


def report(line: str | None, days: int = 7) -> str:
    """What's been used, in words: every line's for the owner. Somebody else the
    owner lets hear it gets their own counts, and no dollars; anyone else is told
    it's the owner's, and nothing else."""
    if not household.may(line, "usage"):
        return "How much the plan is used is for the owner to see."
    owners = household.tier(line) == household.OWNER
    try:
        per = summary(days, None if owners else [line])
    except Exception as e:
        log(f"[usage] the records couldn't be read ({type(e).__name__})")
        return "The usage records can't be read right now."
    if not per:
        return f"Nothing has been used in the last {days} days."
    if not owners:
        mine = per.get(line) or {"asks": 0, "jobs": 0}
        return (f"In the last {days} days you've asked {mine['asks']} thing{'s' if mine['asks'] != 1 else ''}"
                + (f", with {mine['jobs']} background turn{'s' if mine['jobs'] != 1 else ''}" if mine["jobs"] else "") + ".")
    house = household.load()
    parts, total, unknown = [], 0.0, 0
    for name, s in sorted(per.items(), key=lambda kv: -kv[1]["dollars"]):
        here = house.lines.get(name)
        who = here.device if here and here.device else "a line that's gone"
        bits = [f"{s['asks']} ask{'s' if s['asks'] != 1 else ''}"]
        if s["jobs"]:
            bits.append(f"{s['jobs']} background turn{'s' if s['jobs'] != 1 else ''}")
        parts.append(f"{who}: {', '.join(bits)}, about {money(s['dollars'])}")
        total, unknown = total + s["dollars"], unknown + s["unknown"]
    said = (f"In the last {days} days: " + "; ".join(parts) + f". About {money(total)} in all. That's what the same "
            "use would cost bought by the token at list prices, not a bill; the plan's own meters are the exact "
            "numbers.")
    if unknown:
        said += (f" {unknown} turn{'s' if unknown != 1 else ''} just after a conversation was picked up again "
                 f"couldn't be priced.")
    return said
