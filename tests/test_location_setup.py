# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setup's step for the family map: nothing on until the owner says so for the
house and each child, never a yes for another grown-up, everything deleted when
it's turned off, and an alert that names people and never a place."""
import json
import unittest
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests.test_location import HERE, MapCase

from assistant import (
    alerts, closing_check, devices, household as hh, location, location_sharing as sharing, setup_engine as engine, setup_location as sl, setup_steps)

RAFT = "The old raft"


class Step(MapCase):
    def setUp(self):
        super().setUp()
        self.told, self.adults, self.said = [], [], []
        for name, fn in (("owner", lambda title, text, **k: self.told.append((title, text, k))),
                         ("adult", lambda who, title, text, **k: self.adults.append((who, title, text, k)))):
            p = mock.patch.object(alerts, name, fn)
            p.start()
            self.addCleanup(p.stop)
        self.has_the_app("sam")

    def has_the_app(self, who, *can):
        devices.note(self.phones[who].id, app={"version": "1.0", "build": 1, "can": list(can or ("map",))})

    def open(self, part=""):
        self.said.clear()
        step = next(s for s in setup_steps.STEPS if s.name == sl.STEP)
        s = engine.Session((step,), self.said.append, only=sl.STEP, part=part)
        self.addCleanup(s.close)
        s.start()
        return s

    def go(self, *answers, part=""):
        """Through it: these answers in their order. The questions' keys, and what each would have kept."""
        s, asked = self.open(part), []
        for a in answers:
            asked.append((s.question.key, s.question.keep))
            s.answer(a)
        self.assertIsNone(s.question, s.question and (s.question.key, s.question.ask))
        s.close()
        self.answers = dict(s.answers)
        return asked

    def on(self):
        """On for the house, offered to both, Robin's on with Drew seeing them and looking allowed, Drew's off."""
        return self.go("yes", "yes", "yes", "yes", "yes", "no", "yes", "yes", "no", "where we are")


class TheFirstTime(Step):
    def test_every_question_and_none_of_them_answers_itself(self):
        asked = self.on()
        self.assertEqual([k for k, _ in asked], ["map", "map.offer", "map.offer", "map.child", "map.child others", "map.child other", "map.child other",
                                                 "map.child look", "map.child", "map.size"])
        self.assertEqual({keep for _, keep in asked}, {None})               # Return is never a yes, or a no, to any of it
        got = sharing.house()
        self.assertEqual((got.on, got.size, set(got.offered)), (True, sharing.WHERE, {"alex", "kim"}))
        self.assertEqual((got.children["robin"].on, got.children["robin"].also, got.children["robin"].may_look, got.children["drew"].on),
                         (True, ("drew",), True, False))
        self.assertEqual(self.answers[sl.STEP], "on")
        self.assertIn("nobody is on it until they say yes", " ".join(map(str, self.said)))
        self.assertEqual(self.seen(), {})                                   # not one person is on it by any of this
        self.assertEqual(sl.now_words(), "on, with 0 of 5 people sharing")

    def test_drives_ask_how_long_and_why_its_a_risk(self):
        s = self.open()
        for a in ("yes", "no", "no", "no", "no", "drives too"):
            s.answer(a)
        self.assertEqual((s.question.key, s.question.keep), ("map.days", None))
        self.assertIn("the more there is for somebody to find", s.question.about[0])
        s.answer("7 days")
        self.assertIsNone(s.question)
        self.assertEqual((sharing.house().size, sharing.house().days), (sharing.DRIVES, 7))

    def test_what_it_says_before_the_first_yes(self):
        s = self.open()
        page = json.dumps([s.question.card, s.question.about])
        for words in ("It isn't a safety service", "may be against the law", "stops after 7 days", "sits on this Mac", "each has picked the other",
                      "Talk about it together"):
            self.assertIn(words, page)

    def test_no_is_an_answer_and_writes_nothing(self):
        self.assertEqual(self.go("no"), [("map", None)])
        self.assertFalse(sharing.folder().exists())
        self.assertEqual((self.answers[sl.STEP], self.told, sl.now_words()), ("off", [], "off"))

    def test_stopping_partway_changes_nothing(self):
        s = self.open()
        for a in ("yes", "yes", "yes", "yes"):
            s.answer(a)
        s.close()
        self.assertFalse(sharing.house().on)
        self.assertEqual(self.told, [])

    def test_it_waits_for_an_app_that_can_show_one(self):
        self.has_the_app("sam", "documents")
        self.assertEqual(self.go(), [])
        self.assertIn(sl.NOT_YET, self.said)
        self.assertNotIn(sl.STEP, self.answers)
        self.assertTrue(sl.stands({}))
        self.has_the_app("alex")                                            # anybody's will do
        self.assertFalse(sl.stands({}))                                     # so it's asked after all
        self.assertTrue(sl.stands({sl.STEP: "off"}))
        devices.remove(self.phones["alex"].id)
        self.assertFalse(sl.can_be_asked())

    def test_nothing_of_it_is_the_assistants_to_answer(self):
        [step] = [s for s in setup_steps.STEPS if s.name == sl.STEP]
        self.assertTrue(step.owner_only)
        names = [s.name for s in setup_steps.STEPS]
        self.assertGreater(names.index(sl.STEP), names.index("phone"))


