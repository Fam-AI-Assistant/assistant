# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setup's steps, in order, each one its questions as data (setup_engine.py).

  notice        the plain-words "use at your own risk" notice, read and
                answered "I understand" before setup changes anything; the
                date is kept in setup's record (a changed notice asks again)
  claude        Claude Code is on this Mac and signed in to the owner's own
                plan. Setup never signs in for them: it says how, and checks.
  talk key      which key is held to talk, tried right there: macOS asks for the
                microphone and the key, one after the other, in the name of the
                app that will use them (permissions.py)
  this Mac      what's here already: whether this Mac stays awake, and whether
                there's a Home Assistant at home (what_they_have.py)
  name          what the assistant is called
  personality   how it talks: one of a few starting styles, each with what it
                might say, or their own words
  voice         one of three, each of which can be heard first (voice_samples.py)
  premium voice, and after the choices: weather, what to follow, alert email,
  morning recap, traffic, looks, backups
                the extras, each off until it's asked for (setup_extras.py)
  globe         after traffic: a live globe on the Mac's screen, from a program
                the owner puts there (setup_globe.py)
  household     one person, or a household, and who's in it: the owner
                first, then anyone else with what they are (an adult, a
                child or a guest). Nobody is the owner but the person setting
                it up.
  quiet hours   when no background job starts
  memory        the notes folder it keeps its memory in, with the CLAUDE.md
                that says who it is, a first "Start here" note, and the
                checks for the owner's own Claude Code sessions there; and
                Obsidian, the app they're read in, put on this Mac if it isn't
                here (obsidian.py)
  keys          the optional keys for web search, checking web pages and
                checking pictures, typed hidden and saved where only this
                Mac account can open them (credentials.py); never shown,
                logged or put in front of the model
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
  phone         the owner's own iPhone, after the start, since a phone is added
                only while the assistant runs (setup_phone.py)
  Home Assistant
                only if they have it: signing in to it, one light, and where
                that light may be asked for (setup_home.py)
  wake name     waking the phone's app by saying "Hey" and the assistant's name:
                what's worth knowing about the name, the owner's own LiveKit key,
                then the making of what listens for it, which goes on by itself
                (wake_name.py, tools/wake_name). It asks nothing until the app
                can listen
  last check    what's been seen to work here and what hasn't, and a restart
                the owner makes to see it all come back (setup_extras.py)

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
    boot_file, choices, closing_check, config, connections, credentials, household, install_steps, looks, mac_use, obsidian,
    orb_build, permissions, private_logs, setup_extras, setup_globe, setup_home, setup_location, setup_people, setup_phone, setup_record, signin_expiry, vault_scope, voice_samples,
    wake_name,
    what_they_have)
from assistant.setup_engine import (
    DONE, HIDDEN, ONE_OF, WATCH, Asking, DoesntFit, Now, Part, Pick, Problem, Question, Session, Step, card, plain_words, yes_no)
from assistant.setup_extras import a_time as _a_time, clock_words as _clock_words, saved as _saved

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
START_HERE = """# Start here

This folder is {name}'s memory. Each conversation starts fresh, so whatever it
needs to remember is written here.

## Folders

(Nothing yet. Say here what each folder is for as you add them, so the next
conversation can find things.)
"""
# The settings the program reads only when it starts, so changing one of these
# by itself takes a restart (take_hold).
AT_START = ("agent_dir", "ptt_key", "mic_mode", "show_usage", "picture_check", "voice", "elevenlabs", "traffic", "globe")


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
    name = yield Question("name", "Its name:", keep=keep or None, say_it=True, short=True, **plain_words(30), about=(
        "What should your assistant be called? It's the name it answers to and uses for itself.",))
    tell = known and name != keep and _told_apart(s)
    fresh = (yield from _ask_fresh(s, config.CFG["agent_dir"], name, _style(s.answers)[1])) if tell else None
    s.answers["name"] = name
    if known:                                 # the answer about the Mac stays as it was
        household.change(lambda data: {**data, "assistant": name})
    s.save()
    if tell:
        _tell_the_notes(s, fresh)
    return True


