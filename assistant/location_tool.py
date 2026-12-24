# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Asking where somebody is, on a phone that shows the family map.

"Where's Alex?" The assistant's conversation picks only who's meant. This
program looks it up, writes the sentence and says it to the person itself:
"Alex has been at School since 8:05." The conversation is told "answered" and
nothing else, so where somebody is never reaches a model, a paid voice, the
kept answers or the conversation's own record, which has "[where Alex was]".
The map opens on their phone too, whether or not there was a place to tell.

Only the house's saved places are ever named. Somebody who isn't sharing, and
somebody who isn't sharing with whoever asks, are told of in the same words.

It answers the person's own words, in a turn that's being answered now, on an
unlocked phone that may show the map. A job, a reminder, a recap, and anything
a page or an email asked for never get here. At the shared Mac it's always
"That's only on your own phones." While that Mac is always listening the answer
is shown and not said, since the Mac would hear it.

"How was my drive?" goes the same way, where the house shares drives: how far,
how long and how fast, of their own newest one. It never says how it was driven.

"Stop sharing my location" is the program's too (console.py, phone_turns.py),
and works on a locked phone: it only ever shares less. Starting is on the
person's own phone, never out loud. Nobody is messaged when somebody stops, and
nothing keeps that it was said.
"""
from __future__ import annotations

import asyncio
import re
import time

from assistant import config, devices, household, json_state, live_drive, location, location_sharing as sharing, lockdown, vault_scope, weather_here
from assistant.household import GUEST, KID, OWNER
from assistant.vlog import log

TOOL, DRIVE_TOOL = "mcp__map__where_is", "mcp__map__my_drive"
NOT_AT_THE_MAC = "That's only on your own phones."
ME, EVERYBODY = "me", "everybody"

# ---- what the conversation is told ----
ANSWERED = ("Answered. The program told them itself, and you don't have what it said. Don't guess at it or repeat the question: say "
            "nothing more about it, and nothing at all if that was all they asked.")
NOT_HERE = "Not done: the family map isn't on this line. Say so plainly, and don't look for another way to it."
NOBODY_ASKED = "Not done: they didn't ask where anybody is in what they just said. If they want to know, they'll ask."
NO_DRIVE_ASKED = "Not done: they didn't ask about a drive of their own in what they just said."
NO_NAME = "Not done: that name isn't in what they just said. Ask who they mean, by name, and stop there."
WHICH = "Not done: more than one person here goes by that. Ask which one, by their whole name, and stop there."
LOCKED = "Not done: their phone is locked. Say it needs unlocking first, and to ask again then."
NO_TURN = "Not done: they've moved on."
TROUBLE = "Not done: the family map can't be read just now. Say so, and that they can try again in a minute."

# ---- what the person is told, by the program ----
STOPPED = "I'm not sharing your location with anyone, and nothing of it is kept."
A_CHILDS = "Only a grown-up who looks after you can stop that. The app shows who can see you."
NOT_SHARED = "I'm not sharing your location with anyone."
CANT_STOP = "I couldn't stop that just now. You can stop it in the app, or by turning off location for it in your phone's settings."
CANT_TELL = "I can't check that just now. The app shows who can see you."
NOBODY = "I don't have anybody by that name on the family map."
NOT_THIS_PHONE = "The family map isn't on this phone."
HERES_THE_MAP = "Here's the map."

# Any of these, and they're asking. What it guards against is a page's or an email's words, so it can be broad.
_ASKING = re.compile(r"\b(?:where\w*|location|map|track(?:er|ing)?|home|house|school|work|at|left|leave|arrived?|got|get|gotten|back|here|there|far|"
                     r"close|near(?:by)?|out|(?:what|how) about|and|way|coming|going|gone|yet|safe(?:ly)?)\b", re.I)
_JUST_A_NAME = re.compile(r"\W*(?:(?:i mean|i meant|um|uh|no|sorry|please|the)\b\W*)*", re.I)       # what can be around one, said back
SAID_BACK_S = 300                             # how long "which one?" waits for its answer
_ABOUT_ME = re.compile(r"\b(?:i|i'm|im|me|my|mine|we|us)\b", re.I)
_ABOUT_A_DRIVE = re.compile(r"\b(?:driv(?:e|es|ing)|drove|trip|ride|commute|journey|mile(?:s|age)?|kilomet(?:er|re)s?|speed|fast(?:est)?)\b", re.I)
_ABOUT_ALL = re.compile(r"\b(?:every(?:body|one)|(?:any|some)(?:body|one)|all|family|map|kids|children|they|people|who|who's)\b", re.I)


def overheard() -> bool:
    """Whether the Mac is always listening, or may be: it would hear a phone in the same room."""
    now = config.load()
    unsure = any(p.startswith("mic_mode") or config.ALL_DEFAULTS in p for p in now["problems"])
    return unsure or "open" in (config.CFG["mic_mode"], now["mic_mode"])


# ---- the sentence ----------------------------------------------------------------------------------------

def since(then: float, now: float) -> str:
    """"8:05", with as much more as it takes to be sure which one."""
    was, today = time.localtime(then), time.localtime(now)
    clock = time.strftime("%-I:%M", was)
    noon = time.mktime((*today[:3], 12, 0, 0, 0, 0, -1))
    days = round((noon - time.mktime((*was[:3], 12, 0, 0, 0, 0, -1))) / 86400)
    if days <= 0:
        return clock if now - then < 12 * 3600 else f"{clock} this morning"
    if days == 1:
        return f"{clock} last night" if was.tm_hour >= 18 else f"{clock} yesterday {'morning' if was.tm_hour < 12 else 'afternoon'}"
    return f"{clock} {time.strftime('%p', was)} on {time.strftime('%A' if days < 7 else '%B %-d', was)}"


def sentence(now: sharing.Now, who: str, whom: str, known: list[dict] | None) -> tuple[str, bool]:
    """(where `whom` is, as this person may hear it; whether the map says more).
    Somebody who isn't sharing, or not with them, or not heard from in days: all the same words."""
    me, name = who == whom, now.home.people[whom].name
    dot = location.dot(now, who, whom, known)
    if dot is None:
        return ("I don't have a location for you." if me else f"I don't have a location for {name}."), False
    if dot["place"]:
        return f"{'You have' if me else f'{name} has'} been at {dot['place']} since {since(dot['since'], now.at)}.", False
    if known is None:
        return "The saved places can't be read just now, so I can't say it in words.", True
    if not dot["precise"] or dot["acc"] > location.VAGUE_M:
        return f"I only have a rough area for {'you' if me else name}.", True
    if dot["old"]:
        return f"{'You' if me else name} {'were' if me else 'was'}n't at a saved place at {since(dot['at'], now.at)}, the last I heard.", True
    return ("You aren't" if me else f"{name} isn't") + " at a saved place.", True


