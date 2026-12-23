# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setup's questions about who may do what in the house. It's the owner's call.

  who       for each line the house is on for: take what we suggest, all of it
            shown first, or go through it, one kind of thing at a time
  odd       when the odd hours are
  screen    what the Mac's shared screen says of an alert about the house
  left out  the switches and lights that were left out, and putting one back
  out       whether anything is different while they're out, for each line. It's
            asked once they've picked what says where they are (setup_home.py)

Only what this house really has is asked about (house_rules.ROWS). Nothing
counts until it's answered: until then the house stays closed on that line, and
pressing Return through a question asked for the first time isn't an answer.
Each card says the risk, and none of the answers is closed to anybody.

It's part of the Home Assistant step (setup_home.py), asked right after the
lines. It comes back by itself for whatever is new: a line, the first gate, or
somebody joining or leaving, since the Mac is everybody's. What's saved goes
through house_rules.save, which tells the owner when something was opened up.
"""
from __future__ import annotations

import copy
import re

from assistant import device_picture, home_assistant as ha, home_basics, house_rules as hr, household, protected_devices as pd, setup_extras
from assistant.config import CFG
from assistant.setup_engine import ONE_OF, Asking, Now, Pick, Question, Session, yes_no

LATER = Pick("later", "not now", "It stays closed until you answer.", also=("later",))
_FOUR = (Pick(hr.YES, "yes"), Pick(hr.YES_TELL, "yes, and tell me", also=("yes and tell me", "yes tell me")),
         Pick(hr.NO_TELL, "no, and tell me", also=("no and tell me", "no tell me")), Pick(hr.NO, "no"))
FOUR_ARE = "\u201cTell me\u201d sends you an alert each time, by every way you have."
SHOWN = "house left out"                      # setup's own answer: what was left out has been shown once
_SAME = Pick("same", "same as usual", also=("same",))
_WHEN = {m: said for m, said in hr.MOMENTS.items() if said}
_MOMENT_RISK = {
    hr.ODD: "Without \u201ctell me\u201d, nobody hears that a door was opened at 2 AM.",
    hr.LOCKED: "Whoever picks the phone up, or is heard by it, can ask. If opening something stays yes, they can open the door.",
    hr.OUT: "It goes by where your phone is, and nothing else. A phone that's flat, or stopped saying where it is, can count as being where it "
            "last was. Not knowing at all counts as out, like while Home Assistant restarts. "
            "What you close is then closed to everybody asking there, someone at home without a key included. It says no \u201cright now\u201d, "
            "never that you're out."}
_WAYS = ("secure", "unlock", "garage", "gate", "door")
_TELLS = {hr.YES: hr.YES_TELL, hr.NO: hr.NO_TELL}
_EARS = ("The microphone is always listening here, so a voice through a window or from a television could ask for a door.",)
_BACK_RISK = (
    "Whether a switch like this opens or closes something can't be told, and many garage relays only toggle: \u201cclose\u201d could "
    "open it. As an everyday thing, whoever may work the lights can work it. As a way in, it goes by your answer for those. Either way "
    "it's only worked when somebody names it.")
_HOURS = "That should be two times, like 11 PM to 5 AM."


# ---- what there is to ask ---------------------------------------------------------------------------------

def _kinds() -> set[str]:
    return pd.kinds(ha.everything())


def _lines() -> list[str]:
    """The lines the house is on for: the Mac first, then the owner's phone."""
    return sorted(household.house_lines(), key=lambda lid: (lid != household.MAC, household.tier(lid) != household.OWNER, lid))


def _is(lid: str) -> str:
    if lid == household.MAC:
        return "The Mac, for whoever is in the room"
    return "Your phone" if household.tier(lid) == household.OWNER else f"{household.speaker(lid)}'s phone"


def _unit() -> str:
    return str(ha.saved_lists().get("unit") or "°F")


def show(f: float) -> str:
    """A temperature in the home's own unit."""
    return f"{ha.in_unit(f, _unit()):g} {_unit()}"


