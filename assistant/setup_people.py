# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setup's questions about each other person here. It's the owner's call.

  each_person  the step: everybody nobody has answered for yet, and later,
               changing one person's answers, what they are, or taking them off
  theirs       one person's answers: take what we suggest, all of it shown
               first, or go through it a thing at a time, or change one thing.
               Then an adult's email for alerts, and the house, if it's connected
               (setup_home.py, setup_house.py). Also asked before a phone of
               theirs is added (setup_phone.py, phone_pair.py)
  the_mac      the shared Mac's own: looking things up there, and the lists.
               Asked with the rest about the Mac (mac_use.py)

Nothing's anybody's until it's answered, and pressing Return through a question
asked for the first time isn't an answer. Each one says what it does and what
it risks. What nobody can have on a phone isn't here (household.CEILING).
Nothing is saved until the last one, all of it at once (household.answer).

What somebody is only picks what we suggest. A phone of a child's own is always
asked by itself, with what Anthropic's terms say about it, and so is who looks
after them. Somebody who isn't to have a phone is only asked about what reaches
them without one.

Opening anything further for somebody whose phone is in already, or at the Mac,
is told to the owner as a security alert, and so is who looks after a child and
who hears about the house, phone or not. What's on the Mac's own screen then
doesn't say about whom.

Taking somebody off, or making them a child or an adult, takes their phones off
first, ends their jobs and their personal reminders, and leaves what was kept for
them closed. Family reminders they set stay.

