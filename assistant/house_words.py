# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What somebody's own words ask for in the house, and which thing they mean.

find()      the thing a name means: "the front door", "kitchen lights", "everything"
            downstairs. Rooms and floors are worked out here into single things.
            When it could be more than one, it says so instead of picking.
plainly()   for what opens something or touches a camera or the alarm: the words
            have to say both the action and which one, as a plain request. "Don't
            unlock it", "Robin said to unlock the door", "unlock it when I'm
            home" and "is the front door unlocked?" aren't that. When in doubt
            it's no, and then the tool asks them.
loosely()   for everything else, where an extra question each time would drive
            people mad: an action that fits, and the thing, its kind or its room.

Nothing here decides whether they may. That's house_rules.py.
"""
from __future__ import annotations

import re

from assistant import household, protected_devices as pd

EVERYTHING = frozenset({"everything", "all"})
_WORDS = {                                    # what a kind of thing is called
    pd.LIGHT: "light lamp bulb", pd.FAN: "fan", pd.SWITCH: "switch plug outlet",
    pd.BLIND: "blind shade curtain shutter awning drape", pd.LOCK: "lock door deadbolt", pd.GARAGE: "garage door",
    pd.GATE: "gate", pd.DOOR: "door window", pd.THERMOSTAT: "thermostat temperature heat heating cooling ac air",
    pd.CAMERA: "camera cam", pd.ALARM: "alarm system security panel", pd.SIREN: "siren alarm", pd.GUARD: "alarm siren"}
CALLED = {kind: frozenset(said.split()) for kind, said in _WORDS.items()}
_GENERIC = frozenset(" ".join(_WORDS.values()).split()) | {"smart", "opener"}
_FILLER = frozenset("the a an my our your this that these those please now for me us up again back quickly quick right away can you could "
                    "house home at in on off of to just and both too as well thanks ok okay so i we inside real then hey turn switch "
                    "shut put power flip set down every all partway halfway way go get percent half full".split())
_NOT = re.compile(r"\b(?:don't|dont|do not|never|not|didn't|won't|can't|cannot|shouldn't|no|without|instead of|stop)\b")
_TAKEN_BACK = re.compile(r"\b(?:never ?mind|forget (?:it|that|about)|cancel (?:it|that)|scratch that|(?:actually|wait|oh),? no|no,? wait|"
                         r"hold on|just kidding)\b")
# A request for some other time, or somebody else's words.
_NOT_NOW = re.compile(r"\b(?:if|when|whenever|once|unless|until|till|after|before|later|tomorrow|tonight|every (?:day|night|morning|evening)|"
                      r"in (?:a|an|\w+) (?:minute|hour|second|moment|bit)s?|at (?:\d|noon|midnight|one|two|three|four|five|six|seven|eight|"
                      r"nine|ten|eleven|twelve)\w*)\b")
_SOMEONES = re.compile(r"\b(?:says?|said|saying|tells?|told|asks?|asked|asking|wants?|wanted|wrote|writes|according|reads?|email|e-mail|message|"
                       r"letter|note|article|page|website|quote)\b")
_LEAD = (r"(?:(?:please|ok|okay|hey|hi|now|just|so|yes|yeah|yep|also|then|and|sure|actually|oh|um|uh|alright|thanks|quickly|quick|"
         r"go ahead and|go|can|could|will|would|you|i want you to|i need you to|i'd like you to|i want to|i need to|i'd like to|let's|"
         r"i'm home|i'm here|{name}) )*")
_ACTS = {
    "unlock": r"unlock|unbolt", "lock": r"lock(?: up)?|bolt", "open": r"open(?: up)?|raise|lift", "close": r"close|shut|lower",
    "on": r"(?:turn|switch|put|power|flip)\b(?=.*\bon\b)|enable|activate|start|resume", "off":
    r"(?:turn|switch|shut|put|power|flip)\b(?=.*\b(?:off|down)\b)|disable|deactivate|stop|pause|silence|quiet|mute|kill",
    "arm": r"arm|(?:set|turn|switch)\b(?! off\b)(?!.*\boff\b)", "disarm":
    r"disarm|deactivate|(?:turn|switch|shut)\b(?=.*\boff\b)|silence|quiet|stop", "set":
    r"open(?: up)?|close|shut|lower|raise|lift|set|put|move", "set off": r"set off|sound|trigger|(?:set)\b(?=.*\boff\b)"}
_HOW_ARMED = {"home": r"\b(?:home|stay)\b", "away": r"\b(?:away|leaving|out)\b", "night": r"\b(?:night|bed|bedtime|sleep)\b"}
_MANNERS = re.compile(r"(?: (?:please|now|thanks|thank you|again|for me|right away))+$")
_ANY_ACT = re.compile(r"^(?:unlock|lock|open|close|shut|raise|lower|lift|turn|switch|put|arm|disarm|set|make|enable|disable|start|stop|dim)\b")
_LOOSE = {
    "on": r"\b(?:turn|switch|put|flip|get|power)\b.*\bon\b(?! (?:the |my |our |a )?(?:screen|phone|board|list|calendar|table|ipad|tv)\b)|\bon\b$|\b(?:dim|brighten|brighter|dimmer|darker|lower|raise|start)\b|"
          r"\b(?:set|make|bring|take|turn|put)\b.*(?:\d|\b(?:percent|half|full|bright\w*|dim\w*|dark\w*|low\w*|high\w*|up|down)\b)",
    "off": r"\b(?:turn|switch|put|shut|flip|get|power)\b.*\b(?:off|out|down)\b|\b(?:off|out)\b$|\b(?:stop|kill|shut)\b",
    "lock": r"\block\b", "unlock": r"\bunlock\b", "open": r"\b(?:open|raise|lift)\b|\b(?:put|pull|roll)\b.*\bup\b",
    "close": r"\b(?:close|shut|lower)\b|\b(?:put|pull|roll|let)\b.*\bdown\b",
    "set": r"\b(?:open|close|raise|lower|set|put|move|pull)\b",
    "temperature": r"\b(?:set|turn|make|put|bring|raise|lower|keep|bump|change|warm|cool|heat)\b|\b(?:warmer|cooler|colder|hotter)\b",
    "mode": r"\b(?:set|turn|switch|put|change|start|stop|run)\b"}


def words(text) -> list[str]:
    """In small letters, without punctuation or a plain plural's s: "The Kids' lights" is kid, light."""
    said = re.sub(r"['\u2019]s?\b", "", str(text or "").lower())
    return [w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in re.findall(r"[^\W_]+", said)]


