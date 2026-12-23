# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setup's step for iPhones, the owner's own first, and the only thing that switches the phone's door on.

It goes through what a phone needs, in this order, and says what each thing
means before the owner agrees to it:

  this Mac      whether it's on all the time: the phone works only while it is
  Apple         a free or a paid developer account, and what each one means
  Tailscale     on this Mac and on the phone, signed in as the owner
  the name      this Mac's Tailscale name, which becomes public
  HTTPS         switched on, on Tailscale's own page
  alert email   if it isn't on yet: no phone is added until an alert could
                reach the owner away from the Mac
  the menu      what the phone may ask for, item by item (household.PHONE_ITEMS)
  hands-free    if that's on the menu, what a locked phone may do (handsfree.py)
  the app       made here and put on the phone (tools/build_app.py)
  Apple's push  with a paid account only, and never in the way of the rest: a
                key the owner makes with Apple, so that alerts come up on the
                phone while the app is closed (apns.py)
  the phone     the door opens, the phone scans a code, both screens show the
                same four digits, and the owner says yes (phone_pair.py)

Once the owner's own is in, "add a phone" asks whose. For somebody else's it
asks what they may have first (setup_people.py), and says what to do at
Tailscale and on their phone: a login of their own, and this Mac shared with
it. The owner says yes beside whose it is and the login it came with.

The door is switched on last, so nothing stands open while the rest is worked
out. If the owner stops before a phone is in, and it was off before, it's
switched off again. Taking the last phone off switches it off too, and so does
this program being ended partway: the door's own keeper won't hold it open for
nobody (phone_door.nobody_left).

Nothing is asked until the app can be made here and put on a phone (app_here):
with no app there's nothing to pair. Setup asks this step again once there is.

The assistant can read what setup is asking, so the code, the four digits, the
phone's name and this Mac's name are put where it never sees them
(setup_engine.Now, and Question.picture). None of them is logged, but for the
phone's name in what making the app said, in the assistant's own folder.
"""
from __future__ import annotations

import contextlib
import hashlib
import os
import re
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from assistant import (
    alerts, apns, app_versions, config, devices, handsfree, heartbeat, household, json_state, packets, phone_door, phone_pair,
    private_logs, setup_extras, setup_home, setup_people, tailnet, tailscale_watch, wake_word, what_they_have)
from assistant.setup_engine import DONE, ONE_OF, WATCH, Asking, Now, Part, Pick, Question, Session, card, yes_no

ADMIN = tailscale_watch.ADMIN
DOWNLOADS = Path.home() / "Downloads"
HEARD_S = 5                                   # for the phone to hear that it's in, before the code is gone
ON, NO, NO_APP = "on", "no", "no app"         # setup's own answer
NAME = "phone name"                           # and which name they agreed to, as a mark
LATER = Pick("later", "not now", "Setup keeps this for later.", also=("later",))
CHECK = Pick("check", "check again", also=("check", "yes"))
CARD = card(
    "Talk or type to the assistant from your own iPhone, at home or away, and hear it answer.",
    "This Mac on and awake. Tailscale, a free app, on the Mac and the phone (free for personal use, up to six people). Xcode, "
    "Apple's free app for making apps, which is a big download, and a cable. An alert email. About half an hour, besides the download.",
    "up to you",
    "Whoever holds your phone unlocked can ask for whatever its menu has on, your mail included. A lost phone can be taken off "
    "here at once.")
# What each item on the phone's menu is, in words: (its name, what it means).
MENU = {
    "mail": ("mail", "Reads your Gmail, and sends mail after asking you on the phone."),
    "calendar": ("calendar", "Reads your Google Calendar, and changes it after asking."),
    "notes": ("notes", "Reads and writes your notes folder, nothing outside it."),
    "jobs": ("background jobs", "Longer work it does on its own and reports back on."),
    "documents": ("documents", "Makes documents and shows them on the phone."),
    "briefing": ("briefing", "The morning briefing."),
    "web_search": ("web search", "Looks things up, pictures too."),
    "browser": ("browser", "Opens sites you name in the app's own browser. It presses nothing without your yes."),
    "usage": ("plan usage", "How much of your Claude plan is used."),
    "other_services": ("other services", "Everything else you ever connected to your Claude account. We'd leave it off: that can be "
                       "a bank, and whoever holds your phone could ask about it."),
    "paid": ("spending", "Searches past the free ones. It asks each time. We'd leave it off until you want it."),
    "hands_free": ("hands-free", "Say \u201cHey\u201d and its name, and talk without touching the phone. You switch it on in the app "
                   "each time you want it. What it may do while the phone is locked is asked after this."),
}
_LOCKED = {
    handsfree.NO_MORE: ("nothing", "It asks you to unlock it for everything."),
    handsfree.QUESTIONS: ("plain questions", "Facts, spelling, sums, a joke. Nothing of yours, and nothing it would have to do."),
    handsfree.EVERYTHING: ("everything", "Whatever is on the phone's menu, for whoever says its name."),
}
_MINUTES = {0: "not at all", 5: "5 minutes", 10: "10 minutes", 30: "30 minutes", 60: "an hour"}


def app_here() -> bool:
    """Whether this folder has the phone's app, and what makes it and puts it on a phone."""
    return all((config.REPO / f).is_file() for f in ("ios/project.yml", "tools/build_app.py"))


