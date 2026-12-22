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
# The original author's notice is above (his-notice-kept: moved from backtalk/ears.py).
# Changed 2026-12-19: Apple silicon Macs only, on one engine; silence and
# runaway repeats are caught; a held key can be held for five minutes.
# Changed 2026-12-21: Whisper's files are checked, and read from this Mac.
# Changed 2026-12-22: it makes out what a phone recorded too, after whoever is
# at the Mac.
"""The ears: the microphone, and Whisper turning what it hears into words, all
on this Mac.

record_held() is hold-to-talk: the key says when somebody is talking.
Ears.listen_once() is the open microphone: it waits for about a tenth of a
second of speech, and takes it as finished after half a second of quiet.
"""
import re
import threading
import time

import numpy as np
import sounddevice as sd
import webrtcvad

from assistant import audio_guard, models
from assistant.config import CFG
from assistant.vlog import log

RATE = 16000
FRAME_MS = 30
FRAME_LEN = RATE * FRAME_MS // 1000
OPEN_FRAMES = 4                               # about 120 ms of speech to start
MAX_UTTER_S = 30
# For a release that got lost. Letting go is what ends a turn.
HOLD_BACKSTOP_S = 300.0

_model = None
_model_lock = threading.Lock()
_missing_mic = ""                             # the one already logged as missing
_no_mic_said = False


# ---- the microphone ------------------------------------------------------------------------

def _mic_index():
    """Which device `mic_device` names, or None for the Mac's own choice.

    Looked up again for every recording, because the numbers move whenever
    something connects. The exact name wins, then the first one that contains
    it."""
    global _missing_mic
    want = CFG["mic_device"].strip()
    if not want:
        return None
    try:
        mics = [(i, d["name"]) for i, d in enumerate(sd.query_devices()) if d.get("max_input_channels", 0) > 0]
    except Exception as e:
        log(f"[ears] can't list the microphones ({type(e).__name__}), so it's the Mac's own choice")
        return None
    for match in (lambda n: n == want, lambda n: want.lower() in n.lower()):
        for i, name in mics:
            if match(name):
                _missing_mic = ""
                return i
    if _missing_mic != want:                  # once each time it goes, not once a press
        _missing_mic = want
        log(f"[ears] there's no microphone called {want!r}, so it's the Mac's own choice. "
            f"There is: {', '.join(n for _, n in mics) or 'none'}")
    return None


def _new_mic_stream():
    """The chosen microphone, or the Mac's own choice if that one won't open.

    If neither opens, the sound system may be holding a list of devices from
    before something was unplugged. Every recording would fail from then on,
    so it's restarted and tried once more."""
    opts = dict(samplerate=RATE, channels=1, dtype="int16", blocksize=FRAME_LEN)
    chosen = _mic_index()
    for device in dict.fromkeys((chosen, None)):
        try:
            return sd.InputStream(device=device, **opts)
        except Exception as e:
            log(f"[ears] the microphone wouldn't open ({type(e).__name__})")
    log("[ears] looking at the Mac's devices afresh"
        if audio_guard.restart() else "[ears] another recording is open, so trying once more as it is")
    return sd.InputStream(**opts)


def explain_audio_failure(exc) -> bool:
    """Says in plain words that there's no microphone to record from. True if
    that's what this was, so nobody needs the raw error.

    By its type, because its words change with how the microphone went. In
    full the first time and briefly after that: the same paragraph on every
    press is noise."""
    global _no_mic_said
    if not isinstance(exc, (sd.PortAudioError, audio_guard.Gone)):
        return False
    if _no_mic_said:
        log("[ears] still no working microphone")
        return True
    _no_mic_said = True
    log("[ears] NO WORKING MICROPHONE, so nothing can be heard. Plug one in and start again. If one is there, "
        "check System Settings, Privacy & Security, Microphone; with several, put part of the one you want in "
        f"mic_device. The sound system said: {exc}")
    return True