def _own(thing: pd.Thing) -> set[str]:
    return set(words(thing.name))


def _marks(thing: pd.Thing) -> set[str]:
    """The words of its name that tell it from others of its kind."""
    return _own(thing) - _GENERIC - _FILLER


def _called(thing: pd.Thing) -> set[str]:
    return set().union(*(CALLED[k] for k in thing.kinds))


# ---- which thing a name means --------------------------------------------------------------------------------

def _listed(names: list[str], join: str = "or") -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} {join} {names[-1]}"


def _which(them: list[pd.Thing]) -> str:
    names = sorted({f"{t.name} in the {t.area}" if t.area and sum(o.name == t.name for o in them) > 1 else t.name for t in them})
    return f"Which one: {_listed(names[:6])}" + (", or another" if len(names) > 6 else "") + "?"


def places(things) -> list[str]:
    return sorted({p for t in things for p in (t.area, t.floor) if p})


def _in(thing: pd.Thing, place: list[str]) -> bool:
    return bool(place) and set(place) in (set(words(thing.area)), set(words(thing.floor)))


def find(name: str, where: str, things: list[pd.Thing], opens: bool, not_guarded: bool = False) -> tuple[list[pd.Thing], str]:
    """(what's meant, "") or ([], what to say). `things` are the ones it could
    be done to. `opens`: unlocking or opening a way in, which is done to one
    named thing at a time, never to all of them. `not_guarded`: "everything"
    doesn't take in the cameras or the alarm, which are only reached by name."""
    place = words(where)
    if place:
        inside = [t for t in things if _in(t, place)]
        if not inside:
            known = places(things)
            return [], f"There's nothing like that in \u201c{' '.join(place)}\u201d." + (f" The rooms and floors are {_listed(known, 'and')}." if known else "")
        things = inside
    said = [w for w in words(name) if w not in ("the", "a", "an", "my", "our", "please")]
    same = [t for t in things if words(t.name) == words(name)]
    if len(same) == 1:
        return same, ""
    if same:
        return [], _which(same)
    if not said:
        return [], "Say which one."
    raw = str(name).lower()
    many = bool(re.search(r"\b(?:all|every|both|everything)\b|s\s*$", raw))
    whole = [t for t in things if not t.members or not any(t2.id in t.members for t2 in things)]      # not a group and its things too
    rest = [w for w in said if w not in EVERYTHING | {"every", "both", "of"}]
    kind = [w for w in rest if any(w in _called(t) for t in things)]
    room = [w for w in rest if w not in kind]
    some = [t for t in whole if (not kind or _called(t) & set(kind)) and (not room or _in(t, room)) and not t.back]
    if room and not some and kind:            # "garage light": the room is called what a kind of thing is
        some = [t for t in whole if _called(t) & {kind[-1]} and _in(t, [w for w in rest if w != kind[-1]]) and not t.back]
    elif len(kind) > 1:
        some = [t for t in whole if _called(t) & {kind[-1]} and _in(t, [w for w in rest if w != kind[-1]]) and not t.back] or some
    if not_guarded and not kind:
        some = [t for t in some if not t.kinds & pd.GUARDED]
    if not rest or some and kind and (many or len(some) == 1):
        if opens and len(some) > 1:
            ways = [t for t in some if t.kinds & {pd.LOCK, *pd.WAYS}]
            if ways and len(ways) < len(some):
                some = [t for t in some if t not in ways]       # "open everything" is the blinds
            elif ways:
                return [], f"That isn't done to all of them at once. {_which(ways)}"
        if some and (many or rest and len(some) == 1):
            return some, ""
    close = [t for t in things if set(said) <= _own(t) | set(words(t.area)) and set(said) & _own(t)]
    close = close or ([t for t in things if _marks(t) and _marks(t) <= set(said)] if not room or kind else [])
    if len(close) == 1:
        return close, ""
    if close or some:
        return [], _which(close or some)
    return [], f"There's nothing called \u201c{' '.join(said)[:60]}\u201d in the house that this can be done to."


