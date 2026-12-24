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
# The original author's notice is above (his-notice-kept: moved from backtalk/mouth.py).
# Changed 2026-12-19: Mac only, with the voice's own pronouncing library; a
# reply can be paused; an interruption can't be undone by a sentence already on
# its way; and it looks for new speakers before each reply.
# Changed 2026-12-21: it keeps the last thing it said, to say again, and can be
# muted. The voice's files are checked, and read from this Mac.
# Changed 2026-12-22: it can say something in another of its voices, for setup,
# and in one of ElevenLabs's before that's switched on. ffmpeg is the one setup
# brought, never whichever is found on this Mac. It makes the sound for a
# phone's answers too, a piece at a time, after whoever is at the Mac.
"""The mouth: turns text into speech a sentence at a time and plays it.

The voice is Kokoro, on this Mac. With an ElevenLabs account switched on it's
theirs, and Kokoro takes over whenever that fails: the voice gets plainer, it
never goes silent.

A sentence plays while the next is still being made, and can be cut off in the
middle of a word, within about a tenth of a second.

The words of the last thing it said are kept, in memory only, so they can be
said again. Muted, it goes through a reply without making a sound, or asking
anybody else's service to: the words are kept, so once it isn't muted they can
still be heard.

HARD-WON AUDIO LAW #1: one output stream, kept open and used for every
sentence. A new one each time gives a click or a beat of silence on plenty of
setups (USB, Bluetooth, mixers that latch on late). Don't "simplify" this away.

HARD-WON AUDIO LAW #2: have three quarters of a second of sound ready before
starting, so a slower Mac never runs dry in the middle of a word.
"""
import itertools
import os
import queue
import re
import select
import shutil
import subprocess
import tempfile
import threading
import time

import numpy as np
import sounddevice as sd

from assistant import audio_guard, credentials, models, signals
from assistant.config import CFG
from assistant.ducking import Ducker
from assistant.spoken_text import for_speech
from assistant.vlog import log

KOKORO_RATE = 24000
EL_RATE = 44100
EL_WAIT_S = 5                                 # for its next bit of sound
EL_REST_S = 5 * 60                            # after a failure, before trying it again
PAUSE_MAX_S = 5 * 60                          # a reply paused this long is dropped
_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+")
_ESPEAK = "libespeak-ng.dylib"

_el_resting_until = 0.0
_model = None
_pipes: dict = {}                             # one for each accent, by its letter
_pipe_lock = threading.Lock()


def split_sentences(text: str) -> list[str]:
    return [p.strip() for p in _SENTENCE_RE.split(text.strip()) if p.strip()]


# ---- the voice on this Mac -----------------------------------------------------------------

def _sweep_old_copies():
    """The pronouncing library is copied to a new temporary folder each time it
    loads, and a program that's stopped rather than finished leaves its copies
    behind. Clears the ones from earlier runs. Only a folder holding that one
    file and nothing else counts. One still in use is safe: a library that's
    already loaded stays loaded."""
    root = tempfile.gettempdir()
    try:
        names = os.listdir(root)
    except OSError:
        return
    swept = 0
    for name in names:
        path = os.path.join(root, name)
        try:
            if os.path.isdir(path) and not os.path.islink(path) and os.listdir(path) == [_ESPEAK]:
                shutil.rmtree(path)
                swept += 1
        except OSError:
            pass                              # somebody else's. Leaving it is right.
    if swept:
        log(f"[mouth] cleared {swept} old copies of the pronouncing library")


def warm(voice: str = ""):
    """Loads the voice, downloading it if the installer hasn't. The first letter
    of its name picks the accent: a American, b British."""
    global _model
    voice = voice or CFG["voice"] or models.DEFAULT_VOICE
    with _pipe_lock:
        if voice[0] not in _pipes:
            from kokoro import KModel, KPipeline
            log(f"[mouth] loading the voice {voice}")
            if _model is None:
                _sweep_old_copies()
                settings, model = models.speaking(say=log)
                _model = KModel(repo_id=models.VOICE_REPO, config=settings, model=model).eval()
            _pipes[voice[0]] = KPipeline(lang_code=voice[0], repo_id=models.VOICE_REPO, model=_model)
            log("[mouth] ready")
        return _pipes[voice[0]]


