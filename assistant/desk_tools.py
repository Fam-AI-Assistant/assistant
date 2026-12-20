# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The front desk's own tools: hand work to a background job, see what's in
the background, and stop a job.

Three narrow tools, plain code with fixed choices. The model never names a
line, a path or whose job it is: the line is the desk's own, and what the
person said is taken from the desk's conversation by the program, never from
the model (deferred.py says why).

Only a line that has background jobs gets them (lockdown.SERVERS "desk"), and
each checks again when it's used. A job never has them, so a job can't start
another one. A turn with no words of the person's in it, such as a job's report
being told, can't start or stop anything.
"""
from __future__ import annotations

import asyncio

from assistant import deferred, job_names, lockdown

NOBODY_ASKED = ("Not done: nothing the person said in this turn asked for it. Tell them, and if they want it, they'll "
                "say so.")


def _reply(text: str) -> dict:
    return {"content": [{"type": "text", "text": text}]}


def dispatch(line: str | None, turn, given: dict) -> str:
    """Hands a job to the runner. `turn()` gives (the person's own words this
    turn, what outside text the conversation has read)."""
    if lockdown.refused(line, "mcp__desk__dispatch"):
        return "Not handed off: this line doesn't have background jobs."
    words, outside = turn()
    if not str(words or "").strip():
        return NOBODY_ASKED
    from assistant import screen_tools
    place = screen_tools.place_in(line, f"{given.get('brief') or ''} {given.get('name') or ''}", words)
    if place:
        return ("Not handed off: the brief names where they are, which came from the weather card on their screen. "
                "Leave the place out and send it again.")
    context = deferred.context(line)
    try:
        job = deferred.add(line, given.get("brief"), name=str(given.get("name") or ""), asked=words,
                           outside=outside or ("the conversation it came from" if context else ""),
                           context=context, deep=given.get("how") != "quick")
    except deferred.Refused as e:
        return f"Not handed off: {e}."
    ahead = sum(j.get("state") in (deferred.WAITING, deferred.RUNNING, deferred.PAUSED)
                for j in deferred.jobs(line) if j["id"] != job["id"])
    return (f"Handed off as \"{job_names.label(job)}\" (job {job['id'][:6]}). One job runs at a time"
            + (f", and {ahead} {'is' if ahead == 1 else 'are'} ahead of it." if ahead else ", and it's next.")
            + " Its result comes back on its own.")


def status(line: str | None) -> str:
    if lockdown.refused(line, "mcp__desk__background_status"):
        return "This line doesn't have background jobs."
    return deferred.digest(line) or "Nothing in the background on this line."


def cancel(line: str | None, turn, given: dict) -> str:
    if lockdown.refused(line, "mcp__desk__cancel_job"):
        return "This line doesn't have background jobs."
    if not str(turn()[0] or "").strip():
        return NOBODY_ASKED
    try:
        job = deferred.cancel(line, str(given.get("job") or ""))
    except deferred.Refused as e:
        return f"Not stopped: {e}."
    if job["state"] == deferred.RUNNING:
        return f"\"{job_names.label(job)}\" is stopping; it'll be done within a few seconds."
    if job["state"] == deferred.CANCELLED:
        return f"\"{job_names.label(job)}\" won't run."
    return f"\"{job_names.label(job)}\" had already finished before it could be stopped."


def server(line: str | None, turn, wake=None):
    """The desk's tools for one line. `wake()` tells the runner to look again."""
    from claude_agent_sdk import create_sdk_mcp_server, tool

    @tool("dispatch", "Hand work to a background job: anything that needs real digging, or changes files or notes. "
          "Write the brief in your own words, with everything the job needs: what was asked, what they've already "
          "agreed to, the specifics, and what to report back.", {
              "type": "object", "required": ["brief", "name"], "properties": {
                  "brief": {"type": "string"},
                  "name": {"type": "string", "description": "Two to four plain words for a list, like Gutter quotes"},
                  "how": {"type": "string", "enum": ["deep", "quick"],
                          "description": "deep for real thinking (the usual), quick for simple work"}}})
    async def dispatch_tool(given):
        said = await asyncio.to_thread(dispatch, line, turn, given or {})
        if said.startswith("Handed off") and wake:
            wake()
        return _reply(said)

    @tool("background_status", "What's waiting, running and finished in the background on this line, and why "
          "anything is waiting.", {"type": "object", "properties": {}})
    async def status_tool(_given):
        return _reply(await asyncio.to_thread(status, line))

    @tool("cancel_job", "Stop a background job they asked you to stop, by its name or job number.", {
        "type": "object", "required": ["job"], "properties": {"job": {"type": "string"}}})
    async def cancel_tool(given):
        return _reply(await asyncio.to_thread(cancel, line, turn, given or {}))

    return create_sdk_mcp_server(name="desk", version="1.0.0", tools=[dispatch_tool, status_tool, cancel_tool])
