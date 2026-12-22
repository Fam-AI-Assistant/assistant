# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The microphone and the talk key, tried out during setup, with macOS's leave for both.

macOS gives its leave to an app, not to a program: whichever app started the
one that asks. The assistant is started by the orb's helper app, so that's the
app that has to be allowed. Setup itself was started by the orb's window or by
Terminal, and anything it asked for would be theirs. So it never listens: it
starts a second copy of the program the way the assistant is started, and that
one asks macOS, waits for the key and hears what's said.

  Trying     setup's end: starts it, says what's happening, ends it
  serve()    the other end. The helper takes no words, so what's wanted is in a
             file, and main.py looks for it as it starts

They leave each other two small files in the assistant's own folder, hearing/:
ask.json says what's wanted, and is touched every second for as long as setup
still wants it; said.json says how far it is. Neither end outlives the other by
more than a few seconds, and what was heard is gone with the file.

macOS tells a program that was refused once "no" for as long as it runs. So
whether it may is asked by a new, short-lived program each time.

Without an orb the assistant is started from Terminal, and then Terminal is what
has to be allowed; it's the same thing, one step shorter.
"""
from __future__ import annotations

import contextlib
import ctypes
import json
import os
import plistlib
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time

from assistant import json_state, private_logs
from assistant.config import ORB_APP, REPO, label

FOLDER = private_logs.HOME / "hearing"
ASK, SAID = FOLDER / "ask.json", FOLDER / "said.json"
PLAYING = FOLDER / "playing"                  # touched while setup plays a sample
KEY, WORDS = "key", "words"                   # try the talk key, or hear one thing said
FRESH_S = 5.0                                 # setup touches the file every second
TOUCH_S = 1.0
START_S = 45.0                                # the first start after a build is slow: macOS looks the app over
LISTEN_S = 12.0                               # for somebody to start saying it
NOT_THE_PROGRAM = 75                          # what it ends with, so macOS starts the assistant itself after all
LAUNCHCTL, OPEN, PS = "/bin/launchctl", "/usr/bin/open", "/bin/ps"
# The pages of System Settings where each is turned on.
PANES = {"mic": "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone",
         "keys": "x-apple.systempreferences:com.apple.preference.security?Privacy_ListenEvent"}
YES, NO, NOT_ASKED = "yes", "no", "not asked"
asked_macos = False                           # whether macOS was asked for anything while it was tried: the assistant
                                              # that's running only gets a new yes at its next start (setup_steps.take_hold)


# ---- setup's end --------------------------------------------------------------------------------

def _fresh(file, within_s: float) -> bool:
    try:
        return -1 < time.time() - file.stat().st_mtime < within_s
    except OSError:
        return False


def testing() -> bool:
    """Whether setup is trying the key right now. The assistant, if it's
    running, leaves the talk key and the microphone to it meanwhile."""
    return _fresh(ASK, FRESH_S)


def not_for_the_assistant() -> bool:
    """Whether what the open microphone hears now is setup's: an answer to it,
    or a sample it's playing."""
    return testing() or _fresh(PLAYING, 2 * TOUCH_S)


def playing() -> None:
    """A sample is, right now."""
    if not _fresh(PLAYING, TOUCH_S / 2):
        private_logs.owner_only(FOLDER)
        PLAYING.touch(mode=0o600)


def _helper() -> str:
    """The orb's helper app, if there's an orb that's sound."""
    from assistant import main
    orb, _ = main.orb_app()
    return str(orb / "Contents/Helpers/Assistant.app/Contents/MacOS/Assistant") if orb else ""


def who() -> str:
    """What macOS calls whatever has to be allowed."""
    try:
        if not _helper():
            raise OSError("no orb that can start it")
        with open(ORB_APP / "Contents" / "Info.plist", "rb") as f:
            return str(plistlib.load(f)["CFBundleName"])
    except Exception:                         # no orb, or one that's damaged, and a plist can raise anything
        return {"iTerm.app": "iTerm", "ghostty": "Ghostty", "WarpTerminal": "Warp"}.get(
            os.environ.get("TERM_PROGRAM", ""), "Terminal")


