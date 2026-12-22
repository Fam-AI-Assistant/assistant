# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setup's steps, in order, each one its questions as data (setup_engine.py).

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
  choices       the rest of the menu (clean language, ask before acting, open
                mic, plan usage and the two outside-text switches): each with
                our recommendation and its risk (choices.py asks it)
  start         whether it starts with the Mac; no takes out a start set before

A step's function gives its questions one at a time, saves the answers, and
ends with True, or False to leave it for later. No answer always means "as it is
now". Every step but the notice can be opened alone, and so can each key, each
item at the Mac and each choice (items, find). What a step puts on the Mac is
written down in setup_record.py.
"""
from __future__ import annotations

import contextlib
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

from assistant import (
    boot_file, choices, config, connections, credentials, household, install_steps, mac_use, orb_build, private_logs,
    setup_record, signin_expiry)
from assistant.setup_engine import (
    HIDDEN, ONE_OF, Asking, Now, Part, Pick, Problem, Question, Session, Step, plain_words, yes_no)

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


@dataclass(frozen=True)
class Key:
    secret: str                               # its name in credentials.py
    name: str
    what: str
    called: str


KEYS = (Key("brave-search", "web search key", "web search",
            "Brave Search API key (from api-dashboard.search.brave.com)"),
        Key("safe-browsing", "web page key", "checking web pages before they're opened", "Google Safe Browsing API key"),
        Key("google-vision", "picture key", "checking pictures before they're shown", "Google Cloud Vision API key"))
TALK_KEYS = {"right_option": "The Option key on the right. A good choice on a laptop.", "right_cmd": "", "right_ctrl": "",
             "right_shift": "", "f13": "", "home": "Mac laptops have no Home key."}
OBSIDIAN = Path("/Applications/Obsidian.app")
START_HERE = """# Start here

This folder is {name}'s memory. Each conversation starts fresh, so whatever it
needs to remember is written here.

## Folders