def _suggested(lid: str) -> dict:
    return hr.suggested(household.MAC if lid == household.MAC else household.tier(lid))


def _draft(lid: str) -> dict:
    """This line's answers as they are, or none yet."""
    now = hr.read().lines.get(lid) if hr.answered(lid) else None
    if now is None:
        person = household.line(lid).person
        now = {"who": person.id if person else "", "answers": {}, "limits": {}}
    return copy.deepcopy(now)


def _keep(s: Session, lid: str, mine: dict) -> None:
    if lid == household.MAC:
        mine = {**mine, "people": sorted(household.load().people)}
    hr.save(lambda house: {**house, "lines": {**house["lines"], lid: mine}})
    s.kept += 1


# ---- one thing, for one line ----------------------------------------------------------------------------------

def _still_looser(moment: str, usual: str) -> bool:
    """A moment's answer lets something happen, or keeps something quiet, that the usual one no longer does."""
    may, told = (hr.YES, hr.YES_TELL), (hr.YES_TELL, hr.NO_TELL)
    return moment in may and usual not in may or (moment in may) == (usual in may) and usual in told and moment not in told


def _here(row: str) -> tuple:
    names = sorted({t.name for t in ha.everything().things.values() if t.alone and t.kinds & hr.ROWS[row].needs})
    return (Now(f"Here: {', '.join(names[:12])}" + (f" and {len(names) - 12} more." if len(names) > 12 else ".")),) if names else ()


def _row(lid: str, row: str, mine: dict) -> Asking:
    """The usual answer, and any moment it would leave looser."""
    r, by, mac = hr.ROWS[row], dict(mine["answers"].get(row, {})), lid == household.MAC
    risk = r.risk if mac else r.risk_phone
    got = yield Question(
        f"house.{lid}.{row}", f"{r.title}?", ONE_OF, picks=_FOUR, keep=by.get(hr.USUAL), about=(
            Now(f"{_is(lid)}."), *_here(row), *((f"The risk: {risk}",) if risk else ()),
            *(_EARS if mac and CFG["mic_mode"] == "open" and row in ("unlock", "garage", "gate", "door") else ()),
            f"We suggest \u201c{hr.ANSWERS[_suggested(lid)['answers'][row][hr.USUAL]]}\u201d. {FOUR_ARE}"))
    by[hr.USUAL] = got
    for m in _WHEN:
        if m in by and _still_looser(by[m], got) and (yield yes_no(
                f"house.{lid}.{row}.{m}.tighten", f"Make it the same {_WHEN[m]}?", True, about=(
                    f"{_WHEN[m].capitalize()} your answer is still \u201c{hr.ANSWERS[by[m]]}\u201d, which is looser than what you just said.",))):
            del by[m]
    mine["answers"][row] = by
    if row == "temperature":
        yield from _range(lid, hr.USUAL, mine)


def _two(text: str) -> list[float] | None:
    got = re.fullmatch(r"(?:between )?(-?\d{1,3}(?:\.\d)?)\s*°?[cf]?\s*(?:to|and|-|\u2013)\s*(-?\d{1,3}(?:\.\d)?)\s*(?:°?[cf]|degrees)?", " ".join(text.lower().split()))
    two = [round(ha.fahrenheit(float(x), _unit()), 1) for x in got.groups()] if got else None
    two = two and [min(max(x, hr.COLDEST), hr.HOTTEST) if hr.COLDEST - 1 <= x <= hr.HOTTEST + 1 else x for x in two]      # half a degree, rounded
    return two if two and hr.COLDEST <= two[0] <= two[1] <= hr.HOTTEST else None


def _range_words(two) -> str:
    low, high = (ha.in_unit(x, _unit()) for x in two)
    return f"{low:g} to {high:g}"


