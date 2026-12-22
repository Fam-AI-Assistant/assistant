# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Hold-to-talk with the mouse: holding the button on the screen works like
holding the talk key (ptt.py), with the same two calls.

While the button is down, the screen keeps writing a small file:
{"id": one per press, "down": true, "ts": the time now}. The microphone stays
open only while that's fresh, so if the window closes or the release gets lost,
it shuts a moment later on its own. And once macOS has said the mouse button
is down, macOS saying it's up ends it too, whatever the screen thinks.

While it's listening for that, there's a file called talk_ready beside it, so
the screen can say so when holding its button would do nothing.
"""
import contextlib
import ctypes
import time
from pathlib import Path

from assistant import json_state, private_logs

FRESH_S = 1.5
LONGEST_S = 300.0                             # for a stuck button; letting go is what ends a turn
LOOK_EVERY_S = 0.05


def _macos():
    """macOS's own word on whether the main mouse button is down, for the
    person's login. It asks for no permission. None if it can't be had."""
    try:
        graphics = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        ask = graphics.CGEventSourceButtonState
        ask.restype, ask.argtypes = ctypes.c_bool, [ctypes.c_int32, ctypes.c_uint32]
        return ask
    except (OSError, AttributeError):
        return None


_ask = _macos()


def button_down() -> bool:
    return bool(_ask and _ask(0, 0))          # the login's own state, the main button


class ClickTalk:
    def __init__(self, path):
        self.path = Path(path)
        self.ended = ""                       # why the last press stopped, for the log
        self._press = None
        self._since = 0.0
        self._seen_down = False               # macOS has said this press's button is down
        self._last = (self._look() or {}).get("id")      # one from before this start doesn't count
        self._closed = False
        self._ready = self.path.with_name("talk_ready")
        with contextlib.suppress(OSError, ValueError):       # only the screen's words depend on it
            private_logs.owner_only(self._ready.parent)
            self._ready.touch(mode=0o600)

    def _look(self) -> dict | None:
        """What the file says, if it's a press that makes sense."""
        d = json_state.read(self.path, None)
        if isinstance(d, dict) and isinstance(d.get("id"), str) and isinstance(d.get("ts"), (int, float)):
            return d
        return None

    @staticmethod
    def _down(d) -> bool:
        return d is not None and d.get("down") is True and abs(time.time() - d["ts"]) < FRESH_S

    def wait_press(self) -> bool:
        """Waits for a new press. False once it's closed."""
        while not self._closed:
            d = self._look()
            if self._down(d) and d["id"] != self._last:
                self._press = self._last = d["id"]
                self._since, self.ended, self._seen_down = time.monotonic(), "", False
                return True
            time.sleep(LOOK_EVERY_S)
        return False

    def is_held(self) -> bool:
        if self._press is None or self._closed:
            return False
        d, down = self._look(), button_down()
        self._seen_down = self._seen_down or down
        if d is None or d["id"] != self._press:
            self.ended = "the press vanished"
        elif time.monotonic() - self._since > LONGEST_S:
            self.ended = f"held past {LONGEST_S / 60:g} minutes"
        elif d.get("down") is not True:
            self.ended = "let go"
        elif not self._down(d):
            self.ended = "the screen went quiet"
        elif self._seen_down and not down:
            self.ended = "the button came up"
        else:
            return True
        self._press = None
        return False

    def close(self):
        self._closed = True
        with contextlib.suppress(OSError):
            self._ready.unlink(missing_ok=True)
