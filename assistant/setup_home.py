# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setup's step for the house: Home Assistant connected, and one light.

  connect    an account made in Home Assistant just for the assistant, where
             Home Assistant is (heard on the network or typed, and confirmed),
             then the sign-in on Home Assistant's own page in the browser
  the light  which one, out of those that are plainly just a light
  a try      it's switched, read back, and put back the way it was
  the lines  where it may be asked for: this Mac, and each phone, one by one

It's asked only when they said there's a Home Assistant here, or when it's
opened by itself. A phone added later is asked about then (unasked).

Who may do what in the house is the owner's to say, so no rule about it is
built in here. Until this can ask them, one light is all there is to reach.
Questions about the rest go in LATER_QUESTIONS, after the lines.
"""
from __future__ import annotations

import contextlib
import subprocess

from assistant import config, home_assistant as ha, household, install_steps, setup_extras, what_they_have
from assistant.setup_engine import DONE, ONE_OF, WATCH, Asking, Now, Part, Pick, Question, Session, card, yes_no

STEP = "Home Assistant"
ON, NO, NONE_HERE = "on", "no", "none here"   # setup's own answer
ASKED = "house lines"                         # the lines they've been asked about
KEPT = "home administrator"                   # they said to keep an administrator's account
LATER = Pick("later", "not now", "Setup keeps this for later.", also=("later",))
CARD = card(
    "Turn one light on and off, or dim it, by asking. It's the first piece: the rest of the house comes later, and only with your "
    "answers about who may do what.",
    "Home Assistant, already running at home, and five minutes to make an account in it for the assistant.",
    "up to you",
    "Whoever can ask the assistant can work that light. The sign-in this Mac keeps could reach more than the light, so give "
    "that account no administrator rights. The assistant itself reaches nothing but the one light.")
MAKE_IT = (
    "The assistant gets an account of its own, so Home Assistant's own history shows what it did, and you can take it out any time.",
    "In Home Assistant, signed in as yourself: Settings, People, Add person. Give it the assistant's name, turn on \u201cAllow login\u201d, "
    "and make a user name and a long password. Leave \u201cAdministrator\u201d off. We suggest turning on \u201cLocal access only\u201d.",
    "Keep the password in your password manager. You type it once, on Home Assistant's own page, never here.")
LATER_QUESTIONS: tuple = ()                   # generators taking the session, asked after the lines


def _connected() -> bool:
    return ha.state() != ha.OFF


def unasked() -> list[str]:
    """The lines nobody has been asked about since the light was picked."""
    if not _connected() or not ha.setting()["light"]:
        return []
    from assistant import setup_engine
    asked = setup_engine.progress(())["answers"].get(ASKED)
    return [lid for lid in household.load().lines if not isinstance(asked, list) or lid not in asked]


def stands(answers: dict) -> bool:
    """Whether what was answered still counts: "there's none here" doesn't once
    they've said there is, and "on" doesn't once there's a new phone."""
    has = answers.get("has")
    if answers.get(STEP) == NONE_HERE:
        return not (isinstance(has, dict) and has.get("home assistant"))
    return answers.get(STEP) != ON or not unasked()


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


# ---- the light -----------------------------------------------------------------------------------------

def _pick(s: Session) -> Asking:
    """The one light, tried and read back. False if they leave it."""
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
                "Home Assistant has no light there that's plainly just a light. Groups are left out, and so is a light on the same "
                "device as a camera, a lock, a door, an alarm or a siren.",))):
            return False
    now = ha.setting()["light"]
    ordered = sorted(lights.items(), key=lambda x: (x[1].lower(), x[0]))
    got = yield Question(
        "home.light", "Which light?", ONE_OF, keep=now if now in lights else "later", no=setup_extras.FROM_THE_LIST, about=(
            "One light, to begin with. It's the only thing in the house the assistant can reach.",),
        picks=(LATER, *setup_extras.as_picks(((eid, name, eid) for eid, name in ordered), but=("not now", "later"))))
    if got == "later":
        return False
    config.apply(home_assistant={"light": got})
    s.kept += 1
    if (yield yes_no("home.try", "Try it now?", True, about=(
            "It's switched over for a few seconds, then put back the way it was.",))):
        s.say(_try(got))
    return True


def _try(light: str) -> str:
    try:
        was = ha.look(ha.AT_SETUP, light)
        got = ha.act(ha.AT_SETUP, "off" if was.on else "on", [light])
        back = ha.act(ha.AT_SETUP, "on" if was.on else "off", [light], was.level if was.on else None)
    except ha.Trouble as e:
        return f"That didn't work. {e} It stays picked, and you can try it again: setup, which light."
    if got.did != ha.DONE:
        return f"It was sent, but {got.name} didn't say it changed. If you saw it change, it only says so slowly."
    return f"It worked: {got.name} went {'on' if got.on else 'off'}, and said so itself." + (
        "" if back.did == ha.DONE else " It may not be back the way it was, so have a look.")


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
            ask, about = "Can it be worked from this Mac?", ("Anyone in the room can ask here, a visitor included.",)
        else:
            mine = here.person and here.person.tier == household.OWNER
            ask = "And from your phone?" if mine else "And from this phone?"
            about = ("At home or away. Whoever holds it unlocked can ask.",) if mine else (Now(f"It's {household.speaker(lid)}'s."),)
        on = on | {lid} if (yield yes_no(f"home.line.{lid}", ask, lid in on, about=about)) else on - {lid}
        household.set_house_lines(on)
        s.kept += 1
    s.answers[ASKED] = sorted({*(asked if isinstance(asked, list) else ()), *(only if only is not None else house.lines)})
    if not on:
        s.say("Then nobody can ask for it yet. Switch it on any time: setup, where the light can be asked for.")
    return True


# ---- changing it later ---------------------------------------------------------------------------------------

def _off(s: Session) -> Asking:
    if not (yield yes_no("home.off", "Disconnect Home Assistant?", False, about=(
            "The assistant can't reach the light any more. Its sign-in is handed back to Home Assistant to cancel, and deleted here.",))):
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
        return (yield from {"light": _pick, "lines": _lines, "address": _moved, "off": _off}[part](s))
    s.all_of_it()
    new = unasked()
    if s.answers.get(STEP) == ON and new and s.only != STEP:       # a phone added since
        return (yield from _lines(s, new))
    if not (yield yes_no("home", "Connect Home Assistant?", _connected(), card=CARD, title="Home Assistant, one light")):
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
    if not (yield from _pick(s)) or not (yield from _lines(s)):
        return False
    for ask in LATER_QUESTIONS:
        if not (yield from ask(s)):
            return False
    s.answers[STEP] = ON
    return True


def home_now(_: dict) -> str:
    now = ha.state()
    if now == ha.OFF:
        return "not connected"
    return "needs signing in again" if now == ha.NEEDS_SIGN_IN else "connected" if ha.setting()["light"] else "no light picked"


def _where_now() -> str:
    n = len(household.house_lines())
    return f"{n} place{'' if n == 1 else 's'}" if n else "nowhere"


PARTS = (Part("light", "which light", lambda: ha.picked()[1] or "none", _connected),
         Part("lines", "where the light can be asked for", _where_now, _connected),
         Part("address", "Home Assistant's address", lambda: ha.address() or "not known", _connected),
         Part("off", "disconnect Home Assistant", lambda: home_now({}), _connected))
