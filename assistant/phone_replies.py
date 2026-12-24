# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What went back to a phone for each message, kept a day, so a phone that
lost its signal gets the rest and a message sent twice is only done once.

A phone gives each message an id of its own. The message is written down here
before anything is done with it, and its answer is added to as it's made:

  the same id again     gets the same answer, from its start. Never a second turn
  an answer cut short   is asked for again from the frame the phone got to
  the program stopped   in the middle: the answer says "lost". The message is
                        never done again by itself, since part of it may have
                        been; the person sends it again if they still want it

Only one that came to "nothing" or "busy" isn't kept, since nothing was done:
its id isn't found afterwards, and may be sent again.

An answer is a row of frames, numbered from 0. Each is one letter, four bytes
of length (the big end first) and that many bytes:

  J   a small JSON object. One of:
        {"heard": words}                  what the message was taken to say
        {"said": words, "n": n}           the next stretch of the answer
        {"said": words, "n": n, "private": true}    the same, and nobody keeps it: not
                                          this Mac, and not the phone. "heard" too
        {"sound": n, "rate": hertz}       the S frames after this are stretch n
        {"silent": n}                     no sound is coming for stretch n
        {"ask": {"id", "text", "seconds"}, "n": n}    a question for the person
        {"settled": id}                   that question isn't waiting any more
        {"muted": true or false}          answers come without or with sound from now
        {"hands_free": "off" or "paused"} the phone stops listening for the name
        {"unlock": true}                  that waits for the phone to be unlocked (POST /held)
        {"done": how}                     always the last one, and there's always one
  S   sound: whole numbers of two bytes, the small end first, one channel
  .   nothing, every quarter minute, to keep the line open. Not numbered

`how` is "answered", "stopped" (by the person, or a newer message), "nothing"
(there was nothing to hear, or to tell), "busy" (it was in the middle of
something), "trouble", "lost", or "gone" (kept no longer, though the words are
in the conversation).

Kept in the phone folder, which no line's tools can open and no backup takes.
A record is under a name made from the phone, its line, whose line that was
and the message's id, so no other phone's request ever finds it. Whatever
looks like a password is blanked before it's kept, and a stretch that had one
keeps no sound.

An answer given to a locked phone outside a conversation (handsfree.py) is
`private`: its frames stay in memory for two minutes, for a phone that lost
its signal, and only that it was dealt with is written down. One with where
somebody is in it (location_tool.py) goes the same way, all of it.
"""
from __future__ import annotations

import contextlib
import hashlib
import itertools
import json
import os
import re
import struct
import threading
import time
from collections.abc import Iterator
from pathlib import Path

from assistant import devices, json_state, private_logs, secret_shapes
from assistant.vlog import log

KEPT_S = 24 * 3600
MOST_KEPT = 300 * 1024 * 1024                 # of answers with their sound; past it the oldest lose theirs
MOST_MESSAGES = 5000                          # in a day; no new ones past it, since forgetting one could do it twice
PRIVATE_S = 120                               # how long a private answer is there to be asked for again
STILL_S = 15                                  # this long with nothing new, and a "." goes
FRESH_S = 120                                 # a message whose record was touched this lately is being worked on
WORKING = "working"
ANSWERED, STOPPED, NOTHING, BUSY, TROUBLE, LOST, GONE = (
    "answered", "stopped", "nothing", "busy", "trouble", "lost", "gone")
STILL = b".\0\0\0\0"
_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def folder() -> Path:
    return devices.folder() / "replies"


def message_id(said) -> str:
    """The id a phone gave a message (a UUID), as it's kept, or "" if it isn't one."""
    said = said.lower() if isinstance(said, str) else ""
    return said if _ID.fullmatch(said) else ""


def frame(letter: bytes, payload: bytes) -> bytes:
    return letter + struct.pack(">I", len(payload)) + payload


def _json(**what) -> bytes:
    return frame(b"J", json.dumps(what, ensure_ascii=False).encode())


def frames_in(raw: bytes) -> list[bytes]:
    """The frames in this. ValueError when it isn't whole frames."""
    out, at = [], 0
    while at < len(raw):
        if at + 5 > len(raw):
            raise ValueError("cut short")
        end = at + 5 + struct.unpack(">I", raw[at + 1:at + 5])[0]
        if raw[at:at + 1] not in (b"J", b"S") or end > len(raw):
            raise ValueError("not a frame")
        out.append(raw[at:end])
        at = end
    return out


