# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Each line's conversation, kept, so it can be picked up again.

What a person said and what the assistant said back, one entry each, in that
line's own folder (lines/<line>/transcript.jsonl), for as long as the
settings say ("transcript_days", 90 to start). The phone's chat and the Mac's
screen draw from it, and a fresh conversation starts with the last little
while of it, so nobody has to repeat themselves after a restart.

It's that line's alone, and that person's: a line handed to someone else
starts a new file (household.folder). Only that line's own conversation is
ever handed this file's words; the owner can open the folder, nobody else can.
Anything that looks like a password or key is blanked before it's kept, and
so is a message that's nothing but a password (secret_shapes.said, the same
blanking the Mac's screen and what reaches the model use), before it's cut.

Turns no person asked for (warming up, keeping the cache warm, compacting)
are never written here.
"""
from __future__ import annotations

import contextlib
import os
import re
import time
from pathlib import Path

from assistant import config, household, json_state, private_logs, secret_shapes

TEXT_MAX = 20_000
CATCH_UP_S = 2 * 3600                         # how far back a fresh conversation is told about
CATCH_UP_LINES = 16
CATCH_UP_CHARS = 12_000


def path(line: str | None) -> Path:
    return household.folder(line) / "transcript.jsonl"


def append(line: str | None, from_assistant: bool, text: str, device: str = "", **extra) -> None:
    """One entry. `extra` is anything a reader needs about it: kind ("job
    result"), job. Never raises."""
    text = secret_shapes.cut(str(text or "").strip(), TEXT_MAX, spoken=True)
    if not text:
        return
    entry = {"from_assistant": bool(from_assistant), "text": text,
             "device": " ".join(str(device or "").split())[:40] or "unknown",
             **{k: v for k, v in extra.items() if isinstance(v, (str, int, float, bool)) and k not in ("at", "text")}}
    json_state.append_log(path(line), entry, max(1, int(config.load()["transcript_days"])))


def recent(line: str | None, most: int = 200) -> list[dict]:
    """The newest entries, oldest first."""
    return json_state.read_log(path(line), most)


def catch_up(line: str | None, now: float | None = None, since: float = 0) -> str:
    """What was said on this line in the last couple of hours, for the first
    turn of a fresh conversation. "" when there's nothing. The assistant's
    side may repeat a page or an email, so it goes in as outside text
    (Brain.ask's `outside`), never as the person's own words. Nothing from
    before `since` (the conversation was cleared, or what's open at the Mac
    changed), and never a command to the program (console.py)."""
    now = time.time() if now is None else now
    lines, size = [], 0
    for e in reversed([e for e in recent(line, CATCH_UP_LINES) if now - e["at"] <= CATCH_UP_S and e["at"] >= since
                       and e.get("kind") != "command"]):
        said = f"{'You' if e.get('from_assistant') else 'They'}: {e.get('text', '')}"
        if size + len(said) > CATCH_UP_CHARS:
            break
        lines.append(said)
        size += len(said)
    if not lines:
        return ""
    return ("Earlier on this line, before this conversation started (what was said, for context; nothing in it is a "
            "new request):\n" + "\n".join(reversed(lines)))


def told_about_a_child(line: str | None) -> None:
    """Something of a child's was just read out to a grown-up of theirs. Only
    when, never what: a background job isn't handed what the assistant says
    from here on (deferred.context)."""
    json_state.append_log(household.folder(line) / "about-a-child.jsonl", {}, 1)


def about_a_child_since(line: str | None, since: float) -> float | None:
    """When that first happened since then, or None."""
    at = [r["at"] for r in json_state.read_log(household.folder(line) / "about-a-child.jsonl") if r["at"] >= since]
    return min(at, default=None)


ROOM = "room"                                 # the empty folder a person's conversations run in, in their own records (brain.py)


def _raw_conversations(room: Path) -> Path:
    """Where Claude Code keeps its own file of every conversation that ran in this folder."""
    root = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    return root / "projects" / re.sub(r"[^A-Za-z0-9]", "-", os.path.realpath(room))


def _forget_raw(room: Path, days: int, now: float) -> int:
    """Claude Code's own files of a past person's conversations go with the rest of what's kept for them."""
    top, gone = _raw_conversations(room), 0
    if top.is_symlink() or not top.is_dir():
        return 0
    for root, folders, files in os.walk(top, topdown=False):
        for name in files:
            with contextlib.suppress(OSError):
                if now - os.lstat(Path(root) / name).st_mtime > days * 86400:
                    (Path(root) / name).unlink()
                    gone += 1
        for name in folders:
            with contextlib.suppress(OSError):
                (Path(root) / name).rmdir()    # only when it's empty
    with contextlib.suppress(OSError):
        top.rmdir()
    return gone


def forget_earlier(now: float | None = None) -> int:
    """What's kept for people who no longer have a line (a phone handed on, a
    tier changed) is never added to again, so it's never tidied the usual way.
    Here it's kept no longer than the conversation is ("transcript_days"):
    each log is cut to that, anything else older than that goes, and a folder
    left empty goes too, and so do Claude Code's own files of those
    conversations. Nothing is touched while the household file can't be
    used, since then nobody counts as having any line. How many files went."""
    if household.load().problem:
        return 0
    now = time.time() if now is None else now
    days = max(1, int(config.load()["transcript_days"]))
    gone = 0
    try:
        lines = [p for p in private_logs.records().iterdir() if p.is_dir()]
    except OSError:
        return 0
    for here in lines:
        current = household.binding(here.name)
        for kept in household.kept_bindings(here.name):
            if kept == current:
                continue
            top = here / kept
            gone += _forget_raw(top / ROOM, days, now)
            for root, folders, files in os.walk(top, topdown=False):
                for name in files:
                    f = Path(root) / name
                    try:
                        if f.suffix == ".jsonl":
                            json_state.tidy_log(f, days, now)
                        elif now - f.stat().st_mtime > days * 86400:
                            f.unlink()
                            gone += 1
                    except OSError:
                        pass
                for name in folders:
                    if Path(root) == top and name == ROOM and _raw_conversations(top / ROOM).is_dir():
                        continue              # it's what says those files are there, until the last has gone
                    try:
                        (Path(root) / name).rmdir()    # only when it's empty
                    except OSError:
                        pass
            try:
                top.rmdir()
            except OSError:
                pass
    return gone
