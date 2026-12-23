# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Where passwords, keys and tokens are kept, and the only code that opens them.

One owner-only file each, in HOME/secrets. Why not the Keychain: changing an
item there can make macOS ask for the login password. If nobody is at the Mac
the question waits unseen, and macOS may lock the whole Keychain. No phone's
key is here at all: it stays in the phone (devices.py).

Nothing here is ever printed, logged or put in front of the model.
"""
from __future__ import annotations

import re

from assistant import private_logs

_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,59}")


def _named(name: str) -> str:
    if not _NAME.fullmatch(name or ""):
        raise ValueError("a secret's name is small letters, digits and dashes")
    return name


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