def _range(lid: str, moment: str, mine: dict) -> Asking:
    limits, usual = mine.setdefault("limits", {}), moment == hr.USUAL
    ours = _suggested(lid)["limits"].get(moment)
    now = _range_words(limits[moment]) if moment in limits else None if usual else "same"
    got = yield Question(
        f"house.{lid}.range.{moment}", "How low and how high may it be set?" if usual else f"How low and how high {_WHEN[moment]}?",
        keep=now, keep_says="" if usual or moment in limits else "keeps it the same as usual", about=(
            Now(f"{_is(lid)}." + ("" if usual or hr.USUAL not in limits else f" Usually {_range_words(limits[hr.USUAL])} {_unit()}.")),
            "Below the first or above the second it says no, and says both."
            + (f" We suggest {_range_words(ours)} {_unit()}." if ours else "")),
        fits=lambda typed: "same" if not usual and typed.lower().strip(" .") in ("same", "same as usual") else (
            typed if _two(typed) else None),
        no=f"That should be two temperatures in {_unit()}, like {_range_words([62, 78])}.")
    if got == "same":
        limits.pop(moment, None)
    elif got != now:                          # what's there stays as exact as it was
        limits[moment] = _two(got)
    if usual:
        low, high = limits[hr.USUAL]
        for m in _WHEN:
            if m in limits and (limits[m][0] < low or limits[m][1] > high) and (yield yes_no(
                    f"house.{lid}.range.{m}.tighten", f"Make it the same {_WHEN[m]}?", True, about=(
                        f"{_WHEN[m].capitalize()} it may still go from {_range_words(limits[m])}, which is further than what you just said.",))):
                del limits[m]


def _moment(lid: str, m: str, rows: list[str], mine: dict) -> Asking:
    """Whether anything is different at this moment."""
    ours = {row: _suggested(lid)["answers"][row].get(m) for row in rows}
    # Nothing we'd suggest for a moment is ever looser than what they just said.
    ours = {row: a for row, a in ours.items() if a and a != mine["answers"][row][hr.USUAL] and not _still_looser(a, mine["answers"][row][hr.USUAL])}
    by_ours: dict[str, list[str]] = {}
    for row, a in ours.items():
        by_ours.setdefault(hr.ANSWERS[a], []).append(hr.ROWS[row].title)
    there = any(m in mine["answers"][row] for row in rows)
    tells = {row: a for row in rows if m == hr.OUT and row in _WAYS and (a := _TELLS.get(mine["answers"][row][hr.USUAL]))}
    got = yield Question(
        f"house.{lid}.{m}", f"Should anything be different {_WHEN[m]}?", ONE_OF, keep="now" if there else None, about=(
            Now(f"{_is(lid)}."), *((f"Odd hours are {hours()} now. You can change that next.",) if m == hr.ODD else ()),
            f"The risk: {_MOMENT_RISK[m]}",
            *(("What we suggest: " + " ".join(f"\u201c{a}\u201d for: {'; '.join(titles)}." for a, titles in by_ours.items()),) if ours else ()),
            *(("We suggest no: the same as usual. To hear of it, being told does more than a closed door.",) if m == hr.OUT else ())),
        picks=(Pick("no", "no", "The same as usual.", also=("same",)),
               *((Pick("ours", "as you suggest"),) if ours else ()),
               *((Pick("tell", "tell me about locks and ways in", "The same as usual, with an alert each time.", also=("tell me", "tell")),) if tells else ()),
               Pick("choose", "choose", "Goes through it, one kind of thing at a time."),
               *((Pick("now", "as it is"),) if there else ())))
    if got == "now":
        return
    for row in rows:
        by = mine["answers"][row]
        if got == "choose":
            yield from _one_moment(lid, m, row, mine)
        elif got == "ours" and row in ours:
            by[m] = ours[row]
        elif got == "tell" and row in tells:
            by[m] = tells[row]
        else:
            by.pop(m, None)
    if "temperature" in rows and got != "choose":
        mine["limits"].pop(m, None)
        far, usual = _suggested(lid)["limits"].get(m), mine["limits"][hr.USUAL]
        if got == "ours" and far and max(far[0], usual[0]) <= min(far[1], usual[1]):
            mine["limits"][m] = [max(far[0], usual[0]), min(far[1], usual[1])]