def _this_mac(s: Session, part: str) -> Asking:
    here = what_they_have.mac()
    s.say(here.words())
    if here.laptop and (yield yes_no("this Mac.other", "Is there another Mac at home that always stays on, like a Mac mini "
                                     "or an iMac?", False, about=(
            "Your assistant works only while its Mac is awake: with a laptop closed, it does nothing.",))):
        yield Question("this Mac.here", "Go on with this one?", ONE_OF, picks=(Pick("go on here", "Go on here"),), about=(
            "The other one is the better home for it. To use that, stop here, and do the same download and steps there. "
            "What's here does no harm meanwhile, and docs/guide.md says how to take it off.",))
    here = yield from setup_extras.stay_awake("this Mac.sleep", here)
    before = s.answers.get("has") if isinstance(s.answers.get("has"), dict) else {}
    got, about = "look", ("Home Assistant is a free system some homes run their lights, locks and heating with. If you have it, "
                          "a later step connects it, and asks who may do what with it.",)
    while got == "look":
        got = yield Question(
            "this Mac.home assistant", "Do you have Home Assistant?", ONE_OF, about=about,
            keep="yes" if before.get("home assistant") else "no",
            picks=(Pick("yes"), Pick("no", says="Or you don't know what that is."),
                   Pick("look", "look for it", "Listens on your home network for five seconds. macOS may ask whether that's all "
                        "right.", also=("look",))))
        if got == "look":
            s.say("Listening for one...")
            found = what_they_have.home_assistant()
            if found:
                s.say(f"There's one here: {found}.")
                got = "yes"
            about = ("None was heard. If macOS just asked about your network, and you allowed it, look once more.",)
    s.answers["has"] = {"laptop": here.laptop, "home assistant": got == "yes"}
    return True


def _slug(name: str, taken: set[str]) -> str:
    return household.free_id(re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:30].strip("-") or "person", taken)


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
    if was := owner_was.id if owner_was else household.owner_before() if before.problem else None:
        me["id"] = was                        # the same owner, whatever name they give: their lines and records stay
    people = [me]
    if kind == "household":
        others = [x for x in old if x.tier != household.OWNER]
        if others and (yield yes_no("household.same", "Keep them as they are?", True, about=(
                Now("Already listed: " + ", ".join(f"{x.name} ({x.tier})" for x in others)),))):
            people += [{"id": x.id, "name": x.name, "called": list(x.called), "tier": x.tier} for x in others]
        about = ("Each other person is an adult, a child or a guest. That only picks what we'd suggest for them: what each "
                 "one may have is yours to say, in a later step. Until then they can talk to it at the Mac, where nothing of "
                 "yours is open unless you open it.",
                 "Somebody you add is always somebody new, even by the name of someone who was here before: they start with "
                 "nothing of that person's.")
        while (yield yes_no("household.more", "Add someone?", False, about=about)):
            person = yield from _person("other", "Their full name:")
            person["tier"] = yield Question(
                "household.other.tier", "Are they an adult, a child or a guest?", ONE_OF,
                picks=(Pick(household.ADULT, "adult"), Pick(household.KID, "child", also=("kid",)),
                       Pick(household.GUEST, "guest")))
            people.append(person)
            about = ()
    # Someone new never gets an id anyone had before, so they never take over
    # that person's lines, notes, conversation or records.
    taken = {x.id for x in old} | household.used_ids()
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
        # What else is written about somebody (the owner's answers for them, their notes) and about the house stays.
        written = data["people"] if isinstance(data.get("people"), dict) else {}
        folk = {pid: {**(written[pid] if isinstance(written.get(pid), dict) else {}), **d} for pid, d in found.items()}
        kept = {k: v for k, v in data.items() if k != "quiet" or isinstance(v, dict)}
        return {**kept, "version": household.VERSION, "assistant": s.answers.get("name") or household.DEFAULT_NAME,
                "kind": kind, "people": folk, "lines": lines}
    off = [(x, setup_people.lines_of(x.id)) for x in old if x.id not in found and x.tier != household.OWNER]
    if off:                                   # their phones, jobs and reminders go with them, as when one is taken off by itself
        if why := setup_people.damaged():
            s.say(why)
            return False
        yield from setup_people.gone(s, off, lambda: household.change(new))
    else:
        household.change(new)
    _household_notes(s)
    if not household.mac_answered():
        s.undo("the Mac")                     # who's listed changed, so the old answer no longer stands
    if setup_people.unanswered():
        s.undo(setup_people.STEP)             # what each of them may have is asked further on
    return True


def _household_notes(s: Session) -> None:
    """The folder in the notes with a place for each person, once there are notes and more than one person."""
    if not s.answers.get("notes"):
        return                                # the memory step makes it, when the notes are there
    had = vault_scope.folder()
    if (made := vault_scope.make()) and made != had:
        s.say(f"\u201c{made.name}\u201d is in your notes: a place for what you share, and one for each person's own. The assistant "
              "doesn't read one person's to another. You can open any file on this Mac yourself.")


def _style(answers: dict) -> tuple[str, str]:
    """The personality's name ("yours" for their own words), and its words."""
    words = answers.get("personality") or boot_file.WARM
    return next((name for name, theirs in boot_file.STYLES.items() if theirs == words), "yours"), words


