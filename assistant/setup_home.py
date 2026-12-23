# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setup's step for the house: Home Assistant connected, and who may do what.

  connect    an account made in Home Assistant just for the assistant, where
             Home Assistant is (heard on the network or typed, and confirmed),
             then the sign-in on Home Assistant's own page in the browser
  a try      one light, out of those that are plainly just a light: it's
             switched, read back, and put back the way it was
  the lines  where the house may be asked for: this Mac, and each phone, one by one
  the rest   who may do what there, which is the owner's to say (setup_house.py)

It's asked only when they said there's a Home Assistant here, or when it's
opened by itself. A phone added later is asked about then (unasked), and so is
anything new in the house that nobody has answered for.
"""
from __future__ import annotations

import contextlib
import subprocess

from assistant import config, home_assistant as ha, home_basics, household, install_steps, setup_extras, setup_house, what_they_have
from assistant.setup_engine import DONE, ONE_OF, WATCH, Asking, Now, Part, Pick, Question, Session, card, yes_no

STEP = "Home Assistant"
ON, NO, NONE_HERE = "on", "no", "none here"   # setup's own answer
ASKED = "house lines"                         # the lines they've been asked about
KEPT = "home administrator"                   # they said to keep an administrator's account
LATER = Pick("later", "not now", "Setup keeps this for later.", also=("later",))
CARD = card(
    "Lights, blinds, the thermostat, locks, garage doors, cameras' switches and the alarm, by asking. Who may do what, and when, is "
    "yours to say: nothing opens until you've answered.",
    "Home Assistant, already running at home, and five minutes to make an account in it for the assistant.",
    "up to you",
    "It can do what your answers allow, for whoever is asking there. The sign-in this Mac keeps could reach more of the house than "
    "that, so give that account no administrator rights. If you switch off both \u201cask before acting\u201d and \u201cfresh words\u201d, "
    "something it reads could work a light or the thermostat, never a lock, a door, a camera or the alarm.")
MAKE_IT = (
    "The assistant gets an account of its own, so Home Assistant's own history shows what it did, and you can take it out any time.",
    "In Home Assistant, signed in as yourself: Settings, People, Add person. Give it the assistant's name, turn on \u201cAllow login\u201d, "
    "and make a user name and a long password. Leave \u201cAdministrator\u201d off. We suggest turning on \u201cLocal access only\u201d.",
    "Keep the password in your password manager. You type it once, on Home Assistant's own page, never here.")


def _connected() -> bool:
    return ha.state() != ha.OFF


def unasked() -> list[str]:
    """The lines nobody has been asked about yet."""
    if not _connected():
        return []
    from assistant import setup_engine
    asked = setup_engine.progress(())["answers"].get(ASKED)
    return [lid for lid in household.load().lines if not isinstance(asked, list) or lid not in asked]


def stands(answers: dict) -> bool:
    """Whether what was answered still counts: "there's none here" doesn't once
    they've said there is, and "on" doesn't once there's a new phone, or a
    first gate, that nobody has answered for."""
    has = answers.get("has")
    if answers.get(STEP) == NONE_HERE:
        return not (isinstance(has, dict) and has.get("home assistant"))
    return answers.get(STEP) != ON or not (unasked() or home_basics.unanswered())


# ---- where it is ------------------------------------------------------------------------------------

def _where(s: Session) -> Asking:
    """(address, fingerprint) of one the owner has confirmed, or None."""
    heard, about = "", ("Home Assistant tells your own network where it is. Or type the address you open it with.",)
    while True:
        got = yield Question(
            "home.address", "What's the address?", about=(*about, *((Now(f"Heard on your network: {heard}. Press Return to use it."),)
                                                                   if heard else ())),
            keep=heard or "look", keep_says="uses that one" if heard else "listens for it for a few seconds",
            fits=lambda typed: typed.lower() if typed.lower() in ("look", "not now", "later") else ha.clean_address(typed),
            no="That isn't an address. It looks like homeassistant.local:8123. Or type look, or not now.")
        if got in ("not now", "later"):
            return None
        if got == "look":
            s.say("Listening for it...")
            heard = ha.clean_address(what_they_have.home_assistant_address()) or ""
            about = (("Check that it's yours: anything on your network can say it's Home Assistant.",) if heard else
                     ("None was heard. Type the address you open it with in your browser.",))
            continue
        fingerprint = ""
        try:
            fingerprint = ha.certificate(got)
        except ha.Trouble as e:
            about = (str(e) if not isinstance(e, ha.Away) else "Nothing answered there. Check the address, and try again.",)
            continue
        if fingerprint and not (yield yes_no("home.certificate", "Is it the same?", False, about=(
                "That address has a certificate Home Assistant or you made at home, so this Mac can't tell by itself whose it is. "
                "Compare it once, and only this one is taken from now on.",
                Now("Its SHA-256 fingerprint: " + " ".join(fingerprint[i:i + 4].upper() for i in range(0, 64, 4))),
                "To see it: open that address in your browser, click the lock or \u201cNot secure\u201d in the address bar, then the "
                "certificate."))):
            about = ("Then it isn't used.",)
            continue
        why = ha.not_it(got, fingerprint)
        if why:
            about = (why,)
            continue
        if got.startswith("http:") and not (yield yes_no("home.plain", "Go on with it?", True, about=(
                "That address is http, as it is in most homes: what's sent isn't scrambled. Somebody already on your home network "
                "could read the sign-in and use it. Your network's password is what keeps them out.",))):
            about = ("If you set Home Assistant up with https, give that address.",)
            continue
        return got, fingerprint


def _sign_in(s: Session) -> Asking:
    """Signed in, and by an account they're fine with. False if they leave it."""
    if (yield Question("home.account", "Is that done?", ONE_OF, about=MAKE_IT, keep="later",
                       picks=(Pick("done", "it's made", also=("yes", "done")), LATER))) == "later":
        return False
    where = yield from _where(s)
    if where is None:
        return False
    while True:
        with ha.SigningIn(*where) as page:
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                subprocess.run([install_steps.OPEN, page.url()], stdin=subprocess.DEVNULL, capture_output=True, timeout=15)
            if (yield Question("home.sign in", "Sign in on the page that just opened in your browser.", WATCH, picks=(LATER,),
                               look=lambda: ((), page.back()), about=(
                    "Use the assistant's account, not yours. If no page opened, choose not now, then open this step again.",))) != DONE:
                return False
            try:
                page.finish()
                s.kept += 1
                s.answers.pop(KEPT, None)
                fine = yield from _account(s)
            except ha.Trouble as e:
                s.say(str(e))
                fine = False
        if fine:
            return True
        if not (yield yes_no("home.again", "Sign in now?", True)):
            return False


