# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setup's step for the family map (location_sharing.py), off until it's asked
for here. It comes up once somebody's phone has an app that can show the map.

The owner answers for the house and for the children: whether there's a map, who
it's offered to, and for each child with a phone of their own whether theirs is
on, who else sees them and whether they may look. A grown-up's own yes is never
the owner's to give: it's said on their own phone, to people they tick by name.
All the owner ever sees of it here is "on" or "not on".

Turning it off stops every phone and deletes everything that was kept, the
saved places too. `./setup.sh open family map stop` stops one person, or
everybody, and leaves the map itself on.

The owner gets a security alert about who was put on or taken off, who sees a
child and how much is shared, so nobody who sits down at this Mac can change it
unseen. It never says where anybody is.
"""
from __future__ import annotations

from assistant import alerts, apns, devices, household, location_sharing as sharing, setup_people
from assistant.household import ADULT, KID, OWNER
from assistant.setup_engine import ONE_OF, Asking, Now, Part, Pick, Question, Session, card, yes_no
from assistant.vlog import log

STEP = "family map"
ON, OFF = "on", "off"
CARD = card(
    "\"Where's Alex?\", and a map in the app with whoever is on it. Each person says yes on their own phone, and picks who sees them. Two "
    "grown-ups see each other only when each has picked the other.",
    "the assistant's app on each phone, and each person's own yes. An app put on a phone with a free Apple account stops after 7 days, "
    "and so does this, until it's put on again.",
    "whichever you like. Talk about it together before anybody turns it on.",
    "A record of where people are sits on this Mac. It isn't a safety service: a phone that's off or out of signal says nothing. And following "
    "where a grown-up is without their yes may be against the law where you live.")
DISK = ("FileVault is off on this Mac, so whoever has the Mac itself can read what's on it, and that would take in where people are. We recommend "
        "turning it on first: System Settings, Privacy & Security, FileVault.",
        "What it changes: after a power cut or a restart the Mac waits for your password to be typed at it, and the whole assistant waits with it.")
NOT_YET = ("The family map needs the assistant's app on somebody's phone, in a version that can show it. No phone here has one yet, so there's "
           "nothing to answer.")
AFTER = "If that wasn't you, look at it there: ./setup.sh open family map."


def can_be_asked() -> bool:
    """Whether anybody's phone here could show the map at all."""
    from assistant import app_versions        # here: it brings in the phones' whole side
    try:
        return any(app_versions.can(p.id, "map") and devices.standing(p.id)[1] for p in devices.every())
    except (OSError, devices.Damaged):
        return False


def stands(answers: dict) -> bool:
    """"There's no app that can" doesn't count once there is one."""
    return bool(answers.get(STEP)) or not can_be_asked()


def _of(tier: str) -> list[household.Person]:
    return [p for p in household.load().people.values() if p.tier == tier]


def _who(person: household.Person, more: str = "") -> Now:
    return Now(f"{person.name}, {setup_people.A[person.tier]} here.{' ' * bool(more)}{more}")


# ---- the questions ---------------------------------------------------------------------------------------

def _offered(now: sharing.House, before: bool) -> Asking:
    """Which of the other adults it's offered to."""
    picked = []
    about = ("This only offers it. They say yes or no on their own phone, and pick who sees them. You won't be told what they picked, or when or "
             "why somebody stops.",)
    for p in _of(ADULT):
        had = now.offered.get(p.id) == sharing.stamp(p)
        if (yield yes_no("map.offer", "Offer it to them?", had if before else None, about=(_who(p), *about))):
            picked.append(p.id)
        about = ()
    return picked