def _whom(now: sharing.Now, asker: str, who: str, words: str) -> tuple[str, str]:
    """(whose, why not) from who the conversation picked and what the person
    said. ("", "") when it's nobody on the map."""
    if who.casefold() in (ME, "myself", "i"):
        return (asker, "") if _ABOUT_ME.search(words) else ("", NO_NAME)
    if not re.search(rf"(?<!\w){re.escape(vault_scope.key(who))}(?!\w)", vault_scope.key(words)):
        return "", NO_NAME
    named = [p for p in now.home.people.values() if p.tier != GUEST and vault_scope.names_them(who, p) and vault_scope.names_them(words, p)]
    if len(named) > 1:                        # "Alex Kim", said in full, is one of them, and isn't somebody who's only "Alex"
        full, left = [], vault_scope.key(words)
        for p in sorted(named, key=lambda p: -len(p.name)):
            left, times = re.subn(rf"(?<!\w){re.escape(vault_scope.key(p.name))}(?!\w)", " ", left)
            full += [p] * bool(times)
        named = [p for p in full if vault_scope.key(p.name) == vault_scope.key(who)] or full or named
    return ("", WHICH) if len(named) > 1 else (named[0].id, "") if named else ("", "")


def _only_names(who: str, words: str) -> bool:
    """Whether that name is all they said."""
    left, times = re.subn(rf"(?<!\w){re.escape(vault_scope.key(who))}(?!\w)", " ", vault_scope.key(words))
    return times == 1 and bool(_JUST_A_NAME.fullmatch(left))