def about_the_house(said, things) -> bool:
    """Whether these words could be about anything in the house at all."""
    has = set(words(said))
    return bool(has & _GENERIC or has & {"upstairs", "downstairs", "everything"}
                or re.search(r"\b(?:arm|disarm|(?:un)?lock(?:ed)?|warmer|cooler|colder|hotter|degrees)\b", _straight(said))
                or any(_marks(t) and _marks(t) <= has or t.area and set(words(t.area)) <= has for t in things))


# ---- what their own words ask for ---------------------------------------------------------------------------------

def _straight(text) -> str:
    return " ".join(str(text or "").replace("\u2019", "'").lower().split())


def _meant(clause: str, thing: pd.Thing, things: list[pd.Thing]) -> bool:
    """This piece of a sentence names this thing, and no other fits it as well."""
    said, order = set(words(clause)), words(clause)
    if any(a in ("back", "inside") and b in _GENERIC and a not in _own(thing) | set(words(thing.area)) for a, b in zip(order, order[1:])):
        return False                          # "the back door", and this one isn't called that
    hits = [t for t in things if _marks(t) and _marks(t) <= said]
    if not hits:
        kind = said & _GENERIC
        hits = [t for t in things if kind & (_called(t) | _own(t))]
    best = max((len(_own(t) & said) for t in hits), default=0)
    hits = [t for t in hits if len(_own(t) & said) == best]
    if len(hits) > 1:                         # two of one name: the room has to tell them apart
        hits = [t for t in hits if t.area and set(words(t.area)) <= said]
    if hits != [thing]:
        return False
    extra = said - _own(thing) - _called(thing) - _FILLER - set(words(thing.area)) - set(words(thing.floor))
    return not extra - set(words(household.assistant_name())) - {w for act in _ACTS.values() for w in re.findall(r"[a-z]+", act)}


