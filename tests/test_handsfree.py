# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Hands-free on the Mac's side: which way each thing said goes, when a
conversation is open, what a locked phone gets when none is, and that nothing
said to a locked phone is written down. The phone, Claude and the listening
are stand-ins, and nothing is ever played."""
import asyncio
import json
import time
import unittest
import uuid
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests.test_brain import Claude, done, words
from tests.test_phone_door import LINE
from tests.test_phone_setup import PhoneCase as SetupCase
from tests.test_phone_turns import A_SECOND, PhoneCase, Talker, said, told
from tests.test_walls import OTHERS, OWNER, Case

from claude_agent_sdk import AssistantMessage, TextBlock

from assistant import (
    alerts, brain, config, devices, flight_recorder, handsfree, household as hh, json_state, locked_brain, lockdown, messages,
    notice_memory, phone_replies, phone_turns, private_logs, setup_phone, wake_name, wake_word)
from assistant.handsfree import FOLLOW, FULL, LOCKED, UNLOCK, WAKE, How

HEY = "Hey Juniper, "


def phone(pid="a" * 20, line=OWNER, person="sam", tier="owner"):
    return devices.Phone(pid, "a phone", line, person, tier, "", "", 0, 0)


def answers(text):
    return [AssistantMessage([TextBlock(text)], "a-model"), done()]


class WhatWasSaid(unittest.TestCase):
    def test_how_a_phone_says_it_heard_something(self):
        self.assertIsNone(handsfree.how({"id": "x", "sound": "1"}))
        self.assertEqual(handsfree.how({"from": "wake", "locked": "0", "ago": "2.5", "ears": "1"}), How(WAKE, False, 2.5, True))
        self.assertEqual(handsfree.how({"from": "follow"}), How(FOLLOW, True, 0.0, False))      # nothing said: it's locked
        for q in ({"from": "siri"}, {"locked": "0"}, {"ears": "1"}, {"from": "wake", "locked": "no"}, {"from": "wake", "ears": "yes"},
                  {"from": "wake", "ago": "-1"}, {"from": "wake", "ago": "nan"}, {"from": "wake", "ago": "1e9"}, {"from": "", "ago": ""}):
            with self.assertRaises(ValueError, msg=q):
                handsfree.how(q)

    def test_the_name_comes_off_the_front(self):
        for heard, name, left in (
                ("Hey Juniper, what's the weather", "Juniper", "what's the weather"),
                ("hey juniper", "Juniper", ""),
                ("Hey, Junipur. Is it raining?", "Juniper", "Is it raining?"),
                ("Hey June, a pear", "Juniper", "Hey June, a pear"),
                ("Hey June Bug what time is it", "June Bug", "what time is it"),
                ("Juniper, stop listening", "Juniper", "stop listening"),
                ("heyjuniper add milk", "Juniper", "add milk"),
                ("What does juniper smell of", "Juniper", "What does juniper smell of"),
                ("a man may stay", "Mae", "a man may stay"),
                ("", "Juniper", "")):
            self.assertEqual(handsfree.after_the_name(heard, name), left, heard)

    def test_stop_and_pause(self):
        for text, closing, got in (
                ("Stop listening.", False, ("", "off")), ("okay, pause listening please", False, ("", "paused")),
                ("What's the time? Stop listening.", True, ("What's the time?", "off")),
                ("What's the time? Stop listening.", False, ("What's the time? Stop listening.", "")),
                ("he told me to stop listening", True, ("he told me to stop listening", "")),
                ("stop listening to that song", True, ("stop listening to that song", ""))):
            self.assertEqual(handsfree.cue(text, closing), got, text)


class TheConversation(Case):
    def setUp(self):
        super().setUp()
        self.t = 1_800_000_000.0
        self.talks = handsfree.Talks(lambda: self.t)
        self.phone = phone()

    def side(self, locked=True, ago=0.0, ears=False, source=WAKE, phone=None):
        return self.talks.side(phone or self.phone, How(source, locked, ago, ears))

    def exchange(self, answered=True, locked=True, ears=False):
        self.talks.begun(self.phone, "m", How(WAKE, locked, 0.0, ears))
        self.t += 1
        self.talks.over(self.phone, "m", answered)

    def set(self, **now):
        config.change(hands_free=now)

    def test_a_locked_phone_starts_with_none(self):
        self.assertEqual((self.side(), self.side(locked=False)), (LOCKED, FULL))
        self.assertEqual(self.talks.left(self.phone), 0)

    def test_switching_it_on_opens_one_and_each_answer_renews_it(self):
        self.assertTrue(self.talks.start(self.phone, "s1", 5))
        self.assertEqual((self.side(), self.talks.left(self.phone)), (FULL, 595))
        self.t += 594
        self.exchange()
        self.t += 599
        self.assertEqual(self.side(), FULL)
        self.t += 1
        self.assertEqual((self.side(), self.talks.left(self.phone)), (LOCKED, 0))

    def test_what_isnt_an_answer_renews_nothing(self):
        self.talks.start(self.phone, "s1", 0)
        self.t += 500
        self.exchange(answered=False)
        self.t += 99
        self.assertEqual(self.side(), LOCKED)

    def test_a_long_answer_keeps_it_open(self):
        self.talks.start(self.phone, "s1", 0)
        self.talks.begun(self.phone, "m", How(WAKE))
        self.t += 3000
        self.assertEqual(self.side(), FULL)
        self.talks.over(self.phone, "m", True)
        self.t += 500
        self.assertEqual(self.side(), FULL)

    def test_somebody_elses_locked_phone_never_does_more_than_answer(self):
        """What the owner allowed a locked phone is about their own."""
        theirs, childs = phone("b" * 20, "alex-phone", "alex", "adult"), phone("c" * 20, "robin-tablet", "robin", "kid")
        self.set(locked="everything", ears=True)
        self.assertEqual((self.side(), self.side(ears=True)), (FULL, FULL))
        for p, want in ((theirs, LOCKED), (childs, UNLOCK)):
            for ears in (False, True):
                self.assertEqual(self.side(phone=p, ears=ears), want)
            self.assertTrue(handsfree.counts_as_locked(How(WAKE, True, 0.0, True), p.line))
            self.assertEqual(self.side(phone=p, locked=False), FULL)
        self.set(locked="questions")
        self.assertEqual((self.side(phone=theirs), self.side(phone=childs)), (LOCKED, UNLOCK))
        self.set(locked="nothing")
        self.assertEqual((self.side(), self.side(phone=theirs), self.side(phone=childs)), (UNLOCK, UNLOCK, UNLOCK))
        self.assertEqual(wake_word.settings("robin-tablet")["locked"], "nothing")
        self.assertEqual(handsfree.settings("nobody")["ears"], False)

    def test_somebody_in_trouble_is_never_an_aside(self):
        self.assertIn("hurt, scared or in danger is never talking to someone else", handsfree.FOLLOWS)

    def test_what_counts_as_locked_for_the_house(self):
        """An open conversation doesn't make the phone unlocked. Headphones do, if they said so."""
        for ears_count in (False, True):
            config.change(hands_free={"ears": ears_count})
            self.assertEqual([handsfree.counts_as_locked(h, OWNER) for h in (
                None, How(WAKE, False), How(WAKE, True), How(FOLLOW, True), How(WAKE, True, 0.0, True), How(WAKE, False, 0.0, True))],
                [False, False, True, True, not ears_count, False])

    def test_using_it_unlocked_opens_one_and_locked_never_does(self):
        self.exchange(locked=False)
        self.assertEqual(self.side(), FULL)
        self.t += 601
        self.exchange()                       # an answer to something that was let through some other way
        self.assertEqual(self.side(), LOCKED)

    def test_what_was_begun_in_time_counts(self):
        self.talks.start(self.phone, "s1", 0)
        self.t += 620
        self.assertEqual((self.side(ago=19), self.side(ago=21)), (LOCKED, FULL))
        self.t += 131
        self.assertEqual(self.side(ago=9999), LOCKED)                      # never taken for more than two and a half minutes old

    def test_a_start_counts_once_and_not_late(self):
        self.assertFalse(self.talks.start(self.phone, "late", 121))
        self.assertTrue(self.talks.start(self.phone, "s1", 0))
        self.t += 300
        self.assertTrue(self.talks.start(self.phone, "s1", 0))             # sent again: heard, and no more time
        self.assertEqual(self.talks.left(self.phone), 300)
        self.talks.end(self.phone)
        self.assertFalse(self.talks.start(self.phone, "s1", 0))
        self.assertEqual(self.side(), LOCKED)

    def test_ending_it_is_the_end_even_in_the_middle(self):
        self.talks.start(self.phone, "s1", 0)
        self.talks.begun(self.phone, "m", How(WAKE))
        self.talks.end(self.phone)
        self.talks.over(self.phone, "m", True)
        self.assertEqual(self.side(), LOCKED)

    def test_another_phone_another_person_and_a_clock_put_back(self):
        self.talks.start(self.phone, "s1", 0)
        for other in (phone("b" * 20), phone(person="alex", tier="adult"), phone(line="alex-phone")):
            self.assertEqual(self.side(phone=other), LOCKED)
        self.t -= 3600
        self.assertEqual(self.side(), LOCKED)

    def test_every_answer_is_the_owners(self):
        self.set(locked="nothing")
        self.assertEqual((self.side(), self.side(locked=False)), (UNLOCK, FULL))
        self.set(locked="everything")
        self.assertEqual(self.side(), FULL)
        self.exchange()
        self.set(locked="questions")
        self.assertEqual(self.side(), LOCKED)                              # it opened no conversation meanwhile
        self.assertEqual(self.side(ears=True), LOCKED)
        self.set(ears=True)
        self.assertEqual(self.side(ears=True), FULL)
        self.exchange(ears=True)
        self.assertEqual(self.side(), FULL)
        self.talks.end(self.phone)
        self.set(minutes=0)
        self.talks.start(self.phone, "s1", 0)
        self.exchange(locked=False)
        self.assertEqual(self.side(), LOCKED)
        self.assertEqual(self.side(ago=30), LOCKED)                        # begun before that answer was over
        self.talks.begun(self.phone, "m9", How("wake", locked=False))
        self.assertEqual((self.side(), self.talks.left(self.phone)), (LOCKED, 0))      # nor while one's being answered

    def test_a_switching_on_that_was_held_up(self):
        self.t += 60
        self.talks.end(self.phone)
        self.t += 5
        self.assertFalse(self.talks.start(self.phone, "late", 30))         # it was before the switching-off
        self.assertEqual(self.side(), LOCKED)
        self.assertTrue(self.talks.start(self.phone, "again", 2))
        self.set(minutes=1)
        self.t += 200
        self.exchange(locked=False)
        self.assertTrue(self.talks.start(self.phone, "slow", 100))         # nor does it take back time since
        self.assertEqual(self.talks.left(self.phone), 60)

    def test_settings_that_cant_be_read_let_a_locked_phone_do_nothing(self):
        self.talks.start(self.phone, "s1", 0)
        self.set(locked="everything")
        private_logs.write(private_logs.HOME / "settings.json", '{"hands_free": {"minutes": 0,}}')
        self.assertEqual((self.side(), handsfree.settings()["aloud"]), (UNLOCK, False))
        json_state.write(private_logs.HOME / "settings.json", {"hands_free": {"locked": "whatever"}})
        self.assertEqual(self.side(), UNLOCK)

    def test_our_own_answers(self):
        self.assertEqual(config.DEFAULTS["hands_free"],
                         {"minutes": 10, "follow_up_s": 60, "locked": "questions", "aloud": True, "ears": False})
        with self.assertRaises(ValueError):
            self.set(locked="whatever")
        self.assertEqual(handsfree.settings(), config.DEFAULTS["hands_free"])

    def test_whats_held_waits_two_minutes_for_that_phone(self):
        self.talks.hold(self.phone, "text pat")
        self.assertEqual(self.talks.held(phone("b" * 20)), "")
        self.assertEqual(self.talks.held(phone(person="alex")), "")
        self.assertEqual((self.talks.held(self.phone), self.talks.held(self.phone, forget=True), self.talks.held(self.phone)),
                         ("text pat", "text pat", ""))
        self.talks.hold(self.phone, "text pat")
        self.t += 120
        self.talks.tidy()
        self.assertEqual(self.talks._held, {})


