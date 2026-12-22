# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setup: the owner's first conversation with their assistant, typed in a Terminal window.

Plain code asks each question and checks each answer, so nothing is skipped
and nothing is decided for the owner. Run it once after start.sh:

  ./setup.sh                 start, or pick up where it stopped
  ./setup.sh again           every step again, with what's saved as the answer to keep
  ./setup.sh show            what's set up and what's left

(./setup.sh is python -m assistant.setup with the program's own Python.)

The steps, in order:
  notice        the plain-words "use at your own risk" notice, read and
                answered "I understand" before setup changes anything; the
                date is kept in setup's record (a changed notice asks again)
  claude        Claude Code is on this Mac and signed in to the owner's own
                plan. Setup never signs in for them: it says how, and checks.
  name          what the assistant is called
  household     one person, or a household, and who's in it: the owner
                first, then anyone else with what they are (an adult, a
                child or a guest). Nobody is the owner but the person setting
                it up.
  personality   how it talks: one of a few starting styles, or their own words
  memory        the notes folder it keeps its memory in, with the CLAUDE.md
                that says who it is, a first "Start here" note, and the
                checks for the owner's own Claude Code sessions there
  keys          the optional keys for web search, checking web pages and
                checking pictures, typed hidden and saved where only this
                Mac account can open them (credentials.py); never shown,
                logged or put in front of the model
  talk key      which key is held to talk
  the Mac       how the owner wants the Mac handled, and what of theirs it
                may open there, item by item (mac_use.py asks it)
  mail and calendar
                only for what they just opened at the Mac: connecting their
                own Gmail and Google Calendar to their own Claude account (at
                claude.ai), and checking they came through (connections.py).
                Setup never signs in for them.
  choices       the rest of the menu (clean language, ask before acting,
                open mic and the two outside-text switches): each with our
                recommendation and its risk (choices.py asks it)
  start         whether it starts with the Mac; no takes out a start set before

Every rule the assistant ships with is our recommended default; the owner
keeps, loosens, tightens or removes any of them. The ones without a switch
are written down in RECOMMENDATIONS.md, for their own Claude Code to change.

Each step is saved as it's finished (setup.json in the assistant's own
folder), so stopping halfway loses nothing. Changing who's in the household
asks the Mac question again, since the old answer no longer stands.

It runs only in a real Terminal window, typed by the owner: never from Claude
Code, a conversation or a background job (and the hooks refuse it there too).
"""
from __future__ import annotations

import getpass
import os
import re
import sys
import textwrap
import time
from pathlib import Path

from assistant import (
    boot_file, choices, config, connections, credentials, household, install_steps, json_state, mac_use, orb_build,
    private_logs, signin_expiry, system_check)

STEPS = ("notice", "claude", "name", "household", "personality", "memory", "keys", "talk key", "the Mac",
         "mail and calendar", "choices", "start")
# The plain-words notice. A plain-words summary only: the LICENSE file governs,
# and this adds no terms to it. NOTICE_DATE changes whenever the words do, so
# the owner is asked again.
NOTICE_DATE = "2026-12-21"
NOTICE = (
    "Use at your own risk. (A plain-words summary; the LICENSE file governs.) This assistant is given away free, "
    "as is, with no warranty of any kind and no support. It runs on an AI model that can misunderstand, make "
    "mistakes, or be steered by text it reads. You decide what it may do and how secure it is: the settings it "
    "ships with are our recommendations, and you can keep, loosen, tighten or remove any of them. You're "
    "responsible for what it does on your Mac, in your accounts and in your home, including anything it does for "
    "you, such as sending mail, changing your calendar, spending on paid services or controlling devices like "
    "locks. To the extent the law allows, the people who wrote and shared it aren't liable for any loss or damage "
    "from using it. The full terms are the GNU Affero General Public License, version 3 or later, sections 15 to "
    "17, in the LICENSE file. Every service you connect, Claude included, is used under your own account and its "
    "own terms.")
UNDERSTOOD = "i understand"
KEYS = (("brave-search", "web search", "Brave Search API key (from api-dashboard.search.brave.com)"),
        ("safe-browsing", "checking web pages before they're opened", "Google Safe Browsing API key"),
        ("google-vision", "checking pictures before they're shown", "Google Cloud Vision API key"))
TIERS = {"adult": household.ADULT, "child": household.KID, "kid": household.KID, "guest": household.GUEST}
TALK_KEYS = ("right_option", "right_cmd", "right_ctrl", "right_shift", "f13", "home")
OBSIDIAN = Path("/Applications/Obsidian.app")
START_HERE = """# Start here

