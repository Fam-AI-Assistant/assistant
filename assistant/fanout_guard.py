# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""A background job doesn't start a crowd of helpers without the usage gate
knowing what they'll cost.

One helper is just part of the job. Before a second, the job asks
`size_helpers` how many, on which model, at what effort, and how much they'll
read. The gate prices that against this plan (usage_gate.fanout) and says go
or hold, and from then on:

  - no more helpers than it counted, plus one;
  - none on a dearer model or at a higher effort than it was sized at, so
    the estimate is the bill;
  - a hold stays a hold: its helpers don't start. The job says so in its
    report, and the owner decides;
  - while the plan's meters can't be read, no crowd at all without the
    owner's "run it now".

Helpers only look. Changing files stays with the job itself, so what it
costs and where it stops stay in its own hands: an edit, or a shell command
that does more than read, made from inside a helper is refused.

It lives inside the job's own conversation (brain.py), so it holds whatever
mode Claude Code is in. If this check breaks, the call is refused.
"""
from __future__ import annotations

import threading

from assistant import hooks, household, usage_gate

HELPERS = ("Agent", "Task")
CROWDS = ("Workflow",)                        # each starts any number of helpers
EDITS = ("Write", "Edit", "MultiEdit", "NotebookEdit")
EFFORT_ORDER = ("low", "medium", "high", "xhigh", "max")
MODEL_ORDER = ("haiku", "sonnet", "opus", "fable")
ASK = ("Before more than one helper, ask size_helpers: how many, which model, what effort, and how many lines "
       "(or which files and folders) they'll read, and the question they're for.")
LOOK_ONLY = ("Helpers only look. Make that change yourself, in the job, so what it costs and where it stops stay "
             "with you.")


def _rank(order: tuple, value) -> int | None:
    v = str(value or "").lower()
    return next((i for i, name in enumerate(order) if name in v), None)


class FanoutGuard:
    def __init__(self, line: str | None, model: str = "", effort: str = ""):
        self.line, self.model, self.effort = line, model, effort    # the job's own: a helper's default
        self.helpers = 0                      # let through since the last size check (or the job's start)
        self.sized: dict | None = None        # the last size_helpers answer: {"go", "helpers", "model", "effort", ...}
        self.said_now_at: float | None = None # when the owner said to run this job now, if they did
        self._lock = threading.Lock()         # several helpers can be asked for at once

    def check(self, tool: str, given: dict, agent_id=None) -> str:
        """Why this call is refused, or "". A helper's place is taken before the
        checks and given back if it's refused, so helpers asked for together
        can't all slip into one place."""
        given = given or {}
        if agent_id and (tool in EDITS or tool == "Bash" and not hooks.only_looks(str(given.get("command") or ""))):
            return LOOK_ONLY
        if tool == "Skill" and "review" not in str(given.get("skill") or "").lower():
            return ""
        if tool not in HELPERS + CROWDS + ("Skill",):
            return ""
        with self._lock:
            n = None
            if tool in HELPERS:
                self.helpers += 1
                n = self.helpers
            try:
                why = self._why(n, given)
            except Exception:
                why = "That couldn't be checked against the plan, so it doesn't start."
            if why and n:
                self.helpers -= 1
            return why

    def _why(self, n: int | None, given: dict) -> str:
        standing = usage_gate.assess(look=False)
        level, yes = standing["level"], usage_gate.owners_yes_counts(standing, self.said_now_at)
        model = str(given.get("model") or self.model or "")
        if level == usage_gate.SPILL or usage_gate.model_state(model, standing) == usage_gate.SPILL \
                or level == usage_gate.UNREAD and (standing.get("last_seen") or {}).get("spilling"):
            return ("The plan is used up and extra usage is on, so a helper started now would be billed. Finish "
                    "without it, and say so in your report.")
        if n == 1:
            return ""                         # one helper is just part of the job
        if level == usage_gate.UNREAD and not yes:
            return ("The plan's meters can't be read, so more helpers might be billed. Finish without them, and say "
                    "in your report that they're waiting for the meters or the owner's run it now.")
        if level in (usage_gate.HOLD, usage_gate.STOP) and not yes:
            return ("The plan is running low, so no more helpers start now. Finish without them and say so in your "
                    "report.")
        s = self.sized
        if not s:
            return ASK
        if not s["go"]:
            return ("The size check said hold, so those helpers don't start. Finish what you can without them and "
                    "say why in your report. Don't switch them to a cheaper model yourself; that's the owner's call.")
        if n and n > s["helpers"] + 1:
            return f"The size check counted {s['helpers']} helpers and this would be number {n}. Size them again."
        if n:
            want, got = _rank(EFFORT_ORDER, s["effort"]), _rank(EFFORT_ORDER, given.get("effort") or self.effort)
            if want is not None and got is not None and got > want:
                return f"It was sized at {EFFORT_ORDER[want]} effort; give this helper that, or size it again."
            want, got = _rank(MODEL_ORDER, s["model"]), _rank(MODEL_ORDER, model)
            if want is not None and got is not None and got > want:
                return f"It was sized for {MODEL_ORDER[want]}; give this helper that model, or size it again."
        return ""

    def size(self, given: dict) -> str:
        """size_helpers: the gate's answer, kept for the calls that follow. A go
        starts the count again: it covers the helpers about to start."""
        try:
            helpers = int(given.get("helpers"))
            lines = int(given.get("lines") or 0)
        except (TypeError, ValueError):
            return "Say how many helpers, as a number, and how many lines they'll read (or which paths)."
        question = " ".join(str(given.get("question") or "").split())[:300]
        model = str(given.get("model") or self.model or "")
        if not 1 <= helpers <= 50 or lines < 0 or not usage_gate.family(model) or not question:
            return ("Give helpers (1 to 50), a model (haiku, sonnet, opus or fable), the question they're for, and "
                    "lines or paths.")
        paths = [str(p) for p in given.get("paths") or [] if isinstance(p, str)][:50]
        lines += usage_gate.count_lines(paths)
        ok, said, got = usage_gate.fanout(helpers, model, str(given.get("effort") or self.effort or "high"), lines,
                                          self.said_now_at)
        with self._lock:
            self.sized = {**got, "go": ok, "question": question}
            if ok:
                self.helpers = 0
        if not household.may(self.line, "usage"):         # the plan's numbers are the owner's to see
            said = "go" if ok else "hold: that many helpers would take more of the plan than it has room for now"
        return said + ("." if ok else ". Don't start them; finish what you can and say so in your report.")

    def server(self):
        from claude_agent_sdk import create_sdk_mcp_server, tool

        @tool("size_helpers", "Before starting more than one helper: what they'll cost against the plan, and whether "
              "to go.", {"type": "object", "required": ["helpers", "model", "question"], "properties": {
                  "helpers": {"type": "integer"},
                  "model": {"type": "string", "description": "haiku, sonnet, opus or fable"},
                  "effort": {"type": "string", "enum": list(EFFORT_ORDER)},
                  "lines": {"type": "integer", "description": "how many lines they'll read between them"},
                  "paths": {"type": "array", "items": {"type": "string"}, "description": "or the files and folders"},
                  "question": {"type": "string", "description": "what they're answering, and what they'll read"}}})
        async def size_helpers(given):
            import asyncio
            return {"content": [{"type": "text", "text": await asyncio.to_thread(self.size, given or {})}]}

        return create_sdk_mcp_server(name="helpers", version="1.0.0", tools=[size_helpers])
