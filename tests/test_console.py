# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What's said to the program itself: which words count, who may, what each one
does to the conversation, and that nothing but a person's own words sets one off."""
import asyncio
import json
import time
import unittest
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests.test_brain import SID, Claude, done, words
from tests.test_jobs import DeskCase
from tests.test_main import LineCase
from tests.test_walls import OWNER, Case

from assistant import (
    brain as brain_mod, compaction, config, console, desk, household as hh, notice_memory, orb_controls, signals,
    transcript, usage_gate, usage_log, usage_meters)

DEEP, FAST = config.CFG["deep_model"], config.CFG["model"]


def answer(case, only_owner):
    """The owner's answer about who uses the Mac (mac_use.py)."""
    house = hh.load()
    data = json.loads(hh.path().read_text())
    hh.save(data, mac_use={"only_owner": only_owner, "people": sorted(house.people), "owner": hh.owner().id})
    case.assertTrue(hh.mac_answered())


class Words(unittest.TestCase):
    def test_what_counts(self):
        for verb, said in {
            "clear": ("Clear the session.", "clear context", "Start a new conversation", "Fresh slate!"),
            "compact": ("Compact the session.", "compact this conversation"),
            "deep": ("Go deep.", "go-deep", "switch to the deep model", "use the deep model", "Deep model",
                     "switch to deep"),
            "fast": ("Go fast.", "back to the fast model", "go back to the everyday model", "use the fast model"),
            "usage": ("Usage report.", "give me the usage report"),
            "effort:high": ("Set effort to high.", "set the effort to high"),
            "effort:max": ("set effort to max",),
            "effort:": ("set effort to normal",),
            "mute": ("Mute yourself.",), "unmute": ("unmute yourself",), "replay": ("Say that again.", "repeat that"),
            "stop": ("Stop talking.",),
        }.items():
            for s in said:
                self.assertEqual(console.match(s), verb, s)

    def test_the_orbs_panels(self):
        for verb, said in {
            "show:conversation": ("Show the conversation.", "open the chat", "bring up the conversation"),
            "close:": ("Close that.", "hide this", "put that away", "take that down", "close the panel"),
            "close:document": ("close the document",), "close:conversation": ("Hide the conversation.", "put away the chat"),
            "bigger:": ("make that bigger", "make this larger"), "smaller:document": ("make the document smaller",),
            "move:": ("move that to the other screen", "put this on the other screen"),
            "back:": ("put that back", "put that back beside the orb"),
        }.items():
            for s in said:
                self.assertEqual(console.match(s), f"panel:{verb}", s)
                do, which = verb.split(":")
                self.assertTrue(do in orb_controls.PANEL_DOES and which in ("", *orb_controls.PANELS))
        for s in ("close the door", "make that bigger tomorrow", "show the document", "close", "put that on the list",
                  "move that to friday", "take that down to the basement"):
            self.assertIsNone(console.match(s), s)

    def test_a_name_and_manners_around_it(self):
        for s in ("Hey Juniper, go deep.", "Juniper go deep please", "okay, go deep now", "Please go deep, Juniper"):
            self.assertEqual(console.match(s, "Juniper"), "deep", s)
        self.assertIsNone(console.match("Hey Juniper, go deep.", "Rowan"))
        self.assertEqual(console.match("Dr. Who, go deep", "Dr. Who"), "deep")
        self.assertEqual(console.match("Max, set effort to max", "Max"), "effort:max")
        self.assertEqual(console.match("go deep, Max", "Max"), "deep")

    def test_anything_else_is_for_the_conversation(self):
        for s in ("", "please", None, "how do I go deep in the pool", "go deep on gutter guards", "clear the table",
                  "clear the session and tell me a joke", "don't clear the session", "is there a usage report",
                  "set effort to extreme", "mute", "stop", "the model", "that again", "go", "compact"):
            self.assertIsNone(console.match(s), s)