class ThePlainOnes(Case, unittest.IsolatedAsyncioTestCase):
    """locked_brain: what's asked, what's let out, and what's kept of it."""

    def setUp(self):
        super().setUp()
        Claude.script, Claude.made, Claude.wont = [], [], ()
        locked_brain._runs.clear()
        for p in (mock.patch.object(brain, "ClaudeSDKClient", Claude), mock.patch.dict(config.CFG, {"cli_path": "/a/claude"})):
            p.start()
            self.addCleanup(p.stop)

    async def ask(self, question="how many cups are in a quart", back="Four cups."):
        Claude.script = [answers(back) if isinstance(back, str) else back]
        return await locked_brain.answer(OWNER, question)

    def why(self):
        return json_state.read_log(flight_recorder.path(OWNER))[-1]["detail"]

    async def test_a_plain_question(self):
        self.assertEqual(await self.ask(), "Four cups.")
        client = Claude.made[-1]
        o = client.options
        self.assertEqual((o.tools, o.mcp_servers, o.strict_mcp_config, o.setting_sources, o.skills), ([], {}, True, [], []))
        self.assertEqual((o.resume, o.can_use_tool, o.permission_mode, o.max_turns), (None, None, "dontAsk", 1))
        self.assertIn("no-session-persistence", o.extra_args)
        self.assertEqual(o.env["ENABLE_CLAUDEAI_MCP_SERVERS"], "false")
        self.assertNotEqual(o.cwd, str(self.notes))
        self.assertIsInstance(o.system_prompt, str)
        for theirs in ("Sam", "Alex", "Juniper", "quart"):
            self.assertNotIn(theirs, o.system_prompt)
        self.assertEqual((client.said[0]["client_composed"], client.said[0]["message"]["content"]), (True, "how many cups are in a quart"))
        self.assertFalse(client.open)
        self.assertEqual(self.why(), "answered")

    async def test_whats_never_asked(self):
        for question in ("when is Alex home", "what's Robin's favorite color", "word " * 61, "show me some porn"):
            self.assertEqual(await self.ask(question), "", question)
        private_logs.write(private_logs.HOME / "household.json", "{")
        self.assertEqual(await self.ask(), "")
        self.assertEqual(Claude.made, [])

    async def test_whats_never_let_out(self):
        for back in ("UNLOCK", "unlock", "UNLOCK.", "Sorry, UNLOCK", "", "Ask sam.example@example.com.",
                     "That's sam dot example at example dot com.", "Alex would know.", "I've set a timer.", "Your timer is set for ten minutes.", "Done.",
                     "Okay, done, the door is locked.", "The message has been sent.", "Okay, I'll remind you.",
                     "I just sent it.", "See www.example.com.", "Look at example.com.", "Call 919-555-0100.", "It's under /Users/example/notes.",
                     "[[ASIDE]]", "**Four** cups.", "word " * 61, "The key is sk-" + "a" * 40):
            self.assertEqual(await self.ask(back=back), "", back)
            self.assertNotEqual(self.why(), "answered")
            locked_brain._runs.clear()
        fine = "I think it's four. You can open it with a spoon."
        self.assertEqual(await self.ask(back=fine), fine)

    async def test_what_goes_wrong_needs_unlocking(self):
        self.assertEqual(await self.ask(back=[ConnectionError()]), "")
        self.assertEqual(self.why(), "went wrong")
        self.assertEqual(await self.ask(back=[AssistantMessage([TextBlock("Four.")], "m"), done(error=True)]), "")
        with mock.patch.object(locked_brain, "WAIT_S", 0.05):
            self.assertEqual(await self.ask(back=["hang"]), "")
        self.assertEqual(self.why(), "took too long")
        self.assertFalse(Claude.made[-1].open)
        Claude.wont = ("fresh",)
        self.assertEqual(await self.ask(), "")

    async def test_so_many_an_hour(self):
        for _ in range(locked_brain.AN_HOUR):
            self.assertTrue(await self.ask())
        self.assertEqual((await self.ask(), self.why()), ("", "too many this hour"))
        self.assertTrue(locked_brain._room(OWNER, time.time() + 3601))

    async def test_none_of_the_words_are_kept(self):
        await self.ask("why is a zebra striped", "To confuse a zebrafly.")
        await self.ask("where does a zebra live", "UNLOCK")
        for f in private_logs.HOME.rglob("*"):
            if f.is_file():
                self.assertNotIn(b"zebra", f.read_bytes(), f.name)