This folder is {name}'s memory. Each conversation starts fresh, so whatever it
needs to remember is written here.

## Folders

(Nothing yet. Say here what each folder is for as you add them, so the next
conversation can find things.)
"""
_YES = {"y", "yes", "yeah", "yep", "sure", "ok", "okay"}
_NO = {"n", "no", "nope", "not now"}


class Stop(Exception):
    """The owner stopped. What's finished is kept."""


# ---- asking ----------------------------------------------------------------------------------

def say(text: str = "") -> None:
    print(text)


def ask(question: str, keep: str = "") -> str:
    """A typed answer. With `keep`, Return keeps it."""
    got = input(f"{question} " + (f"[{keep}] " if keep else "")).strip()
    return got or keep


def yes_no(question: str, keep: bool | None = None) -> bool:
    hint = "(yes or no)" if keep is None else "(YES or no)" if keep else "(yes or NO)"
    while True:
        got = input(f"{question} {hint} ").strip().lower()
        if not got and keep is not None:
            return keep
        if got in _YES or got in _NO:
            return got in _YES
        say("Type yes or no.")


def choose(question: str, answers: dict[str, str], keep: str = "") -> str:
    while True:
        got = ask(question, keep).lower()
        if got in answers:
            return answers[got]
        say("Type one of: " + ", ".join(sorted(answers)) + ".")


def plain_words(question: str, keep: str = "", most: int = 60) -> str:
    """Words the household file will take: printable, not too long."""
    while True:
        got = " ".join(ask(question, keep).split())
        if got and got.isprintable() and len(got) <= most:
            return got
        say(f"That needs to be plain words, {most} letters at most.")


def hidden(question: str) -> str:
    """Typed without showing on the screen."""
    return getpass.getpass(question + " ").strip()


# ---- the saved progress ------------------------------------------------------------------------

def _path() -> Path:
    return private_logs.HOME / "setup.json"


def progress() -> dict:
    got = json_state.read(_path(), {})
    got = got if isinstance(got, dict) else {}
    done = got.get("done") if isinstance(got.get("done"), list) else []
    answers = got.get("answers") if isinstance(got.get("answers"), dict) else {}
    return {"done": [s for s in done if s in STEPS], "answers": answers}


def _save(p: dict) -> None:
    json_state.write(_path(), {"done": p["done"], "answers": p["answers"], "saved": time.strftime("%Y-%m-%d %H:%M")})


def _finished(p: dict, step: str) -> None:
    if step not in p["done"]:
        p["done"].append(step)
    _save(p)


def _undo(p: dict, step: str) -> None:
    p["done"] = [s for s in p["done"] if s != step]
    _save(p)


# ---- the steps -------------------------------------------------------------------------------------

def _change(**values) -> None:
    """Saves settings, and makes the rest of this run see them (boot_file reads
    config.CFG, which is read once when the program starts)."""
    config.change(**values)
    config.CFG.clear()
    config.CFG.update(config.load())


def acknowledged(p: dict | None = None) -> str:
    """When the owner said "I understand" to today's notice, or "" if they haven't."""
    got = (p or progress())["answers"].get("notice")
    ok = isinstance(got, dict) and got.get("wording") == NOTICE_DATE and isinstance(got.get("understood"), str)
    return got["understood"] if ok else ""


def step_notice(p: dict) -> bool:
    when = acknowledged(p)
    if when:
        say(f"You read the notice and said you understand on {when}. (It's in the LICENSE file and the README too.)")
        return True
    say("Before anything is set up, please read this.")
    say("")
    for line in textwrap.wrap(NOTICE, 96):
        say("  " + line)
    say("")
    while True:
        got = " ".join(input('Type "I understand" to go on (Ctrl-C stops, and nothing is changed): ').split())
        if got.lower().rstrip(".!") == UNDERSTOOD:
            p["answers"]["notice"] = {"understood": time.strftime("%Y-%m-%d %H:%M"), "wording": NOTICE_DATE}
            return True
        say('Setup only goes on once you type I understand.')