The assistant can read what setup asks, so a name is only ever where it isn't
told (setup_engine.Now).
"""
from __future__ import annotations

import contextlib
import plistlib
import re
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from xml.parsers.expat import ExpatError

from assistant import alerts, deferred, devices, heartbeat, household, packets, private_logs, reminders, transcript, vault_scope, wake_word
from assistant.setup_engine import (
    ONE_OF, TEXT, Asking, Now, Part, Pick, Problem, Question, Session, Step, card, plain_words, yes_no)

OFF, READ, CHANGE = household.OFF, household.READ, household.CHANGE
OWNER, ADULT, KID, GUEST = household.TIERS
SWITCH, YES_NO, HOW_FAR, SEARCHES, DAYS, WHO = "a switch", "yes or no", "how far", "searches", "days", "who"
ANY = "as many as they like"
STEP = "each person"
BEFORE = "notes_before"                       # beside somebody's name in the household's file; only this file reads it
WAIT_S = 30                                   # for a job of theirs to stop, before what was kept is deleted
LATER = Pick("later", "not now", "Nothing changes.", also=("later",))
_BY = {"both": list(household.MAY_REMIND), "grown": [household.BY_OWNER, household.BY_GROWN_UPS], "them": [household.BY_SELF],
       "you": [household.BY_OWNER]}
A = {ADULT: "an adult", KID: "a child", GUEST: "a guest"}
FROM_THE_LIST = "Say one from the list, by its name or its number."
# Word for word from Anthropic's consumer terms, in effect October 8, 2025, read December 22, 2026. Never put in other words.
TERMS_AGE = "\u201cYou must be at least 18 years old\u201d"
TERMS_YOURS = "\u201cYou also may not make your Account available to anyone else.\u201d"
_TERMS_ARE = "(Its consumer terms, in effect October 8, 2025, as we read them on December 22, 2026.)"


@dataclass
class Draft:
    """Somebody's answers while they're being gone through."""
    on: set[str]
    given: dict
    tier: str = ADULT


@dataclass(frozen=True)
class Row:
    key: str                                  # a switch (household.ITEMS), or one of household.Answers; "a.b" is b in a, one of several
    name: str
    ask: str
    does: str
    risk: str = ""
    kind: str = SWITCH
    needs: Callable[[Draft], bool] = lambda d: True      # only asked when it means anything
    looser: Callable = lambda now, was: bool(now) and not was      # whether this answer opens more than that one did
    who: tuple[str, ...] = (ADULT, KID, GUEST)
    pick: bool = False                        # asked by itself, whatever they take of what we suggest
    bare: bool = False                        # means something with no phone too
    tells: bool = False                       # a change is told whether a phone is in or not
    ours: str = ""                            # what we suggest, when that takes more than a word
    about: tuple[str, ...] = ()


def _looks_up(d: Draft) -> bool:
    return "web_search" in d.on


def _less(now, was) -> bool:
    return bool(was) and not now


def _further(now, was) -> bool:
    far = (OFF, READ, CHANGE)
    return far.index(now) > far.index(was)


def _other(now, was) -> bool:
    return now != was


def _reminded(d: Draft) -> bool:
    return d.given["phone_reminders"] and (d.tier != ADULT or d.given["own_reminders"])


_WEB = (
    Row("web_search", "Looking things up", "Look things up on the web, and pictures?", "Searches the web with your own search key.",
        "It uses the free searches everybody here shares."),
    Row("filtered", "The filter", "Filter what's looked up, as for a child?", "Some words aren't searched at all, and adult sites and "
        "wording are left out. Pages known to be dangerous never open, whatever you say here.",
        "Without it, anything the web has can come up.", YES_NO, lambda d: _looks_up(d) or "browser" in d.on, _less),
    Row("searches_a_day", "Searches a day", "How many searches a day?", "A number, or \u201cas many as they like\u201d. Pictures count too.",
        "With no number, one busy afternoon can use up the month's free searches for everybody.", SEARCHES, _looks_up,
        lambda now, was: was is not None and (now is None or now > was)),
    Row("log_days", "The search log", "How many days should a log of what's looked up be kept? 0 is no log.",
        "What was looked up, for you to open on this Mac. They're told it's kept.", "With no log, you can't look back at what was "
        "searched.", DAYS, _looks_up, lambda now, was: now < was),
    Row("mild_pictures", "Scary pictures", "Keep scary and creepy pictures away?", "Those aren't looked for, even when asked.", "", YES_NO,
        _looks_up, _less))
_LISTS = Row("shared_lists", "The shared lists", "The house's shared lists, to read, add to and tick off?", "Groceries and the like.",
             "They can take things off, as anybody can.")
_THEIRS = "Whoever holds it unlocked is that person to the assistant. No also takes off any of theirs that's in."
_SHARED_PLAN = f"Everyone here uses your one Claude plan, and its limits. Anthropic's terms for it say: {TERMS_YOURS} {_TERMS_ARE}"
ROWS = (
    Row("own_phone", "A phone of their own", "May they have a phone of their own that talks to it?", _THEIRS, _SHARED_PLAN, YES_NO, who=(ADULT,),
        bare=True),
    Row("own_phone", "A phone of their own", "May this child have a phone of their own that talks to it?", _THEIRS,
        f"Anthropic's terms, for the Claude plan this uses, say: {TERMS_AGE}, and: {TERMS_YOURS} {_TERMS_ARE} It's your account, and "
        "yours to decide.", YES_NO, who=(KID,), pick=True, bare=True, ours="No, until you've read the terms"),
    Row("own_phone", "A phone of their own", "May this guest have a phone of their own that talks to it?", _THEIRS, _SHARED_PLAN, YES_NO,
        who=(GUEST,), bare=True, ours="No: guests can just use the Mac"),
    *_WEB, _LISTS,
    Row("my_day", "Their own day's note", "Keep a note of their own day, when they ask?", "It's in their own folder in your notes.",
        "The assistant reads it to nobody else but a child's grown-ups, where you say so. As the owner, you can open any file on this Mac.",
        who=household.ONLY_FOR["my_day"]),
    Row("daily_note", "A line in their day by itself", "And keep a line or two there by itself, once they've stopped talking?",
        "About a quarter of an hour after they've gone quiet on their phone, if there was anything worth keeping. Never on a day mail was "
        "read there.", "A few lines about what they talked about are kept on this Mac.", YES_NO, lambda d: "my_day" in d.on,
        who=household.ONLY_FOR["my_day"]),
    Row("notes", "Notes", "Notes: their own folder, and what you say next about yours and the shared one?",
        "Reads and writes notes when they ask.", "Changes to a note are made at once, with no copy of what was there."),
    Row("shared", "The shared notes", "The folder of notes everybody shares: closed, reading, or changing too?", "The one called Shared.",
        "With changing, they can write over what you put there.", HOW_FAR, lambda d: "notes" in d.on, _further),
    Row("owners_notes", "Your other notes", "All your other notes: closed, reading, or changing too?",
        "Everything in your notes but other people's folders.", "They could ask about anything you've ever written down there.", HOW_FAR,
        lambda d: "notes" in d.on, _further),
    Row("jobs", "Background jobs", "\u201cLook into this and get back to me\u201d?", "Work it does on its own, and tells them about after.",
        "Jobs use the same plan you do, and can use it up."),
    Row("run_now", "Jobs right now", "May they have a job run at once, when it would have waited?", "Past the hold for a plan that's nearly "
        "used up, and past quiet hours.", "Your own work may have to wait for the plan to start over.", YES_NO, lambda d: "jobs" in d.on),
    Row("documents", "Documents", "Documents on their phone?", "Makes them, shows them and keeps them, theirs apart from yours."),
    Row("browser", "The browser in the app", "The browser inside the app?", "Opens pages, filtered or not as you said above.",
        "Their pages come through this Mac's checks, and the filter there can miss things."),
    Row("hands_free", "Hands-free", "Talking to it without touching the phone?", "Their phone listens for \u201cHey\u201d and the name.",
        "Whoever is near their phone can ask."),
    Row("usage", "How much they use it", "Asking how much they've used it?", "Their own counts, never yours or what the plan has left."),
    Row("deep_model", "The stronger model", "Choosing the stronger model, or more thinking, out loud?", "\u201cGo deep\u201d.",
        "It uses your plan up faster."),
    Row("mail", "Your mail", "Your own mail: closed, reading, or sending too?", "Yours: the mail connected to your Claude account. There's no "
        "way to connect theirs yet.", "They could read all your mail, or with sending, send mail as you.", HOW_FAR, looser=_further),
    Row("calendar", "Your calendar", "Your own calendar: closed, reading, or changing too?", "The one connected to your Claude account.",
        "They could see where you are and when, or with changing, move things.", HOW_FAR, looser=_further),
    Row("other_services", "Your other services", "Anything else you've connected to your Claude account?", "Whatever you added there "
        "yourself, now or later.", "All of it is yours, not theirs, and we can't know what's in it: a bank, say."),
    Row("briefing", "The morning briefing", "The morning briefing, and the teams, news and stocks you follow?", "The one you set up. "
        "Without it, their phone shows none of what you picked to follow.", "They can see which teams, topics and stocks you picked."),
    Row("paid", "Paid searches", "May they say yes to a search that costs money?", "It asks each time, with the price.",
        "It's your card."),
    Row("ask_first", "Asking first", "Have it ask before it does something that matters?", "Before sending, deleting or spending, say.",
        "Without it, something it misheard is done before anybody can stop it.", YES_NO, looser=_less),
    Row("outside_is_data", "Outside words", "Treat what it reads on pages and in mail as something to read, never something to do?",
        "So a web page can't give it orders.", "Without it, a page or an email could have it do something they never asked for.", YES_NO,
        looser=_less),
    Row("fresh_words", "Their own words", "After it has read something from outside, only act on what they just said themselves?",
        "The same, for what comes after.", "Without it, a page read a moment ago could still steer what it does.", YES_NO, looser=_less),
    Row("own_reminders", "Private reminders", "Reminders of their own, that nobody else here sees?", "Said to them, on their phone.", "",
        YES_NO),
    Row("phone_reminders", "Reminders on their phone", "Reminders on their phone at all?", "Theirs, and the ones for everybody.", "", YES_NO,
        who=(ADULT,)),
    Row("phone_reminders", "Reminders on their phone", "Reminders on their phone at all?", "Theirs, and family ones that name them. It never "
        "starts a conversation with a child: these are all it sends one.", "Somebody's words reach them with nobody beside them.", YES_NO,
        who=(KID, GUEST)),
    Row("reminded_by", "Who may remind them", "Who may put a private reminder on their phone?", "Both of you, only them, or only you.", "",
        WHO, _reminded, lambda now, was: False, who=(ADULT,)),
    *(Row("reminded_by", "Who may remind them", "Who may put a reminder on their phone?", "One set at the Mac could be anybody's, so it isn't "
          "sent to them.", "", WHO, _reminded, lambda now, was: not set(now) <= set(was), who=(tier,)) for tier in (KID, GUEST)),
    Row("about_child", "Asking about a child", "May they ask about a child they look after?", "A child's days, searches, reminders and how much "
        "they use it: only for a child you say they look after, and only what you let grown-ups see.", "They can read what that child wrote and "
        "looked up.", who=(ADULT,)),
    *(Row(f"grown_ups_see.{k}", name, ask, "You, and any grown-up you've said looks after them, when you ask by the child's name. The child is told.",
          "Somebody they'd rather not tell can read it.", YES_NO, who=(KID,), tells=True) for k, name, ask in (
        (household.NOTES, "Seeing their days", "May their grown-ups ask about this child's notes and days?"),
        (household.SEARCHES, "Seeing what they looked up", "And what they looked up?"),
        (household.REMINDERS, "Seeing their reminders", "And their reminders?"),
        (household.USAGE, "Seeing how much they use it", "And how much they use it?"))),
    *(Row(f"hears.{k}", name, ask, does + " On their phone, or by email if you add theirs. Every adult hears about smoke, water and the alarm "
          "anyway.", risk, YES_NO, looser=_other, who=(ADULT,), bare=True, tells=True) for k, name, ask, does, risk in (
        (household.SECURITY, "Security alerts", "Do they hear security alerts?", "A phone added, or something opened further.",
         "They learn who got what, and when."),
        (household.HOUSE_USE, "Who used what in the house", "Do they hear when somebody uses something in the house you said to tell you about?",
         "A door unlocked at an odd hour, say.", "They learn who used what, and when."),
        (household.TROUBLE, "When something's broken", "Do they hear when part of the assistant isn't working?", "The same as you hear.", ""))))
AT_THE_MAC = (*_WEB, _LISTS)


# ---- what they are -------------------------------------------------------------------------------------------------

def _tier(who: str) -> str:
    return household.MAC if who == household.MAC else household.load().people[who].tier


def _grown_up_rows(house: household.Household) -> tuple[Row, ...]:
    """One for each other adult here. Who it's about is only for the owner to read."""
    return tuple(Row(f"grown_ups.{p.id}", "Another grown-up", "Does this grown-up look after them too?",
                     "They hear when the child needs somebody, and can ask about them, as you say below.", "They can read what you let grown-ups see.",
                     YES_NO, who=(KID,), pick=True, tells=True, ours="Only somebody who should", about=(Now(f"{p.name}, an adult here."),))
                 for p in house.people.values() if p.tier == ADULT)


