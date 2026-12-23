# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setup's questions about what somebody else may have. It's the owner's call.

  theirs      one other person's answers: take what we suggest, all of it shown
              first, or go through it a thing at a time. Asked before their
              phone is added, and again whenever the owner likes
              (phone_pair.py). Then the house, if it's connected
              (setup_home.py, setup_house.py)
  the_mac     the shared Mac's own: looking things up there, and the lists.
              Asked with the rest about the Mac (mac_use.py)

Nothing's anybody's until it's answered, and pressing Return through a question
asked for the first time isn't an answer. Each one says what it does and what
it risks. What nobody can have on a phone isn't here (household.CEILING).
Nothing is saved until the last one, all of it at once (household.answer).

What isn't asked yet, and stays as it was: which alerts they hear, an email of
their own, their day's own note, and which children they look after.

Opening anything further for somebody whose phone is in already, or at the Mac,
is told to the owner as a security alert. What's on the Mac's own screen then
doesn't say about whom.

Only adults are asked about here for now, as only they can have a phone.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from assistant import alerts, devices, household, packets, wake_word
from assistant.setup_engine import ONE_OF, TEXT, Asking, Now, Pick, Problem, Question, Session, Step, card, yes_no

OFF, READ, CHANGE = household.OFF, household.READ, household.CHANGE
SWITCH, YES_NO, HOW_FAR, SEARCHES, DAYS, WHO = "a switch", "yes or no", "how far", "searches", "days", "who"
ANY = "as many as they like"
LATER = Pick("later", "not now", "Nothing changes.", also=("later",))
_BY = {"both": list(household.MAY_REMIND), "them": [household.BY_SELF], "you": [household.BY_OWNER]}


@dataclass
class Draft:
    """Somebody's answers while they're being gone through."""
    on: set[str]
    given: dict


@dataclass(frozen=True)
class Row:
    key: str                                  # a switch (household.ITEMS), or one of household.Answers
    name: str
    ask: str
    does: str
    risk: str = ""
    kind: str = SWITCH
    needs: Callable[[Draft], bool] = lambda d: True      # only asked when it means anything
    looser: Callable = lambda now, was: bool(now) and not was      # whether this answer opens more than that one did


def _looks_up(d: Draft) -> bool:
    return "web_search" in d.on


def _less(now, was) -> bool:
    return bool(was) and not now


def _further(now, was) -> bool:
    far = (OFF, READ, CHANGE)
    return far.index(now) > far.index(was)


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
ROWS = (
    *_WEB, _LISTS,
    Row("my_day", "Their own day's note", "Keep a note of their own day, when they ask?", "It's in their own folder in your notes.",
        "The assistant reads it to nobody else, but you can open any file on this Mac."),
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
    Row("phone_reminders", "Reminders on their phone", "Reminders on their phone at all?", "Theirs, and the ones for everybody.", "", YES_NO),
    Row("reminded_by", "Who may remind them", "Who may put a private reminder on their phone?", "Both of you, only them, or only you.", "",
        WHO, lambda d: d.given["own_reminders"] and d.given["phone_reminders"], lambda now, was: False))
AT_THE_MAC = (*_WEB, _LISTS)


# ---- what they are -------------------------------------------------------------------------------------------------

def _rows(who: str) -> tuple[Row, ...]:
    return AT_THE_MAC if who == household.MAC else tuple(r for r in ROWS if r.key != "hands_free" or r.key in wake_word.items())


def _drafted(who: str, on, given: dict) -> Draft:
    """`on` and `given` as the rows have them: mail and calendar are one answer each, off when they're not on."""
    on = {f for f in on if f != household.HOUSE}
    mine = {r.key: given[r.key] for r in _rows(who) if r.kind != SWITCH and r.key in given}
    if who != household.MAC:
        mine.update({k: given[k] if k in on else OFF for k in household.CONNECTED})
        mine["reminded_by"] = [x for x in household.MAY_REMIND if x in mine["reminded_by"]]
    return Draft(on, mine)


def _suggested(who: str) -> Draft:
    tier = household.MAC if who == household.MAC else household.load().people[who].tier
    on, given = household.suggested(tier)
    plain = {k: getattr(household.Answers(), k) for k in (r.key for r in _rows(who) if r.kind != SWITCH)}
    return _drafted(who, on, {**plain, **given})


