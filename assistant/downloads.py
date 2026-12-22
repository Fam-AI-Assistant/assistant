# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Bringing one file down from the internet, kept only if it's exactly the file
it should be.

Every big thing the assistant downloads for itself (Electron for the orb, the
speech models) is named in this repo with its checksum, and comes through
here. Python's packages are checked the same way by uv, from requirements.txt,
and uv itself by install.sh.

A download that's cut off is picked up from where it stopped. Nothing but
Python's own library is used: this runs before any package is installed.
"""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import http.client
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

from assistant import private_logs

BLOCK = 1 << 20
WAIT_S = 60
TRIES = 4


class Failed(Exception):
    """Why there's no file, in words that follow its name."""


def sha256(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _more(url: str, part: Path, most: int) -> None:
    """Brings what's still missing of `part`."""
    have = part.stat().st_size if part.exists() else 0
    ask = urllib.request.Request(url, headers={"Range": f"bytes={have}-"} if have else {})
    with urllib.request.urlopen(ask, timeout=WAIT_S) as there:
        on = bool(have) and getattr(there, "status", 200) == 206     # else it's sending the whole file again
        size = have if on else 0
        how = os.O_WRONLY | os.O_CREAT | (os.O_APPEND if on else os.O_TRUNC)
        with open(os.open(part, how, 0o600), "wb") as out:
            while block := there.read(BLOCK):
                size += len(block)
                if size > most:
                    raise Failed("was far bigger than it should be, so it wasn't used")
                out.write(block)
        if getattr(there, "length", 0):       # what it said it would send and didn't
            raise OSError("cut off")


@contextlib.contextmanager
def _alone(folder: Path):
    """One download into a folder at a time, across programs: two writing the
    same half-finished file would spoil it for both."""
    at = os.open(folder, os.O_RDONLY)
    try:
        fcntl.flock(at, fcntl.LOCK_EX)
        yield
    finally:
        os.close(at)


def fetch(url: str, checksum: str, to: Path, most: int, sleep=None) -> Path:
    """`url`, saved as `to` once its checksum is right. Raises Failed and leaves
    whatever was at `to` alone."""
    with _alone(private_logs.owner_only(to.parent)):
        if to.exists() and sha256(to) == checksum:      # somebody else was just bringing it
            return to
        return _fetch(url, checksum, to, most, sleep or time.sleep)


def _fetch(url: str, checksum: str, to: Path, most: int, sleep) -> Path:
    part = to.with_name(f".{to.name}.{checksum[:12]}.part")
    try:
        for attempt in range(TRIES):
            try:
                _more(url, part, most)
                break
            except urllib.error.HTTPError as e:
                if e.code == 416:             # there's nothing after what's here already
                    break
                if e.code < 500 and e.code != 429 or attempt == TRIES - 1:
                    raise
            except (OSError, http.client.HTTPException):
                if attempt == TRIES - 1:
                    raise
            sleep(2 ** attempt)
        if sha256(part) != checksum:
            raise Failed("didn't come down as the file it should be, so it wasn't used. Try again later")
        os.replace(part, to)
    except Failed:
        part.unlink(missing_ok=True)
        raise
    except (OSError, http.client.HTTPException) as e:      # what's here so far stays, to go on from
        why = f"error {e.code}" if isinstance(e, urllib.error.HTTPError) else type(e).__name__
        raise Failed(f"couldn't be downloaded ({why}). Check the internet and the space left on this Mac, "
                     "and try again") from None
    return to