def stands(answers: dict) -> bool:
    """Whether the answer still counts: "there's no app" doesn't once there is one."""
    return answers.get("phone") != NO_APP or not app_here()


def _said(why) -> str:
    """A reason as a sentence of its own, with what to do about it when that's known."""
    why = str(why).strip()
    return " ".join(x for x in (why[:1].upper() + why[1:].rstrip(".") + ".", tailscale_watch.how(why)) if x)


def _trouble(https: bool = True) -> str:
    try:
        tailnet.me(https)
        return ""
    except tailnet.Trouble as e:
        return _said(e)


def _until(key: str, look) -> Asking:
    """What `look()` says is wrong, asked about until it says nothing. False if they leave it."""
    while why := look():
        if (yield Question(key, "Check again?", ONE_OF, about=(why,), keep="later", picks=(CHECK, LATER))) == "later":
            return False
    return True


def _on() -> bool:
    return config.load()["phone"]["on"]


def _switch(s: Session, on: bool) -> None:
    phone_door.switch(on)
    s.kept += 1


# ---- what has to be there first --------------------------------------------------------------------

def _this_mac(s: Session) -> Asking:
    always = yield yes_no("phone.always on", "Is this Mac on all the time?", s.answers.get("always on") != "no", about=(
        "Your phone talks to this Mac and nothing else, so it works only while the Mac is on, awake and on the internet.",))
    s.answers["always on"] = "yes" if always else "no"
    if not always:
        s.say("Then the phone can't reach it while it's off or closed. It works again by itself once the Mac is back.")
    yield from setup_extras.stay_awake("phone.sleep", what_they_have.mac())


def _apple(s: Session) -> Asking:
    had = s.answers.get("apple account")
    s.answers["apple account"] = yield Question(
        "phone.apple", "Which Apple account will you use for the app?", ONE_OF, keep=had if had in ("free", "paid") else "free",
        about=("The app is made on this Mac and put on your own phone from here, not from the App Store. Apple lets you do that "
               "with your own Apple account, free, or with a paid developer account.",
               "With either one, reminders ring on the phone by themselves. Anything unexpected comes up there while the app is closed "
               "only with the paid one. With the free one, an alert email is how that reaches you."),
        picks=(Pick("free", says="Costs nothing. Apple has the app stop after seven days, so it's put on the phone again from this "
                                 "Mac every week. The assistant reminds you."),
               Pick("paid", says="Apple's developer program, about $99 a year. The app lasts much longer at a time: "
                                 "you're told the date. Alerts and finished jobs come up on the phone while the app is closed.")))