def _personality(s: Session, part: str) -> Asking:
    now, keep = _style(s.answers)

    def play(which: str, stopped) -> None:
        voice_samples.play(config.load()["voice"], boot_file.EXAMPLES[which], stopped)
    pick = yield Question(
        "personality", "Which one?", ONE_OF, keep=now, say_it=True, play=play, about=(
            "How should it talk? Pick one to start from, or say it in your own words. (Clean language is its own "
            "choice, in a later step, and holds whichever you pick.)",
            f"With each is what it might say if somebody asked: \u201c{boot_file.ASKED}\u201d"),
        picks=(*(Pick(name, says=f"{words} \u201c{boot_file.EXAMPLES[name]}\u201d", plays=True)
                 for name, words in boot_file.STYLES.items()),
               *((Pick("yours", says=Now(keep)),) if now == "yours" else ()),
               Pick("own", says="Your own words, next. There's no example for those: you hear it once it's running.")))
    words = boot_file.STYLES.get(pick, keep)
    if pick == "own":
        def fits(typed: str) -> str | None:
            got = " ".join(typed.split())
            return got if 10 <= len(got) <= 600 and got.isprintable() else None
        words = yield Question("personality.own", "Say in a sentence or two how you'd like it to talk:", fits=fits, say_it=True,
                               no="A sentence or two, please (10 to 600 letters).")
    tell = words != keep and _told_apart(s)
    fresh = (yield from _ask_fresh(s, config.CFG["agent_dir"], household.assistant_name(), words)) if tell else None
    s.answers["personality"] = words
    s.save()
    if tell:
        _tell_the_notes(s, fresh)
    return True


def _voice(s: Session, part: str) -> Asking:
    cfg, known = config.load(), {v.id for v in voice_samples.VOICES}
    now = cfg["voice"]
    name = s.answers.get("name") or household.assistant_name()

    def play(which: str, stopped) -> None:
        voice_samples.play(which, voice_samples.words(name), stopped)
    pick = yield Question(
        "voice", "Which voice?", ONE_OF, keep=now, say_it=True, play=play, about=(
            "Which voice should it have? They're made on this Mac, so nothing it says goes anywhere to be spoken.",),
        picks=(*(Pick(v.id, v.name, v.says, v.also, plays=True) for v in voice_samples.VOICES),
               *((Pick(now, "yours", Now("The one you have now."), plays=True),) if now not in known else ())))
    config.apply(voice=pick)
    if cfg["elevenlabs"]["enabled"]:
        s.say("Your ElevenLabs voice is on, so that's the one you'll hear. This one steps in when it can't be reached.")
    return True


# ---- quiet hours

USUAL = ("21:30", "07:00")


def _hours_now() -> tuple[str, str] | None:
    hours = household.load().quiet
    return tuple(f"{t.hour:02}:{t.minute:02}" for t in hours) if hours else None


def _quiet(s: Session, part: str) -> Asking:
    if household.load().problem:
        s.say("This waits for who's in the household (the step before).")
        return False
    now, first = _hours_now(), "quiet hours" not in s.when
    keep = {USUAL: "usual", None: "usual" if first else "none"}.get(now, "yours")
    got = yield Question(
        "quiet hours", "Which hours?", ONE_OF, keep=keep, about=(
            "In quiet hours no background job starts, and it doesn't bring things up by itself, like a sign-in that's about to "
            "run out. You can still talk to it.",),
        picks=(Pick("usual", "the usual", f"{_clock_words(USUAL[0])} to {_clock_words(USUAL[1])}. We recommend these.",
                    also=("usual",)),
               *((Pick("yours", "yours", Now(f"What you have now: {_clock_words(now[0])} to {_clock_words(now[1])}.")),)
                 if keep == "yours" else ()),
               Pick("own", "other times", "Say which, next.", also=("other", "own")),
               Pick("none", "none", "It may work, and bring things up, at any hour.")))
    hours = {"usual": USUAL, "yours": now}.get(got)
    if got == "own":
        no, about = "A time with AM or PM, please, like 9:30 PM.", ()
        while not hours or hours[0] == hours[1]:
            start = yield Question("quiet hours.from", "They start at:", fits=_a_time, no=no, about=about,
                                   keep=_clock_words((now or USUAL)[0]))
            end = yield Question("quiet hours.to", "And end at:", fits=_a_time, no=no, keep=_clock_words((now or USUAL)[1]))
            hours, about = (start, end), ("Those are the same time. Which hours are quiet?",)

    def new(data: dict) -> dict:
        data = {k: v for k, v in data.items() if k != "quiet"}
        return {**data, "quiet": {"from": hours[0], "to": hours[1]}} if hours else data
    household.change(new)
    return True


# The notes folder's CLAUDE.md. Whether to write a fresh one is asked before
# anything is saved, so stopping at that question leaves nothing half changed.

def _told_apart(s: Session) -> bool:
    """Whether the notes folder has to be told of a change by itself: the notes
    are there, and the step that writes them down isn't coming after this."""
    return "memory" in s.done or bool(s.only and s.answers.get("notes"))


UNTOUCHED = "untouched"


