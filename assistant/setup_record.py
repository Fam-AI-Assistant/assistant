# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What was put on this Mac, written down as it's put there.

Everything the installer, the orb's builder and setup add outside this folder
or beside it gets one line here: folders, apps, tools, the programs macOS is
set to start, the notes folder, the owner's saved keys and what's in the
Keychain (their names, never what they hold), and where its backups go. It's for taking the assistant off
again, or mending it, without guessing, and for leaving alone whatever was
there before it.

It's a list nobody could make again, so it's kept twice (json_state.py). Not
being able to write it never stops an install: it's said, and the install goes
on. Nothing here is a password, and nothing but Python's own library is used,
since this runs before any package is installed.

    python -m assistant.setup_record      what's been added, and what was here before
"""
from __future__ import annotations

import contextlib
import fcntl
import os
import shutil
import sys
import time
from pathlib import Path

from assistant import json_state, private_logs
from assistant.config import REPO

KINDS = {"folder": "Folders", "app": "Apps", "tool": "Tools", "service": "Started by macOS",
         "keychain": "In the Keychain", "key": "Saved keys, by name", "elsewhere": "Kept somewhere else"}
# Tools the assistant uses or might be taken for having brought.
OTHERS = {"Claude Code": "claude", "GitHub's own tool": "gh", "uv": "uv", "Homebrew": "brew"}


def _path() -> Path:
    return private_logs.HOME / "added.json"


@contextlib.contextmanager
def _alone():
    private_logs.owner_only(private_logs.HOME)
    with open(os.open(private_logs.HOME / "added.lock", os.O_RDWR | os.O_CREAT, 0o600), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _change(what) -> bool:
    try:
        with _alone():
            before = json_state.load_list(_path())
            after = what([dict(e) for e in before])
            if after != before:
                json_state.save_list(_path(), after)
        return True
    except OSError as e:
        print(f"(What was added to this Mac couldn't be written down: {type(e).__name__}.)")
        return False


def _is(entry: dict, kind: str, name: str) -> bool:
    return entry.get("kind") == kind and entry.get("name") == name


def note(kind: str, name: str, what: str, before: bool = False) -> bool:
    """One thing on this Mac: what it is, in words for the owner. `before`: it
    was here already, so it isn't the assistant's to take off. The first time
    it was written down is kept."""
    if kind not in KINDS:
        raise ValueError(f"{kind} isn't a kind of thing that's kept here")

    def change(entries):
        for e in entries:
            if _is(e, kind, name):
                e["what"] = what
                return entries
        return [*entries, {"kind": kind, "name": name, "what": what, "before": bool(before),
                           "when": time.strftime("%Y-%m-%d %H:%M")}]
    return _change(change)


def gone(kind: str, name: str) -> bool:
    """It was taken off again."""
    return _change(lambda entries: [e for e in entries if not _is(e, kind, name)])


def added() -> list[dict]:
    """Everything written down. Raises json_state.Unreadable if it can't be read."""
    with _alone():
        return json_state.load_list(_path())


def _installed() -> None:
    """What install.sh brings. What was here before is looked at once, the
    first time, or the assistant's own would be taken for it later."""
    try:
        first = not added()
    except OSError:
        first = False
    if first:
        # The installer puts the usual places on the PATH before it runs this.
        for name, command in OTHERS.items():
            where = shutil.which(command)
            if where:
                note("tool", name, f"at {where}", before=True)
    note("folder", "the program", f"{REPO}: this folder, with its own Python and packages (.venv) and the tools that "
         "brought them (.tools)")
    note("folder", "its own things", f"{private_logs.HOME}: settings, saved keys, records, the speech models and "
         "what the orb is made from")


def describe() -> list[str]:
    try:
        entries = added()
    except OSError:
        return ["The list of what was added to this Mac can't be read."]
    if not entries:
        return ["Nothing has been written down yet."]
    out = ["Added to this Mac:"]
    for kind, called in KINDS.items():
        out += [f"  {called}: {e['name']} ({e['what']}; {e['when']})" for e in entries
                if e.get("kind") == kind and not e.get("before")]
    was = [e for e in entries if e.get("before")]
    if was:
        out += ["Here before it, so leave these: " + "; ".join(f"{e['name']}, {e['what']}" for e in was) + "."]
    return out


def main(argv: list[str]) -> int:
    if argv == ["installed"]:                 # install.sh
        _installed()
        return 0
    if argv:
        print(__doc__.split("\n\n")[-1])
        return 2
    print("\n".join(describe()))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