def step_claude(p: dict) -> bool:
    say("Your assistant thinks with Claude, through Claude Code signed in to your own Claude plan.")
    while True:
        cfg = config.load()
        if not cfg["cli_path"] or not os.path.exists(cfg["cli_path"]):
            say("Claude Code isn't on this Mac yet (or isn't where the settings say). Install it from")
            say("code.claude.com, sign in with your own plan, then come back here.")
        else:
            kind, end, why = signin_expiry.read()
            if kind == "in":
                say(f"Claude Code is signed in, until {end:%B %-d}. It needs signing in again about once a month;")
                say("the assistant warns you ahead of time.")
                return True
            say(f"Claude Code isn't signed in yet ({why}). In another Terminal window type claude, then /login,")
            say("and sign in with your own Claude plan. Setup never signs in for you.")
        if not yes_no("Check again now? (no leaves this step for later)"):
            return False


def step_name(p: dict) -> bool:
    keep = p["answers"].get("name") or (household.assistant_name() if not household.load().problem else "")
    say("What should your assistant be called? It's the name it answers to and uses for itself.")
    p["answers"]["name"] = plain_words("Its name:", keep, most=30)
    raw = _raw_household()
    if raw and not household.load().problem and raw.get("assistant") != p["answers"]["name"]:
        household.save({**raw, "assistant": p["answers"]["name"]})     # the Mac answer stays as it was
    return True


def _slug(name: str, taken: set[str]) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:30].strip("-") or "person"
    pid, n = base, 2
    while pid in taken:
        pid, n = f"{base}-{n}", n + 1
    return pid


def _person(question: str, keep: dict | None = None, whom: str = "them") -> dict:
    name = plain_words(question, (keep or {}).get("name", ""))
    called = plain_words(f"What should it call {whom}? (a first name or nickname)",
                         ((keep or {}).get("called") or [name.split()[0]])[0])
    return {"name": name, "called": [called]}


def step_household(p: dict) -> bool:
    before = household.load()
    old = [] if before.problem else list(before.people.values())
    say("Is this assistant just for you, or for a household?")
    say("  one        just you")
    say("  household  you and others who live with you. You're the owner: only you can change its settings, and")
    say("             what's private to you (your mail, calendar, notes and files) stays yours.")
    keep = before.kind if not before.problem else ""
    kind = choose("one or household?", {"one": "one", "just me": "one", "me": "one", "household": "household",
                                        "family": "household"}, keep)
    owner_was = next((x for x in old if x.tier == household.OWNER), None)
    say("")
    say("You're the owner.")
    me = _person("Your full name:", {"name": owner_was.name, "called": list(owner_was.called)} if owner_was else None,
                 whom="you")
    me["tier"] = household.OWNER
    if owner_was:
        me["id"] = owner_was.id               # the same owner, whatever name they give: their lines and records stay
    people = [me]
    if kind == "household":
        others = [x for x in old if x.tier != household.OWNER]
        if others:
            say("")
            say("Already listed: " + ", ".join(f"{x.name} ({x.tier})" for x in others))
            if yes_no("Keep them as they are?", True):
                people += [{"id": x.id, "name": x.name, "called": list(x.called), "tier": x.tier} for x in others]
        say("")
        say("Each other person is an adult, a child or a guest. In this version they all get what the Mac in the room")
        say("gets (family reminders, and web search filtered for a child), and nothing of yours unless you open it")
        say("at the Mac in a later step.")
        while yes_no("Add someone?", False):
            person = _person("Their full name:")
            person["tier"] = choose("Are they an adult, a child or a guest?", TIERS)
            people.append(person)
    # Someone new never gets an id anyone had before, so they never take over
    # that person's lines, conversation or records.
    taken = {x.id for x in old}
    found = {}
    for person in people:
        pid = person.pop("id", None) or _slug(person["called"][0], taken)
        taken.add(pid)
        found[pid] = person
    raw = _raw_household()
    lines = {lid: d for lid, d in (raw.get("lines") or {}).items()
             if lid == household.MAC or isinstance(d, dict) and d.get("person") in found}
    # Web search is on at the Mac from the start, filtered for a child; it finds nothing until both its keys are saved.
    lines.setdefault(household.MAC, {"shared": True, "device": "the Mac", "on": ["web_search"]})
    data = {"version": household.VERSION, "assistant": p["answers"].get("name") or household.DEFAULT_NAME,
            "kind": kind, "people": found, "lines": lines}
    if isinstance(raw.get("quiet"), dict):
        data["quiet"] = raw["quiet"]
    household.save(data)
    if not household.mac_answered():
        _undo(p, "the Mac")                   # who's listed changed, so the old answer no longer stands
    return True