def _tailscale(s: Session) -> Asking:
    about = [
        "Tailscale is a free app that joins your own devices over the internet, privately. It's how your phone finds this Mac "
        "from anywhere, with nothing opened on your home network. It's another company's service, under your own account.",
        "On the phone: get Tailscale from the App Store, sign in with the same account as on this Mac, and say yes to the VPN. An "
        "iPhone runs one VPN at a time, so it can't be on together with another one.",
        "That account is part of the lock. Turn on two-step sign-in for whatever you sign in to Tailscale with."]
    if what_they_have.other_accounts():
        about.append("This Mac has other accounts. While the assistant is stopped, somebody signed in to one of them could take its "
                     "place and see what your phone sends. If you don't trust everyone with an account here, don't switch this on.")
    if (yield Question("phone.tailscale", "Is Tailscale on both?", ONE_OF, about=tuple(about), keep="later",
                       picks=(Pick("yes", "yes", "This Mac is looked at next.", also=("check",)), LATER))) == "later":
        return False
    return (yield from _until("phone.tailscale on", lambda: _trouble(https=False)))


def _tells_on_them(name: str) -> bool:
    """Whether the part of the name they chose has somebody's name in it."""
    mine = re.split(r"[^a-z0-9]+", name.partition(".")[0].lower())
    theirs = {w for p in household.load().people.values() for said in (p.name, *p.called)
              for w in re.findall(r"[a-z0-9]{3,}", said.lower())}
    return any(w in part for w in theirs for part in mine)


def _name(s: Session) -> Asking:
    """This Mac's name, before a certificate makes it public. Asked again when it's another one than they agreed to."""
    while True:
        try:
            name = tailnet.me(https=False).name
        except tailnet.Trouble:
            if not (yield from _until("phone.tailscale on", lambda: _trouble(https=False))):
                return False
            continue
        mark = hashlib.sha256(name.encode()).hexdigest()[:20]      # the answers go in backups; the name doesn't
        if s.answers.get(NAME) == mark:
            return True
        told = Now(f"Its name is {name} now." + (" That has a name from your household in it, so change it first."
                                               if _tells_on_them(name) else ""))
        got = yield Question(
            "phone.name", "Is that name all right for anybody to see?", ONE_OF, keep="later", about=(
                "Your phone finds this Mac by the name it has on Tailscale. The next step puts that name in public records that "
                "anyone can search, for good. So it should be something plain, like home-mac, and never your family's name.",
                told,
                f"To change it: go to {ADMIN}/machines, open the menu beside this Mac, choose Edit machine name, and type the new "
                "one. The part after the first dot belongs to your Tailscale network, and stays."),
            picks=(Pick("fine", "it's all right", also=("yes", "fine")), Pick("look", "look again", "You've changed it.", also=("look",)),
                   LATER))
        if got == "fine":
            s.answers[NAME] = mark
        if got != "look":
            return got == "fine"


def _https(s: Session) -> Asking:
    return (yield from _until("phone.https", _trouble))


def _email(s: Session) -> Asking:
    if not alerts.email_problem():
        return True
    s.say("A phone is added only once an alert could reach you away from this Mac, whichever Apple account you use: if somebody "
          "ever added one that wasn't you, you'd hear. So the alert email comes first.")
    if (yield from setup_extras.email(s, "")):
        s.also_done("alert email")
    why = alerts.email_problem()
    if why:
        s.say(f"No phone can be added yet: {why}.")
    return not why


def _running() -> str:
    from assistant import main as program     # it brings in the rest
    if heartbeat.program_running():
        return ""
    return "The assistant isn't running, and the phone has to reach it. " + (
        "It's set to start with the Mac, so give it a minute." if "main" in program.agents_set() else
        "Start it: in Terminal, in its folder, type ./run.sh")


# ---- the menu ----------------------------------------------------------------------------------------

def _menu_now() -> list[str]:
    here = household.load().lines.get(household.phone_line_id(household.owner().id))
    return [w for w, ours in household.PHONE_ITEMS.items() if (w in here.on if here else ours)]


