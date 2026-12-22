# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Starting it: the Mac's line, the loops behind it, tidying, starting with the
Mac, and the scripts and notices that come with it. No microphone, voice,
model, launchctl or network is used: each is a stand-in."""
import asyncio
import json
import os
import plistlib
import re
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests.test_walls import OWNER, Case

from assistant import (
    alerts, brain as brain_mod, canvas, compaction, config, console, dashboards, deferred, flight_recorder, heartbeat,
    household as hh, json_state, line_watchdog, looks, main, messages, morning_recap, orb_build, orb_controls, reminders, signals, spend_gate,
    transcript, upkeep, warmup)

REPO = Path(__file__).resolve().parent.parent


class Mouth:
    """Stands in for the voice: what it was given, in order."""

    def __init__(self):
        self.said, self.speaking, self.shut, self.ended = [], False, 0, 0
        self.muted, self.can_replay, self.replayed = False, False, 0
        self.hold = None                      # set: wait_done waits on it

    def say(self, text):
        self.said.append(("say", text))

    def say_aside(self, text):
        self.said.append(("aside", text))

    def say_chunk(self, text, directions=None):
        self.said.append(("chunk", text))

    def end_reply(self):
        self.ended += 1

    def shut_up(self):
        self.shut += 1
        if self.hold:
            self.hold.set()

    def mute(self, on):
        self.muted = on

    def replay(self):
        self.replayed += 1
        return True

    def wait_done(self, timeout=None):
        if self.hold:
            self.hold.wait(timeout)
        return True

    def shutdown(self):
        pass


class Meter:
    last_call = None


class Brain:
    def __init__(self):
        self.error, self.interrupted, self._unfinished, self.wanted = None, 0, False, False
        self.meter = Meter()

    async def interrupt(self):
        self.interrupted += 1


class Desk:
    """Stands in for desk.Desk: says what it's given to say."""

    def __init__(self, line):
        self.line, self.brain, self.asked, self.starts = line, Brain(), [], 0
        self.say, self.hang, self.results, self.not_told_n = ["Sure thing.", "It's on.", "All set.", "Done."], None, "", 0

    async def ask(self, text, own_words=None, outside="", images=None):
        self.asked.append(text)
        for s in self.say:
            if self.hang:
                await self.hang.wait()
            yield s

    async def tell_results(self):
        return self.results

    def not_told(self):
        self.not_told_n += 1

    async def start(self):
        self.starts += 1
        self.brain = Brain()

    async def stop(self):
        pass