def _raw_household() -> dict:
    try:
        got = json_state.strict(household.path().read_text(encoding="utf-8"))
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


def step_personality(p: dict) -> bool:
    keep = p["answers"].get("personality") or boot_file.WARM
    now = next((name for name, words in boot_file.STYLES.items() if words == keep), "yours")
    say("How should it talk? Pick one to start from, or say it in your own words. (Clean language is its own")
    say("choice, in a later step, and holds whichever you pick.)")
    say("")
    for name, words in [*boot_file.STYLES.items(), *([("yours", keep)] if now == "yours" else []),
                        ("own", "Your own words, typed next.")]:
        for line in textwrap.wrap(words, 80, initial_indent=f"  {name:<14}", subsequent_indent=" " * 16):
            say(line)
    say("")
    answers = {name: name for name in (*boot_file.STYLES, "own", now)}
    pick = choose("Which one?", answers, now)
    if pick != "own":
        p["answers"]["personality"] = boot_file.STYLES.get(pick, keep)
        return True
    while True:
        words = " ".join(input("Say in a sentence or two how you'd like it to talk: ").split())
        if 10 <= len(words) <= 600 and words.isprintable():
            p["answers"]["personality"] = words
            return True
        say("A sentence or two, please (10 to 600 letters).")


def step_memory(p: dict) -> bool:
    cfg = config.load()
    say("Its memory is a folder of notes on this Mac, which you can open and read in Obsidian.")
    home = str(Path.home())
    shown = "~" + cfg["agent_dir"][len(home):] if cfg["agent_dir"].startswith(home + os.sep) else cfg["agent_dir"]
    where = os.path.abspath(os.path.expanduser(ask("Where should the notes folder be?", shown)))
    if Path(where) != Path(cfg["agent_dir"]):
        _change(agent_dir="~" + where[len(home):] if where.startswith(home + os.sep) else where)
    folder = Path(config.CFG["agent_dir"])
    personality = p["answers"].get("personality") or boot_file.WARM
    boot = folder / "CLAUDE.md"
    if boot.exists() and boot.read_text(encoding="utf-8") != boot_file.words(household.assistant_name(), personality):
        say("The notes folder already has a CLAUDE.md (the file that says who the assistant is).")
        if yes_no("Write a fresh one with this name and personality? The old one is kept as CLAUDE.md.old.", False):
            private_logs.write(folder / "CLAUDE.md.old", boot.read_text(encoding="utf-8"))
            boot.unlink()
        else:
            say("Left as it is. If you just picked a new name or personality, it isn't in that file.")
    did = boot_file.install(personality)
    start = folder / "Start here.md"
    if not start.exists():
        private_logs.write(start, START_HERE.format(name=household.assistant_name()))
        did.append("wrote Start here.md")
    say("Notes folder ready: " + str(folder) + (f" ({', '.join(did)})" if did else ""))
    if not OBSIDIAN.exists():
        say("Obsidian isn't on this Mac yet. Install it from obsidian.md (it's free), then choose")
        say(f"\"Open folder as vault\" and pick {folder}.")
    return True


