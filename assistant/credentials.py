# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Where passwords, keys and tokens are kept, and the only code that opens them.

Two places, on purpose:
  the Keychain       each phone line's token, read once when the line starts
  HOME/secrets       everything else, one owner-only file each

Why not the Keychain for all of it: changing an item there can make macOS ask
for the login password. If nobody is at the Mac the question waits unseen, and
macOS may lock the whole Keychain. So an item is only ever made new or deleted,
and never while the Keychain isn't answering.

Nothing here is ever printed, logged or put in front of the model.
"""
from __future__ import annotations

import hashlib
import re
import subprocess
import threading

from assistant import private_logs

SECURITY = "/usr/bin/security"                # by full path: nothing earlier on the PATH stands in for it
WAIT_S = 5
_GONE = 44                                    # its exit code for "no such item"
_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,59}")
_writing = threading.Lock()


def _named(name: str) -> str:
    if not _NAME.fullmatch(name or ""):
        raise ValueError("a secret's name is small letters, digits and dashes")
    return name


# ---- owner-only files -------------------------------------------------------------------

def _file(name: str):
    return private_logs.HOME / "secrets" / _named(name)


def get(name: str) -> str:
    """The secret, or "" if it was never saved. One that other accounts could
    open isn't used: PermissionError."""
    f = _file(name)
    if not f.exists():
        return ""
    if not private_logs.is_private(f):
        raise PermissionError(f"the saved {name} can be opened by other accounts on this Mac")
    return f.read_text(encoding="utf-8").strip()


def put(name: str, value: str) -> None:
    if not value.strip():
        raise ValueError("there's nothing to save")
    private_logs.write(_file(name), value.strip() + "\n")


def forget(name: str) -> None:
    _file(name).unlink(missing_ok=True)


# ---- the Keychain -----------------------------------------------------------------------

class KeychainStuck(OSError):
    """It's locked, or waiting on a question nobody can see. The item may well
    be there: never take this for a missing one."""


def _security(*args: str, typed: str | None = None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run([SECURITY, *args], input=typed, capture_output=True, text=True, timeout=WAIT_S)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise KeychainStuck(f"the Keychain isn't answering ({type(e).__name__})") from None


def _item(name: str) -> list[str]:
    """Two assistants on one Mac keep different folders, so different items."""
    which = hashlib.sha256(str(private_logs.HOME.resolve()).encode()).hexdigest()[:8]
    return ["-s", f"assistant-{which}-line-{_named(name)}", "-a", "assistant"]


def keychain_get(name: str) -> str | None:
    """The item's value, or None if there isn't one. Raises KeychainStuck."""
    r = _security("find-generic-password", *_item(name), "-w")
    if r.returncode == 0:
        return r.stdout.rstrip("\n")
    if r.returncode == _GONE:
        return None
    raise KeychainStuck(f"the Keychain isn't answering (security said {r.returncode})")


def keychain_add(name: str, value: str) -> bool:
    """Makes a new item. False if there's one already, which stays as it is.
    The value goes in on standard input: a command's own words can be seen by
    every program on the Mac."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{19,199}", value or ""):
        raise ValueError("a line's token is 20 to 200 letters and digits, with dashes after the first")
    with _writing:
        if keychain_get(name) is not None:
            return False
        words = " ".join(["add-generic-password", *_item(name), "-T", SECURITY, "-w", value])
        _security("-i", typed=words + "\n")
        if keychain_get(name) != value:       # `security -i` says 0 whatever happened
            raise KeychainStuck("the Keychain didn't keep the new item")
        return True


def keychain_delete(name: str) -> None:
    with _writing:
        if keychain_get(name) is None:
            return
        _security("delete-generic-password", *_item(name))
        if keychain_get(name) is not None:
            raise KeychainStuck("the Keychain didn't delete the item")