class ThroughTheDoor(PhoneCase):
    """The real door, with the phone and Claude stood in for."""

    def setUp(self):
        super().setUp()
        self.hears("what's the weather")
        self.patch(locked_brain, "answer", mock.AsyncMock(return_value=""))

    def hears(self, text):
        self.patch(phone_turns, "_words_in", lambda clip: self.clips.append(len(clip)) or text)

    async def talk(self, text=None, source="wake", locked=1, message=None, status=200, sound=0, **more):
        if text is not None:
            self.hears(text)
        q = "&".join(f"{k}={v}" for k, v in {"id": message or uuid.uuid4(), "sound": sound, "from": source, "locked": locked, **more}.items())
        got, raw = await self.post(f"/talk?{q}", A_SECOND)
        self.assertEqual(got, status)
        return told(raw) if status == 200 else raw

    async def on(self, ago=0):
        status, raw = await self.post("/handsfree", {"id": str(uuid.uuid4()), "ago": ago})
        self.assertEqual(status, 200)
        return json.loads(raw)

    async def held(self, **more):
        return json.loads((await self.post("/held", more))[1])["words"]

    def left(self):
        return self.phones.talks.left(devices.every()[0])

    def nowhere(self, word):
        for f in private_logs.HOME.rglob("*"):
            if f.is_file():
                self.assertNotIn(word.encode(), f.read_bytes(), f.name)

    async def test_a_conversation_on_a_locked_phone(self):
        self.assertEqual(await self.on(), {"ok": True, "left_s": 600})
        Claude.script = [[words("It's sunny. "), done()]]
        m = str(uuid.uuid4())
        got = await self.talk(HEY + "what's it like out", message=m)
        self.assertEqual(got, [{"heard": "what's it like out"}, {"said": "It's sunny.", "n": 1}, {"done": "answered"}])
        self.assertEqual(self.kept(), [(False, "what's it like out"), (True, "It's sunny.")])
        self.assertEqual(await self.talk(message=m), got)                  # sent twice, answered once
        self.assertEqual(len(Talker.made[-1].said), 1)
        locked_brain.answer.assert_not_called()

    async def test_a_locked_phone_without_one(self):
        """Its own path: nothing of it on the line, on disk, or in the way of what's being answered."""
        message, going = await self.hanging()
        kept = self.kept()
        got = await self.talk(HEY + "read me my zebra mail")
        self.assertEqual(got, [{"unlock": True}, {"said": "That needs your phone unlocked.", "n": 1}, {"done": "answered"}])
        self.assertTrue(self.line.busy)
        self.assertEqual(await self.held(), "read me my zebra mail")
        locked_brain.answer.return_value = "A horse with zebra stripes."
        self.assertEqual(said(await self.talk(HEY + "what's a zebra", sound=1)), ["A horse with zebra stripes."])
        self.assertTrue(self.line.busy)
        self.assertEqual(self.kept(), kept)
        await self.post("/stop", {"id": message})
        await going
        await self.until(lambda: not self.phones.replies._saving)
        self.nowhere("zebra")
        self.assertEqual((await self.held(forget=True), await self.held()), ("read me my zebra mail", ""))

    async def test_a_line_the_daily_check_has_shut_asks_no_model_when_locked_either(self):
        with mock.patch.object(phone_turns.line_walls_check, "closed", lambda line, *items: True), \
                mock.patch.object(phone_turns.line_walls_check, "says", lambda line: "I'm being fixed."):
            self.assertIn("I'm being fixed.", [x.get("said") for x in await self.talk(HEY + "what's a zebra")])
        locked_brain.answer.assert_not_called()

    async def test_what_was_said_to_a_locked_phone_can_be_fetched_again_for_two_minutes(self):
        locked_brain.answer.return_value = "Four."
        m = str(uuid.uuid4())
        got = await self.talk("how many", message=m)
        self.assertEqual(await self.talk("something else", message=m), got)
        self.assertEqual(told((await self.get(f"/reply?id={m}"))[2]), got)
        self.assertEqual(locked_brain.answer.await_count, 1)
        await self.until(lambda: phone_replies.working() == 0)       # written down just after the answer
        self.patch(phone_replies, "PRIVATE_S", 0)
        await self.until(lambda: not self.phones.replies._saving)
        self.phones.replies.touch()
        await self.until(lambda: not self.phones.replies.live())
        self.assertEqual(told((await self.get(f"/reply?id={m}"))[2]), [{"done": "gone"}])

    async def test_the_side_is_decided_before_its_heard(self):
        order, real = [], handsfree.Talks.side
        self.patch(handsfree.Talks, "side", lambda t, p, h: order.append("side") or real(t, p, h))
        self.patch(phone_turns, "_words_in", lambda clip: order.append("heard") or "hello")
        await self.talk()
        self.assertEqual(order, ["side", "heard"])

    async def test_with_nothing_allowed_nothing_is_asked(self):
        config.change(hands_free={"locked": "nothing"})
        self.assertIn({"unlock": True}, await self.talk(HEY + "how many cups in a quart"))
        locked_brain.answer.assert_not_called()

    async def test_unlocked_its_everything_and_opens_one(self):
        self.assertEqual(said(await self.talk(HEY + "hello", locked=0)), ["Sure."])
        self.assertEqual(said(await self.talk(HEY + "hello again")), ["Sure."])
        locked_brain.answer.assert_not_called()

    async def test_headphones_only_when_the_owner_said_so(self):
        self.assertIn({"unlock": True}, await self.talk(ears=1))
        config.change(hands_free={"ears": True})
        self.assertEqual(said(await self.talk(ears=1)), ["Sure."])

    async def test_a_follow_up(self):
        await self.on()
        Claude.script = [[words("Four. "), done()]]
        got = await self.talk("and how many in a gallon", source="follow")
        self.assertEqual(got, [{"heard": "and how many in a gallon"}, {"said": "Four.", "n": 1}, {"done": "answered"}])
        self.assertEqual(self.kept(), [(False, "and how many in a gallon"), (True, "Four.")])
        self.assertIn(handsfree.FOLLOWS, Talker.made[-1].said[-1]["message"]["content"])
        await self.talk(HEY + "thanks")
        self.assertNotIn(handsfree.FOLLOWS, Talker.made[-1].said[-1]["message"]["content"])

    async def test_side_talk_gets_no_answer_and_leaves_nothing(self):
        await self.on()
        self.phones.talks._now = lambda: time.time() + 300
        m, through = str(uuid.uuid4()), self.patch(messages, "told_through", mock.Mock())
        self.patch(messages, "told_since", lambda *a, **k: messages.Told("Pat wrote.", 5.0, True))
        Claude.script = [[words("[[ASIDE]]"), done()]]
        got = await self.talk("did you feed the zebra", source="follow", message=m, sound=1)
        self.assertEqual(got, [{"done": "nothing"}])
        self.assertEqual(self.kept(), [])
        through.assert_not_called()                                        # they weren't told what was waiting for them
        self.assertLessEqual(self.left(), 300)
        await self.until(lambda: not self.phones.replies.live())
        self.nowhere("zebra")
        self.assertEqual((await self.get(f"/reply?id={m}"))[0], 404)
        self.assertEqual(said(await self.talk(HEY + "hello")), ["Sure."])
        through.assert_called_once()
        self.assertGreater(self.left(), 590)

    async def test_side_talk_answers_no_notice(self):
        await self.on()
        notice_memory.claim(OWNER, "held:a", "Gutter quotes is waiting")
        Claude.script = [[words("[[ASIDE]]"), done()], [words("Good. "), done()]]
        await self.talk("that's fine, I'll feed the zebra", source="follow")
        self.assertFalse(notice_memory.recent(OWNER)[0].get("answer"))
        await self.talk("okay, that's fine", source="follow")
        self.assertEqual(notice_memory.recent(OWNER)[0]["answer"], "okay, that's fine")

    async def test_side_talk_stops_nothing_thats_being_answered(self):
        message, going = await self.hanging()
        self.assertEqual(await self.talk("did you see that", source="follow", locked=0), [{"done": "busy"}])
        self.assertTrue(self.line.busy)
        self.assertEqual(await self.talk("stop talking", source="follow", locked=0), [{"heard": "stop talking"}, {"done": "answered"}])
        self.assertEqual((await going)[-1], {"done": "stopped"})

    async def test_what_only_the_name_may_do(self):
        """Overheard, neither clearing the conversation nor words before "stop listening" are taken as meant."""
        await self.on()
        for heard in ("a fresh slate", "I told you about the zebra. Stop listening to me."):
            Claude.script = [[words("[[ASIDE]]"), done()]]
            got = await self.talk(heard, source="follow")
            self.assertEqual([f for f in got if "hands_free" not in f], [{"done": "nothing"}])
            self.assertIn(handsfree.FOLLOWS, Talker.made[-1].said[-1]["message"]["content"])
        self.assertEqual((self.kept(), self.left()), ([], 0))

    async def test_the_mark_is_never_seen(self):
        await self.on()
        Claude.script = [[words("[[ASIDE]]"), done()]]
        self.assertEqual(said(await self.talk(HEY + "hello")), [handsfree.AGAIN])
        self.assertEqual(self.kept()[-1], (True, handsfree.AGAIN))

    async def test_stop_listening_is_no_answer_to_a_question(self):
        for heard, answer in (("stop listening", "stop listening"), ("Yes. Stop listening.", "Yes.")):
            await self.on()
            got = []

            async def asks():
                got.append(await self.line.ask_person("Send it?"))
            Claude.script = [[asks, words("Okay. "), done()]]
            self.hears("send it to pat")
            task = asyncio.ensure_future(self.post(f"/talk?id={uuid.uuid4()}&from=wake&locked=1", A_SECOND))
            await self.until(lambda: OWNER in self.phones.lines and self.line.waiting_answer)
            self.hears(heard)
            back = json.loads((await self.post(f"/talk?answers={self.line.asking['id']}&from=follow&locked=1", A_SECOND))[1])
            await task
            self.assertEqual((back, got, self.left()), ({"heard": answer, "ok": True, "hands_free": "off"}, [answer], 0))

    async def test_a_question_means_it_was_meant(self):
        await self.on()
        got = []

        async def asks():
            got.append(await self.line.ask_person("Send it?"))
        Claude.script = [[asks, words("Sent. "), done()]]
        self.hears("send it to pat")
        task = asyncio.ensure_future(self.post(f"/talk?id={uuid.uuid4()}&from=follow&locked=1", A_SECOND))
        await self.until(lambda: OWNER in self.phones.lines and self.line.waiting_answer)
        q = self.line.asking["id"]
        self.hears(HEY + "yes")
        self.assertEqual(json.loads((await self.post(f"/talk?answers={q}&from=wake&locked=1", A_SECOND))[1]), {"heard": "yes", "ok": True})
        self.assertEqual(told((await task)[1])[0], {"heard": "send it to pat"})
        self.assertEqual(got, ["yes"])
        self.assertEqual([r[1] for r in self.kept()], ["send it to pat", "Send it?", "yes", "Sent."])

    async def test_the_desk_knows_when_the_phone_was_locked(self):
        """What the house goes by: a conversation being open doesn't change it, and a yes said to a locked phone counts as one."""
        await self.on()
        seen = []

        async def looks():
            seen.append(self.line.desk.locked)
        for locked, source in ((1, "wake"), (0, "wake"), (1, "follow")):
            Claude.script = [[looks, words("Okay. "), done()]]
            await self.talk((HEY if source == "wake" else "") + "hello", source=source, locked=locked)
        Claude.script = [[looks, words("Okay. "), done()]]
        await self.later("typed")[1]
        self.assertEqual(seen, [True, False, True, False])

        async def asks():
            seen.append(self.line.desk.locked)
            await self.line.ask_person("Unlock it?")
            seen.append(self.line.desk.locked)
        Claude.script = [[asks, words("Okay. "), done()]]
        self.hears(HEY + "let me in")
        task = asyncio.ensure_future(self.post(f"/talk?id={uuid.uuid4()}&from=wake&locked=0", A_SECOND))
        await self.until(lambda: self.line.waiting_answer)
        self.hears(HEY + "yes")
        await self.post(f"/talk?answers={self.line.asking['id']}&from=wake&locked=1", A_SECOND)
        await task
        self.assertEqual(seen[-2:], [False, True])

    async def test_a_locked_phone_answers_no_question(self):
        got = []

        async def asks():
            got.append(await self.line.ask_person("Send it?"))
        Claude.script = [[words("Let me ask. "), asks, done()]]
        _, task = self.later("send it")
        await self.until(lambda: OWNER in self.phones.lines and self.line.waiting_answer)
        q = self.line.asking["id"]
        self.assertEqual((await self.post(f"/talk?answers={q}&from=wake&locked=1", A_SECOND))[0], 409)
        self.assertEqual(self.clips, [])                                   # it wasn't even listened to
        await self.talk(HEY + "yes")
        self.assertTrue(self.line.waiting_answer)
        self.line._drop_question()
        await task
        self.assertEqual(got, [""])

    async def test_a_follow_up_to_nothing_isnt_even_heard(self):
        self.assertEqual(await self.talk(source="follow"), [{"done": "nothing"}])
        self.assertEqual(self.clips, [])

    async def test_stop_listening(self):
        await self.on()
        Claude.script = [[words("Noon. "), done()]]
        got = await self.talk(HEY + "what time is lunch? Stop listening.")
        self.assertEqual(got, [{"hands_free": "off"}, {"heard": "what time is lunch?"}, {"said": "Noon.", "n": 1}, {"done": "answered"}])
        self.assertIn({"unlock": True}, await self.talk(HEY + "and dinner"))      # answering that one didn't open it again
        got = await self.talk(HEY + "stop listening")                      # anybody may ask for less
        self.assertEqual(got, [{"hands_free": "off"}, {"said": handsfree.SAYS["off"], "n": 1}, {"done": "answered"}])

    async def test_pausing_leaves_the_conversation_and_whats_being_answered_alone(self):
        await self.on()
        message, going = await self.hanging()
        got = await self.talk(HEY + "pause listening")
        self.assertIn({"hands_free": "paused"}, got)
        self.assertTrue(self.line.busy)
        await self.post("/stop", {"id": message})
        await going
        self.assertGreater(self.left(), 0)
        self.assertIn((False, "pause listening"), self.kept())
        self.assertIn({"hands_free": "off"}, await self.say("stop listening"))    # typed too
        self.assertEqual(self.left(), 0)

    async def test_quiet_while_locked(self):
        config.change(hands_free={"aloud": False})
        for more, heard in (({}, False), ({"ears": 1}, True), ({"locked": 0}, True)):
            got = await self.talk(HEY + "hello", sound=1, **more)
            self.assertEqual(any(isinstance(f, int) for f in got), heard, more)

    async def test_stopping_one_said_to_a_locked_phone(self):
        waits = asyncio.Event()

        async def slow(line, text):
            await waits.wait()
            return ""
        self.patch(locked_brain, "answer", slow)
        m = str(uuid.uuid4())
        task = asyncio.ensure_future(self.talk(HEY + "how many", message=m))
        await self.until(lambda: self.phones._apart)
        self.assertEqual((await self.post("/stop", {"id": m}))[0], 200)
        self.assertEqual(await task, [{"done": "stopped"}])
        waits.set()
        await self.until(lambda: not self.phones._handling)
        self.assertEqual(await self.held(), "")

    async def test_only_with_it_on(self):
        self.assertIn("Hands-free is on", lockdown.about(OWNER))
        self.switch(OWNER, ["mail"])
        self.assertNotIn("Hands-free is on", lockdown.about(OWNER))
        await self.talk(status=404)
        await self.talk(locked=0, status=404)
        for path in ("/handsfree", "/held", "/wake"):
            self.assertEqual((await self.post(path, {}))[0], 404, path)
        self.assertNotIn("hands_free", json.loads((await self.get("/me"))[2]))
        self.assertEqual(self.clips, [])
        status, raw = await self.post(f"/talk?id={uuid.uuid4()}", A_SECOND)       # the talk button is as it was
        self.assertEqual((status, said(told(raw))), (200, ["Sure."]))

    async def test_what_makes_no_sense(self):
        good = str(uuid.uuid4())
        for q in (f"id={good}&from=siri", f"id={good}&locked=0", f"id={good}&from=wake&locked=2", "from=wake", f"id={good}&from=wake&ago=x"):
            self.assertEqual((await self.post(f"/talk?{q}", A_SECOND))[0], 400, q)
        for body in ({}, {"id": good}, {"id": "x", "ago": 1}, {"id": good, "ago": -1}, {"id": good, "ago": True}, {"id": good, "ago": "1"}, []):
            self.assertEqual((await self.post("/handsfree", body))[0], 400, body)
        self.assertEqual((await self.post("/held", {"forget": 1}))[0], 400)
        self.assertEqual((await self.post("/wake", {"events": [{"said": "hello"}]}))[0], 400)
        self.assertEqual(await self.on(ago=500), {"ok": False, "left_s": 0})
        self.assertEqual(self.clips, [])

    async def test_off_and_what_the_app_is_told(self):
        await self.on()
        self.assertEqual(json.loads((await self.post("/handsfree", {"off": True}))[1]), {"ok": True, "left_s": 0})
        self.assertIn({"unlock": True}, await self.talk())
        self.assertEqual(json.loads((await self.get("/me"))[2])["hands_free"],
                         {"minutes": 10, "follow_up_s": 60, "locked": "questions", "aloud": True, "ears": False, "listener": ""})

    async def test_nothing_said_is_in_the_log(self):
        await self.on()
        await self.talk(HEY + "about the zebra")
        await self.post("/handsfree", {"off": True})
        await self.talk(HEY + "about the zebra")
        self.assertFalse([x for x in self.logged if "zebra" in x or "from=" in x])


