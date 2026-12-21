# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""How the owner wants their Mac handled: asked, never assumed.

The Mac might sit in a family room, or it might be an always-on Mac only the
owner ever uses. We don't know, so setup asks the owner and does what they
pick. Typed by the owner at the Mac's keyboard, in a Terminal window:

  python -m assistant.mac_use          ask the questions (again)
  python -m assistant.mac_use show     what's chosen now, and what it opens
  python -m assistant.mac_use close    close everything at the Mac again

It only runs in a real Terminal window, so no conversation or background job
can answer it (and the hooks refuse the command there too).

What can be opened at the Mac, and only if the owner says nobody else uses it
or talks to the assistant there:

  their mail       off, reading, or reading and sending
  their calendar   off, reading, or reading and changing

Nothing else. The Mac's line still belongs to nobody in particular: it never
gets the shell, the Mac's files, background jobs, settings, spending or the
self-check, whatever the answer. Their notes aren't offered: nothing in this
version reads notes without also opening the Mac's files. Cameras and the
alarm aren't asked about either: this version doesn't reach them yet, and when
it does, the question comes only for a household that has them.

Not answered yet means closed. Adding or taking someone off the household list,
or a different owner, puts it back to closed until the owner answers again.
Opening anything further is told to the owner as a security alert, which
closing it on the Mac's panel doesn't clear. Closing or a lapse also starts
the Mac's conversation over, with nothing carried from before (brain.py).
"""
from __future__ import annotations

import json
import os
import sys
import time

from assistant import alerts, household, json_state

WHAT = {"mail": ("mail", "sending", "send mail"), "calendar": ("calendar", "changing", "change events")}
_YES = {"y", "yes", "yeah", "yep", "sure"}
_NO = {"n", "no", "nope"}


def _say(text: str = "") -> None:
    print(text)


def _ask(question: str, answers: dict[str, str]) -> str:
    """Asks until one of the answers' keys is typed. Ctrl-C or the end of input stops everything."""
    while True:
        got = input(question + " ").strip().lower()
        if got in answers:
            return answers[got]
        _say("Type one of: " + ", ".join(sorted(answers)) + ".")


def _yes_no(question: str) -> bool:
    return _ask(question + " (yes or no)", {**{w: "yes" for w in _YES}, **{w: "no" for w in _NO}}) == "yes"


def describe(house: household.Household | None = None) -> list[str]:
    """What's chosen now and what it opens, in plain words."""
    house = house or household.load()
    if house.problem:
        return [f"The household file can't be used ({house.problem}), so nothing private is open at the Mac."]
    if not household.mac_answered():
        return ["Not answered yet, so nothing private to you is open at the Mac. "
                "Run python -m assistant.mac_use to answer."]
    if house.mac_use.get("only_owner") is not True:
        return ["You said others use this Mac, so nothing private to you is open here."]
    out = ["You said only you use this Mac."]
    for what, (name, _, doing) in WHAT.items():
        level = household.mac_level(what)
        out.append(f"Your {name}: " + {household.OFF: "closed here.",
                                       household.READ: "anyone at the Mac can ask about it (reading only).",
                                       household.CHANGE: f"anyone at the Mac can ask about it, and ask it to {doing} "
                                                         "(it asks yes or no first, and whoever is there can answer)."
                                       }[level])
    out.append("Always closed here: your notes, the Mac's files and shell, background jobs, settings and spending.")
    return out


def _raw() -> dict:
    text = household.path().read_text(encoding="utf-8")
    return json_state.strict(text)


def _save(answer: dict) -> None:
    household.save(_raw(), mac_use=answer)


def _open_now() -> dict[str, str]:
    return {what: household.mac_level(what) for what in household.AT_THE_MAC}


def _tell(before: dict[str, str], after: dict[str, str]) -> None:
    """Opening anything more than was really open is told to the owner every
    way that works, as a security alert that stays on the owner-hasn't-seen
    list, so a change they didn't make at the keyboard doesn't go unnoticed."""
    rank = {household.OFF: 0, household.READ: 1, household.CHANGE: 2}
    opened = [WHAT[w][0] for w in household.AT_THE_MAC if rank[after[w]] > rank[before[w]]]
    if opened:
        alerts.owner("Your Mac settings changed",
                     "At the Mac's keyboard, your " + " and ".join(opened) + " were opened further at the Mac. If "
                     "that wasn't you, run python -m assistant.mac_use close there.", security=True)