def to_keep(frames: list[bytes]) -> list[bytes]:
    """The same frames with anything secret-looking blanked. A stretch that
    had any keeps its sound's frames, empty, so the numbers don't move."""
    out, hidden, now = [], set(), None
    for f in frames:
        if f[:1] == b"S":
            out.append(frame(b"S", b"") if now in hidden else f)
            continue
        was = json.loads(f[5:])
        if "sound" in was:
            now = was["sound"]
        kept = {k: secret_shapes.said(v) if k in ("heard", "said") else v for k, v in was.items()}
        if "ask" in was:
            kept["ask"] = {**was["ask"], "text": secret_shapes.said(was["ask"]["text"])}
        if kept != was and "n" in was:
            hidden.add(was["n"])
        out.append(_json(**kept))
    return out


class Reply:
    """One message's answer, while it's being made and after. Any thread."""

    def __init__(self, key: str, frames=(), done: str = "", keep=None, private: bool = False):
        self.key, self.done, self.private = key, done, private
        self.forget = False                   # something in it is written down nowhere, so none of it is
        self.over = 0.0                       # when it was finished
        self.then = None                      # called with how it ended, once
        self.order = 0                        # among the messages since the program started
        self.unwanted = False                 # stopped before its turn came
        self._frames, self._keep = list(frames), keep
        self._changed = threading.Condition()

    def add(self, **what) -> None:
        self._add(_json(**what))

    def sound(self, pcm: bytes) -> None:
        self._add(frame(b"S", pcm))

    def _add(self, f: bytes) -> None:
        with self._changed:
            if not self.done:                 # nothing comes after the last one
                self._frames.append(f)
                self._changed.notify_all()

    def finish(self, how: str) -> None:
        """The first to say how it ended is the one that counts."""
        with self._changed:
            if self.done:
                return
            self._frames.append(_json(done=how))
            self.done, self.over = how, time.monotonic()
            self._changed.notify_all()
        if self.then:
            self.then(how)
        if self._keep:
            self._keep(self)

    def frames(self) -> list[bytes]:
        with self._changed:
            return list(self._frames)

    def follow(self, start: int = 0, still_s: float = STILL_S) -> Iterator[bytes]:
        """Its frames from this one on, as they come, to the last."""
        at = max(0, start)
        while True:
            with self._changed:
                if at >= len(self._frames) and not self.done:
                    self._changed.wait(still_s)
                new, over = self._frames[at:], bool(self.done)
            yield from new
            at += len(new)
            if over:
                return
            if not new:
                yield STILL