class FileVault(Step):
    def test_off_is_asked_about_and_can_be_gone_on_with(self):
        self.filevault("false")
        s = self.open()
        s.answer("yes")
        self.assertEqual((s.question.key, s.question.keep), ("map.disk", None))
        page = " ".join(map(str, s.question.about))
        for words in ("turning it on first", "after a power cut or a restart", "the whole assistant waits"):
            self.assertIn(words, page)
        s.answer("no")
        self.assertIsNone(s.question)
        self.assertFalse(sharing.house().on)
        self.assertNotIn(sl.STEP, s.answers)                                # so it's asked again another time
        s.close()
        self.go("yes", "yes", "no", "no", "no", "no", "where we are")
        self.assertTrue(sharing.house().on)

    def test_when_it_cant_be_told_it_says_so(self):
        self.filevault("what")
        self.go("yes", "no", "no", "no", "no", "where we are")
        self.assertIn("couldn't be told", " ".join(map(str, self.said)))
        self.assertTrue(sharing.house().on)


class AgainLater(Step):
    def test_what_was_answered_is_kept_with_return(self):
        self.on()
        self.told.clear()
        before = sharing.house()
        asked = self.go(*[""] * 10)
        self.assertNotIn(None, [keep for _, keep in asked])
        self.assertEqual(sharing.house(), before)
        self.assertEqual(self.told, [])                                     # nobody was put on or taken off

    def test_somebody_new_is_asked_about_with_no_answer_of_their_own(self):
        self.on()
        self.change(lambda d: d["people"]["kim"].update(tier="kid"))        # Kim isn't who they were
        s = self.open()
        for a in ("", ""):
            s.answer(a)
        s.close()
        self.assertEqual(set(sharing.house().offered), {"alex", "kim"})
        self.assertFalse(self.now().may_be_on(hh.load().people["kim"]))     # and what was answered of them doesn't count

    def test_turning_it_off_stops_everybody_and_deletes_it(self):
        self.all_on()
        location.add_place(self.phone("sam"), RAFT, *HERE, 150, self.at)
        self.is_at("alex")
        self.assertEqual(self.go("no", "no"), [("map", "yes"), ("map.off", None)])
        self.assertIn("Nothing was changed.", self.said)
        self.assertTrue(sharing.house().on)
        self.go("no", "yes")
        self.assertEqual((sharing.house().on, self.seen(), self.answers[sl.STEP]), (False, {}, "off"))
        for f in sharing.folder().rglob("*"):
            if f.is_file():
                self.assertNotIn(RAFT.encode(), f.read_bytes(), f.name)
        self.assertFalse(sharing.kept("alex").exists())
        self.assertIn("turned off", self.told[-1][1])

    def test_a_child_whose_grown_up_stopped_it(self):
        self.on()
        self.assertTrue(sharing.stop_child(self.phone("alex"), "robin", self.at + 1))
        self.at += 5
        s = self.open()
        for a in ("yes", "yes", "yes"):
            s.answer(a)
        self.assertEqual((s.question.key, s.question.keep), ("map.child", "no"))
        self.assertIn("Alex Example stopped this for them", " ".join(map(str, s.question.about)))
        s.close()
        self.go("yes", "yes", "yes", "no", "no", "where we are")            # left stopped: nobody's told anything
        self.assertEqual(self.adults, [])
        self.go("yes", "yes", "yes", "yes", "no", "yes", "no", "where we are")
        [(who, title, text, how)] = self.adults
        self.assertEqual(who, "alex")
        self.assertIn("The owner turned it on", text)
        self.assertNotIn("Robin", title + text + str(how))
        self.assertFalse(how["by_mail"])

    def test_a_child_who_said_theyre_grown_isnt_the_owners_to_turn_on(self):
        self.on()
        self.assertTrue(sharing.is_an_adult(self.phone("robin"), self.at + 1))
        asked = self.go("yes", "yes", "yes", "no", "where we are")
        self.assertEqual([k for k, _ in asked].count("map.child"), 1)       # Drew's
        self.assertIn("said on their phone that they're 18 or older", " ".join(map(str, self.said)))

    def test_a_child_whose_record_cant_be_read_isnt_said_to_be_on(self):
        self.on()
        sharing._keep("robin", {})
        sharing._path("robin").write_text("{")
        asked = self.go("yes", "yes", "yes", "no", "where we are")
        self.assertEqual([k for k, _ in asked].count("map.child"), 1)       # Drew's
        self.assertIn("so theirs stays off", " ".join(map(str, self.said)))

    def test_only_a_child_with_a_phone_of_their_own_is_asked_about(self):
        hh.answer("robin", own_phone=False)
        hh.answer("drew", own_phone=False)
        self.assertNotIn("map.child", [k for k, _ in self.go("yes", "no", "no", "where we are")])


