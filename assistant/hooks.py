# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Checks made on a tool call before it runs, whatever it's for.

  the Keychain        closed to the shell (keychain_guard.py)
  saved secrets       nothing reads, searches or changes that folder
  the phones          the same for the folder that says which phones are paired;
                      and nothing here pairs one, takes one off, or changes
                      Tailscale, the owner's typed sessions included
  the private folder  settings, who may do what, money records: only this
                      program changes them, never a conversation
  how the Mac is used the owner's own answers, given at the Mac's keyboard
  and their choices   (mac_use.py, choices.py) or in setup's window; a
                      conversation or a job doesn't run those commands, or
                      click and type in another program's window
  how it behaves      a conversation doesn't touch the hooks and permissions,
                      and a background job doesn't touch the boot file or this
                      program either
  the house           worked only through this program's own tools, which hold to
                      what the owner answered; never by a command
  notes and commands  nothing that looks like a password or key goes in one
  paid services       only through the program, which asks the owner first

Every conversation carries these inside it (brain.py). The owner's own typed
Claude Code sessions in the notes folder run this file as a command instead,
from the settings boot_file.py puts there. Those are the owner at the keyboard,
so they may change the settings; the secrets and the phones stay closed there
too.

A shell command is judged by its text. That stops accidents and the plain ways
in, not somebody set on hiding what they're doing.
"""
from __future__ import annotations

import fnmatch
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

from assistant import config, keychain_guard, private_logs, secret_shapes

READS, CHANGES = ("Read",), ("Write", "Edit", "MultiEdit", "NotebookEdit")
SEARCHES = ("Grep", "Glob")

SECRETS = ("Saved passwords and keys are closed to you, and to any search that would pass through them. If something "
           "needs one, say which; the owner puts it in from setup. If you were only searching, start in a smaller "
           "folder.")
PRIVATE = ("That folder holds the settings, who may do what and the money records. Only the program changes it. Say "
           "what should change; the owner does it from setup, or with their own yes.")
RULES = ("The hooks and permissions in .claude aren't changed from a conversation. Say what should change, and the "
         "owner can do it in their own Claude Code session.")
JOB_RULES = ("A background job doesn't change how the assistant behaves. Say in your report what you'd change, and "
             "the owner decides.")
NOTE = ("That has what looks like {} in it. Those never go in a note or a command. Write where it's kept instead "
        "(\"it's in the password manager, under Wi-Fi\").")
PAID = ("That service costs money, so it's only used through the program, which asks the owner first. Ask to spend, "
        "and wait for the answer.")
MAC_USE = ("How the Mac is used is the owner's own answer, given at the Mac: in setup's window (Control "
           "and a click on the orb) or typed in Terminal (python -m assistant.mac_use). Say that; it isn't changed or run "
           "from here.")
CHOICES = ("How the assistant behaves is the owner's own choice, given at the Mac: in setup's window (Control and "
           "a click on the orb) or typed in Terminal (python -m assistant.choices). Say that; it isn't changed or run "
           "from here.")
SETUP = ("Setup is the owner's own, answered at the Mac: in its window (Control and a click on the orb) or typed in "
         "Terminal (./setup.sh in the program's folder). Say that; it isn't run from here.")
HOME = ("The house isn't worked, looked at or signed in to by a command: only with the tools you have for it, if this line has any. "
        "Say so plainly, and don't look for another way to it.")
DRIVES = ("Nothing here clicks or types in another program's window: that's how the owner answers setup and says yes to "
          "macOS. Say what needs clicking, and they do it.")

PHONES = ("The owner's phones are closed to you: which ones are paired, adding one, and taking one off. So is changing "
          "Tailscale, which carries them. The owner does that at the Mac, in setup's window or typed in a "
          "Terminal window of their own (python -m assistant.phone_pair). If you were only searching, start in a smaller folder.")

_BOOT = ("claude.md", "claude.local.md")
_PAID = re.compile(r"\bapi\.(?:search\.brave|elevenlabs|openai)\.\w+|\b(?:OPENAI|ELEVENLABS|ELEVEN|BRAVE)_API_KEY\b", re.I)
# Commands that go through everything below where they start.
_SWEEPS = re.compile(r"\b(?:rg|ag|ack|fd|find|mdfind|tree|tar|zip|7z|ditto|rsync|du|chmod|chown|rm|mv)\b|"
                     r"\b(?:e|f)?grep\b[^\n;&|]*\s-(?:\w*[rR]|-recursive|-dereference)|"
                     r"\b(?:cp|ls|scp)\b[^\n;&|]*\s-\w*[rRa]|\*\*", re.I)
_MAC_USE = re.compile(r"mac[\W_]*use", re.I)
_CHOICES = re.compile(r"assistant[\W_]+choices\b|\bchoices\.py\b|\bimport\b[^\n;&|]*\bchoices\b|"
                      r"\b(?:clear_for_owner|seen_by_owner|_clear|_clear_copies)\b|"          # the owner's alerts too
                      r"\b(?:phone_feed|alert_outbox|browse_gate|phone_browser|phone_screens|screen_queue|ui_control|app_versions)\b(?!\.py)|"
                      r"\bconfig\s*\.\s*(?:change|apply)\s*\(", re.I)                          # and the settings
_SETUP = re.compile(r"assistant[\W_]+setup(?:_engine|_steps|_extras|_phone|_home|_house|_window)?\b(?!\.py)|\bsetup\.sh\b|"
                    r"\bimport\b[^\n;&|]*\bsetup(?:_engine|_steps|_extras|_phone|_home|_house|_window)?\b(?!\.py)|"
                    r"\bpython[\d.]*\b[^\n;&|]*(?:assistant/setup|\bsetup_(?:engine|steps|extras|phone|home|house|window))\.py", re.I)
# The house, by this program's own link to it or straight to Home Assistant.
_HOUSE_CODE = r"(?:home_(?:assistant|basics|security|speaker)|house_(?:rules|words)|protected_devices|ha_events|device_picture|presence)"
_HOME = re.compile(rf"\bassistant[./]+{_HOUSE_CODE}\b(?!\.py)|\bimport\b[^\n;&|]*\b{_HOUSE_CODE}\b(?!\.py)|"
                   rf"\bpython[\d.]*\b[^\n;&|]*\b{_HOUSE_CODE}\.py|\bhass-cli\b|"
                   r"/api/(?:services|states|websocket)\b|/auth/(?:token|revoke|authorize)\b[\s\S]*\b(?:8123|homeassistant)\b|"
                   r"\b(?:8123|homeassistant)\b[\s\S]*/auth/(?:token|revoke|authorize)\b", re.I)
# The ways a command moves the pointer or presses keys for somebody.
_DRIVES = re.compile(r"\bSystem\s+Events\b|\bkeystroke\b|\bkey\s+code\b|\bCGEvent|\bAXUIElement|\bAXPress\b|"
                     r"\b(?:cliclick|pyautogui|pynput)\b|com\.apple\.systemevents|"
                     r"\bosascript\b[\s\S]*(?:\bclick\s+(?:at|button|menu|checkbox|radio|pop|row|text|static|UI|window|the|item|"
                     r"first|last|every|\()|\bperform\s+action\b|\bUI\s+elements?\b|\.(?:click|keyCode|keystroke)\s*\()", re.I)
_PHONES = re.compile(r"\bassistant[./]+(?:phone_pair|phone_door|tailnet|devices|apns|live_activity)\b(?!\.py)|"
                     r"\bimport\b[^\n;&|]*\b(?:phone_pair|phone_door|tailnet|apns|live_activity)\b(?!\.py)|"
                     r"\bassistant\b[^\n;&|]*\bimport\b[^\n;&|]*\bdevices\b|"
                     r"\bpython[\d.]*\b[^\n;&|]*\b(?:phone_pair|phone_door|tailnet|apns|live_activity|assistant/devices)\.py|"
                     r"\btailscale[\"']?(?:\s+-\S+(?:\s+[^\s-]\S*)?)*\s+(?:(?:serve|funnel)\b(?!\s+status\b)|"
                     r"(?:up|down|set|login|logout|switch|cert|lock|configure|drive|file|ssh|update|web|debug)\b)", re.I)
# The same reached another way in a program: through a module that brings them in, or their setting.
_PHONES_TOO = re.compile(r"\b(?:phone_pair|phone_door|tailnet|phone_line|nobody_left|apns|live_activity)\b(?!\.py)|"
                         r"\bdevices\s*\.\s*(?:add|remove|start_over|_write)\b|"
                         r"\b(?:change|apply)\s*\([^)]*\b(?:phone|apple_push|hands_free)[\"']?\s*[=:]", re.I)
# Who's in the household and what each line may do: the owner's, from setup or typed.
_HOUSE = re.compile(r"\bhousehold\s*\.\s*(?:change|save)\b|\bset_house_lines\b|\bimport\b[^\n;&|]*\bhousehold\s+as\s+(\w+)[\s\S]*\b\1\s*\.\s*(?:change|save)\b|"
                    r"\bhouse_rules\s*\.\s*save\b",
                    re.I)
_PROGRAMS = re.compile(r"\b(?:python[\d.]*|node|perl|ruby|osascript)\b", re.I)
_LOOKING = re.compile(r"\s*(?:cat|less|more|head|tail|ls|grep|egrep|fgrep|wc|stat|file|diff|shasum|jq|cd|pwd|echo)\b")


def only_looks(command: str) -> bool:
    """Every part of it only reads. Anything that isn't plainly so isn't."""
    quiet = re.sub(r"\d?>\s*/dev/null|\d>&\d", " ", command)
    return not re.search(r"[><`]|\$\(", quiet) and all(
        _LOOKING.match(part) for part in re.split(r"[\n;&|]+", quiet) if part.strip())


def rules_file(path: str, cwd: str = "") -> bool:
    """One of the files that say how the assistant behaves, its own program among them."""
    real = _real(str(path or ""), cwd or config.CFG["agent_dir"])
    return (Path(str(path or "")).name.lower() in _BOOT or os.path.basename(real) in _BOOT or hooks_file(path)
            or hooks_file(real) or _inside(real, _real(str(config.REPO), "/")))


def changes_rules(command: str, cwd: str = "") -> bool:
    """A command that may change one of them."""
    if only_looks(command):
        return False
    cwd = cwd or config.CFG["agent_dir"]
    repo = _real(str(config.REPO), "/")
    return (bool(re.search(r"\bclaude\.(?:local\.)?md\b|\.claude(?:/|\b(?!\.))", command, re.I))
            or _inside(_real(".", cwd), repo) or _touches(command, cwd, repo)[0])


def hooks_file(path: str) -> bool:
    return ".claude" in (part.lower() for part in Path(str(path or "")).parts)


def _real(path: str, cwd: str) -> str:
    """The whole path, links followed, in one case: the Mac's disk doesn't mind which."""
    return os.path.realpath(os.path.join(cwd, os.path.expanduser(path))).casefold()


def _inside(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder.rstrip("/") + "/")


def _words(command: str) -> list[str]:
    """Everything in a command that could be a path, with the home folder written out."""
    home = str(Path.home())
    command = re.sub(r"\$\{?ASSISTANT_HOME\}?", lambda _: str(private_logs.HOME), command.replace("\\\n", " "))
    command = re.sub(r"\$\{?HOME\}?(?!\w)|(?<![\w/.])~(?=[/\s\"')]|$)", lambda _: home, command)
    return [w.replace("\\", "") for w in re.split(r"[\s\"'`;&|()<>=,{}]+", command) if w]


def _could_match(pattern: str, path: str) -> bool:
    """A name with * or ? in it could be this path, or a folder on the way to it."""
    for want, name in zip(pattern.split("/"), path.split("/")):
        if name.startswith(".") and not want.startswith(".") or not fnmatch.fnmatchcase(name, want):
            return False
    return True


def _touches(command: str, cwd: str, folder: str) -> tuple[bool, bool]:
    """(it names something in this folder, it would pass through it)."""
    sweeping, program = bool(_SWEEPS.search(command)), bool(_PROGRAMS.search(command))
    named, over = False, sweeping and _inside(folder, _real(".", cwd))
    for w in _words(command):
        if re.search(r"[*?\[]", w):
            fixed = re.split(r"[*?\[]", w)[0].rpartition("/")
            rest, w = w[len(fixed[0] + fixed[1]):], fixed[0] or fixed[1] or "."
            named = named or _could_match(f"{_real(w, cwd).rstrip('/')}/{rest.casefold()}", folder)
        path = _real(w, cwd)
        named = named or _inside(path, folder)
        # In a program a "/" on its own is mostly a sum; in quotes it's the whole disk.
        passing = sweeping or program and (w != "/" or bool(re.search(r"[\"']/[\"']", command)))
        over = over or passing and _inside(folder, path)
    return named, over


def _new_text(given: dict) -> str:
    edits = given.get("edits") if isinstance(given.get("edits"), list) else []
    return "\n".join(str(e.get(k) or "") for e in [given, *edits] if isinstance(e, dict)
                     for k in ("content", "new_string", "new_source"))


def check(tool: str, given: dict, cwd: str = "", job: bool = False, typed: bool = False) -> str:
    """Why this call doesn't run, or "". `typed` is the owner's own session at
    the keyboard; `job` is a background job."""
    cwd = cwd or config.CFG["agent_dir"]
    home = _real(str(private_logs.HOME), cwd)
    closed = ((home + "/secrets", SECRETS), (home + "/phone", PHONES))
    why = keychain_guard.check(given)
    if why:
        return why
    if tool == "Bash":
        command = str(given.get("command") or "")
        for folder, no in closed:
            if any(_touches(command, cwd, folder)):
                return no
        ours = re.escape(Path(home).name) + r"\b"
        if re.search(ours + r".*\bsecrets\b", command, re.I | re.S):
            return SECRETS
        # Not every "phone" after it: looking for the word in a log is fine.
        if re.search(ours + rf".*\bphone/|\b(?:cd|pushd)\b[^\n;&|]*{ours}.*\bphone\b", command, re.I | re.S):
            return PHONES
        looking = only_looks(command)
        joined = command.replace("\\\n", " ")
        if not looking and (_PHONES.search(joined) or _PROGRAMS.search(joined) and _PHONES_TOO.search(joined)):
            return PHONES
        if not typed and _PROGRAMS.search(joined) and _HOUSE.search(joined):
            return PRIVATE
        if _PAID.search(command):
            return PAID
        if not typed and _MAC_USE.search(command):
            return MAC_USE
        if not typed and _CHOICES.search(command):
            return CHOICES
        if not typed and _SETUP.search(command):
            return SETUP
        if not typed and not looking and _HOME.search(joined):
            return HOME
        kind = secret_shapes.surely(command)
        if kind:
            return NOTE.format(kind)
        if not typed and not looking:
            if _DRIVES.search(command):
                return DRIVES
            if _touches(command, cwd, home)[0]:
                return PRIVATE
            if re.search(r"\.claude(?:/|\b(?!\.))", command, re.I):
                return RULES
            if job and changes_rules(command, cwd):
                return JOB_RULES
        return ""
    if tool in READS + CHANGES + SEARCHES:
        path = str(given.get("file_path") or given.get("notebook_path") or given.get("path") or ".")
        real = _real(path, cwd)
        for folder, no in closed:
            if _inside(real, folder) or tool in SEARCHES and _inside(folder, real):
                return no
        if tool in SEARCHES:
            pattern = str(given.get("pattern" if tool == "Glob" else "glob") or "")
            start = _real(os.path.join(real, re.split(r"[*?\[{]", pattern)[0] or "."), cwd)
            if pattern.startswith(("/", "~")) or ".." in pattern:
                for folder, no in closed:
                    if _inside(start, folder):
                        return no
                if any(_inside(folder, os.path.dirname(start)) or _inside(folder, start) for folder, _ in closed):
                    return SECRETS
    if tool in CHANGES:
        if not typed:
            if _inside(real, home):
                return PRIVATE
            if hooks_file(path) or hooks_file(real):
                return RULES
            if job and rules_file(path, cwd):
                return JOB_RULES
        kind = secret_shapes.in_a_note(_new_text(given)) if _inside(real, _real(config.CFG["agent_dir"], cwd)) else None
        if kind:
            return NOTE.format(kind)
    return ""


MAC_PRIVATE = ("The assistant's own folder (its settings, the household, its records) is closed at the Mac, "
               "reading included. Say so; don't look for another way to it.")


def at_the_mac(tool: str, given: dict, cwd: str = "") -> str:
    """What's closed to every conversation and job at the Mac, on top of
    check(): reading or searching the assistant's own folder, by a tool or a
    command, and anything passing through it on the way."""
    cwd = cwd or config.CFG["agent_dir"]
    home = _real(str(private_logs.HOME), cwd)
    if tool == "Bash":
        named, over = _touches(str(given.get("command") or ""), cwd, home)
        return MAC_PRIVATE if named or over or re.search(re.escape(Path(home).name) + r"\b",
                                                         str(given.get("command") or ""), re.I) else ""
    if tool in READS + CHANGES + SEARCHES:
        real = _real(str(given.get("file_path") or given.get("notebook_path") or given.get("path") or "."), cwd)
        if _inside(real, home) or tool in SEARCHES and _inside(home, real):
            return MAC_PRIVATE
        if tool in SEARCHES:
            pattern = str(given.get("pattern" if tool == "Glob" else "glob") or "")
            start = _real(os.path.join(real, re.split(r"[*?\[{]", pattern)[0] or "."), cwd)
            if _inside(start, home) or _inside(home, start) or (".." in pattern or pattern.startswith(("/", "~"))) \
                    and _inside(home, os.path.dirname(start)):
                return MAC_PRIVATE
    return ""


NOTE_KINDS = (".md", ".txt", ".csv", ".canvas")
NOTES_TOOL_WRITES = ("mcp__notes__write_note", "mcp__notes__add_to_note", "mcp__notes__change_note")


def job_allows(tool: str, given: dict, cwd: str = "") -> bool:
    """What a background job may do with nobody there to say yes: read, run a
    command that only looks, and write or change a note: a plain text file of
    a note's kind inside the notes folder, never a hidden one or one in a
    hidden folder (git's settings, a tool's settings and the like run things
    later), and never one of the rules files; at the Mac, the same through
    the notes tool. check() has already said no to
    anything closed; this only decides what needs no yes. Searching the web
    needs no yes anywhere, so it isn't decided here."""
    given = given or {}
    if tool in READS + SEARCHES:
        return True
    if tool in NOTES_TOOL_WRITES:
        return True                           # the notes tool keeps to the notes folder itself (notes_tool.py)
    if tool == "Bash":
        return only_looks(str(given.get("command") or ""))
    if tool in CHANGES:
        cwd = cwd or config.CFG["agent_dir"]
        path = str(given.get("file_path") or given.get("notebook_path") or "")
        notes = _real(config.CFG["agent_dir"], "/")
        real = _real(path, cwd)
        if not path or not _inside(real, notes) or real == notes or rules_file(path, cwd) \
                or _inside(real, _real(str(private_logs.HOME), "/")):
            return False
        inside = Path(real[len(notes):].lstrip("/")).parts
        return not any(part.startswith(".") for part in inside) and real.endswith(NOTE_KINDS)
    return False


def stamp(now: datetime | None = None) -> str:
    """The time, put in front of every turn, so nobody guesses at "tonight"."""
    now = now or datetime.now().astimezone()
    return f"Right now it's {now:%A, %B} {now.day}, {now.year} at {now.hour % 12 or 12}:{now:%M %p %Z}."


def main() -> int:
    """A hook in the owner's own Claude Code. A 2 stops the call. If the check
    itself breaks it says so and lets them carry on: they're at the keyboard,
    and may be there to mend it."""
    try:
        call = json.load(sys.stdin)
        if call.get("hook_event_name") == "UserPromptSubmit":
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                                     "additionalContext": stamp()}}))
            return 0
        why = check(str(call.get("tool_name") or ""), call.get("tool_input") or {}, str(call.get("cwd") or ""), typed=True)
    except Exception as e:
        print(f"The assistant's safety check broke ({type(e).__name__}), so this wasn't checked.", file=sys.stderr)
        return 1
    if why:
        print(why, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