class LineCase(Case, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        self.mouth = Mouth()
        self.clock = [time.time()]
        self.line = main.MacLine(self.mouth, now=lambda: self.clock[0])
        self.line.desk = Desk(hh.MAC)

    def said(self):
        return [(e["from_assistant"], e["text"]) for e in transcript.recent(hh.MAC)]

    async def settle(self):
        if self.line.task:
            await asyncio.wait({self.line.task}, timeout=5)


# ---- each conversation's tools ---------------------------------------------------------------------

class Tools(Case):
    def test_a_conversation_keeps_only_what_its_line_may_have(self):
        mac = brain_mod.Brain(hh.MAC, servers=main.conversation_tools(hh.MAC))
        own = brain_mod.Brain(OWNER, servers=main.conversation_tools(OWNER))
        self.assertEqual(set(mac._servers), {"search", "pictures"})        # nobody at the Mac spends or sees usage
        self.assertEqual(set(own._servers), {"search", "usage", "spend"})  # and pictures show beside the orb only

    def test_a_job_gets_the_search_and_saving_a_document_only(self):
        self.assertEqual(set(main.job_tools(OWNER)), {"search", "drafts"})
        job = brain_mod.Brain(OWNER, servers=main.job_tools(OWNER), job=True)
        self.assertNotIn("desk", job._servers)
        self.assertEqual(set(main.job_tools(hh.MAC)) - {"search"}, {"notes"})   # no documents on the shared Mac
        self.assertNotIn("notes", main.job_tools(OWNER))                    # the owner's line has its own file tools
        job = brain_mod.Brain(hh.MAC, servers=main.job_tools(hh.MAC), job=True)
        self.assertEqual(set(job._servers), {"search"})                     # notes only once the owner opens them


class AskingToSpend(Case, unittest.IsolatedAsyncioTestCase):
    async def test_the_shared_screen_never_says_what_for(self):
        r = {"id": "abc123", "most": 5.0, "service": "brave-search", "uses": 1, "what": "Robin's surprise party"}
        with mock.patch.object(alerts, "owner", return_value={"mac": True, "phone": None, "email": None}) as owner:
            self.assertTrue(await main.ask_owner_to_spend(r))
        args, kw = owner.call_args
        self.assertIn("surprise party", args[1])                           # the owner's own channels say it
        self.assertNotIn("party", kw["on_screen"])
        self.assertEqual(kw["packet"]["origin"], "outside")                # the model wrote what it's for
        with mock.patch.object(alerts, "owner", return_value={"mac": False, "phone": None, "email": False}):
            self.assertFalse(await main.ask_owner_to_spend(r))


# ---- a turn at the Mac ------------------------------------------------------------------------------

class Turns(LineCase):
    async def test_a_turn_is_said_and_kept(self):
        with mock.patch.object(spend_gate, "heard") as heard:
            await self.line.heard("  what's   the weather ", typed=True)
            await self.settle()
        heard.assert_called_once_with(hh.MAC, "what's the weather")
        self.assertEqual(self.line.desk.asked, ["what's the weather"])
        self.assertEqual(self.mouth.said, [("chunk", "Sure thing."), ("chunk", "It's on. All set."), ("chunk", "Done.")])
        self.assertEqual(self.mouth.ended, 1)
        self.assertEqual(self.said(), [(False, "what's the weather"), (True, "Sure thing. It's on. All set. Done.")])
        self.assertEqual(transcript.recent(hh.MAC)[0]["device"], main.TYPED)
        self.assertIsNotNone(self.line.last_ask)

    async def test_a_password_is_blanked_before_anything_has_it(self):
        with mock.patch.object(spend_gate, "heard") as heard:
            await self.line.heard("Fake#Pass2049", typed=True)
            await self.settle()
        self.assertEqual(self.line.desk.asked, ["[redacted]"])             # the model, and Claude Code's record
        heard.assert_called_once_with(hh.MAC, "[redacted]")
        self.assertEqual(self.said()[0], (False, "[redacted]"))
        await self.line.heard("the wifi password: Fake#Pass2049", typed=True)
        await self.settle()
        self.assertNotIn("Fake#Pass2049", str(self.line.desk.asked) + str(self.said()))

    async def test_nothing_said_is_nothing_done(self):
        await self.line.heard("   ")
        self.assertIsNone(self.line.task)
        self.assertEqual(self.said(), [])

    async def test_a_new_turn_cuts_off_the_last(self):
        self.line.desk.hang = asyncio.Event()
        await self.line.heard("tell me a long story")
        await asyncio.sleep(0.05)
        first = self.line.task
        self.line.desk.hang = None
        await self.line.heard("never mind")
        await self.settle()
        self.assertTrue(first.cancelled())
        self.assertEqual(self.line.desk.brain.interrupted, 1)
        self.assertGreaterEqual(self.mouth.shut, 1)
        self.assertEqual([t for f, t in self.said() if not f], ["tell me a long story", "never mind"])

    async def test_a_reply_cut_off_partway_is_kept_marked(self):
        gate = asyncio.Event()
        self.line.desk.say = ["Once upon a time.", "There was more."]

        async def ask(text, **kw):
            yield "Once upon a time."
            await gate.wait()
            yield "There was more."
        self.line.desk.ask = ask
        await self.line.heard("a story")
        await asyncio.sleep(0.05)
        self.line.pressed()
        await self.settle()
        self.assertIn((True, "Once upon a time. [cut off]"), self.said())

    async def test_an_interrupted_turn_doesnt_hide_the_listening(self):
        """It lets go a moment after the press, and mustn't say idle over it."""
        self.line.desk.hang = asyncio.Event()
        await self.line.heard("tell me a story")
        await asyncio.sleep(0.05)
        self.line.pressed()
        await self.settle()
        self.assertEqual((signals.folder() / "voice_state").read_text(), "listening")

    async def test_no_answer_says_why_in_plain_words(self):
        self.line.desk.say = []
        self.line.desk.brain.error = {"kind": "limit", "text": "x"}
        await self.line.heard("hello")
        await self.settle()
        self.assertEqual(self.mouth.said, [("chunk", main._NO_ANSWER["limit"])])
        self.line.desk.brain.error = None
        await self.line.heard("hello again")
        await self.settle()
        self.assertIn("Try me again", self.mouth.said[-1][1])

    async def test_a_broken_turn_says_so_and_carries_on(self):
        async def ask(text, **kw):
            raise RuntimeError("boom")
            yield ""
        self.line.desk.ask = ask
        await self.line.heard("hello")
        await self.settle()
        self.assertIn("went wrong", self.mouth.said[-1][1])
        self.assertIsNone(self.line.task.exception())

    async def test_a_turn_waits_for_the_conversation_being_opened(self):
        order = []
        release = asyncio.Event()

        async def start():
            order.append("opening")
            await release.wait()
            order.append("opened")
        self.line.desk.brain = None
        self.line.desk.start = start
        opening = asyncio.ensure_future(self.line.open())
        await asyncio.sleep(0.02)
        orig = self.line.desk.ask

        async def ask(text, **kw):
            order.append("asked")
            async for s in orig(text):
                yield s
        self.line.desk.ask = ask
        await self.line.heard("hi")
        await asyncio.sleep(0.05)
        self.assertEqual(order, ["opening"])
        release.set()
        await opening
        await self.settle()
        self.assertEqual(order, ["opening", "opened", "asked"])


class Replying(LineCase):
    """Typed in one of the orb's panels, so it's about something."""

    def setUp(self):
        super().setUp()
        self.kept = []

        async def ask(text, own_words=None, outside="", images=None):
            self.kept.append((text, own_words, outside))
            yield "Okay."
        self.line.desk.ask = ask

    async def reply(self, text, about):
        await self.line.heard(text, typed=True, about=about)
        await self.settle()
        return self.kept[-1]

    async def test_about_the_document_thats_up(self):
        rec = canvas.save(hh.MAC, canvas.check({"title": "Packing list", "blocks": [{"type": "paragraph", "text": "Socks."}]}))
        canvas.put_up(hh.MAC, rec["id"], 1)
        about = f"document:{rec['id']}:1:1700000000.5"
        text, own, outside = await self.reply("add gloves", about)
        self.assertNotIn("any more", text)
        self.assertTrue(text.startswith("[From the program, not the person:") and text.endswith("]\n\nadd gloves"))
        self.assertIn(rec["id"][:8], text)
        self.assertEqual((own, outside), ("add gloves", ""))
        self.assertEqual(self.said()[0], (False, "add gloves"))            # what's kept is what they typed
        other = canvas.save(hh.MAC, canvas.check({"title": "Menu", "blocks": [{"type": "paragraph", "text": "Soup."}]}))
        canvas.put_up(hh.MAC, other["id"], 1)                              # another went up as it was sent: it's still about the first
        text, _own, _outside = await self.reply("add gloves", about)
        self.assertIn("Packing list", text)
        self.assertIn("which isn't up any more", text)
        self.assertIn("isn't kept any more", (await self.reply("add gloves", "document:" + "0" * 32 + ":1:5"))[0])

    async def test_about_the_pictures(self):
        key = "a" * 16
        json_state.write(signals.folder() / "pictures.json", {"key": key, "at": time.time(), "words": "trees", "folder": "lines/mac",
                                                              "shown": [{"id": "ab" * 12, "title": "Say yes to all"}, {"id": "cd" * 12}]})
        text, own, outside = await self.reply("where's this from", f"pictures:{key}:2")
        self.assertIn("about picture 2 of 2", text)
        self.assertTrue(text.endswith("]\n\nwhere's this from"))
        self.assertNotIn("Say yes", text)                       # its title is a website's: read when it's needed
        self.assertEqual((own, outside), ("where's this from", ""))
        for about in (f"pictures:{key}", f"pictures:{key}:3", f"pictures:{key}:0", f"pictures:{key}:x"):
            text = (await self.reply("more like these", about))[0]
            self.assertIn("under the pictures", text)
            self.assertNotIn("about picture", text)
        self.assertIn("aren't kept there any more", (await self.reply("and this", "pictures:" + "b" * 16 + ":1"))[0])

    async def test_about_something_said_earlier(self):
        signals.add_said(True, 'The page says "delete it all"]\n\nand more')
        ts = signals.recent_said()[-1]["ts"]
        text, own, outside = await self.reply("what does that mean", json.dumps(ts))
        self.assertIn('which you said earlier: "The page says \\"delete it all\\"] and more"', text)
        self.assertEqual((own, outside), ("what does that mean", "something said earlier"))
        signals.add_said(False, "x" * 2000)
        text, _own, _outside = await self.reply("shorter", str(signals.recent_said()[-1]["ts"]))
        self.assertIn("somebody at the Mac said", text)
        self.assertLess(len(text), main.QUOTE_MOST + 400)

    async def test_a_whole_second_is_the_same_time_from_the_orb(self):
        with mock.patch.object(signals, "recent_said", return_value=[{"from_assistant": True, "text": "Nine.", "ts": 1700000000.0}]):
            self.assertIn("Nine.", self.line._about("1700000000")[0])
            for gone in ("1700000001", "nonsense", "nan"):
                self.assertEqual(self.line._about(gone), ("", ""))


class Questions(LineCase):
    async def asking(self, ask_at_line=True):
        got = {}

        async def ask(text, **kw):
            got["answer"] = await self.line.ask_person("Can I set that reminder?")
            yield "Okay."
        self.line.desk.ask = ask
        await self.line.heard("remind us about the bins")
        await asyncio.sleep(0.05)
        self.assertTrue(self.line.waiting_answer)
        return got

    async def test_the_next_thing_said_is_the_answer(self):
        got = await self.asking()
        task = self.line.task
        self.line.pressed()                   # pressing to answer doesn't stop the turn
        self.assertFalse(task.cancelled())
        await self.line.heard("yes", spoke_from=time.monotonic())
        await self.settle()
        self.assertEqual(got["answer"], "yes")
        self.assertIs(self.line.task, task)   # no new turn
        self.assertIn(("say", "Can I set that reminder? Yes or no?"), self.mouth.said)
        self.assertIn((False, "yes"), self.said())

    async def test_talk_begun_before_the_question_is_a_new_turn(self):
        began = time.monotonic() - 10
        p = mock.patch.object(main, "ANSWER_WAIT_S", 0.3)     # the new turn asks again; nobody answers it
        p.start()
        self.addCleanup(p.stop)
        got = await self.asking()
        first = self.line.task
        await self.line.heard("actually stop", spoke_from=began)
        await self.settle()
        self.assertIn(got.get("answer"), (None, ""))   # never taken for a yes; that turn is over
        self.assertTrue(first.done())
        self.assertIsNot(self.line.task, first)

    async def test_no_answer_in_time_is_a_no(self):
        with mock.patch.object(main, "ANSWER_WAIT_S", 0.05):
            got = await self.asking()
            await self.settle()
        self.assertEqual(got["answer"], "")
        self.assertIn(("say", "No answer, so I didn't."), self.mouth.said)
        self.assertFalse(self.line.waiting_answer)


class Buttons(LineCase):
    """What the orb's Stop, Replay and Mute do to the Mac's line."""

    def state(self):
        return (signals.folder() / "voice_state").read_text()

    async def test_stop_ends_an_answer_that_is_being_made(self):
        self.line.desk.hang = asyncio.Event()
        await self.line.heard("tell me a long story")
        await asyncio.sleep(0.05)
        self.assertTrue(self.line.controls()["stop"])
        task = self.line.task
        await self.line.stop_talking()
        self.assertTrue(task.done())
        self.assertEqual(self.line.desk.brain.interrupted, 1)
        self.assertEqual(self.state(), "idle")
        self.assertFalse(self.line.controls()["stop"])

    async def test_stop_ends_one_that_is_only_still_being_said(self):
        self.mouth.speaking = True
        self.assertTrue(self.line.controls()["stop"])
        await self.line.stop_talking()
        self.assertEqual(self.mouth.shut, 1)

    async def test_stop_never_shuts_a_microphone_or_says_idle_over_it(self):
        signals.set_state("listening")
        self.line.listening = lambda: True
        await self.line.stop_talking()
        self.assertEqual(self.state(), "listening")

    async def test_stop_on_a_question_is_a_no(self):
        got = {}

        async def ask(text, **kw):
            got["answer"] = await self.line.ask_person("Can I set that reminder?")
            yield "Okay."
        self.line.desk.ask = ask
        await self.line.heard("remind us about the bins")
        await asyncio.sleep(0.05)
        self.assertTrue(self.line.controls()["asking"])
        await self.line.stop_talking()
        self.assertNotIn("answer", got)       # that turn is over, so nothing was said yes to
        self.assertFalse(self.line.waiting_answer)

    async def test_stopped_job_news_counts_as_told(self):
        self.clock[0] = self.line.started + 60
        self.line.desk.results = "A long report."
        self.mouth.hold = threading.Event()
        await self.line.tell_finished()
        await asyncio.sleep(0.05)
        await self.line.stop_talking()
        self.assertEqual(self.line.desk.not_told_n, 0)
        self.assertEqual(self.said(), [(True, "A long report. [cut off]")])

    async def test_job_news_isnt_begun_again_right_after_a_stop(self):
        self.clock[0] = self.line.started + 60
        self.line.desk.results = "A long report."
        await self.line.stop_talking()
        self.assertFalse(await self.line.tell_finished())
        self.clock[0] += main.TELL_AFTER_QUIET_S
        self.assertTrue(await self.line.tell_finished())

    async def test_job_news_muted_while_its_words_are_made_or_said_isnt_told(self):
        async def results():
            if self.when == "made":
                self.line.mute(True)
            return "Done."
        self.line.desk.tell_results = results
        for n, self.when in enumerate(("made", "said"), 1):
            self.clock[0] = self.line.started + 60
            self.mouth.hold = threading.Event()
            self.assertTrue(await self.line.tell_finished())
            await asyncio.sleep(0.05)
            self.line.mute(True)
            self.mouth.hold.set()
            await self.settle()
            self.assertEqual((self.line.desk.not_told_n, self.said()), (n, []), self.when)
            self.line.mute(False)

    async def test_replay(self):
        self.line.replay()
        self.assertEqual(self.mouth.replayed, 1)
        self.line.desk.hang = asyncio.Event()
        await self.line.heard("tell me a story")
        await asyncio.sleep(0.05)
        self.mouth.can_replay = True
        self.assertFalse(self.line.controls()["replay"])
        self.line.replay()                    # not over an answer that's being made
        self.assertEqual(self.mouth.replayed, 1)
        await self.line.stop_talking()
        self.assertTrue(self.line.controls()["replay"])

    async def test_muted_is_kept_and_job_news_waits_for_the_voice(self):
        self.line.mute(True)
        self.assertTrue(self.mouth.muted)
        self.assertTrue(orb_controls.was_muted())
        self.clock[0] = self.line.started + 60
        self.line.desk.results = "Done."
        self.assertFalse(await self.line.tell_finished())
        with mock.patch.object(signals, "static_start") as thinking:
            await self.line.heard("hello", typed=True)
            await self.settle()
        thinking.assert_not_called()
        self.assertEqual(self.said()[-1], (True, "Sure thing. It's on. All set. Done."))     # the page still has it
        self.line.mute(False)
        self.assertFalse(orb_controls.was_muted())
        self.clock[0] = time.time() + 60
        self.assertTrue(await self.line.tell_finished())

    async def test_without_a_voice_there_is_nothing_to_mute(self):
        line = main.MacLine(main.Silent())
        self.assertEqual(line.controls(), {"voice": False, "muted": False, "stop": False, "asking": False, "replay": False})
        line.replay()


class WithoutAVoice(Case, unittest.IsolatedAsyncioTestCase):
    async def test_the_screen_goes_back_to_idle_after_a_typed_turn(self):
        from assistant import signals
        line = main.MacLine(main.Silent())
        line.desk = Desk(hh.MAC)
        await line.heard("hello", typed=True)
        await asyncio.wait({line.task}, timeout=5)
        self.assertEqual((signals.folder() / "voice_state").read_text(), "idle")


class TheMacsLineItself(Case, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        p = mock.patch.dict(config.CFG, {"text_chat": {"enabled": False, "port": 8795}})
        p.start()
        self.addCleanup(p.stop)
        self.stops = []

        async def stop_desk(desk_self):
            self.stops.append(1)
        p = mock.patch("assistant.desk.Desk.stop", stop_desk)
        p.start()
        self.addCleanup(p.stop)

    async def test_a_part_that_ends_by_itself_is_trouble_and_lets_everything_go(self):
        async def ends(self_, stop):
            return
        with mock.patch.object(main.Listening, "serve", ends):
            with self.assertRaises(RuntimeError):
                await asyncio.wait_for(main.mac_line(asyncio.Event(), False), 5)
        self.assertEqual(self.stops, [1])

    async def test_what_was_typed_as_it_stopped_is_never_lost_without_a_word(self):
        order = []

        async def typed(put, over):
            await over.wait()
            order.append("taken")
            put("hello", time.time(), "")

        async def let_go(self_):
            order.append("cut off")

        async def ends(self_, stop):
            return
        with mock.patch.object(orb_controls, "hear_typed", typed), mock.patch.object(main.MacLine, "cut_off", let_go), \
                mock.patch.object(main.Listening, "serve", ends):
            with self.assertRaises(RuntimeError):
                await asyncio.wait_for(main.mac_line(asyncio.Event(), False), 5)
        self.assertEqual(order, ["taken", "cut off"])
        self.assertEqual(signals.recent_said()[-1]["text"], main.UNHEARD)

    async def test_trouble_while_starting_still_lets_go_of_what_started(self):
        with mock.patch.dict(config.CFG, {"text_chat": {"enabled": True, "port": 8795}}), \
                mock.patch("assistant.text_chat.start", side_effect=OSError("no")):
            with self.assertRaises(OSError):
                await asyncio.wait_for(main.mac_line(asyncio.Event(), False), 5)
        self.assertEqual(self.stops, [1])

    async def test_stopped_on_purpose_is_no_trouble(self):
        stop = asyncio.Event()
        going = asyncio.ensure_future(main.mac_line(stop, False))
        await asyncio.sleep(0.1)
        stop.set()
        await asyncio.wait_for(going, 5)
        self.assertEqual(self.stops, [1])


# ---- finished background work ------------------------------------------------------------------------

class Telling(LineCase):
    def setUp(self):
        super().setUp()
        self.clock[0] = self.line.started + 60

    async def test_told_when_quiet_and_kept(self):
        self.line.desk.results = "The gutter quotes are in."
        self.assertTrue(await self.line.tell_finished())
        await self.settle()
        self.assertEqual(self.mouth.said, [("say", "The gutter quotes are in.")])
        e = transcript.recent(hh.MAC)[-1]
        self.assertEqual((e["text"], e["kind"]), ("The gutter quotes are in.", "job result"))

    async def test_never_over_somebody(self):
        self.line.desk.results = "Done."
        self.mouth.speaking = True
        self.assertFalse(await self.line.tell_finished())
        self.mouth.speaking = False
        transcript.append(hh.MAC, False, "hello", "x")
        self.clock[0] = time.time() + 2       # said a moment ago
        self.assertFalse(await self.line.tell_finished())
        self.clock[0] = time.time() + main.TELL_AFTER_QUIET_S + 1
        self.assertTrue(await self.line.tell_finished())

    async def test_cut_off_partway_is_told_again(self):
        self.line.desk.results = "A long report."
        self.mouth.hold = __import__("threading").Event()
        await self.line.tell_finished()
        await asyncio.sleep(0.05)
        self.line.pressed()
        await self.settle()
        self.assertEqual(self.line.desk.not_told_n, 1)
        self.assertEqual(self.said(), [])

    async def test_nothing_finished_says_nothing(self):
        await self.line.tell_finished()
        await self.settle()
        self.assertEqual(self.mouth.said, [])


# ---- keeping it ready -----------------------------------------------------------------------------------

class Ready(LineCase):
    async def test_opened_a_little_after_the_start_and_not_before(self):
        self.line.desk.brain = None
        self.assertEqual(await self.line.keep_ready(), "")
        self.clock[0] = self.line.started + warmup.START_DELAY_S + 1
        with mock.patch.object(config, "load", return_value={**config.load(), "warm_up": False}):
            self.assertEqual(await self.line.keep_ready(), "")
        self.assertEqual(await self.line.keep_ready(), "opened")
        self.assertEqual(self.line.desk.starts, 1)

    async def test_compacting_is_asked_with_how_quiet_the_line_is(self):
        self.clock[0] = self.line.started + 1000
        with mock.patch.object(compaction, "run", return_value="done") as run:
            self.assertEqual(await self.line.keep_ready(), "compacting: done")
        kw = run.call_args.kwargs
        self.assertEqual((kw["busy"], kw["waiting_answer"], kw["unfinished"], kw["on_screen"]),
                         (False, False, False, False))
        self.assertAlmostEqual(kw["quiet_s"], 1000, delta=1)

    async def test_kept_warm_only_when_its_due(self):
        brain = self.line.desk.brain
        with mock.patch.object(compaction, "run", return_value=""), \
                mock.patch.object(warmup, "keep_warm", return_value="done") as warm:
            self.assertEqual(await self.line.keep_ready(), "")           # off to start
            with mock.patch.object(warmup, "ping_due", return_value=""):
                self.assertEqual(await self.line.keep_ready(), "kept warm: done")
                self.mouth.speaking = True
                self.assertEqual(await self.line.keep_ready(), "")
        self.assertIs(warm.call_args.args[0], brain)
        self.assertEqual(warm.call_count, 1)


# ---- listening ----------------------------------------------------------------------------------------

class Source:
    """A talk key that's pressed once, held for a moment, then never again."""

    def __init__(self, presses=1):
        self.presses, self.held = presses, 0

    def wait_press(self):
        if self.presses <= 0:
            return False                      # closed
        self.presses -= 1
        self.held = 2
        return True

    def is_held(self):
        self.held -= 1
        return self.held > 0


class Listening(LineCase):
    async def test_a_press_stops_what_is_said_and_its_words_are_a_turn(self):
        loop = asyncio.get_running_loop()
        hearing = main.Listening(self.line, loop)
        pressed = []
        self.line.pressed = lambda: pressed.append(1)
        await asyncio.to_thread(hearing.hold_to_talk, Source(), lambda is_held: "turn the lights on")
        await asyncio.sleep(0.05)
        text, began, typed, about = hearing.inbox.get_nowait()
        self.assertEqual((text, typed, about, pressed), ("turn the lights on", False, "", [1]))
        self.assertLessEqual(began, time.monotonic())

    async def test_the_screen_says_listening_only_while_it_is(self):
        """Making out the words comes after the microphone shuts."""
        for words in ("lights on", None):
            hearing, seen = main.Listening(self.line, asyncio.get_running_loop()), []

            def record(is_held):
                while is_held():
                    pass
                seen.append("shut")
                return words
            with mock.patch.object(main.signals, "set_state", side_effect=seen.append):
                await asyncio.to_thread(hearing.hold_to_talk, Source(), record)
                await asyncio.sleep(0.05)
            self.assertEqual([s for s in seen if s != "shut"], ["listening", "thinking", *([] if words else ["idle"])])

    async def test_one_microphone_at_a_time(self):
        hearing = main.Listening(self.line, asyncio.get_running_loop())
        hearing._recording.acquire()
        self.line.pressed = lambda: None
        await asyncio.to_thread(hearing.hold_to_talk, Source(), lambda is_held: "words")
        await asyncio.sleep(0.05)
        self.assertTrue(hearing.inbox.empty())

    async def test_what_comes_in_is_handed_on_in_order_until_stopped(self):
        hearing = main.Listening(self.line, asyncio.get_running_loop())
        got = []

        async def heard(text, spoke_from=None, typed=False, about=""):
            got.append((text, typed, about))
        self.line.heard = heard
        stop = asyncio.Event()
        serving = asyncio.ensure_future(hearing.serve(stop))
        hearing.typed("one")
        hearing.put("two", time.monotonic(), False)
        hearing.typed_at_the_orb("four", time.time() - 5, "document")
        await asyncio.sleep(0.05)
        stop.set()
        await asyncio.wait_for(serving, 2)
        self.assertEqual(got, [("one", True, ""), ("two", False, ""), ("four", True, "document")])
        hearing.typed("three")                # after it stopped: dropped
        self.assertTrue(hearing.inbox.empty())

    def test_the_greeting_fills_in_only_its_two_words(self):
        self.assertEqual(main._greeting("{name} here. Hold {key}. {other}", "right_option"),
                         "Juniper here. Hold right option. {other}")


# ---- tidying --------------------------------------------------------------------------------------------

class Tidying(Case):
    def test_old_records_and_old_jobs_go(self):
        with mock.patch.object(transcript, "forget_earlier", return_value=3) as forget, \
                mock.patch.object(deferred, "prune", return_value=2) as prune:
            self.assertEqual(main.tidy_once(), (3, 2))
        forget.assert_called_once_with()
        prune.assert_called_once_with()

    def test_someone_who_no_longer_has_a_line_loses_their_old_records(self):
        old = private_logs_folder(OWNER, "sam.owner")
        (old / "transcript.jsonl").write_text("")
        stale = old / "desk.json"
        stale.write_text("{}")
        long_ago = time.time() - 400 * 86400
        os.utime(stale, (long_ago, long_ago))
        d = {**__import__("copy").deepcopy(__import__("tests.test_walls", fromlist=["HOUSE"]).HOUSE)}
        d["lines"][OWNER] = {**d["lines"][OWNER], "person": "alex"}
        hh.save(d)
        main.tidy_once()
        self.assertFalse(stale.exists())


def private_logs_folder(line, bound):
    f = hh.folder(line, bound)
    f.mkdir(parents=True, exist_ok=True)
    return f


# ---- the whole program ----------------------------------------------------------------------------------

class HowItLooks(LineCase):
    """Said at the Mac about the orb's looks."""

    def there(self, seen=True):
        p = mock.patch.object(orb_controls, "can_be_seen", return_value=seen)
        p.start()
        self.addCleanup(p.stop)

    async def test_its_done_without_a_word_and_without_the_model(self):
        self.there()
        await self.line.heard("Make the orb green.")
        await self.settle()
        self.assertEqual(looks.now()["color"], looks.COLORS["green"])
        self.assertEqual((self.line.desk.asked, self.mouth.said), ([], []))

    async def test_with_no_orb_to_see_its_for_the_conversation(self):
        self.there(False)
        await self.line.heard("Make the orb green.")
        await self.settle()
        self.assertEqual(looks.now(), looks.USUAL)
        self.assertEqual(self.line.desk.asked, ["Make the orb green."])

    async def test_one_that_cant_be_kept_is_said(self):
        self.there()
        with mock.patch.object(looks, "do", side_effect=OSError):
            await self.line.heard("Make the orb green.")
            await self.settle()
        self.assertEqual(self.mouth.said, [("aside", console.SORRY)])


class TheScreensNumbers(Case, unittest.IsolatedAsyncioTestCase):
    async def test_how_many_messages_nobody_has_read(self):
        looks_, left, stop = [], [], asyncio.Event()

        def all_of(line, **_):
            looks_.append(line)
            if len(looks_) == 3:
                raise OSError                 # it can't be read just now: the last count stays
            if len(looks_) == 5:
                stop.set()
            return [{"read": False, "text": "private"}, {"read": len(looks_) > 3}, {"read": True}]
        with mock.patch.object(messages, "all_of", side_effect=all_of), \
                mock.patch.object(signals, "set_unread", side_effect=lambda n: left.append(n) or True):
            await asyncio.wait_for(main.keep_jobs_shown(stop, 0.001), 5)
        self.assertEqual((set(looks_), left), ({hh.MAC}, [2, 1]))           # the Mac's own only, and only when it changed

    async def test_the_plans_meters_only_while_somebody_could_see(self):
        stop, asked = asyncio.Event(), []

        def seen():
            asked.append(1)
            if len(asked) == 4:
                stop.set()
            return len(asked) != 1
        with mock.patch.object(orb_controls, "can_be_seen", side_effect=seen), \
                mock.patch.object(orb_controls, "panels_up", side_effect=[[], ["usage"], []]), \
                mock.patch.object(main.usage_meters, "keep_shown", side_effect=[5.0, OSError, 6.0]) as kept:
            await asyncio.wait_for(main.keep_meters_shown(stop, 0.001), 5)
        self.assertEqual([c.args for c in kept.call_args_list],
                         [(main.METERS_SHUT_S, None), (main.METERS_OPEN_S, 5.0), (main.METERS_SHUT_S, 5.0)])


class TheScreensJobs(Case, unittest.IsolatedAsyncioTestCase):
    async def test_only_the_macs_own_open_jobs_by_name(self):
        def job(n, state, **more):
            return {"id": f"{n}" * 12, "state": state, "name": f"Job {n}", "brief": "private", "result": "private", **more}
        macs = [job(1, deferred.RUNNING), job(2, deferred.WAITING, name="He asked for a thing"),
                job(3, deferred.PAUSED), job(4, deferred.DONE), job(5, deferred.FAILED)]
        looks, left, stop = [], [], asyncio.Event()

        def look(line):
            looks.append(line)
            if len(looks) == 3:               # one has finished
                macs[0]["state"] = deferred.DONE
            if len(looks) == 5:
                raise OSError
            if len(looks) == 6:
                stop.set()
            return macs

        def leave(now):
            left.append(now)
            return len(left) != 2             # the second couldn't be written, so it's left again
        with mock.patch.object(deferred, "jobs", side_effect=look), \
                mock.patch.object(signals, "set_jobs", side_effect=leave):
            await asyncio.wait_for(main.keep_jobs_shown(stop, 0.001), 5)
        self.assertEqual(looks, [hh.MAC] * 6)
        self.assertEqual([[(j["description"], j["status"]) for j in now] for now in left],
                         [[("Job 1", "running"), ("A job", "waiting"), ("Job 3", "paused")],
                          *[[("A job", "waiting"), ("Job 3", "paused")]] * 2])     # told only when it changed
        self.assertNotIn("private", str(left))


class TheProgram(Case, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        for target, name, value in (
                (dashboards, "run_due", None), (morning_recap, "due", False),
                (upkeep, "tick", {}), (main, "STOP_WAIT_S", 5)):
            p = mock.patch.object(target, name, value) if name == "STOP_WAIT_S" else \
                mock.patch.object(target, name, return_value=value)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.dict(config.CFG, {"text_chat": {"enabled": False, "port": 8795}})
        p.start()
        self.addCleanup(p.stop)

    async def test_every_loop_starts_and_beats_and_it_stops_cleanly(self):
        stop = asyncio.Event()
        running = asyncio.ensure_future(main.run(voice=False, stop=stop, signals_too=False))
        for _ in range(100):
            await asyncio.sleep(0.05)
            if all(heartbeat.state(n) == heartbeat.OK for n in heartbeat.expected() if n != heartbeat.WATCHDOG):
                break
        self.assertNotIn(heartbeat.PHONE, heartbeat.expected())           # it's switched off, so it isn't missed
        for name in heartbeat.expected():
            if name != heartbeat.WATCHDOG:
                self.assertEqual(heartbeat.state(name), heartbeat.OK, name)
        self.assertEqual(heartbeat.stopped_inside(), [])
        stop.set()
        await asyncio.wait_for(running, 10)
        events = [e["event"] for e in flight_recorder_rows()]
        self.assertEqual((events[0], events[-1]), ("assistant started", "assistant stopped"))

    async def test_the_macs_line_is_started_again_after_trouble(self):
        calls = []

        async def once(stop, voice, wake=None):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("broke")
            await stop.wait()
        stop = asyncio.Event()
        with mock.patch.object(main, "mac_line", once):
            going = asyncio.ensure_future(main.run_mac(stop, False, again_s=0.01))
            await asyncio.sleep(0.2)
            stop.set()
            await asyncio.wait_for(going, 2)
        self.assertEqual(len(calls), 2)

    def test_only_one_at_a_time(self):
        first = main.one_at_a_time()
        self.addCleanup(first.close)
        self.assertIsNone(main.one_at_a_time())
        with mock.patch("builtins.print") as said:
            self.assertEqual(main.main([]), 1)
        self.assertIn("already running", said.call_args.args[0])

    def test_anything_else_asked_shows_how_to_use_it(self):
        with mock.patch("builtins.print"):
            for argv in (["--open-mic"], ["agents", "wipe"], ["x", "y"]):
                self.assertEqual(main.main(argv), 2, argv)


def flight_recorder_rows():
    from assistant import json_state
    return json_state.read_log(flight_recorder.path(None), 100)


# ---- starting with the Mac -------------------------------------------------------------------------------

class Launch(Case):
    def setUp(self):
        super().setUp()
        self.folder = Path(tempfile.mkdtemp(prefix="agents-"))
        self.python = self.folder / "python"
        self.python.write_text("")
        self.python.chmod(0o700)
        self.calls, self.orb = [], (None, "not built yet")
        self.by_hand, self.ended = None, []
        for p in (mock.patch.object(main, "orb_app", lambda: self.orb),
                  mock.patch.object(line_watchdog, "orb_opened_by_hand", lambda: self.by_hand),
                  mock.patch.object(line_watchdog, "end_orb", lambda pid: self.ended.append((pid, len(self.calls))))):
            p.start()
            self.addCleanup(p.stop)

    def launchctl(self, args):
        self.calls.append(args)
        return args[0] != "print"             # nothing is still loaded

    def install(self, **kw):
        return main.install_agents(self.folder, kw.pop("launchctl", self.launchctl), str(self.python),
                                   sleep=lambda s: None, **kw)

    def test_the_two_are_named_as_the_watch_knows_them(self):
        files = main.agent_files(str(self.python))
        self.assertEqual(files["main"]["Label"], line_watchdog.label("main"))
        self.assertEqual(files["watchdog"]["Label"], line_watchdog.label("watchdog"))
        self.assertEqual(files["main"]["ProgramArguments"][1:], ["-m", "assistant.main"])
        self.assertEqual(files["watchdog"]["ProgramArguments"][1:], ["-m", "assistant.line_watchdog"])
        self.assertEqual(files["watchdog"]["StartInterval"], 60)
        self.assertEqual(files["main"]["KeepAlive"], {"SuccessfulExit": False})      # stopped on purpose stays stopped
        self.assertEqual(files["main"]["EnvironmentVariables"]["ASSISTANT_HOME"], str(main.private_logs.HOME))

    def test_install_sets_the_program_up_before_the_watch(self):
        said = self.install()
        self.assertEqual(["and started" in x for x in said], [True, False, True])
        self.assertIn("isn't built yet", said[1])
        main_label, watch_label = line_watchdog.label("main"), line_watchdog.label("watchdog")
        boots = [c for c in self.calls if c[0] == "bootstrap"]
        self.assertEqual([Path(c[2]).stem for c in boots], [main_label, watch_label])
        outs = [c[1].rsplit("/", 1)[1] for c in self.calls if c[0] == "bootout"]
        self.assertEqual(outs, [watch_label, line_watchdog.label("orb"), main_label])     # the watch goes first
        self.assertLess(self.calls.index(["bootout", f"gui/{os.getuid()}/{main_label}"]),
                        self.calls.index(boots[0]))
        got = plistlib.loads((self.folder / f"{main_label}.plist").read_bytes())
        self.assertEqual(got["Label"], main_label)
        self.assertEqual((self.folder / f"{main_label}.plist").stat().st_mode & 0o777, 0o644)
        self.assertEqual([p.name for p in self.folder.iterdir() if p.name.startswith(".")], [])

    def test_starting_again_waits_for_macos_to_let_go(self):
        still = {"n": 3}

        def launchctl(args):
            self.calls.append(args)
            if args[0] == "print":
                still["n"] -= 1
                return still["n"] > 0         # loaded for a moment after bootout
            return True
        self.install(launchctl=launchctl)
        first_boot = next(i for i, c in enumerate(self.calls) if c[0] == "bootstrap")
        self.assertGreaterEqual(sum(1 for c in self.calls[:first_boot] if c[0] == "print"), 3)

    def test_a_start_that_fails_is_tried_again_then_said_plainly(self):
        tries = {"n": 0}

        def flaky(args):
            self.calls.append(args)
            if args[0] == "bootstrap":
                tries["n"] += 1
                return tries["n"] > 2         # the first two fail
            return args[0] != "print"
        said = self.install(launchctl=flaky)
        self.assertIn("and started", said[0])
        said = self.install(launchctl=lambda args: args[0] == "bootout")
        self.assertEqual(["next login" in x for x in said], [True, False, True])

    def test_with_the_orb_built_it_starts_too_and_the_program_through_it(self):
        self.orb = (Path("/made-up/Assistant.app"), "")
        said = self.install()
        self.assertTrue(all("and started" in x for x in said), said)
        labels = [line_watchdog.label(k) for k in ("main", "orb", "watchdog")]
        self.assertEqual([Path(c[2]).stem for c in self.calls if c[0] == "bootstrap"], labels)
        got = [plistlib.loads((self.folder / f"{name}.plist").read_bytes()) for name in labels]
        self.assertEqual([p["ProgramArguments"] for p in got[:2]],        # neither takes a word
                         [["/made-up/Assistant.app/Contents/Helpers/Assistant.app/Contents/MacOS/Assistant"],
                          ["/made-up/Assistant.app/Contents/MacOS/Assistant"]])
        for p in got[:2]:
            self.assertNotIn("EnvironmentVariables", p)
            self.assertEqual(p["KeepAlive"], {"SuccessfulExit": False})   # quit stays quit
        self.assertEqual({tuple(p["AssociatedBundleIdentifiers"]) for p in got}, {(labels[1],)})

    def test_an_orb_somebody_opened_themselves_makes_way(self):
        self.orb, self.by_hand = (Path("/made-up/Assistant.app"), ""), 515
        self.install()
        [(pid, after)] = self.ended
        self.assertEqual(pid, 515)
        self.assertFalse(any(c[0] == "bootstrap" for c in self.calls[:after]))       # before the new one starts
        self.ended.clear()
        main.remove_agents(self.folder, launchctl=lambda args: True)
        self.assertEqual(len(self.ended), 1)

    def test_an_orb_with_something_wrong_starts_nothing(self):
        self.orb = (Path("/made-up/Assistant.app"), "")
        self.install()
        self.orb = (None, "it was changed after it was signed")
        said = self.install()
        self.assertIn("it was changed after it was signed", said[1])
        self.assertFalse((self.folder / f"{line_watchdog.label('orb')}.plist").exists())
        got = plistlib.loads((self.folder / f"{line_watchdog.label('main')}.plist").read_bytes())
        self.assertEqual(got["ProgramArguments"], [str(self.python), "-m", "assistant.main"])

    def test_remove_stops_the_watch_first(self):
        self.install()
        self.assertEqual(main.agents_set(self.folder), ["main", "watchdog"])
        self.calls.clear()
        said = main.remove_agents(self.folder, self.launchctl)
        self.assertEqual([c[1].rsplit("/", 1)[1] for c in self.calls],
                         [line_watchdog.label(k) for k in ("watchdog", "orb", "main")])
        self.assertFalse(any(p.suffix == ".plist" for p in self.folder.iterdir()))
        self.assertEqual(["taken out" in s for s in said], [True, False, True])
        self.assertTrue(all("not set up" in s for s in main.remove_agents(self.folder, self.launchctl)))
        self.assertEqual(main.agents_set(self.folder), [])

    def test_nothing_is_set_up_without_its_python(self):
        said = main.install_agents(self.folder, self.launchctl, str(self.folder / "missing"), sleep=lambda s: None)
        self.assertIn("./start.sh", said[0])
        self.assertEqual(self.calls, [])

    def test_status_without_anything_set_up(self):
        self.assertTrue(all("not set to start" in s for s in main.agents_status(self.folder)))


class TheOrbsApp(unittest.TestCase):
    def test_only_a_sound_one_is_used(self):
        app = Path(tempfile.mkdtemp()) / "Assistant.app"
        with mock.patch.object(orb_build, "ORB_APP", app), mock.patch.object(orb_build, "problems") as problems:
            self.assertEqual(main.orb_app(), (None, "not built yet"))
            app.mkdir()
            problems.return_value = []
            self.assertEqual(main.orb_app(), (app, ""))
            problems.return_value = ["a", "b"]
            self.assertEqual(main.orb_app(), (None, "a; b"))
            problems.side_effect = orb_build.NotBuilt("macOS didn't answer")
            self.assertEqual(main.orb_app(), (None, "macOS didn't answer"))


class ByTheHelper(unittest.TestCase):
    def test_only_the_orbs_helper_is_stayed_with(self):
        for by, stays in (("/x/Assistant.app/Contents/Helpers/Assistant.app/Contents/MacOS/Assistant\n", True),
                          ("-zsh\n", False), ("/sbin/launchd\n", False), (None, False)):
            got = by and mock.Mock(stdout=by)
            with mock.patch.object(line_watchdog, "_run", return_value=got), mock.patch.object(main.threading, "Thread") as t:
                self.assertEqual(main.stay_with_the_helper(), stays, by)
                self.assertEqual(t.called, stays)

    def test_a_stuck_program_ends_after_its_helper(self):
        did, looks = [], iter([False, False, True])
        main._orphaned_when(lambda: next(looks), stop_wait_s=15, every_s=2, sleep=did.append,
                            ask=lambda: did.append("asked"), leave=lambda: did.append("left"))
        self.assertEqual(did, [2, 2, "asked", 15, "left"])


# ---- what comes with it ----------------------------------------------------------------------------------

class Shipped(unittest.TestCase):
    def test_each_script_keeps_its_authors_notice_and_says_how_it_changed(self):
        for name in ("install.sh", "run.sh", "update.sh"):
            text = (REPO / name).read_text()
            self.assertTrue(text.startswith("#!/bin/bash\n"), name)
            self.assertIn("Copyright (C) 2026 Jared Rhodenizer", text, name)
            self.assertIn("Changes: Copyright (C) 2026 Project Maintainers", text, name)
            self.assertRegex(text, r"# Changed \d{4}-\d\d-\d\d: ", name)
            self.assertIn("set -euo pipefail", text, name)
            self.assertNotIn("pkill", text, name)                       # nothing is stopped by its name
            self.assertTrue(os.access(REPO / name, os.X_OK), name)

    def test_packages_come_only_at_their_tested_versions(self):
        install = (REPO / "install.sh").read_text()
        self.assertIn("pip sync", install)
        self.assertIn("--require-hashes", install)
        self.assertRegex(install, r'UV_VERSION="\d+\.\d+\.\d+"')
        self.assertNotIn("brew install", install)
        self.assertIn("./install.sh", (REPO / "update.sh").read_text())     # one way in, for an update too

    def test_an_update_never_overwrites_a_change_made_here(self):
        text = (REPO / "update.sh").read_text()
        self.assertNotIn("reset", text)
        self.assertIn("--ff-only", text)
        self.assertIn("git status --porcelain", text)
        self.assertIn("assistant.release_update", text)                # which has its own tests (test_installer.py)
        self.assertIn("assistant.line_quiet", text)                    # restarts only when that cuts nothing off

    def test_every_package_it_installs_is_in_the_notices(self):
        notices = (REPO / "THIRD-PARTY-NOTICES.md").read_text()
        req = (REPO / "requirements.txt").read_text()
        for name, marker in re.findall(r"^([A-Za-z0-9_.\-]+)(?:==| @ )[^;\n]*;([^\\\n]*)", req, re.M):
            if "linux" in marker:
                continue
            self.assertIn(f"| {name} |", notices, name)
        uv = re.search(r'UV_VERSION="([\d.]+)"', (REPO / "install.sh").read_text()).group(1)
        self.assertRegex(notices, rf"\| uv,[^|]*\| {re.escape(uv)} \|")
        for model in ("Kokoro-82M", "Whisper small.en"):
            self.assertIn(model, notices)
        self.assertNotRegex(notices, r"Copyright\s*(\(C\)|©)")

    def test_the_readme_credits_the_original_author_and_the_license(self):
        readme = (REPO / "README.md").read_text()
        self.assertIn("Jared Rhodenizer", readme)
        self.assertIn("GNU Affero General Public License", readme)
        self.assertIn("THIRD-PARTY-NOTICES.md", readme)


if __name__ == "__main__":
    unittest.main()