def check_microphone() -> bool:
    """Before the greeting, so nobody is told to talk to a Mac that can't hear."""
    try:
        sd.check_input_settings(device=_mic_index(), channels=1, samplerate=RATE, dtype="int16")
        return True
    except Exception as e:
        if not explain_audio_failure(e):
            log(f"[ears] couldn't check the microphone ({type(e).__name__})")
        return False


# ---- the words -----------------------------------------------------------------------------

def warm():
    """Loads Whisper, downloading it if the installer hasn't. Called at the start so
    the first thing said doesn't wait for it. The tenth of a second of silence
    is what makes it load."""
    global _model
    with _model_lock:
        if _model is None:
            import mlx_whisper
            name = models.listening(CFG["stt_model"], say=log)
            log(f"[ears] loading {CFG['stt_model']}")
            mlx_whisper.transcribe(np.zeros(RATE // 10, dtype=np.float32), path_or_hf_repo=name, language="en",
                                   verbose=None)
            _model = name
            log("[ears] ready")
    return _model


# On a recording that trails off into quiet, Whisper can get stuck saying its
# last words over and over. So a stretch that comes out too repetitive, or too
# unsure, is tried again a little more loosely, and no stretch is fed the words
# before it, which is how a loop carries on. Clear speech passes the first time.
DECODE = {"temperature": (0.0, 0.2, 0.4, 0.6), "compression_ratio_threshold": 2.4, "logprob_threshold": -1.0,
          "condition_on_previous_text": False}

# And whatever still gets through is collapsed here: a phrase said four times
# running, or one word eight times, since people do say "no no no no".
REPEATS_PHRASE, REPEATS_WORD, LONGEST_PHRASE = 4, 8, 40
_MARKS = re.compile(r"[^\w']+")


def collapse_repeats(text: str) -> tuple[str, int]:
    """(the text with each runaway repeat down to one, how many there were).
    The last copy stays, so the ending keeps its punctuation."""
    words, found, size = text.split(), 0, 1
    keys = [_MARKS.sub("", w.lower()) for w in words]
    while size <= LONGEST_PHRASE:
        need, i, before = REPEATS_WORD if size == 1 else REPEATS_PHRASE, 0, found
        while i + size * need <= len(keys):
            unit, copies = keys[i:i + size], 1
            while keys[i + copies * size:i + (copies + 1) * size] == unit:
                copies += 1
            if copies >= need and any(unit):
                del words[i:i + (copies - 1) * size], keys[i:i + (copies - 1) * size]
                found += 1
            i += 1
        size = 1 if found > before and size > 1 else size + 1       # taking one out can line up another
    return " ".join(words), found


# With nobody talking, Whisper can still come back sure it heard "you" or
# "Thank you." So a recording with no sound in it never reaches it; a piece it
# scores as almost certainly not speech is dropped; and one it only leans that
# way on is dropped if it's one of the phrases it makes up. A quiet real "yes"
# can score as high as the middle band, which is why there are two levels.
FLAT_PEAK = 64                                # about 54 dB under the loudest it can record
NOT_SPEECH, MAYBE_NOT = 0.8, 0.6
MADE_UP = re.compile(r"(?:you|thankyou|thanks|thankyousomuch|bye|thanksforwatching|thankyouforwatching)*")
_NOISES = re.compile(r"[\[(][^\])\d]*[\])]")  # how it writes a cough or a blank, but not (555)


def is_flat(pcm: np.ndarray) -> bool:
    return pcm.size == 0 or int(np.abs(pcm.astype(np.int32)).max()) <= FLAT_PEAK


def is_speech(text: str, no_speech: float) -> bool:
    if no_speech >= NOT_SPEECH:
        return False
    return no_speech < MAYBE_NOT or not MADE_UP.fullmatch(re.sub(r"[\W_]+", "", text.lower()))


def transcribe(pcm: np.ndarray, phone: bool = False) -> str:
    """The words in a recording (whole numbers, one channel, 16 kHz), or "" for
    silence. The log gets counts, never the words. A `phone`'s waits while
    there's one from the Mac to do."""
    seconds = len(pcm) / RATE
    if is_flat(pcm):
        log(f"[ears] {seconds:.1f} s with no sound in it")
        return ""
    import mlx_whisper
    model = warm()
    with models.LISTENING_TURNS.one(phone):
        heard = mlx_whisper.transcribe(
            pcm.astype(np.float32) / 32768.0, path_or_hf_repo=model, verbose=None,
            language="en" if CFG["stt_model"].endswith(".en") else None, **DECODE)
    pieces = [(_NOISES.sub("", s.get("text", "")), float(s.get("no_speech_prob") or 0.0)) for s in heard.get("segments") or []]
    kept = [t for t, score in pieces if is_speech(t, score)]
    if len(kept) < len(pieces):
        log(f"[ears] dropped {len(pieces) - len(kept)} of {len(pieces)} pieces as not speech ({seconds:.1f} s)")
    text, repeats = collapse_repeats("".join(kept).strip())
    if repeats:
        log(f"[ears] collapsed {repeats} runaway repeats ({seconds:.0f} s)")
    return text if re.search(r"[^\W_]", text) else ""


# ---- listening -----------------------------------------------------------------------------

class Ears:
    def __init__(self, aggressiveness: int = 2, silence_ms: int = 480):
        self.vad = webrtcvad.Vad(aggressiveness)
        self.silence_frames = silence_ms // FRAME_MS

    def listen_once(self, gate=None, timeout_s: float | None = None, abort=None) -> str | None:
        """Waits for somebody to say one thing and returns it, or None.

        While `gate()` is true nothing is listened to, so it can't hear itself
        talk. `abort()` is asked every frame, so switching to the talk key
        closes the microphone at once."""
        frames, before = [], []               # `before` keeps the first syllable
        speaking = False
        run = quiet = spoken = 0
        waited = 0.0
        with audio_guard.microphone(_new_mic_stream) as stream:
            while True:
                block = audio_guard.read(stream, FRAME_LEN)
                waited += FRAME_MS / 1000
                if abort and abort():
                    return None
                if audio_guard.wanted() and not speaking:
                    return None               # the speakers changed; whoever called listens again
                if timeout_s and waited > timeout_s and not speaking:
                    return None
                if gate and gate():
                    frames, before, speaking = [], [], False
                    run = quiet = spoken = 0
                    continue
                mono = block[:, 0].copy()
                talk = self.vad.is_speech(mono.tobytes(), RATE)
                if not speaking:
                    before = [*before, mono][-8:]
                    run = run + 1 if talk else 0
                    if run >= OPEN_FRAMES:
                        speaking, frames, spoken, quiet = True, before, run, 0
                    continue
                frames.append(mono)
                spoken += talk
                quiet = 0 if talk else quiet + 1
                if quiet >= self.silence_frames or len(frames) * FRAME_MS / 1000 > MAX_UTTER_S:
                    if spoken >= 8:           # under a quarter second is a knock, not a sentence
                        break
                    frames, before, speaking = [], [], False
                    run = quiet = spoken = 0
        return transcribe(np.concatenate(frames))


def record_held(is_held, max_s: float = HOLD_BACKSTOP_S, min_s: float = 0.25) -> str | None:
    """Records for as long as is_held() says so and returns the words, or None
    for a press too short to be meant."""
    frames, pressed = [], time.monotonic()    # opening the microphone can take a moment
    with audio_guard.microphone(_new_mic_stream) as stream:
        while is_held():
            if len(frames) * FRAME_MS / 1000 >= max_s:
                log(f"[ears] held past {max_s / 60:g} minutes, so it stopped there")
                break
            frames.append(audio_guard.read(stream, FRAME_LEN)[:, 0].copy())
        held = max(len(frames) * FRAME_MS / 1000, time.monotonic() - pressed)
        for _ in range(6):                    # the end of the last word comes after letting go
            frames.append(audio_guard.read(stream, FRAME_LEN)[:, 0].copy())
    if held < min_s:
        log(f"[ears] a press of {held:.2f} s, too short to be meant")
        return None
    return transcribe(np.concatenate(frames))
