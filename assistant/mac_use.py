# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""How the owner wants their Mac handled, and what of theirs it may open there:
asked, never assumed.

The Mac might sit in a family room, or it might be an always-on Mac only the
owner ever uses. We don't know, so setup asks the owner and does what they
pick. Typed by the owner at the Mac's keyboard, in a Terminal window:

  python -m assistant.mac_use          ask the questions (again)
  python -m assistant.mac_use show     what's chosen now, and what it opens
  python -m assistant.mac_use close    close everything at the Mac again
  python -m assistant.mac_use alerts   the security alerts you haven't seen,
                                       and clearing them once you have

It only runs in a real Terminal window, so no conversation or background job
can answer it (and the hooks refuse the command there too).

Setup asks them too, all of them or one item opened by itself (./setup.sh open).

The menu, item by item (household.MAC_ITEMS): each shows what it does, what it
takes, our recommendation and the risk in plain words, then does what the
owner picks. Whether others use the Mac changes only our recommendation and
how strongly the risk is put: on a Mac others use, we recommend keeping it all
closed, and the owner can still open any of it. Asked again, Return keeps each
item the way it is now. What was never opened stays closed on Return, whatever
we recommend.

Every item is asked (household.AT_THE_MAC): their mail, calendar and notes
(off, reading, or reading and changing), and background jobs, documents, the
briefing, the self-check, spending and the shell (off or on). lockdown.py says
what each grant gives. The Mac's line still belongs to nobody in particular
whatever the answer: what's opened is a grant on that line, never the owner's
own line.

After those comes what whoever is at the Mac may look up: the filter, how many
searches a day, how long the log is kept, scary pictures, and the shared lists
(setup_people.py). Until that's answered it stays as it has been: filtered, no
daily number, and a log of 90 days.

Not answered yet means closed. Adding or taking someone off the household list,
or a different owner, puts it back to closed until the owner answers again.
Opening anything further is told to the owner as a security alert, which
closing it on the Mac's panel doesn't clear: the owner reads and clears those
here, at the keyboard (alerts), since no phone is a normal setup, or by opening
them on their own phone (all but the ones about the phones). Anyone at
the keyboard could do the same, so an alert you never saw cleared is worth a
question. Closing or a lapse also starts the Mac's conversation over, with
nothing carried from before (brain.py).

