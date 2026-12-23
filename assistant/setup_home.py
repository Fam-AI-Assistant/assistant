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
  alarms     whether they're told when a smoke, gas or water sensor, or the
             house's own alarm, goes off, and which ones not
  a speaker  the one in the house that may say family reminders and those
             alarms, with a try
  their      what says they're out, on a call, in a Focus or wearing
  phone      headphones: each one off until it's picked

The last three are shown once, and are there to open again after.

It's asked only when they said there's a Home Assistant here, or when it's
opened by itself. A phone added later is asked about then (unasked), and so is
anything new in the house that nobody has answered for.
"""
from __future__ import annotations

import contextlib
import re
import subprocess
import time

from assistant import (
    config, device_picture as picture, devices, ha_events, home_assistant as ha, home_basics, home_speaker, house_rules as hr, household,
    install_steps, setup_extras, setup_house, what_they_have)
from assistant.setup_engine import DONE, ONE_OF, WATCH, Asking, Now, Part, Pick, Question, Session, card, yes_no

STEP = "Home Assistant"
ON, NO, NONE_HERE = "on", "no", "none here"   # setup's own answer
ASKED = "house lines"                         # the lines they've been asked about
KEPT = "home administrator"                   # they said to keep an administrator's account
MORE = "house alarms and speaker"             # those have been shown once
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
    they've said there is, and "on" doesn't once there's a new phone, a first
    gate or a first smoke sensor, that nobody has answered for."""
    has = answers.get("has")
    if answers.get(STEP) == NONE_HERE:
        return not (isinstance(has, dict) and has.get("home assistant"))
    return answers.get(STEP) != ON or not (unasked() or home_basics.unanswered() or ha_events.unanswered())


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
            whose = f"It's {household.speaker(lid)}'s" + ("." if devices.on(lid) else ", for when they have one here. You can answer now.")
            about = ("At home or away. What may be done there is asked next.",) if mine else (Now(whose),)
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


# ---- alarms, the speaker, and their phone -------------------------------------------------------------------

def _things() -> dict:
    got = ha.saved_lists().get("things")
    return got if isinstance(got, dict) else {}


def alarms(s: Session) -> Asking:
    """Whether they're told when something in the house goes off."""
    there = sorted(ha_events.alarms_in(ha.saved_lists()).items(), key=lambda x: (x[1][0].lower(), x[0]))
    if not there:
        s.say("Home Assistant has no smoke, gas or water sensor and no alarm to tell you about. If you add one, setup asks.")
        return True
    now = hr.read().alarms
    yes = yield yes_no("house.alarms", "Tell you when one of these goes off?", now["on"] if now else None, about=(
        Now(f"Here: {', '.join(name for _, (name, _w) in there[:20])}" + (f" and {len(there) - 20} more." if len(there) > 20 else ".")),
        "You're told by every way you have, with a sound even in quiet hours, and so is every other adult here who has a phone or email "
        "set up. It's said on the speaker if you pick one next. You're also told when one of them stops answering.",
        "The risk: it's one more way to hear, never the only one. If this Mac, your network or Home Assistant is down, nothing is said, "
        "and nobody else is called. Keep your real smoke alarms, and your monitoring if you have it.",
        "We suggest yes."))
    left = set(now["left"]) & {eid for eid, _ in there} if now and now.get("left") else set()
    while yes:
        got = yield Question(
            "house.alarms.left", "Leave any of them out?", ONE_OF, keep="none", no=setup_extras.FROM_THE_LIST, about=(
                "Choose one to leave it out, or to put it back in. We suggest leaving none out, unless one goes off for no reason.",),
            picks=(Pick("none", "no, that's right", "Goes on.", also=("no", "none", "done")), *setup_extras.as_picks(
                ((eid, name, "Left out." if eid in left else "You're told.") for eid, (name, _w) in there), but=("no, that's right", "no", "none", "done"))))
        if got == "none":
            break
        left ^= {got}
    new = {"on": yes, "left": sorted(left)}
    if new != now:
        hr.save(lambda house: {**house, "alarms": new})
        s.kept += 1
    return True


def alarms_now() -> str:
    now = hr.read()
    if ha_events.unanswered():
        return "not answered, so you aren't told"
    n = len((now.alarms or {}).get("left", []))
    return "you're told" + (f", but for {n}" if n else "") if now.damaged or now.alarms and now.alarms["on"] else "you aren't told"


