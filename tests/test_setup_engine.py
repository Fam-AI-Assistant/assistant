# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setup's machinery, with made-up steps: what counts as an answer, which steps
are asked, what's written down and when, and one setup at a time."""
import json
import os
import subprocess
import sys
import unittest

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)

from assistant import private_logs, setup_engine as engine
from assistant.setup_engine import DoesntFit, Pick, Question, Session, Step, card, plain_words, yes_no

COLORS = (Pick("red", says="Like a fire engine."), Pick("blue", "sky blue", also=("azure",)))


class WhatCountsAsAnAnswer(unittest.TestCase):
    def refused(self, q, *typed):
        for t in typed:
            with self.assertRaises(DoesntFit, msg=t):
                q.read(t)

    def test_words(self):
        q = Question("name", "Its name:", keep="Juniper", **plain_words(10))
        self.assertEqual([q.read(t) for t in ("", "  ", " Rowan  B ")], ["Juniper", "Juniper", "Rowan B"])
        self.refused(q, "x" * 11, "a\x1bb")
        self.refused(Question("name", "Its name:", **plain_words(10)), "", " ")
        self.assertIn("10 letters", q.hint())

    def test_yes_or_no(self):
        q = yes_no("more", "Add someone?")
        self.assertEqual([q.read(t) for t in ("Yes", "y.", "NO!", "not  now")], [True, True, False, False])
        self.refused(q, "", "maybe", "yes but no")
        self.assertEqual([yes_no("more", "More?", keep).read("") for keep in (True, False)], [True, False])

    def test_one_of(self):
        q = Question("color", "Which?", engine.ONE_OF, picks=COLORS, keep="blue")
        self.assertEqual([q.read(t) for t in ("RED", "Sky  Blue.", "azure", "")], ["red", "blue", "blue", "blue"])
        self.refused(q, "blue", "green")                                   # the word shown is what counts
        self.assertEqual(q.hint(), "Type one of: azure, red, sky blue, or press Return.")
        with self.assertRaises(ValueError):                                # no answer has to mean one of them
            Question("color", "Which?", engine.ONE_OF, picks=COLORS, keep="green")

    def test_hidden(self):
        q = Question("key", "Paste it:", engine.HIDDEN, keep="", fits=lambda t: t if " " not in t else None)
        self.assertEqual([q.read(t) for t in ("", "test-token")], ["", "test-token"])
        self.refused(q, "has spaces")

    def test_as_plain_data(self):
        q = Question("color", "Which?", engine.ONE_OF, picks=COLORS, keep="blue", about=("Pick one.",), title="Color",
                     card=card("Paints it.", "", "blue", "It may clash."), keep_says="leaves it blue")
        got = q.shown()
        self.assertEqual(json.loads(json.dumps(got)), got)
        self.assertEqual((got["keep"], got["must"]), ("sky blue", False))
        self.assertEqual(got["picks"][1], {"word": "sky blue", "says": "", "plays": False})
        self.assertEqual([row[0] for row in got["card"]], ["What it does", "We recommend", "The risk"])

    def test_whats_behind_a_hidden_one_is_never_shown(self):
        got = Question("key", "Paste it:", engine.HIDDEN, keep="test-token").shown()
        self.assertNotIn("test-token", str(got))
        self.assertFalse(got["must"])