def _account(s: Session) -> Asking:
    """Whether they're fine with the account that's signed in: it's no
    administrator's, or they said to keep it. If not, it's signed out."""
    if s.answers.get(KEPT) or not ha.is_admin():
        return True
    if (yield Question("home.admin", "Which will it be?", ONE_OF, keep="again", about=(
                "That account is an administrator's. Whoever got hold of the sign-in kept on this Mac could change anything in Home "
                "Assistant: its automations, its accounts, everything connected to it. The assistant works the same without that.",),
                picks=(Pick("again", "start over", "Signs out, so you can sign in with another account.", also=("again",)),
                       Pick("keep", "keep this one", "It's your call.")))) == "keep":
        s.answers[KEPT] = True
        s.say("Kept. You can change it any time: setup, Home Assistant.")
        return True
    ha.disconnect()
    return False


# ---- a light to try -----------------------------------------------------------------------------------------

def _pick(s: Session) -> Asking:
    """One light, tried and read back, if they like. False when what's in the house can't be read."""
    while True:
        try:
            lights = ha.plain_lights(ha.read_lists())
        except ha.Trouble as e:
            if not (yield yes_no("home.lists", "Try again?", False, about=(str(e),))):
                return False
            continue
        if lights:
            break
        if not (yield yes_no("home.no lights", "Look again?", False, about=(
                "Home Assistant has no light there that's plainly just a light, so there's nothing safe to try it on. Everything else still "
                "works.",))):
            return True
    now = ha.setting()["light"]
    ordered = sorted(lights.items(), key=lambda x: (x[1].lower(), x[0]))
    got = yield Question(
        "home.light", "Try it on which light?", ONE_OF, keep=now if now in lights else "later", no=setup_extras.FROM_THE_LIST, about=(
            "It's switched over for a few seconds, then put back the way it was.",),
        picks=(Pick("later", "not now", "Goes on without trying.", also=("later",)), *setup_extras.as_picks(((eid, name, eid) for eid, name in ordered), but=("not now", "later"))))
    if got == "later":
        return True
    config.apply(home_assistant={"light": got})
    s.kept += 1
    s.say(_try(got))
    return True


def _try(light: str) -> str:
    try:
        was = ha.look(ha.AT_SETUP, [light])[0]
        got = ha.act(ha.AT_SETUP, "off" if was.on else "on", [light])[0]
        level = {"level": was.level} if was.on and was.level else None
        back = ha.act(ha.AT_SETUP, "on" if was.on else "off", [light], level)[0]
    except ha.Trouble as e:
        return f"That didn't work. {e} You can try it again any time: setup, a light to try."
    if got.did in (ha.SILENT, ha.NOT_SENT):
        return f"{got.name} isn't answering Home Assistant, so nothing was sent. If it's unplugged, or off at the wall, try it again after."
    if got.did != ha.DONE:
        return f"It was sent, but {got.name} didn't say it changed. If you saw it change, it only says so slowly."
    return f"It worked: {got.name} went {'on' if got.on else 'off'}, and said so itself." + (
        "" if back.did in (ha.DONE, ha.ALREADY) else " It may not be back the way it was, so have a look.")


# ---- where it may be asked for ----------------------------------------------------------------------------

