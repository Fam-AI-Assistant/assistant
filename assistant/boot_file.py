# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Puts the assistant's own two files in the notes folder: the CLAUDE.md that
says who it is, and the settings that run hooks.py in the owner's own Claude
Code sessions there.

A CLAUDE.md that's already there is never written over: by then it may be the
owner's. Other settings in the settings file stay as they are.
"""
from __future__ import annotations

import json
import shlex
from pathlib import Path

from assistant import config, household, json_state, private_logs

STARTER = Path(__file__).resolve().parent / "starter" / "CLAUDE.md"
# Clean language isn't part of the personality: it's the owner's own switch
# (choices.py), told to every conversation, so a personality of their own
# can't drop it by accident.
WARM = ("Warm and plain, like a friend of the family who's good at this. A dry joke when it fits, never in place of the "
        "answer.")
# The styles setup offers to start from, all fit for a house with children.
STYLES = {
    "warm": WARM,
    "butler": ("Dry and quick-witted, like a butler who's been with the family for years: polite, direct, and ready to "
               "say so when a plan has a hole in it. The wit is kind, and never in place of the answer."),
    "cheerful": ("Bright and encouraging, and good with children: short words, plenty of patience, and glad of any "
                 "question. Never talks down to anyone."),
    "calm": ("Calm and gentle, never in a hurry. Says one thing at a time, and says bad news plainly and kindly."),
    "businesslike": ("Businesslike and brief. The answer first, no small talk and no jokes, and the reason only when it "
                     "matters or somebody asks."),
}

# What each might say to the same question, so picking one isn't guessing.
ASKED = "Can we go to the park after school?"
EXAMPLES = {
    "warm": "I'd love that for you, but it looks like rain around four. Tomorrow's dry until dinner, and the ducks aren't going "
            "anywhere.",
    "butler": "One could, though I'm told the rain arrives at four, and it has never once been late. Might I suggest "
              "tomorrow? It's dry until dinner.",
    "cheerful": "Ooh, good idea! It's going to rain at four today, though. How about tomorrow? It'll be dry, and you can stay "
                "till dinner!",
    "calm": "Not today, I think. There's rain coming around four. Tomorrow is dry until dinner, so there's no rush.",
    "businesslike": "Not today. Rain from four. Tomorrow is dry until six.",
}


def words(name: str, personality: str = WARM) -> str:
    text = STARTER.read_text(encoding="utf-8")
    for mark, value in {"{program}": str(config.REPO), "{personality}": personality.strip(), "{name}": name}.items():
        text = text.replace(mark, value)
    return text


def command() -> str:
    """Runs hooks.py with the program's own Python, from wherever the session is."""
    return f"cd {shlex.quote(str(config.REPO))} && .venv/bin/python -m assistant.hooks"


def _ours() -> dict:
    run = {"type": "command", "command": command(), "timeout": 15}
    return {"UserPromptSubmit": [{"hooks": [run]}],
            "PreToolUse": [{"matcher": "Bash|Read|Write|Edit|MultiEdit|NotebookEdit|Grep|Glob", "hooks": [run]}]}


def install(personality: str = WARM) -> list[str]:
    """Puts in what's missing. Returns what it did, for setup's record. ValueError
    if the settings file there is damaged: writing over it would lose the rest."""
    folder, did = private_logs.owner_only(Path(config.CFG["agent_dir"])), []
    boot, file = folder / "CLAUDE.md", folder / ".claude" / "settings.json"
    if not boot.exists():
        private_logs.write(boot, words(household.assistant_name(), personality))
        did.append("wrote CLAUDE.md")
    settings = json_state.strict(file.read_text(encoding="utf-8")) if file.exists() else {}
    try:
        groups = [e for entries in settings.setdefault("hooks", {}).values() for e in entries]
        fine = all(isinstance(h, dict) for e in groups for h in e["hooks"])
    except (AttributeError, KeyError, TypeError):
        fine = False
    if not fine:
        raise ValueError("the settings in the notes folder aren't ones Claude Code would understand")
    before = json.dumps(settings)
    for event, entries in _ours().items():
        there = settings["hooks"].setdefault(event, [])
        for e in there:                       # only ours comes out, since the program may have moved
            e["hooks"] = [h for h in e["hooks"] if "assistant.hooks" not in str(h.get("command"))]
        there[:] = [e for e in there if e["hooks"]] + entries
    if json.dumps(settings) != before:
        private_logs.write(file, json.dumps(settings, indent=2, ensure_ascii=False) + "\n")
        did.append("set up the checks for typed sessions")
    return did
