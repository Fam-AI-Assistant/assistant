# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The long half of the install, watched from beside it and shown at the orb.

install.sh does the work and can be run again wherever it stopped. This runs
it for start.sh, and keeps one small record of how far it is, which the orb
draws on a card (orb/installer.html). As soon as the orb is built, it's
opened. The same card says what went wrong and has a button to go on, and
another gives the orb the assistant's new name. The making of a wake name
(tools/wake_name), which takes over an hour, is watched and shown the same way.

  orb/install.json   the record, written only by way of Shown: {"go", "what",
                     "state", "at", "pid", "title", "steps", "words", "ask",
                     "trouble", "next", "amount"}. "what" is "install",
                     "rename" or "wake" (or "setup": setup_window.py, when its window
                     is gone before it could say how it went, and
                     closing_check.py); "state" is "working", "stopped" or
                     "done". One that's "working" with nobody behind it was
                     cut off, and the orb says so. "next" is what a card
                     that's done leads to: "setup", "check" (the last of
                     setup), "read" (nothing, but it stays a day), or "".

Until the speech models are here it has no voice of its own, so a few fixed
lines are said in the Mac's built-in one: never while the orb is muted, and
in the evening or at night only the first, when somebody has just typed a
password at the Mac.

Nothing but Python's own library is used, since most of it runs before any
package is here.

    python -m assistant.install_steps          what's here, and what isn't
    python -m assistant.install_steps again    go on with the install (the orb's button does this)
    python -m assistant.install_steps rename   build the orb again under the assistant's name, and open it
    python -m assistant.install_steps wake     make what listens for "Hey" and its name, or go on with it
"""
from __future__ import annotations

import contextlib
import csv
import fcntl
import importlib.metadata
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import sysconfig
import threading
import time
from pathlib import Path

from assistant import household, json_state, models, orb_build, private_logs
from assistant.config import REPO, label

OPEN, SAY, LAUNCHCTL = "/usr/bin/open", "/usr/bin/say", "/bin/launchctl"
LOOK_EVERY_S = 1.0
BEAT_S = 10                                   # the orb takes a record a minute old for one nobody is behind
MEASURE_EVERY_S = 5
QUIET_WAIT_S = 600                            # for a moment when starting again cuts nothing off
AWAKE = range(8, 21)                          # the hours it may say something nobody has just asked for
TEXT_MAX = 600

# What install.sh calls each step (it writes that down as it goes), what the
# card calls it, and about how much it brings, in bytes.
THE_ORB, PACKAGES, SPEECH = "The orb", "What it's made from", "Its listening and its voice"
STEPS = (
    ("uv", "Python", 0),
    ("Python (", "Python", 0),
    ("the orb", THE_ORB, 0),
    ("every Python package", PACKAGES, 1_700_000_000),
    ("the speech models", SPEECH, 810_000_000),
)
CARD = tuple(dict.fromkeys(shown for _, shown, _ in STEPS))
RENAMING = ("Putting the orb together", "Your Mac's login password, twice", "Opening it under its new name")
WAKE_STEPS = ("Its tools", "LiveKit's voices say it", "Learning the name", "Trying it out")
WAKE_STOPPED = "It was stopped. The voices made so far are kept, but the learning starts over."
HELP = {
    PACKAGES: "Not everything came down. Check the internet and the space left on this Mac.",
    SPEECH: "The speech models didn't all come down. Check the internet and the space left on this Mac.",
    THE_ORB: "The orb couldn't be built.",
}
GO_ON = "Go on picks up from where it stopped."
STALE_S, READ_S = 60, 600                     # a record this old that says it's working isn't, and one that's over has been read
LATER = "The new orb starts being used the next time you log in to this Mac."


# ---- the record the orb draws ----------------------------------------------------------------

def _path() -> Path:
    return private_logs.HOME / "orb" / "install.json"


def record() -> dict:
    got = json_state.read(_path(), {})
    return got if isinstance(got, dict) else {}


def forget(what: str) -> None:
    """Takes the card down if that's what it's about."""
    if record().get("what") == what:
        with contextlib.suppress(OSError):
            _path().unlink(missing_ok=True)


class Shown:
    """What the card says. Not being able to write it never stops an install."""

    def __init__(self, what: str, title: str, steps: tuple[str, ...]):
        self.now = {"go": secrets.token_hex(6), "what": what, "state": "working", "title": title,
                    "steps": [{"name": s, "state": "left"} for s in steps], "words": "", "ask": "", "trouble": "",
                    "next": "", "amount": None}
        self._last, self._at, self._failed, self._one = None, 0.0, False, threading.RLock()

    def tell(self, step: str = "", **what) -> None:
        """`step`: the one it's on now. Those before it are done."""
        with self._one:
            if step:
                at = [s["name"] for s in self.now["steps"]].index(step)
                for n, s in enumerate(self.now["steps"]):
                    s["state"] = "done" if n < at else "now" if n == at else "left"
            self.now.update({k: v[:TEXT_MAX] if isinstance(v, str) else v for k, v in what.items()})
            self._write()

    def _write(self) -> None:
        text = json.dumps(self.now)
        if text == self._last and time.monotonic() - self._at < BEAT_S:
            return
        try:
            json_state.write(_path(), {**self.now, "at": time.time(), "pid": os.getpid()})
            self._last, self._at, self._failed = text, time.monotonic(), False
        except (OSError, ValueError) as e:
            if not self._failed:
                print(f"(How far it is couldn't be saved for the orb: {type(e).__name__}.)", flush=True)
            self._failed = True

    def _mine(self) -> bool:
        return record().get("go") in (self.now["go"], None)

    @contextlib.contextmanager
    def kept_fresh(self):
        """Says it's still at it through anything that takes a while, like
        macOS waiting for a password. Once somebody else's record is there,
        that one is left alone."""
        over = threading.Event()

        def beat() -> None:
            while not over.wait(BEAT_S):
                with self._one:
                    if self.now["state"] == "working" and self._mine():
                        self._write()
        going = threading.Thread(target=beat, daemon=True)
        going.start()
        try:
            yield
        finally:
            over.set()
            going.join()

    def done(self, words: str, **what) -> None:
        for s in self.now["steps"]:
            s["state"] = "done"
        self.tell(state="done", words=words, ask="", amount=None, **{"trouble": "", **what})

    def stopped(self, trouble: str) -> None:
        self.tell(state="stopped", words="", ask="", amount=None, trouble=trouble)


class Aside(Shown):
    """What goes on by itself for an hour. There's one card, so anything else
    that's at work has it first, and a while for its last words to be read.
    This one is back after that, and so is how it ended (tell_the_end). It was
    only just asked for the first time it says something, so last words don't
    hold that up."""
    _first = True

    def _mine(self) -> bool:
        now = record()
        if now.get("go") in (self.now["go"], None) or now.get("what") == self.now["what"]:
            return True
        at = now.get("at")
        ago = abs(time.time() - at) if isinstance(at, (int, float)) else READ_S
        return ago > STALE_S if now.get("state") == "working" else self._first or ago > READ_S

    def _write(self) -> None:
        mine, self._first = self._mine(), False
        if mine:
            super()._write()

    def tell_the_end(self, sleep=time.sleep) -> None:
        """Waits for its turn, if it hasn't been shown yet. Another one that began meanwhile takes its place."""
        end = time.monotonic() + 6 * 3600
        while record().get("go") != self.now["go"] and record().get("what") != self.now["what"] and time.monotonic() < end:
            sleep(BEAT_S)
            with self._one:
                self._write()


@contextlib.contextmanager
def _alone(what: str, wait: bool = False):
    """Gives False if another one is at it already. `wait`: waits for it instead."""
    private_logs.owner_only(private_logs.HOME / "orb")
    with open(os.open(private_logs.HOME / "orb" / f"{what}.lock", os.O_RDWR | os.O_CREAT, 0o600), "w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except OSError:
            yield False
            return
        yield True


# ---- small things ------------------------------------------------------------------------------

def _run(args: list, wait_s: float = 60) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run([str(a) for a in args], cwd=REPO, stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=wait_s)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def _ok(args: list, wait_s: float = 60) -> bool:
    got = _run(args, wait_s)
    return bool(got and got.returncode == 0)


def _read(name: str) -> str:
    """One of the notes install.sh leaves in .tools."""
    try:
        return (REPO / ".tools" / name).read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def installing() -> bool:
    """Whether an install.sh is at work here, asked the way the scripts themselves ask."""
    pid = _read("working")
    got = _run(["/bin/ps", "-o", "command=", "-p", pid], 5) if pid.isdigit() else None
    return bool(got and "install.sh" in got.stdout)


def _speak(line: str, asked: bool = False) -> None:
    muted = json_state.read(private_logs.HOME / "orb" / "muted.json", None)
    if isinstance(muted, dict) and muted.get("muted") is True or not asked and time.localtime().tm_hour not in AWAKE:
        return
    with contextlib.suppress(OSError):
        subprocess.Popen([SAY, line], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _size(folder: Path) -> int:
    total = 0
    for at, _, names in os.walk(folder):
        for name in names:
            with contextlib.suppress(OSError):
                total += os.lstat(os.path.join(at, name)).st_size
    return total


def _said(text: str) -> str:
    """The last thing a program said that's worth showing."""
    lines = [x.strip() for x in text.splitlines()]
    lines = [x for x in lines if x and not x.startswith(("-- ", "== "))]
    return lines[-1][:300] if lines else ""


# ---- the orb: opening it, and starting it again as the new one ---------------------------------------

def open_orb(new: bool = False, sleep=time.sleep) -> bool:
    """Opens the orb. `new`: it was just built again, so one that's open is the
    old one, and is ended first."""
    service = f"gui/{os.getuid()}/{label('orb')}"
    if _ok([LAUNCHCTL, "print", service]):    # it starts with the Mac, so macOS starts it now too
        if not new:
            return _ok([LAUNCHCTL, "kickstart", service])
        # Only starting it again isn't enough: macOS would hold the new one to the old one's signature, and refuse it.
        _ok([LAUNCHCTL, "bootout", service])
        plist = Path.home() / "Library" / "LaunchAgents" / f"{label('orb')}.plist"
        for _ in range(100):                  # it lets go of the old one a moment later
            if _ok([LAUNCHCTL, "bootstrap", service.rpartition("/")[0], plist]):
                return True
            sleep(0.25)
        return False
    if new:
        try:
            from assistant import line_watchdog           # it needs the packages, which may not be here yet
            old = line_watchdog.orb_opened_by_hand()
            if old:
                line_watchdog.end_orb(old)
        except Exception as e:
            print(f"(Whether the old orb is open couldn't be looked at: {type(e).__name__}.)", flush=True)
    return _ok([OPEN, "-g", orb_build.ORB_APP])


def starts_with_the_mac() -> bool:
    return _ok([LAUNCHCTL, "print", f"gui/{os.getuid()}/{label('main')}"])


def bring_in(wait_s: float = QUIET_WAIT_S, sleep=time.sleep) -> bool:
    """Starts everything again through a newly built orb: the assistant is
    started by the orb's helper, so that has to be the new one too. Only when
    it cuts nothing off. False if that moment never came, or it didn't start."""
    if not starts_with_the_mac():
        return open_orb(new=True)
    end = time.monotonic() + wait_s
    while not _ok([sys.executable, "-m", "assistant.line_quiet"]):
        if time.monotonic() >= end:
            return False
        sleep(MEASURE_EVERY_S)
    return _ok([sys.executable, "-m", "assistant.main", "agents", "install"], 300)


# ---- the install ------------------------------------------------------------------------------------------

def step_on() -> str:
    """Which of the card's steps install.sh is on, or "" for none."""
    at = _read("unfinished")
    return next((shown for words, shown, _ in STEPS if at.startswith(words)), "")


def set_up() -> bool:
    """Whether the owner has been all the way through setup (setup.py)."""
    got = json_state.read(private_logs.HOME / "setup.json", {})
    return isinstance(got, dict) and isinstance(got.get("done"), list) and "start" in got["done"]


def _orb_stamp() -> int:
    """Changes whenever the orb is built."""
    try:
        return (orb_build.FOLDER / "built").stat().st_mtime_ns
    except OSError:
        return 0


def run(sleep=time.sleep) -> int:
    """Runs install.sh, or watches one that's going already, and keeps the
    card right until it ends. Gives back what it ended with."""
    with _alone("install") as mine:
        if not mine:
            return 0
        with _alone("rename", wait=True):     # they'd both build the orb, and there's one card
            pass
        shown, orb_was = Shown("install", "Installing the assistant", CARD), _orb_stamp()
        child = None if installing() else subprocess.Popen([str(REPO / "install.sh"), "--with-orb"], cwd=REPO,
                                                           stdin=subprocess.DEVNULL)
        try:
            with shown.kept_fresh():
                code = _watch(shown, child, orb_was, sleep)
        except Exception as e:                # the install itself goes on; only the watching stopped
            shown.stopped(f"How far it is can't be followed any more ({type(e).__name__}). In Terminal, "
                          "./start.sh status in its folder says.")
            raise
        _finish(shown, code)
    if code == 0 and _orb_stamp() != orb_was and starts_with_the_mac():
        if not bring_in(sleep=sleep):         # what's running came from the orb before this one
            shown.tell(trouble="\n".join(x for x in (shown.now["trouble"], LATER) if x))
    return code


def _watch(shown: Shown, child: subprocess.Popen | None, orb_was: int, sleep) -> int:
    step, opened, measure_at, brought, asks = "", False, 0.0, 0, ""

    def open_it() -> None:
        new = _orb_stamp() != orb_was         # somebody has just typed the password for it
        if open_orb(new=new and bool(orb_was)) and new and not set_up():
            _speak("Hello. The rest of me is on its way. You can follow it on the card beside me.", asked=True)
    while (child.poll() is None) if child else installing():
        on = step_on()
        if on and on != step:
            step, measure_at, brought = on, 0.0, 0
            asks = orb_build.ASKS_TWICE if on == THE_ORB and (not orb_build.ORB_APP.exists() or orb_build.behind()) else ""
        # install.sh keeps what the orb's builder said only when it didn't work.
        if not opened and step in (PACKAGES, SPEECH) and not _read("orb-said"):
            opened = True
            open_it()
        size = next((b for _, name, b in STEPS if name == step and b), 0)
        if size and time.monotonic() >= measure_at:
            began = time.monotonic()
            brought = min(_size(REPO / ".tools" / "cache" if step == PACKAGES else models.FOLDER), size)
            measure_at = time.monotonic() + max(MEASURE_EVERY_S, 10 * (time.monotonic() - began))
        shown.tell(step or CARD[0], ask=asks,
                   amount=round(min(brought / size, 0.99), 3) if size else None,
                   words="" if not size else "It's all down. Getting it ready can take a few minutes."
                   if brought > 0.98 * size else f"{brought / 1e9:.1f} of about {size / 1e9:.1f} GB so far. It can "
                   "take up to an hour, and you can use the Mac meanwhile.")
        sleep(LOOK_EVERY_S)
    if not opened and _orb_stamp() != orb_was:                 # the rest was here, and went by between two looks
        open_it()
    if child:
        return child.returncode
    return 1 if _read("unfinished") else 4 if _read("orb-said") else 0


def _finish(shown: Shown, code: int) -> None:
    log = _read("install.log")
    if code == 0:
        warned = f"{orb_build.ALWAYS_ALLOWED} TROUBLESHOOTING.md says how to undo that." if orb_build.ALWAYS_ALLOWED in log else ""
        if set_up():
            shown.done("Everything is here, and as it should be.", trouble=warned)
        else:
            shown.done("Everything is here. Next, the owner sets it up: a few questions, in a window of its own.",
                       next="setup", trouble=warned)
            _speak("That's all of me. The card beside me says what to do next.")
        return
    if code == 4:
        for s in shown.now["steps"]:
            s["state"] = "now" if s["name"] == THE_ORB else "done"
        shown.stopped(f"{HELP[THE_ORB]} {_said(_read('orb-said'))}\nEverything else is here. Go on tries the orb again.")
    else:
        step, why = step_on() or CARD[0], _said(log)
        shown.tell(step)
        if "Check the internet" in why:       # it said all of that itself
            shown.stopped(f"{why}. {GO_ON}".replace("..", "."))
        else:
            shown.stopped(f"{HELP.get(step, 'It stopped before it was finished.')} {GO_ON}"
                          + (f"\nThe last thing it said: {why}" if why else ""))
    if orb_build.ORB_APP.exists():
        _speak("The install stopped. The card beside me says why, and has a button to go on.")


def again() -> int:
    """What Go on does: start.sh again, with whatever stops it put on the card."""
    with _alone("again") as mine:
        if not mine:
            return 0
        if installing():                      # it never stopped, only the watching did
            return run()
        shown = Shown("install", "Installing the assistant", CARD)
        shown.tell(CARD[0], words="Looking the Mac over...")
        with shown.kept_fresh():
            got = _run([REPO / "start.sh"], 1800)
        if got is None or got.returncode:
            said = "\n".join(x for x in (got.stdout + got.stderr).splitlines() if x.strip())[-TEXT_MAX:] if got else ""
            shown.stopped(said or "It couldn't be started. In Terminal, ./start.sh in its folder says why.")
            return 1
        return 0


def finished() -> None:
    """install.sh got to its end, whoever ran it. A card that says it stopped
    is wrong now, unless somebody is behind it who'll say so better."""
    got = record()
    if got.get("what") == "install" and got.get("state") != "done":
        with _alone("install") as nobody:
            if nobody:
                _path().unlink(missing_ok=True)


# ---- a new name --------------------------------------------------------------------------------------------

def rename(sleep=time.sleep) -> int:
    """Builds the orb again under the assistant's name, and opens that one."""
    with _alone("rename") as mine:
        if not mine:
            return 0
        with _alone("install") as clear:
            if not clear or installing():
                print("The install is at work. Try again when it's done.", flush=True)
                return 1
        shown = Shown("rename", f"Giving the orb its name: {household.assistant_name()}", RENAMING)
        shown.tell(RENAMING[0])
        warned = []

        def say(text: str) -> None:
            print(text, flush=True)
            if text.startswith("Signing"):
                shown.tell(RENAMING[1], ask=orb_build.ASKS_TWICE)
            elif orb_build.ALWAYS_ALLOWED in text:
                warned.append(text)
        try:
            with shown.kept_fresh():
                orb_build.build(say)
        except (orb_build.NotBuilt, KeyboardInterrupt) as e:
            why = str(e) or "It was stopped."
            print(why, flush=True)
            shown.stopped(f"{why} It keeps the name it had until this works.")
            return 1
        # Even when it was built already: what's open now may still be the old one.
        shown.tell(RENAMING[2], ask="", words="Waiting for a quiet moment, so nothing is cut off."
                   if starts_with_the_mac() else "")
        with shown.kept_fresh():
            brought = bring_in(sleep=sleep)
        if not brought:
            warned.append(LATER)
        shown.done("", trouble="\n".join(warned))
        return 0


# ---- a wake name ---------------------------------------------------------------------------------------------

def _wake_pid() -> Path:
    return private_logs.HOME / "orb" / "wake.pid"


def waking() -> bool:
    """Whether a wake name is being made now."""
    with _alone("wake") as nobody:
        return not nobody


def start_wake() -> None:
    """Begins it, or goes on with it, by itself: it outlives setup and the orb."""
    subprocess.Popen([sys.executable, "-m", "assistant.install_steps", "wake"], cwd=REPO, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def stop_wake(sleep=time.sleep) -> bool:
    """Stops the one being made, with everything it runs. Whether it's over."""
    for how in (signal.SIGTERM, signal.SIGKILL):
        for n in range(60):
            if not waking():
                return True
            if n == 0:                        # it's written down only by whoever holds the lock, so it's that one's
                with contextlib.suppress(OSError, ValueError):
                    pid = int(_wake_pid().read_text())
                    (os.killpg if os.getpgid(pid) == pid else os.kill)(pid, how)
            sleep(0.25)
    return not waking()


def wake(sleep=time.sleep) -> int:
    """Makes it, or goes on with it. Nothing, if one is being made already."""
    for _ in range(20):                       # whoever only asks (waking) has the lock for a moment
        with _alone("wake") as mine:
            if mine:
                shown, code = _make_wake()
                break
        sleep(0.1)
    else:
        return 0
    shown.tell_the_end(sleep)
    return code


def _make_wake() -> tuple[Aside, int]:
    """Runs tools/wake_name/train.py and keeps the card right until it ends.
    What it says is a line at a time: "== " and a step, or what it's doing."""
    private_logs.write(_wake_pid(), str(os.getpid()))
    name = household.assistant_name()
    shown, said = Aside("wake", f"Making it wake to \u201cHey {name}\u201d", WAKE_STEPS), ""
    shown.tell(step=WAKE_STEPS[0])

    def stop(*_) -> None:
        raise KeyboardInterrupt
    before = signal.signal(signal.SIGTERM, stop)
    child = subprocess.Popen([sys.executable, str(REPO / "tools/wake_name/train.py")], cwd=REPO, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    try:
        with shown.kept_fresh():
            for line in child.stdout:
                line = line.strip()
                if line.startswith("== ") and line[3:] in WAKE_STEPS:
                    shown.tell(step=line[3:], words="")
                elif line:
                    said = line
                    shown.tell(words=line)
            code = child.wait()
    except KeyboardInterrupt:
        code, said = 1, WAKE_STOPPED
    finally:
        if child.poll() is None:
            child.terminate()
            with contextlib.suppress(subprocess.TimeoutExpired):
                child.wait(15)
            child.kill()
        child.stdout.close()
        signal.signal(signal.SIGTERM, before)
    if code:
        shown.stopped(said or "It stopped before it was finished.")
    else:
        shown.done(said, next="read")
    return shown, code


# ---- what's here and what isn't ---------------------------------------------------------------------------------

def _whole(package: importlib.metadata.Distribution) -> bool:
    """Whether every file it came with is here, at its size. What Python makes
    of them itself (__pycache__) comes and goes. With no list of them, or an
    empty one, there's no telling, so it isn't."""
    listed = (package.read_text("RECORD") or "").splitlines()
    for name, _, size in csv.reader(listed):
        if "__pycache__" in name:
            continue
        try:
            now = os.stat(package.locate_file(name)).st_size
        except OSError:
            return False
        if size and int(size) != now:
            return False
    return bool(listed)


def damaged() -> list[str]:
    """The packages that are here at the right version with files of theirs missing or cut short. uv goes by each
    one's own list, so it takes those for whole: install.sh has it put them in again."""
    out = []
    for folder in Path(sysconfig.get_path("purelib")).glob("*.dist-info"):
        with contextlib.suppress(ValueError):
            if _whole(importlib.metadata.Distribution.at(folder)):
                continue
        out.append(folder.name.partition("-")[0])       # what's in it may be gone too
    return sorted(out)


def _packages_wrong() -> int:
    """How many of the packages requirements.txt lists are missing, damaged, or aren't that version."""
    listed = re.findall(r"^([A-Za-z0-9._-]+)==(\S+)(.*)", (REPO / "requirements.txt").read_text(encoding="utf-8"), re.M)
    wrong = set(damaged())
    for name, version, where in listed:
        if "'linux' in" in where:             # never put on a Mac
            continue
        try:
            if importlib.metadata.version(name) != version:
                wrong.add(name)
        except importlib.metadata.PackageNotFoundError:
            wrong.add(name)
    return len({re.sub(r"[-_.]+", "-", name).lower() for name in wrong})


def problems() -> list[str]:
    """What isn't as the install leaves it, and what puts it right."""
    if (REPO / ".tools" / "updating.json").exists():
        return ["an update was cut off partway. ./update.sh finishes it"]
    if installing():
        return []
    at = _read("unfinished")
    if at:
        return [f"the install stopped at: {at}. ./start.sh goes on from there"]
    out = []
    wrong = _packages_wrong()
    if wrong:
        out.append(f"{wrong} of its Python packages {'is' if wrong == 1 else 'are'} missing, damaged, or not the version it was "
                   "tested with. ./start.sh brings the right ones")
    if models.missing():
        out.append("its listening or voice files aren't all here. ./start.sh brings them")
    if orb_build.ORB_APP.exists() and orb_build.behind():
        out.append("the orb was built before its pages or the assistant's name changed. .venv/bin/python -m "
                   "assistant.install_steps rename builds it again (macOS asks for the login password twice)")
    return out


def main(argv: list[str]) -> int:
    ways = {("run",): run, ("again",): again, ("rename",): rename, ("wake",): wake}       # start.sh runs the first
    if tuple(argv) in ways:
        return ways[tuple(argv)]()
    if argv == ["set-up"]:                    # start.sh
        return 0 if set_up() else 1
    if argv == ["damaged"]:                   # install.sh
        print("\n".join(damaged()))
        return 0
    if argv == ["finished"]:                  # install.sh
        finished()
        return 0
    if argv:
        print(__doc__.split("\n\n")[-1])
        return 2
    wrong = problems()
    print("\n".join(f"{w[0].upper()}{w[1:]}." for w in wrong) if wrong else
          "It's still being installed." if installing() else "Everything the install brings is here.")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