def _one_moment(lid: str, m: str, row: str, mine: dict) -> Asking:
    by = mine["answers"][row]
    a = yield Question(f"house.{lid}.{row}.{m}", f"{hr.ROWS[row].title}, {_WHEN[m]}?", ONE_OF, picks=(_SAME, *_FOUR), keep=by.get(m, "same"),
                       about=(Now(f"{_is(lid)}. Usually: {hr.ANSWERS[by[hr.USUAL]]}."),))
    if a == "same":
        by.pop(m, None)
    else:
        by[m] = a
    if row == "temperature":
        yield from _range(lid, m, mine)


def _often(lid: str, mine: dict) -> Asking:
    ours = _suggested(lid)["often"]
    mine["often"] = yield yes_no(
        f"house.{lid}.often", "Refuse the same thing over and over?", mine.get("often"), about=(
            Now(f"{_is(lid)}."), "Four tries on one thing in half a minute, say a light flicked for fun, and the fourth is refused, with no "
            f"alert. Locking and closing are never refused for it. We suggest {'yes' if ours else 'no'} here."))


def _check(lid: str, mine: dict) -> Asking:
    mine["check"] = yield yes_no(
        f"house.{lid}.check", "Always check before unlocking or opening?", mine.get("check"), about=(
            Now(f"{_is(lid)}."), "It asks \u201cdo you want me to?\u201d each time, even when somebody asked plainly. It always asks when they "
            "didn't. We suggest no."))


def _moments_for(lid: str) -> tuple:
    now = hr.read()
    mine = now.lines.get(lid, {})
    out = now.you.get(device_picture.WHERE) or any(hr.OUT in by for by in (*mine.get("answers", {}).values(), mine.get("limits", {})))
    return hr.ODD, *(() if lid == household.MAC else (hr.LOCKED,)), *((hr.OUT,) if out else ())


def _opens(rows) -> bool:
    return bool({"unlock", "garage", "gate", "door"} & set(rows))


def _go_through(s: Session, lid: str, rows: list[str], new: bool) -> Asking:
    """One line, all of it. It's kept at the end, so stopping halfway leaves it as it was."""
    mine = _draft(lid)
    for row in rows:
        yield from _row(lid, row, mine)
    for m in _moments_for(lid):
        yield from _moment(lid, m, rows, mine)
    if new:
        yield from _often(lid, mine)
        if _opens(rows):
            yield from _check(lid, mine)
    _keep(s, lid, mine)


def _as_suggested(s: Session, lid: str, rows: list[str], new: bool) -> None:
    ours, mine = _suggested(lid), _draft(lid)
    for row in rows:                          # nothing is suggested for while they're out, so what they said for it stays, unless it's looser now
        was, by = mine["answers"].get(row, {}).get(hr.OUT), dict(ours["answers"][row])
        if was and not _still_looser(was, by[hr.USUAL]):
            by[hr.OUT] = was
        mine["answers"][row] = by
    if "temperature" in rows:
        was, far = mine.get("limits", {}).get(hr.OUT), dict(ours["limits"])
        if was and far[hr.USUAL][0] <= was[0] and was[1] <= far[hr.USUAL][1]:
            far[hr.OUT] = was
        mine["limits"] = far
    if new:
        mine |= {"often": ours["often"], "check": ours["check"]}
    _keep(s, lid, mine)


def away(s: Session) -> Asking:
    """Whether anything is different while they're out, for every line that's answered."""
    if not (yield from _whatever_is_new(s)):
        return False
    lines = [lid for lid in _lines() if hr.answered(lid) and hr.OUT in _moments_for(lid)]
    if not lines:
        s.say("First pick what says you're out: setup, your phone's own sensors." if _lines() else
              "The house can't be worked from anywhere yet. Open where it can be asked for first.")
    for lid in lines:
        mine = _draft(lid)
        was = copy.deepcopy(mine)
        yield from _moment(lid, hr.OUT, [r for r in hr.rows_here(_kinds()) if r in mine["answers"]], mine)
        if mine != was:
            _keep(s, lid, mine)
    return True