def _ask_fresh(s: Session, folder: str, name: str, personality: str):
    """If the CLAUDE.md in that notes folder says something else, whether to
    write a fresh one. None when there's nothing to ask. One that's still
    word for word what setup wrote has nothing of theirs in it, so it isn't asked."""
    boot = Path(folder) / "CLAUDE.md"
    there = boot.read_text(encoding="utf-8") if boot.exists() else None
    if there is None or there == boot_file.words(name, personality):
        return None
    if there == boot_file.words(household.assistant_name(), _style(s.answers)[1]):
        return UNTOUCHED
    return (yield yes_no("memory.fresh", "Write a fresh one with this name and personality? The old one is kept as "
                         f"{_kept_as(boot).name}.", False,
                         about=("The notes folder already has a CLAUDE.md (the file that says who the assistant is).",)))


def _kept_as(boot: Path) -> Path:
    """Where the one that's there goes: never over one that was kept before."""
    n, old = 2, boot.with_name("CLAUDE.md.old")
    while old.exists():
        n, old = n + 1, boot.with_name(f"CLAUDE.md.old-{n}")
    return old


def _write_the_notes(s: Session, fresh: bool | str | None) -> list[str]:
    """That file and the checks beside it. `fresh`: what _ask_fresh was told."""
    boot = Path(config.CFG["agent_dir"]) / "CLAUDE.md"
    if fresh:
        if fresh != UNTOUCHED:
            private_logs.write(_kept_as(boot), boot.read_text(encoding="utf-8"))
    elif fresh is False:
        s.say("Your CLAUDE.md is left as it is. If you just picked a new name or personality, it isn't in that file.")
    return boot_file.install(_style(s.answers)[1], again=bool(fresh))


def _tell_the_notes(s: Session, fresh: bool | str | None) -> None:
    """A new name or personality picked by itself: the memory step, which would
    have written it down, isn't coming."""
    if _write_the_notes(s, fresh):
        s.say("Written in the notes folder's CLAUDE.md. It holds from the next conversation on.")


def _short(path: str) -> str:
    home = str(Path.home())
    return "~" + path[len(home):] if path.startswith(home + os.sep) else path


def _folder(typed: str) -> Path:
    """The folder meant: just "Notes" is one in their home folder, not in the program's own."""
    return Path(os.path.abspath(os.path.join(Path.home(), os.path.expanduser(typed))))


def _memory(s: Session, part: str) -> Asking:
    was = config.load()["agent_dir"]
    in_use = (Path(was) / "CLAUDE.md").exists()                  # it works already, so it may stay where it is

    def fits(typed: str) -> str:
        why = obsidian.why_not(_folder(typed))
        if why and not (in_use and _folder(typed) == Path(was)):
            raise DoesntFit(why)
        return typed
    where = yield Question("memory", "Where should the notes folder be?", fits=fits, about=(
        "Its memory is a folder of notes on this Mac, which you read and change in Obsidian, a free app for notes.",),
        keep=_short(was) if in_use or not obsidian.why_not(Path(was)) else obsidian.pick_one() or None)
    folder = _folder(where)
    theirs = False                            # whether there was something in it before
    with contextlib.suppress(OSError):
        theirs = any(f.name != ".DS_Store" for f in folder.iterdir())
    fresh = yield from _ask_fresh(s, str(folder), household.assistant_name(), _style(s.answers)[1])
    bring = obsidian.app() is None and (yield yes_no("memory.obsidian", "Put it on this Mac now?", True, about=(
        "Obsidian isn't here yet, and it's how you see what your assistant remembers. Setup can bring it from its makers "
        "(about 230 MB, from their releases on GitHub), check that it's really theirs and put it in Applications.",
        "It's free, it's an app of its own with its own terms (obsidian.md/terms), and it keeps itself up to date.",
        "Then it opens on your notes, in front of this. Setup is still here behind it: move Obsidian aside to go on, or "
        "right-click the orb and choose the setup line.")))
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
    s.answers["notes"] = True
    s.save()
    _household_notes(s)
    if bring:
        try:
            obsidian.install(s.say)
        except obsidian.NotInstalled as e:
            s.say(str(e))
    if obsidian.app() is None:
        if "memory" in s.done:                # it was finished without, and it still works
            return True
        s.say("The notes are ready, but this step stays open until Obsidian is here.")
        return False
    if not obsidian.is_open(folder):
        yield from _open_in_obsidian(s, folder)
    return True


def _open_in_obsidian(s: Session, folder: Path):
    """The notes, open in it: by itself when Obsidian is new here, and by the
    owner's own hand when it has a list of folders already."""
    s.say("Opening your notes in Obsidian...")
    if obsidian.open_notes(folder):
        s.say("Your notes are open in Obsidian.")
        return
    about = ("Obsidian is on this Mac already and hasn't seen this folder, so you show it once: in Obsidian, choose \"Open "
             "folder as vault\" (File, Open vault, if it shows other notes) and pick the folder below. This goes on by "
             "itself once it's open. If it asks whether you trust what's in the folder, it's yours, and nothing in it runs.",)
    while (got := (yield Question(
            "memory.open", "Open the notes folder in Obsidian.", WATCH, about=about,
            look=lambda: ((Now(f"The folder: {_short(str(folder))}"),), obsidian.is_open(folder)),
            picks=(Pick("open", "open Obsidian again", also=("open",)),
                   Pick("later", "do that later", also=("later", "skip")))))) == "open":
        obsidian.open_notes(folder, wait_s=2)
        about = ()
    s.say("Your notes are open in Obsidian." if got == DONE else
          f"Whenever you like: in Obsidian, \"Open folder as vault\", then {_short(str(folder))}.")


