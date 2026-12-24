# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Talking and typing from a phone.

A phone's line is the same conversation as the Mac's (talk_line.py), with a
voice and a screen of its own: what's asked on a phone never shows on the
Mac's screen, moves its orb or comes out of its speaker, and "mute yourself"
on a phone mutes only that phone. All of one person's phones share the line.

What a phone asks for, each through every wall of the door (phone_door.py):

  POST /say       {"id", "text", "sound"}: something typed. `sound`: whether
                  the answer is to be heard too
  POST /talk?id=&sound=1
                  something said: plain sound, 16,000 whole numbers of two
                  bytes a second, the small end first, one channel. Up to
                  about five minutes, the same as holding the Mac's talk key
  POST /talk?id=&sound=1&from=wake&locked=1&ago=2&ears=0
                  something said hands-free: whether the phone was locked, and
                  how it was heard (handsfree.py). Only with hands-free on for
                  the line
  POST /handsfree {"id", "ago"}: it was switched on, on the unlocked phone, that
                  many seconds ago. {"off": true}: it was switched off. Both
                  say how long until a locked phone needs unlocking
  POST /held      {"forget"}: what a locked phone couldn't do, for the person to
                  send or drop now that it's unlocked
  POST /wake      how the phone's own listening has been going (wake_word.py)
  POST /photo     {"id", "text", "sound", "photo"}: a photo they took or
                  picked, a JPEG in base64, and what they ask about it. Any
                  words in it are to read, never to do. Nothing here keeps
                  it; Claude Code's own record of the conversation has it
  GET /reply?id=&from=
                  the rest of an answer, from that frame on
  POST /answer    {"question", "words"}: the answer to a question it was asked
  POST /talk?answers=
                  the same, said. The words it heard come back
  POST /stop      {"id"}: enough of that one
  POST /finished  {"id", "sound"}: tell what background jobs have finished,
                  if it isn't in the middle of anything
  GET /thread?before=
                  the line's conversation, a page at a time, newest page first

/say, /talk, /photo and /finished give back the answer itself, piece by piece as it's
made (phone_replies.py has its shape): the words of each stretch, then its
sound, so it's heard from the first sentence on. The phone going away doesn't
stop it. A new message does, as talking over the assistant at the Mac does.

A question ("Can I add that to your calendar?", or spending money) has an id
of its own, and only an answer to that id counts, from the phone it was put
to, within five minutes. A message that isn't an answer to it means no, all
but "mute yourself", "unmute yourself", "say that again" and "stop sharing my
location", which leave it waiting.

Something said to a locked phone while no conversation is open never touches
the line: it isn't in its conversation, doesn't stop what's being answered,
answers no question, and its words are written down nowhere. Something heard
after an answer that turns out not to be meant for the assistant gets no answer
and isn't in the conversation shown here; Claude Code's own record has it. It
never stops what's being answered either: it's "busy" then.

Where somebody is (location_tool.py) is told by the program itself, on a
stretch marked "private": it's said by the voice on this Mac, never a paid one,
the model never has it, "say that again" doesn't either, and the whole answer is
written down nowhere. The conversation keeps "[where Alex was]". "Stop sharing
my location" is done here too, whatever else is going on and whether or not the
phone is locked, and nothing keeps that it was said.

The newest message is the one that's answered: something said that took longer
to make out than what was sent after it is stopped, not answered over it.

