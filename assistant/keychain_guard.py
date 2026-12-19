# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Stops the assistant's own shell from touching the Mac's Keychain.

Most things macOS's `security` command does can bring up a box asking for the
login password, and a box nobody answers can lock the Keychain for everything
(see credentials.py). Reading an item would also put a secret in front of the
model. So a shell command gets none of it: only credentials.py, in code, opens
the Keychain.

This reads the command's text. It stops accidents and the obvious ways round,
not somebody set on hiding the word. What a conversation may run at all is
decided elsewhere, by what its line may do (household.py).
"""
from __future__ import annotations

import re

_TOOL = r"""(?:[\w./~-]{0,200}/)?\\?security"""
# Where a command starts, with the settings and helpers that can come before it.
_START = (r"""(?:^|[\n;&|(`{!])[ \t]*(?:\w{1,60}=\S{0,200}[ \t]+){0,9}"""
          r"""(?:(?:[\w./]{0,60}/)?(?:sudo|env|xargs|timeout|nice|nohup|command|exec|time|if|while|until|then|do|else)"""
          r"""\b[^\n;&|]{0,200}?[ \t])?""")
_REFUSED = [re.compile(rx, re.I) for rx in (
    _START + _TOOL + r"""(?=\s|$|[;&|<>)`])""",
    # Inside quotes, or handed over in pieces: the name and then something only it takes.
    r"""(?<![\w.-])""" + _TOOL + r"""["']?[\s,]{1,20}["']?(?:-\w|\$|import\b|export\b|error\b|leaks\b|"""
    r"""(?:add|find|delete|set|create|lock|unlock|dump|list|default|login|show|verify|remove|get|authorize|"""
    r"""trust|requirement|smartcards?|user|install|execute|translocate)[a-z]*-)""",
    r"""/usr/bin/security\b""",
    r"""Library/Keychains|\.keychain(?:-db)?\b""",
    r"""\bSecKeychain|\bSecItem(?:Add|Update|Delete|CopyMatching)|\b(?:import|from)\s+keyring\b|\bkeyring\s+[gsd]et\b""",
    r"""credential-osxkeychain|\bgit\b[^\n;&|]{0,100}\bcredential\b""",
)]

WHY = ("The Keychain is closed to the shell: a change there can bring up a password box nobody sees and lock "
       "out every line, and a read would show a secret. If something needs a saved key, say which one, and "
       "the owner can put it in from setup.")


def refuses(command: str) -> bool:
    text = str(command or "").replace("\\\n", " ")
    return any(rx.search(text) for rx in _REFUSED)


def check(given: dict) -> str | None:
    """Why a tool call is refused, or None. Any tool that's handed a command,
    whatever the tool is called."""
    return WHY if refuses(given.get("command", "")) else None


async def before_tool(call: dict, _id, _context) -> dict:
    """The hook every conversation carries, so it holds whether or not the
    assistant asks first. If the check itself fails, the command doesn't run."""
    try:
        why = check(call["tool_input"])
    except Exception:
        why = WHY
    if not why:
        return {}
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": why}}