Everything here is our recommendation, and the owner's to change.
"""
from __future__ import annotations

import os
import sys
import time
from dataclasses import dataclass

from assistant import alerts, household, json_state, messages, setup_engine, setup_people

OFF, READ, CHANGE, ON = household.OFF, household.READ, household.CHANGE, household.ON
SHARED_RISK = "Others use this Mac: anyone in the room, children included, could ask for this."


@dataclass(frozen=True)
class Item:
    name: str                                 # "your mail"
    what: str
    needs: str
    alone: str                                # our recommendation when only the owner uses the Mac
    risk: str
    acting: str = ""                          # the word for its change level ("sending"), if it has one
    doing: str = ""                           # what changing lets it do ("send mail")


MENU = {
    "mail": Item("your mail", "Reads your Gmail when asked; with sending picked, it also sends mail, asking yes or no "
                 "out loud first.", "Gmail connected to your Claude account at claude.ai (setup's next step says how).",
                 "up to you", "Anyone at the Mac can ask it to read your mail, or to send mail as you.",
                 "sending", "send mail"),
    "calendar": Item("your calendar", "Reads your Google Calendar when asked; with changing picked, it also adds "
                     "and changes events, asking yes or no out loud first.",
                     "Google Calendar connected to your Claude account at claude.ai (setup's next step says how).",
                     "up to you", "Anyone at the Mac can read your events, or change them.", "changing",
                     "change events"),
    "notes": Item("your notes", "Reads your notes folder when asked; with writing picked, it also writes there. "
                  "Nothing outside that folder.",
                  "Nothing more: a notes-only tool, kept inside your notes folder, away from its setup and hidden "
                  "files.", "on",
                  "Anyone at the Mac can ask about anything in your notes, and what it reads on the web or in mail "
                  "can end up written there.", "writing", "write notes"),
    "jobs": Item("background jobs", "\"Look into this and get back to me\": work it does on its own and reports "
                 "back.", "Nothing more.", "on",
                 "Jobs run unattended and use your plan's limits, anyone at the Mac can start one, and what a job "
                 "brings back from the web is treated as outside text."),
    "documents": Item("documents on screen", "Makes documents, puts them up beside the orb and keeps "
                      "them.", "Nothing more.", "on",
                      "Whatever goes up is visible to whoever's in the room."),
    "briefing": Item("the morning briefing", "Puts together a morning briefing and shows it beside the orb when "
                     "asked: the weather, headlines, the markets, your teams and reminders.", "Nothing more.", "on",
                     "It shows your day on the shared screen."),
    "upkeep": Item("the self-check by voice", "Says whether it's working and which services and keys are set up.",
                   "Nothing more.", "on", "It shows which services and keys are set up, nothing secret."),
    "paid": Item("spending past the free searches", "Lets someone at the Mac say yes to a paid search; it asks "
                 "each time, out loud.", "Nothing more.", "on",
                 "Whoever's at the Mac, a child included, can say yes to a paid search."),
    "files": Item("the shell and the Mac's files", "Background jobs started at the Mac get Claude Code's own file and "
                  "shell tools, as a job on your own line has: reading any file this Mac account can, running "
                  "commands that only look, and writing notes. The quick conversation never has them.",
                  "Background jobs opened here too.", "off, even on a Mac only you use",
                  "Anyone at the Mac could have a job read any file this Mac account can (your documents, other "
                  "apps' files) and bring back what's in it, and text it reads (a web page, an email) could steer "
                  "what it looks for. A job here has nobody to say yes, so it doesn't change or delete your files, "
                  "and the assistant's own folder, where these choices live, stays closed to it, reading included; "
                  "those checks go by patterns, though, and a clever command could find a way they don't name."),
}
# What each is called when it's opened by itself (setup_steps.py).
SHORT = {"mail": "mail", "calendar": "calendar", "notes": "notes", "jobs": "background jobs", "documents": "documents",
         "briefing": "morning briefing", "upkeep": "self-check", "paid": "paid searches", "files": "shell and files"}
_RANK = {OFF: 0, READ: 1, ON: 2, CHANGE: 2}


def _say(text: str = "") -> None:
    print(text)


def _level_words(what: str, level: str) -> str:
    item = MENU[what]
    if level == OFF:
        return "closed here."
    if level == READ:
        return "anyone at the Mac can ask about it (reading only)."
    if level == CHANGE:
        return (f"anyone at the Mac can ask about it, and ask it to {item.doing} (it asks yes or no first, unless "
                "you turned off Ask before acting, and whoever is there can answer).")
    return "on here: anyone at the Mac can use it."


def describe(house: household.Household | None = None) -> list[str]:
    """What's chosen now and what it opens, in plain words."""
    house = house or household.load()
    if house.problem:
        return [f"The household file can't be used ({house.problem}), so nothing private is open at the Mac."]
    looks_up = [w for w in (setup_people.mac_words(),) if w]
    if not household.mac_answered():
        return ["Not answered yet, so nothing private to you is open at the Mac. "
                "Run .venv/bin/python -m assistant.mac_use to answer.", *looks_up]
    out = ["You said only you use this Mac." if house.mac_use.get("only_owner") is True
           else "You said others use this Mac, so anyone in the room could ask for what's open here."]
    for what in household.AT_THE_MAC:
        name = MENU[what].name
        out.append(f"{name[0].upper()}{name[1:]}: " + _level_words(what, household.mac_level(what)))
    later = [MENU[w].name for w in household.MAC_ITEMS if w not in household.AT_THE_MAC]
    if later:
        out.append("Not offered here yet, so closed: " + ", ".join(later) + ".")
    return out + looks_up


def _save(answer: dict, was: dict | None = None) -> None:
    """`was`: the answer these questions started from. If it's another one by
    now (closed from another window, say), nothing is saved over it."""
    def same(data: dict) -> dict:
        there = data.get("mac_use")
        if was is not None and (there if isinstance(there, dict) else {}) != was:
            raise household.Problem("how this Mac is used was changed somewhere else while you were answering")
        return data
    household.change(same, mac_use=answer)
    try:                                      # made here, at the keyboard, and told here (_tell): not told twice
        json_state.write(household.folder(household.MAC) / "mac-told.json", {"state": household.mac_state()})
    except OSError:
        pass


def _open_now() -> dict[str, str]:
    return {what: household.mac_level(what) for what in household.AT_THE_MAC}


def _tell(before: dict[str, str], after: dict[str, str]) -> None:
    """Opening anything more than was really open is told to the owner every
    way that works, as a security alert that stays on the owner-hasn't-seen
    list, so a change they didn't make at the keyboard doesn't go unnoticed."""
    opened = [MENU[w].name.removeprefix("your ") for w in household.AT_THE_MAC if _RANK[after[w]] > _RANK[before[w]]]
    if opened:
        alerts.owner("Your Mac settings changed",
                     "At the Mac's keyboard, your " + " and ".join(opened) + " were opened further at the Mac. If "
                     "that wasn't you, run .venv/bin/python -m assistant.mac_use close there.", security=True)