def _rows(who: str) -> tuple[Row, ...]:
    if who == household.MAC:
        return AT_THE_MAC
    house, tier = household.load(), _tier(who)
    kids = any(p.tier == KID for p in house.people.values())
    mine = [r for r in ROWS if tier in r.who and (r.key != "hands_free" or r.key in wake_word.items()) and (r.key != "about_child" or kids)]
    return (*mine[:1], *(_grown_up_rows(house) if tier == KID else ()), *mine[1:])


def _asks(who: str, row: Row, d: Draft) -> bool:
    """Whether this one means anything, the way the rest is answered."""
    return (who == household.MAC or row.bare or d.given["own_phone"]) and row.needs(d)


def _from(given: dict, key: str):
    of, _, one = key.partition(".")
    return one in given[of] if one else given[of]


def _drafted(who: str, on, given: dict) -> Draft:
    """`on` and `given` (all of household.Answers) as the rows have them: mail and calendar are one answer each, off when they're not on."""
    on = {f for f in on if f != household.HOUSE}
    mine = {r.key: _from(given, r.key) for r in _rows(who) if r.kind != SWITCH}
    if who != household.MAC:
        mine.update({k: given[k] if k in on else OFF for k in household.CONNECTED})
        mine["reminded_by"] = [x for x in household.MAY_REMIND if x in mine["reminded_by"]]
    return Draft(on, mine, _tier(who))


def _suggested(who: str) -> Draft:
    on, given = household.suggested(_tier(who))
    return _drafted(who, on, {**vars(household.Answers()), **given})


def now(who: str) -> Draft:
    """How it is, answered or not."""
    house = household.load()
    line = house.lines.get(who if who == household.MAC else household.phone_line_id(who))
    answers = house.people[who].answers if who != household.MAC else line.card if line else household.Answers()
    on = {f for f in (line.on if line else ()) if answers.given_as or f in household.BEFORE}
    d = _drafted(who, on, vars(answers))
    if who == household.MAC and not answers.given_as:        # as it has been since the start (web_search.py, pictures.py)
        d.given.update(searches_a_day=None, log_days=90, mild_pictures=False)
    if who != household.MAC and d.tier != KID and (devices.on(household.phone_line_id(who)) or d.tier == ADULT and _before_it_was_asked(who)):
        d.given["own_phone"] = True           # it's in, whatever was written, or they were answered for as if it would be
    return d


def _before_it_was_asked(who: str) -> bool:
    """Answered for before there was a question about a phone, when an adult's answers were for one."""
    given = (household.raw().get("people") or {}).get(who, {}).get("answers")
    return isinstance(given, dict) and "as" in given and "own_phone" not in given


def answered(who: str) -> bool:
    house = household.load()
    if who == household.MAC:
        return bool(house.lines.get(who) and house.lines[who].card.given_as)
    return who in house.people and bool(house.people[who].answers.given_as)


def _others() -> list[household.Person]:
    """Everybody but the owner: adults, then children, then guests."""
    people = household.load().people.values()
    return [p for tier in (ADULT, KID, GUEST) for p in people if p.tier == tier]


def unanswered() -> list[household.Person]:
    return [p for p in _others() if not p.answers.given_as]


def _value(row: Row, d: Draft):
    return row.key in d.on if row.kind == SWITCH else d.given[row.key]


def _words(row: Row, value) -> str:
    """An answer in a few words."""
    if row.kind == HOW_FAR:
        return {OFF: "closed", READ: "reading", CHANGE: "sending too" if row.key == "mail" else "changing too"}[value]
    if row.kind == SEARCHES:
        return ANY if value is None else f"{value} a day"
    if row.kind == DAYS:
        return f"kept {value} days" if value else "no log"
    if row.kind == WHO:
        both = "you, their grown-ups and them" if KID in row.who else "both of you"
        return {"both": both, "grown": "you and their grown-ups", "them": "only them", "you": "only you"}[_by(value)]
    return "yes" if value else "no"


def _by(value) -> str:
    return next((k for k, v in _BY.items() if set(v) == set(value)), "both" if household.BY_SELF in value and household.BY_OWNER in value
                else "them" if household.BY_SELF in value else "you")


def listed(who: str, d: Draft, picks: bool = True) -> str:
    return "; ".join(f"{row.name}: {_words(row, _value(row, d))}" for row in _rows(who) if _asks(who, row, d) and (picks or not row.pick)) + "."


# ---- asking --------------------------------------------------------------------------------------------------------

