# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the assistant has already told someone, so it says a thing once.

A job held for the plan, or paused until the limit resets, is worth hearing
about once, not every time the runner looks again. The caller names the
situation with a key ("held:<job>:hold"); `claim` is true only the first time,
so a situation is never raised twice. A new situation is a new key: the same
job held again at the stop line is told again, because that's news. When
they answer ("that's fine"), the answer is kept beside what they were told,
so the front desk knows not to bring it up.

Safety alerts never come through here: those are always said.

Kept per line, in that line's own folder. If the record can't be written, what
was claimed is still remembered until the program stops, so a broken disk
can't turn one notice into one every few seconds.
"""
from __future__ import annotations

import contextlib
import fcntl
import os
import threading
import time

from assistant import household, json_state, private_logs
from assistant.vlog import log

KEEP_S = 8 * 86400                            # how long a situation is remembered
ANSWER_WITHIN_S = 6 * 3600                    # "that's fine" covers what they were told this recently
_ONLY_HERE: dict[str, set[str]] = {}          # claimed while the record couldn't be written
_HERE = threading.Lock()


@contextlib.contextmanager
def _record(line: str | None):
    folder = private_logs.owner_only(household.folder(line))
    with open(os.open(folder / "notices.lock", os.O_RDWR | os.O_CREAT, 0o600), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        got = json_state.read(folder / "notices.json", {})
        got = got if isinstance(got, dict) else {}
        now = time.time()
        got = {k: v for k, v in got.items() if isinstance(v, dict) and isinstance(v.get("at"), (int, float))
               and now - v["at"] < KEEP_S}
        before = repr(sorted(got.items()))
        yield got
        if repr(sorted(got.items())) != before:
            json_state.write(folder / "notices.json", got)


def claim(line: str | None, key: str, summary: str, now: float | None = None) -> bool:
    """True the first time this situation is told on this line, and from then
    on it's on record. False every time after, answered or not."""
    now = time.time() if now is None else now
    key = str(key)[:200]
    with _HERE:
        if key in _ONLY_HERE.get(str(line), set()):
            return False
    try:
        with _record(line) as got:
            if key in got:
                return False
            got[key] = {"at": round(now, 1), "summary": " ".join(str(summary or "").split())[:200], "answer": ""}
            return True
    except (OSError, ValueError, TypeError) as e:
        log(f"[notices] couldn't keep a notice ({type(e).__name__}); it's remembered until the program stops")
        with _HERE:
            _ONLY_HERE.setdefault(str(line), set()).add(key)
        return True


def answer(line: str | None, said: str, now: float | None = None) -> int:
    """Their answer goes on every notice from the last few hours that has none.
    How many it covered."""
    now = time.time() if now is None else now
    n = 0
    try:
        with _record(line) as got:
            for v in got.values():
                if not v.get("answer") and now - v["at"] <= ANSWER_WITHIN_S:
                    v["answer"] = " ".join(str(said or "").split())[:80] or "fine"
                    n += 1
    except (OSError, ValueError, TypeError) as e:
        log(f"[notices] couldn't keep an answer ({type(e).__name__})")
    return n


def forget_answers(line: str | None) -> None:
    """Keeps that they answered, not their words: the conversation was cleared
    (desk.Desk.clear). Raises OSError if that couldn't be kept."""
    with _record(line) as got:
        for v in got.values():
            if v.get("answer"):
                v["answer"] = "fine"


def recent(line: str | None, now: float | None = None, within_s: float = 12 * 3600) -> list[dict]:
    """What this line was told lately, oldest first: {"key", "at", "summary", "answer"}."""
    now = time.time() if now is None else now
    try:
        with _record(line) as got:
            rows = [{**v, "key": k} for k, v in got.items() if now - v["at"] <= within_s]
    except (OSError, ValueError, TypeError):
        return []
    return sorted(rows, key=lambda r: r["at"])


def told_lately(line: str | None, now: float | None = None) -> str:
    """One line for the front desk: what's been said already, so it isn't said
    again unless they ask. "" when nothing has."""
    rows = recent(line, now)[-4:]
    if not rows:
        return ""
    bits = [f"at {time.strftime('%-I:%M %p', time.localtime(r['at']))}, {r['summary']}"
            + (f" (they said: {r['answer']})" if r.get("answer") else "") for r in rows]
    return "Already told them, so don't say it again unless they ask or it changes: " + "; ".join(bits) + "."