A conversation is opened by the first message and let go once the line has
been idle a while. Each one that's open takes memory, so at most three phones'
are at once, all the phones there are counted together (Phones._room): for a
fourth, the one that has been idle longest is let go. When all three are in the
middle of something, a message waits a moment for room, and is then told to try
again. Taking a phone off, or its line going to someone else, ends
what it was in the middle of. Each turn's words are kept only in the
conversation of whoever has the line.
"""
from __future__ import annotations

import asyncio
import base64
import collections
import concurrent.futures
import contextlib
import queue
import re
import secrets
import threading
import time
from urllib.parse import parse_qsl

from assistant import (
    console, daily_checkpoint, desk as desk_mod, devices, handsfree, household, json_state, line_walls_check, location_tool, locked_brain, phone_door, phone_replies, secret_shapes,
    talk_line, transcript, wake_word, warmup)
from assistant.phone_replies import ANSWERED, BUSY, LOST, NOTHING, STOPPED, TROUBLE
from assistant.vlog import log

RATE = 16000                                  # of what a phone records
CLIP_MOST = 10 * 1024 * 1024                  # a little over five minutes of it
CLIP_LEAST = RATE // 2                        # bytes: a quarter second. Shorter wasn't meant
TEXT_MOST = 20_000
ANSWER_WAIT_S = 300                           # a question on a phone, before no answer counts as no
PHOTO_MOST = 3_500_000                         # bytes of a photo: in base64, under the 5 MB Claude takes
PIECE = 48_000                                # bytes of sound in a frame: about a second
LOOK_S, ROOM_LOOK_S = 2, 0.25
TOUCH_S, TIDY_S = 30, 3600
BACK_S = 60                                   # between looks for a conversation that has gone quiet
IDLE_S = 30 * 60                              # then the conversation is let go; the next message opens it again
AWAKE_MOST, ROOM_S = 3, 20                    # phones' conversations open at once, and how long a message waits for room
NO_ROOM = "I'm busy with other people right now. Try me again in a minute."
PAGE = 100                                    # of the conversation at a time
CALL_S = 20                                   # for the program's own loop to take something
NO_SENSE = (400, {"error": "that made no sense"})
NOT_NOW = (503, {"error": "not right now"})
NOT_WAITING = (409, {"error": "that isn't waiting for an answer"})
_NUMBER = re.compile(r"\d{1,9}")
_STAMP = re.compile(r"\d{1,11}(?:\.\d{1,3})?")
_QUESTION = re.compile(r"[0-9a-f]{8}")


def _make_sound(text: str, stopped):
    from assistant import mouth               # the voice, only once somebody wants to hear it
    return mouth.synth_stream(text, stopped, phone=True)


def _make_private_sound(text: str, stopped):
    from assistant import mouth
    return mouth.synth_stream(text, stopped, phone=True, private=True)


def _words_in(clip: bytes) -> str:
    import numpy as np

    from assistant import ears
    return ears.transcribe(np.frombuffer(clip, dtype="<i2").astype(np.int16), phone=True)


# ---- one answer on its way ------------------------------------------------------------------------

class Voice:
    """In place of the mouth: one answer's words go to the phone at once, and
    their sound as it's made, on a thread of its own."""
    can_replay = False

    def __init__(self, reply: phone_replies.Reply, sound: bool):
        self.reply, self.wanted = reply, sound
        self.said: list[str] = []             # what "say that again" says
        self.private = False                  # something in it was for the person alone, and nothing keeps it
        self.how = ANSWERED                   # how it ended, if it ends by itself
        self._n = self._waiting = 0
        self._over = False
        self._stop, self._lock = threading.Event(), threading.Lock()
        self._to_make: queue.SimpleQueue = queue.SimpleQueue()
        self._making: threading.Thread | None = None
        self._until_sure: list | None = None  # what to do once it's sure this was meant for it, while it isn't

    def unsure(self, once_sure: list) -> None:
        """It may not have been said to the assistant. Until there's an answer
        that says it was, nothing shows and nothing is kept."""
        self._until_sure = once_sure

    def once_sure(self, do) -> bool:
        """Whether `do` has to wait for that."""
        if self._until_sure is None:
            return False
        self._until_sure.append(do)
        return True

    def sure(self) -> None:
        waiting, self._until_sure = self._until_sure or [], None
        for do in waiting:
            do()

    @property
    def speaking(self) -> bool:
        return self._waiting > 0

    @property
    def stopped(self) -> bool:
        return self._stop.is_set()

    @property
    def muted(self) -> bool:
        return not self.wanted

    def mute(self, on: bool) -> None:
        self.wanted = not on

    def say(self, text: str) -> None:
        self.say_chunk(text)

    def say_aside(self, text: str) -> None:
        self._put(text.strip(), "said")

    def say_chunk(self, text: str, directions=None) -> None:
        text = text.strip()
        if handsfree.ASIDE in text and self._until_sure is not None:
            self.how = NOTHING                # it wasn't: there's no answer, and what's waiting is dropped with it
        text = handsfree.without_mark(text)
        if text and self.how != NOTHING:
            self.sure()
            self.said.append(text)
            self._put(text, "said")

    def say_private(self, text: str, aloud: bool = True) -> bool:
        """What nothing keeps: where somebody is. By the voice on this Mac, or
        only shown. False when nobody's there to get it."""
        if self.how == NOTHING:
            return False
        self.sure()
        self.private = self.reply.forget = True
        return self._put(text, "said", make=_make_private_sound, aloud=aloud, private=True)

    def ask(self, question: str, text: str, seconds: int) -> None:
        self._put(text, "ask", {"id": question, "text": text, "seconds": seconds})

    def _put(self, text: str, kind: str, what=None, make=None, aloud: bool = True, **more) -> bool:
        """Whether it went. `make`: what makes its sound, when that isn't the usual voice."""
        with self._lock:
            if not text or self._over or self._stop.is_set():
                return False
            self._n += 1
            self.reply.add(**{kind: what or text}, n=self._n, **more)
            if not self.wanted:
                return True
            if not aloud:
                self.reply.add(silent=self._n)
                return True
            self._waiting += 1
            self._to_make.put((self._n, text, make))
            if self._making is None:
                self._making = threading.Thread(target=self._make, name="phone-voice", daemon=True)
                self._making.start()
            return True

    def end_reply(self) -> None:
        """More may still come (a question, trouble); finish() is the end."""

    def wait_done(self, timeout: float | None = None) -> bool:
        return True

    def replay(self) -> bool:
        return False

    def shut_up(self) -> None:
        self._stop.set()
        if self._over:                        # the answer was finished, and only its sound was left
            self.reply.finish(STOPPED)

    shutdown = shut_up

    def finish(self, how: str = "") -> None:
        """No more words. It's over once the sound of the last ones is made,
        or at once when it was stopped."""
        with self._lock:
            if self._over:
                return
            self._over = True
            stopped = bool(how) or self._stop.is_set()
            how = how or (STOPPED if stopped else self.how)
            if self._making:
                self._to_make.put((0, how, None))
        if stopped:
            self._stop.set()
        if stopped or not self._making:
            self.reply.finish(how)

    def _make(self) -> None:
        while True:
            n, text, make = self._to_make.get()
            if not n:
                self.reply.finish(text)       # how it ended
                return
            try:
                made = self.wanted and not self._stop.is_set() and self._one(n, text, make or _make_sound)
            except Exception as e:            # its words could quote the answer, so only its kind
                log(f"[phone] an answer's sound couldn't be made ({type(e).__name__})")
                made = False
            if not made:
                self.reply.add(silent=n)
            with self._lock:
                self._waiting -= 1

    def _one(self, n: int, text: str, make) -> bool:
        was = 0
        for rate, pcm in make(text, self._stop.is_set):
            if self._stop.is_set():
                break
            if rate != was:
                self.reply.add(sound=n, rate=rate)
                was = rate
            raw = pcm.astype("<i2").tobytes()
            for at in range(0, len(raw), PIECE):
                self.reply.sound(raw[at:at + PIECE])
        return bool(was)


# ---- one line ---------------------------------------------------------------------------------------