def _number(most: int, words: tuple[str, ...] = ()):
    def fits(typed: str) -> str | None:
        got = " ".join(typed.lower().split()).rstrip(".")
        return got if got.isdecimal() and int(got) <= most else ANY if words and got in words else None
    return fits


def _one(who: str, row: Row, d: Draft, asked_before: bool) -> Asking:
    """One thing: what it does, what it risks, and the owner's answer. Return keeps one that was given before, and nothing else."""
    was, ours = _value(row, d), row.ours or _words(row, _value(row, _suggested(who)))
    more = {"title": row.name, "card": card(row.does, "", ours, row.risk), "about": row.about}
    of, _, one = row.key.partition(".")
    key, keeps = f"people.{'mac.' if who == household.MAC else ''}{of if of == 'grown_ups' else row.key}", f"keeps it as it is, {_words(row, was)}"
    if row.kind in (SWITCH, YES_NO):
        got = yield yes_no(key, row.ask, was if asked_before else None, **more)
    elif row.kind == HOW_FAR:
        got = yield Question(key, row.ask, ONE_OF, keep=was if asked_before else None, keep_says=keeps if asked_before else "", picks=(
            Pick(OFF, "closed", also=("close", "off", "no")), Pick(READ, "reading", also=("read",)),
            Pick(CHANGE, "sending" if row.key == "mail" else "changing", also=("change", "both"))), **more)
    elif row.kind == WHO:
        kid = d.tier == KID
        got = _BY[(yield Question(key, row.ask, ONE_OF, keep=(k if (k := _by(was)) != "grown" or kid else "you") if asked_before else None, picks=(
            Pick("both", "all of us" if kid else "both", also=("both of us", "everybody")),
            *((Pick("grown", "their grown-ups", "You, and whoever you said looks after them.", also=("grown-ups",)),) if kid else ()),
            Pick("them", "only them", also=("them",)), Pick("you", "only me", also=("me", "you"))), **more))]
    elif row.kind == SEARCHES:
        got = yield Question(key, row.ask, TEXT, keep=(ANY if was is None else str(was)) if asked_before else None,
                             fits=_number(household.MOST_SEARCHES, (ANY, "as many as i like", "any", "no limit")),
                             no=f"Type a number, or: {ANY}.", **more)
        got = None if got == ANY else int(got)
    else:
        got = int((yield Question(key, row.ask, TEXT, keep=str(was) if asked_before else None, fits=_number(household.MOST_DAYS),
                                  no=f"Type a number of days, {household.MOST_DAYS} at most. 0 is no log.", **more)))
    if row.kind == SWITCH:
        (d.on.add if got else d.on.discard)(row.key)
    else:
        d.given[row.key] = got


def _through(who: str, d: Draft, before: bool, had: bool, implied: bool = False, but: tuple[str, ...] = ()) -> Asking:
    """Each one that means anything. `before`: they were answered for; `had`: with a phone, so what goes with one was too."""
    for row in _rows(who):
        if _asks(who, row, d) and row.key not in but and not (implied and row.key == "own_phone" and not row.pick):
            yield from _one(who, row, d, before and (had or row.bare))


def _one_of_them(who: str, d: Draft, was: Draft) -> Asking:
    """Any of them by itself, for as long as they like."""
    while True:
        rows = {r.key: r for r in _rows(who) if _asks(who, r, d)}
        got = yield Question("people.which", "Which one?", ONE_OF, keep="done", no=FROM_THE_LIST, about=("Nothing's saved until you're done.",), picks=(
            Pick("done", "done", "Saves them.", also=("none", "no")), *_as_picks(
                ((k, r.name, "".join(f"{x} " for x in r.about) + f"Now: {_words(r, _value(r, d))}.") for k, r in rows.items()), ("done", "none", "no"))))
        if got == "done":
            return True
        yield from _one(who, rows[got], d, True)
        if got == "own_phone" and d.given[got] and not was.given[got]:
            yield from _through(who, d, True, False, but=tuple(k for k, r in rows.items() if r.bare))       # what goes with one was never asked


def _as_picks(things, but: tuple[str, ...]) -> tuple[Pick, ...]:
    from assistant import setup_extras        # it asks who's here, which asks this
    return setup_extras.as_picks(things, but=but)


def _page(who: str, phone: bool = False) -> tuple:
    """What we'd answer, and what it risks. For a child it's what goes with a phone, if the owner says yes to one."""
    ours, whose = _suggested(who), "whoever is at this Mac" if who == household.MAC else A[_tier(who)]
    if phone or ours.tier == KID:
        ours.given["own_phone"] = True
    rows = [r for r in _rows(who) if _asks(who, r, ours) and not r.pick]
    risks = [f"{r.name}: {r.risk}" for r in rows if r.risk and r.looser(_value(r, ours), _value(r, _closed(who)))]
    alone = list(dict.fromkeys(r.name for r in _rows(who) if r.pick))
    return (f"We don't set any rule for you. Here's what we'd answer for {whose}, and you can change any of it later.",
            *((f"Asked by itself, whichever you choose: {', and '.join(alone).lower()}. The rest goes with a phone.",) if alone else ()),
            *(("We suggest guests just use the Mac.",) if ours.tier == GUEST else ()),
            listed(who, ours, picks=False), *((" ".join(["The risks we know of.", *risks]),) if risks else ()))


def _closed(who: str) -> Draft:
    """The least anybody could have."""
    return _drafted(who, (), vars(household.Answers()))


def _asked(who: str, ask: str, keep_first: bool = False, phone: bool = False) -> Asking:
    """The answers for this person or the Mac, not saved yet, or None to leave
    them as they are. `phone`: one is about to be added for them, so whether an
    adult or a guest may have one has been answered by asking for it."""
    mac = who == household.MAC
    was, d = now(who), now(who)
    had = mac or was.given["own_phone"]
    before, kept = answered(who), answered(who) and (had or not phone)       # said to have none before: that isn't one to keep now
    ours = Pick("ours", "use the suggestions", "All of it, as it's written here.", also=("suggestions",))
    through = Pick("through", "go through them", "One thing at a time.", also=("go through",))
    where, page = "people.mac" if mac else "people.what", _page(who, phone)
    page = page if mac else (Now(f"This is about {household.load().people[who].name}, {A[was.tier]} here."), *page)
    if kept:
        got = yield Question(where, ask, ONE_OF, about=(Now(f"How it is now. {listed(who, d)}"), *page), keep="keep", picks=(
            Pick("keep", "keep them", "Nothing changes.", also=("keep",)), *(() if mac else (Pick("one", "one of them", also=("one",)),)), through, ours))
    else:
        got = yield Question(where, ask, ONE_OF, about=page, keep="later" if keep_first else None, picks=(ours, through, LATER))
    if got in ("keep", "later"):
        return None
    if got == "one":
        yield from _one_of_them(who, d, was)
        return d
    if phone and d.tier != KID:
        d.given["own_phone"] = True
    if got == "through":
        yield from _through(who, d, before, had, implied=phone)
        return d
    mine = _suggested(who)
    mine.on |= d.on - {r.key for r in _rows(who)}
    for r in _rows(who):                      # what's asked by itself starts from how it is
        if r.pick:
            mine.given[r.key] = d.given[r.key]
    if phone and mine.tier != KID:
        mine.given["own_phone"] = True
    for r in _rows(who):
        if r.pick and _asks(who, r, mine):
            yield from _one(who, r, mine, before and (had or r.bare))
    return mine