def _child(child: household.Person, had: sharing.Child, said: dict, before: bool) -> Asking:
    """One child's answers, as location_sharing.answer takes them."""
    people = household.load().people
    by = people.get(str(said.get("stopped") or ""))
    about = [_who(child), "It only starts once their own phone has shown them that it's on and who can see them. Tell them yourself first."]
    if by:
        about.append(Now(f"{by.name} stopped this for them. Turning it on again tells {by.name} so."))
    if not (yield yes_no("map.child", "Turn theirs on?", (had.on and not by) if before else None, about=tuple(about))):
        return {"on": False}
    also, others = [], [p for p in people.values() if p.id != child.id and p.tier in (ADULT, KID)
                        and not household.looks_after(household.load(), p.id, child.id)]
    if others and (yield yes_no("map.child others", "May anybody else see where they are?", bool(had.also) if before else None, about=(
            _who(child), "You see them, and so do the grown-ups who look after them. Whoever else you pick sees where they are all day."))):
        for p in others:
            if (yield yes_no("map.child other", "This one?", p.id in had.also if before else None, about=(
                    Now(f"{p.name}, {setup_people.A[p.tier]} here, seeing where {child.name} is."),))):
                also.append(p.id)
    look = yield yes_no("map.child look", "May they look at the map themselves?", had.may_look if before else None, about=(
        _who(child), "They'd see where the grown-ups who pick them are, and any child you said they may see. Whether they may is your pick."))
    return {"on": True, "also": also, "may_look": look}


def _children(s: Session, now: sharing.House, before: bool) -> Asking:
    """Each child who has a phone of their own."""
    out = {}
    for child in _of(KID):
        if not (child.answers.given_as and child.answers.own_phone):
            continue
        said, had = sharing._said_by(child.id), now.children.get(child.id, sharing.Child())
        if said.get("adult"):
            s.say(Now(f"{child.name} said on their phone that they're 18 or older, so theirs isn't yours to turn on. If that's right, change what "
                      "they are here: ./setup.sh open each person."))
            continue
        if said.get("damaged"):
            s.say(Now(f"What was kept about {child.name} and the map can't be read, so theirs stays off: it may be that they said they're 18 or "
                      "older. To start afresh, take them off and put them on again: ./setup.sh open each person."))
            continue
        same = had.stamp == sharing.stamp(child)
        out[child.id] = yield from _child(child, had if same else sharing.Child(), said, before and same)
    return out


def _how_much(now: sharing.House, before: bool) -> Asking:
    """(where, or drives too; how many days a drive is kept)."""
    size = yield Question("map.size", "How much is shared?", ONE_OF, keep=now.size if before else None, picks=(
        Pick(sharing.WHERE, "where we are", "Where each person is now, and since when. We recommend this one.", also=("where",)),
        Pick(sharing.DRIVES, "drives too", "Everybody's drives and speeds as well, yours among them.", also=("drives",))))
    if size != sharing.DRIVES:
        return size, now.days
    days = yield Question("map.days", "How long are drives kept?", ONE_OF, keep=str(now.days) if before and now.size == size else None, about=(
        "The longer they're kept, the more there is for somebody to find.",), picks=(
        Pick("1", "1 day", also=("one day", "a day", "1")), Pick("7", "7 days", "We recommend this one.", also=("a week", "7")),
        Pick("30", "30 days", also=("a month", "30"))))
    return size, int(days)


# ---- keeping them --------------------------------------------------------------------------------------------

def _names(people: list[str]) -> str:
    known = household.load().people
    names = [known[p].name for p in people if p in known]
    return " and ".join(filter(None, (", ".join(names[:-1]), names[-1] if names else "")))