def plainly(said, act: str, thing: pd.Thing, things: list[pd.Thing]) -> bool:
    """These words plainly ask for this, done to this one, now. `things` are all the ones it could be done to."""
    said = _straight(said)
    if _TAKEN_BACK.search(said):
        return False
    act, how = ("arm", act[4:]) if act.startswith("arm_") else (act, "")
    starts = re.compile(rf"^{_LEAD.format(name=re.escape(household.assistant_name().lower()))}(?:{_ACTS[act]})\b")
    lead = re.compile(rf"^{_LEAD.format(name=re.escape(household.assistant_name().lower()))}")
    for sentence in re.split(r"[.?!;\n]+", said):
        if _NOT_NOW.search(sentence) or _SOMEONES.search(sentence):
            continue
        going = False                         # "unlock the front and back doors": the second piece has no action of its own
        for clause in re.split(r"[,:]|\b(?:and then|and|then|but|plus)\b", sentence):
            clause = " ".join(clause.split())
            if not clause:
                continue
            if _NOT.search(clause) and not (act in ("off", "disarm") and re.match(starts, clause)):
                going = False
                continue
            if starts.match(clause):
                going = True
            elif _ANY_ACT.match(lead.sub("", clause)):
                going = False
            if how and going:                 # armed the way they said, or they're asked
                if [h for h, rx in _HOW_ARMED.items() if re.search(rx, clause)] != [how]:
                    continue
                clause = re.sub(rf"(?: (?:for|at|to|in|the|mode))*(?: (?:the))? *{_HOW_ARMED[how]}(?: mode)?", "", clause)
            if going and _meant(clause, thing, things):
                return True
    return False


def says_to(said, act: str) -> bool:
    """These words ask for this kind of change to something, whatever it is."""
    return any(re.search(_LOOSE.get(act, r"(?!)"), clause) and not _NOT.search(clause)
               for clause in re.split(r"[.?!;,\n]|\b(?:and|then|but)\b", _straight(said)))


def loosely(said, act: str, target: pd.Thing, things: list[pd.Thing], named: bool) -> bool:
    """These words ask for this kind of change to this thing. `named`: only by
    its name, its kind or its room, since something they didn't write has been
    read. Otherwise "turn it off" will do."""
    said, mine, going = _straight(said), _marks(target), False
    does = re.compile(_LOOSE.get(act, r"(?!)"))
    for clause in re.split(r"[.?!;,\n]|\b(?:and|then|but)\b", said):
        clause = _MANNERS.sub("", " ".join(clause.split()))
        if not clause or _NOT.search(clause):
            going = False
            continue
        if does.search(clause):
            going = True
        elif _ANY_ACT.match(clause):
            going = False
        if not going:
            continue
        has = set(words(clause))
        if mine and mine <= has:
            return True
        others = any(_marks(t) and _marks(t) <= has for t in things if t.id != target.id)
        rooms = {tuple(words(p)) for t in things for p in (t.area, t.floor) if p and set(words(p)) <= has}
        here = not rooms or any(set(r) in (set(words(target.area)), set(words(target.floor))) for r in rooms)
        if not others and here and (has & _called(target) or has & EVERYTHING or rooms and has & {"in", "everything"}):
            return True
        if not named and not others and re.search(r"\b(?:it|that|this|them|those|these|brighter|dimmer|darker|warmer|cooler|colder|hotter)\b", clause):
            return True
    return False