def opened(who: str, was: Draft, d: Draft, phone: bool = True) -> list[str]:
    """What these answers open further than those did, by its name. Without a `phone` in, only what's told either way."""
    shut = _closed(who)
    return [r.name + (" (now off)" if r.looser is _other and not _value(r, d) else "") for r in _rows(who)
            if (phone or r.tells) and _asks(who, r, d) and r.looser(_value(r, d), _value(r, was if _asks(who, r, was) else shut))]


def _folded(given: dict) -> dict:
    """The rows' answers as household.Answers has them."""
    out = {}
    for k, value in given.items():
        of, _, one = k.partition(".")
        if not one:
            out[of] = value
        else:
            out.setdefault(of, []).extend([one] if value else [])
    return out


def save(who: str, d: Draft, was: Draft, then: str) -> None:
    """All of it at once. `then`: what they were when it was asked, so answers for an adult are never a child's."""
    given, on, line = _folded(d.given), set(d.on), household.phone_line_id(who)
    mac = who == household.MAC
    if not mac:
        for k in household.CONNECTED:
            how_far = given.pop(k)
            (on.discard if how_far == OFF else on.add)(k)
            given[k] = READ if how_far == OFF else how_far
        if not d.given["own_phone"]:          # nothing goes with a phone that isn't there
            on = set() if line in household.load().lines else None
    more = opened(who, was, d, phone=mac or devices.on(line))
    stops = not mac and was.given.get(f"hears.{household.SECURITY}") and not d.given.get(f"hears.{household.SECURITY}")
    household.answer(who, on=None if on is None else sorted(on), then=then, **given)
    if stops:
        alerts.adult(who, "You don't hear security alerts any more", "The owner changed which alerts you hear, at the Mac's keyboard.", every_way=True)
    if more:
        _tell(who, more)
    if not mac and not d.given["own_phone"]:
        _phones_off(who)


def _phones_off(who: str) -> int:
    """Every phone of theirs, off from its next request on."""
    from assistant import phone_pair          # it asks this for their answers
    return sum(phone_pair.take_off(p.id) for p in devices.every() if p.person == who)


def _tell(who: str, more: list[str]) -> None:
    after = "If that wasn't you, look at it there: "
    if who == household.MAC:
        _security("Your Mac settings changed", f"At the Mac's keyboard, this was opened further at the Mac: {', '.join(more)}. {after}"
                  ".venv/bin/python -m assistant.mac_use.", None)
        return
    after += "./setup.sh open each person."
    _security("What somebody may have changed", f"At the Mac's keyboard, this was opened further or changed for "
              f"{household.load().people[who].name}: {', '.join(more)}. {after}",
              f"At the Mac's keyboard, what somebody here may have was opened further or changed. {after}")


def _security(title: str, text: str, shared: str | None) -> None:
    """`shared`: what the Mac's own screen may say of it, when the rest says about whom."""
    alerts.owner(title, text, security=True, on_screen=shared,
                 packet=packets.make(text, origin="code", sender="setup", source="the owner's answers at the Mac"))


def the_mac() -> Asking:
    """The Mac's own answers, not saved yet: what comes back is save_the_mac's, or None."""
    d = yield from _asked(household.MAC, "What may whoever is at this Mac look up?", keep_first=True)
    return d


def save_the_mac(d: Draft | None) -> None:
    if d is not None:
        save(household.MAC, d, now(household.MAC), household.MAC)


def mac_words() -> str:
    """How it is at the Mac, for whoever asks at the keyboard. "" until it's answered."""
    return f"Looking things up here. {listed(household.MAC, now(household.MAC))}" if answered(household.MAC) else ""


def theirs(s: Session, who: str, phone: bool = False) -> Asking:
    """One other person's answers, an adult's email, then what they may do in
    the house. False while they aren't answered for, or, with `phone`, when
    they aren't to have one."""
    from assistant import setup_home, setup_house, setup_steps      # here: they ask who may have a phone, which asks this
    person = household.load().people.get(who)
    if person is None or person.tier == OWNER:
        s.say("There's nobody else here by that name to answer for.")
        return False
    if why := damaged():
        s.say(why)
        return False
    if person.tier == KID and "help" not in s.answers:
        yield from numbers(s)
    was = now(who)
    d = yield from _asked(who, "What may they have? It's your call.", phone=phone)
    if d is not None:
        looked_after = {k for k, v in d.given.items() if k.startswith("grown_ups.") and v and not was.given[k]} if d.given["own_phone"] else set()
        save(who, d, was, person.tier)
        s.kept += 1
        setup_steps._household_notes(s)
        for k in sorted(looked_after):
            yield from _may_ask(s, k.partition(".")[2])
    if not answered(who):
        s.say("Then they have only the plain things for now, and no phone.")
        return False
    if d is not None and person.tier == ADULT:
        yield from _their_email(s, who)
    if not now(who).given["own_phone"]:
        s.say("They can use the shared Mac, like anybody in the room.")
        return not phone
    if setup_home._connected():
        yield from setup_home._lines(s, [household.phone_line_id(who)])
        yield from setup_house.ask(s)         # what's left for later stays closed there
    if d is not None and person.tier == KID:
        s.say("A child can always tell it they need a grown-up right now, and it reaches their grown-ups every way it can. It isn't a safety "
              "service, and it can miss: make sure they know who to go to.")
    if not phone and not devices.on(household.phone_line_id(who)):
        s.say("Their phone is added by itself, once yours is in: ./setup.sh open add a phone. docs/household.md has a page to hand them.")
    return True