def speaker(s: Session) -> Asking:
    """The one speaker in the house that may be used, and a try of it."""
    speakers, voices, now = ha.speakers(ha.saved_lists()), ha.voices(ha.saved_lists()), hr.read().speaker
    if not speakers:
        s.say("Home Assistant has no speaker the assistant could use. Reminders show on this Mac all the same.")
        return True
    if not voices:
        s.say("Home Assistant has speakers, but no voice for them yet. Add one there: Settings, Devices and services, Add integration, a "
              "\u201ctext-to-speech\u201d one. Piper makes the voice at home. Then open this again.")
        return True
    ordered = sorted(speakers.items(), key=lambda x: (x[1][0].lower(), x[0]))
    got = yield Question(
        "house.speaker", "Use a speaker in the house?", ONE_OF, keep=now["which"] if now and now["which"] in speakers else "none",
        no=setup_extras.FROM_THE_LIST, about=(
            "It says two things and nothing else: a family reminder when it's due, not in quiet hours, and an alarm in the house, at any hour. "
            "It's one more way: both are on this Mac too.",
            "The risk: everybody in earshot hears it. A reminder that's only for one person is never said there. Some of Home Assistant's "
            "voices are made by a company, which then gets the words."),
        picks=(Pick("none", "none", "Nothing is said in the house.", also=("no", "none")),
               *setup_extras.as_picks(((eid, name, room or eid) for eid, (name, room) in ordered), but=("none", "no"))))
    if got == "none":
        if now:
            hr.save(lambda house: {**house, "speaker": None})
            s.kept += 1
        return True
    voice = next(iter(voices))
    if len(voices) > 1:
        voice = yield Question(
            "house.speaker.voice", "With which voice?", ONE_OF, keep=now["voice"] if now and now["voice"] in voices else None,
            no=setup_extras.FROM_THE_LIST, about=("They're the ones Home Assistant has. One it makes itself, like Piper, keeps the words at home.",),
            picks=setup_extras.as_picks((eid, name, eid) for eid, name in sorted(voices.items(), key=lambda x: (x[1].lower(), x[0]))))
    one = {"which": got, "voice": voice, "name": speakers[got][0], "heard": ""}
    if not now or {**now, "heard": ""} != one:
        hr.save(lambda house: {**house, "speaker": one})
        s.kept += 1
    elif now.get("heard") and not (yield yes_no("house.speaker.again", "Try it again?", False)):
        return True
    if not (yield yes_no("house.speaker.try", "Say something on it now?", True, about=("One sentence, out loud, in that room.",))):
        return True
    why = home_speaker.a_try()
    if why:
        s.say(f"{why} Open this again to try it another time.")
    elif (yield yes_no("house.speaker.heard", "Did you hear it?")):
        hr.save(lambda house: {**house, "speaker": {**one, "heard": time.strftime("%Y-%m-%d")}})
        s.kept += 1
    else:
        s.say("Home Assistant took it, so check that speaker's volume, and that the voice works from Home Assistant itself. Then open this again.")
    return True


def speaker_now() -> str:
    one = hr.read().speaker
    return "none" if not one else one["name"] + ("" if one.get("heard") else ", nobody has said it was heard")


_YOU = {
    picture.WHERE: ("What says whether you're out?", ("device_tracker", "person"), re.compile(""), (
        "It's for two things: your answers for while you're out, asked next, and not saying a reminder that's only yours to an empty room. "
        "Pick your own phone, or yourself.",)),
    picture.CALL: ("What says you're on a call?", ("binary_sensor", "sensor"), re.compile(r"call|phone.?state|camera.?in.?use|mic(rophone)?.?in.?use|audio.?input", re.I), (
        "Your phone then shows what the assistant sends without a sound. This Mac's camera or microphone being in use can say it too. An alarm "
        "in the house always makes a sound.",)),
    picture.FOCUS: ("What says you're in a Focus?", ("binary_sensor", "sensor"), re.compile(r"focus|do.?not.?disturb|\bdnd\b", re.I), (
        "Your phone then shows what the assistant sends without a sound, while one is on. It only hears that one is on, never which.",)),
    picture.EARS: ("What says where your phone's sound goes?", ("binary_sensor", "sensor"), re.compile(r"audio.?output|headphone|headset", re.I), (
        "With headphones on, a reminder that's only yours isn't said in the room.",))}


def _could_say(what: str) -> list[tuple[str, str, str]]:
    _ask, domains, words, _about = _YOU[what]
    return sorted(((eid, str(t.get("name") or eid), eid) for eid, t in _things().items()
                   if eid.partition(".")[0] in domains and hr._is_id(eid) and not t.get("disabled") and words.search(f"{t.get('name')} {eid}")),
                  key=lambda x: (x[1].lower(), x[0]))