class PhoneLine(talk_line.TalkLine):
    """One person's phones: their own front desk, one turn at a time. Only the
    program's own loop touches it."""
    opens_early = False                       # the first message opens it, and it's let go when idle

    def __init__(self, line: str, tools, wake=None, now=time.time, screens=None):
        super().__init__(talk_line.Silent(), line=line, now=now)
        glass = screens.of(self) if screens else None       # the screen of the phone in their hand (ui_control.OnPhone)
        self.desk = desk_mod.Desk(line, servers=tools(line, self.ask_person, glass), ask=self.ask_person, wake=wake,
                                  phone=glass, privately=self.privately)
        self.phone: devices.Phone | None = None      # who the turn under way is with, or the last one was
        self.message = ""                     # and its id
        self.used = now()
        self.leaving = False                  # the program is stopping
        self.asking: dict | None = None       # the question that's waiting: its id, and the phone it's on
        self._settled: tuple[str, str] = ("", "")    # the last one answered: the phone, and its id
        self._newest = 0                      # the latest message taken, by the order they came in
        self._muted: set[str] = set()         # phones that want only words
        self._last: list[str] = []            # the last answer, for "say that again"
        self.ended = lambda phone: None       # hands-free was ended out loud
        self._aside: tuple[str, Voice | None] = ("", None)       # one of those being said again, and its message
        self._taking, self._one_question = asyncio.Lock(), asyncio.Lock()

    @property
    def bound(self) -> str:
        return f"{self.phone.person}.{self.phone.tier}" if self.phone else ""

    def keep(self, from_assistant: bool, text: str, device: str, **extra) -> None:
        """Only while the line is still theirs: what's left of a turn never goes
        in the next person's conversation. While it isn't sure it was being
        spoken to, it waits, and is dropped if it wasn't."""
        extra = {"message": self.message, **extra}
        text = handsfree.without_mark(text) if from_assistant else text
        if not (isinstance(self.mouth, Voice) and self.mouth.once_sure(
                lambda: self._keep(from_assistant, text, device, **extra))):
            self._keep(from_assistant, text, device, **extra)

    def _keep(self, from_assistant: bool, text: str, device: str, **extra) -> None:
        if household.binding(self.line) == self.bound:
            super().keep(from_assistant, text, device, **extra)

    # ---- a message -------------------------------------------------------------------------------------

    async def heard(self, phone: devices.Phone, message: str, reply: phone_replies.Reply, text: str, sound: bool,
                    photo: str = "", how: handsfree.How | None = None) -> None:
        """Something typed or said on a phone, or a photo (its base64) with what
        they ask about it. It ends whatever was being answered, and a question
        left waiting counts as no. `how`: it was heard hands-free."""
        try:
            async with self._taking:
                await self._heard(phone, message, reply, text, sound, photo, how)
        except Exception as e:
            log(f"[phone] a message wasn't handled ({type(e).__name__})")
            reply.finish(TROUBLE)
        except asyncio.CancelledError:
            reply.finish(LOST)
            raise

    async def _turn(self, text: str, device: str, about: str = "", photo: str = "") -> None:
        await super()._turn(text, device, about, photo)
        if isinstance(self.mouth, Voice) and self.mouth.said and not self.mouth.stopped:      # it was meant for it, and it got an answer
            await asyncio.to_thread(self._talked)

    def _talked(self) -> None:
        if household.binding(self.line) == self.bound:
            daily_checkpoint.talked(self.line)

    async def _command(self, verb: str, text: str, device: str) -> None:
        if verb == "clear":
            await asyncio.to_thread(daily_checkpoint.forget, self.line)
        await super()._command(verb, text, device)

    async def look_back(self) -> str:
        """Whether what was said lately is worth a line in their day (daily_checkpoint.py). Somebody talking comes first."""
        if self.busy or self.leaving or await asyncio.to_thread(line_walls_check.closed, self.line):
            return daily_checkpoint.NOT_NOW
        if first := await asyncio.to_thread(daily_checkpoint.before, self.line):
            return first                      # before it's opened again for nothing
        self.used = self.now()                # so it isn't let go in the middle of it
        await self.open()
        brain = self.desk.brain
        return await daily_checkpoint.write(self.line, brain) if brain and not self.busy else daily_checkpoint.NOT_NOW

    async def _heard(self, phone, message, reply, text, sound, photo, how) -> None:
        # Blanked before anything keeps it or passes it on, as at the Mac (main.MacLine.heard).
        text = secret_shapes.said(" ".join(str(text or "").split()))
        if reply.unwanted or self.leaving:
            reply.finish(LOST if self.leaving else STOPPED)
            return
        if not await self._theirs(phone, reply):
            return
        if not text:
            reply.add(heard=text)
            reply.finish(NOTHING)
            return
        await self._whose(phone)
        left, stops = await asyncio.to_thread(self._stops, text, photo, how)
        if stops:
            reply.add(hands_free=stops)
            if stops == handsfree.OFF:
                self.ended(phone)
            if not left:                      # nothing but that, so it leaves an answer that's under way alone
                reply.add(heard=text)
                await self._button(stops, phone, message, Voice(reply, sound and phone.id not in self._muted), text, sound)
                return
            text = left
        verb = None if photo else console.match(text, household.assistant_name(), line=self.line)
        if verb == console.UNSHARE:           # before anything keeps what was said, or a model hears it
            await self._stop_sharing(phone, message, Voice(reply, sound and phone.id not in self._muted), text)
            return
        follows = how is not None and how.source == handsfree.FOLLOW
        if follows and verb == "clear":
            verb = None                       # too much to lose to something overheard
        unsure = follows and not verb
        if not unsure:
            reply.add(heard=text)
        if verb == "replay" and not self._last:
            verb = None                       # the conversation can say it again
        self.used = self.last_ask = self.now()
        voice = Voice(reply, sound and phone.id not in self._muted)
        if verb in ("mute", "unmute", "replay"):      # these leave an answer that's under way alone
            await self._button(verb, phone, message, voice, text, sound)
            return
        if unsure and self.busy:              # what they did ask for isn't given up for something overheard
            reply.finish(BUSY)
            return
        if reply.order < self._newest:        # one sent after it was taken first
            reply.finish(STOPPED)
            return
        self._newest = reply.order
        await self.cut_off()
        self._hush()
        if not await self._theirs(phone, reply):     # stopping the last one can take a moment
            return
        self.phone, self.message, self.mouth = phone, message, voice
        if verb == "stop":
            await asyncio.to_thread(self.keep, False, text, phone.name, kind="command")
            voice.finish()
            return
        if unsure:
            voice.unsure([lambda: reply.add(heard=text)])
        self.desk.unlocked = how is None or not how.locked     # where somebody is goes by this alone (location_tool.py)
        self.desk.locked = handsfree.counts_as_locked(how, self.line)       # the house goes by it (house_rules.py)
        self._begin(self._command(verb, text, phone.name) if verb else self._turn(
            text, phone.name, about=how.source if unsure else "", photo=photo))

    async def _stop_sharing(self, phone, message: str, voice: Voice, text: str) -> None:
        """Like a button: it leaves an answer that's under way, or a question, alone."""
        voice.reply.forget = True
        voice.reply.add(heard=text, private=True)
        if self._aside[1]:
            self._aside[1].shut_up()          # once at a time
        self._aside = message, voice          # so it can be stopped like any other
        await _unshare(phone, voice)
        voice.finish()

    def privately(self):
        """How to tell the person, in the turn that's being answered now, what
        nobody else gets: a tell(words, what the conversation keeps instead,
        whether it's said out loud too), which gives back whether it reached
        them. None when there's no turn."""
        voice, told = self.mouth, self.told
        if told is None or not isinstance(voice, Voice):
            return None

        def tell(words: str, kept: str, aloud: bool) -> bool:
            if not voice.say_private(words, aloud):
                return False
            told.append(kept)
            return True
        return tell

    def _about(self, about: str) -> tuple[str, str]:
        return (handsfree.FOLLOWS, "") if about == handsfree.FOLLOW else ("", "")

    @staticmethod
    async def _theirs(phone: devices.Phone, reply: phone_replies.Reply | None = None) -> bool:
        """Whether this phone is still paired and its line still theirs: the door
        looked, but making out what was said takes a while. Ends the answer if not."""
        theirs = (await asyncio.to_thread(devices.standing, phone.id))[1]
        if not theirs and reply:
            reply.finish(STOPPED)
        return theirs

    async def _whose(self, phone: devices.Phone) -> None:
        """Nothing of the last person's is left for the next one to hear."""
        if self.phone and (phone.person, phone.tier) != (self.phone.person, self.phone.tier):
            await self.cut_off()
            self._hush()
            self._last, self._aside, self.phone = [], ("", None), None

    def _begin(self, doing) -> None:
        """The answer is over when its turn is, however that ends. A turn that's
        stopped before it began runs none of its own code, so it's said here."""
        voice = self.mouth

        def over(task: asyncio.Task) -> None:
            self.used = self.now()
            if voice.said or voice.private:
                self._last = voice.said       # never what was private: with nothing else, there's nothing to say again
            voice.finish((LOST if self.leaving else STOPPED) if task.cancelled() else TROUBLE if task.exception() else "")
        self.task = asyncio.ensure_future(doing)
        self.task.add_done_callback(over)

    def _hush(self) -> None:
        """An answer that's finished may still have sound coming."""
        self.mouth.shut_up()
        if self._aside[1]:
            self._aside[1].shut_up()

    async def _button(self, verb: str, phone, message: str, voice: Voice, text: str, sound: bool) -> None:
        if self.phone is None:
            self.phone = phone                # so what follows is kept as theirs
        kept = {"kind": "command", "message": message}
        await asyncio.to_thread(self._keep, False, text, phone.name, **kept)
        if verb == "replay":
            if self._aside[1]:
                self._aside[1].shut_up()      # once at a time
            self._aside = message, voice
            for s in self._last:
                voice.say_aside(s)
        elif verb in handsfree.SAYS:
            voice.say_aside(handsfree.SAYS[verb])
            await asyncio.to_thread(self._keep, True, handsfree.SAYS[verb], phone.name, **kept)
        else:
            on = verb == "mute"
            (self._muted.add if on else self._muted.discard)(phone.id)
            voice.mute(on or not sound)
            if isinstance(self.mouth, Voice) and self.phone.id == phone.id and on:
                self.mouth.mute(True)
            voice.reply.add(muted=on)
            words = "Muted." if on else "I'm back."
            voice.say_aside(words)
            await asyncio.to_thread(self._keep, True, words, phone.name, **kept)
        voice.finish()

    async def stop(self, message: str) -> None:
        """Enough of that one, whether it's still being answered or only its
        sound is still coming."""
        async with self._taking:              # one that's only just arrived is taken first
            if message == self.message:
                await self.cut_off()
                self.mouth.shut_up()
            elif message == self._aside[0]:
                self._aside[1].shut_up()

    # ---- a question -----------------------------------------------------------------------------------------

    async def ask_person(self, question: str) -> str:
        """As at the Mac, one after another, and only within the turn that's asking."""
        turn = self.mouth
        async with self._one_question:
            if self.mouth is not turn or not isinstance(turn, Voice) or turn.stopped \
                    or not (self.task and not self.task.done()):
                return ""                     # they moved on while it waited
            try:
                return await super().ask_person(question)
            finally:
                if self.asking:
                    turn.reply.add(settled=self.asking["id"])
                self.asking = None

    def _put(self, question: str) -> None:
        self.mouth.sure()                     # it's asking them something, so it took it as meant
        self.asking = {"id": secrets.token_hex(4), "phone": self.phone.id}
        self.keep(True, question, self.phone.name, kind="question")
        self.mouth.ask(self.asking["id"], question, ANSWER_WAIT_S)

    def answer_wait(self) -> float:
        return ANSWER_WAIT_S

    def waits_for(self, phone: devices.Phone, question: str) -> bool:
        return self.waiting_answer and self.asking == {"id": question, "phone": phone.id}

    async def answer(self, phone: devices.Phone, question: str, words: str) -> bool:
        """Their answer to this question. True too for one sent again, since the
        first may have got here without the phone hearing so."""
        if not await self._theirs(phone):
            return False
        if not self.waits_for(phone, question):
            return self._settled == (phone.id, question)
        words = secret_shapes.said(" ".join(words.split()))
        voice, stops = self.mouth, console.match(words, household.assistant_name(), line=self.line) == console.UNSHARE
        self._question.set_result("" if stops else words)      # before anything waits, so it can't have run out meanwhile
        self._settled = (phone.id, question)
        if stops:                             # that's a no to what was asked, and nothing keeps that it was said
            await _unshare(phone, voice)
            return True
        await asyncio.to_thread(self.keep, False, words, phone.name)
        return True

    # ---- finished background work ------------------------------------------------------------------------

    async def tell(self, phone: devices.Phone, message: str, reply: phone_replies.Reply, sound: bool) -> None:
        """Tells what has finished, unless it's in the middle of something: the
        phone asks again."""
        try:
            async with self._taking:
                if self.busy or self.leaving or reply.unwanted:
                    reply.finish(STOPPED if reply.unwanted else LOST if self.leaving else BUSY)
                    return
                if not await self._theirs(phone, reply):
                    return
                await self._whose(phone)
                self.phone, self.message, self.used = phone, message, self.now()
                self.mouth = Voice(reply, sound and phone.id not in self._muted)
                self._begin(self._tell())
        except BaseException as e:
            reply.finish(LOST if isinstance(e, asyncio.CancelledError) else TROUBLE)
            raise

    async def _tell(self) -> None:
        async with self._opening:             # a conversation being let go is gone first
            pass
        words = await self.desk.tell_results()   # cut off in there, it puts them back itself
        if not words:
            self.mouth.how = NOTHING
            return
        self.mouth.say(words)                 # kept with the answer and in the conversation, so it's told
        self.keep(True, words, self.phone.name, kind="job result")

    # ---- letting it go -----------------------------------------------------------------------------------------

    def _stops(self, text: str, photo: str, how: handsfree.How | None) -> tuple[str, str]:
        """(what's left to answer, how they asked it to listen less, or ""). Reads a file."""
        if photo or not household.may(self.line, handsfree.ITEM):
            return text, ""
        return handsfree.cue(text, closing=how is not None)

    def needs_no_room(self, text: str, photo: str, how: handsfree.How | None) -> bool:
        """Nothing at all, "stop listening", or one of the program's own buttons: none of those opens a conversation."""
        text = self._stops(" ".join(text.split()), photo, how)[0]      # what's left of it, as _heard takes it
        if not text:
            return True
        verb = None if photo else console.match(text, household.assistant_name(), line=self.line)
        return verb == console.UNSHARE or verb in console.BUTTONS and (verb != "replay" or bool(self._last))

    async def no_room(self, phone: devices.Phone, reply: phone_replies.Reply, text: str, sound: bool, photo: str = "",
                      how: handsfree.How | None = None) -> None:
        """Too many others are being answered. Said, and nothing of it is in the conversation: they'll ask again."""
        stops = (await asyncio.to_thread(self._stops, text, photo, how))[1]
        if stops:                             # that much is done, whatever else was said with it
            reply.add(hands_free=stops)
            if stops == handsfree.OFF:
                self.ended(phone)
        if how is not None and how.source == handsfree.FOLLOW:       # it may not have been meant for the assistant at all
            reply.finish(BUSY)
            return
        reply.add(heard=secret_shapes.said(" ".join(text.split())))
        voice = Voice(reply, sound and phone.id not in self._muted)
        voice.say(NO_ROOM)
        voice.finish()

    @property
    def awake(self) -> bool:
        return self.desk.brain is not None or self.busy

    async def let_go_if_idle(self, most: float | None = None) -> bool:
        """`most`: how many seconds of idling is enough; the usual, if it isn't said."""
        most = (warmup.PING_FOR_S if warmup.keeps_warm() else IDLE_S) if most is None else most

        def used() -> bool:
            return self.desk.brain is None or self.busy or self.now() - self.used < most
        if used() or self._opening.locked():
            return False
        async with self._opening:             # a message that comes meanwhile waits for this, then opens it again
            if used():
                return False
            brain, self.desk.brain = self.desk.brain, None
            await brain.retire()
        log("[phone] a line was idle, so its conversation is closed for now")
        return True