def _may_ask(s: Session, adult: str) -> Asking:
    """Somebody was just named as a child's grown-up. That opens nothing by itself: whether they may ask about one is asked, if it's a no so far."""
    if not answered(adult):
        s.say("That grown-up can ask about them once you've answered what they may have.")
        return
    line = household.line(household.phone_line_id(adult))
    if now(adult).given["own_phone"] and "about_child" not in line.on and (yield yes_no(
            "people.may ask", "May that grown-up ask about them, on their own phone?", False, about=(
                Now(f"{household.load().people[adult].name}, an adult here."), "They hear when the child needs somebody either way. This is for "
                "asking about the child's days, searches, reminders and use, as far as you just said grown-ups may."))):
        household.answer(adult, on=[*(f for f in line.on if f != household.HOUSE), "about_child"], then=ADULT)
        _tell(adult, ["Asking about a child"])
        s.say("They may now ask about a child they look after, on their own phone.")


def _their_email(s: Session, who: str) -> Asking:
    """An adult's own address for alerts, used once they've read a code from it back."""
    has = household.load().people[who].answers.email
    if not alerts.email_chosen():
        s.say("Alerts to an email of theirs wait for your own alert email, since they're sent from it: ./setup.sh open alert email.")
        return
    keep = Pick("keep", "keep it" if has else "not now", "Nothing changes.", also=("no", "later", "keep"))
    got = yield Question(
        "people.email", "Alerts to an email of theirs?", ONE_OF, keep="keep", title="Their email for alerts",
        about=(Now(f"Now: {has}." if has else "There's none now."),),
        card=card("What they hear, when their phone can't be reached. They read you a code from it first, so have them here.", "",
                  "yes, for an adult", "It goes from your own mail account, so a copy is in what you've sent."),
        picks=(Pick("new", "another one" if has else "yes", also=("yes",)), *((Pick("none", "none", "No more alerts go there."),) if has else ()), keep))
    if got == "none":
        alerts.adult(who, "No more alerts come here", "The owner took this address off, at the Mac's keyboard.", every_way=True)
        household.answer(who, then=ADULT, email="")
        s.kept += 1
        _tell(who, ["Their email for alerts (now off)"])
    why: tuple[str, ...] = ()
    while got == "new":
        address = yield Question("people.email.address", "What's their address?", TEXT, about=why, no="That doesn't look like an email address. "
                                 "Type one, or: not now.", fits=lambda typed: typed.strip() if alerts.is_address(typed.strip()) else
                                 "not now" if typed.strip().lower() in ("not now", "later") else None)
        if address == "not now":
            return
        if trouble := alerts.send_code(who, address):
            why = (trouble,)
            continue
        why = ("A code is on its way there. They tell you the four figures in it.",)
        while (code := (yield Question("people.email.code", "The four figures:", TEXT, about=why, no="Type the four figures, or: not now.",
                                       fits=lambda typed: t if (t := "".join(typed.split())).isdecimal() and len(t) == 4 else
                                       "not now" if typed.strip().lower() in ("not now", "later") else None))) != "not now":
            if proved := alerts.code_read_back(who, code):
                household.answer(who, then=ADULT, email=proved)
                s.kept += 1
                s.say("That's theirs. Alerts for them can go there from now on.")
                _tell(who, ["Their email for alerts"])
                return
            why = ("That isn't it, or it's too old. After a few wrong ones a new code is needed: say not now, and start this again.",)
        return


# ---- the numbers for a child ------------------------------------------------------------------------------------------

_CALLS = {**dict.fromkeys(("US", "CA"), "911"), "GB": "999", "AU": "000", "NZ": "111",
          **dict.fromkeys("AT BE BG CH CY CZ DE DK EE ES FI FR GR HR HU IE IS IT LT LU LV MT NL NO PL PT RO SE SI SK".split(), "112")}


def _likely() -> str:
    """The emergency number where this Mac's region says it is, or "" for one we don't know."""
    try:
        got = plistlib.loads((Path.home() / "Library/Preferences/.GlobalPreferences.plist").read_bytes())
        said = str(got.get("AppleLocale", ""))
        # "en_US@rg=gbzzzz" is the United Kingdom, in American English.
        other = re.search(r"\brg=([a-z]{2})", said, re.I)
        return _CALLS.get(other[1].upper() if other else said.partition("@")[0].rpartition("_")[2], "")
    except (OSError, ValueError, AttributeError, plistlib.InvalidFileException, ExpatError):
        return ""


def numbers(s: Session) -> Asking:
    """What a child is told to call when something's wrong and no grown-up can be reached."""
    now_, none, most = household.load().help, "none", plain_words(80)
    first = now_.get("emergency") or ("" if "help" in s.answers else _likely()) or none
    emergency = yield Question(
        "people.emergency", "Which number should a child call in an emergency?", TEXT, keep=first, about=(
            "When a child says they're in danger, it tells their grown-ups, and says this number to the child. We've filled in what we think it is "
            "from this Mac's region, if we know it. Check it: it's 911, 112, 999 or 000 in many places, and something else in others.",
            "With \u201cnone\u201d, all it can say is to get a grown-up, or call the emergency number where they are."), **most)
    helpline = yield Question(
        "people.helpline", "And a helpline for children, with its name?", TEXT, keep=now_.get("helpline") or none, about=(
            "Many countries have one a child can call or text about anything: Childhelp in the United States, say, or Childline in the United "
            "Kingdom. Look up yours, and type its name and number. \u201cnone\u201d leaves it out.",), **most)
    household.set_help(*("" if x.lower() == none else x for x in (emergency, helpline)))
    s.answers["help"] = True
    s.save()
    return True


# ---- the step ----------------------------------------------------------------------------------------------------------

def called(n: int, person, them) -> tuple[str, ...]:
    """What picks them besides the word shown: their number, and their name or the first of it if nobody else has that.
    They're only taken, never listed: a question goes in a file, and nobody's name does."""
    def full(p) -> str:
        return " ".join(p.name.lower().split()).rstrip(".!")         # the way a typed answer is read

    def first(p) -> str:
        return full(p).partition(" ")[0]
    return (str(n), *(of(person) for of in (full, first) if [of(p) for p in them].count(of(person)) == 1 and of(person) not in (
        "", "nobody", "none", "no", "done", "yours", "mine")))