(Nothing yet. Say here what each folder is for as you add them, so the next
conversation can find things.)
"""
# The settings the program reads only when it starts, so changing one of these
# by itself takes a restart (take_hold).
AT_START = ("agent_dir", "ptt_key", "mic_mode", "show_usage", "picture_check")


# ---- the steps -----------------------------------------------------------------------------

def acknowledged(answers: dict) -> str:
    """When the owner said "I understand" to today's notice, or "" if they haven't."""
    got = answers.get("notice")
    ok = isinstance(got, dict) and got.get("wording") == NOTICE_DATE and isinstance(got.get("understood"), str)
    return got["understood"] if ok else ""


def _notice(s: Session, part: str) -> Asking:
    when = acknowledged(s.answers)
    if when:
        s.say(f"You read the notice and said you understand on {when}. (It's in the LICENSE file and the README too.)")
        return True
    yield Question("notice", "Do you understand, and want to go on?", ONE_OF, picks=(Pick("I understand"),),
                   about=("Before anything is set up, please read this.", NOTICE),
                   no="Setup only goes on once you type I understand.")
    s.answers["notice"] = {"understood": time.strftime("%Y-%m-%d %H:%M"), "wording": NOTICE_DATE}
    return True


def _claude(s: Session, part: str) -> Asking:
    s.say("Your assistant thinks with Claude, through Claude Code signed in to your own Claude plan.")
    while True:
        cfg = config.load()
        if not cfg["cli_path"] or not os.path.exists(cfg["cli_path"]):
            wrong = ("Claude Code isn't on this Mac yet (or isn't where the settings say). Install it from "
                     "code.claude.com, sign in with your own plan, then come back here.")
        else:
            kind, end, why = signin_expiry.read()
            if kind == "in":
                s.say(f"Claude Code is signed in, until {end:%B %-d}. It needs signing in again about once a month; "
                      "the assistant warns you ahead of time.")
                return True
            wrong = (f"Claude Code isn't signed in yet ({why}). In another Terminal window type claude, then /login, "
                     "and sign in with your own Claude plan. Setup never signs in for you.")
        if not (yield yes_no("claude", "Check again now? (no leaves this step for later)", about=(wrong,))):
            return False


def _name(s: Session, part: str) -> Asking:
    known = not household.load().problem
    keep = household.assistant_name() if known else s.answers.get("name")
    name = yield Question("name", "Its name:", keep=keep or None, **plain_words(30), about=(
        "What should your assistant be called? It's the name it answers to and uses for itself.",))
    tell = known and name != keep and "memory" in s.done
    fresh = (yield from _ask_fresh(config.CFG["agent_dir"], name, _style(s.answers)[1])) if tell else None
    s.answers["name"] = name
    if known:                                 # the answer about the Mac stays as it was
        household.change(lambda data: {**data, "assistant": name})
    s.save()
    if tell:
        _tell_the_notes(s, fresh)
    return True


def _slug(name: str, taken: set[str]) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:30].strip("-") or "person"
    pid, n = base, 2
    while pid in taken:
        pid, n = f"{base}-{n}", n + 1
    return pid


def _person(key: str, ask: str, keep: household.Person | None = None, whom: str = "them", about: tuple[str, ...] = ()):
    name = yield Question(f"household.{key}.name", ask, keep=keep.name if keep else None, about=about, **plain_words())
    called = yield Question(f"household.{key}.called", f"What should it call {whom}? (a first name or nickname)",
                            keep=keep.called[0] if keep and keep.called else name.split()[0], **plain_words())
    return {"name": name, "called": [called]}


def _household(s: Session, part: str) -> Asking:
    before = household.load()
    old = [] if before.problem else list(before.people.values())
    kind = yield Question(
        "household.kind", "Which is it?", ONE_OF, about=("Is this assistant just for you, or for a household?",),
        picks=(Pick("one", says="Just you.", also=("just me", "me")),
               Pick("household", says="You and others who live with you. You're the owner: only you can change its "
                    "settings, and what's private to you (your mail, calendar, notes and files) stays yours.",
                    also=("family",))),
        keep=before.kind if not before.problem else None)
    owner_was = next((x for x in old if x.tier == household.OWNER), None)
    me = yield from _person("you", "Your full name:", owner_was, whom="you", about=("You're the owner.",))
    me["tier"] = household.OWNER
    if owner_was:
        me["id"] = owner_was.id               # the same owner, whatever name they give: their lines and records stay
    people = [me]
    if kind == "household":
        others = [x for x in old if x.tier != household.OWNER]
        if others and (yield yes_no("household.same", "Keep them as they are?", True, about=(
                Now("Already listed: " + ", ".join(f"{x.name} ({x.tier})" for x in others)),))):
            people += [{"id": x.id, "name": x.name, "called": list(x.called), "tier": x.tier} for x in others]
        about = ("Each other person is an adult, a child or a guest. In this version they all get what the Mac in the "
                 "room gets (family reminders, and web search filtered for a child), and nothing of yours unless you "
                 "open it at the Mac in a later step.",)
        while (yield yes_no("household.more", "Add someone?", False, about=about)):
            person = yield from _person("other", "Their full name:")
            person["tier"] = yield Question(
                "household.other.tier", "Are they an adult, a child or a guest?", ONE_OF,
                picks=(Pick(household.ADULT, "adult"), Pick(household.KID, "child", also=("kid",)),
                       Pick(household.GUEST, "guest")))
            people.append(person)
            about = ()
    # Someone new never gets an id anyone had before, so they never take over
    # that person's lines, conversation or records.
    taken = {x.id for x in old}
    found = {}
    for person in people:
        pid = person.pop("id", None) or _slug(person["called"][0], taken)
        taken.add(pid)
        found[pid] = person

    def new(data: dict) -> dict:
        lines = data["lines"] if isinstance(data.get("lines"), dict) else {}
        lines = {lid: d for lid, d in lines.items()
                 if lid == household.MAC or isinstance(d, dict) and d.get("person") in found}
        # Web search is on at the Mac from the start, filtered for a child; it finds nothing until both its keys are
        # saved.
        lines.setdefault(household.MAC, {"shared": True, "device": "the Mac", "on": ["web_search"]})
        out = {"version": household.VERSION, "assistant": s.answers.get("name") or household.DEFAULT_NAME, "kind": kind,
               "people": found, "lines": lines}
        return {**out, "quiet": data["quiet"]} if isinstance(data.get("quiet"), dict) else out
    household.change(new)
    if not household.mac_answered():
        s.undo("the Mac")                     # who's listed changed, so the old answer no longer stands
    return True


def _style(answers: dict) -> tuple[str, str]:
    """The personality's name ("yours" for their own words), and its words."""
    words = answers.get("personality") or boot_file.WARM
    return next((name for name, theirs in boot_file.STYLES.items() if theirs == words), "yours"), words