async def _unshare(phone: devices.Phone, voice: Voice) -> None:
    """"Stop sharing my location", from this phone, and what came of it."""
    def do() -> tuple[str, bool]:
        return location_tool.stop(phone), location_tool.overheard()
    words, heard = await asyncio.to_thread(do)
    voice.say_private(words, aloud=not heard)


# ---- all of them, and what the door hands over ----------------------------------------------------------

def _said(body: bytes) -> dict:
    """What's in an ordinary request, or ValueError."""
    try:
        said = json_state.strict(body.decode("utf-8"))
    except RecursionError as e:
        raise ValueError from e
    if not isinstance(said, dict):
        raise ValueError
    return said


def _jpeg(said) -> str:
    """A photo's base64, if that's what it is, or ValueError."""
    if not isinstance(said, str):
        raise ValueError
    raw = base64.b64decode(said, validate=True)      # its error is a ValueError
    if not raw.startswith(b"\xff\xd8\xff") or not raw.endswith(b"\xff\xd9") or len(raw) > PHOTO_MOST:
        raise ValueError
    return said


def _asked(query: str) -> dict:
    pairs = parse_qsl(query, keep_blank_values=True, strict_parsing=True) if query else []
    if len(dict(pairs)) != len(pairs):
        raise ValueError
    return dict(pairs)


