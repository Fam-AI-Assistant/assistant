# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Talking and typing from a phone, through the real door on a port macOS
picked: turns, their sound, one answer sent twice, questions and spending, and
the line ending or changing hands in the middle. The phone, Claude, the voice
and the listening are stand-ins, and nothing is ever played."""
import asyncio
import base64
import copy
import http.client
import itertools
import json
import threading
import time
import unittest
import uuid
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests import test_phone_door as door_tests
from tests.test_brain import Claude, done, words
from tests.test_jobs import DeskCase, add
from tests.test_phone_door import FROM_SERVE, ME, APhone
from tests.test_walls import HOUSE, MAIL_SEND, OWNER

import numpy as np

from assistant import (
    brain, console, deferred, desk, devices, handsfree, household as hh, json_state, line_quiet, line_walls_check, lockdown, main, models, notes_tool,
    phone_door, phone_replies, phone_turns, private_logs, signals, spend_gate, talk_line, transcript,
    web_guard)

FAKE_KEY = "sk-" + "a" * 40
A_SECOND = b"\1\0" * 16000


class Talker(Claude):
    """Claude, whose script may also have things to do in the middle of an answer."""

    async def receive_response(self):
        for msg in self.script.pop(0) if self.script else [words("Sure. "), done()]:
            if callable(msg):
                await msg()
            elif msg == "hang":
                await asyncio.Event().wait()
            else:
                yield msg
                if type(msg).__name__ == "ResultMessage":
                    return


def told(raw: bytes) -> list:
    """An answer's frames, each a dict, or the number of bytes of sound in it."""
    raw = raw.replace(phone_replies.STILL, b"")
    return [json.loads(f[5:]) if f[:1] == b"J" else len(f) - 5 for f in phone_replies.frames_in(raw)]


def said(frames) -> list[str]:
    return [f["said"] for f in frames if isinstance(f, dict) and "said" in f]


class PhoneCase(DeskCase):
    send, ask, refused = door_tests.DoorCase.send, door_tests.DoorCase.ask, door_tests.DoorCase.refused

    def setUp(self):
        super().setUp()
        self.logged = []
        self.patch(phone_turns, "log", self.logged.append)
        self.patch(phone_door, "log", self.logged.append)
        self.patch(phone_turns, "LOOK_S", 0.05)
        self.patch(brain, "ClaudeSDKClient", Talker)
        self.patch(phone_turns, "_make_sound", lambda text, stopped: iter([(24000, np.ones(len(text), np.int16))]))
        self.clips = []
        self.patch(phone_turns, "_words_in", lambda clip: self.clips.append(len(clip)) or "what's the weather")
        self.phone = APhone().paired()

    def patch(self, where, name, value):
        p = mock.patch.object(where, name, value)
        p.start()
        self.addCleanup(p.stop)
        return value

    async def asyncSetUp(self):
        await self.open()

    async def asyncTearDown(self):
        await self.shut()

    async def open(self):
        self.stopping = asyncio.Event()
        self.phones = phone_turns.Phones(main.conversation_tools, self.wake)
        self.running = asyncio.ensure_future(self.phones.run(self.stopping))
        await asyncio.sleep(0)
        self.door = phone_door.Server(0, ME, phone_door.ROUTES + self.phones.routes())

    async def shut(self):
        self.stopping.set()
        await asyncio.wait_for(self.running, 10)
        if not self.door.shut.is_set():
            await asyncio.to_thread(self.door.close)

    async def until(self, what, most=5.0):
        end = time.monotonic() + most
        while not what() and time.monotonic() < end:
            await asyncio.sleep(0.01)
        self.assertTrue(what())

    @property
    def line(self) -> phone_turns.PhoneLine:
        return self.phones.lines[OWNER]

    async def get(self, path, phone=None):
        return await asyncio.to_thread(self.ask, "GET", path, b"", phone)

    async def post(self, path, what=b"", phone=None):
        """(status, what came back)"""
        body = what if isinstance(what, bytes) else json.dumps(what).encode()
        got = await asyncio.to_thread(self.ask, "POST", path, body, phone)
        return got[0], got[2]

    async def say(self, text, sound=False, message=None, phone=None):
        status, raw = await self.post("/say", {"id": message or str(uuid.uuid4()), "text": text, "sound": sound}, phone)
        self.assertEqual(status, 200)
        return told(raw)

    def later(self, text, **kw):
        """Said without waiting for its answer: (its id, the task)."""
        message = str(uuid.uuid4())
        return message, asyncio.ensure_future(self.say(text, message=message, **kw))

    async def hanging(self, text="a long one", **kw):
        """A message whose answer has begun and doesn't end."""
        Claude.script = [[words("It starts. "), "hang"]]
        message, task = self.later(text, **kw)
        await self.until(lambda: self.phones.lines and self.line.message == message and self.line.mouth.said)
        return message, task

    def kept(self, line=OWNER):
        return [(e["from_assistant"], e["text"]) for e in transcript.recent(line)]


# ---- a turn ---------------------------------------------------------------------------------------------