def _personality(s: Session, part: str) -> Asking:
    now, keep = _style(s.answers)
    pick = yield Question(
        "personality", "Which one?", ONE_OF, keep=now, about=(
            "How should it talk? Pick one to start from, or say it in your own words. (Clean language is its own "
            "choice, in a later step, and holds whichever you pick.)",),
        picks=(*(Pick(name, says=words) for name, words in boot_file.STYLES.items()),
               *((Pick("yours", says=Now(keep)),) if now == "yours" else ()), Pick("own", says="Your own words, typed next.")))
    words = boot_file.STYLES.get(pick, keep)
    if pick == "own":
        def fits(typed: str) -> str | None:
            got = " ".join(typed.split())
            return got if 10 <= len(got) <= 600 and got.isprintable() else None
        words = yield Question("personality.own", "Say in a sentence or two how you'd like it to talk:", fits=fits,
                               no="A sentence or two, please (10 to 600 letters).")
    tell = words != keep and "memory" in s.done
    fresh = (yield from _ask_fresh(config.CFG["agent_dir"], household.assistant_name(), words)) if tell else None
    s.answers["personality"] = words
    s.save()
    if tell:
        _tell_the_notes(s, fresh)
    return True


# The notes folder's CLAUDE.md. Whether to write a fresh one is asked before
# anything is saved, so stopping at that question leaves nothing half changed.

def _ask_fresh(folder: str, name: str, personality: str):
    """If the CLAUDE.md in that notes folder says something else, whether to
    write a fresh one. None when there's nothing to ask."""
    boot = Path(folder) / "CLAUDE.md"
    if not boot.exists() or boot.read_text(encoding="utf-8") == boot_file.words(name, personality):
        return None
    return (yield yes_no("memory.fresh", "Write a fresh one with this name and personality? The old one is kept as "
                         f"{_kept_as(boot).name}.", False,
                         about=("The notes folder already has a CLAUDE.md (the file that says who the assistant is).",)))


def _kept_as(boot: Path) -> Path:
    """Where the one that's there goes: never over one that was kept before."""
    n, old = 2, boot.with_name("CLAUDE.md.old")
    while old.exists():
        n, old = n + 1, boot.with_name(f"CLAUDE.md.old-{n}")
    return old


def _write_the_notes(s: Session, fresh: bool | None) -> list[str]:
    """That file and the checks beside it. `fresh`: what _ask_fresh was told."""
    boot = Path(config.CFG["agent_dir"]) / "CLAUDE.md"
    if fresh:
        private_logs.write(_kept_as(boot), boot.read_text(encoding="utf-8"))
        boot.unlink()
    elif fresh is False:
        s.say("Your CLAUDE.md is left as it is. If you just picked a new name or personality, it isn't in that file.")
    return boot_file.install(_style(s.answers)[1])


def _tell_the_notes(s: Session, fresh: bool | None) -> None:
    """A new name or personality picked by itself: the memory step, which would
    have written it down, isn't coming."""
    if _write_the_notes(s, fresh):
        s.say("Written in the notes folder's CLAUDE.md. It holds from the next conversation on.")


def _short(path: str) -> str:
    home = str(Path.home())
    return "~" + path[len(home):] if path.startswith(home + os.sep) else path