def open_settings(which: str) -> bool:
    try:
        return subprocess.run([OPEN, PANES[which]], stdin=subprocess.DEVNULL, capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _launchctl(*words: str) -> bool:
    try:
        return subprocess.run([LAUNCHCTL, *words], stdin=subprocess.DEVNULL, capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


class Trying:
    """`want`: KEY, with the name of the key to hold, or WORDS, for one thing
    said. Use it with `with`; now() says how far it is, any time."""

    def __init__(self, want: str, key: str = ""):
        self.want, self.key = want, key
        self.id = secrets.token_hex(8)
        self._over = threading.Event()
        self._child: subprocess.Popen | None = None
        self._service = ""
        self._began = time.monotonic()

    def __enter__(self) -> "Trying":
        private_logs.owner_only(FOLDER)
        SAID.unlink(missing_ok=True)
        json_state.write(ASK, {"id": self.id, "want": self.want, "key": self.key})
        threading.Thread(target=self._keep_touching, daemon=True, name="still-trying").start()
        try:
            self._start()
        except BaseException:
            self.close()
            raise
        return self

    def __exit__(self, *_) -> None:
        self.close()

    def _keep_touching(self) -> None:
        while not self._over.wait(TOUCH_S):
            with contextlib.suppress(OSError):
                if (json_state.read(ASK, {}) or {}).get("id") != self.id:
                    return                    # another one has begun since
                os.utime(ASK)

    def _start(self) -> None:
        helper = _helper()
        if not helper:
            self._child = subprocess.Popen([sys.executable, "-m", "assistant.permissions", "serve"], cwd=REPO,
                                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        # The very way macOS starts the assistant itself (main.agent_files), once and not at every login.
        self._service = f"gui/{os.getuid()}/{label('hearing')}"
        plist = FOLDER / "start.plist"
        private_logs.write(plist, plistlib.dumps({
            "Label": label("hearing"), "ProgramArguments": [helper], "RunAtLoad": True, "ProcessType": "Interactive",
            "AssociatedBundleIdentifiers": [label("orb")]}).decode())
        self._bootout()
        for _ in range(20):                   # it lets go of the last one a moment later
            if _launchctl("bootstrap", self._service.rpartition("/")[0], str(plist)):
                return
            time.sleep(0.25)

    def _bootout(self) -> None:
        _launchctl("bootout", self._service)

    def now(self) -> dict:
        """{"state", ...}: "starting", "asking" (macOS is, for "mic" or "keys",
        each YES, NO or NOT_ASKED), "ready", "held", "working", "heard" (with
        "words", "" for none), or "trouble" (with "why")."""
        global asked_macos
        got = json_state.read(SAID, {})
        if isinstance(got, dict) and got.get("id") == self.id and _alive(got.get("pid")):
            self._began = time.monotonic()
            asked_macos = asked_macos or got.get("state") == "asking"
            return got
        if isinstance(got, dict) and got.get("id") == self.id and got.get("state") in ("heard", "trouble"):
            return got
        if time.monotonic() - self._began > START_S:
            return {"state": "trouble", "why": "The part that listens didn't start."}
        return {"state": "starting"}

    def close(self) -> None:
        self._over.set()
        if (json_state.read(ASK, {}) or {}).get("id") == self.id:
            ASK.unlink(missing_ok=True)
        if self._service:
            self._bootout()
        if self._child:
            self._child.terminate()
            with contextlib.suppress(subprocess.TimeoutExpired):
                self._child.wait(5)
        _forget(self.id)                      # last, so nothing that was heard is written after it


def _forget(which: str) -> None:
    if (json_state.read(SAID, {}) or {}).get("id") == which:
        SAID.unlink(missing_ok=True)


def _alive(pid) -> bool:
    if not isinstance(pid, int) or pid <= 1:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


# ---- the end that listens --------------------------------------------------------------------------

def _wanted() -> dict | None:
    ask = json_state.read(ASK, None) if testing() else None
    if not isinstance(ask, dict) or not re.fullmatch("[0-9a-f]{16}", str(ask.get("id"))) or ask.get("want") not in (KEY, WORDS):
        return None
    return ask


def wanted() -> bool:
    """Whether this start is for setup's test and not the assistant. One that's
    being served already isn't, but macOS may have ended it to let it take a
    new permission in, and then this is it, back."""
    ask = _wanted()
    if not ask:
        return False
    for _ in range(10):                       # the one macOS ended notices within a moment (_until_nobody_wants_it)
        said = json_state.read(SAID, {})
        if not (isinstance(said, dict) and said.get("id") == ask["id"] and _alive(said.get("pid"))):
            return True
        time.sleep(0.2)
    return False


def _say(ask: dict, state: str, **more) -> None:
    if not _still(ask):
        os._exit(NOT_THE_PROGRAM)             # nobody's there to hear it, so it's never written down
    json_state.write(SAID, {"id": ask["id"], "pid": os.getpid(), "state": state, **more})


def _still(ask: dict) -> bool:
    now = _wanted()
    return bool(now and now["id"] == ask["id"])


def _until_nobody_wants_it(ask: dict) -> None:
    """Ends this program once setup doesn't want it any more, whatever it's in
    the middle of, and takes what was heard with it. Or once whatever started
    it is gone: macOS ends the helper to let a new yes in, and starts it again."""
    starter = os.getppid()

    def watch() -> None:
        while _still(ask) and os.getppid() == starter:
            time.sleep(0.5)
        if not _still(ask):
            _forget(ask["id"])
        os._exit(NOT_THE_PROGRAM)
    threading.Thread(target=watch, daemon=True, name="still-wanted").start()


def look() -> dict:
    """What macOS says right now, asking nobody for anything. True only of a
    program that has just started."""
    out = {"keys": NO, "mic": NOT_ASKED}
    with contextlib.suppress(OSError, AttributeError):
        graphics = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        graphics.CGPreflightListenEventAccess.restype = ctypes.c_bool
        out["keys"] = YES if graphics.CGPreflightListenEventAccess() else NO
    try:
        import objc
        there = {}
        objc.loadBundle("AVFoundation", there, "/System/Library/Frameworks/AVFoundation.framework")
        status = objc.lookUpClass("AVCaptureDevice").authorizationStatusForMediaType_("soun")
        out["mic"] = {0: NOT_ASKED, 3: YES}.get(int(status), NO)
    except Exception as e:                    # whatever goes wrong in there, the microphone itself will say
        out["mic"], out["odd"] = YES, type(e).__name__
    return out


def _look_afresh() -> dict:
    try:
        got = json.loads(subprocess.run([sys.executable, "-m", "assistant.permissions", "look"], cwd=REPO, timeout=30,
                                        stdin=subprocess.DEVNULL, capture_output=True, text=True).stdout)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}


@contextlib.contextmanager
def _microphone_asked_for():
    """Makes macOS ask, on a Mac with no microphone plugged in too. The question
    goes away with whoever asked it, so this program waits for the answer."""
    import objc
    there: dict = {}
    objc.loadBundle("AVFoundation", there, "/System/Library/Frameworks/AVFoundation.framework")
    ask = b"requestAccessForMediaType:completionHandler:"
    objc.registerMetaDataForSelector(b"AVCaptureDevice", ask, {"arguments": {3: {"callable": {
        "retval": {"type": b"v"}, "arguments": {0: {"type": b"^v"}, 1: {"type": objc._C_NSBOOL}}}}}})

    def answered(_yes) -> None:               # look() says which, in a program that started after it
        pass
    objc.lookUpClass("AVCaptureDevice").requestAccessForMediaType_completionHandler_("soun", answered)
    yield


def _allowed(ask: dict) -> None:
    """Asks macOS for each, one after the other, and waits until it has both.
    Words said at a button need no key."""
    now = _look_afresh()
    if now.get("mic") != YES:
        with _microphone_asked_for() if now.get("mic") == NOT_ASKED else contextlib.nullcontext():
            while now.get("mic") != YES:
                _say(ask, "asking", **{"mic": NOT_ASKED, "keys": NO, **now})
                time.sleep(1)
                now = _look_afresh()
    if ask["want"] == KEY and now.get("keys") != YES:
        from assistant import ptt
        ptt.ask_macos()
        while now.get("keys") != YES:
            _say(ask, "asking", **{"mic": YES, "keys": NO, **now})
            time.sleep(1)
            now = _look_afresh()


def serve() -> int:
    """Sees that it may listen, then does, in a program that starts after
    macOS has said yes."""
    ask = _wanted()
    if not ask:
        return NOT_THE_PROGRAM
    _until_nobody_wants_it(ask)
    _say(ask, "starting")
    _allowed(ask)
    subprocess.run([sys.executable, "-m", "assistant.permissions", "hear"], cwd=REPO, stdin=subprocess.DEVNULL)
    said = json_state.read(SAID, {})
    if _still(ask) and not (isinstance(said, dict) and said.get("state") in ("heard", "trouble")):
        _say(ask, "trouble", why="The part that listens stopped.")
    while _still(ask):                        # nothing to say after that, until it isn't wanted
        time.sleep(0.5)
    return NOT_THE_PROGRAM


def hear() -> int:
    ask = _wanted()
    if not ask:
        return NOT_THE_PROGRAM
    _until_nobody_wants_it(ask)
    _say(ask, "starting")
    try:
        from assistant import ears
        ears.warm()                           # before they're told to talk, so the words come back quickly
        if ask["want"] == WORDS:
            _say(ask, "ready")
            words = ears.Ears().listen_once(timeout_s=LISTEN_S)
            _say(ask, "heard", words=(words or "")[:400])
            return 0
        from assistant import ptt
        key = ptt.PTTListener(str(ask.get("key") or ""))
        while True:                           # until there are words, or nobody wants it
            _say(ask, "ready")
            key.wait_press()
            _say(ask, "held")

            def held() -> bool:
                if key.is_held():
                    return True
                _say(ask, "working")
                return False
            words = ears.record_held(held)
            _say(ask, "heard", words=(words or "")[:400])
            if words:
                return 0
            time.sleep(4)                     # long enough to read that nothing was heard
    except Exception as e:
        from assistant.vlog import log
        log(f"[permissions] trying the key broke off ({type(e).__name__})")
        _say(ask, "trouble", why="No microphone could be opened. Plug one in, or check System Settings, Sound, Input."
             if type(e).__name__ in ("PortAudioError", "Gone") else f"The listening broke off ({type(e).__name__}).")
        return 1


def clear() -> None:
    """Nothing of an earlier try is left lying about."""
    if not testing():
        shutil.rmtree(FOLDER, ignore_errors=True)


if __name__ == "__main__":
    ways = {"serve": serve, "hear": hear, "look": lambda: print(json.dumps(look())) or 0}
    if len(sys.argv) != 2 or sys.argv[1] not in ways:
        print("Setup runs this to try the talk key: ./setup.sh open talk key")
        sys.exit(2)
    code = ways[sys.argv[1]]()
    sys.stdout.flush()
    os._exit(code)                            # whatever is still listening doesn't hold it up