class Turns(PhoneCase):
    async def test_a_typed_message_and_its_answer(self):
        Claude.script = [[words("Hi there. "), words("It's sunny. "), words("Bring a hat. "), done()]]
        m = str(uuid.uuid4())
        with mock.patch.object(signals, "set_state") as orb, mock.patch.object(signals, "add_said") as page:
            got = await self.say("  what's   it like out ", message=m)
        self.assertEqual(got[0], {"heard": "what's it like out"})
        self.assertEqual(got[1:], [{"said": "Hi there.", "n": 1}, {"said": "It's sunny. Bring a hat.", "n": 2},
                                   {"done": "answered"}])
        rows = transcript.recent(OWNER)
        self.assertEqual([(r["from_assistant"], r["text"], r["device"], r["message"]) for r in rows], [
            (False, "what's it like out", "Sam's test phone", m), (True, "Hi there. It's sunny. Bring a hat.", "Sam's test phone", m)])
        self.assertEqual(self.kept("mac"), [])                             # the Mac's side knows nothing of it
        orb.assert_not_called()
        page.assert_not_called()
        self.assertEqual(Talker.made[-1].options.system_prompt["append"].count("This is their phone."), 1)

    async def test_its_sound_follows_its_words(self):
        Claude.script = [[words("Hi there. "), words("It's sunny. "), done()]]
        got = await self.say("hello", sound=True)
        first, second = got.index({"sound": 1, "rate": 24000}), got.index({"sound": 2, "rate": 24000})
        self.assertEqual((got[first + 1], got[second + 1]), (2 * len("Hi there."), 2 * len("It's sunny.")))
        self.assertLess(got.index({"said": "Hi there.", "n": 1}), first)
        self.assertEqual(got[-1], {"done": "answered"})

    async def test_it_can_be_heard_before_the_answer_is_done(self):
        Claude.script = [[words("The first bit. "), "hang"]]
        message = str(uuid.uuid4())
        body = json.dumps({"id": message, "text": "hello", "sound": True}).encode()

        def begin():
            c = http.client.HTTPConnection("127.0.0.1", self.door.server_port, timeout=5)
            c.request("POST", "/say", body, {**FROM_SERVE, **self.phone.headers("POST", "/say", body)})
            r, got = c.getresponse(), []
            while not any(isinstance(f, int) for f in got):
                head = r.read(5)
                got += told(head + r.read(int.from_bytes(head[1:], "big")))
            c.close()                         # the phone loses its signal here
            return got
        got = await asyncio.to_thread(begin)
        self.assertIn({"said": "The first bit.", "n": 1}, got)
        self.assertTrue(self.line.busy)                                    # and that doesn't stop it
        self.assertEqual((await self.post("/stop", {"id": message}))[0], 200)
        rest = told((await self.get(f"/reply?id={message}&from={len(got)}"))[2])
        self.assertEqual(rest[-1], {"done": "stopped"})
        self.assertNotIn({"heard": "hello"}, rest)

    async def test_sound_that_cant_be_made_leaves_the_words(self):
        self.patch(phone_turns, "_make_sound", mock.Mock(side_effect=RuntimeError("Hi there")))
        got = await self.say("hello", sound=True)
        self.assertEqual(got[1:], [{"said": "Sure.", "n": 1}, {"silent": 1}, {"done": "answered"}])
        self.assertFalse([x for x in self.logged if "Hi there" in x])

    async def test_whats_private_is_told_and_kept_nowhere(self):
        """A stretch of an answer that's for the person alone: its own voice, and none of the answer written down."""
        voices, m, told_them = [], str(uuid.uuid4()), []
        self.patch(phone_turns, "_make_sound", lambda text, stopped: voices.append(("usual", text)) or iter([(24000, np.ones(4, np.int16))]))
        self.patch(phone_turns, "_make_private_sound", lambda text, stopped: voices.append(("this Mac", text)) or iter([(24000, np.ones(4, np.int16))]))

        async def tells():
            tell = self.line.privately()
            told_them.append(tell("The raft is blue.", "[a colour]", True))
        self.assertIsNone(phone_turns.PhoneLine.privately(mock.Mock(mouth=None, told=None)))      # with nothing being answered
        Claude.script = [[words("Let me look. "), tells, words("Anything else? "), done()]]
        got = await self.say("what colour is it", sound=True, message=m)
        self.assertEqual([(f["said"], f.get("private", False)) for f in got if isinstance(f, dict) and "said" in f],
                         [("Let me look.", False), ("The raft is blue.", True), ("Anything else?", False)])
        self.assertEqual((told_them, sorted(voices)), ([True], [("this Mac", "The raft is blue."), ("usual", "Anything else?"), ("usual", "Let me look.")]))
        self.assertEqual(self.kept()[-1], (True, "Let me look. [a colour] Anything else?"))
        await self.until(lambda: not self.phones.replies._saving and phone_replies.working() == 0)
        for f in private_logs.HOME.rglob("*"):
            if f.is_file():
                self.assertNotIn(b"raft", f.read_bytes(), f.name)
        self.assertIsNone(self.line.privately())                            # and once it's over, there's nobody to tell

    async def test_something_said(self):
        m = str(uuid.uuid4())
        status, raw = await self.post(f"/talk?id={m}&sound=0", A_SECOND)
        self.assertEqual((status, told(raw)[0], self.clips), (200, {"heard": "what's the weather"}, [len(A_SECOND)]))
        self.assertEqual(self.kept()[0], (False, "what's the weather"))
        status, raw = await self.post(f"/talk?id={uuid.uuid4()}", b"\1\0" * 100)     # a slip of the thumb
        self.assertEqual((told(raw), len(self.clips)), ([{"heard": ""}, {"done": "nothing"}], 1))

    async def test_what_makes_no_sense(self):
        good = str(uuid.uuid4())
        for body in (b"{oops", b"[]", b"[" * 5000, {}, {"id": good}, {"text": "hi"}, {"id": "../../x", "text": "hi"},
                     {"id": good, "text": "  "}, {"id": good, "text": 5}, {"id": good, "text": "x" * 20001},
                     {"id": good, "text": "hi", "sound": "yes"}):
            self.assertEqual((await self.post("/say", body))[0], 400, body)
        for path in ("/talk", "/talk?id=x", f"/talk?id={good}&id={good}", f"/talk?id={good}&%"):
            self.assertEqual((await self.post(path, A_SECOND))[0], 400, path)
        self.assertEqual((await self.post(f"/talk?id={good}", b"\0"))[0], 400)
        for body in ({}, {"question": "x", "words": "yes"}, {"question": "0" * 8, "words": ""}, {"question": "0" * 8, "words": 1}):
            self.assertEqual((await self.post("/answer", body))[0], 400, body)
        for path in ("/reply", f"/reply?id={good}&from=-1", "/thread?before=x"):
            self.assertIn((await self.get(path))[0], (400, 404), path)
        self.assertEqual((await self.post("/stop", {"id": good}))[0], 404)
        self.assertEqual((await self.post("/finished", {"id": good, "sound": 1}))[0], 400)
        self.assertEqual(Talker.made, [])                                  # none of it opened a conversation
        self.assertEqual(self.kept(), [])

    async def test_a_clip_too_long_isnt_read(self):
        body = b"\0" * 100
        head = {**FROM_SERVE, **self.phone.headers("POST", "/talk", body), "Content-Length": str(phone_turns.CLIP_MOST + 2)}
        self.assertEqual((await asyncio.to_thread(self.send, "POST", "/talk", head))[0], 413)

    async def test_a_turn_that_breaks_says_so(self):
        with mock.patch.object(desk.Desk, "ask", side_effect=RuntimeError):
            got = await self.say("hello")
        self.assertIn("Something went wrong", said(got)[0])
        with mock.patch.object(phone_turns.PhoneLine, "_heard", side_effect=RuntimeError):
            self.assertEqual(await self.say("hello"), [{"done": "trouble"}])

    async def test_a_message_that_cant_be_written_down_isnt_done(self):
        with mock.patch.object(phone_replies.json_state, "write", side_effect=OSError):
            self.assertEqual((await self.post("/say", {"id": str(uuid.uuid4()), "text": "hi"}))[0], 503)
        self.assertEqual(self.kept(), [])

    async def test_a_password_isnt_kept(self):
        Claude.script = [[words(f"It's {FAKE_KEY} now. "), done()]]
        m = str(uuid.uuid4())
        got = await self.say(f"the key is {FAKE_KEY}", sound=True, message=m)
        self.assertNotIn(FAKE_KEY, got[0]["heard"])
        self.assertNotIn(FAKE_KEY, str(Talker.made[-1].said))
        await self.until(lambda: not self.phones.replies.live())
        kept = b"".join(f.read_bytes() for f in phone_replies.folder().iterdir())
        self.assertNotIn(FAKE_KEY.encode(), kept)
        self.assertNotIn(FAKE_KEY, str(self.kept()))
        again = await self.say("x", message=m)
        self.assertEqual(len(again), len(got))                             # the numbers don't move
        self.assertEqual([f for f in again if isinstance(f, int) and f], [])

    async def test_the_macs_line_goes_on_beside_it(self):
        mac = main.MacLine(talk_line.Silent())
        mac.desk = mock.Mock(brain=mock.Mock(error=None))

        async def answer(text):
            await asyncio.sleep(0.05)
            yield "At the Mac."
        mac.desk.ask = answer
        message, task = await self.hanging()
        await mac.heard("hello", typed=True)
        await asyncio.wait({mac.task}, timeout=5)
        self.assertEqual(self.kept("mac"), [(False, "hello"), (True, "At the Mac.")])
        self.assertTrue(self.line.busy)
        self.assertEqual(self.kept(), [(False, "a long one")])