def stream_kokoro(text: str, voice: str = "", phone: bool = False):
    """`voice`: another one than the settings name. Each piece takes its turn
    with the model, the Mac's before a `phone`'s."""
    voice = voice or CFG["voice"]
    pieces = iter(warm(voice)(text, voice=models.voice(voice, say=log), speed=CFG["speed"]))
    while True:
        with models.SPEAKING_TURNS.one(phone):
            piece = next(pieces, None)
        if piece is None:
            return
        a = np.asarray(piece[2], dtype=np.float32)
        if a.size:
            yield (np.clip(a, -1.0, 1.0) * 32767).astype(np.int16)


# ---- ElevenLabs ----------------------------------------------------------------------------

def _elevenlabs_key() -> str:
    """"" when it isn't switched on and set up, or failed a moment ago."""
    el = CFG["elevenlabs"]
    if time.monotonic() < _el_resting_until or not (el["enabled"] and el["voice_id"] and models.ffmpeg().exists()):
        return ""
    try:
        return credentials.get("elevenlabs")
    except (OSError, ValueError) as e:
        log(f"[mouth] the ElevenLabs key can't be used ({type(e).__name__})")
        return ""


def stream_elevenlabs(text: str, key: str, stopped, voice_id: str = ""):
    """Their sound as it arrives, through ffmpeg, which evens it out.
    `voice_id`: another one than the settings name.

    Learned the expensive way: ask for mp3_44100_128 (raw sound that good needs
    a dearer plan), the flash model, stability 0.5 and similarity 0.75. The
    multilingual model for English, or any style above 0, sounds slow and dull."""
    import httpx
    el = CFG["elevenlabs"]
    ffmpeg = subprocess.Popen(
        [str(models.ffmpeg()), "-loglevel", "quiet", "-i", "pipe:0", "-af", el["master"], "-f", "s16le", "-ar", str(EL_RATE),
         "-ac", "1", "pipe:1"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    failed = []

    def feed():
        try:
            with httpx.stream("POST", f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id or el['voice_id']}/stream",
                              params={"output_format": "mp3_44100_128"}, headers={"xi-api-key": key},
                              json={"text": text, "model_id": el["model"],
                                    "voice_settings": {"stability": 0.5, "similarity_boost": 0.75}},
                              timeout=EL_WAIT_S) as r:
                r.raise_for_status()
                for chunk in r.iter_bytes(chunk_size=4096):
                    ffmpeg.stdin.write(chunk)
        except Exception as e:
            failed.append(e)
        finally:
            try:
                ffmpeg.stdin.close()
            except OSError:
                pass

    threading.Thread(target=feed, daemon=True).start()
    left, heard, end = b"", False, time.monotonic() + EL_WAIT_S
    try:
        while not stopped():
            if not select.select([ffmpeg.stdout], [], [], 0.05)[0]:
                if time.monotonic() > end:
                    failed.append(TimeoutError())
                    break
                continue
            data = os.read(ffmpeg.stdout.fileno(), 8820)
            if not data:
                break
            data, end = left + data, time.monotonic() + EL_WAIT_S
            whole = len(data) // 2 * 2
            left = data[whole:]
            if whole:
                heard = True
                yield np.frombuffer(data[:whole], dtype=np.int16)
    finally:
        ffmpeg.kill()                         # cut off in the middle, or finished already
        ffmpeg.wait()
        ffmpeg.stdout.close()
    if not heard and not stopped():
        raise failed[0] if failed else RuntimeError("no sound came back")
    if failed and not stopped():
        log(f"[mouth] ElevenLabs stopped part way through ({type(failed[0]).__name__})")


def synth_stream(text: str, stopped=lambda: False, phone: bool = False, private: bool = False):
    """(sample rate, sound) pieces for one stretch of text, as they're made. All
    at one rate: Kokoro takes over only if ElevenLabs sent nothing at all. Once
    `stopped()` says so, nobody is waiting for it any more. Nothing is played
    here: a `phone`'s is sent to it (phone_turns.py). What's `private` (where
    somebody is) is always said by the voice on this Mac, and never sent out."""
    global _el_resting_until
    text = for_speech(text)
    if not re.search(r"\w", text):
        return
    key = "" if private else _elevenlabs_key()
    if key:
        try:
            for pcm in stream_elevenlabs(text, key, stopped):
                yield EL_RATE, pcm
            return
        except Exception as e:
            _el_resting_until = time.monotonic() + EL_REST_S
            log(f"[mouth] ElevenLabs failed ({type(e).__name__}), so it's the voice on this Mac for a while")
    for pcm in stream_kokoro(text, phone=phone):
        yield KOKORO_RATE, pcm


# ---- playing it ----------------------------------------------------------------------------

class Mouth:
    """Say a reply with say(), or piece by piece with say_chunk() and then
    end_reply(). Until end_reply(), a gap means there's more coming."""

    def __init__(self):
        self._q: queue.Queue = queue.Queue()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        # Goes up with every interruption. Each piece carries the count from
        # when it was queued, so one already on its way when somebody
        # interrupts can't switch the sound back on.
        self._cuts = 0
        self._waiting = 0                     # queued or playing
        self._speaking = threading.Event()    # in the middle of a reply
        self._paused = threading.Event()
        self._paused_at = 0.0
        self._out: sd.OutputStream | None = None       # only the worker touches it (audio law #1)
        self._out_rate = self._out_start = 0
        self._lost = False                    # the speaker went; look for another
        self._aloud = False                   # this reply has been heard; only the worker touches it
        self._muted = False
        self._kept: list[str] = []            # the last thing said, or the one being said
        self._kept_whole = True               # it's all there, so the next words begin another
        self.ducker = Ducker()                # public: the music dips for the person talking too
        threading.Thread(target=self._run, daemon=True).start()

    @property
    def speaking(self) -> bool:
        return self._speaking.is_set()

    @property
    def paused(self) -> bool:
        return self._paused.is_set()

    @property
    def muted(self) -> bool:
        return self._muted

    def mute(self, on: bool):
        """Silent from now, within about a tenth of a second. Switched back
        partway through a reply, it's heard from the next stretch on."""
        self._muted = bool(on)

    @property
    def can_replay(self) -> bool:
        return bool(self._kept) and not self._muted

    def replay(self) -> bool:
        """Says the last thing again, from its start, instead of whatever's
        being said now. False if there's nothing to say or it's muted. The
        screen isn't asked to do anything a second time."""
        with self._lock:
            again = list(self._kept)
        if not again or self._muted:
            return False
        self.shut_up()
        for text in again:
            self.say_chunk(text)
        self.end_reply()
        return True

    def _queue(self, text, directions=None):
        self._waiting += 1
        self._q.put((text, directions, self._cuts))

    def say(self, text: str):
        for s in split_sentences(text):
            self.say_chunk(s)
        self.end_reply()

    def say_aside(self, text: str):
        """Said, but not kept: "say that again" still means what came before it."""
        with self._lock:
            for s in split_sentences(text):
                self._queue(s)
            self._queue(None)

    def say_chunk(self, text: str, directions=None):
        """One stretch said in one go: a few sentences together sound livelier
        than each on its own. `directions` are for the screen, and reach it as
        this stretch starts to be heard."""
        text = text.strip()
        if text:
            with self._lock:
                if self._kept_whole:
                    self._kept, self._kept_whole = [], False
                self._kept.append(text)
                self._queue(text, directions)

    def end_reply(self):
        with self._lock:
            self._kept_whole = True
            self._queue(None)

    def pause(self) -> bool:
        """Holds the reply where it is. False if there isn't one."""
        with self._lock:
            if not self._speaking.is_set() or self._stop.is_set():
                return False
            self._paused_at = time.monotonic()
            self._paused.set()
            return True

    def resume(self) -> bool:
        was = self._paused.is_set()
        self._paused.clear()
        return was

    def shut_up(self):
        """Somebody interrupted: stop now, and forget what was coming. What the
        screen shows next is up to whoever interrupted."""
        with self._lock:
            self._cuts += 1
            self._stop.set()
            self._paused.clear()
            self._kept_whole = True
            self._queue(None)                 # so the reply ends even in a gap

    def shutdown(self):
        """On the way out. The music comes back now, not in a moment: the
        timer that would do it ends with the program."""
        self.shut_up()
        self.ducker.restore_now()

    def wait_done(self, timeout: float | None = None) -> bool:
        """Until everything queued has been said. False if it ran out of time."""
        end = None if timeout is None else time.monotonic() + timeout
        while self._waiting:
            if end is not None and time.monotonic() > end:
                return False
            time.sleep(0.05)
        return True

    def _run(self):
        while True:
            text, directions, cuts = self._q.get()
            try:
                if text is None:
                    self._finish(cuts)
                elif self._clear_the_way(cuts):
                    if self._start(cuts):
                        self._play(text, directions)
                        if self._muted and not self._stop.is_set():
                            self._hush()
                    elif not self._stop.is_set():
                        signals.direction(directions)      # muted: the screen still does its part
            except Exception as e:            # its words could quote the reply, so only its kind
                log(f"[mouth] couldn't say that ({type(e).__name__})")
                self._drop_out()
                self._lost = True
            with self._lock:
                self._waiting -= 1

    def _clear_the_way(self, cuts: int) -> bool:
        """False if somebody interrupted since this was queued."""
        with self._lock:
            if cuts != self._cuts:
                return False
            self._stop.clear()
            return True

    def _start(self, cuts: int) -> bool:
        """Whether it's to be heard. The speakers may have changed since the
        last reply, so it looks, once a reply and not once a sentence."""
        muted = self._muted
        if not muted and (self._lost or not self._aloud):
            audio_guard.restart(wait_s=1.0 if self._lost else 0.0)
            self._lost = False
        with self._lock:
            if cuts != self._cuts:            # that took a moment
                return False
            self._speaking.set()
        signals.static_stop()
        if muted:
            self._hush()
            return False
        self._aloud = True
        self.ducker.speech_start()
        signals.set_state("speaking")
        return True

    def _hush(self):
        """It was muted partway through a reply that isn't over: the music
        comes back, and the screen stops saying it's speaking."""
        if self._aloud:
            self._aloud = False
            self.ducker.speech_end()
            signals.set_state("thinking")

    def _finish(self, cuts: int):
        with self._lock:
            if not self._speaking.is_set() or cuts != self._cuts:
                return
            interrupted, aloud = self._stop.is_set(), self._aloud
            self._speaking.clear()
            self._paused.clear()
            self._aloud = False
        if not interrupted:
            signals.reply_done()
            signals.set_state("idle")
        if not aloud:
            return
        self.ducker.speech_end()
        if self._alive() and not interrupted:     # pushes the last word out of the speaker's own buffer
            self._write(self._out, np.zeros(self._out_rate // 4, dtype=np.int16))

    def _alive(self) -> bool:
        return self._out is not None and self._out_start == audio_guard.starts

    def _get_out(self, rate: int) -> sd.OutputStream:
        """The one stream. Opened again only when the sample rate changes, or
        the sound system was restarted: the ears do that too, to find a
        microphone."""
        with audio_guard.LOCK:
            if self._alive() and self._out_rate == rate and self._out.active:
                return self._out
            self._drop_out()
            self._out = sd.OutputStream(samplerate=rate, channels=1, dtype="int16")
            self._out_rate, self._out_start = rate, audio_guard.starts
            self._out.start()
            return self._out

    def _drop_out(self):
        """Forgets the stream; the next sentence opens a new one. One from
        before a restart is already closed, and mustn't be touched."""
        with audio_guard.LOCK:
            if self._alive():
                try:
                    self._out.close(ignore_errors=True)
                except Exception:
                    pass
            self._out = None

    def _write(self, out, pcm):
        audio_guard.write(out, pcm, self._out_start)

    def _held(self, out, block: int) -> bool:
        """Plays silence while it's paused, because the stream never stops
        (audio law #1). False if the reply is over."""
        while self._paused.is_set() and not self._stop.is_set():
            if time.monotonic() - self._paused_at > PAUSE_MAX_S:
                log("[mouth] paused for too long, so dropping the reply")
                self.shut_up()
                signals.set_state("idle")
            else:
                self._write(out, np.zeros(block, dtype=np.int16))
        return not self._stop.is_set()

    def _quiet(self) -> bool:
        return self._stop.is_set() or self._muted

    def _play(self, text: str, directions, block: int = 2205, ready_s: float = 0.75):
        sound = synth_stream(text, self._quiet)
        ahead, banked, rate = [], 0, 0
        for rate, pcm in sound:
            ahead.append(pcm)
            banked += len(pcm)
            if banked >= rate * ready_s or self._quiet():    # audio law #2
                break
        muted = self._muted                   # just now, so nobody hears it start
        if self._stop.is_set() or not (ahead or muted):
            return
        if not muted:
            out = self._get_out(rate)
        signals.direction(directions)
        if muted:
            return
        for pcm in itertools.chain(ahead, (p for _, p in sound)):
            for i in range(0, len(pcm), block):
                if not self._held(out, block):
                    break
                self._write(out, pcm[i:i + block])
                if self._quiet():             # it may have come during that
                    break
                signals.feed_waveform(pcm[i:i + block])
            if self._quiet():                 # a beat of silence, and the stream stays open
                self._write(out, np.zeros(3 * block, dtype=np.int16))
                return