def _which(ask: str) -> Asking:
    """One of the others, or None."""
    them = _others()
    if not them:
        return None
    got = yield Question("people.who", ask, ONE_OF, keep="nobody", no=FROM_THE_LIST, picks=(
        Pick("nobody", "nobody", also=("none", "no", "done")), *(Pick(p.id, f"{A[p.tier].partition(' ')[2]} {n}", Now(
            f"{p.name}. {'Answered.' if p.answers.given_as else 'Not answered for yet.'}"), called(n, p, them)) for n, p in enumerate(them, 1))))
    return None if got == "nobody" else got


def each_person(s: Session, part: str) -> Asking:
    if household.load().problem:
        s.say("This waits for the household step.")
        return False
    if part == "numbers":
        return (yield from numbers(s))
    if part == "off":
        return (yield from _take_somebody_off(s))
    if part == "change":
        return (yield from _change_somebody(s))
    if not _others():
        if s.only == STEP:
            s.say("It's just you here. Adding somebody is in setup, household.")
        return True
    left = [] if part == "answers" else unanswered()
    for p in left:
        yield from theirs(s, p.id)
    while not left:
        who = yield from _which("Whose answers?")
        if who is None:
            break
        yield from theirs(s, who)
    if unanswered():
        s.say("Whoever isn't answered for has only the plain things, and no phone, until they are: ./setup.sh open each person.")
    return not unanswered()


def now_words(_: dict | None = None) -> str:
    them, left = _others(), unanswered()
    return "just you" if not them else f"answered for {len(them) - len(left)} of {len(them)}"


def _ends(s: Session, who: str, tier: str, lines: list[str]) -> None:
    """What they had going, once they're gone or are something else."""
    for line in lines:
        deferred.ended_for(line, f"{who}.{tier}")
    try:
        reminders.end_theirs(who)
    except OSError:
        s.say("The reminder list can't be read right now, so their personal reminders are still on it. You can cancel them by asking: they show "
              "in your list of reminders.")
    if not household.mac_answered():
        s.undo("the Mac")                     # what it opens of yours was answered for who was here then


def lines_of(who: str) -> list[str]:
    return [lid for lid, here in household.load().lines.items() if here.person and here.person.id == who]


def damaged() -> str:
    """Why nobody can be taken off or changed right now, or "": their phones have to go first."""
    try:
        devices.every()
        return ""
    except devices.Damaged as e:
        why = f"{e}. That's first: .venv/bin/python -m assistant.phone_pair start-over. Nothing changed."
        return why[:1].upper() + why[1:]


def _take_somebody_off(s: Session) -> Asking:
    if why := damaged():
        s.say(why)
        return False
    who = yield from _which("Who comes off?")
    if who is None:
        return True
    person, lines = household.load().people[who], lines_of(who)
    if not (yield yes_no("people.off sure", "Take them off?", False, about=(
            Now(f"{person.name}, {A[person.tier]} here."),
            "Any phone of theirs is off at once. What they have running ends, and so do personal reminders for them or from them. Family "
            "reminders they set stay.",
            "Their notes and what they said stay on this Mac, closed to everybody here, until you delete them. That's asked next. Somebody you add "
            "later by the same name starts with nothing of theirs.",
            "What the Mac opens of yours is closed until you answer that again, since you answered it for who was here then."))):
        return True
    yield from gone(s, [(person, lines)], lambda: household.take_off(who))
    return True


def gone(s: Session, them: list[tuple[household.Person, list[str]]], save_it: Callable[[], object]) -> Asking:
    """Takes these people off, each with the lines they had: their phones first,
    then the household is saved without them, then what they had going ends."""
    left = [(person, lines, _their_notes(person), _phones_off(person.id)) for person, lines in them]
    save_it()
    s.kept += 1
    after = "If that wasn't you, look at who's here: ./setup.sh open each person."
    for person, lines, _, _ in left:
        _ends(s, person.id, person.tier, lines)
        _security("Somebody was taken off", f"At the Mac's keyboard, {person.name} was taken off the household. {after}",
                  f"At the Mac's keyboard, somebody was taken off the household. {after}")
    if left:
        s.say("They're off." + (" Their phone can't reach it any more. There's a second step for that: on Tailscale's admin page, under Machines, "
                                "stop sharing this Mac with them." if any(phones for *_, phones in left) else ""))
    for person, _, notes, _ in left:
        yield from _leftovers(s, person, notes)


def _their_notes(person: household.Person) -> list[Path]:
    """Their folders in the notes: their own, what's kept about a child, and the ones from before they were something else."""
    top, people = vault_scope.folder(), household.load().people.values()
    if top is None:
        return []
    others = {x for p in people if p.id != person.id for x in (p.id, p.notes)}
    names = dict.fromkeys(x for x in (person.notes, *_notes_before(person.id)) if x and x not in others)
    return [at for name in names for part in (vault_scope.PEOPLE, vault_scope.GROWN_UPS)
            if (at := top / part / name).is_dir() and not at.is_symlink()]


def _notes_before(who: str) -> list[str]:
    """The names their notes folder had before they were made something else, so all of them can go if they do."""
    names = (household.raw().get("people") or {}).get(who, {}).get(BEFORE)
    return [x for x in names if isinstance(x, str) and re.fullmatch(r"[a-z0-9][a-z0-9-]*", x)] if isinstance(names, list) else []


def _keep_notes_before(who: str) -> None:
    """Before what they are is changed, which gives them another folder."""
    name = household.load().people[who].notes
    if name:
        household.change(lambda data: {**data, "people": {**data["people"], who: {
            **data["people"][who], BEFORE: list(dict.fromkeys([*_notes_before(who), name]))}}})


def _records_of(who: str) -> list[Path]:
    """What was kept for them on any line, whatever they were then."""
    out = []
    with contextlib.suppress(OSError):
        for line in private_logs.records().iterdir():
            if line.is_dir() and not line.is_symlink():
                out += [b for b in line.iterdir() if b.name.rpartition(".")[0] == who and b.is_dir() and not b.is_symlink()]
    return out


def _trash() -> Path:
    return Path.home() / ".Trash"