def _lines(s: Session, only: list[str] | None = None) -> Asking:
    """Each line, one by one: these, or all of them."""
    house = household.load()
    if house.problem:
        s.say("This waits for the household step.")
        return False
    on, asked = set(household.house_lines()), s.answers.get(ASKED)
    for lid, here in sorted(house.lines.items(), key=lambda x: (x[0] != household.MAC, x[0])):
        if only is not None and lid not in only:
            continue
        if lid == household.MAC:
            ask, about = "Can the house be worked from this Mac?", ("Anyone in the room can ask here, a visitor included.",)
        else:
            mine = here.person and here.person.tier == household.OWNER
            ask = "And from your phone?" if mine else "And from this phone?"
            about = ("At home or away. What may be done there is asked next.",) if mine else (Now(f"It's {household.speaker(lid)}'s."),)
        on = on | {lid} if (yield yes_no(f"home.line.{lid}", ask, lid in on, about=about)) else on - {lid}
        household.set_house_lines(on)
        s.kept += 1
    s.answers[ASKED] = sorted({*(asked if isinstance(asked, list) else ()), *(only if only is not None else house.lines)})
    if not on:
        s.say("Then nobody can ask for it yet. Switch it on any time: setup, where the house can be asked for.")
    return True


def _lines_and_who(s: Session) -> Asking:
    return (yield from _lines(s)) and (yield from setup_house.ask(s))


def _left_and_who(s: Session) -> Asking:
    return (yield from setup_house.left_out(s)) and (yield from setup_house.ask(s))


# ---- changing it later ---------------------------------------------------------------------------------------

def _off(s: Session) -> Asking:
    if not (yield yes_no("home.off", "Disconnect Home Assistant?", False, about=(
            "The assistant can't reach the house any more. Its sign-in is handed back to Home Assistant to cancel, and deleted here. "
            "Your answers about who may do what stay, for if you connect it again.",))):
        return True
    household.set_house_lines(())
    back = ha.disconnect()
    s.answers[STEP] = NO
    s.answers.pop(ASKED, None)
    s.answers.pop(KEPT, None)
    s.kept += 1
    s.say("Done. " + ("The sign-in is cancelled." if back else
                      "Home Assistant didn't answer, so the sign-in couldn't be cancelled there. It's deleted here. In Home Assistant, "
                      "remove the assistant's account, or set it a new password.") + " Its account there is yours to delete.")
    return True


def _moved(s: Session) -> Asking:
    where = yield from _where(s)
    if where is None:
        return True
    try:
        ha.move(*where)
        s.kept += 1
        s.say("It's found there.")
    except ha.Trouble as e:
        s.say(str(e))
    return True


# ---- the step ---------------------------------------------------------------------------------------------------

def home(s: Session, part: str) -> Asking:
    has = s.answers.get("has") if isinstance(s.answers.get("has"), dict) else {}
    if not _connected() and not has.get("home assistant") and s.only != STEP:
        s.answers[STEP] = NONE_HERE
        return True
    if household.load().problem:
        s.say("This waits for the household step.")
        return False
    if part and _connected():
        return (yield from {"who": setup_house.change, "lines": _lines_and_who, "odd": setup_house.odd, "screen": setup_house.screen,
                            "left": _left_and_who, "light": _pick, "address": _moved, "off": _off}[part](s))
    s.all_of_it()
    new = unasked()
    if s.answers.get(STEP) == ON and s.only != STEP and (new or home_basics.unanswered()):      # a phone added since, or a first gate
        if new and not (yield from _lines(s, new)):
            return False
        return (yield from setup_house.ask(s))
    if not (yield yes_no("home", "Connect Home Assistant?", _connected(), card=CARD, title="Home Assistant")):
        if _connected():
            return (yield from _off(s))
        s.answers[STEP] = NO
        return True
    fine = False
    if ha.state() == ha.READY:
        try:                                  # signed in once, and maybe left before they'd answered about the account
            fine = yield from _account(s)
        except ha.Trouble as e:
            s.say(str(e))
            return False
        if fine:
            s.say("It's connected already.")
    if not fine and not (yield from _sign_in(s)):
        return False
    if not (yield from _pick(s)) or not (yield from _lines(s)) or not (yield from setup_house.ask(s)):
        return False
    s.answers[STEP] = ON
    return True


def home_now(_: dict) -> str:
    now = ha.state()
    if now == ha.OFF:
        return "not connected"
    return "needs signing in again" if now == ha.NEEDS_SIGN_IN else (
        "connected, with something you haven't answered" if home_basics.unanswered() else "connected")


def _where_now() -> str:
    n = len(household.house_lines())
    return f"{n} place{'' if n == 1 else 's'}" if n else "nowhere"


PARTS = (Part("who", "who may do what in the house", setup_house.now, _connected),
         Part("lines", "where the house can be asked for", _where_now, _connected),
         Part("odd", "the odd hours", setup_house.hours, _connected),
         Part("screen", "what the Mac's screen says about the house", setup_house.screen_now, _connected),
         Part("left", "switches and lights left out", setup_house.left_now, _connected),
         Part("light", "a light to try", lambda: ha.picked()[1] or "none", _connected),
         Part("address", "Home Assistant's address", lambda: ha.address() or "not known", _connected),
         Part("off", "disconnect Home Assistant", lambda: home_now({}), _connected))