def _keys(s: Session, part: str) -> Asking:
    if not part:
        s.say("Three optional keys, each from your own account with that service. Paste one when asked (it won't show "
              "as you type), or give no answer to skip it. They're saved where only this Mac account can open them. "
              "Web search needs the first two together: with only one of them, it shows nothing. The third is for "
              "pictures, which show beside the orb when you ask for some. They need the first two as well.")
    for key in KEYS:
        if part not in ("", key.secret):
            continue
        there = _saved(key.secret)
        value = yield Question(
            f"keys.{key.secret}", "Paste it, or press Return:", HIDDEN, keep="",
            keep_says="keeps the one that's saved" if there else "skips it",
            about=(f"For {key.what}: your {key.called}." + (" One is saved already; Return keeps it." if there else ""),),
            **setup_extras.A_KEY)
        if value:
            credentials.put(key.secret, value)
            s.kept += 1
            setup_record.note("key", key.name, f"your {key.called.partition(' (')[0]}, in a file of its own")
            s.say("Saved.")
            if key.secret == "google-vision" and not config.load()["picture_check"]:
                config.apply(picture_check=True)      # they said to show them unchecked while there was no key
                s.say("Google looks at every picture before it's shown, from now on.")
    if part != "google-vision" and _saved("brave-search") != _saved("safe-browsing"):
        s.say("Web search won't show anything until both the Brave Search and Safe Browsing keys are saved. "
              "./setup.sh open keys asks for them again.")
    if part in ("", "google-vision") and not _saved("google-vision"):
        unchecked = not config.load()["picture_check"]
        if (yield yes_no("keys.pictures", "Show pictures anyway, with only the search's own strict filter?", unchecked,
                         about=("Without the picture key nobody looks at a picture before it's shown. No means no pictures from the "
                                "web at all.",))) != unchecked:
            config.apply(picture_check=unchecked)
    return True


# ---- the talk key

SETTINGS = {"mic": "System Settings, Privacy & Security, Microphone",
            "keys": "System Settings, Privacy & Security, Input Monitoring"}


def _how_far(now: dict, key: str, who: str) -> tuple[str, ...]:
    """What's happening while the key is tried, in words (permissions.Trying)."""
    state, held = now["state"], key.replace("_", " ")
    if state == "asking" and now.get("mic") == permissions.NOT_ASKED:
        return (f"macOS is asking whether {who} may use the microphone. Click Allow. That box can be behind this window.",)
    if state == "asking" and now.get("mic") != permissions.YES:
        return (f"The microphone is off for {who}. Open {SETTINGS['mic']}, and turn on {who}. This goes on by itself then.",)
    if state == "asking":
        return (f"The microphone works. Now the key: macOS asks whether {who} may notice keys being pressed (it calls that "
                "Input Monitoring, or \"keystrokes from any application\"). It's only used to see your talk key go down and "
                "up; nothing you type is kept.",
                f"Click Open System Settings in macOS's box, or go to {SETTINGS['keys']}, and turn on {who}. It may want your "
                "Mac's password. If the orb covers the switch, drag it aside. If macOS says it has to quit first, let it. This "
                "goes on by itself then.")
    if state == "heard":                      # with no words: with some, it's over
        return ("Nothing was heard that time. Hold the key the whole time you're talking.",)
    return {"starting": ("Getting ready to listen. The first time takes up to a minute...",),
            "ready": (f"Ready. Hold down {held}, say a few words, then let go.",),
            "held": ("Listening. Let go when you're done.",),
            "working": ("Working out what you said...",)}.get(state) or (
        str(now.get("why") or "Something went wrong."), "Start over tries it again.")


def _try_the_key(s: Session, key: str):
    """Hold it, say something, and see what was heard. What to do next: "yes",
    "again", "another" (key), or "skip"."""
    who = permissions.who()
    about = (f"{who} is what macOS calls it below: the part of your assistant that listens. What you say is worked out on "
             "this Mac and forgotten.",)
    with permissions.Trying(permissions.KEY, key) as trying:
        def look() -> tuple[tuple[str, ...], bool]:
            now = trying.now()
            over = now["state"] == "heard" and bool(now.get("words"))
            return () if over else _how_far(now, key, who), over
        while True:
            got = yield Question("talk key.try", "Hold your talk key and say something.", WATCH, about=about, look=look, picks=(
                Pick("settings", "open Settings", also=("settings",)), Pick("again", "start over"),
                Pick("skip", "don't try it", also=("skip",))))
            if got != "settings":
                break
            permissions.open_settings("keys" if trying.now().get("mic") == permissions.YES else "mic")
        words = str(trying.now().get("words") or "") if got == DONE else ""
    if not words:
        return "again" if got == DONE else got
    return (yield Question("talk key.heard", "Is that about right?", ONE_OF, keep="yes", picks=(
        Pick("yes", "yes", "Your talk key works."), Pick("again", "try again", "The same key, once more."),
        Pick("another", "another key", "Pick a different one.")), about=(Now(f"I heard: \u201c{words}\u201d"),)))


