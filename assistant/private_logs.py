# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Files only the Mac's owner can open.

Everything the assistant keeps (logs, records, settings, secrets) lives under
one folder, HOME: never in this repo, and never in the notes. HOME at 0700 is
the wall: no other login on this Mac can open anything inside it, whatever
mode a file was made with. Files are 0600 as well, in case the folder is ever
opened up. An administrator of the Mac can still get past both.
"""
from __future__ import annotations

import fcntl
import os
import stat
from pathlib import Path

# ASSISTANT_HOME moves it, for tests and for a second assistant on one Mac.
HOME = Path(os.environ.get("ASSISTANT_HOME") or Path.home() / ".assistant")
OPEN = stat.S_IRWXG | stat.S_IRWXO


def records() -> Path:
    """Where each line's own records are kept (household.folder). Anything
    json_state writes in here has whatever looks like a password or key blanked
    first, whoever wrote it."""
    return HOME / "lines"


def owner_only(folder: Path | str) -> Path:
    """Makes the folder if it's missing and closes it to everyone else, and
    every folder above it up to HOME. Raises if one is a link or someone
    else's: nothing private goes there."""
    folder = Path(folder)
    way = [folder]
    if HOME in folder.parents:
        way += folder.parents[:folder.parents.index(HOME) + 1]
    for f in reversed(way):
        f.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        f.mkdir(mode=0o700, exist_ok=True)
        st = os.lstat(f)
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.geteuid():
            raise PermissionError(f"{f.name} isn't this account's own folder")
        if stat.S_IMODE(st.st_mode) != 0o700:
            os.chmod(f, 0o700)
    return folder


def _onto_the_disk(fd: int) -> None:
    """Past the drive's own memory too, which fsync alone doesn't promise on a Mac."""
    try:
        fcntl.fcntl(fd, fcntl.F_FULLFSYNC)
    except OSError:                           # some outside drives can't
        os.fsync(fd)


def write_bytes(path: Path | str, data: bytes) -> None:
    """The whole file or none of it, 0600 from its first byte, and on the disk
    before it takes the old one's place."""
    path = Path(path)
    owner_only(path.parent)
    tmp = path.with_name(f".{path.name}.{os.urandom(6).hex()}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            _onto_the_disk(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def write(path: Path | str, text: str) -> None:
    write_bytes(path, text.encode("utf-8"))


def append(path: Path | str, line: str) -> None:
    """One more line on a log."""
    path = Path(path)
    owner_only(path.parent)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as f:
        f.write(line.rstrip("\n") + "\n")


def make(path: Path | str) -> None:
    """An empty file if there's none, closed either way: for what something else writes to."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        os.fchmod(fd, 0o600)
    finally:
        os.close(fd)


def is_private(path: Path | str) -> bool:
    """A plain file or folder of ours that nobody else has any access to."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return not stat.S_ISLNK(st.st_mode) and st.st_uid == os.geteuid() and not st.st_mode & OPEN


def open_entries(folder: Path | str) -> list[Path]:
    """Everything inside that another account has some access to. Links are
    left out: changing one changes whatever it points at."""
    found = []
    for at, folders, files in os.walk(folder):
        for name in folders + files:
            p = Path(at) / name
            try:
                mode = os.lstat(p).st_mode
            except OSError:
                continue
            if not stat.S_ISLNK(mode) and mode & OPEN:
                found.append(p)
    return found


def tighten(folder: Path | str) -> int:
    """Closes the folder and everything in it. Returns how many it changed."""
    owner_only(folder)
    changed = 0
    for p in open_entries(folder):
        try:
            os.chmod(p, stat.S_IMODE(os.lstat(p).st_mode) & ~OPEN)
            changed += 1
        except OSError:
            pass
    return changed
