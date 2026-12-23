# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The briefing's "Your list": the owner's own priorities note and the background jobs, read fresh each morning.

  their list   the top-level items of the note the settings name
               ("morning" "priorities_note", a note in the notes folder),
               ticked-off ones left out, each cut to its first few words
  jobs         this line's background jobs running, waiting or paused, by
               their short names

Written by code from what's there, no model: nothing here hands Claude Code
a string, and the note is read as text, never followed. The note could hold
words a job wrote after reading the web, so the briefing marks this part as
somebody else's words when it's read back.

Only the owner's own lines get this part, and the Mac while their notes are
open there (morning_briefing.compose), and the note has to be inside the notes folder: a name reaching outside it, a link
out of it, or anything but a text note is never opened.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

from assistant import canvas, config, deferred, job_names

MOST_ITEMS = 8
MOST_WORDS = 16
MOST_BYTES = 200_000
_ITEM = re.compile(r"^(?:[-*+]|\d{1,2}[.)])\s+(?:\[( |x|X)\]\s+)?(.+)$")
_HEAD = re.compile(r"^#{1,6}\s")


def note_path(cfg: dict | None = None) -> Path | None:
    """The priorities note, if one is named and it's a text note inside the notes folder."""
    cfg = cfg if cfg is not None else config.load()
    name = str((cfg.get("morning") or {}).get("priorities_note") or "").strip()
    if not name or "\0" in name or os.path.isabs(name) or not name.endswith((".md", ".txt")):
        return None
    root = Path(config.CFG["agent_dir"]).resolve()
    path = (root / name).resolve()
    if root not in path.parents or any(part.startswith(".") for part in path.relative_to(root).parts):
        return None
    return path


def list_items(cfg: dict | None = None) -> list[str] | None:
    """Their list's open top-level items, first words only; None when there's
    no note to read (none named, or it can't be)."""
    path = note_path(cfg)
    try:
        if path is None or not path.is_file() or path.stat().st_size > MOST_BYTES:
            return None
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    out, fenced = [], False
    rows = text.splitlines()
    if rows and rows[0].strip() == "---":     # the note's properties block isn't the list
        end = next((i for i, r in enumerate(rows[1:], 1) if r.strip() in ("---", "...")), None)
        rows = rows[end + 1:] if end else rows
    for raw in rows:
        if raw.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
            continue
        if fenced or raw[:1].isspace() or _HEAD.match(raw):
            continue                          # only the top level, never inside a code block
        m = _ITEM.match(raw.strip())
        if not m or (m.group(1) or "").lower() == "x":
            continue
        words = canvas.clean(m.group(2), 400).split()
        if not words:
            continue
        said = " ".join(words[:MOST_WORDS]) + ("\u2026" if len(words) > MOST_WORDS else "")
        out.append(said)
        if len(out) >= MOST_ITEMS:
            break
    return out


def job_lines(line: str | None) -> list[str]:
    """This line's background work right now, by name."""
    how = {deferred.RUNNING: "running now", deferred.WAITING: "waiting its turn",
           deferred.PAUSED: "paused until the plan resets"}
    try:
        mine = [j for j in deferred.jobs(line) if j.get("state") in how]
    except Exception:
        return ["The background job list can't be read right now."]
    return [f"{job_names.label(j)}: {how[j['state']]}" for j in mine[:6]] + \
        ([f"And {len(mine) - 6} more."] if len(mine) > 6 else [])