def _talk_key(s: Session, part: str) -> Asking:
    cfg, theirs = config.load(), "ptt_key" in config._saved()
    # Home is only the program's own default, so it's kept just when they picked it.
    keep = cfg["ptt_key"] if cfg["ptt_key"] != "home" or theirs else "right_option"
    laptop = what_they_have.mac().laptop
    picks = [Pick(k, says=says) for k, says in TALK_KEYS.items() if k != "home" or not laptop or keep == k]
    if keep not in TALK_KEYS:                 # one they put in the settings themselves
        picks.append(Pick(keep, says=Now("The one you have now.")))
    next_ = "another"
    while next_ in ("again", "another"):
        if next_ == "another":
            key = yield Question(
                "talk key", "Talk key:", ONE_OF, keep=keep, picks=tuple(picks), no="Type one of those names.",
                about=("To talk out loud you hold a key, talk, and let go. Which key? (Not a letter: every press of it, in "
                       "any app, would cut the assistant off and start it listening.)",))
            if not (yield yes_no("talk key.now", "Try it now?", True, about=(
                    "macOS lets a program use the microphone, or notice a key, only if you say so. Trying the key brings up "
                    "both questions now, while you're here.",))):
                break
        next_, keep = (yield from _try_the_key(s, key)), key
        if next_ == "yes":                    # for the last check, which only calls tested what was
            closing_check.heard_now(key)
    config.apply(ptt_key=key)
    s.say(f"The typing page works too, any time: it's at http://127.0.0.1:{cfg['text_chat']['port']}/ while the "
          "assistant is running.")
    return True


def _the_mac(s: Session, part: str) -> Asking:
    def opened() -> list[str]:
        return [household.mac_level(what) for what in connections.NAMES]
    before, ways = opened(), setup_extras.recap_ways()
    if not household.mac_answered():          # an old answer that no longer stands: all of it is asked
        s.all_of_it()
    if not (yield from mac_use.questions(s.say, part)):
        return False
    if opened() != before:
        s.undo("mail and calendar")           # so whether they're connected is looked at again
    setup_extras.ask_the_recap_again(s, ways)
    return True


def _mail_and_calendar(s: Session, part: str) -> Asking:
    if not household.mac_answered():
        s.say("This waits for your answers about the Mac (the step before).")
        return False
    opened = [what for what in connections.NAMES if household.mac_level(what) != household.OFF]
    if not opened:
        s.say("You kept your mail and calendar closed at the Mac, so there's nothing to connect. If you open them later, "
              "setup asks this again.")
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
    else:                                     # no answer keeps the one from before, also in what a backup brought back
        yes = yield yes_no("start", "Start the assistant whenever you log in to this Mac?", s.answers.get("start") != "off")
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


# ---- the wake name

WAKE_NOT_YET, WAKE_NO_PHONE = "not yet", "no phone"               # setup's own answers, besides "on" and "no"
WAKE_CARD = card(
    "Say \u201cHey\u201d and its name, and the app on your iPhone listens, with no button to press.",
    "The app on your phone. A free LiveKit account, no card needed: its voices say the name a few thousand times, and your Mac "
    "learns it from them. The free allowance is about one name a month. Then an hour and a half of this Mac's time, "
    "about 16 GB of room while it works, and 16 GB of memory.",
    "up to you",
    "It isn't perfect. It can miss you, most of all with a TV on, and wake now and then when nobody meant it. LiveKit gets the name, "
    "phrases that sound like it and everyday sentences to say, and nothing else: what the phone hears stays on the phone until it wakes.")
LIVEKIT = "cloud.livekit.io"
LIVEKIT_KEYS = (
    ("livekit-url", "the project's address (it begins with wss://)", re.compile(r"wss://[\w.-]+\.livekit\.cloud/?"),
     "That isn't it. It looks like wss://something.livekit.cloud."),
    ("livekit-key", "the API key", re.compile(r"API\w{6,60}"), "That isn't it. It begins with API, and there are no spaces in it."),
    ("livekit-secret", "the API secret", re.compile(r"[\x21-\x7e]{20,300}"), "That doesn't look like it. It's one long word."))


