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
# The original author's notice is above (his-notice-kept: moved from backtalk/signals.py).
# Changed 2026-12-19: the files moved into the assistant's own owner-only
# folder and each is swapped in whole; the jobs list and the recent
# conversation were added, and links to other programs taken out.
# Changed 2026-12-20: the recent conversation is blanked like the
# conversation itself, so a password said aloud isn't kept for the screen.
# Changed 2026-12-21: a start clears the talk button's own files too, and the
# screen is told which of its buttons would do anything.
# Changed 2026-12-22: the plan's meters say when they were read, and how many
# messages nobody has read is left for the menu bar.
"""The signal bus: small files the Mac's screen watches.

The voice leaves notes and the screen reads them, so either can stop and start
without the other. They're in state/ in the assistant's own folder, beside the
two the talk button has (click_talk.py) and what the orb's buttons ask for
(orb_controls.py):

  voice_state     idle, listening, thinking or speaking
  waveform.json   {ts, samples: [64 numbers]} while sound plays
  thinking_pid    there while the thinking sound plays
  direction.json  {ts, directions} what the reply asked the screen to do
  reply_done.json {ts} a whole reply has been said
  plan_use.json   {window: {utilization, resets_at}, "at"}, only with show_usage
                  on; "at" is when that was read
  unread.json     {n} how many of the Mac's Messages nobody has read. The
                  count only, never a word of one
  pictures.json   the pictures that are up (orb_controls.py)
  jobs.json       {items: [{id, description, status}]} the background jobs
                  the Mac's own line has open
  said.json       {entries: [{from_assistant, text, ts}]} the last few lines
  controls.json   {voice, muted, stop, replay, asking}: whether there's a voice,
                  whether it's muted, whether Stop and Replay would do
                  anything, and whether it's waiting for a yes or a no
  setup.json      what setup's window is asking, while it's open. Left by the
                  window's own program (setup_window.py), for the assistant to
                  read, so it can say what a question means

Nothing here ever raises: the screen must never be able to stop the voice.
"""
import json
import os
import subprocess
import threading
import time

import numpy as np

from assistant import json_state, private_logs, secret_shapes
from assistant.config import CFG
from assistant.vlog import log

SAID_KEPT = 30
SAID_MOST = 20_000                            # characters a line, like the conversation's
WAVE_EVERY_S = 1.0 / 15                       # plenty for a screen to draw from
_lock = threading.Lock()
_last_wave = 0.0
_plan: dict = {}
_sound: subprocess.Popen | None = None
_trouble = False


def folder():
    return private_logs.HOME / "state"


def _put(name: str, text: str) -> bool:
    """Swapped in whole, so the screen never reads half of one. Not forced onto
    the disk: these are worth nothing after a restart. False if it couldn't be."""
    global _trouble
    tmp = None
    try:
        path = private_logs.owner_only(folder()) / name
        tmp = path.with_name(f".{name}.{os.urandom(4).hex()}")
        with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
        _trouble = False
        return True
    except (OSError, ValueError) as e:
        if not _trouble:                      # once, not fifteen times a second
            _trouble = True
            log(f"[signals] the screen can't be told anything ({type(e).__name__})")
        try:
            if tmp:
                tmp.unlink(missing_ok=True)
        except OSError:
            pass
        return False


def _put_json(name: str, data) -> bool:
    try:
        return _put(name, json.dumps(data))
    except (TypeError, ValueError):
        return False


def set_state(name: str):
    _put("voice_state", name)


def feed_waveform(pcm: np.ndarray):
    """One block of what's playing, cut down to 64 points.

    Also says "speaking" again each time: this only runs while there's sound,
    so if anything else writes over the state mid-speech it's right again
    within a tenth of a second."""
    global _last_wave
    now = time.time()
    if pcm.size == 0 or now - _last_wave < WAVE_EVERY_S:
        return
    _last_wave = now
    at = np.linspace(0, pcm.size - 1, 64).astype(int)
    _put_json("waveform.json", {"ts": now, "samples": pcm[at].astype(float).tolist()})
    set_state("speaking")


def direction(items):
    """What the reply asked the screen to do, left as the sound carrying it
    starts. The timing is the point: a screen change lands on the spoken word
    rather than seconds before it, when the words were written."""
    if items:
        _put_json("direction.json", {"ts": time.time(), "directions": list(items)})


def reply_done():
    """The whole reply has been said, right to the end. Not left when somebody
    interrupted it."""
    _put_json("reply_done.json", {"ts": time.time()})


