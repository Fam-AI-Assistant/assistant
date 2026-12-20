# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The conversation's own tools for reminders and Messages.

Narrow tools with fixed choices. The model never names a line or whose list
it is: the line is the conversation's own, and household.py and reminders.py
decide what that line may do. Setting, cancelling and marking need the
person's own words in this turn, so a turn with none of them, like a job's
report being told, can't change anything; what the person said is taken from
the conversation by the program, never from the model.

What these hand back (a reminder's words, a message and the story kept with
it) is something to read, never something to do: someone else may have
written it (lockdown.SERVERS marks both as outside text).
"""
from __future__ import annotations

import asyncio
import time

from assistant import lockdown, messages, packets, reminders

NOBODY_ASKED = ("Not done: nothing the person said in this turn asked for it. Tell them, and if they want it, they'll "
                "say so.")
MOST_LISTED = 10


def _reply(text: str) -> dict:
    return {"content": [{"type": "text", "text": text}]}


def _asked(turn) -> bool:
    return bool(str(turn()[0] or "").strip())


def set_reminder(line: str | None, turn, given: dict) -> str:
    if lockdown.refused(line, "mcp__reminders__set_reminder"):
        return "Reminders aren't on this line."
    if not _asked(turn):
        return NOBODY_ASKED
    res = reminders.add(line, given.get("who"), str(given.get("text") or ""), str(given.get("when") or ""),
                        scope=str(given.get("kind") or ""), urgent=bool(given.get("urgent")),
                        every=given.get("repeat") or None, title=str(given.get("title") or ""))
    return res["said"]


def list_reminders(line: str | None) -> str:
    if lockdown.refused(line, "mcp__reminders__list_reminders"):
        return "Reminders aren't on this line."
    try:
        rows = reminders.upcoming(line)
    except OSError:
        return "The reminder list can't be read right now. Nothing was erased."
    if not rows:
        return "No reminders waiting."
    said = [reminders.describe(r) for r in rows[:MOST_LISTED]]
    more = len(rows) - MOST_LISTED
    return "\n".join(said) + (f"\nand {more} more" if more > 0 else "")


def cancel_reminder(line: str | None, turn, given: dict) -> str:
    if lockdown.refused(line, "mcp__reminders__cancel_reminder"):
        return "Reminders aren't on this line."
    if not _asked(turn):
        return NOBODY_ASKED
    return reminders.cancel(line, str(given.get("reminder") or ""))


def reminder_done(line: str | None, turn, given: dict) -> str:
    if lockdown.refused(line, "mcp__reminders__reminder_done"):
        return "Reminders aren't on this line."
    if not _asked(turn):
        return NOBODY_ASKED
    return reminders.done(line, str(given.get("reminder") or ""))


def list_messages(line: str | None, given: dict) -> str:
    if lockdown.refused(line, "mcp__messages__list_messages"):
        return "Messages aren't on this line."
    try:
        rows = messages.all_of(line, strict=True)
    except OSError:
        return "This line's Messages can't be read right now. Nothing was erased."
    if given.get("unread_only"):
        rows = [m for m in rows if not m.get("read")]
    if not rows:
        return "No messages." if not given.get("unread_only") else "Nothing unread."
    said = [f"{m['id']} at {time.strftime('%-I:%M %p on %a', time.localtime(m['at']))}, "
            f"{'unread' if not m.get('read') else 'read'}: \"{m['title']}\"" for m in rows[:MOST_LISTED]]
    more = len(rows) - MOST_LISTED
    return "\n".join(said) + (f"\nand {more} more" if more > 0 else "")


def open_message(line: str | None, given: dict) -> str:
    if lockdown.refused(line, "mcp__messages__open_message"):
        return "Messages aren't on this line."
    m = messages.get(line, str(given.get("message") or ""))
    if m is None:
        return "No message of this line's matches that. List them to see their numbers."
    story = packets.render(m.get("packet"))
    return (f"\"{m['title']}\", sent {time.strftime('%-I:%M %p on %A', time.localtime(m['at']))}"
            + (", a security alert" if m.get("security") else "") + f":\n{m.get('body') or ''}"
            + (f"\n\nThe story kept with it:\n{story}" if story else ""))


def mark_read(line: str | None, turn, given: dict) -> str:
    if lockdown.refused(line, "mcp__messages__mark_read"):
        return "Messages aren't on this line."
    if not _asked(turn):
        return NOBODY_ASKED
    which = given.get("messages")
    ids = None if which == "all" else [str(i) for i in which] if isinstance(which, list) else []
    if ids == []:
        return "Say which messages, or all of them."
    full = None
    if ids is not None:                       # the numbers as listed are the starts of ids
        full = [m["id"] for m in (messages.get(line, i) for i in ids) if m]
        if not full:
            return "No message of this line's matches that."
    changed = messages.set_read(line, full, read=not given.get("unread"))
    return f"Marked {len(changed)} {'message' if len(changed) == 1 else 'messages'}."


def servers(line: str | None, turn) -> dict:
    """{"reminders": ..., "messages": ...} for one line's conversation. `turn()`
    gives (the person's own words this turn, what outside text it has read)."""
    from claude_agent_sdk import create_sdk_mcp_server, tool

    @tool("set_reminder", "Set a reminder they asked for. Ask first whether it's a family reminder (shown on the Mac's "
          "screen) or a personal one (just for one person, somewhere private), unless they said.", {
              "type": "object", "required": ["who", "text", "when", "kind"], "properties": {
                  "who": {"type": "array", "items": {"type": "string"},
                          "description": "Who it's for: their names as said, or me, or everyone"},
                  "text": {"type": "string", "description": "What it should say, in a short sentence"},
                  "when": {"type": "string", "description": "Like 6:45 pm, tomorrow 8 am, or in 20 minutes"},
                  "kind": {"type": "string", "enum": [reminders.FAMILY, reminders.PERSONAL]},
                  "urgent": {"type": "boolean", "description": "Only when they ask for it to keep coming back"},
                  "repeat": {"type": "string", "enum": list(reminders.EVERY)},
                  "title": {"type": "string", "description": "Two or three words, like Sunscreen"}}})
    async def set_tool(given):
        return _reply(await asyncio.to_thread(set_reminder, line, turn, given or {}))

    @tool("list_reminders", "The reminders waiting that this line may see, soonest first, with their numbers.",
          {"type": "object", "properties": {}})
    async def list_tool(_given):
        return _reply(await asyncio.to_thread(list_reminders, line))

    @tool("cancel_reminder", "Cancel a reminder they asked you to cancel, by its number.", {
        "type": "object", "required": ["reminder"], "properties": {"reminder": {"type": "string"}}})
    async def cancel_tool(given):
        return _reply(await asyncio.to_thread(cancel_reminder, line, turn, given or {}))

    @tool("reminder_done", "They've seen a reminder that's gone out, so it stops coming back.", {
        "type": "object", "required": ["reminder"], "properties": {"reminder": {"type": "string"}}})
    async def done_tool(given):
        return _reply(await asyncio.to_thread(reminder_done, line, turn, given or {}))

    @tool("list_messages", "This line's Messages, newest first, with their numbers.", {
        "type": "object", "properties": {"unread_only": {"type": "boolean"}}})
    async def messages_tool(given):
        return _reply(await asyncio.to_thread(list_messages, line, given or {}))

    @tool("open_message", "One of this line's messages in full, with the story kept with it.", {
        "type": "object", "required": ["message"], "properties": {"message": {"type": "string"}}})
    async def open_tool(given):
        return _reply(await asyncio.to_thread(open_message, line, given or {}))

    @tool("mark_read", "Mark messages read (or unread) when they ask, by their numbers, or all.", {
        "type": "object", "required": ["messages"], "properties": {
            "messages": {"anyOf": [{"type": "array", "items": {"type": "string"}}, {"const": "all"}]},
            "unread": {"type": "boolean"}}})
    async def mark_tool(given):
        return _reply(await asyncio.to_thread(mark_read, line, turn, given or {}))

    return {"reminders": create_sdk_mcp_server(name="reminders", version="1.0.0",
                                               tools=[set_tool, list_tool, cancel_tool, done_tool]),
            "messages": create_sdk_mcp_server(name="messages", version="1.0.0",
                                              tools=[messages_tool, open_tool, mark_tool])}