def _tell_owner(was: sharing.House, now: sharing.House) -> None:
    """The security alert, when who's on the list isn't who was. Names, never a place."""
    def listed(house: sharing.House) -> set[str]:
        return {*house.offered, *(pid for pid, c in house.children.items() if c.on)} if house.on else set()
    new, gone = sorted(listed(now) - listed(was)), sorted(listed(was) - listed(now))
    said = [f"it was turned {ON if now.on else OFF}"] if now.on != was.on else []
    said += [f"put on it: {_names(new)}"] * bool(_names(new)) + [f"taken off it: {_names(gone)}"] * bool(_names(gone))
    if was.on and now.on:
        for pid in sorted(listed(was) & listed(now) & set(now.children)):
            a, b = was.children[pid], now.children[pid]
            said += [f"who else sees {_names([pid])}: {_names(list(b.also)) or 'nobody'}"] * (set(a.also) != set(b.also))
            said += [f"{_names([pid])} {'may' if b.may_look else 'may not'} look at it"] * (a.may_look != b.may_look)
        if (was.size, was.days) != (now.size, now.days):
            said.append(f"how much is shared: {'where everybody is' if now.size == sharing.WHERE else f'drives too, kept {now.days} days'}")
    if said:
        setup_people._security("The family map changed", f"At the Mac's keyboard, the family map was changed: {'; '.join(said)}. {AFTER}",
                               f"At the Mac's keyboard, the family map was changed. {AFTER}")


def _tell_grown_ups(again: dict[str, str]) -> None:
    """Whoever had stopped a child's hears that it's on again. Their push names nobody."""
    people = household.load().people
    for by in sorted({*again.values()}):
        if by in people and people[by].tier == ADULT:
            alerts.adult(by, "There's something on the family map", "Sharing that you had stopped for a child is on again. The owner turned it on.",
                         looks_like=(household.assistant_name(), "There's something on the family map"), by_mail=False)


def _keep(s: Session, **answers) -> bool:
    """Saves them, and tells whoever's to know. False, and said, when they couldn't be."""
    was, stopped = sharing.house(), {pid: sharing._said_by(pid).get("stopped") for pid in answers.get("children") or {}}
    try:
        again = sharing.answer(**answers)
    except sharing.CantTurnOn as e:
        s.say(f"{str(e)[:1].upper()}{str(e)[1:]}. Nothing was changed.")
        return False
    except (ValueError, OSError, devices.Damaged) as e:
        log(f"[map] the owner's answers couldn't be kept ({type(e).__name__})")
        if sharing.house() == was:
            s.say("That couldn't be saved. Nothing was changed: try it again.")
            return False
        _tell_owner(was, sharing.house())     # the answers are kept, and what comes after them wasn't finished
        _tell_grown_ups({pid: by for pid, by in stopped.items() if by and not sharing._said_by(pid).get("stopped")})
        s.say("Your answers were saved, but this Mac couldn't finish all of it. Look at it again: ./setup.sh open family map.")
        return False
    _tell_owner(was, sharing.house())
    _tell_grown_ups(again)
    return True


# ---- the step ------------------------------------------------------------------------------------------------------

def family_map(s: Session, part: str) -> Asking:
    if household.load().problem:
        s.say("This waits for the household step.")
        return False
    now = sharing.house()
    if part == "stop":
        return (yield from _stop(s))
    there = now.on or now.problem
    if not there and not can_be_asked():
        if s.only == STEP:
            s.say(NOT_YET)
        return True
    before = bool(s.answers.get(STEP)) and not now.problem
    about = (Now("The answers you gave before can't be read, so the map is off just now and nobody sees anybody. What you answer here takes their "
                 "place."),) if now.problem else ()
    if not (yield yes_no("map", "Have a family map?", now.on if before or now.on else None, title="The family map", card=CARD, about=about)):
        return (yield from _off(s, there))
    if why := setup_people.damaged():
        s.say(why)
        return False
    disk = sharing.filevault()
    if not now.on and disk is False:
        if not (yield yes_no("map.disk", "Go on with FileVault off?", None, about=DISK)):
            s.say("The map stays off. Turn FileVault on, then come back: ./setup.sh open family map.")
            return bool(s.answers.get(STEP))
    elif disk is None:
        s.say("Whether FileVault is on couldn't be told. We recommend it: System Settings, Privacy & Security, FileVault.")
    offered = yield from _offered(now, before)
    children = yield from _children(s, now, before)
    size, days = yield from _how_much(now, before)
    if not _keep(s, on=True, size=size, days=days, offered=offered, children=children):
        return False
    s.answers[STEP] = ON
    s.say("The family map is on for this house, and nobody is on it until they say yes in the app on their own phone. That goes for you too. Out "
          "loud, \u201cstop sharing my location\u201d stops it for whoever says it, on their phone.")
    s.say("In the app, a child's grown-ups can ask to be told when that child gets somewhere or leaves. About a grown-up, only that grown-up can "
          "say yes to it."
          + ("" if apns.ready() else " With a free Apple account nothing can be pushed to a phone, so those come only while the app is open, or as an "
             "email that only says to look in the app. We recommend leaving them off here."))
    return True