def away_now() -> str:
    n = sum(any(hr.OUT in by for by in d["answers"].values()) for d in hr.read().lines.values())
    return f"different in {n} place{'' if n == 1 else 's'}" if n else "the same as usual"


# ---- the hours, and the Mac's screen ----------------------------------------------------------------------------

def hours() -> str:
    start, end = hr.read().odd
    return f"{setup_extras.clock_words(start)} to {setup_extras.clock_words(end)}"


def _clock_pair(text: str) -> list[str] | None:
    parts = re.split(r"\s*(?:\bto\b|\buntil\b|\band\b|-|\u2013)\s*", " ".join(text.lower().split()))
    two = [setup_extras.a_time(p) for p in parts]
    return two if len(two) == 2 and all(two) and two[0] != two[1] else None


def odd(s: Session) -> Asking:
    got = yield Question("house.odd", "When do the odd hours start and end?", keep=hours(), no=_HOURS, about=(
        "They're the same for the Mac and every phone. We suggest 11 PM to 5 AM.",),
        fits=lambda typed: typed if _clock_pair(typed) else None)
    if _clock_pair(got) != list(hr.read().odd):
        hr.save(lambda house: {**house, "odd": _clock_pair(got)})
        s.kept += 1
    return True


SCREENS = {hr.LESS: "only that something happened", hr.ALL: "all of it", hr.NOTHING: "nothing"}


def screen(s: Session) -> Asking:
    got = yield Question(
        "house.screen", "What may this Mac's screen say of an alert about the house?", ONE_OF, keep=hr.read().screen, about=(
            "Everybody in the room sees it. Which thing it was, and who asked, always goes to your phone and your email if you have those. "
            "We suggest the first.",),
        picks=(Pick(hr.LESS, SCREENS[hr.LESS], "\u201cSomething in the house was used.\u201d", also=("less",)),
               Pick(hr.ALL, SCREENS[hr.ALL], "Which thing, and from where.", also=("all",)),
               Pick(hr.NOTHING, SCREENS[hr.NOTHING], "Unless it's the only way you have.", also=("none",))))
    if got != hr.read().screen:
        hr.save(lambda house: {**house, "screen": got})
        s.kept += 1
    return True


def screen_now() -> str:
    return SCREENS[hr.read().screen]


# ---- what was left out ---------------------------------------------------------------------------------------------

def _left_now() -> list[tuple[str, str, str]]:
    """(which, its name, why it's left out or what it was put back as)."""
    here, back = ha.everything(), hr.back()
    rows = [(eid, name, f"Left out: {why}.") for eid, (name, why) in here.left.items()]
    rows += [(eid, here.things[eid].name if eid in here.things else eid, f"You put it back, as {'an everyday thing' if as_ == pd.EVERYDAY else f'a {as_}'}.")
             for eid, as_ in back.items()]
    return sorted(rows, key=lambda r: (r[0] not in back, r[1].lower(), r[0]))


def left_now() -> str:
    n = len(ha.everything().left)
    return (f"{n} left out" if n else "none left out") + (f", {len(hr.back())} put back" if hr.back() else "")