def set_plan_use(window: str, utilization, resets_at, at: float | None = None):
    """How much of the Claude plan one window has used, 0 to 1, or None if it
    hasn't said. They come one at a time and the screen draws them together,
    with when they were read. Only called with show_usage on."""
    if window:
        with _lock:
            _plan[window] = {"utilization": utilization, "resets_at": resets_at}
            _plan["at"] = time.time() if at is None else at
            _put_json("plan_use.json", _plan)


def set_jobs(items: list[dict]) -> bool:
    """What's being worked on: a name and a status each, never a result. False
    if it couldn't be left."""
    return _put_json("jobs.json", {"items": [{k: i.get(k) for k in ("id", "description", "status")} for i in items]})


def set_unread(n: int) -> bool:
    """How many messages nobody has read, for the menu bar. False if it
    couldn't be left."""
    return _put_json("unread.json", {"n": int(n)})


def set_controls(now: dict) -> bool:
    """What the orb's buttons would do. False if it couldn't be left."""
    return _put_json("controls.json", {k: bool(now.get(k)) for k in ("voice", "muted", "stop", "replay", "asking")})


def add_said(from_assistant: bool, text: str):
    """One more line of the conversation, for the screen and the typing page to
    show. Blanked like the conversation itself (secret_shapes.said), so the
    screen never shows or keeps a password the conversation wouldn't."""
    text = secret_shapes.cut(str(text or "").strip(), SAID_MOST, spoken=True)
    if text.strip():
        with _lock:
            entries = recent_said(SAID_KEPT - 1)
            entries.append({"from_assistant": bool(from_assistant), "text": text, "ts": time.time()})
            _put_json("said.json", {"entries": entries})


def recent_said(limit: int = 8) -> list[dict]:
    """The last few lines, oldest first."""
    found = json_state.read(folder() / "said.json", {})
    entries = found.get("entries") if isinstance(found, dict) else None
    return entries[-limit:] if isinstance(entries, list) else []


def said_since(after: float) -> dict:
    """For the typing page: the lines said after `after` (a time from this
    clock), oldest first, what the voice is doing now, and the time now."""
    try:
        after = float(after)
    except (TypeError, ValueError):
        after = 0.0
    entries = [{"from_assistant": bool(e.get("from_assistant")), "text": str(e.get("text") or ""), "ts": e["ts"]}
               for e in recent_said(SAID_KEPT)
               if isinstance(e, dict) and isinstance(e.get("ts"), (int, float)) and e["ts"] > after]
    try:
        state = (folder() / "voice_state").read_text(encoding="utf-8").strip()[:20]
    except OSError:
        state = ""
    return {"now": time.time(), "state": state, "entries": entries}


def set_setup(now: dict | None) -> None:
    """What setup's window is asking, or None once it's closed. Closing only
    takes down its own: another may have been opened since."""
    if now is not None:
        _put_json("setup.json", {**now, "pid": os.getpid(), "at": time.time()})
        return
    try:
        if (setup_now() or {}).get("pid") in (None, os.getpid()):
            (folder() / "setup.json").unlink(missing_ok=True)
    except OSError:
        pass


def setup_now() -> dict | None:
    """What set_setup left, as long as the program that left it is still there."""
    got = json_state.read(folder() / "setup.json", None)
    pid = got.get("pid") if isinstance(got, dict) else None
    if not isinstance(pid, int) or pid <= 1 or not isinstance(got.get("at"), (int, float)):
        return None
    try:
        os.kill(pid, 0)                       # 0 asks whether it's there; it sends nothing
    except OSError:
        return None
    return got


def clear():
    """At the start: nothing from last time is still true. Setup's window may
    be open right through it, so what that says stays."""
    for name in ("waveform.json", "thinking_pid", "direction.json", "reply_done.json", "plan_use.json", "jobs.json",
                 "said.json", "talk.json", "talk_ready", "ask.json", "controls.json", "unread.json", "pictures.json",
                 "pictures_drawn.json", "pictures_closed.json"):
        try:
            (folder() / name).unlink(missing_ok=True)
        except OSError:
            pass
    set_state("idle")


def static_start():
    """The thinking sound, if one is set."""
    global _sound
    static_stop()
    sound = CFG["thinking_sound"]
    if not sound or not os.path.exists(sound):
        return
    try:
        _sound = subprocess.Popen(["/usr/bin/afplay", "-v", "0.35", sound],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        return
    _put("thinking_pid", str(_sound.pid))


def static_stop():
    global _sound
    playing, _sound = _sound, None
    if playing is not None:
        try:
            playing.terminate()
            playing.wait(timeout=1)
        except (OSError, subprocess.TimeoutExpired):
            pass
    try:
        (folder() / "thinking_pid").unlink(missing_ok=True)
    except OSError:
        pass