def how_far(what: str, level: str) -> str:
    """A level in the menu's own words."""
    return {OFF: "closed", READ: "reading only", CHANGE: f"reading and {MENU[what].acting}", ON: "on"}[level]


def _pick(what: str, others: bool, now: str = OFF):
    """One item on the menu: its card, then the owner's pick. No answer keeps it
    as it is `now`, so going through the questions again changes nothing by itself."""
    item = MENU[what]
    levels = household.MAC_ITEMS[what]
    name = f"{item.name[0].upper()}{item.name[1:]}"
    picks = [setup_engine.Pick(OFF, "closed", also=("close", "off", "no"))]
    if CHANGE in levels:
        ask = f"{name} here: closed, reading only, or reading and {item.acting}?"
        picks += [setup_engine.Pick(READ, "read", also=("reading",)),
                  setup_engine.Pick(CHANGE, item.acting, also=("both",))]
    else:
        ask = f"{name} here: on or closed?"
        picks.insert(0, setup_engine.Pick(ON, "on", also=("yes", "open")))
    level = yield setup_engine.Question(
        f"the Mac.{what}", ask, setup_engine.ONE_OF, title=name, picks=tuple(picks), keep=now,
        card=setup_engine.card(item.what, item.needs, "closed, since others use this Mac" if others else item.alone,
                               f"{SHARED_RISK} {item.risk}" if others else item.risk),
        keep_says="leaves it closed" if now == OFF else f"keeps it as it is, {how_far(what, now)}")
    return level


def questions(say, part: str = ""):
    """The questions, one at a time (setup_engine.py). `part`: only that item,
    if the rest of the owner's answer still stands. If it doesn't, they're all
    asked. Nothing is saved until the last one."""
    house = household.load()
    if house.problem:
        say(f"The household file can't be used yet ({house.problem}). Finish setting up the household first.")
        return False
    before = _open_now()                      # all closed when an old answer no longer stands
    stands = household.mac_answered()
    was_only_owner = house.mac_use.get("only_owner") if stands else None
    if part and not stands:
        say("How this Mac is used hasn't been answered since the household was last changed, so all of it is asked.")
        part = ""
    if part:
        others, asked = not was_only_owner, (part,)
    else:
        others = yield from _who(say, house, was_only_owner)
        asked = household.AT_THE_MAC if (yield from _open_any(say, others, was_only_owner, before)) else ()
    levels = dict(before) if part else {what: OFF for what in household.AT_THE_MAC}
    for what in asked:
        levels[what] = yield from _pick(what, others, before[what])
        if levels[what] == CHANGE:
            say(f"Before {MENU[what].acting} anything it asks yes or no out loud (unless you turn off Ask before "
                "acting), and whoever is at the Mac can answer.")
    later = [MENU[w].name for w in household.MAC_ITEMS if w not in household.AT_THE_MAC]
    if later and not part:
        say("Not offered here yet, so closed: " + ", ".join(later) + ".")
    looks_up = None if part else (yield from setup_people.the_mac())
    _save({"only_owner": not others, "people": sorted(house.people), "owner": household.owner().id,
           "answered": time.strftime("%Y-%m-%d %H:%M"), **levels}, was=house.mac_use)
    _tell(before, _open_now())
    setup_people.save_the_mac(looks_up)
    say("")
    say("Saved. Here's what's open now:")
    for line in describe():
        say("  " + line)
    return True


def _who(say, house: household.Household, was_only_owner: bool | None):
    """Whether anyone but the owner uses this Mac."""
    others = yield setup_engine.yes_no(
        "the Mac.others", "Does anyone besides you ever use this Mac or talk to the assistant here, even now and then "
        "(family, guests, a sitter)?", None if was_only_owner is None else not was_only_owner,
        about=("A few questions about this Mac. Nothing is decided for you, and you can change your answers any time.",
               "The assistant at the Mac answers whoever is talking to it. It can't tell voices apart, so anything it "
               "can reach here, anyone at the Mac can ask about.",
               "Saying \"go deep\" or setting an effort level uses your plan faster, so those work here only while "
               "nobody but you uses this Mac."))
    named = [p.name for p in house.people.values() if p.tier != household.OWNER]
    if not others and named:
        others = not (yield setup_engine.yes_no(
            "the Mac.sure", "To be sure: none of them use this Mac or talk to the assistant here?", was_only_owner or None,
            about=(setup_engine.Now("Your household list also has " + ", ".join(named) + "."),)))
    return others


