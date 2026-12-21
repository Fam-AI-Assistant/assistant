# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The conversation's tools for the weather and the morning briefing.

  weather   every line (household.CEILING "weather"): the forecast at home,
            refreshed first if what's kept is old. It names no place.
  briefing  the owner's lines with the briefing on: make_briefing builds
            this morning's again from what's kept now (fetching the panels
            first) and saves it; it isn't put up until they ask (put_up).
            It needs the person's own words in this turn, and after outside
            text, words asking for something on the screen (web_guard.py's
            "screen" kind, like the other screen tools).

Neither is a background job's: a job gets no tools of the conversation.
"""
from __future__ import annotations

import asyncio

from assistant import canvas, dashboards, household, lockdown, morning_briefing, weather_here

NOBODY_ASKED = ("Not done: nothing the person said in this turn asked for it. Tell them, and if they want it, they'll "
                "say so.")


def _reply(text: str) -> dict:
    return {"content": [{"type": "text", "text": text}]}


def weather(line: str | None, given: dict) -> str:
    if lockdown.refused(line, "mcp__weather__weather"):
        return "The weather isn't on this line."
    return weather_here.told(week=bool(given.get("week")))


def make_briefing(line: str | None, turn) -> str:
    if lockdown.refused(line, "mcp__briefing__make_briefing"):
        return "The briefing isn't on this line."
    if not str(turn()[0] or "").strip():
        return NOBODY_ASKED
    try:
        dashboards.refresh_all()
    except Exception:
        pass                                  # what's kept still makes one
    try:
        rec = morning_briefing.make(line)
    except (canvas.Refused, ValueError) as e:
        return f"Not made: {e}."
    except OSError as e:
        return f"Not made: their screen's records can't be written right now ({type(e).__name__})."
    return (f"This morning's briefing is saved as version {rec['version']} (id {rec['id'][:8]}), not put up. Put it up "
            "(put_up) if they asked to see it, then read_screen before saying what's in it.")


def servers(line: str | None, turn) -> dict:
    """This line's tools by their name in lockdown.SERVERS."""
    from claude_agent_sdk import create_sdk_mcp_server, tool

    out = {}
    if household.may(line, "weather"):
        @tool("weather", "The forecast at home: now, the next day and night, and with week the days ahead.", {
            "type": "object", "properties": {"week": {"type": "boolean", "description": "Include the days ahead"}}})
        async def weather_tool(given):
            return _reply(await asyncio.to_thread(weather, line, given or {}))
        out["weather"] = create_sdk_mcp_server(name="weather", version="1.0.0", tools=[weather_tool])
    if household.may(line, "briefing"):
        @tool("make_briefing", "Build this morning's briefing again from the latest weather, scores, markets and news, "
              "and save it for their screen.", {"type": "object", "properties": {}})
        async def briefing_tool(_given):
            return _reply(await asyncio.to_thread(make_briefing, line, turn))
        out["briefing"] = create_sdk_mcp_server(name="briefing", version="1.0.0", tools=[briefing_tool])
    return out