def left_out(s: Session) -> Asking:
    while rows := _left_now():
        got = yield Question(
            "house.left", "Change any of these?", ONE_OF, keep="none", no=setup_extras.FROM_THE_LIST, about=(
                "These lights, fans and switches are left out for now, each for the reason beside it, so the assistant can't see or work "
                "them. You can put one back.",),
            picks=(Pick("none", "none of them", "Leaves them as they are.", also=("no", "none")),
                   *setup_extras.as_picks(rows, but=("none of them", "no", "none"))))
        if got == "none":
            return True
        name = next(n for eid, n, _ in rows if eid == got)
        as_ = yield Question("house.left.as", "What is it?", ONE_OF, keep=hr.back().get(got, "out"), about=(Now(f"{name}."), f"The risk: {_BACK_RISK}"), picks=(
            Pick("out", "leave it out", also=("out",)), Pick(pd.EVERYDAY, "an everyday thing", also=("everyday",)),
            Pick(pd.GARAGE, "it works a garage door", also=("garage",)), Pick(pd.GATE, "it works a gate", also=("gate",)),
            Pick(pd.DOOR, "it works another door or a window", also=("door", "window"))))
        if as_ != hr.back().get(got, "out"):
            hr.save(lambda house: {**house, "back": {**{k: v for k, v in house.get("back", {}).items() if k != got},
                                                     **({} if as_ == "out" else {got: as_})}})
            s.kept += 1
    s.say("Nothing was left out.")
    return True


# ---- all of it ---------------------------------------------------------------------------------------------------------

def _page(todo: dict[str, list[str]]) -> tuple:
    """Everything we'd answer, and what it risks."""
    lines, risks = [], []
    for lid, rows in todo.items():
        ours, mac = _suggested(lid), lid == household.MAC
        lines.append(Now(f"{_is(lid)}. " + hr.listed({row: ours["answers"][row] for row in rows}, ours["limits"] if "temperature" in rows else {}, show)
                         + (" The same thing over and over is refused." if ours["often"] else "")))
        risks += [f"{hr.ROWS[row].title}: {risk}" for row in rows if ours["answers"][row][hr.USUAL] in (hr.YES, hr.YES_TELL)
                  and (risk := hr.ROWS[row].risk if mac else hr.ROWS[row].risk_phone)]
    odd_too = any(hr.ODD in _suggested(lid)["answers"][row] for lid, rows in todo.items() for row in rows)
    return ("We don't set any rule for you. Here's what we'd answer, and you can change any of it later, here.", *lines,
            *((f"Odd hours are {hours()}.",) if odd_too else ()),
            *(("The risks we know of. " + " ".join(dict.fromkeys(risks)),) if risks else ()),
            *(_EARS if household.MAC in todo and CFG["mic_mode"] == "open" and _opens(todo[household.MAC]) else ()),
            FOUR_ARE)


def _mac_again(s: Session) -> Asking:
    """The Mac's answers stay the owner's own, but it's everybody's, so they're shown again when who that is has changed."""
    mine = _draft(household.MAC)
    got = yield Question(
        "house.mac.again", "Keep the Mac's answers?", ONE_OF, about=(
            "Somebody joined or left the household, and the Mac is for whoever is in the room.",
            Now(hr.listed(mine["answers"], mine.get("limits", {}), show))),
        picks=(Pick("keep", "keep them", also=("yes", "keep")), Pick("change", "go through them", also=("change", "no")), LATER))
    if got == "keep":
        _keep(s, household.MAC, mine)
    elif got == "change":
        yield from _go_through(s, household.MAC, [r for r in hr.rows_here(_kinds()) if r in mine["answers"]], True)
    return got != "later"


def _whatever_is_new(s: Session) -> Asking:
    """Every line with something nobody has answered. False if they leave it."""
    if hr.others_at_the_mac() and hr.answered(household.MAC) and not (yield from _mac_again(s)):
        return False
    kinds = _kinds()
    todo = {lid: rows for lid in _lines() if (rows := hr.missing(lid, kinds))}
    if not todo:
        return True
    got = yield Question("house.who", "Who may do what in your house? It's your call.", ONE_OF, about=_page(todo), picks=(
        Pick("ours", "use the suggestions", "All of it, as it's written here.", also=("suggestions",)),
        Pick("through", "go through them", "One kind of thing at a time.", also=("go through",)), LATER))
    if got == "later":
        return False
    for lid, rows in todo.items():
        if got == "ours":
            _as_suggested(s, lid, rows, not hr.answered(lid))
        else:
            yield from _go_through(s, lid, rows, not hr.answered(lid))
    if got == "through":
        yield from _hours_and_screen(s)
    return True