def _memory(s: Session, part: str) -> Asking:
    was = config.load()["agent_dir"]
    where = yield Question("memory", "Where should the notes folder be?", keep=_short(was), about=(
        "Its memory is a folder of notes on this Mac, which you can open and read in Obsidian.",))
    folder = Path(os.path.abspath(os.path.expanduser(where)))
    theirs = False                            # whether there was something in it before
    with contextlib.suppress(OSError):
        theirs = any(f.name != ".DS_Store" for f in folder.iterdir())
    fresh = yield from _ask_fresh(str(folder), household.assistant_name(), _style(s.answers)[1])
    moved = folder != Path(was)
    if moved:
        config.apply(agent_dir=_short(str(folder)))
    try:
        did = _write_the_notes(s, fresh)
    except BaseException:                     # it can't be used, so the one before stays the one
        if moved:
            config.apply(agent_dir=_short(was))
        raise
    start = folder / "Start here.md"
    if not start.exists():
        private_logs.write(start, START_HERE.format(name=household.assistant_name()))
        did.append("wrote Start here.md")
    setup_record.note("folder", str(folder), "your notes, yours to keep. Setup put in CLAUDE.md, Start here.md and the "
                      "checks in .claude/settings.json, which stop working once the program is gone", before=theirs)
    s.say("Notes folder ready: " + str(folder) + (f" ({', '.join(did)})" if did else ""))
    if moved and Path(was).is_dir():
        s.say(f"What's in {_short(was)} stays there. Move over anything you want it to remember.")
    if not OBSIDIAN.exists():
        s.say("Obsidian isn't on this Mac yet. Install it from obsidian.md (it's free), then choose "
              f"\"Open folder as vault\" and pick {folder}.")
    return True


def _saved(name: str) -> bool:
    try:
        return bool(credentials.get(name))
    except (OSError, ValueError):
        return False


def _keys(s: Session, part: str) -> Asking:
    if not part:
        s.say("Three optional keys, each from your own account with that service. Paste one when asked (it won't show "
              "as you type), or give no answer to skip it. They're saved where only this Mac account can open them. "
              "Web search needs the first two together: with only one of them, it shows nothing. The third is for "
              "pictures, which nothing at the Mac shows yet, so you can leave it for later.")
    for key in KEYS:
        if part not in ("", key.secret):
            continue
        there = _saved(key.secret)
        value = yield Question(
            f"keys.{key.secret}", "Paste it, or press Return:", HIDDEN, keep="",
            keep_says="keeps the one that's saved" if there else "skips it",
            about=(f"For {key.what}: your {key.called}." + (" One is saved already; Return keeps it." if there else ""),),
            fits=lambda typed: typed if re.fullmatch(r"[\x21-\x7e]{10,300}", typed) else None,
            no="That doesn't look like a key (no spaces, 10 to 300 letters and digits). Try again, or press Return.")
        if value:
            credentials.put(key.secret, value)
            s.kept += 1
            setup_record.note("key", key.name, f"your {key.called.partition(' (')[0]}, in a file of its own")
            s.say("Saved.")
    if part != "google-vision" and _saved("brave-search") != _saved("safe-browsing"):
        s.say("Web search won't show anything until both the Brave Search and Safe Browsing keys are saved. "
              "./setup.sh open keys asks for them again.")
    if part in ("", "google-vision") and config.load()["picture_check"] and not _saved("google-vision"):
        if (yield yes_no("keys.pictures", "Show pictures anyway, with only the search's own strict filter?", False,
                         about=("Without the picture key, no pictures from the web are shown at all.",))):
            config.apply(picture_check=False)
    return True


def _talk_key(s: Session, part: str) -> Asking:
    cfg, theirs = config.load(), "ptt_key" in config._saved()
    # Home is only the program's own default, so it's kept just when they picked it.
    keep = cfg["ptt_key"] if cfg["ptt_key"] != "home" or theirs else "right_option"
    picks = [Pick(k, says=says) for k, says in TALK_KEYS.items()]
    if keep not in TALK_KEYS:                 # one they put in the settings themselves
        picks.append(Pick(keep, says=Now("The one you have now.")))
    key = yield Question(
        "talk key", "Talk key:", ONE_OF, keep=keep, picks=tuple(picks), no="Type one of those names.",
        about=("To talk out loud you hold a key, talk, and let go. Which key? (Not a letter: every press of it, in any "
               "app, would cut the assistant off and start it listening.)",))
    config.apply(ptt_key=key)
    s.say(f"The typing page works too, any time: it's at http://127.0.0.1:{cfg['text_chat']['port']}/ while the "
          "assistant is running.")
    return True


