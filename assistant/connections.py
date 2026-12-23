# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Whether the owner's mail and calendar are connected.

The assistant doesn't sign in to Google itself and keeps no Google password or
key. The owner's Gmail and Google Calendar reach it through the owner's own
Claude account: they connect them once at claude.ai (Settings, then
Connectors), signed in with their own Google account, and Claude Code on this
Mac, signed in to that same Claude account, brings them along. Where they can
then be used is decided elsewhere: the owner's own line, and the Mac only as
far as the owner opened them there (household.py, lockdown.py).

This only looks. It starts a Claude Code of its own with no tools, set up the
way the Mac's conversation is (the notes folder, and only that folder's own
settings), asks it which connectors came up, and closes it. Nothing is said
to any model and nothing is read from the mail or calendar.

  python -m assistant.connections     says whether each is connected
"""
from __future__ import annotations

import asyncio
import contextlib
import os
import sys
import time

from assistant import config, private_logs, setup_engine

# What Claude Code calls them, and what we call them.
NAMES = {"mail": "claude.ai Gmail", "calendar": "claude.ai Google Calendar"}
CONNECTED, NOT_CONNECTED, SIGN_IN, SWITCHED_OFF, BROKEN, SLOW, UNKNOWN = (
    "connected", "not connected", "needs signing in again", "switched off", "not answering", "still starting",
    "couldn't check")
SAID = {
    CONNECTED: "connected",
    NOT_CONNECTED: "not connected to your Claude account",
    SIGN_IN: "connected, but Google wants you to sign in to it again",
    SWITCHED_OFF: "connected to your Claude account, but switched off in Claude Code on this Mac (in Terminal, "
                  "in your notes folder, type claude, then /mcp, and turn it back on)",
    BROKEN: "connected, but not answering right now",
    SLOW: "still starting (try the check again)",
    UNKNOWN: "couldn't be checked",
}
HOW = ("To connect them: in a web browser, sign in at claude.ai with the same Claude account Claude Code uses on this "
       "Mac, open Settings, then Connectors, and connect Gmail and Google Calendar, signing in with your own Google "
       "account when Google asks. Nothing of yours goes anywhere but your own Claude account.")
CONNECT_S = 30
WAIT_S = 20                                   # the account's connectors usually come up in a second or two
_FINAL = {"connected": CONNECTED, "needs-auth": SIGN_IN, "failed": BROKEN, "disabled": SWITCHED_OFF}


def _client(cli: str, notes: str):
    from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient

    from assistant import brain
    for name in brain.NOT_THE_PLAN:           # the owner's plan and account, never a key's
        os.environ.pop(name, None)
    # Where and how the Mac's conversation starts (brain._options), so a connector switched off for the notes
    # folder shows here as it would there. No tools and no servers of ours; with no prompt, no hook runs.
    if not os.path.isdir(notes):
        notes = str(private_logs.HOME / "connections")
        os.makedirs(notes, mode=0o700, exist_ok=True)
    return ClaudeSDKClient(ClaudeAgentOptions(
        cli_path=cli, cwd=notes, tools=[], setting_sources=["project"], strict_mcp_config=False, mcp_servers={},
        env=dict(brain.ENV)))


def _read(status) -> dict[str, str]:
    """{"claude.ai Gmail": "connected", ...} from Claude Code's answer."""
    servers = status.get("mcpServers") if isinstance(status, dict) else None
    return {str(s.get("name")): str(s.get("status")) for s in servers or [] if isinstance(s, dict)}


async def _check(wait_s: float, now=time.monotonic) -> dict[str, str]:
    cfg = config.load()
    if not cfg["cli_path"] or not os.path.exists(cfg["cli_path"]):
        return dict.fromkeys(NAMES, UNKNOWN)
    client = _client(cfg["cli_path"], cfg["agent_dir"])
    try:                                      # connecting too: one that fails or hangs partway is still closed
        await asyncio.wait_for(client.connect(), CONNECT_S)
        end, seen = now() + wait_s, {}
        while True:
            seen = _read(await asyncio.wait_for(client.get_mcp_status(), 10))
            # Done once both have a final answer. The account's other connectors come up at about the same
            # time, so when some have and neither of ours is among them, they aren't connected.
            settled = [_FINAL.get(seen.get(n, "")) for n in NAMES.values()]
            others_up = any(v != "pending" for k, v in seen.items() if k.startswith("claude.ai "))
            if all(settled) or others_up and all(s or n not in seen for s, n in zip(settled, NAMES.values())):
                break
            if now() >= end:
                break
            await asyncio.sleep(1)
        out = {}
        for what, name in NAMES.items():
            got = seen.get(name)
            out[what] = _FINAL.get(got or "", NOT_CONNECTED if got is None else SLOW)
        return out
    finally:
        with contextlib.suppress(Exception):
            await asyncio.wait_for(client.disconnect(), 10)


def check(wait_s: float = WAIT_S) -> dict[str, str]:
    """{"mail": ..., "calendar": ...}, each one of CONNECTED, NOT_CONNECTED,
    SIGN_IN, SWITCHED_OFF, BROKEN, SLOW or UNKNOWN. Never raises."""
    try:
        return asyncio.run(_check(wait_s))
    except Exception:
        return dict.fromkeys(NAMES, UNKNOWN)


def describe(got: dict[str, str], which=tuple(NAMES)) -> list[str]:
    return [f"Your {what}: {SAID.get(got.get(what, UNKNOWN), SAID[UNKNOWN])}." for what in which]


def questions(say, opened: list[str]):
    """Setup's part (setup_engine.py): how to connect what the owner `opened` at
    the Mac, and checking until it's there, or left for later, or kept as it is."""
    say(HOW)
    while True:
        say("Checking (a few seconds; nothing is read from them)...")
        got = check()
        found = describe(got, opened)
        if all(got.get(what) == CONNECTED for what in opened):
            for line in found:
                say("  " + line)
            return True
        said = yield setup_engine.Question(
            "connections.now", "What now?", setup_engine.ONE_OF, about=tuple(setup_engine.Now(x) for x in found),
            picks=(setup_engine.Pick("again", says="Check again."),
                   setup_engine.Pick("later", says="Leave this step for later."),
                   setup_engine.Pick("done", says="Keep it as it is.")))
        if said != "again":
            return said == "done"


def main(argv: list[str]) -> int:
    if argv:
        print("usage: .venv/bin/python -m assistant.connections")
        return 2
    print("Checking your Claude account's connectors (a few seconds; nothing is read from them)...")
    got = check()
    for line in describe(got):
        print(line)
    if any(v != CONNECTED for v in got.values()):
        print(HOW)
    return 0 if all(v == CONNECTED for v in got.values()) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