# ---- a photo ------------------------------------------------------------------------------------------------

class APhoto(PhoneCase):
    PHOTO = base64.b64encode(b"\xff\xd8\xff\xe0 made up \xff\xd9").decode()

    async def show(self, text="what's this", photo=PHOTO, message=None, to="/photo"):
        status, raw = await self.post(to, {"id": message or str(uuid.uuid4()), "text": text, "sound": False, "photo": photo})
        return status, told(raw) if status == 200 else raw

    async def test_claude_sees_it_and_the_mac_keeps_none_of_it(self):
        Claude.script = [[words("A pear. "), done()]]
        m, began, begin = str(uuid.uuid4()), [], web_guard.TurnGuard.begin
        with mock.patch.object(web_guard.TurnGuard, "begin", lambda g, w, o="": began.append((w, o)) or begin(g, w, o)):
            status, got = await self.show(message=m)
        self.assertEqual((status, got), (200, [{"heard": "what's this"}, {"said": "A pear.", "n": 1}, {"done": "answered"}]))
        picture, asked = Talker.made[-1].said[-1]["message"]["content"]
        self.assertEqual(picture, {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": self.PHOTO}})
        self.assertTrue(asked["text"].endswith(talk_line.A_PHOTO + "what's this"))
        self.assertEqual(began, [("what's this", "a photo")])
        self.assertEqual([(r["text"], r.get("kind"), r["message"]) for r in transcript.recent(OWNER)],
                         [("what's this", "photo", m), ("A pear.", None, m)])
        for f in private_logs.HOME.rglob("*"):
            if f.is_file():
                self.assertNotIn(self.PHOTO.encode(), f.read_bytes(), f.name)

    async def test_sent_twice_its_one_turn(self):
        Claude.script = [[words("A pear. "), done()]]
        m = str(uuid.uuid4())
        first = await self.show(message=m)
        self.assertEqual(await self.show(message=m), first)
        self.assertEqual(len(Talker.made[-1].said), 1)

    async def test_the_words_with_one_are_never_a_command(self):
        Claude.script = [[words("That's a sign. "), done()]]
        _, got = await self.show("mute yourself")
        self.assertEqual(said(got), ["That's a sign."])

    async def test_one_is_never_the_yes_to_a_question(self):
        answers = []

        async def asks():
            answers.append(await self.line.ask_person("Send it?"))
        Claude.script = [[words("Let me ask. "), asks, done()], [words("A pear. "), done()]]
        _, first = self.later("send it to Pat")
        await self.until(lambda: OWNER in self.phones.lines and self.line.waiting_answer)
        _, got = await self.show("yes")
        self.assertEqual(said(got), ["A pear."])
        await first
        self.assertNotIn("yes", answers)

    async def test_what_isnt_a_photo_is_turned_away(self):
        gif = base64.b64encode(b"GIF89a made up \xff\xd9").decode()
        for photo in ("", None, 7, "!!!!", gif, self.PHOTO[:-4], self.PHOTO + "\n"):
            self.assertEqual((await self.show(photo=photo))[0], 400, photo)
        self.assertEqual((await self.show(text="  "))[0], 400)
        with mock.patch.object(phone_turns, "PHOTO_MOST", 10):
            self.assertEqual((await self.show())[0], 400)
        self.assertEqual((await self.show(to="/say"))[0], 200)             # typed words are typed words
        self.assertIsInstance(Talker.made[-1].said[-1]["message"]["content"], str)


# ---- one message, one turn -------------------------------------------------------------------------------

class SentTwice(PhoneCase):
    async def test_the_same_id_is_the_same_answer(self):
        m = str(uuid.uuid4())
        first = await self.say("add milk", message=m, sound=True)
        for _ in range(2):
            self.assertEqual(await self.say("add milk", message=m.upper(), sound=True), first)
            await self.until(lambda: not self.phones.replies.live())       # and the same from what was kept
        self.assertEqual(len(Talker.made[-1].said), 1)
        self.assertEqual(len(self.kept()), 2)

    async def test_both_at_once(self):
        message, one = await self.hanging()
        two = asyncio.ensure_future(self.say("a long one", message=message))
        await asyncio.sleep(0.1)
        await self.post("/stop", {"id": message})
        self.assertEqual(await one, await two)
        self.assertEqual(len(Talker.made[-1].said), 1)

    async def test_the_rest_from_a_frame_on(self):
        m = str(uuid.uuid4())
        all_ = await self.say("hello", message=m, sound=True)
        for start in (0, 2, len(all_), len(all_) + 50):
            self.assertEqual(told((await self.get(f"/reply?id={m}&from={start}"))[2]), all_[start:])

    async def test_nobody_elses(self):
        m = str(uuid.uuid4())
        await self.say("hello", message=m)
        other = APhone("Sam's other phone").paired()
        self.refused(await self.get(f"/reply?id={m}", phone=other), 404)
        self.assertEqual((await self.post("/stop", {"id": m}, phone=other))[0], 404)
        got = await self.say("my own", message=m, phone=other)             # the same number from another phone is another message
        self.assertEqual(got[0], {"heard": "my own"})

    async def test_cut_off_by_a_restart_is_lost_and_never_done_again(self):
        message, task = await self.hanging()
        await self.shut()
        self.assertEqual((await task)[-1], {"done": "lost"})
        self.assertEqual(self.kept()[-1], (True, "It starts. [cut off]"))
        asked = len(Talker.made)
        await self.open()
        self.assertEqual((await self.say("a long one", message=message))[-1], {"done": "lost"})
        self.assertEqual(len(Talker.made), asked)

    async def test_the_program_killed_in_the_middle(self):
        m = str(uuid.uuid4())
        phone = devices.every()[0]
        json_state.write(phone_replies.Replies._record(phone_replies.Replies._key(phone, m)), {"state": "working"})
        self.assertEqual(await self.say("send it", message=m), [{"done": "lost"}])
        self.assertEqual(Talker.made, [])

    async def test_while_its_stopping_the_door_says_not_now(self):
        await self.shut()
        door = phone_door.Server(0, ME, phone_door.ROUTES + self.phones.routes())
        self.addCleanup(door.close)
        self.door = door
        for path, what in (("/say", {"id": str(uuid.uuid4()), "text": "hi"}), ("/answer", {"question": "0" * 8, "words": "yes"}),
                           (f"/talk?id={uuid.uuid4()}", A_SECOND)):
            self.assertEqual((await self.post(path, what))[0], 503, path)
        self.assertEqual(phone_replies._files(), [])                       # so it can be sent again after


# ---- cutting one off, and the buttons ---------------------------------------------------------------------------

class CuttingOff(PhoneCase):
    async def test_a_new_message_ends_the_last(self):
        _, first = await self.hanging()
        got = await self.say("never mind, this instead")
        self.assertEqual((await first)[-1], {"done": "stopped"})
        self.assertEqual(said(got), ["Sure."])
        self.assertEqual(self.kept(), [(False, "a long one"), (True, "It starts. [cut off]"),
                                       (False, "never mind, this instead"), (True, "Sure.")])

    async def test_many_at_once_answer_the_last_and_end_them_all(self):
        Claude.script = [[words("One. "), "hang"] for _ in range(5)]
        tasks = dict(self.later(f"message {i}") for i in range(5))
        await self.until(lambda: sum(t.done() for t in tasks.values()) == 4)
        left = next(m for m, t in tasks.items() if not t.done())
        await self.until(lambda: self.line.message == left and self.line.mouth.said)
        await self.post("/stop", {"id": left})
        self.assertEqual({(await t)[-1]["done"] for t in tasks.values()}, {"stopped"})

    async def test_something_said_earlier_never_cuts_off_whats_newer(self):
        go = threading.Event()
        self.addCleanup(go.set)
        self.patch(phone_turns, "_words_in", lambda clip: go.wait(5) and "the older one")
        older = asyncio.ensure_future(self.post(f"/talk?id={uuid.uuid4()}", A_SECOND))
        await self.until(lambda: self.phones.replies.live())
        message, newer = await self.hanging("the newer one")
        go.set()
        self.assertEqual(told((await older)[1])[-1], {"done": "stopped"})
        self.assertTrue(self.line.busy)
        await self.post("/stop", {"id": message})
        await newer
        self.assertNotIn((False, "the older one"), self.kept())

    async def test_saying_it_again_one_at_a_time(self):
        await self.say("hello")
        playing = []

        def slow(text, stopped):
            playing.append(text)
            try:
                while not stopped():
                    time.sleep(0.005)
                    yield 24000, np.ones(10, np.int16)
            finally:
                playing.pop()
        self.patch(phone_turns, "_make_sound", slow)
        again = [self.later("say that again", sound=True)[1] for _ in range(4)]
        await self.until(lambda: sum(t.done() for t in again) == 3 and len(playing) == 1)
        self.assertEqual(said(await self.say("something else")), ["Sure."])       # and a new message ends the last of them
        self.assertEqual({(await t)[-1]["done"] for t in again}, {"stopped"})

    async def test_stop_and_stop_talking(self):
        message, task = await self.hanging()
        self.assertEqual((await self.post("/stop", {"id": message}))[0], 200)
        self.assertEqual((await task)[-1], {"done": "stopped"})
        self.assertEqual((await self.post("/stop", {"id": message}))[0], 200)     # over already
        _, task = await self.hanging()
        self.assertEqual(await self.say("stop talking"), [{"heard": "stop talking"}, {"done": "answered"}])
        self.assertEqual((await task)[-1], {"done": "stopped"})

    async def test_only_the_sound_was_left(self):
        go = threading.Event()
        self.addCleanup(go.set)

        def slow(text, stopped):
            while not stopped() and not go.wait(0.01):
                yield 24000, np.ones(10, np.int16)
        self.patch(phone_turns, "_make_sound", slow)
        message, task = self.later("hello", sound=True)
        await self.until(lambda: (True, "Sure.") in self.kept())
        self.assertFalse(task.done())
        await self.post("/stop", {"id": message})
        self.assertEqual((await task)[-1], {"done": "stopped"})
        _, task = self.later("hello again", sound=True)
        await self.until(lambda: self.kept().count((True, "Sure.")) == 2)
        go.set()
        await self.say("something else")
        self.assertIn((await task)[-1]["done"], ("stopped", "answered"))

    async def test_say_that_again_and_mute(self):
        other = APhone("Sam's other phone").paired()
        await self.say("hello")
        turns = len(Talker.made[-1].said)
        self.assertEqual(said(await self.say("say that again")), ["Sure."])
        got = await self.say("mute yourself", sound=True)
        self.assertEqual(got, [{"heard": "mute yourself"}, {"muted": True}, {"said": "Muted.", "n": 1}, {"done": "answered"}])
        self.assertEqual(len(Talker.made[-1].said), turns)                 # none of that reached the conversation
        self.assertFalse([f for f in await self.say("hello", sound=True) if isinstance(f, int)])
        self.assertTrue([f for f in await self.say("hello", sound=True, phone=other) if isinstance(f, int)])
        got = await self.say("unmute yourself", sound=True)
        self.assertIn({"muted": False}, got)
        self.assertTrue([f for f in got if isinstance(f, int)])
        self.assertEqual(said(await self.say("say that again")), ["Sure."])        # the answer, never "Muted."

    async def test_muting_leaves_the_answer_going(self):
        message, task = await self.hanging(sound=True)
        await self.say("mute yourself")
        self.assertTrue(self.line.busy)
        self.assertTrue(self.line.mouth.muted)
        await self.post("/stop", {"id": message})
        await task

    async def test_the_programs_own_phrases(self):
        await self.say("hello")
        with mock.patch.object(desk.Desk, "clear") as clear:
            self.assertEqual(said(await self.say("clear the session")), ["Cleared. We're starting fresh."])
        clear.assert_awaited_once()
        self.assertEqual(said(await self.say("close that")), ["Sure."])    # a panel's words are the Mac's
        self.assertEqual(console.match("close that"), "panel:close:")
        self.assertIsNone(console.match("make the orb green", line=OWNER))


# ---- questions --------------------------------------------------------------------------------------------------

class Questions(PhoneCase):
    async def asking(self, question="Can I add that?", then=None, **kw):
        """A turn that asks something: (its id, the task, the question's id, the answers it got)."""
        got = []

        async def ask():
            got.append(await self.line.ask_person(question))
        Claude.script = [[ask if then is None else then, words("All right. "), done()]]
        message, task = self.later("add lunch on Friday", **kw)
        await self.until(lambda: self.phones.lines and self.line.waiting_answer)
        return message, task, self.line.asking["id"], got

    async def test_its_own_answer(self):
        _, task, q, got = await self.asking()
        self.assertEqual((await self.post("/answer", {"question": "0" * 8, "words": "yes"}))[0], 409)
        other = APhone("Sam's other phone").paired()
        self.assertEqual((await self.post("/answer", {"question": q, "words": "yes"}, phone=other))[0], 409)
        self.assertEqual(got, [])
        for _ in range(2):                    # sent twice, since the first answer to it may have been lost
            self.assertEqual((await self.post("/answer", {"question": q, "words": "yes"}))[0], 200)
        frames = await task
        self.assertEqual(got, ["yes"])
        self.assertIn({"ask": {"id": q, "text": "Can I add that?", "seconds": 300}, "n": 1}, frames)
        self.assertLess(frames.index({"settled": q}), frames.index({"said": "All right.", "n": 2}))
        self.assertEqual(self.kept(), [(False, "add lunch on Friday"), (True, "Can I add that?"), (False, "yes"),
                                       (True, "All right.")])
        self.assertEqual((await self.post("/answer", {"question": "1" * 8, "words": "yes"}))[0], 409)

    async def test_said_out_loud(self):
        _, task, q, got = await self.asking()
        self.patch(phone_turns, "_words_in", lambda clip: "")
        self.assertEqual(await self.post(f"/talk?answers={q}", A_SECOND), (200, b'{"heard": "", "ok": false}'))
        self.assertTrue(self.line.waiting_answer)
        self.patch(phone_turns, "_words_in", lambda clip: "go ahead")
        self.assertEqual(json.loads((await self.post(f"/talk?answers={q}", A_SECOND))[1]), {"heard": "go ahead", "ok": True})
        await task
        self.assertEqual(got, ["go ahead"])
        listened = self.patch(phone_turns, "_words_in", mock.Mock(return_value="yes"))
        self.assertEqual((await self.post("/talk?answers=" + "0" * 8, A_SECOND))[0], 409)
        listened.assert_not_called()

    async def test_a_yes_in_a_message_isnt_an_answer(self):
        _, task, q, got = await self.asking()
        await self.say("yes")
        self.assertEqual((await task)[-1], {"done": "stopped"})
        self.assertNotIn("yes", got)
        self.assertEqual((await self.post("/answer", {"question": q, "words": "yes"}))[0], 409)
        self.assertEqual(Talker.made[-1].said[-1]["message"]["content"][-3:], "yes")     # it's a message like any other

    async def test_no_answer_in_time_is_a_no(self):
        self.patch(phone_turns, "ANSWER_WAIT_S", 0.1)
        _, task, q, got = await self.asking()
        frames = await task
        self.assertEqual((got, frames[-1]), ([""], {"done": "answered"}))
        self.assertIn({"settled": q}, frames)
        self.assertEqual((await self.post("/answer", {"question": q, "words": "yes"}))[0], 409)

    async def test_two_at_once_are_put_one_after_another(self):
        got = {}

        async def both():
            async def one(what):
                got[what] = await self.line.ask_person(what)
            await asyncio.gather(one("Milk?"), one("Eggs?"))
        _, task, first, _ = await self.asking(then=both)
        await self.post("/answer", {"question": first, "words": "yes"})
        await self.until(lambda: self.line.asking and self.line.asking["id"] != first)
        await self.post("/answer", {"question": self.line.asking["id"], "words": "no"})
        await task
        self.assertEqual(got, {"Milk?": "yes", "Eggs?": "no"})

    async def test_one_waiting_its_turn_is_never_put_to_a_later_message(self):
        async def both():
            await asyncio.gather(self.line.ask_person("Milk?"), self.line.ask_person("Eggs?"))
        _, task, _, _ = await self.asking(then=both)
        self.assertEqual(said(await self.say("forget it")), ["Sure."])
        self.assertIsNone(self.line.asking)
        self.assertNotIn((True, "Eggs?"), self.kept())
        await task

    async def test_the_conversations_own_questions_come_this_way(self):
        got = []

        async def send():
            got.append(await self.line.desk.brain._permit(MAIL_SEND, {"to": "robin@example.com", "body": "Hi"}, None))
        _, task, q, _ = await self.asking(then=send)
        await self.post("/answer", {"question": q, "words": "no"})
        frames = await task
        self.assertIn("Gmail", next(f["ask"]["text"] for f in frames if "ask" in f))
        self.assertEqual(type(got[0]).__name__, "PermissionResultDeny")


class Spending(PhoneCase):
    """Asked with the real tool, in the middle of a turn."""

    async def paying(self, uses=1):
        out = []
        with mock.patch("claude_agent_sdk.create_sdk_mcp_server", side_effect=lambda **kw: kw["tools"]):
            tool = {t.name: t for t in spend_gate.server(OWNER, lambda q: self.line.ask_person(q))}["ask_to_spend"]

        async def spend():
            out.append(str(await tool.handler({"what": "more searches", "most_dollars": 1, "service": "brave-search",
                                               "uses": uses})))
        Claude.script = [[spend, words("Right. "), done()]]
        _, task = self.later("search for more")
        await self.until(lambda: self.phones.lines and self.line.asking)
        return task, self.line.asking["id"], out

    def state(self):
        with spend_gate._records() as all_:
            return all_[-1]["state"]

    async def test_yes_to_that_question(self):
        task, q, out = await self.paying()
        self.assertEqual(self.state(), "waiting")
        await self.post("/answer", {"question": q, "words": "yes"})
        frames = await task
        ask = next(f["ask"]["text"] for f in frames if isinstance(f, dict) and "ask" in f)
        self.assertEqual(ask, "Can I spend up to $1.00 on Brave web searches past the free ones, for: more searches?")
        self.assertIn("They said yes", out[0])
        self.assertTrue(spend_gate.approved("brave-search", OWNER, 1))

    async def test_anything_else_is_a_no(self):
        for words_ in ("no", "how much is that?", "yes but not today"):
            task, q, out = await self.paying()
            await self.post("/answer", {"question": q, "words": words_})
            await task
            self.assertEqual((self.state(), "nothing is spent" in out[0]), ("no", True), words_)

    async def test_moving_on_or_saying_so_in_a_message_is_a_no(self):
        task, q, _ = await self.paying()
        await self.say("yes, spend it")
        await task
        self.assertEqual(self.state(), "no")
        self.assertFalse(spend_gate.approved("brave-search", OWNER, 0.01))

    async def test_a_yes_is_good_only_while_the_line_is_theirs(self):
        task, q, _ = await self.paying()
        await self.post("/answer", {"question": q, "words": "yes"})
        await task
        rid = spend_gate.approved("brave-search", OWNER, 1)
        self.assertTrue(rid)
        for change in ({"person": "alex"}, {"on": [f for f in HOUSE["lines"][OWNER]["on"] if f != "paid"]}):
            d = copy.deepcopy(HOUSE)
            d["lines"][OWNER].update(change)
            hh.save(d)
            self.assertFalse(spend_gate.approved("brave-search", OWNER, 0.01), change)
            with self.assertRaises(spend_gate.Refused):
                spend_gate.use(rid, "brave-search", 0.01)
        hh.save(HOUSE)
        spend_gate.use(rid, "brave-search", 0.01)

    async def test_after_a_web_page_it_may_still_ask(self):
        await self.say("look something up")
        guard = self.line.desk.brain.guard
        guard.begin("look something up")
        guard.took_in("a web search")
        self.assertEqual(await self.call(self.line.desk.brain, "mcp__spend__ask_to_spend", what="x"), "")
        self.assertIn("needs the person's own words", await self.call(self.line.desk.brain, MAIL_SEND, to="x"))

    async def test_the_line_hands_its_own_question_over(self):
        given = {}

        def tools(line, ask=None, phone=None):
            given[line] = ask
            return {}
        line = phone_turns.PhoneLine(OWNER, tools)
        self.assertEqual(given, {OWNER: line.ask_person})


# ---- whose line it is, and letting it go ----------------------------------------------------------------------------

class TheLine(PhoneCase):
    def hand_on(self, person="alex"):
        d = copy.deepcopy(HOUSE)
        d["lines"][OWNER]["person"] = person
        hh.save(d)

    async def test_a_phone_taken_off_ends_its_answer(self):
        _, task = await self.hanging()
        task.add_done_callback(lambda t: t.exception())                    # its door is shut in the middle
        devices.remove(self.phone.id)
        await self.until(lambda: not self.line.busy)

    async def test_the_line_changing_hands_keeps_nothing_in_the_next_ones(self):
        _, task = await self.hanging()
        task.add_done_callback(lambda t: t.exception())
        self.hand_on()
        await self.until(lambda: not self.line.busy)
        self.assertEqual(self.kept(), [])                                  # Alex's conversation starts empty
        self.assertEqual((await self.get("/thread"))[0], 401)

    async def test_the_next_ones_never_hear_the_last_ones(self):
        await self.say("hello")
        self.hand_on()
        theirs = APhone("Alex's phone", "alex@example.com").paired()
        got = await self.say("say that again", phone=theirs)
        self.assertEqual(said(got), ["Sure."])                             # asked of their own conversation
        self.assertEqual(self.kept(), [(False, "say that again"), (True, "Sure.")])

    async def test_nor_when_finished_jobs_are_asked_for_first(self):
        await self.say("hello")
        self.hand_on()
        theirs = APhone("Alex's phone", "alex@example.com").paired()
        phone = next(p for p in devices.every() if p.id == theirs.id)
        await self.line.tell(phone, str(uuid.uuid4()), phone_replies.Reply("x"), False)
        self.assertEqual(self.line._last, [])

    async def test_taken_off_while_it_was_being_made_out(self):
        go = threading.Event()
        self.addCleanup(go.set)
        self.patch(phone_turns, "_words_in", lambda clip: go.wait(5) and "clear the session")
        task = asyncio.ensure_future(self.post(f"/talk?id={uuid.uuid4()}", A_SECOND))
        task.add_done_callback(lambda t: t.exception())
        await self.until(lambda: self.phones.replies.live())
        reply = self.phones.replies.live()[0]
        devices.remove(self.phone.id)
        go.set()
        await self.until(lambda: reply.done)
        self.assertEqual((reply.done, Talker.made, self.kept()), ("stopped", [], []))

    async def test_summing_up_on_one_line_never_holds_up_the_rest(self):
        await self.say("hello")
        self.line.used -= phone_turns.IDLE_S + 1
        async with self.line._opening:
            self.assertFalse(await asyncio.wait_for(self.line.let_go_if_idle(), 1))

    async def test_let_go_when_idle_and_opened_again(self):
        self.assertEqual(self.phones.lines, {})                            # nothing is opened before anybody asks
        await self.say("hello")
        self.assertFalse(await self.line.let_go_if_idle())
        self.line.used -= phone_turns.IDLE_S + 1
        await self.until(lambda: self.line.desk.brain is None)
        self.assertFalse(Talker.made[0].open)
        self.assertEqual(said(await self.say("hello again")), ["Sure."])

    async def test_a_phone_is_somebody_being_answered(self):
        quiet = lambda: [r for r in line_quiet.busy_reasons() if "phone message" in r]     # noqa: E731
        message, task = await self.hanging()
        self.assertEqual(quiet(), ["1 phone message is being answered"])
        await self.post("/stop", {"id": message})
        await task
        await self.until(lambda: not quiet())
        with mock.patch.object(phone_replies, "working", side_effect=PermissionError):
            self.assertTrue([r for r in line_quiet.busy_reasons() if "couldn't be looked at" in r])

    async def test_the_conversation_a_page_at_a_time(self):
        clock = itertools.count(time.time() - 100, 0.07)                   # some of them share a time
        with mock.patch.object(json_state, "time", mock.Mock(time=lambda: next(clock))):
            for i in range(250):
                transcript.append(OWNER, bool(i % 2), f"line {i}", "Sam's test phone")
        got, before, pages = [], "", 0
        while True:
            page = json.loads((await self.get("/thread" + (f"?before={before}" if before else "")))[2])
            got, pages = [e["text"] for e in page["entries"]] + got, pages + 1
            if not page["more"]:
                break
            before = page["entries"][0]["at"]
        self.assertEqual(got, [f"line {i}" for i in range(250)])
        self.assertLessEqual(pages, 4)

    async def test_finished_jobs(self):
        job = add()
        Claude.script = [[words("Three cleaners quoted. "), done()]]
        ask = lambda: self.post("/finished", {"id": str(uuid.uuid4()), "sound": False})     # noqa: E731
        self.assertEqual(told((await ask())[1]), [{"done": "nothing"}])
        deferred._set(OWNER, job["id"], state=deferred.DONE, result="Three cleaners quoted.", finished_at=time.time())
        Claude.script = [[words("Three cleaners quoted. "), done()]]
        self.assertEqual(told((await ask())[1]), [{"said": "Three cleaners quoted.", "n": 1}, {"done": "answered"}])
        self.assertEqual(self.kept(), [(True, "Three cleaners quoted.")])
        self.assertEqual(told((await ask())[1]), [{"done": "nothing"}])    # told once
        message, task = await self.hanging()
        self.assertEqual(told((await ask())[1]), [{"done": "busy"}])       # and never over somebody's answer
        self.assertTrue(self.line.busy)
        await self.post("/stop", {"id": message})
        await task

    async def test_finished_jobs_cut_off_while_being_claimed_go_back(self):
        job = add()
        deferred._set(OWNER, job["id"], state=deferred.DONE, result="Three quoted.", finished_at=time.time())
        await self.say("hello")
        claiming, go = threading.Event(), threading.Event()
        self.addCleanup(go.set)
        claim = self.line.desk._claim

        def slow(bound):
            claiming.set()
            go.wait(5)
            return claim(bound)
        self.line.desk._claim = slow
        asked = asyncio.ensure_future(self.post("/finished", {"id": str(uuid.uuid4())}))
        await self.until(claiming.is_set)
        self.line.task.cancel()
        go.set()
        self.assertEqual(told((await asked)[1])[-1], {"done": "stopped"})
        self.assertEqual([j["id"] for j in deferred.undelivered(OWNER)], [job["id"]])

    async def test_finished_jobs_only_with_jobs_on(self):
        self.switch(OWNER, [f for f in HOUSE["lines"][OWNER]["on"] if f != "jobs"])
        self.assertEqual((await self.post("/finished", {"id": str(uuid.uuid4())}))[0], 404)


class NotesFromAPhone(PhoneCase):
    async def test_the_tool_is_in_the_conversation(self):
        await self.say("hello")
        opts = Talker.made[-1].options
        self.assertIn("notes", opts.mcp_servers)
        self.assertNotIn("Bash", opts.tools)
        self.assertIn("search_notes", opts.system_prompt["append"])
        b = self.line.desk.brain
        self.assertEqual(await self.call(b, "mcp__notes__read_note", note="Lists.md"), "")
        self.assertEqual(await self.call(b, "Read", file_path="x"), lockdown.DESK_ON_A_PHONE)
        self.assertIn("Written", notes_tool.write_note(OWNER, {"note": "Lists.md", "text": "- milk"}))
        self.assertIn("- milk", notes_tool.read_note(OWNER, {"note": "Lists.md"}))

    def test_switched_off_on_the_menu(self):
        self.switch(OWNER, [f for f in HOUSE["lines"][OWNER]["on"] if f != "notes"])
        self.assertEqual(notes_tool.servers(OWNER), {})
        self.assertTrue(lockdown.refused(OWNER, "mcp__notes__read_note"))
        self.assertNotIn("search_notes", desk.instruction(OWNER))

    def test_what_a_job_from_a_phone_is_told(self):
        job = add()
        at_mac, phone = (deferred.prompt({**job, "line": line}) for line in ("mac", OWNER))
        self.assertIn("commands that only look", at_mac)
        self.assertNotIn("commands that only look", phone)
        self.assertIn("It has no shell", phone)
        self.assertIn("write_note", phone)


# ---- what's kept, by itself -----------------------------------------------------------------------------------------

class Kept(PhoneCase):
    async def asyncSetUp(self):
        self.replies, self.one = phone_replies.Replies(), devices.every()[0]

    async def asyncTearDown(self):
        self.replies.settle()

    def made(self, *sound, how="answered"):
        m = str(uuid.uuid4())
        reply, new = self.replies.begin(self.one, m)
        self.assertTrue(new)
        reply.add(said="Hello.", n=1)
        reply.add(sound=1, rate=24000)
        for s in sound:
            reply.sound(s)
        reply.finish(how)
        self.replies.settle()
        return m, reply

    def test_kept_as_it_was(self):
        m, reply = self.made(b"\1\0" * 50)
        self.assertEqual(self.replies.live(), [])
        kept = phone_replies.Replies().find(self.one, m)
        self.assertEqual((kept.done, kept.frames()), ("answered", reply.frames()))
        for f in phone_replies.folder().iterdir():
            self.assertTrue(private_logs.is_private(f))
            self.assertNotIn(m, f.name)

    def test_nothing_comes_after_the_last_frame(self):
        _, reply = self.made()
        n = len(reply.frames())
        reply.add(said="more", n=2)
        reply.finish("trouble")
        self.assertEqual((len(reply.frames()), reply.done), (n, "answered"))

    def test_nothing_done_leaves_nothing_behind(self):
        for how in ("nothing", "busy"):
            m, _ = self.made(how=how)
            self.assertIsNone(self.replies.find(self.one, m))
        self.assertEqual(phone_replies._files(), [])
        old, _ = self.replies.begin(self.one, m)
        old.finish("busy")
        self.replies.settle()
        again, new = self.replies.begin(self.one, m)                       # the same id may be used again then,
        self.replies._save(old)                                            # and the old one's late save leaves it be
        self.assertTrue(new)
        self.assertIs(self.replies.find(self.one, m), again)
        self.assertEqual(len(phone_replies._files()), 1)

    def test_only_so_many_in_a_day(self):
        self.patch(phone_replies, "MOST_MESSAGES", 2)
        first, _ = self.made()
        self.made()
        with self.assertRaises(OSError):
            self.replies.begin(self.one, str(uuid.uuid4()))
        self.assertFalse(self.replies.begin(self.one, first)[1])

    def test_a_full_disk_never_makes_it_happen_twice(self):
        m = str(uuid.uuid4())
        reply, _ = self.replies.begin(self.one, m)
        self.patch(phone_replies, "log", lambda _: None)
        with mock.patch.object(phone_replies.private_logs, "write_bytes", side_effect=OSError):
            reply.finish("answered")
            self.replies.settle()
        self.assertEqual(self.replies.begin(self.one, m), (reply, False))
        self.replies.touch()
        self.replies.settle()
        self.assertEqual((self.replies.live(), phone_replies.Replies().find(self.one, m).done), ([], "answered"))

    def test_a_day_and_no_longer(self):
        m, _ = self.made(b"\1\0")
        self.replies.tidy(time.time() + phone_replies.KEPT_S - 60)
        self.assertTrue(self.replies.find(self.one, m))
        self.replies.tidy(time.time() + phone_replies.KEPT_S + 60)
        self.assertEqual(phone_replies._files(), [])

    def test_too_much_sound_drops_the_oldest(self):
        self.patch(phone_replies, "MOST_KEPT", 3000)
        first, _ = self.made(b"\1\0" * 900)
        time.sleep(0.02)
        second, _ = self.made(b"\1\0" * 900)
        self.replies.tidy()
        self.assertEqual(told(b"".join(self.replies.find(self.one, first).frames())), [{"done": "gone"}])
        self.assertEqual(self.replies.find(self.one, second).done, "answered")
        self.assertFalse(self.replies.begin(self.one, first)[1])           # gone, and still never done again

    def test_a_damaged_one(self):
        m, _ = self.made(b"\1\0" * 50)
        f = next(f for f in phone_replies.folder().iterdir() if f.suffix == ".bin")
        f.write_bytes(f.read_bytes()[:-3])
        self.assertEqual(self.replies.find(self.one, m).done, "gone")
        for bad in (b"J", b"X\0\0\0\0", b"J\0\0\0\5{}"):
            with self.assertRaises(ValueError):
                phone_replies.frames_in(bad)

    def test_a_still_one_keeps_the_line_open(self):
        reply, _ = self.replies.begin(self.one, str(uuid.uuid4()))
        follow = reply.follow(still_s=0.01)
        self.assertEqual(next(follow), phone_replies.STILL)
        reply.finish("answered")
        self.assertEqual(told(b"".join(follow)), [{"done": "answered"}])

    def test_working_ones_are_counted_while_theyre_fresh(self):
        self.replies.begin(self.one, str(uuid.uuid4()))
        self.assertEqual(phone_replies.working(), 1)
        self.assertEqual(phone_replies.working(time.time() + phone_replies.FRESH_S + 5), 0)
        self.made()
        self.assertEqual(phone_replies.working(), 1)

    def test_whoever_is_at_the_mac_goes_first(self):
        turns, order, held = models.Turns(), [], threading.Event()

        def one(name, phone):
            with turns.one(phone):
                order.append(name)

        def first():
            with turns.one():
                held.set()
                time.sleep(0.1)
        threads = [threading.Thread(target=first)]
        threads[0].start()
        held.wait(2)
        for name, phone in (("phone", True), ("the Mac", False)):
            threads.append(threading.Thread(target=one, args=(name, phone)))
            threads[-1].start()
            time.sleep(0.02)
        for t in threads:
            t.join(5)
        self.assertEqual(order, ["the Mac", "phone"])


# ---- somebody else's phone, and room for them all -------------------------------------------------------------------

class Several(PhoneCase):
    """Four adults, each with a phone and a Tailscale login of their own."""
    WHO = ("sam", "alex", "kim", "pat")

    def setUp(self):
        super().setUp()
        d = copy.deepcopy(HOUSE)
        for who in ("kim", "pat"):
            d["people"][who] = {"name": f"{who.title()} Example", "tier": "adult"}
            d["lines"][f"{who}-phone"] = {"person": who, "device": "their phone", "on": []}
        hh.save(d)
        hh.answer("pat", on=["jobs"])
        self.theirs = {"sam": self.phone, **{who: APhone(f"{who}'s phone", f"{who}@example.com").paired(f"{who}-phone")
                                             for who in self.WHO[1:]}}
        self.patch(phone_turns, "ROOM_S", 0.3)
        self.patch(phone_turns, "ROOM_LOOK_S", 0.02)

    async def says(self, who, text="hello"):
        return said(await self.say(text, phone=self.theirs[who]))

    async def busy(self, who):
        """One whose answer has begun and doesn't end."""
        Claude.script = [[words("It starts. "), "hang"]]
        message, task = self.later("a long one", phone=self.theirs[who])
        await self.until(lambda: (at := self.phones.lines.get(f"{who}-phone")) and at.message == message and at.mouth.said)
        task.add_done_callback(lambda t: t.cancelled() or t.exception())
        return message, task

    def awake(self):
        return {line for line, at in self.phones.lines.items() if at.awake}

    async def test_each_has_a_conversation_of_their_own(self):
        await self.says("sam", "a secret of Sam's")
        await self.says("alex", "a secret of Alex's")
        self.assertEqual(self.kept(), [(False, "a secret of Sam's"), (True, "Sure.")])
        self.assertEqual(self.kept("alex-phone"), [(False, "a secret of Alex's"), (True, "Sure.")])
        got = json.loads((await self.get("/thread", self.theirs["alex"]))[2])
        self.assertNotIn("Sam", str(got["entries"]))
        for made, line in zip(Talker.made, (OWNER, "alex-phone")):
            self.assertEqual("Alex Example" in made.options.system_prompt["append"], line == "alex-phone")

    async def test_the_one_idle_longest_makes_room(self):
        for who in ("alex", "sam", "kim"):
            await self.says(who)
        await self.says("alex")                                            # so Sam's has been idle longest
        self.assertEqual(self.awake(), {OWNER, "alex-phone", "kim-phone"})
        self.assertEqual(await self.says("pat"), ["Sure."])
        self.assertEqual(self.awake(), {"alex-phone", "kim-phone", "pat-phone"})
        self.assertEqual(await self.says("sam"), ["Sure."])                # and it's opened again when it's asked
        self.assertEqual(len(self.awake()), 3)

    async def test_with_all_three_in_the_middle_of_something(self):
        for who in self.WHO[:3]:
            await self.busy(who)
        self.assertEqual(await self.says("pat", "is there room?"), [phone_turns.NO_ROOM])
        self.assertEqual((self.kept("pat-phone"), len(self.awake())), ([], 3))       # nothing of it was in a conversation
        status, raw = await self.post("/finished", {"id": str(uuid.uuid4())}, self.theirs["pat"])
        self.assertEqual((status, told(raw)[-1]), (200, {"done": phone_turns.BUSY}))
        self.patch(phone_turns, "ROOM_S", 5)
        waiting = asyncio.ensure_future(self.says("pat"))
        await asyncio.sleep(0.1)
        self.assertFalse(waiting.done())
        await self.post("/stop", {"id": self.phones.lines["kim-phone"].message}, self.theirs["kim"])
        self.assertEqual(await waiting, ["Sure."])                         # one of them ended while it waited

    async def test_with_no_room_stopping_and_muting_still_work(self):
        hh.answer("pat", on=["jobs", "hands_free"])
        for who in self.WHO[:3]:
            await self.busy(who)
        ended = []
        self.patch(self.phones.talks, "end", lambda phone: ended.append(phone.id))
        rows = await self.say("stop listening", phone=self.theirs["pat"])
        self.assertIn({"hands_free": "off"}, [{k: r[k]} for r in rows for k in r if k == "hands_free"])
        self.assertEqual(ended, [self.theirs["pat"].id])
        self.assertEqual(said(rows), [handsfree.SAYS["off"]])
        self.assertEqual(said(await self.say("mute yourself", phone=self.theirs["pat"])), ["Muted."])
        self.assertIn(self.theirs["pat"].id, self.phones.lines["pat-phone"]._muted)
        line = self.phones.lines["pat-phone"]
        self.assertTrue(line.needs_no_room("Stop sharing my location. Stop listening.", "", mock.Mock(source="wake")))
        self.assertFalse(line.needs_no_room("say that again", "", None))        # there's nothing to say again
        self.assertFalse(line.needs_no_room("what's for dinner", "", None))
        self.assertEqual(len(self.awake()), 3)

    async def test_with_no_room_the_end_of_a_message_still_stops_it(self):
        hh.answer("pat", on=["hands_free"])
        line = self.phones.line(devices.of("pat")[0])
        for source, heard in ((handsfree.WAKE, True), (handsfree.FOLLOW, False)):
            told_it, ended = [], []
            line.ended = ended.append
            reply = mock.Mock(add=lambda **k: told_it.append(k))
            await line.no_room(devices.of("pat")[0], reply, "Is it raining? Stop listening.", False, "", mock.Mock(source=source))
            self.assertEqual((told_it[0], len(ended)), ({"hands_free": "off"}, 1), source)
            self.assertEqual(any("heard" in k for k in told_it), heard, source)

    async def test_two_at_once_dont_both_take_the_last_place(self):
        for who in ("sam", "alex"):
            await self.busy(who)
        Claude.script = []
        got = await asyncio.gather(self.says("kim"), self.says("pat"))
        self.assertEqual(got, [["Sure."], ["Sure."]])
        self.assertLessEqual(len(self.awake()), 3)

    async def test_nobody_elses_message_ends_an_answer(self):
        message, _ = await self.busy("alex")
        status, _ = await self.post("/stop", {"id": message}, self.theirs["sam"])
        self.assertEqual(status, 404)
        self.assertTrue(self.phones.lines["alex-phone"].busy)

    async def test_while_the_wall_check_has_theirs_shut(self):
        self.patch(line_walls_check, "closed", lambda line, *items: line != OWNER)
        got = await self.says("alex", "anything")
        self.assertTrue(got and "Sure." not in got, got)
        self.assertEqual([m for m in Talker.made if m.said], [])           # no model heard it
        self.assertEqual((await self.get("/thread", self.theirs["alex"]))[0], 503)
        self.assertEqual(await self.says("sam"), ["Sure."])


if __name__ == "__main__":
    unittest.main()