class Replies:
    """All of them: the ones being made, and the day's in the folder."""

    def __init__(self):
        self._lock = threading.Lock()
        self._live: dict[str, Reply] = {}     # until how it ended is written down
        self._saving: dict[threading.Thread, str] = {}
        self._order = itertools.count(1)

    @staticmethod
    def _key(phone: devices.Phone, message: str) -> str:
        return hashlib.sha256("|".join((phone.id, phone.line, phone.person, phone.tier, message)).encode()).hexdigest()[:40]

    @staticmethod
    def _record(key: str) -> Path:
        return folder() / f"{key}.json"

    @staticmethod
    def _frames(key: str) -> Path:
        return folder() / f"{key}.bin"

    def begin(self, phone: devices.Phone, message: str, private: bool = False) -> tuple[Reply, bool]:
        """(the message's answer, whether the message is new). A new one is
        written down first. OSError when it can't be, or there are too many,
        and then nothing may be done with it."""
        key = self._key(phone, message)
        with self._lock:
            there = self._find(key)
            if there:
                return there, False
            if sum(f.suffix == ".json" for f in _files()) >= MOST_MESSAGES:
                raise OSError("too many messages today")
            json_state.write(self._record(key), {"state": WORKING})
            new = self._live[key] = Reply(key, keep=self._save_soon, private=private)
            new.order = next(self._order)
            return new, True

    def find(self, phone: devices.Phone, message: str) -> Reply | None:
        with self._lock:
            return self._find(self._key(phone, message))

    def _find(self, key: str) -> Reply | None:
        if key in self._live:
            return self._live[key]
        if not self._record(key).exists():
            return None
        said = json_state.read(self._record(key), {})
        how = said.get("state") if isinstance(said, dict) else None
        if how == WORKING or not isinstance(how, str):      # it was being answered when the program stopped
            return Reply(key, [_json(done=LOST)], LOST)
        try:
            return Reply(key, frames_in(self._frames(key).read_bytes()), how)
        except (OSError, ValueError):
            return Reply(key, [_json(done=GONE)], GONE)

    # ---- keeping them ------------------------------------------------------------------------------

    def _save_soon(self, reply: Reply) -> None:
        """On a thread of its own: an answer's sound can be big, and whoever
        finished it may be the thread the Mac's voice runs on."""
        t = threading.Thread(target=self._save, args=(reply,), name="phone-reply-kept", daemon=True)
        with self._lock:
            t.start()
            self._saving[t] = reply.key

    def _save(self, reply: Reply) -> None:
        kept = False
        try:
            if reply.private or reply.forget:
                json_state.write(self._record(reply.key), {"state": reply.done})
                if time.monotonic() - reply.over < PRIVATE_S:
                    return                    # touch() comes back to it until then
            elif reply.done in (NOTHING, BUSY):
                with self._lock:              # its id may be used again the moment it's gone
                    if self._live.get(reply.key) is reply:
                        self._record(reply.key).unlink(missing_ok=True)
                        del self._live[reply.key]
            else:
                try:
                    private_logs.write_bytes(self._frames(reply.key), b"".join(to_keep(reply.frames())))
                except (ValueError, KeyError, TypeError) as e:
                    log(f"[phone] an answer couldn't be kept ({type(e).__name__})")
                json_state.write(self._record(reply.key), {"state": reply.done})
            kept = True
        except OSError as e:                  # it's still here to be asked for, and touch() tries again
            log(f"[phone] an answer couldn't be written down yet ({type(e).__name__})")
        finally:
            with self._lock:
                if kept and self._live.get(reply.key) is reply:
                    del self._live[reply.key]
                self._saving.pop(threading.current_thread(), None)
        if kept:
            self.tidy()

    def settle(self, most_s: float = 5) -> None:
        """Waits for what's being kept, on the way out."""
        end = time.monotonic() + most_s
        with self._lock:
            left = list(self._saving)
        for t in left:
            t.join(max(0.0, end - time.monotonic()))

    def live(self) -> list[Reply]:
        with self._lock:
            return list(self._live.values())

    def touch(self) -> None:
        """So anyone looking can tell these are still being worked on. One that
        ended and couldn't be written down is tried again."""
        with self._lock:
            saving = set(self._saving.values())
        for reply in self.live():
            if reply.done:
                if reply.key not in saving:
                    self._save_soon(reply)
            else:
                with contextlib.suppress(OSError):
                    os.utime(self._record(reply.key))

    def tidy(self, now: float | None = None) -> None:
        """A day, and then they go; and past MOST_KEPT the oldest answers go sooner."""
        now = time.time() if now is None else now
        with self._lock:
            busy = set(self._live)
        big = []
        for f in _files():
            if f.stem in busy:
                continue
            with contextlib.suppress(OSError):
                st = f.stat()
                if now - st.st_mtime > KEPT_S:
                    f.unlink()
                elif f.suffix == ".bin":
                    big.append((st.st_mtime, st.st_size, f))
        total = 0
        for _, size, f in sorted(big, reverse=True):
            total += size
            if total > MOST_KEPT:
                with contextlib.suppress(OSError):
                    f.unlink()


def _files() -> list[Path]:
    try:
        return list(folder().iterdir())
    except FileNotFoundError:
        return []


def working(now: float | None = None) -> int:
    """How many phone messages are being answered right now, whichever program
    asks. OSError when it can't be told."""
    now = time.time() if now is None else now
    n = 0
    for f in _files():
        if f.suffix == ".json" and not f.name.startswith("."):
            with contextlib.suppress(FileNotFoundError):
                if now - f.stat().st_mtime <= FRESH_S:
                    said = json_state.read(f, {})
                    n += isinstance(said, dict) and said.get("state") == WORKING
    return n