class WhoMay(Case):
    def test_the_deep_model_and_effort(self):
        self.assertTrue(console.may_spend_more(OWNER))
        for line in ("mac", "alex-phone", "robin-tablet", "nobody", None, ""):
            self.assertFalse(console.may_spend_more(line), line)

    def test_an_owner_can_let_somebody_have_them(self):
        hh.answer("alex", on=["deep_model"])
        self.assertTrue(console.may_spend_more("alex-phone"))
        self.assertIn("go deep", console.about("alex-phone"))
        hh.answer("alex", on=[])
        self.assertFalse(console.may_spend_more("alex-phone"))

    def test_a_child_isnt_told_about_them(self):
        got = console.about("robin-tablet")
        for words in ("deep", "effort", "usage", "go fast"):
            self.assertNotIn(words, got)
        self.assertIn("clear the session", got)
        hh.answer("robin", on=["deep_model"])
        self.assertIn("go deep", console.about("robin-tablet"))

    def test_at_the_mac_only_while_nobody_else_uses_it(self):
        answer(self, False)
        self.assertFalse(console.may_spend_more("mac"))
        answer(self, True)
        self.assertTrue(console.may_spend_more("mac"))
        self.assertFalse(console.may_spend_more("alex-phone"))
        data = json.loads(hh.path().read_text())            # someone's added: the answer no longer stands
        data["people"]["newcomer"] = {"name": "New Example", "tier": "guest"}
        hh.save(data)
        self.assertFalse(console.may_spend_more("mac"))
        hh.path().write_text("{oops")
        self.assertFalse(console.may_spend_more("mac"))
        self.assertFalse(console.may_spend_more(OWNER))

    def test_what_the_conversation_is_told(self):
        self.assertIn("go deep", console.about(OWNER))
        for line in ("mac", "alex-phone"):
            self.assertNotIn("go deep", console.about(line))
            self.assertNotIn("set effort", console.about(line))
            self.assertIn("clear the session", desk.instruction(line))
        for line in (OWNER, "mac"):               # every phrase it's told about is one that works
            for phrase in console.about(line).split('"')[1::2]:
                self.assertTrue(console.match(phrase), phrase)


class Usage(Case):
    def setUp(self):
        super().setUp()
        now = time.time()
        self.reading = {"at": now, "five_hour": {"pct": 42.0, "resets": now + 3600},
                        "week": {"pct": 61.0, "resets": now - 5}}
        for p in (mock.patch.object(usage_meters, "fresh", side_effect=lambda now=None: self.reading),
                  mock.patch.object(usage_log, "report", side_effect=lambda line, days=7: f"report for {line}")):
            p.start()
            self.addCleanup(p.stop)

    def shown(self, on):
        return mock.patch.object(config, "load", return_value={**config.load(), "show_usage": on})

    def test_the_owner_hears_all_of_it(self):
        said = console.usage_words(OWNER)
        self.assertIn("42 percent", said)
        self.assertIn(f"report for {OWNER}", said)
        self.assertNotIn("%", said)

    def test_the_mac_says_the_meters_only_if_the_owner_shows_them_there(self):
        with self.shown(False):
            self.assertEqual(console.usage_words("mac"), console.USAGE_OWNERS)
        with self.shown(True):
            said = console.usage_words("mac")
            self.assertIn("five-hour window is 42 percent used and starts again", said)
            self.assertIn("The week is 0 percent used.", said)      # past its start again
            self.assertNotIn("report", said)
            self.reading = {**self.reading, "at": time.time() - 3600}
            self.assertIn("can't be read", console.usage_words("mac"))
            self.reading = None
            self.assertIn("can't be read", console.usage_words("mac"))

    def test_nobody_else_hears_a_number(self):
        with self.shown(True):
            for line in ("alex-phone", "robin-tablet", "nobody"):
                self.assertEqual(console.usage_words(line), f"report for {line}")    # which refuses them itself


