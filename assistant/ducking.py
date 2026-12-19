# backtalk: talk to your Claude Code agent out loud.
# Copyright (C) 2026 Jared Rhodenizer
# Changes: Copyright (C) 2026 Project Maintainers
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published
# by the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program. If not, see <https://www.gnu.org/licenses/>.
#
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# The original author's notice is above (his-notice-kept: moved from backtalk/ducking.py).
# Changed 2026-12-19: Apple Music as well as Spotify, and Mac only.
"""Music ducking (macOS) — music dips while the voice talks.

Spotify and Apple Music, whichever is playing. Relative duck: if a
player is above THRESHOLD, drop it to max(THRESHOLD, current * PCT) while
the assistant speaks; restore after.
Quiet music is left alone. The restore is DEBOUNCED: the mouth goes
momentarily idle between streamed chunks, and bouncing the volume every
gap is seasickness — restore only after sustained silence. Never
launches a player; every call no-ops if it isn't running.
"""
import subprocess
import threading

THRESHOLD = 30
PCT = 0.60
RESTORE_DEBOUNCE_S = 0.5


def _osa(script: str, timeout: float = 2.0) -> str | None:
    try:
        r = subprocess.run(["/usr/bin/osascript", "-e", script],
                           capture_output=True, text=True, timeout=timeout)
        return r.stdout.strip()
    except Exception:
        return None


PLAYERS = ("Spotify", "Music")


def _volume(app: str) -> int | None:
    if _osa(f'application "{app}" is running') != "true":
        return None
    v = _osa(f'tell application "{app}" to get sound volume')
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _set_volume(app: str, level: int):
    _osa(f'tell application "{app}" to set sound volume to {int(level)}')


class Ducker:
    def __init__(self):
        self._lock = threading.Lock()
        self._original: dict[str, int] = {}
        self._timer: threading.Timer | None = None

    def speech_start(self):
        """Duck (once) when speech starts; cancel any pending restore."""
        with self._lock:
            if self._timer:
                self._timer.cancel()
                self._timer = None
            if self._original:
                return  # already ducked
            for app in PLAYERS:
                current = _volume(app)
                if current is None or current <= THRESHOLD:
                    continue
                target = max(THRESHOLD, int(current * PCT))
                if target >= current:
                    continue
                self._original[app] = current
                _set_volume(app, target)

    def speech_end(self, debounce: float = RESTORE_DEBOUNCE_S):
        """Schedule a debounced restore; resumed speech cancels it."""
        with self._lock:
            if not self._original:
                return
            if self._timer:
                self._timer.cancel()
            self._timer = threading.Timer(debounce, self._restore)
            self._timer.daemon = True
            self._timer.start()

    def _restore(self):
        with self._lock:
            for app, level in self._original.items():
                _set_volume(app, level)
            self._original = {}
            self._timer = None

    def restore_now(self):
        """Synchronous restore for shutdown paths — the debounce timer is
        a daemon thread and dies with the process, which otherwise leaves
        the music stuck quiet after you hang up. Call before any exit."""
        with self._lock:
            if self._timer:
                self._timer.cancel()
                self._timer = None
        self._restore()
