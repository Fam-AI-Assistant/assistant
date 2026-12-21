# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Small JSON files: settings, switches, and lists nobody can afford to lose.

read/write are for things that can be made again. load_list/save_list are for
the ones that can't (reminders, messages): a file that won't open is never
taken for an empty one, because the next save would make that true.

Anything written into a line's own records (private_logs.records: the
conversation, jobs, notices, the timeline, saved sessions) goes through the
one blanking first (secret_shapes.scrub), whoever wrote it, so nothing that
looks like a password or key is kept there. Writers that cut text short blank
it before they cut.
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import math
import os
import time
from pathlib import Path
from typing import Any

from assistant import private_logs, secret_shapes


def strict(text: str) -> Any:
    """JSON with nothing odd in it. ValueError for a name given twice, where the
    second would quietly win, and for a number that isn't one."""
    def once(pairs):
        d = dict(pairs)
        if len(d) != len(pairs):
            raise ValueError("the same name is in it twice")
        return d

    def number(t):
        n = float(t)
        if not math.isfinite(n):
            raise ValueError("a number in it isn't one")
        return n
    return json.loads(text, object_pairs_hook=once, parse_float=number, parse_constant=number)


def read(path: Path | str, default: Any) -> Any:
    """What's in the file, or `default` if it's missing or makes no sense."""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return default


def _kept(path: Path | str, data: Any) -> Any:
    """What may be kept at this path: blanked if it's in a line's records."""
    root = os.path.realpath(private_logs.records())
    here = os.path.realpath(path)
    return secret_shapes.scrub(data) if here.startswith(root + os.sep) else data


def write(path: Path | str, data: Any) -> Any:
    """Saves it, and gives back what was saved."""
    data = _kept(path, data)
    private_logs.write(path, json.dumps(data, indent=1, ensure_ascii=False))
    return data


class Unreadable(OSError):
    """The list is there, or was, and can't be used. Never means empty."""


_BAD = object()
DAMAGED_KEPT = 3


def _parse(raw: bytes) -> Any:
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        return _BAD
    return data if isinstance(data, list) and all(isinstance(r, dict) for r in data) else _BAD


def _bytes(path: Path) -> bytes:
    """A missing file says so; any other trouble gets one more try."""
    try:
        return path.read_bytes()
    except FileNotFoundError:
        raise
    except OSError:
        time.sleep(0.05)
        return path.read_bytes()


def load_list(path: Path | str) -> list[dict]:
    """The list, or the last good copy put back in its place if the file is
    damaged or gone. A list that never existed is empty. Anything else raises
    Unreadable and changes nothing. Hold the list's own lock around a load and
    the save that follows it."""
    path = Path(path)
    spare = _spare(path)
    raw = None
    try:
        raw = _bytes(path)
    except FileNotFoundError:
        pass
    except OSError as e:
        _note(path, "unreadable", type(e).__name__)
        raise Unreadable(f"{path.name} can't be read") from e
    data = _BAD if raw is None else _parse(raw)
    if data is not _BAD:
        with contextlib.suppress(OSError):    # no spare today is no reason to stop
            if not spare.exists() or spare.read_bytes() != raw:
                private_logs.write_bytes(spare, raw)
        if (trouble(path) or {}).get("state") == "unreadable":
            settled(path)
        return data

    if raw is None and not _keep(path).exists():
        return []                             # nothing was ever saved here
    why = "missing" if raw is None else "damaged"
    kept = _BAD
    with contextlib.suppress(OSError):
        kept = _parse(_bytes(spare))
    if kept is _BAD:
        _note(path, "unreadable", why)
        raise Unreadable(f"{path.name} is {why} and there's no good copy of it")
    try:
        if raw is not None:
            _keep_damaged(path, raw)
        save_list(path, kept)
    except OSError as e:
        _note(path, "unreadable", type(e).__name__)
        raise Unreadable(f"{path.name} couldn't be put back") from e
    _note(path, "restored", why)
    return kept


def save_list(path: Path | str, data: list[dict]) -> None:
    """Saves it twice: the list, and the copy that stands in if it's lost."""
    path = Path(path)
    raw = json.dumps(_kept(path, data), ensure_ascii=False).encode("utf-8")
    private_logs.write_bytes(path, raw)
    private_logs.write_bytes(_spare(path), raw)