class OnTheDesk(DeskCase):
    async def test_a_child_gets_a_kind_no(self):
        d = await self.desk("robin-tablet")
        for verb in ("deep", "effort:max"):
            self.assertEqual(await console.run(d, verb), console.A_CHILDS)
        self.assertEqual((d.model, d.effort), ("", None))
        d = await self.desk("alex-phone")
        self.assertEqual(await console.run(d, "deep"), console.OWNERS)

    async def test_clear_starts_over_and_nothing_brings_it_back(self):
        d = await self.desk()
        transcript.append(OWNER, False, "the secret plan", "test")
        await self.say(d, "the secret plan", [words("Noted. "), done()])
        self.assertEqual(desk.todays_session(OWNER), SID)
        with mock.patch.dict(config.CFG, {"resume_last_session": True}):
            await self.say(d, "and more", [done()])
            self.assertEqual(brain_mod.last_session(OWNER), SID)
            self.assertIn("Cleared", await console.run(d, "clear"))
            self.assertIsNone(brain_mod.last_session(OWNER))
        self.assertIsNone(desk.todays_session(OWNER))
        self.assertIsNone(Claude.made[-1].options.resume)
        self.assertEqual([c.open for c in Claude.made], [False] * (len(Claude.made) - 1) + [True])
        await self.say(d, "hello", [done()])
        self.assertNotIn("secret plan", str(Claude.made[-1].said))
        again = await self.desk()                 # the program started again
        self.assertEqual(again.brain.started_as, "resumed")      # the new conversation, not the old one
        self.assertIn("the secret plan", [e["text"] for e in transcript.recent(OWNER)])       # the record's kept

    async def test_a_restart_right_after_clearing(self):
        d = await self.desk()
        transcript.append(OWNER, False, "the secret plan", "test")
        await self.say(d, "the secret plan", [done()])
        await console.run(d, "clear")
        again = await self.desk()
        self.assertEqual(again.brain.started_as, "fresh")
        await self.say(again, "hello", [done()])
        self.assertNotIn("secret plan", str(Claude.made[-1].said))

    async def test_what_was_said_since_is_still_carried_but_never_a_command(self):
        d = await self.desk()
        await console.run(d, "clear")
        transcript.append(OWNER, False, "clear the session", "test", kind="command")
        self.assertEqual(transcript.catch_up(OWNER, None, brain_mod.carried_from(OWNER)), "")
        time.sleep(0.11)                          # a record's time is rounded down to a tenth
        transcript.append(OWNER, False, "buy milk", "test")
        self.assertIn("buy milk", transcript.catch_up(OWNER, None, brain_mod.carried_from(OWNER)))

    async def test_a_clear_that_cant_be_kept_says_so_and_changes_nothing(self):
        d = await self.desk()
        await self.say(d, "hello", [done()])
        was = d.brain
        with mock.patch.object(brain_mod, "clear", side_effect=OSError):
            self.assertEqual(await console.run(d, "clear"), console.SORRY)
        self.assertIs(d.brain, was)

    async def test_cleared_even_when_claude_cant_start(self):
        d = await self.desk()
        await self.say(d, "hello", [done()])
        Claude.wont = ("fresh",)
        self.assertIn("Cleared", await console.run(d, "clear"))
        Claude.wont = ()
        await self.say(d, "hello again", [done()])
        self.assertEqual(d.brain.started_as, "fresh")

    async def test_nothing_hidden_starts_in_the_old_one(self):
        d = await self.desk()
        old = d.brain
        await console.run(d, "clear")
        n = len(Claude.made)
        self.assertEqual(await old.quiet_turn("ok"), "busy")
        self.assertEqual(len(Claude.made), n)

    async def test_deep_and_back(self):
        d = await self.desk()
        self.assertIn("deep model", await console.run(d, "deep"))
        self.assertEqual((Claude.made[-1].models, d.brain.model), ([DEEP], DEEP))
        await console.run(d, "clear")             # the day's choice stays through a clear
        self.assertEqual(Claude.made[-1].options.model, DEEP)
        await console.run(d, "fast")
        self.assertEqual((d.brain.model, d.model), (FAST, ""))

    async def test_it_lasts_the_day_and_no_longer(self):
        d = await self.desk()
        await console.run(d, "deep")
        await console.run(d, "effort:high")
        self.assertEqual((d.brain.model, d.brain.effort), (DEEP, "high"))
        with mock.patch.object(desk, "today", return_value="2031-01-01"):
            await self.say(d, "morning", [done()])
            self.assertEqual((Claude.made[-1].options.model, d.brain.effort), (FAST, config.CFG["effort"]))

    async def test_effort_and_back_to_the_models_own(self):
        d = await self.desk()
        await self.say(d, "hello", [done()])
        self.assertIn("low", await console.run(d, "effort:low"))
        self.assertEqual((Claude.made[-1].options.effort, Claude.made[-1].options.resume), ("low", SID))
        self.assertIn("normal", await console.run(d, "effort:"))
        self.assertEqual((Claude.made[-1].options.effort, Claude.made[-1].options.resume), (None, SID))

    async def test_the_shared_mac_and_other_lines_dont_get_the_deep_model(self):
        for line, why in (("mac", console.OWNERS_AT_MAC), ("alex-phone", console.OWNERS)):
            d = await self.desk(line)
            for verb in ("deep", "effort:max"):
                self.assertEqual(await console.run(d, verb), why)
            self.assertEqual((d.brain.model, d.brain.effort, Claude.made[-1].models), (FAST, config.CFG["effort"], []))
            self.assertIn("Cleared", await console.run(d, "clear"))
            self.assertIn("everyday", await console.run(d, "fast"))

    async def test_others_start_using_the_mac(self):
        answer(self, True)
        d = await self.desk("mac")
        await console.run(d, "deep")
        self.assertEqual(d.brain.model, DEEP)
        answer(self, False)
        await self.say(d, "hello", [done()])
        self.assertEqual((d.brain.model, d.model), (FAST, ""))

    async def test_a_switch_back_that_didnt_happen_is_tried_again(self):
        answer(self, True)
        d = await self.desk("mac")
        await self.say(d, "hello", [done()])
        await console.run(d, "deep")
        answer(self, False)
        with mock.patch.object(brain_mod.Brain, "switch", side_effect=asyncio.CancelledError):
            with self.assertRaises(asyncio.CancelledError):
                await self.say(d, "hello", [done()])          # they pressed the key just then
        self.assertEqual(d.brain.model, DEEP)
        await self.say(d, "hello", [done()])
        self.assertEqual((d.brain.model, d.model), (FAST, ""))

    async def test_a_switch_that_didnt_work_isnt_used_later(self):
        d = await self.desk()
        await self.say(d, "hello", [done()])
        Claude.wont = ("resumed", "fresh")
        with mock.patch.object(Claude, "set_model", side_effect=ConnectionError):
            self.assertEqual(await console.run(d, "deep"), console.SORRY)
        Claude.wont = ()
        await console.run(d, "clear")
        self.assertEqual((d.brain.model, Claude.made[-1].options.model), (FAST, FAST))

    async def hidden(self, d):
        """A turn keeping the conversation ready, running now."""
        await self.say(d, "hello", [done()])
        Claude.script = [["hang"]]
        task = asyncio.ensure_future(d.brain.quiet_turn("ok", 30, lambda: d.brain.wanted))
        await asyncio.sleep(0.05)
        self.assertTrue(d.brain._hidden)
        return task

    async def test_each_waits_for_a_hidden_turn(self):
        for verb, said in (("compact", "summed up"), ("deep", "deep model"), ("effort:high", "high"),
                           ("clear", "Cleared")):
            d = await self.desk()
            with mock.patch.dict(config.CFG, {"resume_last_session": True}), \
                    mock.patch.object(brain_mod, "before_turn", return_value="before"):
                task = await self.hidden(d)
                self.assertIn(said, await console.run(d, verb), verb)
                self.assertTrue(task.done(), verb)
            self.assertEqual(sum(c.open for c in Claude.made), 1, verb)       # one is open, and it's the desk's
            self.assertIs(d.brain._client, Claude.made[-1], verb)
            Claude.made.clear()
        self.assertIsNone(brain_mod.last_session(OWNER))
        self.assertIsNone(desk.todays_session(OWNER))

    async def test_clear_forgets_how_they_answered_a_notice(self):
        notice_memory.claim(OWNER, "x", "a job was held")
        notice_memory.answer(OWNER, "that's fine, the secret plan can wait")
        d = await self.desk()
        await console.run(d, "clear")
        told = notice_memory.told_lately(OWNER)
        self.assertIn("a job was held", told)
        self.assertNotIn("secret plan", told)

    async def test_compact(self):
        d = await self.desk()
        self.assertIn("nothing", await console.run(d, "compact"))
        self.assertEqual(Claude.made[-1].said, [])
        await self.say(d, "hello", [done()])
        Claude.script = [[done()]]
        self.assertIn("summed up", await console.run(d, "compact"))
        self.assertEqual(Claude.made[-1].said[-1], "/compact")
        self.assertTrue(d.brain.catch_up)
        with mock.patch.object(compaction, "at_once", return_value="timeout"):
            self.assertEqual(await console.run(d, "compact"), console.SORRY)

    async def test_compact_after_the_program_started_again(self):
        d = await self.desk()
        await self.say(d, "hello", [done()])
        again = await self.desk()
        Claude.script = [[done()]]
        self.assertIn("summed up", await console.run(again, "compact"))

    async def test_a_compact_cut_off_goes_on_as_it_was(self):
        d = await self.desk()
        await self.say(d, "hello", [done()])
        Claude.script = [["hang"]]
        task = asyncio.ensure_future(console.run(d, "compact"))
        await asyncio.sleep(0.05)
        task.cancel()
        await asyncio.wait({task})
        self.assertTrue(task.cancelled())
        await self.say(d, "still there?", [words("Yes. "), done()])
        self.assertEqual(Claude.made[-1].options.resume, SID)

    async def test_trouble_is_said_plainly(self):
        d = await self.desk()
        with mock.patch.object(d, "switch", side_effect=brain_mod.NoBrain("no")):
            self.assertEqual(await console.run(d, "fast"), console.SORRY)