def step_keys(p: dict) -> bool:
    say("Three optional keys, each from your own account with that service. Paste one when asked (it won't show")
    say("as you type), or press Return to skip it. They're saved where only this Mac account can open them.")
    say("Web search needs the first two together: with only one of them, it shows nothing. The third is for")
    say("pictures, which nothing at the Mac shows yet, so you can leave it for later.")
    for name, what, called in KEYS:
        say("")
        try:
            there = bool(credentials.get(name))
        except (OSError, ValueError):
            there = False
        say(f"For {what}: your {called}." + (" One is saved already; Return keeps it." if there else ""))
        while True:
            value = hidden("Paste it, or press Return:")
            if not value:
                break
            if re.fullmatch(r"[\x21-\x7e]{10,300}", value):
                credentials.put(name, value)
                say("Saved.")
                break
            say("That doesn't look like a key (no spaces, 10 to 300 letters and digits). Try again, or press Return.")
    if _saved("brave-search") != _saved("safe-browsing"):
        say("")
        say("Web search won't show anything until both the Brave Search and Safe Browsing keys are saved.")
        say("./setup.sh again asks for them again.")
    if config.load()["picture_check"] and not _saved("google-vision"):
        say("")
        say("Without the picture key, no pictures from the web are shown at all.")
        if yes_no("Show pictures anyway, with only the search's own strict filter?", False):
            _change(picture_check=False)
    return True


def _saved(name: str) -> bool:
    try:
        return bool(credentials.get(name))
    except (OSError, ValueError):
        return False


def step_talk_key(p: dict) -> bool:
    cfg = config.load()
    say("To talk out loud you hold a key, talk, and let go. Which key? Mac laptops have no Home key.")
    say("  right_option  the Option key on the right (a good choice on a laptop)")
    say("  right_cmd, right_ctrl, right_shift, f13 or home (not a letter: every press of it, in any app,")
    say("  would cut the assistant off and start it listening)")
    # Home is only the program's own default, so it's kept just when they picked it.
    keep = cfg["ptt_key"] if cfg["ptt_key"] != "home" or "ptt_key" in config._saved() else "right_option"
    while True:
        key = ask("Talk key:", keep).lower()
        if key in TALK_KEYS:
            _change(ptt_key=key)
            say("The typing page works too, any time: it's at http://127.0.0.1:"
                f"{cfg['text_chat']['port']}/ while the assistant is running.")
            return True
        say("Type one of those names.")


def step_the_mac(p: dict) -> bool:
    say("Now a few questions about this Mac, so it handles your things the way you want.")
    say("")
    if mac_use.interview() != 0:
        return False
    _undo(p, "mail and calendar")             # what they opened may have changed, so it's looked at again
    return True


def step_mail_and_calendar(p: dict) -> bool:
    if not household.mac_answered():
        say("This waits for your answers about the Mac (the step before).")
        return False
    opened = [what for what in connections.NAMES if household.mac_level(what) != household.OFF]
    if not opened:
        say("You kept your mail and calendar closed at the Mac, the only place this version is talked to, so there's")
        say("nothing to connect. If you open them later (python -m assistant.mac_use), python -m assistant.connections")
        say("says how to connect them.")
        return True
    say(f"You opened your {' and '.join(opened)} at the Mac. That comes through your own Claude account: you connect")
    say("it once at claude.ai, and the assistant never sees a Google password.")
    if "claude" not in p["done"] or signin_expiry.read()[0] != "in":
        say("It comes through Claude Code's sign-in, so that comes first (the Claude step). This step waits for it.")
        return False
    say("")
    say(connections.HOW)
    while True:
        say("")
        say("Checking (a few seconds; nothing is read from them)...")
        got = connections.check()
        for line in connections.describe(got, opened):
            say("  " + line)
        if all(got.get(what) == connections.CONNECTED for what in opened):
            return True
        said = choose("Type again to check again, later to leave this step for later, or done to keep it as it is:",
                      {"again": "again", "later": "later", "done": "done"})
        if said != "again":
            return said == "done"


def step_choices(p: dict) -> bool:
    say("The rest of the menu: how it behaves. Each is our recommendation, and yours to change. Every other rule")
    say("it ships with is written down in RECOMMENDATIONS.md, with why we recommend it; your own Claude Code can")
    say("change any of those.")
    say("")
    return choices.interview() == 0


def _name_the_orb() -> bool:
    """Builds the orb again under the name picked here. True if there's a new one."""
    if not orb_build.ORB_APP.exists() or not orb_build.behind():
        return False
    say("")
    say(f"The orb gets its name now: {household.assistant_name()}.")
    try:
        return orb_build.build(say)
    except orb_build.NotBuilt as e:
        say(f"{e} It keeps the name it had for now. A card beside the orb offers to change it, any time.")
        return False