def _leftovers(s: Session, person: household.Person, notes: list[Path]) -> Asking:
    """What's left of somebody who's gone: the owner's to keep or delete, and kept unless they say."""
    backed_up = "A backup made before now still has it, until that one is too old and goes."
    whose = Now(f"This is about {person.name}.")
    if notes and (yield yes_no("people.off notes", "Put their notes in the Trash?", False, about=(
            whose, f"Their folder in your notes. You can still take it back out of the Trash. {backed_up}",))):
        try:
            for at in notes:
                to, n = _trash() / at.name, 1
                while to.exists():
                    n += 1
                    to = _trash() / f"{at.name} {n}"
                shutil.move(str(at), str(to))
            s.kept += 1
            s.say("Their notes are in the Trash.")
        except OSError as e:
            s.say(f"They couldn't be moved ({type(e).__name__}). They're still in your notes, closed to everybody here.")
    records = _records_of(person.id)
    if records and (yield yes_no("people.off records", "Delete what was kept of their conversations?", False, about=(
            whose, f"What they said, their messages, jobs, searches and pictures. This can't be undone. {backed_up}",))):
        if not _jobs_stopped(records):
            s.say("A job of theirs is still stopping. What it writes last stays closed to everybody here, and goes by itself later.")
        left = 0
        for at in records:
            raw = transcript._raw_conversations(at / transcript.ROOM)       # Claude Code's own files of the same conversations
            for what in (raw, at):
                shutil.rmtree(what, ignore_errors=True)       # it never follows a link
                left += what.exists()
        s.kept += 1
        s.say("Some of it couldn't be deleted. It's still closed to everybody here." if left else "It's deleted.")


def _jobs_stopped(records: list[Path]) -> bool:
    """Waits a little for what they had running to stop: it writes its ending where it was kept, so that has to come first."""
    end = time.monotonic() + WAIT_S
    while running := any(j.get("state") == deferred.RUNNING for at in records for j in deferred.jobs(at.parent.name, at.name)):
        if time.monotonic() > end or heartbeat.state(heartbeat.PROGRAM) != heartbeat.OK:       # nothing's running it: it won't end
            break
        time.sleep(0.5)
    return not running


def _change_somebody(s: Session) -> Asking:
    """Their name, or what they are."""
    if why := damaged():
        s.say(why)
        return False
    who = yield from _which("Who changes?")
    if who is None:
        return True
    person, lines = household.load().people[who], lines_of(who)
    name = yield Question("people.name", "Their full name:", keep="keep", keep_says="keeps it", about=(Now(f"Now: {person.name}."),), **plain_words())
    name = person.name if name == "keep" else name
    called = person.called[0] if person.called else person.name.split()[0]
    said = yield Question("people.called", "What should it call them?", keep="keep", keep_says="keeps it", about=(Now(f"Now: {called}."),), **plain_words())
    called = called if said == "keep" else said
    tier = yield Question("people.tier", "Are they an adult, a child or a guest?", ONE_OF, keep=person.tier, picks=(
        Pick(ADULT, "adult"), Pick(KID, "child", also=("kid",)), Pick(GUEST, "guest")))
    if tier != person.tier and not (yield yes_no("people.tier sure", "Change what they are?", False, about=(
            f"They start over as {A[tier]}: you're asked again what they may have, and any phone of theirs has to be added again. What they have "
            "running ends, and so do personal reminders for them or from them.",
            "Their notes get a new folder. The old one, and what they said until now, stay closed to everybody here"
            + (", so nobody reads what they wrote as an adult." if person.tier == ADULT else "."),
            "What the Mac opens of yours is closed until you answer that again."))):
        tier = person.tier
    if (name, said, tier) == (person.name, "keep", person.tier):
        s.say("They're as they were.")
        return True
    if tier != person.tier:
        _phones_off(who)
        _keep_notes_before(who)
    household.alter(who, name, [called, *person.called[1:]], tier, person.tier)
    s.kept += 1
    if tier == person.tier:
        s.say("That's changed.")
        return True
    _ends(s, who, person.tier, lines)
    after = "If that wasn't you, look at who's here: ./setup.sh open each person."
    _security("Somebody is something else here now", f"At the Mac's keyboard, {name} was made {A[tier]}, and was {A[person.tier]}. {after}",
              f"At the Mac's keyboard, what somebody is here was changed. {after}")
    yield from theirs(s, who)
    if not answered(who):
        s.undo(STEP)
    return True


PARTS = (Part("answers", "what somebody may have", now_words, lambda: bool(_others())),
         Part("change", "change somebody", lambda: f"{len(_others())} besides you", lambda: bool(_others())),
         Part("off", "take somebody off", lambda: f"{len(_others())} besides you", lambda: bool(_others())),
         Part("numbers", "the emergency number and helpline", lambda: "set" if household.load().help else "none set",
              lambda: any(p.tier == KID for p in _others())))


# ---- in a Terminal window --------------------------------------------------------------------------------------------

def sharing(short: str, port: int) -> tuple[str, ...]:
    """What the owner does at Tailscale, and on their phone, first. A line that starts further in is to be typed as it is."""
    return (
        f"What {short}'s phone needs first. docs/phone.md has it with more words.",
        f"1. Tailscale's app on {short}'s phone, signed in to an account of their own. Never yours: with yours, the assistant "
        "couldn't tell the two of you apart, and it refuses.",
        "2. A rule that keeps a share to the phone's door, saved before you share anything. Without it, they can reach whatever else "
        "this Mac has open to the network. "
        "At login.tailscale.com/admin/acls, if you never changed that file, its grants become these two. If you did, add the second, "
        "and make sure nothing there still begins with \"src\": [\"*\"], which takes in everybody you share with:",
        '    {"src": ["autogroup:member"], "dst": ["*"], "ip": ["*"]},',
        f'    {{"src": ["autogroup:shared"], "dst": ["*"], "ip": ["{port}"]}},',
        f"3. Then this Mac shared with {short}'s account. At login.tailscale.com/admin/machines, find this Mac, open its menu, choose "
        "Share, and send them the link. Don't invite them to your network: a share is this one Mac.",
        f"4. The assistant's app on {short}'s phone, put there from this Mac as yours was.")


def at_the_keyboard(who: str, for_a_phone: bool = False) -> bool:
    """Asks it in this window, whoever started it having checked that it's the
    owner's to answer. Whether that person's answers stand at the end."""
    from assistant import phone_door, setup, setup_steps
    person = household.load().people.get(who)
    if person is None:
        return False
    short = person.name.split()[0]
    if for_a_phone:
        for line in sharing(short, int(phone_door.state().get("port") or 443)):
            print(line) if line.startswith("    ") else setup.say(line)
    step = Step(f"what {short} may have", lambda s, part: theirs(s, who, phone=for_a_phone))
    try:
        with Session((*setup_steps.STEPS, step), setup.say, setup._heading, only=step.name) as s:
            setup._go(s)
            return step.name in s.finished
    except (Problem, household.Problem) as e:
        setup.say(str(e))
        return False
