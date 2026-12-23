# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setup in the orb's own window: the same questions setup.py asks, answered by clicking.

The orb starts this when somebody clicks "Set it up" on the card beside it, or
the setup line in its menu, and stays its only listener. They talk over the two
pipes the orb made when it started it, a line of JSON at a time: this says what
to draw, all of it each time (`show`), and the orb says what was clicked or
typed. Each screen has a number, and an answer to any other one is dropped, so
a second click never answers the next question.

Who may answer. Setup opens what's private to the owner, so this goes on only if

  - it wasn't started from Claude Code (its marks in the surroundings);
  - what started it is the orb itself, started by macOS and not by another
    program, and the orb is still as it was signed on this Mac;
  - the first line it's told is the key the orb made for this one start. The
    orb leaves only the key's fingerprint, in its own folder, and it works
    once, within half a minute.

No conversation and no job can do any of that: the hooks refuse setup's
modules, that folder and driving the orb's windows (hooks.py). The honest
limit: a program already on the owner's own account that macOS lets control
other programs could click this window, as it could type into Terminal. The
owner is told of anything opened further, whoever did it (mac_use.py).

Two things here are live. A question that's watched (setup_engine.WATCH, the
talk key being tried) is drawn again whenever what it shows changes. And a
sample can be playing, or a "Say it" listening, while its question waits:
neither answers it. What was said only fills the answer in, for a click.

The assistant can read what the window is asking, to explain it
(signals.set_setup, screen_text.setup). It never gets an answer that was given,
how something is set now, which key is being asked for, the code a phone scans,
the digits it shows, what the phone is called, or a way to answer.