def you(s: Session) -> Asking:
    """Which of Home Assistant's sensors say where they are and whether they're busy. Each one is off until it's picked."""
    if not _could_say(picture.WHERE):
        s.say("Home Assistant doesn't know where your phone is. Its own app on your phone tells it, if you allow that there. It works the same without.")
    first = True
    for what, (ask, _domains, _words, about) in _YOU.items():
        there, now = _could_say(what), hr.read().you.get(what)
        if not there and not now:
            continue
        kept = [now] if now and now not in {eid for eid, *_ in there} else []
        got = yield Question(
            f"house.you.{what}", ask, ONE_OF, keep=now or "none", no=setup_extras.FROM_THE_LIST, about=(
                *(("It's all your choice, and all of it is off until you pick something. What they say isn't written down, and the assistant "
                   "can't be asked about it. Coming or going never works anything by itself.",) if first else ()), *about,
                *(("If nothing says it, nothing changes.",) if what != picture.WHERE else ())),
            picks=(Pick("none", "nothing", "Leaves it off.", also=("no", "none")),
                   *setup_extras.as_picks([*((eid, eid, "It isn't in Home Assistant now.") for eid in kept), *there], but=("nothing", "no", "none"))))
        first = False
        if got != (now or "none"):
            hr.save(lambda house, what=what, got=got: {**house, "you": {
                **{k: v for k, v in house.get("you", {}).items() if k != what}, **({} if got == "none" else {what: got})}})
            s.kept += 1
            if what == picture.WHERE and got == "none" and setup_house.away_now() != "the same as usual":
                s.say("With nothing to say it, you count as out all the time, so what you answered for that counts now. You can change it next.")
    return True


def you_now() -> str:
    n = len(hr.read().you)
    return f"{n} picked" if n else "none used"


def _you_and_out(s: Session) -> Asking:
    return (yield from you(s)) and (not _asks_out() or (yield from setup_house.away(s)))


def _asks_out() -> bool:
    return any(hr.OUT in setup_house._moments_for(lid) for lid in household.house_lines())


def _more(s: Session) -> Asking:
    """The rest, shown once."""
    if not s.answers.get(MORE):
        if not (yield from alarms(s)) or not (yield from speaker(s)) or not (yield from _you_and_out(s)):
            return False
        s.answers[MORE] = True
    elif ha_events.unanswered():
        yield from alarms(s)
    return True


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
    s.answers.pop(MORE, None)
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
                            "left": _left_and_who, "light": _pick, "address": _moved, "off": _off,
                            "alarms": alarms, "speaker": speaker, "you": _you_and_out, "away": setup_house.away}[part](s))
    s.all_of_it()
    new = unasked()
    if s.answers.get(STEP) == ON and s.only != STEP and (new or home_basics.unanswered() or ha_events.unanswered()):      # a phone added since, a first gate or a first smoke sensor
        if new and not (yield from _lines(s, new)):
            return False
        return (yield from setup_house.ask(s)) and (yield from _more(s))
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
    if not (yield from _pick(s)) or not (yield from _lines(s)) or not (yield from setup_house.ask(s)) or not (yield from _more(s)):
        return False
    s.answers[STEP] = ON
    return True


def home_now(_: dict) -> str:
    now = ha.state()
    if now == ha.OFF:
        return "not connected"
    return "needs signing in again" if now == ha.NEEDS_SIGN_IN else (
        "connected, with something you haven't answered" if home_basics.unanswered() or ha_events.unanswered() else "connected")


def _where_now() -> str:
    n = len(household.house_lines())
    return f"{n} place{'' if n == 1 else 's'}" if n else "nowhere"


PARTS = (Part("who", "who may do what in the house", setup_house.now, _connected),
         Part("lines", "where the house can be asked for", _where_now, _connected),
         Part("odd", "the odd hours", setup_house.hours, _connected),
         Part("screen", "what the Mac's screen says about the house", setup_house.screen_now, _connected),
         Part("left", "switches and lights left out", setup_house.left_now, _connected),
         Part("alarms", "smoke, gas and water alarms", alarms_now, _connected),
         Part("speaker", "a speaker in the house", speaker_now, _connected),
         Part("you", "your phone's own sensors", you_now, _connected),
         Part("away", "what's different while you're out", setup_house.away_now, _connected),
         Part("light", "a light to try", lambda: ha.picked()[1] or "none", _connected),
         Part("address", "Home Assistant's address", lambda: ha.address() or "not known", _connected),
         Part("off", "disconnect Home Assistant", lambda: home_now({}), _connected))