def now(who: str) -> Draft:
    """How it is, answered or not."""
    house = household.load()
    line = house.lines.get(who if who == household.MAC else household.phone_line_id(who))
    answers = house.people[who].answers if who != household.MAC else line.card if line else household.Answers()
    on = {f for f in (line.on if line else ()) if answers.given_as or f in household.BEFORE}
    d = _drafted(who, on, {r.key: getattr(answers, r.key) for r in _rows(who) if r.kind != SWITCH})
    if who == household.MAC and not answers.given_as:        # as it has been since the start (web_search.py, pictures.py)
        d.given.update(searches_a_day=None, log_days=90, mild_pictures=False)
    return d


def answered(who: str) -> bool:
    house = household.load()
    if who == household.MAC:
        return bool(house.lines.get(who) and house.lines[who].card.given_as)
    return who in house.people and bool(house.people[who].answers.given_as)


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
        return {"both": "both of you", "them": "only them", "you": "only you"}[_by(value)]
    return "yes" if value else "no"


def _by(value) -> str:
    return next((k for k, v in _BY.items() if set(v) == set(value)), "both" if household.BY_SELF in value and household.BY_OWNER in value
                else "them" if household.BY_SELF in value else "you")


def listed(who: str, d: Draft) -> str:
    return "; ".join(f"{row.name}: {_words(row, _value(row, d))}" for row in _rows(who) if row.needs(d)) + "."


# ---- asking --------------------------------------------------------------------------------------------------------

def _number(most: int, words: tuple[str, ...] = ()):
    def fits(typed: str) -> str | None:
        got = " ".join(typed.lower().split()).rstrip(".")
        return got if got.isdecimal() and int(got) <= most else ANY if words and got in words else None
    return fits


def _one(who: str, row: Row, d: Draft, asked_before: bool) -> Asking:
    """One thing: what it does, what it risks, and the owner's answer. Return keeps one that was given before, and nothing else."""
    was, ours = _value(row, d), _value(row, _suggested(who))
    more = {"title": row.name, "card": card(row.does, "", _words(row, ours), row.risk)}
    key, keeps = f"people.{'mac.' if who == household.MAC else ''}{row.key}", f"keeps it as it is, {_words(row, was)}"
    if row.kind in (SWITCH, YES_NO):
        got = yield yes_no(key, row.ask, was if asked_before else None, **more)
    elif row.kind == HOW_FAR:
        got = yield Question(key, row.ask, ONE_OF, keep=was if asked_before else None, keep_says=keeps if asked_before else "", picks=(
            Pick(OFF, "closed", also=("close", "off", "no")), Pick(READ, "reading", also=("read",)),
            Pick(CHANGE, "sending" if row.key == "mail" else "changing", also=("change", "both"))), **more)
    elif row.kind == WHO:
        got = _BY[(yield Question(key, row.ask, ONE_OF, keep=_by(was) if asked_before else None, picks=(
            Pick("both", "both", also=("both of us",)), Pick("them", "only them", also=("them",)),
            Pick("you", "only me", also=("me", "you"))), **more))]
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


def _through(who: str, d: Draft, asked_before: bool) -> Asking:
    for row in _rows(who):
        if row.needs(d):
            yield from _one(who, row, d, asked_before)


def _page(who: str, whose: str) -> tuple:
    ours = _suggested(who)
    risks = [f"{r.name}: {r.risk}" for r in _rows(who) if r.risk and r.needs(ours) and r.looser(_value(r, ours), _value(r, _closed(who)))]
    return (f"We don't set any rule for you. Here's what we'd answer for {whose}, and you can change any of it later.",
            listed(who, ours), *((" ".join(["The risks we know of.", *risks]),) if risks else ()))


def _closed(who: str) -> Draft:
    """The least anybody could have."""
    bare = household.Answers()
    return _drafted(who, (), {r.key: getattr(bare, r.key) for r in _rows(who) if r.kind != SWITCH})