def step_start(p: dict) -> bool:
    from assistant import main as program
    already = bool(program.agents_set())
    if already:
        yes = yes_no("The assistant starts whenever you log in to this Mac. Keep that? (no stops it now, and takes "
                     "that out)", True)
    else:                                     # Return keeps an earlier no
        yes = yes_no("Start the assistant whenever you log in to this Mac?", "start" not in p["answers"])
    p["answers"]["start"] = "on" if yes else "off"
    renamed = _name_the_orb()
    if yes:
        for line in program.install_agents():
            say(line)
    else:
        for line in program.remove_agents() if already else ():
            say(line)
        if renamed:
            install_steps.open_orb(new=True)
        say("Then start it yourself with ./run.sh in this folder (or ./run.sh --no-voice for typing only).")
    return True


STEP_FNS = {"notice": step_notice, "claude": step_claude, "name": step_name, "household": step_household, "personality": step_personality,
            "memory": step_memory, "keys": step_keys, "talk key": step_talk_key,
            "the Mac": step_the_mac, "mail and calendar": step_mail_and_calendar,
            "choices": step_choices, "start": step_start}


# ---- the whole of it -----------------------------------------------------------------------------------

def describe(p: dict | None = None) -> list[str]:
    p = p or progress()
    left = [s for s in STEPS if s not in p["done"]]
    out = [("Every step is done." if not left else "Done: " + (", ".join(s for s in STEPS if s in p["done"]) or
                                                              "nothing yet") + ". Left: " + ", ".join(left) + ".")]
    probs, fine = system_check.setup()
    out += [f"Needs doing: {x}." for x in probs] + fine
    return out


def what_next() -> str:
    """What to do now, going by whether it's really running or set to start."""
    from assistant import main as program
    if "main" not in program.agents_set():
        return "Next: ./run.sh to try it in this window"
    if not program.running_with_the_mac():
        return ("It's set to start when you log in, but it isn't running right now. python -m assistant.main agents "
                "install starts it")
    cfg = config.load()
    talk = "just talk" if cfg["mic_mode"] == "open" else f"hold your talk key ({cfg['ptt_key']}) and talk"
    return (f"It's running already, so there's nothing to start. Type to it at "
            f"http://127.0.0.1:{cfg['text_chat']['port']}/ or {talk}")


def run(again: bool = False) -> int:
    p = progress()
    if again:
        p["done"] = []
    elif p["done"]:
        say("Picking up where setup stopped. (./setup.sh again goes through every step.)")
    say("Setting up your assistant. Stop any time with Ctrl-C; what's finished is kept.")
    skipped = []
    for step in STEPS:
        if step in p["done"]:
            continue
        say("")
        say(f"== {step[0].upper()}{step[1:]} ==")
        if STEP_FNS[step](p):
            _finished(p, step)
        elif step == "notice":
            return 1                          # nothing is set up before the notice is understood
        else:
            skipped.append(step)
            _save(p)
    say("")
    if skipped:
        say("Left for later: " + ", ".join(skipped) + ". Run ./setup.sh again to finish.")
    else:
        say(f"{household.assistant_name()} is set up.")
    for line in describe(p)[1:]:
        say("  " + line)
    say("")
    say(what_next() + ".")
    say("python -m assistant.system_check, any time, says whether everything's right.")
    return 0 if not skipped else 1


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else "go"
    if cmd == "show":
        for line in describe():
            print(line)
        return 0
    if cmd not in ("go", "again"):
        print("usage: ./setup.sh [again | show]")
        return 2
    if not (sys.stdin.isatty() and sys.stdout.isatty()) or any(
            os.environ.get(k) for k in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")):
        print("Setup is the owner's own, so it only runs in a Terminal window at the Mac, typed by them, never from "
              "Claude Code. Open Terminal, go to this folder and type ./setup.sh")
        return 1
    try:
        return run(again=cmd == "again")
    except (EOFError, KeyboardInterrupt):
        print("\nStopped. What's finished is kept; ./setup.sh picks up from here.")
        return 1
    except household.Problem as e:
        print(f"\nThe household couldn't be saved ({e}). What's finished is kept.")
        return 1
    except (OSError, ValueError) as e:
        print(f"\nThat couldn't be saved ({type(e).__name__}). What's finished is kept.")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