def _keep(path: Path) -> Path:
    return path.parent / "keep" / path.name


def _spare(path: Path) -> Path:
    return _keep(path) / "last-good"


def _keep_damaged(path: Path, raw: bytes) -> None:
    """The broken file itself, in case someone can mend it by hand."""
    private_logs.write_bytes(_keep(path) / f"damaged-{time.time_ns():020d}", raw)
    for old in sorted(_keep(path).glob("damaged-*"))[:-DAMAGED_KEPT]:
        old.unlink(missing_ok=True)


# ---- what went wrong with a list, for whoever tells the owner. Never what's in it.

def trouble(path: Path | str) -> dict | None:
    """{"at", "state", "why"}, plus "told" once the owner has heard."""
    found = read(_keep(Path(path)) / "trouble.json", None)
    return found if isinstance(found, dict) else None


def _note(path: Path, state: str, why: str) -> None:
    if state == "unreadable" == (trouble(path) or {}).get("state"):
        return                                # keep when it started, and whether it's been said
    with contextlib.suppress(OSError):
        write(_keep(path) / "trouble.json", {"at": time.time(), "state": state, "why": why})


def told(path: Path | str) -> None:
    note = trouble(path)
    if note:
        write(_keep(Path(path)) / "trouble.json", {**note, "told": time.time()})


def settled(path: Path | str) -> None:
    (_keep(Path(path)) / "trouble.json").unlink(missing_ok=True)


# ---- logs of small records, one to a line

def append_log(path: Path | str, record: dict, days: int) -> None:
    """Adds a record with its time, and drops the ones older than `days`.
    One writer at a time, across programs, so a tidy-up never loses a record
    being added. Never raises: a log that can't be kept is no reason to stop."""
    path, now = Path(path), time.time()
    try:
        # Rounded down, never up: a record must never look newer than it is
        # (the Mac's conversation leaves out what was said before a change).
        line = json.dumps({"at": math.floor(now * 10) / 10, **_kept(path, record)}, ensure_ascii=False)
        private_logs.owner_only(path.parent)
        held = path.with_name(f".{path.name}-writer")
        with open(os.open(held, os.O_RDWR | os.O_CREAT, 0o600), "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            private_logs.append(path, line)
            first = read_log(path, 1, newest=False)
            if first and now - first[0]["at"] > (days + 1) * 86400:      # tidied about once a day
                keep = [r for r in read_log(path) if now - r["at"] <= days * 86400]
                private_logs.write(path, "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in keep))
    except (OSError, ValueError, TypeError) as e:
        from assistant.vlog import log
        log(f"[records] {path.name} wasn't written ({type(e).__name__})")


def tidy_log(path: Path | str, days: int, now: float | None = None) -> None:
    """Drops a log's records older than `days`, for a log nothing adds to any
    more (append_log tidies the others as it goes); an emptied log goes."""
    path, now = Path(path), time.time() if now is None else now
    if not path.exists():
        return
    try:
        held = path.with_name(f".{path.name}-writer")
        with open(os.open(held, os.O_RDWR | os.O_CREAT, 0o600), "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            records = read_log(path)
            keep = [r for r in records if now - r["at"] <= days * 86400]
            if not keep:
                path.unlink(missing_ok=True)
            elif len(keep) != len(records):
                private_logs.write(path, "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in keep))
        if not path.exists():
            held.unlink(missing_ok=True)
    except (OSError, ValueError, TypeError) as e:
        from assistant.vlog import log
        log(f"[records] {path.name} wasn't tidied ({type(e).__name__})")


def read_log(path: Path | str, most: int = 0, newest: bool = True) -> list[dict]:
    """The records, oldest first. `most` keeps only that many of the newest (or
    the oldest). Lines that make no sense are left out."""
    out = []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                with contextlib.suppress(ValueError, RecursionError):
                    r = json.loads(line)
                    if isinstance(r, dict) and isinstance(r.get("at"), (int, float)):
                        out.append(r)
                        if most and not newest and len(out) == most:
                            return out
    except OSError:
        return []
    return out[-most:] if most else out