def ask(line: str, who, words: str, phone, tell, unlocked: bool, at: float | None = None, said_back: bool = False) -> str:
    """Tells the person where `who` is, and gives back what the conversation
    gets. `phone` is their screen (ui_control.OnPhone), `tell` how to reach
    them (phone_turns.PhoneLine.privately). `said_back`: they were just asked
    who they meant, so the name alone will do. Reads files, so off the main loop."""
    if lockdown.refused(line, TOOL):
        return NOT_HERE
    who, words = " ".join(str(who or "").split()).strip(" .?!")[:80], str(words or "").replace("\u2019", "'")
    if not who or not (_ASKING.search(words) or said_back and _only_names(who, words)):
        return NOBODY_ASKED
    hand = phone.phone() if phone else None
    if tell is None or hand is None or hand.line != line:
        return NO_TURN
    if not unlocked:
        return LOCKED
    opens = True
    can_open = not phone.why_not("map")       # before `held`: it looks who may, too
    try:
        with sharing.held():
            now = sharing.Now(at)
            if now.damaged:
                return TROUBLE
            if not now.looks(hand):
                said, kept, opens = NOT_THIS_PHONE, "the family map", False
            elif who.casefold() in (EVERYBODY, "everyone", "family"):
                if not _ABOUT_ALL.search(words):
                    return NO_NAME
                said, kept = "", "the family map"
            else:
                whom, why = _whom(now, hand.person, who, words)
                if why:
                    return why
                if whom:
                    known = location._places()
                    said, more = sentence(now, hand.person, whom, known)
                    said += f" {HERES_THE_MAP}" if more and can_open else ""
                    kept = "where they were" if whom == hand.person else f"where {now.home.people[whom].name} was"
                else:
                    said, kept = NOBODY, "where somebody was"
    except (OSError, devices.Damaged, json_state.Unreadable) as e:
        log(f"[map] a question couldn't be answered ({type(e).__name__})")
        return TROUBLE
    if not said:
        said = HERES_THE_MAP if can_open else "The map can't open on this phone yet. Ask me about one person."
    if not tell(said, f"[{kept}]", not overheard()):
        return NO_TURN
    if opens and can_open:
        from assistant import ui_control      # it needs phone_turns.py, which needs this
        try:
            phone.send("map")
        except (ui_control.NotOnPhone, OSError) as e:
            log(f"[map] it didn't open on a phone ({type(e).__name__})")
    return ANSWERED


def drive(line: str, words: str, phone, tell, unlocked: bool, at: float | None = None) -> str:
    """Tells the person how their own newest drive was, the way ask() does."""
    if lockdown.refused(line, DRIVE_TOOL):
        return NOT_HERE
    words = str(words or "").replace("\u2019", "'")
    if not (_ABOUT_A_DRIVE.search(words) and _ABOUT_ME.search(words)):
        return NO_DRIVE_ASKED
    hand = phone.phone() if phone else None
    if tell is None or hand is None or hand.line != line:
        return NO_TURN
    if not unlocked:
        return LOCKED
    try:
        with sharing.held():
            now = sharing.Now(at)
            if now.damaged:
                return TROUBLE
            said = live_drive.words(now, hand.person, weather_here.celsius(), since) if now.looks(hand) else NOT_THIS_PHONE
    except (OSError, devices.Damaged) as e:
        log(f"[map] a question couldn't be answered ({type(e).__name__})")
        return TROUBLE
    return ANSWERED if tell(said, "[how their drive was]", not overheard()) else NO_TURN


# ---- stopping --------------------------------------------------------------------------------------------------

