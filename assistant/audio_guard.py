# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Keeps listening and speaking from pulling the sound system out from under
each other.

The sound library (PortAudio) learns the Mac's devices once, when it starts. To
notice new ones it has to be restarted, and that frees every open stream. Using
one after that can crash the program. So every open, close, read and write
takes LOCK, an open microphone is counted, the restart waits for another time
while one is open, and `starts` says which start a stream belongs to.

A device that's unplugged can leave a read or a write waiting for good. So both
only ever move what's ready, and give up with Gone after GIVE_UP_S.
"""
import contextlib
import threading
import time

import sounddevice as sd

GIVE_UP_S = 2.0
LOCK = threading.RLock()
starts = 0
_mics = 0
_wanted = False


class Gone(OSError):
    """The device stopped answering, or the sound system restarted."""


@contextlib.contextmanager
def microphone(opened):
    """The stream `opened()` gives, running, for a `with` block."""
    global _mics
    with LOCK:
        stream = opened()
        try:
            stream.start()
        except Exception:
            stream.close(ignore_errors=True)
            raise
        _mics += 1
    try:
        yield stream
    finally:
        with LOCK:
            _mics -= 1
            stream.abort(ignore_errors=True)  # stop() would wait for a device that may be gone
            stream.close(ignore_errors=True)


def restart(wait_s: float = 0.0) -> bool:
    """Looks at the Mac's devices afresh. False, and nothing done, while a
    microphone is open. With `wait_s`, an open microphone that's only waiting
    for somebody to speak is asked to close (see `wanted`)."""
    global starts, _wanted
    end = time.monotonic() + wait_s
    while True:
        with LOCK:
            if not _mics:
                _wanted = False
                with contextlib.suppress(Exception):
                    sd._terminate()           # already stopped is fine
                starts += 1
                sd._initialize()
                return True
            _wanted = wait_s > 0 and time.monotonic() < end
            if not _wanted:
                return False
        time.sleep(0.01)


def wanted() -> bool:
    """Whether a listening microphone should close so that can happen."""
    return _wanted


def read(stream, frames: int):
    """That many frames from a microphone."""
    end = time.monotonic() + GIVE_UP_S
    while True:
        with LOCK:
            if stream.read_available >= frames:
                return stream.read(frames)[0]
        if time.monotonic() > end:
            raise Gone("the microphone stopped answering")
        time.sleep(0.005)


def write(stream, pcm, start: int) -> None:
    """All of this to a speaker opened in that start of the sound system."""
    end = time.monotonic() + GIVE_UP_S
    while len(pcm):
        with LOCK:
            if start != starts:
                raise Gone("the sound system restarted")
            ready = min(stream.write_available, len(pcm))
            if ready > 0:
                stream.write(pcm[:ready])
        if ready > 0:
            pcm, end = pcm[ready:], time.monotonic() + GIVE_UP_S
        elif time.monotonic() > end:
            raise Gone("the speaker stopped answering")
        else:
            time.sleep(0.005)