def _the_mac(s: Session, part: str) -> Asking:
    def opened() -> list[str]:
        return [household.mac_level(what) for what in connections.NAMES]
    before = opened()
    if not household.mac_answered():          # an old answer that no longer stands: all of it is asked
        s.all_of_it()
    if not (yield from mac_use.questions(s.say, part)):
        return False
    if opened() != before:
        s.undo("mail and calendar")           # so whether they're connected is looked at again
    return True


def _mail_and_calendar(s: Session, part: str) -> Asking:
    if not household.mac_answered():
        s.say("This waits for your answers about the Mac (the step before).")
        return False
    opened = [what for what in connections.NAMES if household.mac_level(what) != household.OFF]
    if not opened:
        s.say("You kept your mail and calendar closed at the Mac, the only place this version is talked to, so "
              "there's nothing to connect. If you open them later, setup asks this again.")
        return True
    s.say(f"You opened your {' and '.join(opened)} at the Mac. That comes through your own Claude account: you connect "
          "it once at claude.ai, and the assistant never sees a Google password.")
    if signin_expiry.read()[0] != "in":
        s.say("It comes through Claude Code's sign-in, so that comes first (the Claude step). This step waits for it.")
        return False
    return (yield from connections.questions(s.say, opened))


def _choices(s: Session, part: str) -> Asking:
    if not part:
        s.say("The rest of the menu: how it behaves. Each is our recommendation, and yours to change. Every other rule "
              "it ships with is written down in RECOMMENDATIONS.md, with why we recommend it; your own Claude Code can "
              "change any of those.")
    if choices.problem():                     # all of them are asked then
        s.all_of_it()
    return (yield from choices.questions(s.say, part))


def _start(s: Session, part: str) -> Asking:
    from assistant import main as program
    already = bool(program.agents_set())
    if already:
        yes = yield yes_no("start", "Start the assistant whenever you log in to this Mac?", True, about=(
            Now("It does that now. No takes that out, and stops it."),))
    else:                                     # no answer keeps an earlier no
        yes = yield yes_no("start", "Start the assistant whenever you log in to this Mac?", "start" not in s.answers)
    s.answers["start"] = "on" if yes else "off"
    renamed = name_the_orb(s.say)
    if yes:
        for line in program.install_agents():
            s.say(line)
    else:
        for line in program.remove_agents() if already else ():
            s.say(line)
        if renamed:
            install_steps.open_orb(new=True)
        s.say("Then start it yourself with ./run.sh in this folder (or ./run.sh --no-voice for typing only).")
    return True


# ---- how each is set now, in a few words -------------------------------------------------------

def _who_now(_: dict) -> str:
    house = household.load()
    others = len(house.people) - 1
    return "" if house.problem else "just you" if others < 1 else f"you and {others} other{'s' if others > 1 else ''}"


def _style_now(answers: dict) -> str:
    name = _style(answers)[0]
    return "your own words" if name == "yours" else name


def _start_now(_: dict) -> str:
    from assistant import main as program
    return "when you log in" if program.agents_set() else "when you start it yourself"


def _key_part(key: Key) -> Part:
    return Part(key.secret, key.name, lambda: "saved" if _saved(key.secret) else "not saved")


def _mac_part(what: str) -> Part:
    return Part(what, mac_use.SHORT[what], lambda: mac_use.how_far(what, household.mac_level(what)))


def _choice_part(c: choices.Choice) -> Part:
    return Part(c.key, c.name[0].lower() + c.name[1:], lambda: choices.get(c.key))