def _hours_and_screen(s: Session) -> Asking:
    said = [by for d in hr.read().lines.values() for by in d["answers"].values()]
    if any(hr.ODD in by for by in said) or any(hr.ODD in d.get("limits", {}) for d in hr.read().lines.values()):
        yield from odd(s)
    if any(a in (hr.YES_TELL, hr.NO_TELL) for by in said for a in by.values()):
        yield from screen(s)


def ask(s: Session) -> Asking:
    """Whatever nobody has answered yet, for every line. False if some of it is left."""
    if hr.read().damaged:
        s.say("The answers about the house were damaged, so all of it is closed until you answer again.")
    if not (yield from _whatever_is_new(s)):
        return False
    if _left_now() and not s.answers.get(SHOWN):
        yield from left_out(s)
        s.answers[SHOWN] = True
        return (yield from _whatever_is_new(s))       # a switch put back can be the first gate
    return True


def change(s: Session) -> Asking:
    """One line's answers, or one of them, opened later."""
    if not _lines():
        s.say("The house can't be worked from anywhere yet. Open where it can be asked for first.")
        return True
    if not (yield from _whatever_is_new(s)):
        return False
    while True:
        lines = _lines()
        picks = [Pick(lid, "the Mac" if lid == household.MAC else "your phone" if household.tier(lid) == household.OWNER else f"phone {n}",
                      Now(_is(lid)), (str(n),)) for n, lid in enumerate(lines, 1)]
        lid = yield Question("house.line", "Whose answers?", ONE_OF, keep="done", no=setup_extras.FROM_THE_LIST,
                             picks=(Pick("done", "done", "Leaves the rest as it is.", also=("none", "no")), *dict((p.word, p) for p in picks).values()))
        if lid == "done":
            return True
        yield from _change_one(s, lid)


def _change_one(s: Session, lid: str) -> Asking:
    while True:
        rows, mine = hr.rows_here(_kinds()), _draft(lid)
        some = [("often", "The same thing over and over", "refused" if mine.get("often") else "not refused")]
        some += [("check", "Always checking before unlocking or opening", "yes" if mine.get("check") else "no")] if _opens(rows) else []
        got = yield Question(
            "house.which", "Which one?", ONE_OF, keep="done", no=setup_extras.FROM_THE_LIST, about=(Now(f"{_is(lid)}."),), picks=(
                Pick("done", "done", also=("none", "no")), Pick("all", "all of them", also=("all",)),
                Pick("ours", "use the suggestions", Now(hr.listed({r: _suggested(lid)["answers"][r] for r in rows}, _suggested(lid)["limits"], show)),
                     also=("suggestions",)),
                *setup_extras.as_picks([*((r, hr.ROWS[r].title, hr.phrase(mine["answers"][r])) for r in rows if r in mine["answers"]), *some],
                                       but=("done", "none", "no", "all", "all of them", "use the suggestions", "suggestions"))))
        if got == "done":
            return
        if got == "all":
            yield from _go_through(s, lid, rows, True)
            yield from _hours_and_screen(s)
        elif got == "ours":
            _as_suggested(s, lid, rows, True)
        else:
            if got in ("often", "check"):
                yield from (_often if got == "often" else _check)(lid, mine)
            else:
                yield from _row(lid, got, mine)
                for m in _moments_for(lid):
                    yield from _one_moment(lid, m, got, mine)
            _keep(s, lid, mine)


def now() -> str:
    """For the list of what can be opened alone."""
    if hr.read().damaged:
        return "damaged, so closed"
    todo, n = home_basics.unanswered(), len(_lines())
    return "nobody can ask yet" if not n else "answered" if not todo else f"{len(todo)} of {n} not answered, so closed" if len(todo) < n else "not answered, so closed"