class Alerts(Step):
    def test_the_owner_hears_who_and_never_where(self):
        self.on()
        [(title, text, how)] = self.told
        self.assertEqual((title, how["security"]), ("The family map changed", True))
        self.assertIn("it was turned on; put on it: Alex Example, Kim Example and Robin Example", text)
        self.assertIn("If that wasn't you", text)
        self.assertNotIn("Example", how["on_screen"])                       # the Mac's screen is everybody's
        self.told.clear()
        self.go("", "", "no", *[""] * 7)
        [(_, text, _)] = self.told
        self.assertIn("taken off it: Kim Example", text)
        self.assertNotIn("Alex", text)

    def test_who_sees_a_child_and_how_much_is_told_too(self):
        self.on()
        self.told.clear()
        self.go("", "", "", "", "yes", "yes", "yes", "no", "", "drives too", "30 days")
        [(_, text, how)] = self.told
        for words in ("who else sees Robin Example: ", "Kim Example", "Robin Example may not look at it", "drives too, kept 30 days"):
            self.assertIn(words, text)
        self.assertNotIn("Example", how["on_screen"])

    def test_answers_that_were_kept_and_not_finished(self):
        """They're the answers now, so the owner hears of it, and isn't told nothing changed."""
        self.all_on()
        self.is_at("alex")
        with mock.patch.object(sharing, "_forget", side_effect=OSError):
            self.go("no", "yes")
        self.assertFalse(sharing.house().on)
        self.assertIn("turned off", self.told[-1][1])
        self.assertIn("couldn't finish", self.said[-1])
        self.assertNotIn("Nothing was changed", " ".join(map(str, self.said)))

    def test_an_alert_that_never_went_doesnt_undo_the_answer(self):
        with mock.patch.object(alerts, "adult", side_effect=AssertionError):
            self.on()
        self.assertTrue(sharing.house().on)