def _asked(who: str, whose: str, ask: str, keep_first: bool = False) -> Asking:
    """The answers for this person or the Mac, not saved yet, or None to leave them as they are."""
    before, d = answered(who), now(who)
    ours = Pick("ours", "use the suggestions", "All of it, as it's written here.", also=("suggestions",))
    through = Pick("through", "go through them", "One thing at a time.", also=("go through",))
    where = "people.mac" if who == household.MAC else "people.what"
    if before:
        about = (Now(f"How it is now. {listed(who, d)}"), *_page(who, whose))
        got = yield Question(where, ask, ONE_OF, about=about, keep="keep", picks=(
            Pick("keep", "keep them", "Nothing changes.", also=("keep",)), through, ours))
    else:
        got = yield Question(where, ask, ONE_OF, about=_page(who, whose), keep="later" if keep_first else None, picks=(ours, through, LATER))
    if got in ("keep", "later"):
        return None
    if got == "ours":
        kept = d.on - {r.key for r in _rows(who)}
        d = _suggested(who)
        d.on = d.on & {r.key for r in _rows(who)} | kept
    else:
        yield from _through(who, d, before)
    return d


def opened(who: str, was: Draft, d: Draft) -> list[str]:
    """What these answers open further than those did, by its name."""
    return [r.name for r in _rows(who) if r.needs(d) and r.looser(_value(r, d), _value(r, was) if r.needs(was) else _value(r, _closed(who)))]


def save(who: str, d: Draft, was: Draft, then: str) -> None:
    """All of it at once. `then`: what they were when it was asked, so answers for an adult are never a child's."""
    given, on = dict(d.given), set(d.on)
    if who != household.MAC:
        for k in household.CONNECTED:
            how_far = given.pop(k)
            (on.discard if how_far == OFF else on.add)(k)
            given[k] = READ if how_far == OFF else how_far
    household.answer(who, on=sorted(on), then=then, **given)
    more = opened(who, was, d)
    if more and (who == household.MAC or devices.on(household.phone_line_id(who))):
        _tell(who, more)


def _tell(who: str, more: list[str]) -> None:
    after = "If that wasn't you, look at it there: "
    if who == household.MAC:
        text = f"At the Mac's keyboard, this was opened further at the Mac: {', '.join(more)}. {after}python -m assistant.mac_use."
        shared = None
    else:
        shared = "At the Mac's keyboard, what somebody's phone may have was opened further. " + after + "python -m assistant.phone_pair answers."
        text = (f"At the Mac's keyboard, this was opened further for {household.load().people[who].name}: {', '.join(more)}. "
                f"{after}python -m assistant.phone_pair answers.")
    alerts.owner("What somebody may have changed" if shared else "Your Mac settings changed", text, security=True, on_screen=shared,
                 packet=packets.make(text, origin="code", sender="setup", source="the owner's answers at the Mac"))


def the_mac() -> Asking:
    """The Mac's own answers, not saved yet: what comes back is save_the_mac's, or None."""
    d = yield from _asked(household.MAC, "whoever is at this Mac", "What may whoever is at this Mac look up?", keep_first=True)
    return d


def save_the_mac(d: Draft | None) -> None:
    if d is not None:
        save(household.MAC, d, now(household.MAC), household.MAC)


def mac_words() -> str:
    """How it is at the Mac, for whoever asks at the keyboard. "" until it's answered."""
    return f"Looking things up here. {listed(household.MAC, now(household.MAC))}" if answered(household.MAC) else ""


def theirs(s: Session, who: str) -> Asking:
    """One other adult's answers, then what they may do in the house."""
    from assistant import setup_home, setup_house, setup_steps      # here: they ask who may have a phone, which asks this
    person = household.load().people.get(who)
    if person is None or person.tier != household.ADULT:
        s.say("Only another adult in the household can have a phone, for now.")
        return False
    was, short = now(who), person.name.split()[0]
    d = yield from _asked(who, person.name, f"What may {short} have? It's your call.")
    if d is not None:
        save(who, d, was, person.tier)
        s.kept += 1
        setup_steps._household_notes(s)
    if not answered(who):
        s.say(f"Then {short} has only the plain things for now, and no phone.")
        return False
    if setup_home._connected():
        yield from setup_home._lines(s, [household.phone_line_id(who)])
        yield from setup_house.ask(s)         # what's left for later stays closed there
    s.say(f"Not asked yet: which alerts {short} hears besides the ones about smoke, water and the like, and which children they look after.")
    return True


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
    step = Step(f"what {short} may have", lambda s, part: theirs(s, who))
    try:
        with Session((*setup_steps.STEPS, step), setup.say, setup._heading, only=step.name) as s:
            setup._go(s)
            return step.name in s.finished
    except (Problem, household.Problem) as e:
        setup.say(str(e))
        return False