def stop(phone: devices.Phone) -> str:
    """"Stop sharing my location", from this phone: done, and what to say. For
    everybody at once, and what was kept is deleted. A child's isn't theirs to stop."""
    try:
        if sharing.stop(phone):
            return STOPPED
        now = sharing.Now()
        person = now.home.people.get(phone.person)
        if person is None or person.tier != KID:
            return CANT_STOP
        return CANT_TELL if now.damaged else A_CHILDS if now.shares(person.id) else NOT_SHARED
    except (OSError, devices.Damaged) as e:
        log(f"[map] sharing couldn't be stopped ({type(e).__name__})")
        return CANT_STOP


# ---- the conversation's own ---------------------------------------------------------------------------------------

def about(line: str | None) -> str:
    """What the conversation is told about the map. "" while the house has none."""
    house = sharing.house()
    if not house.on:
        return ""
    if line == household.MAC:
        return f"If anybody here asks where somebody is, or about the family map, say exactly: \"{NOT_AT_THE_MAC}\" Never guess it from anything else."
    tier = household.tier(line)
    if tier == GUEST:
        return ""
    if household.may(line, household.THE_MAP):
        return ("They're on the family map. When they ask where somebody is, or where they are themselves, call where_is once for each person "
                "they named. The program looks it up, tells them itself and opens the map: you never have the answer, so never guess it, from a "
                "note or a calendar or anything else, and say nothing about it afterwards. If they ask again, call it again. "
                + ("my_drive does the same when they ask how their own drive was, how far or how fast: never say how well anybody drives. "
                   if house.size == sharing.DRIVES else "")
                + ("Who can see them is on their phone, and it's their grown-ups' to change."
                   if tier == KID else
                   "Turning sharing on, and choosing who sees them, is in the app, and never yours to do. \"Stop sharing my location\", said on "
                   "its own, stops it for everybody at once, done by the program before you hear it; stopping for one person is in the app. "
                   "Never say or guess when or why somebody else stopped."))
    return ("There's a family map in this house, and it isn't on for this line. If they ask where somebody is, say so, and never guess it from "
            "anything else." + ("" if tier == KID else " If the owner has offered it to them, saying yes is theirs to do, in the app."
                                + (" The house's own answers are in setup, at the Mac." if tier == OWNER else "")))


def servers(line: str, turn, phone, privately, unlocked) -> dict:
    """{"map": the tool}, on a line whose person may ask, else {}. `turn()` is
    (the person's own words, what outside text it has read), `privately()` how
    to tell them, `unlocked()` whether their phone is."""
    if not household.may(line, household.THE_MAP):
        return {}
    from claude_agent_sdk import create_sdk_mcp_server, tool
    which = [float("-inf")]                   # when they were last asked who they meant

    @tool("where_is", "Where somebody on the family map is, when the person asks. The program tells them itself and opens the map; "
          "you only hear that it's answered.", {
              "type": "object", "required": ["who"], "properties": {
                  "who": {"type": "string", "description": f"the name exactly as they said it; \"{ME}\" for the person asking; "
                          f"\"{EVERYBODY}\" to only open the map"}}})
    async def where_is(given):
        tell = privately() if privately else None      # this turn's, before anything waits
        words, ready = str(turn()[0] or ""), bool(unlocked())
        back = time.monotonic() - which[0] < SAID_BACK_S
        said = await asyncio.to_thread(ask, line, (given or {}).get("who"), words, phone, tell, ready, said_back=back)
        if said in (WHICH, NO_NAME, ANSWERED):
            which[0] = time.monotonic() if said != ANSWERED else float("-inf")
        return {"content": [{"type": "text", "text": said}]}

    @tool("my_drive", "How the person's own newest drive was: how far, how long, how fast. The program tells them itself; you only hear "
          "that it's answered.", {"type": "object", "properties": {}})
    async def my_drive(given):
        tell = privately() if privately else None
        words, ready = str(turn()[0] or ""), bool(unlocked())
        return {"content": [{"type": "text", "text": await asyncio.to_thread(drive, line, words, phone, tell, ready)}]}

    return {"map": create_sdk_mcp_server(name="map", version="1.0.0", tools=[where_is, my_drive])}