What's begun is finished. Naming the orb, or setting it to start with the Mac,
ends the orb this window belongs to; the step still runs to its end, and the
new orb says how it went on a card.
"""
from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import os
import queue
import select
import subprocess
import sys
import threading
import time

from assistant import canvas, household, install_steps, json_state, orb_build, permissions, private_logs, setup, \
    setup_engine, setup_home, setup_phone, setup_steps, signals, voice_samples
from assistant.config import REPO
from assistant.setup_steps import STEPS

KEY = private_logs.HOME / "orb" / "window" / "setup.key"
KEY_GOOD_S = 30
FIRST_LINE_S = 10
MOST = 4000                                   # letters in one answer; every question takes far fewer
PAGE = 3                                      # what the orb's page can draw (orb/main.js); an older orb doesn't say
LOOK_S = 0.25                                 # how often something live is looked at
SKIP, BACK = "Skip for now", "Back"
PHONE, CHECK = "phone", "last check"          # the steps after the start
CANT_DRAW = ("This orb is from before the assistant's last update and can't draw the code to scan. Quit it from its menu, open it "
             "again, and come back here. Or in Terminal, in the assistant's folder, type: ./setup.sh open add a phone")
ELSEWHERE = "Setup's window is opened from the orb: Control and a click on it, then Set it up. To type it, ./setup.sh"


class Closed(Exception):
    """The window was closed, or the orb is gone."""


# ---- who's asking ----------------------------------------------------------------------------

def _process(pid: int) -> tuple[int, str]:
    """(who started it, which program it is), or (0, "")."""
    try:
        got = subprocess.run(["/bin/ps", "-o", "ppid=", "-o", "comm=", "-p", str(pid)], capture_output=True, text=True,
                             timeout=5, stdin=subprocess.DEVNULL).stdout.split(None, 1)
        return int(got[0]), got[1].strip()
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return 0, ""


def not_the_orb() -> str:
    """Why what started this isn't the orb, or ""."""
    if any(os.environ.get(k) for k in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")):
        return "it was started from Claude Code"
    by, program = _process(os.getppid())
    if os.path.realpath(program or "/") != os.path.realpath(orb_build.ORB_APP / "Contents/MacOS/Assistant"):
        return "the orb didn't start it"
    if by != 1:                               # macOS itself, which starts whatever is opened or set to start
        return "macOS didn't start the orb"
    try:
        wrong = orb_build.problems(orb_build.ORB_APP)
    except orb_build.NotBuilt as e:
        wrong = [str(e)]
    return "; ".join(wrong)


def right_key(said) -> bool:
    """Whether this is the key the orb just made. It works once. Any other is
    left where it is: the window may have been closed and opened again, and then
    it's for the one that was started after this."""
    left = json_state.read(KEY, {})
    if not isinstance(left, dict) or not isinstance(said, str) or not isinstance(left.get("sha256"), str):
        return False
    if not hmac.compare_digest(hashlib.sha256(said.encode()).hexdigest().encode(), left["sha256"].encode()):
        return False
    KEY.unlink(missing_ok=True)
    at = left.get("at")
    return isinstance(at, (int, float)) and abs(time.time() - at) <= KEY_GOOD_S


# ---- what the assistant may know of it ----------------------------------------------------------

def _for_the_assistant(view: str, step: str, q: setup_engine.Question | None) -> dict:
    """What's being asked, in setup's own words, without how things are now
    (setup_engine.Now) and with links, paths and anything like a password taken
    out. Anyone in the room can ask the assistant."""
    out = {"view": view, "step": step, "drawn": False}
    if q is None:
        return out
    if q.kind == setup_engine.HIDDEN:
        what = ("One of the optional keys, for web search, for checking web pages or for checking pictures."
                if q.key.startswith("keys.") else "A password or key for the optional thing this step is about.")
        return {**out, "ask": what + " It's typed where nobody sees it. Skipping it is fine."}

    def clean(text: str) -> str:
        return canvas.clean(text, 1200)
    return {**out, "ask": clean(q.ask), "about": [clean(t) for t in q.about if not isinstance(t, setup_engine.Now)], "title": clean(q.title),
            "card": [[label, clean(text)] for label, text in q.card if not isinstance(text, setup_engine.Now)],
            "picks": [{"word": p.words()[0], "says": clean(p.says)} for p in q.picks
                      if not isinstance(p.says, setup_engine.Now)]}


def _for_a_card(lines: list[str]) -> str:
    """As much of the end as fits on one. What's left to do comes last."""
    said = ""
    for line in reversed(lines):
        if len(line) + len(said) + 1 > install_steps.TEXT_MAX:
            break
        said = f"{line}\n{said}" if said else line
    return said or "".join(lines[-1:])


# ---- the window ------------------------------------------------------------------------------------

class Window:
    """`take()` gives the next line from the orb ("" once it's gone), and
    `give(line)` sends one, raising OSError when nobody is there."""

    def __init__(self, take, give, page: int = PAGE):
        self._take, self._give, self._page = take, give, page
        self.n = 0
        self.gone = False
        self._may: set[str] = set()
        self._said: list[str] = []            # since the last answer
        self._step = ""
        self._coming: queue.SimpleQueue | None = None        # a line that's being waited for on a thread

    # ---- saying and hearing

    def show(self, view: str, may: tuple[str, ...] = (), q: setup_engine.Question | None = None, **more) -> None:
        self.n += 1
        self._may = {*may}
        names = [s.name for s in STEPS]
        shown = q.shown() if q else None
        if shown and self._page < (PAGE if shown["picture"] else 2):        # an orb from before those doesn't draw them
            shown["about"] += [*more["lines"], *([CANT_DRAW] if shown["picture"] else [])]
        now = {"n": self.n, "view": view, "step": self._step, "of": len(names),
               "at": names.index(self._step) + 1 if self._step else 0, "said": list(self._said),
               "question": shown, "may": list(may), **more}
        self._record = _for_the_assistant(view, self._step, q)
        if not self.gone:
            signals.set_setup(self._record)
        try:
            self._give(json.dumps(now) + "\n")
        except (OSError, ValueError):         # what's begun is finished all the same
            self._lost()

    def _lost(self) -> None:
        if not self.gone:
            self.gone = True
            signals.set_setup(None)

    def _line(self, live: bool) -> str | None:
        """The next line. Something live can't wait for one, so then it's None if there's none in a moment."""
        if self._coming is None:
            if not live:
                return self._take()
            self._coming = coming = queue.SimpleQueue()

            def take() -> None:
                try:
                    coming.put(self._take())
                except (OSError, ValueError):
                    coming.put("")
            threading.Thread(target=take, daemon=True, name="the-next-line").start()
        try:
            line = self._coming.get(timeout=LOOK_S if live else None)
        except queue.Empty:
            return None
        self._coming = None
        return line

    def hear(self, until=None) -> dict:
        """What was clicked on the screen that's up; or {"do": ""} once `until()`
        says that what it shows isn't so any more."""
        while True:
            line = "" if self.gone else self._line(until is not None)
            if line is None:
                if until():
                    return {"do": ""}
                continue
            if not line:
                self._lost()
                raise Closed
            try:
                got = json.loads(line)
            except ValueError:
                continue
            if not isinstance(got, dict) or got.get("n") != self.n:
                continue
            if got.get("do") == "drawn":
                signals.set_setup({**self._record, "drawn": True})
            elif isinstance(got.get("do"), str) and got["do"] in self._may:
                return got

    def say(self, text: str) -> None:
        """Something to read along the way, shown while it works."""
        if text.strip():
            self._said.append(text)
            self.show("working")

    def _began(self, step: str) -> None:
        self._step = step

    # ---- one time through

    def _ask(self, s: setup_engine.Session) -> None:
        q, wrong, heard, again = s.question, "", "", False
        later = BACK if s.step.name == s.only else SKIP if s.step.waits else ""
        lines, over = q.look() if q.look else ((), False)
        playing, which = None, ""
        may = ("answer", *(("later",) if later else ()), *(("say",) if q.say_it else ()), *(("play", "stop") if q.play else ()))

        def moved() -> bool:
            return playing is not None and playing.over or q.look is not None and q.look() != (lines, over)
        try:
            while True:
                if over:
                    self._said = []
                    return s.watched()
                self.show("asking", may, q, wrong=wrong, later=later, lines=list(lines), heard=heard, again=again,
                          playing=which if playing else "")
                again = True
                got = self.hear(moved if playing or q.look else None)
                do, wrong, heard = got["do"], "", ""
                if playing and (do or playing.over):      # whatever was clicked, that's enough of it
                    playing.stop()
                    wrong, playing = playing.trouble, None
                if do == "play":
                    pick = next((p for p in q.picks if p.plays and p.words()[0] == got.get("words")), None)
                    if pick:
                        wrong, which = "", pick.words()[0]
                        playing = voice_samples.Playing(q.play, pick.value)
                elif do == "say":
                    heard, wrong = self._listen(q)
                elif do in ("", "stop"):
                    lines, over = q.look() if q.look else ((), False)
                else:
                    before, self._said = self._said, []
                    if do == "later":
                        return s.leave() if later == BACK else s.later()
                    try:
                        return s.answer(str(got.get("words") or "")[:MOST])
                    except setup_engine.DoesntFit as e:
                        self._said, wrong = before, str(e)
        finally:
            if playing:
                playing.stop()

    def _listen(self, q: setup_engine.Question) -> tuple[str, str]:
        """One answer said out loud: what it fills in, or what went wrong. The
        question is still open after it."""
        who = permissions.who()
        says = {"starting": "Getting ready to listen...", "ready": "Say it now.", "working": "Working out what you said..."}
        with permissions.Trying(permissions.WORDS) as trying:
            while True:
                now = trying.now()
                state = now["state"]
                if state == "heard":
                    words = str(now.get("words") or "")
                    if not words:
                        return "", "Nothing was heard. Say it again, or type or click it."
                    try:
                        return q.heard(words), ""
                    except setup_engine.DoesntFit as e:
                        return "", str(e)
                if state == "trouble":
                    return "", f"{now.get('why') or 'That did not work.'} You can type or click it."
                if state == "asking" and now.get("mic") != permissions.NOT_ASKED:
                    return "", (f"The microphone is off for {who}. Turn it on in {setup_steps.SETTINGS['mic']}, or type or "
                                "click your answer.")
                self.show("listening", ("stop",), words=says.get(state) or
                          f"macOS is asking whether {who} may use the microphone. Click Allow.")
                if self.hear(lambda: trying.now() != now)["do"] == "stop":
                    return "", ""

    def _through(self, only: str, part: str) -> setup_engine.Session:
        closed = False
        with setup_engine.Session(STEPS, self.say, self._began, only=only, part=part) as s:
            before = setup_steps.at_start()
            s.start()
            try:
                while s.question:
                    self._ask(s)
            except Closed:                    # what was finished before that still has to take hold
                closed, self._said = True, []
        # Renaming the orb asks for the Mac's password, so not of somebody who has just closed this: a card beside
        # the orb offers it.
        held = setup_steps.take_hold(self.say, [x for x in s.finished if not closed or x != "name"], before)
        if closed:
            if not held:
                self._left_behind("That hasn't taken hold yet", self._said)
            if "start" in s.finished and CHECK not in s.done:         # which ended the orb this window belonged to
                on = s.answers.get("start") == "on"
                has = s.answers.get("has")
                left = [words for words, asks in (
                    ("your phone", PHONE not in s.done and setup_phone.app_here()),       # with no app yet it asks nothing
                    ("Home Assistant", setup_home.STEP not in s.done and isinstance(has, dict) and has.get("home assistant"))) if asks]
                count = ("One thing is left: ", "Two things are left: ", "Three things are left: ")[len(left)]
                self._left_behind(f"{household.assistant_name()} is set up", [
                    ("It's running, and it starts when you log in. " if on else "") + count + "".join(f"{x}, " for x in left)
                    + ("and " if left else "") + "a last check of what works" + (
                        ", and whether it all comes back after a restart." if on else ".")], after="check")
            raise Closed
        return s

    def _over(self, s: setup_engine.Session, only: str) -> tuple[str, list[str]]:
        """What to say at the end: a title, and what to read."""
        left = [f"Left for later: {', '.join(s.left)}. The setup line in the orb's menu asks again."] if s.left else []
        if s.partly:
            left.append(f"What you had already saved in {', '.join(s.partly)} stays saved.")
        if only:
            return ("Done" if s.finished else "Left for later" if s.left else "Stopped partway"), [*self._said, *left]
        name = household.assistant_name()
        title = f"{name} isn't all set up yet" if s.left else f"{name} is set up"
        how = sorted(setup.describe()[1:], key=lambda line: line.startswith("Needs doing"))      # those after the rest
        return title, [*self._said, *how, *left, setup.what_next("in a Terminal window, in the assistant's folder") + "."]

    def _all_of(self, only: str = "", part: str = "") -> None:
        """Setup from where it stopped, or that one thing, and how it went."""
        while True:
            self._said, self._step = [], ""
            self.show("working")
            try:
                s = self._through(only, part)
            except Closed:
                raise
            except Exception as e:            # there's no Terminal here for anything else to be read in
                why = setup_steps.went_wrong(e)
                self.show("trouble", ("again", "list"), words="\n".join([*self._said, why]))
                self._left_behind("Setup stopped", trouble=why)
                if self.hear()["do"] == "again":
                    continue
                return
            title, words = self._over(s, only)
            if only and not (s.finished or s.left or s.partly):
                return                        # Back, with nothing changed
            self._said, self._step = [], ""
            words = [line.strip() for line in words if line.strip()]
            self.show("over", ("list",), title=title, words="\n".join(words))
            if s.finished:
                self._left_behind(title, words)
            self.hear()
            return

    def _left_behind(self, title: str, words: list[str] = (), trouble: str = "", after: str = "") -> None:
        """If nobody is there to read how it went, it goes on a card beside the
        orb: the orb was ended by what was just done, or the window was closed."""
        if not self.gone:
            return
        if not install_steps.installing():    # its card has more to say
            card = install_steps.Shown("setup", title, ())
            card.stopped(trouble) if trouble else card.done(_for_a_card(words), next=after)
        install_steps.open_orb()
        raise Closed

    # ---- what can be changed

    def _list(self) -> None:
        record = setup_engine.progress(STEPS)
        left = [s.name for s in STEPS if s.name not in record["done"]]
        items = {i.name: i for i in setup_steps.items()}
        self._said, self._step = [], ""
        shown = [{"name": i.name, "part": bool(i.part), "now": setup_steps.set_to(i, record)} for i in items.values()]
        self.show("list", ("open", *(("go",) if left else ())), items=shown,
                  go=f"Go on with setup ({len(left)} left)" if left else "")
        got = self.hear()
        item = items.get(str(got.get("words")))
        if got["do"] == "go":
            self._all_of()
        elif item:
            self._all_of(item.step, item.part)

    def run(self, want: str) -> None:
        """`want`: "go" for setup itself, "list" for what can be changed."""
        install_steps.forget("setup")         # a card about an earlier time, now that they're back
        try:
            while True:
                try:
                    record = setup_engine.progress(STEPS)
                    started = bool(setup_steps.acknowledged(record["answers"]))
                    if not started or want == "go" and len(record["done"]) < len(STEPS):
                        self._all_of()
                    else:
                        self._list()
                except Closed:
                    raise
                except Exception as e:
                    self.show("trouble", ("again",), words=setup_steps.went_wrong(e))
                    self.hear()
                    continue
                want = "list"
        except Closed:
            pass
        finally:
            self._lost()


# ---- starting ---------------------------------------------------------------------------------------

def _first_line(wait_s: float = FIRST_LINE_S) -> dict:
    ready, _, _ = select.select([sys.stdin], [], [], wait_s)
    try:
        got = json.loads(sys.stdin.readline()) if ready else {}
    except ValueError:
        got = {}
    return got if isinstance(got, dict) else {}


def main(argv: list[str]) -> int:
    why = "it takes no words" if argv else not_the_orb()
    if why:
        print(f"{ELSEWHERE} ({why}).", file=sys.stderr)
        return 1
    said = _first_line()
    if not right_key(said.get("key")):
        print(ELSEWHERE + ".", file=sys.stderr)
        return 1
    with contextlib.suppress(OSError):        # the orb doesn't know the owner's own folders; start.sh wrote this down
        os.environ["PATH"] += ":" + (REPO / ".tools" / "claude").read_text(encoding="utf-8").strip()
    out, sys.stdout = sys.stdout, sys.stderr  # a stray print from a step isn't something to draw

    def give(line: str) -> None:
        out.write(line)
        out.flush()
    Window(sys.stdin.readline, give, said["page"] if isinstance(said.get("page"), int) else 1).run("list" if said.get("want") == "list" else "go")
    return 0


if __name__ == "__main__":
    code = main(sys.argv[1:])
    with contextlib.suppress(OSError):        # nobody may be left to hear the last of it
        sys.stdout.flush()
    os._exit(code)
