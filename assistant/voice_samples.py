# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The voices setup offers, and hearing one before picking it.

Three of the voice's own, each a different kind of voice (models.SAMPLES: they
come down with the install, checked like the rest). They're made here and
played here, by setup itself: speaking needs no leave from macOS.

It plays only for somebody who has just pressed Listen, and never while the orb
is muted.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Callable

import numpy as np
import sounddevice as sd

from assistant import audio_guard, models, mouth, orb_controls, permissions, setup_engine
from assistant.downloads import Failed


@dataclass(frozen=True)
class Voice:
    id: str                                   # the setting (config "voice")
    name: str
    says: str
    also: tuple[str, ...]                     # other ways to say it


VOICES = (Voice("bm_lewis", "Lewis", "A man's voice, British, low and unhurried. It's the one it starts with.", ("british",)),
          Voice("af_heart", "Heart", "A woman's voice, American, warm and clear.", ("woman",)),
          Voice("am_michael", "Michael", "A man's voice, American, easygoing.", ("american man",)))
NO_SPEAKER = "No speaker could be opened. Look at System Settings, Sound, Output."
MUTED = "The orb is muted, so nothing plays. Press Unmute on it, then Listen again."


def words(name: str) -> str:
    return (f"Hi, I'm {name}. It's going to rain around four, so take a coat. And the library books are due on Friday. "
            "Want me to remind you?")


def _sound(voice: str, text: str) -> np.ndarray:
    parts = [np.asarray(pcm) for pcm in mouth.stream_kokoro(text, voice)]
    return np.concatenate(parts) if parts else np.zeros(0, dtype=np.int16)


def to_the_speaker(pcm: np.ndarray, stopped: Callable[[], bool], rate: int = mouth.KOKORO_RATE) -> None:
    block = rate // 10
    with audio_guard.LOCK:
        audio_guard.restart()                 # the speakers may have changed since the last one
        start = audio_guard.starts
        out = sd.OutputStream(samplerate=rate, channels=1, dtype="int16")
        out.start()
    try:
        for i in range(0, len(pcm), block):
            if stopped():
                return
            permissions.playing()             # so an open microphone doesn't take it for somebody talking
            audio_guard.write(out, pcm[i:i + block], start)
        audio_guard.write(out, np.zeros(3 * block, dtype=np.int16), start)      # the last word, out of its buffer
    finally:
        with audio_guard.LOCK:
            out.close(ignore_errors=True)


def play(voice: str, text: str, stopped: Callable[[], bool] = lambda: False) -> None:
    """Says it once in that voice, until it's done or `stopped()`. Problem, in
    words for the owner, if it can't."""
    if orb_controls.was_muted():
        raise setup_engine.Problem(MUTED)
    try:
        pcm = _sound(voice, text)
        if len(pcm) and not stopped():
            to_the_speaker(pcm, stopped)
    except Failed as e:
        raise setup_engine.Problem(f"That voice isn't here yet: {e}.") from None
    except (sd.PortAudioError, audio_guard.Gone):
        raise setup_engine.Problem(NO_SPEAKER) from None


class Playing:
    """One of them, playing on its own thread so the window stays awake.
    `over` once it's done, and `trouble` if it couldn't be."""

    def __init__(self, play: Callable[[str, Callable[[], bool]], None], which: str):
        self.trouble = ""
        self._stop = threading.Event()
        self._play, self._which = play, which
        self._thread = threading.Thread(target=self._run, daemon=True, name="a-sample")
        self._thread.start()

    def _run(self) -> None:
        try:
            self._play(self._which, self._stop.is_set)
        except setup_engine.Problem as e:
            self.trouble = str(e)
        except Exception as e:
            self.trouble = f"That couldn't be played ({type(e).__name__})."

    @property
    def over(self) -> bool:
        return not self._thread.is_alive()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(3)