def _wake_stands(answers: dict) -> bool:
    """Whether the answer still counts: "not yet" doesn't once the app can listen, nor "no phone" once there is one."""
    return not (answers.get("wake name") == WAKE_NOT_YET and wake_name.app_here()
                or answers.get("wake name") == WAKE_NO_PHONE and answers.get("phone") == setup_phone.ON)


def _others() -> list[str]:
    """What everybody at home is called."""
    return [called for p in household.load().people.values() for called in (*p.called, p.name.split()[0])]


def _wake_name(s: Session, part: str) -> Asking:
    if not wake_name.app_here():
        s.say("The app can't be woken by its name in this version yet, so there's nothing to set up. Setup asks about it once it can.")
        s.answers["wake name"] = WAKE_NOT_YET
        return True
    if s.answers.get("phone") != setup_phone.ON:
        s.say("Waking it by its name is for the app on your iPhone, and there isn't one yet. Setup asks about it once there is.")
        s.answers["wake name"] = WAKE_NO_PHONE
        return True
    name = household.assistant_name()
    if install_steps.waking():
        if (yield Question("wake name.working", "Leave it at work?", ONE_OF, keep="leave", about=(
                "It's being made now. The card beside the orb says how far it is.",), picks=(
                Pick("leave", "leave it", also=("yes", "leave")), Pick("stop", "stop it", "The voices are kept, but the learning starts over.", also=("stop",))))) == "stop":
            s.say("It's stopped." if install_steps.stop_wake() else "It didn't stop. Restarting the Mac ends it.")
        s.answers["wake name"] = "on"
        return True
    made = not wake_name.why_not()
    if made:
        s.say(f"\u201cHey {name}\u201d has been made. {wake_name.how_it_did()}")
        got = yield Question("wake name.made", "What now?", ONE_OF, keep="on" if wake_name.on() else "off", about=(
            "Made again, it would come out about the same. The voices are kept, so that costs none of your allowance unless they were "
            "deleted.",), picks=(
                Pick("on", "keep it", "It goes with the app the next time you put that on your phone.", also=("yes", "keep", "leave it")),
                Pick("off", "turn it off", "The app gets none the next time you put it on your phone. It's kept here.", also=("no", "off")),
                Pick("again", "make it again", also=("again",))))
        if got != "again":
            wake_name.turn(got == "on")
            s.answers["wake name"] = "on" if got == "on" else "no"
            return True
    elif not (yield yes_no("wake name", f"Wake it by saying \u201cHey {name}\u201d?", s.answers.get("wake name") == "on",
                           card=WAKE_CARD, title="Its wake name")):
        s.answers["wake name"] = "no"
        return True
    against = wake_name.advice(name, _others())
    if wake_name.unsure(name):
        against.append(f"One was made for it already. {wake_name.how_it_did()} That's too few, and another would come out about the same.")
    if against and not made:
        if not wake_name.words(name) or any(c.isdigit() for c in name):
            s.say(f"{against[0]} Give it another name first (./setup.sh open name), then come back to this.")
            return False
        if (yield Question("wake name.name", "Go on with this name?", ONE_OF, keep="another", about=(
                f"{name} may not do well for this:", *against), picks=(
                Pick("another", "pick another", "Change its name first, then come back to this.", also=("another", "no")),
                Pick("go on", "go on with it", "You can try it, and change the name later. Another name is made from the start.",
                     also=("yes",))))) == "another":
            s.say("Its name is a step of its own: ./setup.sh open name, or its line in the list. Then open this one again.")
            return False
    if not (yield from _livekit(s)):
        return False
    install_steps.start_wake()
    s.answers["wake name"] = "on"
    s.say("It's being made. That takes an hour and a half or so, and goes on by itself: the card beside the orb says how far it is, and "
          "the Mac stays awake for it. When it's done, put the app on your phone again so it has it (./setup.sh open put the app on a phone).")
    return True


def _livekit(s: Session) -> Asking:
    """The owner's own LiveKit key. False if they leave it for later."""
    if all(_saved(k) for k, *_ in LIVEKIT_KEYS) and (yield yes_no(
            "wake name.same key", "Use the LiveKit key that's saved?", True)):
        return True
    about = (f"In a browser, go to {LIVEKIT} and make a free account. It makes a project for you. Open the project's Settings, then API "
             "keys, and create one. It shows three things to copy: the address, the key and the secret.",
             "They're saved where only this Mac account can open them, and used only to have the name said.")
    got = {}
    for saved_as, what, fits, no in LIVEKIT_KEYS:
        got[saved_as] = yield Question(
            f"wake name.{saved_as}", f"Paste {what}:", HIDDEN, keep="", keep_says="leaves this for later", about=about, no=no,
            fits=lambda typed, fits=fits: typed if fits.fullmatch(typed) else None)
        if not got[saved_as]:
            return False
        about = ()
    for saved_as, value in got.items():       # all three or none: they belong together
        credentials.put(saved_as, value)
    s.kept += 1
    setup_record.note("key", "LiveKit's", "your LiveKit project's address, key and secret, in files of their own")
    return True