class HowItsGoing(Case):
    NOW = 1_800_000_000.0

    def one(self, **more):
        return {"at": self.NOW - 60, "what": "woke", "sure": 0.913, "locked": True, "check": "name", **more}

    def test_only_numbers_and_fixed_words(self):
        with mock.patch.object(json_state.time, "time", lambda: self.NOW):
            self.assertEqual(wake_word.note(OWNER, [self.one(), self.one(what="nearly", locked=False)], self.NOW), 2)
            self.assertEqual(json_state.read_log(wake_word.path(OWNER))[0],
                             {"at": self.NOW, "heard_at": self.NOW - 60, "what": "woke", "sure": 0.91, "locked": True, "check": "name"})
            for bad in (None, [], {}, [self.one()] * 101, [self.one(said="hello")], [{"what": "woke"}], [self.one(what="hello")],
                        [self.one(sure=2)], [self.one(sure=True)], [self.one(sure=float("nan"))], [self.one(check="hello")],
                        [self.one(what=["woke"])], [self.one(locked="yes")], [self.one(at=self.NOW + 3600)], [self.one(at=0)],
                        [self.one(), self.one(check=5)]):
                with self.assertRaises(ValueError, msg=bad):
                    wake_word.note(OWNER, bad, self.NOW)
        self.assertEqual(wake_word.report(OWNER, self.NOW),
                         "In the last 30 days: woke 1 time, nearly woke 1 time. Locked for 1 of them.")

    def test_its_the_owners_phones_only(self):
        self.assertTrue(hh.may(OWNER, "hands_free"))
        for line in OTHERS:
            self.assertFalse(hh.may(line, "hands_free"), line)
        self.assertFalse(hh.PHONE_ITEMS["hands_free"])                     # off until they pick it

    def test_it_isnt_offered_before_the_app_can_listen(self):
        with mock.patch.object(wake_name, "app_here", lambda: False):
            self.assertEqual(wake_word.items(), [w for w in hh.PHONE_ITEMS if w != "hands_free"])
        with mock.patch.object(wake_name, "app_here", lambda: True):
            self.assertEqual(wake_word.items(), list(hh.PHONE_ITEMS))