def _menu(s: Session, alone: bool = False) -> Asking:
    before = _menu_now()
    on = list(before)
    about = ("What the assistant may do when you ask from your phone. It starts as we'd have it. Reminders, the weather and the "
             "self-check are always there. The shell, this Mac's files and these settings never are.",)
    while True:
        items = wake_word.items()
        off = [w for w in items if w not in on]
        got = yield Question(
            "phone.menu", "Anything to change?", ONE_OF, keep="leave", about=(*about, Now(
                f"On: {', '.join(MENU[w][0] for w in items if w in on) or 'nothing'}. Off: {', '.join(MENU[w][0] for w in off) or 'nothing'}.")),
            picks=(Pick("leave", "leave it like this", also=("no",)), *(Pick(w, *MENU[w]) for w in items)))
        if got == "leave":
            break
        on, about = [w for w in household.PHONE_ITEMS if (w in on) != (w == got)], ("Pick another to switch it, or leave it.",)
    if alone and on == before:
        return True
    if handsfree.ITEM in on and handsfree.ITEM not in before and not (yield from _hands_free(s)):
        return False
    household.phone_line(household.owner().id, on)
    s.kept += 1
    more = [MENU[w][0] for w in on if w not in before]
    if more and _phones():                    # as at the Mac (mac_use.py): whoever did it, the owner hears
        text = (f"At the Mac, {' and '.join(more)} {'was' if len(more) == 1 else 'were'} switched on for your phone. If that wasn't "
                "you, switch it off again in setup, under the phone.")
        alerts.owner("Your phone's menu changed", text, security=True, tag="phone-menu", packet=packets.make(
            text, origin="code", sender="setup", source="setup's phone step"))
    return True


def _hands_free(s: Session) -> Asking:
    """What a locked phone may do. All of it is the owner's to say, whatever we'd pick."""
    was = handsfree.settings()
    ours = config.DEFAULTS["hands_free"]
    name = household.assistant_name()
    minutes = {**_MINUTES, was["minutes"]: _MINUTES.get(was["minutes"], f"{was['minutes']} minutes")}
    talking = int((yield Question(
        "phone.talking", "How long does a conversation stay open?", ONE_OF, keep=str(was["minutes"]), title="A conversation", card=card(
            f"You switch hands-free on with the phone unlocked. From then on \u201cHey {name}\u201d can do everything on the phone's menu, "
            "locked or not, until it's been quiet this long. Each answer starts the time again, and so does using it unlocked.",
            "Nothing.", _MINUTES[ours["minutes"]],
            "In that time anyone near your locked phone can ask for what you could, your mail included."),
        picks=tuple(Pick(str(n), words) for n, words in sorted(minutes.items())))))
    locked = yield Question(
        "phone.locked", "And a locked phone after that?", ONE_OF, keep=was["locked"], title="A locked phone", card=card(
            f"What \u201cHey {name}\u201d may do on a locked phone when no conversation is open. What it can't do waits two minutes for you "
            "to unlock the phone and send it.",
            "Nothing.", _LOCKED[ours["locked"]][0],
            "With everything, whoever picks up your phone can use all that's on its menu without unlocking it: read your mail, and say "
            "yes to sending some."),
        picks=tuple(Pick(k, *v) for k, v in _LOCKED.items()))
    ears = (yield yes_no("phone.ears", "Do headphones in your ears count as unlocked?", was["ears"], title="Headphones", card=card(
        "While your phone knows its headphones are being worn, it's taken to be you, and a locked phone does everything on its menu.",
        "AirPods, or others that can tell they're in an ear, with that switched on in the iPhone's settings.", "no",
        "It can't tell whose ears they are in, and covering the sensors can fool them.")))
    aloud = (yield yes_no("phone.aloud", "May it answer out loud while the phone is locked?", was["aloud"], title="Out loud", card=card(
        "With no headphones in, it says its answers from the phone's own speaker. Without this, they're there once you unlock it.",
        "Nothing.", "yes", "Anyone near the phone hears the answer.")))
    now = {"minutes": talking, "locked": locked, "ears": ears, "aloud": aloud}
    if any(was[k] != v for k, v in now.items()):
        config.change(hands_free=now)
        s.kept += 1
        order = list(_LOCKED)
        if _phones() and (talking > was["minutes"] or order.index(locked) > order.index(was["locked"]) or ears > was["ears"]
                          or aloud > was["aloud"]):
            text = ("At the Mac, your phone was allowed to do more while it's locked. If that wasn't you, change it back in setup, under "
                    "the phone.")
            alerts.owner("Your locked phone may do more", text, security=True, tag="phone-locked", packet=packets.make(
                text, origin="code", sender="setup", source="setup's phone step"))
    return True