def _wake_now(_: dict) -> str:
    if not wake_name.app_here():
        return "not in this version yet"
    name = household.assistant_name()
    if install_steps.waking():
        return "being made"
    if wake_name.why_not():
        return "off" if not wake_name.record() else "made, but not heard surely enough" if wake_name.unsure(name) else "needs making again"
    return f"made for {name}" if wake_name.on() else "made, and turned off"


# ---- how each is set now, in a few words -------------------------------------------------------

def _who_now(_: dict) -> str:
    house = household.load()
    others = len(house.people) - 1
    return "" if house.problem else "just you" if others < 1 else f"you and {others} other{'s' if others > 1 else ''}"


def _style_now(answers: dict) -> str:
    name = _style(answers)[0]
    return "your own words" if name == "yours" else name


def _voice_now(_: dict) -> str:
    now = config.load()["voice"]
    return next((v.name for v in voice_samples.VOICES if v.id == now), now)


def _hours_words(_: dict) -> str:
    now = _hours_now()
    return f"{_clock_words(now[0])} to {_clock_words(now[1])}" if now else "none"


def _this_mac_now(answers: dict) -> str:
    has = answers.get("has") if isinstance(answers.get("has"), dict) else {}
    return ("a laptop" if has.get("laptop") else "stays put") + (", Home Assistant at home" if has.get("home assistant") else "")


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
    Step("talk key", _talk_key, lambda _: config.load()["ptt_key"], owner_only=False),
    Step("this Mac", _this_mac, _this_mac_now),
    Step("name", _name, lambda _: household.assistant_name(), owner_only=False, waits=False),
    Step("personality", _personality, _style_now, owner_only=False),
    Step("voice", _voice, _voice_now, owner_only=False),
    Step("premium voice", setup_extras.premium, setup_extras.premium_now),
    Step("household", _household, _who_now, waits=False),
    Step("quiet hours", _quiet, _hours_words),
    Step("memory", _memory, lambda _: _short(config.load()["agent_dir"]), waits=False),
    Step("keys", _keys, parts=tuple(_key_part(k) for k in KEYS)),
    Step("the Mac", _the_mac, parts=tuple(_mac_part(what) for what in household.AT_THE_MAC)),
    Step("mail and calendar", _mail_and_calendar),
    Step("choices", _choices, parts=tuple(_choice_part(c) for c in choices.CHOICES)),
    Step("weather", setup_extras.weather, setup_extras.weather_now),
    Step("what to follow", setup_extras.follow, setup_extras.follow_now, parts=setup_extras.FOLLOWED),
    Step("alert email", setup_extras.email, setup_extras.email_now),
    Step("morning recap", setup_extras.recap, setup_extras.recap_now),
    Step("traffic", setup_extras.traffic, setup_extras.traffic_now),
    Step("globe", setup_globe.globe, setup_globe.globe_now),
    Step("looks", setup_extras.orb_looks, lambda _: looks.words(), owner_only=False),
    Step("backups", setup_extras.backup, setup_extras.backup_now, parts=setup_extras.BACKUPS),
    Step(setup_people.STEP, setup_people.each_person, setup_people.now_words, parts=setup_people.PARTS,
         stands=lambda _: not setup_people.unanswered()),
    Step("start", _start, _start_now),
    Step("phone", setup_phone.phone, setup_phone.phone_now, parts=setup_phone.PARTS, stands=setup_phone.stands),
    Step(setup_location.STEP, setup_location.family_map, setup_location.now_words, parts=setup_location.PARTS, stands=setup_location.stands),
    Step(setup_home.STEP, setup_home.home, setup_home.home_now, parts=setup_home.PARTS, stands=setup_home.stands),
    Step("wake name", _wake_name, _wake_now, stands=_wake_stands),
    Step("last check", setup_extras.last_check, lambda _: closing_check.now_words(),
         stands=lambda _: not closing_check.not_back()),
)


# ---- what can be opened by itself ------------------------------------------------------------------

@dataclass(frozen=True)
class Item:
    name: str
    step: str
    part: str = ""                            # "" for the whole step


def items() -> list[Item]:
    return [i for step in STEPS if step.alone
            for i in (Item(step.name, step.name), *(Item(p.name, step.name, p.key) for p in step.parts if p.there()))]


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
    changed = at_start() != before or permissions.asked_macos        # it only gets a new yes of macOS's as it starts
    permissions.asked_macos = False
    if (changed or renamed) and program.running_with_the_mac():
        say("Starting the assistant again so that takes hold, once it's been quiet for a bit (ten minutes at most)...")
        if install_steps.bring_in():
            return True
        say("It couldn't be started again at a quiet moment, so that takes hold the next time it starts. "
            ".venv/bin/python -m assistant.main agents install starts it again now.")
        return False
    if renamed:
        install_steps.open_orb(new=True)
    if changed:
        say("That takes hold the next time you start it.")
    return True