def _open_any(say, others: bool, was_only_owner: bool | None, before: dict[str, str]):
    """Whether to go through the items. If not, they're all closed."""
    opened = [f"{MENU[w].name} ({how_far(w, before[w])})" for w in household.AT_THE_MAC if before[w] != OFF]
    if not others:
        say("Then you choose what of yours the assistant may reach here. Remember: if anyone else ever does sit "
            "down or talk to it here, they could ask about it too. No answer leaves an item the way it is now.")
        return True
    if opened:
        # When the Mac was theirs alone when they opened these, it takes a real answer, not just Return.
        return not (yield setup_engine.yes_no(
            "the Mac.close", "Close everything private to you here, as we recommend?", None if was_only_owner else False,
            about=(setup_engine.Now("Open here now: " + ", ".join(opened) + "."),
                   "On a Mac others use we recommend closing it all: anyone in the room, children included, could ask "
                   "for it. It's your call, though. Say no to go through them one at a time; each stays as it is "
                   "unless you change it.")))
    return not (yield setup_engine.yes_no(
        "the Mac.closed", "Keep everything private to you closed here, as we recommend?", True,
        about=("Then we recommend keeping everything private to you closed here: anyone in the room, children "
               "included, could ask for it. It's your call, though. Your things are on your own phone if you set the "
               "app up.",)))


def close() -> int:
    """Written even while the household file has a problem it can still be read
    through (other accounts able to open it, say), so mending the file later
    can't bring an old answer back. If it can't be written, it says so."""
    house = household.load()
    owner = household.owner()
    try:
        data = household.raw()
        people = sorted(data.get("people") or {}) if isinstance(data.get("people"), dict) else []
        _save({"only_owner": False, "people": people, "owner": owner.id if owner else None,
               "answered": time.strftime("%Y-%m-%d %H:%M"), **{what: OFF for what in household.MAC_ITEMS}})
    except (OSError, ValueError, TypeError, AttributeError, household.Problem) as e:
        _say(f"It couldn't be closed ({house.problem or type(e).__name__}). Nothing private is open at the Mac while "
             "the household file can't be used, but mend the file and run close again.")
        return 1
    _say("Closed. Nothing private to you is open at the Mac now.")
    return 0


def alerts_at_the_keyboard() -> int:
    """The security alerts the owner hasn't cleared, oldest first, then one yes
    to clear them all, on the owner's phone too. With no phone this is the
    only place they're cleared; a phone can clear all but the ones about the
    phones themselves (messages.seen_by_owner)."""
    waiting = messages.waiting_for_owner(whole=True)
    if not waiting:
        _say("No security alerts waiting for you.")
        return 0
    _say(f"Security alerts you haven't cleared ({len(waiting)}), oldest first:")
    for m in waiting:
        when = time.strftime("%b %-d, %-I:%M %p", time.localtime(float(m.get("at") or 0)))
        _say("")
        _say(f"  {when}  {m.get('title') or 'Alert'}")
        for line in str(m.get("body") or "").splitlines():
            if line.strip():
                _say("    " + line.strip())
    _say("")
    _say("If any of these wasn't you, look into it before clearing: .venv/bin/python -m assistant.mac_use show says what's")
    _say("open now, and .venv/bin/python -m assistant.mac_use close closes it all.")
    clear = setup_engine.yes_no("alerts.clear", "Clear these now that you've seen them? (yes or NO)", False)
    while True:
        try:
            yes = clear.read(input(clear.ask + " "))
            break
        except setup_engine.DoesntFit as e:
            _say(str(e))
    if not yes:
        _say("Left as they are.")
        return 0
    done = messages.clear_for_owner([m["id"] for m in waiting if m.get("id")])
    _say(f"Cleared {len(done)}." if done else "They couldn't be cleared; the list may be damaged. Nothing changed.")
    return 0 if done else 1


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else "ask"
    if cmd == "show":
        for line in describe():
            print(line)
        return 0
    if cmd not in ("ask", "close", "alerts"):
        print("usage: .venv/bin/python -m assistant.mac_use [ask | show | close | alerts]")
        return 2
    if not (sys.stdin.isatty() and sys.stdout.isatty()) or any(
            os.environ.get(k) for k in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")):
        print("This is the owner's own answer, so it only runs in a Terminal window at the Mac, typed by them, "
              "never from Claude Code.")
        return 1
    if cmd == "ask":
        from assistant import setup           # it asks these too, so it comes the other way round
        return setup.one("the Mac")
    try:
        return {"close": close, "alerts": alerts_at_the_keyboard}[cmd]()
    except (EOFError, KeyboardInterrupt):
        print("\nStopped. Nothing changed.")
        return 1
    except (OSError, ValueError) as e:
        print(f"That couldn't be saved ({type(e).__name__}). Nothing changed.")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