def _locked_words() -> str:
    now = handsfree.settings()
    return f"{_LOCKED[now['locked']][0]} while locked"


# ---- the app -----------------------------------------------------------------------------------------

def _made() -> dict:
    """What was put on a phone last, as tools/build_app.py wrote it down. Empty for nothing yet."""
    got = json_state.read(private_logs.HOME / "app.json", {})
    return got if isinstance(got, dict) and got.get("made") else {}


class Making:
    """tools/build_app.py at work. Its last line is what it's doing, and at the end what came of it."""

    def __init__(self, account: str):
        self.log = private_logs.owner_only(private_logs.HOME / "app") / "making.log"
        with open(os.open(self.log, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as out:
            self.at_work = subprocess.Popen(   # a group of its own, so Xcode's tools stop with it
                [sys.executable, str(config.REPO / "tools/build_app.py"), *(("--account", account) if account else ())],
                cwd=config.REPO, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, start_new_session=True)

    def said(self) -> str:
        lines = [x for x in self.log.read_text(errors="replace").splitlines() if x.strip()]
        return lines[-1].strip() if lines else "Starting..."

    def look(self) -> tuple[tuple[str, ...], bool]:
        return (Now(self.said()),), self.at_work.poll() is not None

    @property
    def worked(self) -> bool:
        return self.at_work.poll() == 0

    def stop(self) -> None:
        for how in (signal.SIGTERM, signal.SIGKILL):
            if self.at_work.poll() is not None:
                return
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(self.at_work.pid, how)
            with contextlib.suppress(subprocess.TimeoutExpired):
                self.at_work.wait(5)


def _app(s: Session, again: bool = False, yours: bool = True) -> Asking:
    """The app, on the phone. False if they leave it for later; opened alone, that leaves it as it is."""
    there = _made() and not again and yours
    about = ("Plug the iPhone in to this Mac with its cable, and unlock it. Xcode has to be here, opened once, and signed in to your Apple "
             "account: in Xcode, Settings, then Accounts. The first time takes several minutes.",
             "It has the name you gave the assistant. macOS may ask for your login password so that Xcode can sign it.")
    while True:
        got = yield Question(
            "phone.app", "Put the app on your phone?" if yours else "Put the app on their phone?", ONE_OF, about=about, keep="there" if there else "later", picks=(
                Pick("put", "put it on", "It's made on this Mac first.", also=("yes", "put")),
                *((Pick("later", "not now", also=("later",)),) if again else (Pick("there", "it's on there already", also=("there",)), LATER))))
        if got != "put":
            return again or got == "there"
        making = Making(s.answers.get("apple account") or "")
        try:
            ended = (yield Question("phone.making", "Making the app, and putting it on the phone.", WATCH, look=making.look,
                                    picks=(Pick("stop", "stop"),))) == DONE
        finally:                              # the window being closed on it included
            making.stop()
        if ended and making.worked:
            break
        about = (Now(making.said()),) if ended else ("It was stopped. What was on the phone before is still there.",)
    s.kept += 1
    made = _made()
    s.say("The app is on the phone. Open it there. If iOS says the developer isn't trusted: Settings, General, VPN & Device Management, "
          "your Apple account, Trust.")
    if made.get("ends"):
        s.say(f"It runs until {_day(made['ends'])}." + (" You're reminded the day before, and it's put on again from here." if made.get("free")
                                                       else ""))
    return True


def _paid() -> bool:
    return bool(_made()) and not _made().get("free")


def _push(s: Session, again: bool = False) -> Asking:
    """The key Apple's push needs. Nothing waits for it: until there's one, alerts are emailed."""
    if not _paid() or not again and apns.ready():
        return True
    about = ("With your paid account, alerts, finished jobs and reminders can come up on your phone while the app is closed. This Mac "
             "hands them straight to Apple, which can read them, so they're kept short. It needs a key that you make with Apple, once. "
             "Without one, alerts are emailed.",
             f"In a browser, go to {apns.WHERE} and sign in. Press the plus, give the key a name, tick Apple Push Notifications service, "
             "and under Configure choose Sandbox & Production, and Team Scoped. Then Continue, Register, and Download.",
             "Apple lets you download it only once, and the assistant's backups leave it out. So keep a copy somewhere safe, like your "
             "password manager. Leave the file in Downloads with the name it has.")
    while True:
        got = yield Question("phone.push", "Is the key in Downloads?", ONE_OF, about=about, keep="later", picks=(
            Pick("look", "it's there", "It's saved on this Mac and tried with Apple.", also=("yes", "look", "check")),
            *((Pick("off", "take the key off this Mac", "Alerts are emailed again.", also=("off",)),) if apns.chosen() else ()), LATER))
        if got == "later":
            return True
        if got == "off":
            apns.forget()
            s.kept += 1
            s.say(f"The key is gone from this Mac. To take it back at Apple too: {apns.WHERE}")
            return True
        file = apns.newest(DOWNLOADS)
        if file is None:
            about = ("There's no key in Downloads. Its name starts with AuthKey_ and ends with .p8. If macOS asked whether this may look "
                     "in Downloads, it needs a yes.",)
            continue
        try:
            why = apns.take_file(file)
        except apns.NoKey as e:
            about = (str(e),)
            continue
        s.kept += 1
        if not why:
            s.say("Apple knows the key. Once the app is open on your phone, a first push comes up on it. The file is still in Downloads: "
                  "put it somewhere safe, or delete it.")
            return True
        about = (f"That one doesn't work yet: {why}.",)


def _push_now() -> str:
    return (apns.problem() or "on") if apns.chosen() else "off"


def _day(at: float) -> str:
    return f"{datetime.fromtimestamp(at):%A, %B %-d}"


def _app_now() -> str:
    made = _made()
    if not made:
        return "not yet"
    ends = devices.number(made.get("ends"))
    if ends and ends <= time.time():
        return f"ran out on {_day(ends)}"
    return "from an older version" if app_versions.behind(str(made.get("version") or "")) else f"until {_day(ends)}" if ends else "it's on there"


# ---- the phones --------------------------------------------------------------------------------------

def _phones() -> list[devices.Phone]:
    """The ones that are in. Empty for a list that's damaged: _list_is_fine asks about that."""
    try:
        return devices.every()
    except devices.Damaged:
        return []


def _list_is_fine(s: Session) -> Asking:
    try:
        devices.every()
        return True
    except devices.Damaged:
        if not (yield yes_no("phone.start over", "Start the list over?", False, about=(
                "The list of phones is damaged, so no phone gets in. Starting it over takes every phone off, and each one has to be "
                "added again.",))):
            return False
    phone_pair.start_over()
    s.kept += 1
    s.say("Done. The list is empty now.")
    return True


def _opening(who: str = "") -> tuple[tuple[str, ...], bool]:
    why = phone_pair.why_not(who) if who else phone_pair.why_not()
    return (_said(why),) if why else (), not why


def _one_phone(s: Session, who: str = "") -> Asking:
    """One code, for one phone: "in", "no", or "later"."""
    with (phone_pair.Window(who) if who else phone_pair.Window()) as window:
        def scanned() -> tuple[tuple[str, ...], bool]:
            try:
                return (), window.phone() is not None
            except phone_pair.CantPair:       # it closed itself; window.phone() says why once more, below
                return (), True
        if (yield Question("phone.scan", f"Scan this with the assistant's app on {'their' if who else 'your'} phone.", WATCH, picks=(LATER,), look=scanned,
                           picture=tuple(window.picture()), about=(
                               "It's good for ten minutes and for one phone. Don't send a picture of it to anybody.",))) != DONE:
            return "later"
        name, four = window.phone()
        whose = (Now(f"It would be {window.whose()}. It's signed in to Tailscale as {window.login()}: that has to be them."),) if who else ()
        same = yield yes_no("phone.same", f"Does {'their' if who else 'your'} phone show the same four digits?", about=(
            Now(f"{name} is asking to be added."), *whose, Now(f"Its screen should say {four}."),
            f"If it shows others, or it isn't {'their' if who else 'your'} phone that's asking, say no."))
        s.say(window.answer(same, four))
        if same:
            with contextlib.suppress(KeyboardInterrupt):      # it's in already
                time.sleep(HEARD_S)
        return "in" if same else "no"


def _pair(s: Session, who: str = "") -> Asking:
    """The door, and one phone more. False if none was added."""
    try:
        with phone_pair.adding():
            return (yield from _with_the_door(s, who))
    except phone_pair.CantPair as e:
        s.say(_said(e))
        return False


def _with_the_door(s: Session, who: str = "") -> Asking:
    was, before, added = _on(), {p.id for p in _phones()}, False
    try:
        phone_door.switch(True)
        if (yield Question("phone.door", f"Opening the way in for {'their' if who else 'your'} phone. This can take a minute.", WATCH, picks=(LATER,),
                           look=lambda: _opening(who))) != DONE:
            return False
        while not added:
            try:
                got = yield from _one_phone(s, who)
            except phone_pair.CantPair as e:
                s.say(_said(e))
                got = "no"
            if got == "later":
                return False
            added = got == "in"
            if not added and not (yield yes_no("phone.new code", "Try again with a new code?", True)):
                return False
        if setup_home.unasked():
            s.undo(setup_home.STEP)           # whether the house can be asked for from it, and what, is asked right after
        s.say(f"{'Their' if who else 'Your'} phone is in. If {'they' if who else 'you'} ever lose it or sell it, take it off here first. "
              + (phone_pair.THEN_THEIRS + " docs/household.md has a page to hand them." if who else phone_pair.THEN))
        return True
    finally:                                  # however it ends, the window being closed included
        now = {p.id for p in _phones()}       # from the list: one can be in though this was stopped as it was added
        if not now or not was and now <= before:
            phone_door.switch(False)
        s.kept += now != before or _on() != was


def _whose(s: Session) -> Asking:
    """Whose the next one is: "" for the owner's own. Theirs is always the first."""
    them = setup_people._others()
    if not them or not devices.of(household.owner().id):
        return ""
    got = yield Question("phone.whose", "Whose phone is it?", ONE_OF, keep="yours", no=setup_extras.FROM_THE_LIST, picks=(
        Pick("yours", "yours", also=("mine", "my phone")), *(Pick(p.id, f"{phone_pair.KINDS[p.tier].partition(' ')[2]} {n}", Now(f"{p.name}'s."),
                                                                  setup_people.called(n, p, them)) for n, p in enumerate(them, 1))))
    return "" if got == "yours" else got


def _for_them(s: Session, who: str) -> Asking:
    """What they may have, what they do on their own phone, and then it."""
    if not (yield from setup_people.theirs(s, who, phone=True)):
        s.say("So no phone is added for them.")
        return False
    short = phone_pair.first(household.load().people[who])
    steps = setup_people.sharing(short, int(phone_door.state().get("port") or 443))
    if not (yield yes_no("phone.theirs ready", "Is all of that done?", about=tuple(Now(x) for x in steps))):
        s.say("Then their phone waits. What you answered is kept: open add a phone again when it's done.")
        return False
    return (yield from _app(s, yours=False)) and (yield from _pair(s, who))


def _add(s: Session) -> Asking:
    """What a phone needs right now, and then the phone."""
    if household.load().problem:
        s.say("This waits for the household step.")
        return False
    who = yield from _whose(s)
    if not (yield from _until("phone.tailscale on", _trouble)) or not (yield from _email(s)) \
            or not (yield from _until("phone.running", _running)) or not (yield from _list_is_fine(s)) \
            or not who and not (yield from _app(s)):
        return False
    if who:
        return (yield from _for_them(s, who))
    yield from _push(s)
    return (yield from _pair(s))


def _take_off(s: Session) -> Asking:
    if not (yield from _list_is_fine(s)):
        return False
    phones = devices.every()
    if not phones:
        s.say("No phone has been added.")
        return True
    got = yield Question(
        "phone.off", "Which one comes off?", ONE_OF, keep="none", no=setup_extras.FROM_THE_LIST,
        picks=(Pick("none", "none of them", also=("no", "none")),
               *setup_extras.as_picks(((p.id, p.name, phone_pair.about(p)) for p in phones), but=("none of them", "no", "none"))))
    if got == "none":
        return True
    gone = next(p for p in phones if p.id == got)
    if not (yield yes_no("phone.off sure", "Take it off?", False, about=(
            Now(f"{gone.name} can't reach the assistant any more after this, from its next try on."),))):
        return True
    was = _on()
    phone_pair.take_off(got)
    s.kept += 1
    s.say("It's off. " + phone_pair.then(gone))
    if was and not _on():
        s.say("That was the last one, so the phone's way in is switched off too. Adding a phone switches it on again.")
    return True


# ---- the step ------------------------------------------------------------------------------------------

def phone(s: Session, part: str) -> Asking:
    if not app_here():
        s.say("The iPhone app can't be put on a phone in this version yet, so there's nothing to set up. Setup asks about it once it is.")
        s.answers["phone"] = NO_APP
        return True
    if household.load().problem or household.owner() is None:
        s.say("This waits for the household step.")
        return False
    if part == "menu":
        return (yield from _menu(s, alone=True))
    if part == "off":
        return (yield from _take_off(s))
    if part == "hands-free":
        return (yield from _hands_free(s))
    if part == "app":
        return (yield from _app(s, again=True))
    if part == "push":
        return (yield from _push(s, again=True))
    if part == "add" and s.answers.get("phone") == ON:
        return (yield from _add(s))
    s.all_of_it()
    if not (yield yes_no("phone", "Use it from your iPhone?", _on(), card=CARD, title="Your iPhone")):
        if _on():
            _switch(s, False)
            s.say("It's off, and no phone gets in. The ones you added stay on the list, for if you switch it on again.")
        s.answers["phone"] = NO
        return True
    yield from _this_mac(s)
    yield from _apple(s)
    for ask in (_tailscale, _name, _https, _email, _menu, _list_is_fine):
        if not (yield from ask(s)):
            return False
    there = _phones()
    if there and not (yield yes_no("phone.another", "Add another phone?", False, about=(
            Now("Added already: " + ", ".join(p.name for p in there) + "."),))):
        _switch(s, True)
    elif not (yield from _add(s)):
        return False
    s.answers["phone"] = ON
    return True


def phone_now(_: dict) -> str:
    if not app_here():
        return "not in this version yet"
    n = len(_phones())
    return "off" if not _on() else f"on, {n} phone{'' if n == 1 else 's'}" if n else "on, no phone yet"


def _menu_words() -> str:
    if household.load().problem or household.owner() is None:
        return "not set yet"
    items = wake_word.items()
    return f"{len([w for w in _menu_now() if w in items])} of {len(items)} on"


def _listens() -> bool:
    return handsfree.ITEM in wake_word.items() and not household.load().problem and household.owner() is not None \
        and handsfree.ITEM in _menu_now()


def _how_many() -> str:
    n = len(_phones())
    return f"{n or 'none'} added"


PARTS = (Part("add", "add a phone", lambda: "on" if _on() else "off", lambda: app_here()),
         Part("app", "put the app on a phone", _app_now, lambda: app_here()),
         Part("push", "alerts while the app is closed", _push_now, lambda: app_here() and _paid()),
         Part("menu", "what the phone may do", _menu_words, lambda: app_here()),
         Part("hands-free", "what a locked phone may do", _locked_words, lambda: app_here() and _listens()),
         Part("off", "take a phone off", _how_many, lambda: app_here()))