STEPS = (
    Step("notice", _notice, alone=False, stands=lambda answers: bool(acknowledged(answers)), waits=False),
    Step("claude", _claude),
    Step("name", _name, lambda _: household.assistant_name(), owner_only=False, waits=False),
    Step("household", _household, _who_now, waits=False),
    Step("personality", _personality, _style_now, owner_only=False),
    Step("memory", _memory, lambda _: _short(config.load()["agent_dir"]), waits=False),
    Step("keys", _keys, parts=tuple(_key_part(k) for k in KEYS)),
    Step("talk key", _talk_key, lambda _: config.load()["ptt_key"], owner_only=False),
    Step("the Mac", _the_mac, parts=tuple(_mac_part(what) for what in household.AT_THE_MAC)),
    Step("mail and calendar", _mail_and_calendar),
    Step("choices", _choices, parts=tuple(_choice_part(c) for c in choices.CHOICES)),
    Step("start", _start, _start_now),
)


# ---- what can be opened by itself ------------------------------------------------------------------

@dataclass(frozen=True)
class Item:
    name: str
    step: str
    part: str = ""                            # "" for the whole step


def items() -> list[Item]:
    return [i for step in STEPS if step.alone
            for i in (Item(step.name, step.name), *(Item(p.name, step.name, p.key) for p in step.parts))]


def find(words: str) -> Item | None:
    """The one the owner means, by its number in the list, its name, or a part
    of its name that only one has."""
    words, every = " ".join(words.lower().split()), items()
    if words.isdecimal():
        return every[int(words) - 1] if 0 < int(words) <= len(every) else None
    named = [i for i in every if i.name.lower() == words] or [i for i in every if words and words in i.name.lower()]
    return named[0] if len(named) == 1 else None


def set_to(item: Item, record: dict) -> str:
    """How it's set now, in a few words, or when it was last answered."""
    step = next(s for s in STEPS if s.name == item.step)
    if item.part:
        return next(p for p in step.parts if p.key == item.part).now()
    if item.step not in record["done"]:
        return "not done yet"
    return (step.now(record["answers"]) if step.now else "") or f"answered {record['when'].get(item.step, 'before')}"


def went_wrong(e: Exception) -> str:
    """What stopped a session, in words for the owner."""
    if isinstance(e, Problem):
        return str(e)
    why = f"The household couldn't be saved ({e})" if isinstance(e, household.Problem) else \
        f"That couldn't be saved ({type(e).__name__})"
    return why + ". What's finished is kept."


# ---- afterwards --------------------------------------------------------------------------------------

def name_the_orb(say) -> bool:
    """Builds the orb again under the name picked here. True if there's a new one."""
    if not orb_build.ORB_APP.exists() or not orb_build.behind():
        return False
    say(f"The orb gets its name now: {household.assistant_name()}.")
    try:
        return orb_build.build(say)
    except orb_build.NotBuilt as e:
        say(f"{e} It keeps the name it had for now. A card beside the orb offers to change it, any time.")
        return False


def at_start() -> dict:
    """Those settings as they stand, for take_hold. Called once a session has
    opened: another window may have changed them since this one started, so
    they're read again first."""
    config.again()
    return {k: config.CFG[k] for k in AT_START}


def take_hold(say, finished: list[str], before: dict) -> bool:
    """Something changed by itself is only read when the program starts: starts it
    again, at a moment that cuts nothing off. `before`: at_start() from before
    the questions. False if it couldn't be started again."""
    from assistant import main as program
    if "start" in finished:                   # that step has just started it
        return True
    renamed = "name" in finished and name_the_orb(say)
    changed = at_start() != before
    if (changed or renamed) and program.running_with_the_mac():
        say("Starting the assistant again so that takes hold, once it's been quiet for a bit (ten minutes at most)...")
        if install_steps.bring_in():
            return True
        say("It couldn't be started again at a quiet moment, so that takes hold the next time it starts. "
            "python -m assistant.main agents install starts it again now.")
        return False
    if renamed:
        install_steps.open_orb(new=True)
    if changed:
        say("That takes hold the next time you start it.")
    return True