def safely(name: str, do):
    """`do` as the door should have it: a file that can't be used is "not right
    now". The door would take the error for the phone going away."""
    def done(asked):
        try:
            return do(asked)
        except (OSError, devices.Damaged) as e:
            log(f"[phone] {name}: a file couldn't be used ({type(e).__name__})")
            return NOT_NOW
    return done


class Phones:
    """Every phone's line, for as long as the program runs. The door's threads
    come in through `routes`; everything else happens on the program's loop.
    `screens` is what the phones draw (phone_screens.Screens)."""

    def __init__(self, tools, wake=None, screens=None):
        self.tools, self.wake, self.screens = tools, wake, screens
        self.replies = phone_replies.Replies()
        self.talks = handsfree.Talks()
        self._apart: dict[str, Voice] = {}    # answers to a locked phone, which aren't on any line
        self.lines: dict[str, PhoneLine] = {}
        self.loop: asyncio.AbstractEventLoop | None = None      # while it can take anything
        self._ready: dict[str, asyncio.Task] = {}
        self._coming: collections.Counter[str] = collections.Counter()      # messages let in whose turn hasn't begun
        self._handling: set[concurrent.futures.Future] = set()
        self._closing = threading.Lock()      # nothing is handed over once it's stopping
        self._stop = asyncio.Event()
        self._looking_back: asyncio.Task | None = None       # one line at a time (daily_checkpoint.py)

    def routes(self) -> tuple[phone_door.Route, ...]:
        def route(method, path, name, do, **more):
            return phone_door.Route(method, path, name, safely(name, do), **more)
        return (
            route("POST", "/say", "say", self._say, shut=True),
            route("POST", "/talk", "talk", self._talk, most=CLIP_MOST, shut=True),
            route("POST", "/handsfree", "hands-free", self._handsfree, needs=handsfree.ITEM, shut=True),
            route("POST", "/held", "what waited for unlocking", self._held, needs=handsfree.ITEM, shut=True),
            route("POST", "/wake", "how listening went", self._wake, needs=handsfree.ITEM, shut=True),
            route("POST", "/photo", "a photo", self._photo, most=PHOTO_MOST * 4 // 3 + phone_door.SMALL, shut=True),
            route("GET", "/reply", "the rest of an answer", self._reply, shut=True),
            route("POST", "/answer", "answer", self._answer, shut=True),
            route("POST", "/stop", "stop", self._stop_one, shut=True),
            route("POST", "/finished", "finished jobs", self._finished, needs="jobs"),
            route("GET", "/thread", "the conversation", self._thread),
        )

    # ---- on the door's threads --------------------------------------------------------------------------

    def _hand_over(self, doing):
        """Runs this on the program's loop. None when it's stopping."""
        with self._closing:
            if self.loop is None:
                doing.close()
                return None
            going = asyncio.run_coroutine_threadsafe(doing, self.loop)
            self._handling.add(going)
        going.add_done_callback(self._handling.discard)
        return going

    def _wait(self, doing):
        going = self._hand_over(doing)
        try:
            return going.result(CALL_S) if going else None
        except (concurrent.futures.TimeoutError, concurrent.futures.CancelledError):
            return None

    def _message(self, asked, message: str, then, private: bool = False):
        """The answer to this message. If it's new, `then(reply)` has it done."""
        if not message:
            return NO_SENSE
        if self.loop is None:
            return NOT_NOW
        try:
            reply, new = self.replies.begin(asked.phone, message, private)
        except OSError as e:
            log(f"[phone] a message couldn't be written down, so it wasn't done ({type(e).__name__})")
            return NOT_NOW
        if new:
            try:
                then(reply)
            except Exception as e:
                log(f"[phone] a message broke off ({type(e).__name__})")
                reply.finish(TROUBLE)
        return reply.follow()

    def _do(self, reply: phone_replies.Reply, doing) -> None:
        if self._hand_over(doing) is None:
            reply.finish(LOST)

    def _say(self, asked, photo=False):
        try:
            said = _said(asked.body)
            text, sound = said["text"], said.get("sound", False)
            photo = _jpeg(said["photo"]) if photo else ""
            if not isinstance(text, str) or not text.strip() or len(text) > TEXT_MOST or not isinstance(sound, bool):
                raise ValueError
        except (ValueError, KeyError):
            return NO_SENSE
        message = phone_replies.message_id(said.get("id"))
        return self._message(asked, message, lambda reply: self._do(
            reply, self._heard(asked.phone, message, reply, text, sound, photo)))

    def _photo(self, asked):
        return self._say(asked, photo=True)

    def _talk(self, asked):
        try:
            q = _asked(asked.query)
            how = handsfree.how(q)
        except ValueError:
            return NO_SENSE
        if len(asked.body) % 2:
            return NO_SENSE
        if how and not household.may(asked.line, handsfree.ITEM):
            return 404, phone_door.NOTHING
        # Decided before a word of it is made out. A locked phone with no conversation open answers no question.
        side = self.talks.side(asked.phone, how) if how else handsfree.FULL
        if "answers" in q:
            return self._said_answer(asked, q["answers"], how) if side == handsfree.FULL else NOT_WAITING
        message = phone_replies.message_id(q.get("id"))
        if how:
            return self._said_hands_free(asked, message, how, side, q.get("sound") == "1")
        return self._message(asked, message, lambda reply: self._do(reply, self._heard(
            asked.phone, message, reply, self._listen(asked.body), q.get("sound") == "1")))

    def _said_hands_free(self, asked, message: str, how: handsfree.How, side: str, sound: bool):
        phone = asked.phone
        if how.locked and not how.ears and not handsfree.settings(phone.line)["aloud"]:
            sound = False

        def words() -> str:
            heard = self._listen(asked.body)
            return handsfree.after_the_name(heard, household.assistant_name()) if how.source == handsfree.WAKE else heard

        def full(reply) -> None:
            self.talks.begun(phone, message, how)
            reply.then = lambda ended: self.talks.over(phone, message, ended == ANSWERED)
            self._do(reply, self._heard(phone, message, reply, words(), sound, how=how))

        def apart(reply) -> None:
            if how.source == handsfree.FOLLOW:       # with no conversation open there's no answer for it to follow
                reply.finish(NOTHING)
                return
            self._do(reply, self._locked(phone, reply, words(), sound, side))
        return self._message(asked, message, full if side == handsfree.FULL else apart, private=side != handsfree.FULL)

    @staticmethod
    def _listen(clip: bytes) -> str:
        return _words_in(clip) if len(clip) >= CLIP_LEAST else ""

    def _said_answer(self, asked, question: str, how: handsfree.How | None = None):
        """Listened to only while that question is really waiting."""
        waits = self._wait(self._on_line(asked.phone, lambda line: line.waits_for(asked.phone, question)))
        if waits is None:
            return NOT_NOW
        words = self._listen(asked.body) if waits else ""
        if how and how.source == handsfree.WAKE:
            words = handsfree.after_the_name(words, household.assistant_name())
        if waits and not words.strip():
            return {"heard": "", "ok": False}      # it goes on waiting
        left, stops = handsfree.cue(words, closing=True) if how and waits else (words, "")
        if stops == handsfree.OFF:
            self.talks.end(asked.phone)
        words = left or words                 # nothing but that is no yes, so it's a no
        if waits and how and how.locked:      # where somebody is isn't told on it from here on, whatever it's let do
            self._wait(self._on_line(asked.phone, lambda line: setattr(line.desk, "unlocked", False)))
        if waits and handsfree.counts_as_locked(how, asked.line):
            self._wait(self._on_line(asked.phone, lambda line: setattr(line.desk, "locked", True)))      # a yes counts for no more than who could say it
        got = self._wait(self._answered(asked.phone, question, words))
        if got is None:
            return NOT_NOW
        if stops:                             # the phone is told even when the question ran out meanwhile
            return {"heard": secret_shapes.said(words), "ok": got, "hands_free": stops}
        return {"heard": secret_shapes.said(words), "ok": True} if got else NOT_WAITING

    def _reply(self, asked):
        try:
            q = _asked(asked.query)
            if not _NUMBER.fullmatch(q.get("from", "0")):
                raise ValueError
        except ValueError:
            return NO_SENSE
        message = phone_replies.message_id(q.get("id"))
        reply = self.replies.find(asked.phone, message) if message else None
        return reply.follow(int(q.get("from", "0"))) if reply else (404, phone_door.NOTHING)

    def _answer(self, asked):
        try:
            said = _said(asked.body)
            question, words = said["question"], said["words"]
            if not isinstance(question, str) or not _QUESTION.fullmatch(question) or not isinstance(words, str) \
                    or not words.strip() or len(words) > TEXT_MOST:
                raise ValueError
        except (ValueError, KeyError):
            return NO_SENSE
        got = self._wait(self._answered(asked.phone, question, words))
        return NOT_NOW if got is None else {"ok": True} if got else NOT_WAITING

    def _stop_one(self, asked):
        try:
            message = phone_replies.message_id(_said(asked.body).get("id"))
        except ValueError:
            message = ""
        reply = self.replies.find(asked.phone, message) if message else None
        if reply is None:
            return NO_SENSE if not message else (404, phone_door.NOTHING)
        if not reply.done:
            reply.unwanted = True             # its turn may not have come yet
            if reply.private:
                if voice := self._apart.get(reply.key):
                    voice.shut_up()
                    voice.finish()
                return {"ok": True}
            if self._wait(self._stopped(asked.phone, message)) is None:
                return NOT_NOW
        return {"ok": True}

    def _finished(self, asked):
        try:
            said = _said(asked.body)
            sound = said.get("sound", False)
            if not isinstance(sound, bool):
                raise ValueError
        except ValueError:
            return NO_SENSE
        message = phone_replies.message_id(said.get("id"))
        return self._message(asked, message, lambda reply: self._do(
            reply, self._told(asked.phone, message, reply, sound)))

    def _handsfree(self, asked):
        try:
            said = _said(asked.body)
            if said.get("off") is True:
                self.talks.end(asked.phone)
                return {"ok": True, "left_s": 0}
            start, ago = phone_replies.message_id(said.get("id")), said.get("ago")
            if not start or isinstance(ago, bool) or not isinstance(ago, (int, float)) or not 0 <= ago < 1e6:
                raise ValueError
        except ValueError:
            return NO_SENSE
        ok = self.talks.start(asked.phone, start, ago)
        return {"ok": ok, "left_s": self.talks.left(asked.phone)}

    def _held(self, asked):
        try:
            forget = _said(asked.body).get("forget", False)
            if not isinstance(forget, bool):
                raise ValueError
        except ValueError:
            return NO_SENSE
        return {"words": self.talks.held(asked.phone, forget)}

    def _wake(self, asked):
        try:
            return {"kept": wake_word.note(asked.line, _said(asked.body).get("events"))}
        except ValueError:
            return NO_SENSE

    def _thread(self, asked):
        try:
            before = _asked(asked.query).get("before", "")
            if before and not _STAMP.fullmatch(before):
                raise ValueError
        except ValueError:
            return NO_SENSE
        rows = transcript.recent(asked.line, 0)
        if before:
            rows = [r for r in rows if r["at"] < float(before)]
        start = max(0, len(rows) - PAGE)
        while start and rows[start - 1]["at"] == rows[start]["at"]:       # the next page starts before this one's first time
            start -= 1
        return {"entries": [{k: r[k] for k in ("at", "from_assistant", "text", "device", "kind", "message") if k in r}
                            for r in rows[start:]], "more": start > 0}

    # ---- on the program's loop ----------------------------------------------------------------------------

    def line(self, phone: devices.Phone) -> PhoneLine:
        return self._line(phone.line)

    def _line(self, lid: str) -> PhoneLine:
        got = self.lines.get(lid)
        if got is None:
            got = self.lines[lid] = PhoneLine(lid, self.tools, self.wake, screens=self.screens)
            got.leaving = self._stop.is_set()
            got.ended = self.talks.end
            self._ready[lid] = asyncio.ensure_future(got.keep_ready_loop(self._stop))
        return got

    async def look_back(self) -> None:
        """Each line whose conversation has gone quiet, once (daily_checkpoint.py). One that
        would have to be opened again waits until there's room for it, and never makes room."""
        for lid in await asyncio.to_thread(self._gone_quiet):
            there = self.lines.get(lid)
            awake = sum(x.awake or bool(self._coming[x.line]) for x in self.lines.values())
            if self._stop.is_set() or not (there and there.awake) and awake >= AWAKE_MOST:
                continue
            await self._line(lid).look_back()

    @staticmethod
    def _gone_quiet() -> list[str]:
        return [lid for lid in household.load().lines if lid != household.MAC and devices.on(lid) and daily_checkpoint.due(lid)]

    async def _on_line(self, phone, what):
        return what(self.line(phone))

    @contextlib.asynccontextmanager
    async def _room(self, line: PhoneLine, reply: phone_replies.Reply, wait_s: float):
        """Whether there's room for this line's conversation, kept for it until
        the turn has begun. The one idle longest makes room."""
        until = time.monotonic() + wait_s
        while True:
            others = [x for x in self.lines.values() if x is not line and (x.awake or self._coming[x.line])]
            room = line.awake or len(others) < AWAKE_MOST
            if room or reply.unwanted or line.leaving:       # those two are ended by the line itself
                break
            idle = sorted((x for x in others if not x.busy and not self._coming[x.line]), key=lambda x: x.used)
            if any([await x.let_go_if_idle(0) for x in idle[:1]]):
                continue
            if time.monotonic() >= until:
                yield False
                return
            await asyncio.sleep(ROOM_LOOK_S)
        self._coming[line.line] += 1          # nothing is waited for between looking and this
        try:
            yield True
        finally:
            self._coming[line.line] -= 1

    async def _heard(self, phone, message, reply, text, sound, photo="", how=None) -> None:
        line = self.line(phone)
        if await asyncio.to_thread(line.needs_no_room, text, photo, how):
            await line.heard(phone, message, reply, text, sound, photo, how)
            return
        async with self._room(line, reply, ROOM_S) as room:
            if room:
                await line.heard(phone, message, reply, text, sound, photo, how)
            else:
                await line.no_room(phone, reply, text, sound, photo, how)

    async def _locked(self, phone, reply, text, sound, side) -> None:
        """Something said to a locked phone with no conversation open. Whoever
        said it, nothing of the line's is in the answer and nothing of it is
        the line's."""
        line = self.lines.get(phone.line)
        voice = self._apart[reply.key] = Voice(reply, sound and not (line and phone.id in line._muted))
        reply.then = lambda how: self._apart.pop(reply.key, None)      # it can be stopped until its sound is made too
        try:
            text = secret_shapes.said(" ".join(text.split()))
            if not await PhoneLine._theirs(phone, reply):
                return
            left, stops = handsfree.cue(text)
            if reply.unwanted or not text:
                voice.finish(STOPPED if reply.unwanted else NOTHING)
            elif stops and not left:          # listening less is anybody's to ask for
                reply.add(hands_free=stops)
                if stops == handsfree.OFF:
                    self.talks.end(phone)
                voice.say(handsfree.SAYS[stops])
            elif console.match(left, await asyncio.to_thread(household.assistant_name), line=phone.line) == console.UNSHARE:
                await _unshare(phone, voice)  # it only ever shares less, so it doesn't wait for the phone to be unlocked
            elif await asyncio.to_thread(line_walls_check.closed, phone.line):       # the daily check has shut it: no model hears it
                voice.say(await asyncio.to_thread(line_walls_check.says, phone.line))
            else:
                words = await locked_brain.answer(phone.line, text) if side == handsfree.LOCKED else ""
                if not words and not reply.unwanted:
                    self.talks.hold(phone, text)
                    reply.add(unlock=True)
                voice.say(words or locked_brain.NEEDS_IT)
            voice.finish()
        except BaseException as e:
            reply.finish(LOST if isinstance(e, asyncio.CancelledError) else TROUBLE)
            raise

    async def _told(self, phone, message, reply, sound) -> None:
        line = self.line(phone)
        async with self._room(line, reply, 0) as room:
            if room:
                await line.tell(phone, message, reply, sound)
            else:
                reply.finish(BUSY)            # the phone asks again

    async def _answered(self, phone, question, words) -> bool:
        return await self.line(phone).answer(phone, question, words)

    async def _stopped(self, phone, message) -> bool:
        await self.line(phone).stop(message)
        return True

    async def look(self) -> None:
        """Ends a turn whose phone was taken off or whose line is someone else's
        now, and closes what nobody is using."""
        for line in list(self.lines.values()):
            if line.busy and line.phone and not line._taking.locked():       # else a message is being taken: next time
                async with line._taking:
                    if not await line._theirs(line.phone):
                        log("[phone] a phone was taken off, or its line changed hands, in the middle of an answer")
                        await line.cut_off()
                        line._hush()
            await line.let_go_if_idle()

    async def run(self, stop: asyncio.Event) -> None:
        with self._closing:
            self.loop = asyncio.get_running_loop()
        touched = tidied = looked = float("-inf")
        try:
            while not stop.is_set():
                try:
                    await self.look()
                    self.talks.tidy()
                    if time.monotonic() - touched >= TOUCH_S:
                        touched = time.monotonic()
                        await asyncio.to_thread(self.replies.touch)
                    if time.monotonic() - looked >= BACK_S and (self._looking_back is None or self._looking_back.done()):
                        looked, self._looking_back = time.monotonic(), asyncio.ensure_future(self._look_back())
                    if time.monotonic() - tidied >= TIDY_S:
                        tidied = time.monotonic()
                        await asyncio.to_thread(self.replies.tidy)
                        if self.screens:
                            await asyncio.to_thread(self.screens.tidy)
                except Exception as e:
                    log(f"[phone] looking after the phones' lines went wrong this time ({type(e).__name__})")
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(stop.wait(), LOOK_S)
        finally:
            await self._close()

    async def _look_back(self) -> None:
        try:
            await self.look_back()
        except Exception as e:
            log(f"[phone] looking back on a conversation went wrong this time ({type(e).__name__})")

    async def _close(self) -> None:
        with self._closing:                   # from here on the door is told "not right now"
            self.loop = None
        self._stop.set()
        if self._looking_back:
            self._looking_back.cancel()
            await asyncio.wait({self._looking_back})
        for line in list(self.lines.values()):
            line.leaving = True
        for t in self._ready.values():
            t.cancel()
        for line in list(self.lines.values()):
            async with line._taking:          # a message being taken this moment gets no further
                await line.cut_off()
                line._hush()
            with contextlib.suppress(Exception):
                await line.desk.stop()
        await asyncio.gather(*self._ready.values(), return_exceptions=True)
        for reply in self.replies.live():
            reply.finish(LOST)
        await asyncio.to_thread(self.replies.settle)