class InSetup(SetupCase):
    ASKED = {"phone__talking": "10 minutes", "phone__locked": "plain questions", "phone__ears": "no", "phone__aloud": "yes"}

    def setUp(self):
        super().setUp()
        self.patch(wake_name, "app_here", lambda: True)

    def test_its_asked_once_its_picked(self):
        hh.phone_line("sam", ["mail"])
        self.assertTrue(self.go(phone__menu=["hands-free", "leave it like this"], **self.ASKED))
        self.assertTrue(hh.may(LINE, "hands_free"))
        asked = [q for q in self.asked if q.key in ("phone.talking", "phone.locked", "phone.ears", "phone.aloud")]
        self.assertEqual(len(asked), 4)
        self.assertEqual(handsfree.settings(), config.DEFAULTS["hands_free"])
        self.assertTrue(all(dict(q.card)["The risk"] and dict(q.card)["We recommend"] for q in asked))

    def test_letting_a_locked_phone_do_more_is_told(self):
        self.go()
        self.told.clear()
        with mock.patch.object(alerts, "owner", side_effect=lambda title, text, **k: self.told.append((title, k["security"]))):
            self.assertTrue(self.go("hands-free", **{**self.ASKED, "phone__locked": "everything", "phone__talking": "not at all"}))
            self.assertEqual((handsfree.settings()["locked"], handsfree.settings()["minutes"]), ("everything", 0))
            self.assertTrue(self.go("hands-free", **{**self.ASKED, "phone__locked": "nothing", "phone__talking": "not at all"}))
            self.assertEqual(self.told, [("Your locked phone may do more", True)])
            self.assertEqual(setup_phone._locked_words(), "nothing while locked")
            self.go("hands-free", **{**self.ASKED, "phone__aloud": "no"})
            self.assertEqual(len(self.told), 2)                            # ten minutes again
            self.go("hands-free", **{**self.ASKED, "phone__aloud": "yes"})
            self.assertEqual(len(self.told), 3)

    def test_before_the_app_can_listen_nothing_is_asked(self):
        self.patch(wake_name, "app_here", lambda: False)
        self.go()
        menu = next(q for q in self.asked if q.key == "phone.menu")
        self.assertNotIn("hands_free", [p.value for p in menu.picks])
        self.assertFalse(next(p for p in setup_phone.PARTS if p.key == "hands-free").there())


if __name__ == "__main__":
    unittest.main()
