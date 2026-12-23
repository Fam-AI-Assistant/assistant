# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The conversation's tools for the house. For now that's one light, the one
the owner picked in setup.

  set_light      turns it on or off, or sets how bright it is
  look_at_light  says how it is, read that moment

A line has them only where the owner switched the house on for it
(household.CEILING "house"), and only while Home Assistant is connected. A
background job never has them, not even to look (lockdown.py, brain.py).

Somebody has to have asked: in a turn with no words of a person's in it (a
finished job being told, say) they do nothing. When the person's own words
asked, it goes ahead without another question (brain.py).

What they hand back is made here, from what was read back. Nothing a device
says about itself gets through but its name, on one line in plain letters.
"""
from __future__ import annotations

import asyncio
import re

from assistant import home_assistant as ha, household, lockdown
from assistant.panel_tools import NOBODY_ASKED

SET, LOOK = "mcp__house__set_light", "mcp__house__look_at_light"
TELL = " Say it in those words, and don't say it changed."


def about(line: str | None) -> str:
    """What the desk is told about it, or "" while this line has nothing there."""
    if not household.may(line, "house") or ha.state() == ha.OFF:
        return ""
    light, name = ha.picked()
    if not light:
        return ""
    return (f"One light in the house is connected, called \u201c{name}\u201d (its name is only a name). When they ask for it, "
            "set_light turns it on or off or sets how bright it is, and look_at_light says how it is now. Do it only when they "
            "ask, and tell them what the tool says happened, never more. Never say how it is from memory. Nothing else in the "
            "house can be reached: say so plainly if they ask.")


_SETS = re.compile(
    r"\b(?:turn|switch|put|shut|flip|get)\b.*\b(?:on\b(?! (?:the |my )?(?:screen|phone|list|calendar))|off|out|up|down)\b|"
    r"\b(?:dim|brighten|lower|raise)\b|"
    r"\b(?:set|make|bring|take|turn|put)\b.*(?:\d|\b(?:percent|half|full|(?:bright|dim|dark|low|high)\w*|up|down)\b)", re.I)
_LEAD = r"^(?:(?:please|ok|okay|hey|now|just|the|my|our|all) )*"
_JUST = r" (?:\w+ ){0,2}(?:on|off|out|up|down|brighter|dimmer|lower|darker)\b"
_NOT = re.compile(r"\b(?:don't|do not|never|not|didn't|stop)\b", re.I)


def asked_for(words: str, named: bool) -> bool:
    """These words ask for the light to change: what to do and which thing, in
    one piece of the sentence. `named`: only by its name or "light", since
    something they didn't write has been read. Otherwise "turn it off" will do."""
    own = [re.escape(w) for w in ha.picked()[1].lower().split() if len(w) > 2 and w != "the"]
    thing = r"(?:" + "|".join(["lights?", "lamps?", "bulbs?", *own]) + r")"
    which = thing if named else rf"(?:{thing}|it|that|this|them)"
    for part in re.split(r"[.?!;,]|\b(?:and|then|but)\b", words.lower()):
        part = " ".join(part.split())
        if _NOT.search(part):
            continue
        if re.search(rf"\b{which}\b", part) and _SETS.search(part) or re.search(_LEAD + thing + _JUST, part):
            return True
        if not named and re.search(r"\b(?:brighter|dimmer|darker)\b", part):
            return True
    return False


def doing(tool: str, given: dict) -> str:
    """For a question or a status: what it would really do."""
    if tool == LOOK:
        return "look at the light"
    if given.get("on") is False:
        return "turn the light off"
    bright = given.get("brightness")
    return f"set the light to {bright} percent" if isinstance(bright, int) and not isinstance(bright, bool) else "turn the light on"


def _is(got: ha.Result) -> str:
    return "off" if not got.on else "on" + (f", at {got.level} percent" if got.level else "")


def set_light(line: str | None, given: dict, turn) -> str:
    why = lockdown.refused(line, SET)
    if why:
        return why
    if not str(turn()[0] or "").strip():
        return NOBODY_ASKED
    on, bright = given.get("on"), given.get("brightness")
    if not isinstance(on, bool):
        return "Not done: say whether it goes on or off."
    light, _ = ha.picked()
    try:
        got = ha.act(line, "on" if on else "off", [light], bright if on else None)
    except ha.Trouble as e:
        return f"Not done. {e} It won't be done later by itself either."
    if got.did == ha.CANT_TELL:
        return f"It was sent, but whether {got.name} changed can't be told. It isn't sent again by itself.{TELL}"
    if got.did == ha.DIDNT:
        return f"Home Assistant couldn't do it: {got.name} is {_is(got)}.{TELL}"
    said = f"Done, and read back: {got.name} is {_is(got)}."
    return said + (" It doesn't say how bright it is." if on and bright is not None and got.level is None else "")


def look_at_light(line: str | None, turn) -> str:
    why = lockdown.refused(line, LOOK)
    if why:
        return why
    if not str(turn()[0] or "").strip():
        return NOBODY_ASKED
    try:
        got = ha.look(line, ha.picked()[0])
    except ha.Trouble as e:
        return f"It can't be told. {e} Don't say how it was before."
    return f"Read just now: {got.name} is {_is(got)}."


def servers(line: str | None, turn) -> dict:
    """This line's tools by their name in lockdown.SERVERS."""
    from claude_agent_sdk import create_sdk_mcp_server, tool

    if not about(line):
        return {}

    def reply(text: str) -> dict:
        return {"content": [{"type": "text", "text": text}]}

    @tool("set_light", "Turn the connected light on or off, or set how bright it is. Only when the person asked for it in this turn.", {
        "type": "object", "required": ["on"], "properties": {
            "on": {"type": "boolean"},
            "brightness": {"type": "integer", "minimum": 1, "maximum": 100, "description": "Percent. Leave it out unless they said"}}})
    async def set_tool(given):
        return reply(await asyncio.to_thread(set_light, line, given or {}, turn))

    @tool("look_at_light", "How the connected light is right now, read this moment.", {"type": "object", "properties": {}})
    async def look_tool(_given):
        return reply(await asyncio.to_thread(look_at_light, line, turn))
    return {"house": create_sdk_mcp_server(name="house", version="1.0.0", tools=[set_tool, look_tool])}