class AtTheMac(LineCase):
    """Said at the Mac's line: done there, and never handed to the model."""

    def setUp(self):
        super().setUp()
        self.did, self.hang = [], None

        async def run(_desk, verb):
            self.did.append(verb)
            if self.hang:
                await self.hang.wait()
                self.did.append("finished")
            return "All right."
        p = mock.patch.object(console, "run", side_effect=run)
        p.start()
        self.addCleanup(p.stop)

    async def test_the_model_never_hears_it(self):
        await self.line.heard("Clear the session.")
        await self.settle()
        self.assertEqual((self.did, self.line.desk.asked), (["clear"], []))
        self.assertEqual(self.mouth.said, [("say", "All right.")])
        self.assertEqual([(e["text"], e["kind"]) for e in transcript.recent(hh.MAC)],
                         [("Clear the session.", "command"), ("All right.", "command")])
        self.assertEqual([e["text"] for e in signals.recent_said()], ["Clear the session.", "All right."])
        await self.line.heard("clear the table")
        await self.settle()
        self.assertEqual((self.did, self.line.desk.asked), (["clear"], ["clear the table"]))

    async def test_by_the_assistants_own_name(self):
        await self.line.heard(f"Hey {hh.assistant_name()}, go deep")
        await self.settle()
        self.assertEqual(self.did, ["deep"])

    async def test_it_cuts_off_an_answer_and_a_question(self):
        got = {}

        async def ask(text, **kw):
            got["answer"] = await self.line.ask_person("Can I send that email?")
            yield "Okay."
        self.line.desk.ask = ask
        await self.line.heard("send the email")
        await asyncio.sleep(0.05)
        self.assertTrue(self.line.waiting_answer)
        await self.line.heard("go fast")
        await self.settle()
        self.assertEqual((got, self.did, self.line.waiting_answer), ({}, ["fast"], False))

    async def test_only_stop_ends_a_question(self):
        got, self.mouth.can_replay = {}, True

        async def ask(text, **kw):
            got["answer"] = await self.line.ask_person("Can I send that email?")
            yield "Okay."
        self.line.desk.ask = ask
        await self.line.heard("send the email")
        await asyncio.sleep(0.05)
        await self.line.heard("say that again")
        await self.line.heard("mute yourself")
        self.assertEqual((self.mouth.replayed, self.mouth.muted, self.line.waiting_answer), (1, True, True))
        await self.line.heard("yes")
        await self.settle()
        self.assertEqual(got, {"answer": "yes"})
        await self.line.heard("send the email")
        await asyncio.sleep(0.05)
        await self.line.heard("stop talking")
        self.assertFalse(self.line.waiting_answer or self.line.task)

    async def test_talked_over_a_switch_is_finished_first_and_a_report_is_dropped(self):
        for said, then in (("go deep", ["deep", "finished"]), ("usage report", ["usage"]),
                           ("compact the session", ["compact"])):
            self.did.clear()
            self.hang = asyncio.Event()
            await self.line.heard(said)
            await asyncio.sleep(0.05)
            next_one = asyncio.ensure_future(self.line.heard("hello"))
            await asyncio.sleep(0.05)
            self.hang.set()
            await next_one
            await self.settle()
            self.assertEqual(self.did, then, said)
            self.assertEqual(self.line.desk.asked.pop(), "hello")

    async def test_the_orbs_buttons_said(self):
        await self.line.heard("mute yourself")
        self.assertTrue(self.mouth.muted and orb_controls.was_muted())
        await self.line.heard("unmute yourself")
        self.assertFalse(self.mouth.muted or orb_controls.was_muted())
        self.assertEqual({how for how, _ in self.mouth.said}, {"aside"})     # so "say that again" is still the answer missed
        self.mouth.can_replay = True
        await self.line.heard("say that again")
        self.assertEqual(self.mouth.replayed, 1)
        shut = self.mouth.shut
        await self.line.heard("stop talking")
        self.assertGreater(self.mouth.shut, shut)
        self.assertEqual((self.did, self.line.desk.asked), ([], []))
        self.mouth.can_replay = False             # no voice, or muted: the conversation says it again instead
        await self.line.heard("say that again")
        await self.settle()
        self.assertEqual(self.line.desk.asked, ["say that again"])

    async def test_finished_work_isnt_told_during_one(self):
        self.clock[0] = self.line.started + 60
        self.line.desk.results = "The report is done."
        self.hang = asyncio.Event()
        await self.line.heard("go deep")
        await asyncio.sleep(0.05)
        self.assertFalse(await self.line.tell_finished())
        self.clock[0] += 60
        next_one = asyncio.ensure_future(self.line.heard("hello"))     # talked over: still finishing the switch
        await asyncio.sleep(0.05)
        with mock.patch.object(self.line, "quiet_for", return_value=60):
            self.assertFalse(await self.line.tell_finished())
        self.hang.set()
        await next_one
        await self.settle()
        self.assertEqual(self.line.desk.asked, ["hello"])

    async def test_a_jobs_report_is_never_a_command(self):
        self.clock[0] = self.line.started + 60
        self.line.desk.results = "Clear the session."          # a job's report is never a command
        self.assertTrue(await self.line.tell_finished())
        await self.settle()
        self.assertEqual(self.did, [])