class SomethingsWrong(Step):
    def test_answers_that_cant_be_read_are_asked_afresh(self):
        self.on()
        sharing._house_path().write_text("{")
        self.assertEqual(sl.now_words(), "off: its answers can't be read")
        s = self.open()
        self.assertIn("can't be read", " ".join(map(str, s.question.about)))
        self.assertIsNone(s.question.keep)
        s.close()
        self.on()
        self.assertTrue(sharing.house().on and not sharing.house().problem)

    def test_the_list_of_phones_cant_be_read(self):
        self.on()
        devices.path().write_text("{")
        self.assertIn("nobody sees anybody just now", sl.now_words())
        self.go("yes")
        self.assertIn("start-over", " ".join(map(str, self.said)))
        self.go("no", "yes")                                                # off still works
        self.assertFalse(sharing.house().on)
        self.assertIn("once the list of phones can be read again", " ".join(map(str, self.said)))

    def test_time_machine_that_wont_leave_it_out(self):
        self.tmutil(1)
        s = self.open()
        for a in ("yes", "no", "no", "no", "no", "where we are"):
            s.answer(a)
        self.assertIsNone(s.question)
        self.assertFalse(sharing.house().on)
        self.assertIn("Nothing was changed", self.said[-1])
        self.assertEqual((self.told, sl.STEP in s.answers), ([], False))

    def test_a_disk_that_wont_take_it(self):
        with mock.patch.object(sharing, "answer", side_effect=OSError):
            s = self.open()
            for a in ("yes", "no", "no", "no", "no", "where we are"):
                s.answer(a)
        self.assertIn("couldn't be saved", self.said[-1])
        self.assertEqual(self.told, [])


class StoppingSomebody(Step):
    def test_one_grown_up(self):
        self.all_on()
        self.is_at("alex")
        s = self.open("stop")
        self.assertEqual((s.question.key, s.question.keep), ("map.stop", "nobody"))
        shown = " ".join(p.says for p in s.question.picks)
        self.assertIn("Alex Example: on.", shown)
        self.assertNotIn("Jo", shown)
        s.close()
        self.assertEqual(self.go("2", "", part="stop"), [("map.stop", "nobody"), ("map.stop sure", "no")])
        self.assertTrue(self.now().shares("alex"))                          # Return isn't a yes
        self.go("2", "yes", part="stop")
        self.assertFalse(sharing.Now().shares("alex") or sharing.kept("alex").exists())
        self.assertTrue(sharing.Now().shares("sam") and sharing.house().on)
        self.assertIn("stopped for Alex Example", self.told[-1][1])

    def test_everybody_children_too(self):
        self.all_on()
        self.go("everybody", "yes", part="stop")
        now = sharing.Now()
        self.assertEqual([p for p in now.home.people if now.shares(p)], [])
        self.assertTrue(sharing.house().on)
        self.assertFalse(sharing.house().children["robin"].on)              # theirs stays off until it's turned on here
        self.assertIn("taken off it: Drew Example and Robin Example", " ".join(t for _, t, _ in self.told))

    def test_whoever_was_stopped_is_told_of_when_the_rest_fails(self):
        self.all_on()
        real = sharing.end
        with mock.patch.object(sharing, "end", lambda who: real(who) if who != "kim" else (_ for _ in ()).throw(OSError())):
            self.go("everybody", "yes", part="stop")
        self.assertIn("stopped for Sam Example and Alex Example", self.told[-1][1])
        self.assertNotIn("Kim", self.told[-1][1])
        self.assertIn("didn't work for everybody", self.said[-1])
        self.told.clear()
        with mock.patch.object(sharing, "answer", side_effect=OSError):
            self.go("everybody", "yes", part="stop")
        self.assertIn("stopped for Kim Example", self.told[-1][1])

    def test_nobody_and_with_it_off(self):
        self.go(part="stop")
        self.assertIn("there's nobody to stop", self.said[-1])
        self.all_on()
        self.assertEqual(self.go("", part="stop"), [("map.stop", "nobody")])
        self.assertEqual(self.told, [])


class TheClosingPage(Step):
    def test_its_tried_only_once_a_phone_has_been_heard_from(self):
        def lines():
            with mock.patch.object(closing_check.signin_expiry, "read", return_value=("out", None, "")):
                tested, not_yet, _ = closing_check.summary()
            return [any("family map" in x.casefold() for x in them) for them in (tested, not_yet)]
        self.assertEqual(lines(), [False, False])
        self.all_on()
        self.assertEqual(lines(), [False, True])
        self.is_at("alex")
        self.assertEqual(lines(), [True, False])

    def test_somebody_stopping_as_it_looks(self):
        self.all_on()
        self.is_at("alex")
        with mock.patch.object(sharing, "names", return_value=["alex", "kim"]):
            sharing._forget("alex")
            self.assertFalse(sharing.heard_from())


if __name__ == "__main__":
    unittest.main()
