# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setup's step for the globe (gev_globe.py), off until it's asked for here.

The globe is God's Eye View, somebody else's free program. Setup never brings
it: the owner puts it on the Mac, by docs/globe.md. This looks at what's there,
asks for the globe's own TomTom key (it can do without) and, in a household,
whether other people's phones may move it, then opens it and turns it to the
Grand Canyon. It's switched on once they've said they saw that.
"""
from __future__ import annotations

import threading
from pathlib import Path

from assistant import config, credentials, gev_globe, household, setup_record
from assistant.setup_engine import DONE, HIDDEN, ONE_OF, WATCH, Asking, Now, Pick, Question, Session, card, plain_words, yes_no
from assistant.setup_extras import A_KEY, saved

CARD = card(
    "\"Show me the Eiffel Tower on the globe\", with the planes, the ships or the clouds on it, on this Mac's screen. And \"any earthquakes "
    "today?\" or \"when does the space station come over?\"",
    "God's Eye View, a free program made by somebody else, and Node, which it runs on. You put both on this Mac yourself, in about ten "
    "minutes: docs/globe.md has the lines to paste.",
    "no, unless you'd like a live globe to look at.",
    "It's somebody else's program, and nobody here vouches for it. The places you ask about go to the map and data services it uses.")
KEY = "globe TomTom key"
TRY = [{"do": "fly", "lat": 36.06, "lon": -112.11, "range_m": 15000, "tilt": 60}]      # the Grand Canyon


def _a_folder(typed: str) -> str | None:
    at = Path(typed.strip().strip("'\"").replace("\\ ", " ")).expanduser()
    return str(at) if at.is_absolute() and at.is_dir() else None


def _where(now: dict) -> Asking:
    """The folder it's in, as it's kept, or None to leave it for later."""
    kept = now["folder"]
    while wrong := gev_globe.problem(gev_globe.at(kept)):
        got = yield Question("globe.there", "Look again?", ONE_OF, about=(Now(wrong),), keep="later", picks=(
            Pick("again", "look again", "It's there now.", also=("again", "yes")),
            Pick("folder", "it's in another folder", "Say which one.", also=("folder", "another folder")),
            Pick("later", "not now", "Setup keeps this for later.", also=("later", "no"))))
        if got == "later":
            return None
        if got == "folder":
            kept = yield Question("globe.folder", "Which folder is it in?", fits=_a_folder, about=(
                "Drag the folder from Finder into Terminal, or type where it is, from the / at the start.",),
                no="There's no folder there. It starts with / and is the one with package.json in it.")
    return kept


def _key(s: Session) -> Asking:
    """A new key that TomTom answered, or "" to go on with what there is."""
    there = saved(gev_globe.TOMTOM)
    about = ("With a TomTom key, the globe shows how the roads are really moving. Without one its cars are made up. It's a key of its own, "
             "not the one drive times use: make a second one at my.tomtom.com, under API & SDK Keys. It's free, with no payment card.",)
    while True:
        typed = yield Question("globe.key", "Paste it, or press Return:", HIDDEN, keep="", about=about, **A_KEY,
                               keep_says="keeps the one that's saved" if there else "goes on without one")
        if not typed:
            return ""
        s.say("Trying it...")
        wrong = gev_globe.key_problem(typed)
        if not wrong:
            return typed
        about = (f"{wrong} Try again, or press Return to go on without this one.",)


class _Trying:
    """The globe being opened and turned, off to the side, since the first time can take a minute."""

    def __init__(self):
        self.wrong, self.over, self.left = "", threading.Event(), threading.Event()
        threading.Thread(target=self._go, daemon=True, name="trying the globe").start()

    def _sleep(self, for_s: float) -> None:
        if self.left.wait(for_s):
            raise gev_globe.NotUp("It was left for later.")

    def leave(self) -> None:
        """Not now: nothing more is started or opened, and what it had started is ended."""
        self.left.set()
        self.over.wait(30)

    def _go(self) -> None:
        try:
            gev_globe.show(trying=True, sleep=self._sleep)
            got = gev_globe.ask(TRY)
            self.wrong = "" if got.get("ok") is True else "The globe opened, but it didn't move when it was asked to."
        except gev_globe.NotUp as e:
            self.wrong = str(e)
        except Exception as e:
            self.wrong = f"The globe couldn't be opened ({type(e).__name__})."
        finally:
            self.over.set()

    def look(self) -> tuple[tuple[str, ...], bool]:
        return (), self.over.is_set()


def _saw_it() -> Asking:
    """Whether they saw it move, tried as many times as they like."""
    while True:
        trying = _Trying()
        if (yield Question("globe.opening", "Opening the globe in your browser. The first time can take a minute or two.", WATCH,
                           picks=(Pick("later", "not now", "Setup keeps this for later.", also=("later",)),), look=trying.look)) != DONE:
            trying.leave()
            return False
        if not trying.wrong:
            if (yield yes_no("globe.saw", "Did a globe open in your browser, and go to the Grand Canyon?")):
                return True
        about = (Now(trying.wrong) if trying.wrong else "Then it isn't switched on yet. docs/globe.md says what can be in the way.",)
        if not (yield yes_no("globe.again", "Try it again?", True, about=about)):
            return False


def globe(s: Session, part: str) -> Asking:
    now = gev_globe.settings()
    if not (yield yes_no("globe", "Turn it on?", bool(now["on"]), title="The globe", card=CARD)):
        forget = saved(gev_globe.TOMTOM) and (yield yes_no("globe.forget", "Take the globe's TomTom key off this Mac too?", False))
        config.apply(globe={"on": False})     # one that's up sees that within seconds, and stops
        if forget:
            credentials.forget(gev_globe.TOMTOM)
            setup_record.gone("key", KEY)
        if now["on"]:
            s.say("It's off. God's Eye View is still in its folder: docs/globe.md says how to take it off this Mac.")
        return True
    where = yield from _where(now)
    if where is None:
        return bool(now["on"])
    key = yield from _key(s)
    others = [p for p in household.load().people.values() if p.tier != household.OWNER]
    may = bool(others) and (yield yes_no("globe.others", "May other people's own phones move it too?", bool(now["others"]), about=(
        "Anybody at this Mac can always ask for it. This is about everybody else's phones, children's included: they'd move what's on this "
        "Mac's screen, wherever they are, and can ask it about planes, ships and the weather. It shows public road cameras, license plate "
        "readers and military bases too.",)))
    if key:
        credentials.put(gev_globe.TOMTOM, key)
        setup_record.note("key", KEY, "your TomTom API key for the globe, in a file of its own")
    config.apply(globe={"folder": where, "others": may, "node": gev_globe.node()})
    if gev_globe.status():                    # started with what was set before
        gev_globe.stop()
    if not (yield from _saw_it()):
        if not gev_globe.on():
            gev_globe.stop()
            s.say("The globe stays off. ./setup.sh open globe tries it again.")
        return bool(now["on"])
    config.apply(globe={"on": True})
    s.say("The globe is on. Say \u201cshow me Paris on the globe\u201d. It starts when it's asked for, and stops when nobody has looked at it for an hour.")
    return True


def globe_now(_: dict) -> str:
    now = gev_globe.settings()
    return "off" if not now["on"] else "on, for everybody's phones too" if now["others"] else "on"