def interview() -> int:
    house = household.load()
    if house.problem:
        _say(f"The household file can't be used yet ({house.problem}). Finish setting up the household first.")
        return 1
    before = _open_now()
    _say("A few questions about this Mac. Nothing is decided for you, and you can run this again any time.")
    _say("")
    _say("The assistant at the Mac answers whoever is talking to it. It can't tell voices apart, so anything it can")
    _say("reach here, anyone at the Mac can ask about.")
    _say("")
    others = _yes_no("Does anyone besides you ever use this Mac or talk to the assistant here, even now and then "
                     "(family, guests, a sitter)?")
    if not others:
        named = [p.name for p in house.people.values() if p.tier != household.OWNER]
        if named:
            others = not _yes_no("Your household list also has " + ", ".join(named)
                                 + ". To be sure: none of them use this Mac or talk to the assistant here?")
    answer = {"only_owner": not others, "people": sorted(house.people), "owner": household.owner().id,
              "answered": time.strftime("%Y-%m-%d %H:%M")}
    if others:
        for what in household.AT_THE_MAC:
            answer[what] = household.OFF
        _say("")
        _say("Then your mail and calendar stay closed here, so nobody else at the Mac can ask about them.")
        _say("They're on your own phone if you set the app up. You can run this again if that changes.")
    else:
        _say("")
        _say("Then you can choose what of yours the assistant may reach here. Remember: if anyone else ever does")
        _say("sit down or talk to it here, they could ask about it too.")
        for what, (name, acting, _) in WHAT.items():
            _say("")
            answer[what] = _ask(f"Your {name} at this Mac: closed, reading only, or reading and {acting}? "
                                f"(closed / read / {acting})",
                                {"closed": household.OFF, "off": household.OFF, "no": household.OFF,
                                 "read": household.READ, "reading": household.READ,
                                 acting: household.CHANGE, "both": household.CHANGE})
            if answer[what] == household.CHANGE:
                _say(f"Before {acting} anything it asks yes or no out loud, and whoever is at the Mac can answer.")
        _say("")
        _say("Your notes stay closed here: this version can't open them without also opening the Mac's files.")
    _save(answer)
    _tell(before, _open_now())
    _say("")
    _say("Saved. Here's what's open now:")
    for line in describe():
        _say("  " + line)
    return 0


def close() -> int:
    """Written even while the household file has a problem it can still be read
    through (other accounts able to open it, say), so mending the file later
    can't bring an old answer back. If it can't be written, it says so."""
    house = household.load()
    owner = household.owner()
    try:
        data = _raw()
        people = sorted(data.get("people") or {}) if isinstance(data.get("people"), dict) else []
        _save({"only_owner": False, "people": people, "owner": owner.id if owner else None,
               "answered": time.strftime("%Y-%m-%d %H:%M"), **{what: household.OFF for what in household.AT_THE_MAC}})
    except (OSError, ValueError, TypeError, AttributeError, household.Problem) as e:
        _say(f"It couldn't be closed ({house.problem or type(e).__name__}). Nothing private is open at the Mac while "
             "the household file can't be used, but mend the file and run close again.")
        return 1
    _say("Closed. Nothing private to you is open at the Mac now.")
    return 0


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else "ask"
    if cmd == "show":
        for line in describe():
            print(line)
        return 0
    if cmd not in ("ask", "close"):
        print("usage: python -m assistant.mac_use [ask | show | close]")
        return 2
    if not (sys.stdin.isatty() and sys.stdout.isatty()) or any(
            os.environ.get(k) for k in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")):
        print("This is the owner's own answer, so it only runs in a Terminal window at the Mac, typed by them, "
              "never from Claude Code.")
        return 1
    try:
        return interview() if cmd == "ask" else close()
    except (EOFError, KeyboardInterrupt):
        print("\nStopped. Nothing changed.")
        return 1
    except (OSError, ValueError, household.Problem, json.JSONDecodeError) as e:
        print(f"That couldn't be saved ({type(e).__name__}). Nothing changed.")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