class GoingThroughIt(unittest.TestCase):
    def setUp(self):
        self.addCleanup(engine.path().unlink, missing_ok=True)
        self.asked, self.closed, self.leave = [], [], set()
        self.undoes = {}
        self.steps = tuple(Step(n, self.step(n)) for n in ("one", "two", "three"))

    def step(self, name):
        def ask(s, part):
            try:
                self.asked.append((name, part))
                got = yield Question(name, f"{name}?", keep="same")
                s.answers[name] = got
                if got != "same" and name in self.undoes:
                    s.undo(self.undoes[name])
                return name not in self.leave
            finally:
                self.closed.append(name)
        return ask

    def go(self, *answers, **how):
        with Session(self.steps, lambda _: None, **how) as s:
            s.start()
            for a in answers:
                s.answer(a)
            self.waiting = s.question and s.question.key
        return s

    def done(self):
        return engine.progress(self.steps)["done"]

    def test_each_step_is_written_down_as_its_finished_and_picked_up_after(self):
        self.go("a", "b")
        self.assertEqual((self.done(), self.waiting), (["one", "two"], "three"))
        got = json.loads(engine.path().read_text())
        self.assertEqual((got["version"], set(got["when"])), (engine.VERSION, {"one", "two"}))
        self.assertTrue(private_logs.is_private(engine.path()))
        self.asked.clear()
        self.assertEqual(self.go("c").finished, ["three"])
        self.assertEqual((self.asked, self.done()), ([("three", "")], ["one", "two", "three"]))
        self.assertEqual(self.go().finished, [])                           # nothing left to ask
        self.assertIsNone(self.waiting)

    def test_an_answer_that_doesnt_fit_moves_nothing(self):
        self.steps = (Step("one", lambda s, part: (yield yes_no("one", "One?"))),)
        with Session(self.steps, lambda _: None) as s:
            s.start()
            with self.assertRaises(DoesntFit):
                s.answer("maybe")
            self.assertEqual(s.question.key, "one")
            self.assertFalse(s.kept)
            s.answer("yes")
            self.assertTrue(s.kept)
        self.assertEqual(self.done(), ["one"])

    def test_one_left_for_later_is_asked_again_and_the_rest_goes_on(self):
        self.leave = {"two"}
        s = self.go("a", "b", "c")
        self.assertEqual((s.left, self.done()), (["two"], ["one", "three"]))
        self.leave = set()
        self.assertEqual(self.go("b").finished, ["two"])
        self.assertEqual(self.done(), ["one", "two", "three"])

    def test_left_for_later_by_the_window(self):
        """What its Skip for now and Back do."""
        def click(what, *answers, **how):
            with Session(self.steps, lambda _: None, **how) as s:
                s.start()
                for a in answers:
                    s.answer(a)
                getattr(s, what)()
                self.waiting = s.question and s.question.key
            return s
        s = click("later", "a")
        self.assertEqual((s.left, self.done(), self.waiting), (["two"], ["one"], "three"))
        self.assertEqual(self.closed, ["one", "two", "three"])
        self.go("b", "c")
        self.assertEqual(click("later", "a", again=True).left, ["two"])    # every step again, and that one's not done now
        self.go("b", "c")
        s = click("leave", only="two")
        self.assertEqual((s.left, s.finished, s.kept, self.waiting, len(self.done())), ([], [], 0, None, 3))
        self.assertEqual(s.partly, [])

        def saves(s, part):                   # as each key is, once it's given
            yield yes_no("two", "Two?")
            s.kept += 1
            yield yes_no("two.more", "And?")
        self.steps = (self.steps[0], Step("two", saves), self.steps[2])
        self.assertEqual(click("leave", "yes", only="two").partly, ["two"])
        self.assertEqual(click("leave", only="two").partly, [])
        self.assertEqual(click("later", "a", "yes", again=True).partly, ["two"])
        self.assertEqual(click("later", "a", again=True).partly, [])       # the step before saved, not this one
        self.steps = (Step("one", self.step("one"), waits=False),)
        with self.assertRaises(ValueError):
            click("later", again=True)

    def test_again_asks_every_step(self):
        self.go("a", "b", "c")
        self.asked.clear()
        self.go("", "", "", again=True)
        self.assertEqual([n for n, _ in self.asked], ["one", "two", "three"])

    def test_one_alone_asks_only_that_and_its_part(self):
        self.go("a", "b", "c")
        self.asked.clear()
        self.go("new", only="two", part="x")
        self.assertEqual((self.asked, self.waiting, len(self.done())), ([("two", "x")], None, 3))

    def test_one_alone_asks_a_finished_one_it_undid_right_after(self):
        self.undoes = {"one": "three"}
        self.go("a", "b", "c")
        self.asked.clear()
        self.go("new", only="one", part="x")
        self.assertEqual(self.waiting, "three")
        self.assertEqual(self.asked, [("one", "x"), ("three", "")])        # the part is the first one's only
        self.assertEqual(self.done(), ["one", "two"])                      # stopped there, so it's asked next time

    def test_one_alone_leaves_whats_not_done_yet(self):
        self.undoes = {"one": "three"}
        self.go("a")
        self.go("new", only="one")
        self.assertIsNone(self.waiting)
        self.assertEqual(self.done(), ["one"])

    def test_stopping_closes_the_step_it_was_on(self):
        self.go()
        self.assertEqual(self.closed, ["one"])
        self.assertFalse(engine.path().exists())

    def test_one_at_a_time_across_programs_and_let_go_at_the_end(self):
        other = ("from assistant import setup_engine as e\n"
                 "try:\n e.Session((), print).close(); print('open')\n"
                 "except e.Problem as why: print(why)")
        def try_it():
            return subprocess.run([sys.executable, "-c", other], capture_output=True, text=True,
                                  env=dict(os.environ)).stdout
        with Session(self.steps, print):
            self.assertIn("another window", try_it())
        self.assertIn("open", try_it())
        self.assertNotIn("another", try_it())

    def test_a_newer_record_stops_it_and_lets_go(self):
        private_logs.write(engine.path(), json.dumps({"version": 2, "done": ["one"]}))
        for _ in range(2):                                                 # the same words twice: the lock was let go
            with self.assertRaisesRegex(engine.Problem, "newer version"):
                Session(self.steps, print)

    def test_a_record_that_makes_no_sense_is_an_empty_one(self):
        for bad in ("{", "[]", '{"done": 3, "when": [], "answers": "x"}', '{"done": ["never heard of it"], "version": "x"}'):
            private_logs.write(engine.path(), bad)
            self.assertEqual(engine.progress(self.steps), {"done": [], "when": {}, "answers": {}}, bad)

    def test_one_from_before_there_were_versions_still_counts(self):
        private_logs.write(engine.path(), json.dumps({"done": ["one"], "answers": {"one": "a"}, "saved": "2026-12-20"}))
        self.assertEqual(engine.progress(self.steps), {"done": ["one"], "when": {}, "answers": {"one": "a"}})


if __name__ == "__main__":
    unittest.main()