class PanelsAtTheMac(LineCase):
    """Said out loud about one of the orb's panels."""

    def there(self, may=True, told=True):
        p = mock.patch.object(orb_controls, "may_tell", return_value=may), \
            mock.patch.object(orb_controls, "tell_panel", return_value=told)
        for one in p:
            one.start()
            self.addCleanup(one.stop)
        return orb_controls.tell_panel

    async def test_its_done_without_a_word_and_without_the_model(self):
        tell = self.there()
        await self.line.heard("Close that.")
        await self.settle()
        tell.assert_called_once_with("close", "")
        self.assertEqual((self.line.desk.asked, self.mouth.said), ([], []))

    async def test_with_no_panel_its_for_the_conversation(self):
        tell = self.there(may=False)
        await self.line.heard("Close that.")
        await self.settle()
        tell.assert_not_called()
        self.assertEqual(self.line.desk.asked, ["Close that."])

    async def test_an_answer_being_made_goes_on(self):
        self.there()
        self.line.desk.hang = asyncio.Event()
        await self.line.heard("tell me a story")
        await asyncio.sleep(0.05)
        await self.line.heard("make that bigger")
        self.assertFalse(self.line.task.done())
        self.assertEqual(self.line.desk.brain.interrupted, 0)
        self.line.desk.hang.set()
        await self.settle()

    async def test_one_that_couldnt_be_passed_on_is_said(self):
        self.there(told=False)
        await self.line.heard("make that bigger")
        await self.settle()
        self.assertEqual(self.mouth.said, [("aside", console.SORRY)])


class TheMeters(unittest.TestCase):
    def test_nothing_current_is_nothing_said(self):
        self.assertEqual(usage_gate.meters_words(None), "")
        self.assertEqual(usage_gate.meters_words({"at": 0, "week": {"pct": 5}}), "")


if __name__ == "__main__":
    unittest.main()