def _off(s: Session, there: bool) -> Asking:
    if there:
        if not (yield yes_no("map.off", "Turn it off for everybody?", None, about=(
                "Every phone stops, and everything that was kept is deleted: where people were, their drives and the saved places. If it's turned on "
                "again later, everybody is asked again.",))):
            s.say("Nothing was changed.")
            return bool(s.answers.get(STEP))
        if not _keep(s, on=False):
            return False
        s.say("It's off. Every phone stops, and what was kept is deleted." if not setup_people.damaged() else
              "It's off, and nobody sees anybody. What was kept is deleted once the list of phones can be read again.")
    s.answers[STEP] = OFF
    return True


def _stop(s: Session) -> Asking:
    """One person, or everybody, stopped by the owner at the Mac. The map itself stays on."""
    if not sharing.house().on:
        s.say("The family map is off, so there's nobody to stop.")
        return True
    if why := setup_people.damaged():
        s.say(why)
        return False
    now = sharing.Now()
    them = [p for p in now.home.people.values() if p.tier in (OWNER, ADULT, KID)]
    who = yield Question("map.stop", "Who should it stop for?", ONE_OF, keep="nobody", no="Pick one from the list.", picks=(
        Pick("nobody", "nobody", also=("none", "no")), Pick("everybody", "everybody", also=("everyone", "all")),
        *(Pick(f"person {p.id}", f"number {n}", Now(f"{p.name}: {'on' if now.shares(p.id) else 'not on'}."), also=(str(n),))
          for n, p in enumerate(them, 1))))
    if who == "nobody":
        return True
    picked = them if who == "everybody" else [p for p in them if who == f"person {p.id}"]
    if not (yield yes_no("map.stop sure", "Stop it?", False, about=(Now(f"For {_names([p.id for p in picked])}."), "What was kept about where they are is "
                         "deleted. A grown-up can say yes again in the app. A child's stays off until you turn it on here."))):
        return True
    grown, failed = [], False
    for p in picked:
        if p.tier != KID:
            try:
                sharing.end(p.id)
            except (OSError, ValueError) as e:
                log(f"[map] it couldn't be stopped for somebody ({type(e).__name__})")
                failed = True
            if now.shares(p.id) and not sharing._said_by(p.id).get("yes"):
                grown.append(p.id)
    if grown:                                 # before anything else can go wrong
        setup_people._security("The family map changed", f"At the Mac's keyboard, sharing was stopped for {_names(grown)}. {AFTER}",
                               f"At the Mac's keyboard, the family map was changed. {AFTER}")
    if failed:
        s.say("That didn't work for everybody. Try it again, or turn the whole map off: ./setup.sh open family map.")
        return False
    children = {p.id: {"on": False} for p in picked if p.tier == KID and sharing.house().children.get(p.id, sharing.Child()).on}
    if children and not _keep(s, children=children):
        return False
    s.say("Stopped.")
    return True


def now_words(_: dict | None = None) -> str:
    """How it's set, with nobody named."""
    house = sharing.house()
    if house.problem:
        return "off: its answers can't be read"
    if not house.on:
        return OFF
    now = sharing.Now()
    if now.damaged:
        return "on, but nobody sees anybody just now: the list of phones can't be read"
    n = sum(now.shares(p) for p in now.home.people)
    return f"on, with {n} of {sum(p.tier in (OWNER, ADULT, KID) for p in now.home.people.values())} people sharing"


PARTS = (Part("stop", "stop somebody's sharing", now_words, there=lambda: sharing.house().on),)
