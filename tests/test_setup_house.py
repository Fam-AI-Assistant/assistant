# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setup's questions about who may do what in the house: every one of them the
owner's to answer either way, nothing open until they have, and nothing kept
that they stopped halfway. The house is made up."""
import copy
import json
import unittest
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests.test_home import light as row
from tests.test_house_tools import House
from tests.test_walls import OWNER, Case

from assistant import config, home_assistant as ha, home_basics as hb, house_rules as hr, household as hh, setup_engine as engine, setup_home, setup_house

KID = "robin-tablet"
STEP = engine.Step("house", lambda s, part: {
    "": setup_house.ask, "change": setup_house.change, "odd": setup_house.odd, "screen": setup_house.screen, "left": setup_home._left_and_who}[part](s))
NAMES = ("Sam", "Alex", "Robin", "Den lamp", "Front door", "Drive", "Garage opener", "House alarm")


class Setup(House, Case):
    def setUp(self):
        super().setUp()
        self.move_in()
        hh.set_house_lines([])
        hr.save(lambda _: {"lines": {}})
        hh.set_house_lines(["mac", OWNER])
        self.said, self.asked = [], []

    def open(self, part=""):
        s = engine.Session((STEP,), self.said.append, only="house", part=part)
        self.addCleanup(s.close)
        s.start()
        return s

    def go(self, answers, part="", stop=None):
        """Through all of it. `answers`: by key, or by how it begins; the rest get Return, or a yes where that isn't an
        answer. Returns the questions by key."""
        s, seen = self.open(part), {}
        for _ in range(400):
            q = s.question
            if q is None or q.key == stop:
                break
            seen.setdefault(q.key, []).append(q)
            self.kept_quiet(q)
            got = answers.get(q.key, answers.get(q.key.partition(".")[0] + ".*"))
            if isinstance(got, list):
                got = got.pop(0) if got else ""
            s.answer(got if got is not None else "" if q.keep is not None else
                     "62 to 78" if ".range." in q.key else "no" if q.key.endswith((".odd", ".locked")) else "yes")
        else:
            self.fail("it never ends")
        s.close()
        return seen

    def kept_quiet(self, q):
        """Who's in the household and what's in the house is for whoever is answering, never for the assistant."""
        for text in (q.ask, *q.about, *(p.says for p in q.picks), *(x for r in q.card for x in r)):
            if not isinstance(text, engine.Now):
                for name in NAMES:
                    self.assertNotIn(name, text, q.key)

    def mine(self, line=OWNER):
        return hr.read().lines[line]


class TheFirstTime(Setup):
    def test_all_of_whats_suggested_is_shown_and_return_isnt_a_yes(self):
        s = self.open()
        q = s.question
        self.assertEqual((q.key, q.keep), ("house.who", None))
        page = "\n".join(q.about)
        for want in ("We don't set any rule for you", "The Mac, for whoever is in the room. ", "Your phone. ", "Unlock a lock", "Open a gate",
                     "Set off the alarm or a siren: no", "The temperature stays between 50 °F and 90 °F", "Odd hours are 11:00 PM to 5:00 AM",
                     "Anyone in the room can unlock it", "sends you an alert"):
            self.assertIn(want, page)
        with self.assertRaises(engine.DoesntFit):
            s.answer("")
        self.assertFalse(hr.answered("mac") or hr.answered(OWNER))
        self.assertEqual(hb.unanswered(), ["mac", OWNER])
        s.answer("use the suggestions")
        for line, tier in (("mac", hh.MAC), (OWNER, hh.OWNER)):
            ours = hr.suggested(tier)
            self.assertEqual((self.mine(line)["answers"], self.mine(line)["often"], self.mine(line)["check"]),
                             ({r: a for r, a in ours["answers"].items() if r != "door"}, ours["often"], ours["check"]))
        self.assertEqual((hb.unanswered(), self.told), ([], []))

    def test_only_what_the_house_has_is_asked(self):
        self.home.states = {k: v for k, v in self.home.states.items() if k in ("light.den_lamp", "climate.hall")}
        self.home.rows = {k: v for k, v in self.home.rows.items() if k in self.home.states}
        ha.read_lists()
        page = "\n".join(self.open().question.about)
        self.assertIn("The thermostat's temperature", page)
        for never in ("lock", "gate", "garage", "camera", "alarm or"):
            self.assertNotIn(never, page.lower().replace("on a locked phone", "").replace("locked or open", "").replace("a door is unlocked", ""), never)

    def test_not_now_leaves_it_closed(self):
        self.go({"house.who": "not now"})
        self.assertEqual((hr.read().lines, hb.unanswered()), ({}, ["mac", OWNER]))
        self.assertIn("so closed", setup_house.now())
        self.assertIn("nothing in it can be worked", self.says("turn on the den lamp", hb.CONTROL, do="on", what=["den lamp"]))

    def test_each_one_can_be_any_of_the_four_with_its_risk_beside_it(self):
        for four in hr.ANSWERS.values():
            with self.subTest(four):
                hr.save(lambda _: {"lines": {}})
                kinds = hr.rows_here(setup_house._kinds())
                seen = self.go({"house.who": "go through them", **{f"house.{lid}.{r}": four for lid in ("mac", OWNER) for r in kinds}})
                for lid in ("mac", OWNER):
                    for r in kinds:
                        q = seen[f"house.{lid}.{r}"][0]
                        self.assertEqual((q.keep, len(q.picks)), (None, 4))
                        risk = hr.ROWS[r].risk if lid == "mac" else hr.ROWS[r].risk_phone
                        self.assertIn(f"The risk: {risk}" if risk else "We suggest", "\n".join(q.about))
                        self.assertIn("We suggest", "\n".join(q.about))
                        self.assertEqual(hr.ANSWERS[self.mine(lid)["answers"][r][hr.USUAL]], four)
                self.assertEqual(self.mine()["limits"], {hr.USUAL: [62, 78]})
                self.assertEqual("house.screen" in seen, "tell" in four)

    def test_stopping_halfway_keeps_nothing_of_that_line(self):
        self.go({"house.who": "go through them"}, stop=f"house.{OWNER}.unlock")
        self.assertEqual(set(hr.read().lines), {"mac"})
        self.assertEqual(hb.unanswered(), [OWNER])

    def test_an_open_microphone_is_said_beside_the_doors(self):
        for mode, there in (("push", False), ("open", True)):
            with mock.patch.dict(config.CFG, {"mic_mode": mode}):
                s = self.open()
                self.assertEqual("a voice through a window" in "\n".join(s.question.about), there)
                s.close()


class Moments(Setup):
    def test_as_suggested_choosing_and_the_same(self):
        seen = self.go({"house.who": "go through them", f"house.{OWNER}.odd": "no", f"house.{OWNER}.locked": "as you suggest", "house.mac.odd": "choose",
                        "house.mac.unlock.odd": "no, and tell me", "house.mac.temperature.odd": "yes", "house.mac.range.odd": "65 to 70"})
        about = " ".join(seen["house.mac.range.odd"][0].about)
        self.assertIn("Usually 62 to 78 \u00b0F.", about)                    # what it's narrower than
        self.assertEqual(self.mine()["answers"]["unlock"], {hr.USUAL: hr.YES, hr.LOCKED: hr.NO})
        self.assertEqual(self.mine()["answers"]["everyday"], {hr.USUAL: hr.YES})
        self.assertEqual(self.mine()["limits"], {hr.USUAL: [62, 78], hr.LOCKED: [62, 78]})
        self.assertEqual(self.mine("mac")["answers"]["unlock"], {hr.USUAL: hr.YES, hr.ODD: hr.NO_TELL})
        self.assertEqual(self.mine("mac")["answers"]["garage"], {hr.USUAL: hr.YES})
        self.assertEqual(self.mine("mac")["limits"], {hr.USUAL: [62, 78], hr.ODD: [65, 70]})

    def test_nothing_suggested_for_a_moment_is_looser_than_what_they_just_said(self):
        self.go({"house.who": "go through them", **{f"house.{OWNER}.{r}": "no, and tell me" for r in hr.ROWS}, f"house.{OWNER}.locked": "as you suggest"} | {
            f"house.{OWNER}.everyday": "yes", f"house.{OWNER}.locked": "no"})
        for by in self.mine()["answers"].values():
            self.assertFalse(hr.LOCKED in by and hr.looser(by[hr.LOCKED], by[hr.USUAL]), by)

    def test_closing_something_asks_about_the_moment_that_would_stay_open(self):
        self.as_suggested("mac", OWNER)
        self.give("mac", "unlock", usual=hr.YES, odd=hr.YES_TELL)
        seen = self.go({"house.line": ["the Mac", "done"], "house.which": ["Unlock a lock", "done"], "house.mac.unlock": "no"}, "change")
        self.assertEqual(seen["house.mac.unlock.odd.tighten"][0].keep, "yes")
        self.assertEqual(self.mine("mac")["answers"]["unlock"], {hr.USUAL: hr.NO})
        self.give("mac", "unlock", usual=hr.YES, odd=hr.YES_TELL)
        self.go({"house.line": ["the Mac", "done"], "house.which": ["Unlock a lock", "done"], "house.mac.unlock": "no",
                 "house.mac.unlock.odd.tighten": "no"}, "change")
        self.assertEqual(self.mine("mac")["answers"]["unlock"], {hr.USUAL: hr.NO, hr.ODD: hr.YES_TELL})      # theirs to keep


class HowWarm(Setup):
    def test_the_two_temperatures(self):
        for typed, kept in (("60 to 80", [60, 80]), ("60-80", [60, 80]), ("between 60 and 80 degrees", [60, 80]), ("60\u00b0F to 80\u00b0F", [60, 80])):
            self.assertEqual(setup_house._two(typed), kept, typed)
        for typed in ("80 to 60", "60", "warm", "0 to 200", "", "60 to 80 to 90"):
            self.assertIsNone(setup_house._two(typed), typed)

    def test_the_coldest_and_the_hottest_in_celsius(self):
        self.home.unit = "°C"
        ha.read_lists()
        self.go({"house.who": "go through them", f"house.{OWNER}.range.usual": "1.7 to 37.8", "house.mac.range.usual": "18.3 to 24"})
        self.assertEqual(self.mine()["limits"][hr.USUAL], [35.1, 100])
        self.assertEqual(self.mine("mac")["limits"][hr.USUAL][0], 64.9)
        self.go({"house.line": ["your phone", "done"], "house.which": ["The thermostat's temperature", "done"]}, "change")
        self.assertEqual(self.mine()["limits"][hr.USUAL], [35.1, 100])

    def test_in_celsius_its_asked_kept_and_said_in_theirs(self):
        self.home.unit = "°C"
        ha.read_lists()
        seen = self.go({"house.who": "go through them", f"house.{OWNER}.range.usual": "18 to 24", "house.mac.range.usual": "17 to 25"})
        self.assertIn("We suggest 10 to 32 °C", "\n".join(seen[f"house.{OWNER}.range.usual"][0].about))
        self.assertEqual(self.mine()["limits"][hr.USUAL], [64.4, 75.2])
        self.assertIn("between 18 and 24", self.says("set it to 30", hb.THERMOSTAT, temperature=30))
        self.go({"house.line": ["your phone", "done"], "house.which": ["The thermostat's temperature", "done"]}, "change")
        self.assertEqual(self.mine()["limits"][hr.USUAL], [64.4, 75.2])      # Return all the way through changes nothing


class TheRest(Setup):
    def setUp(self):
        super().setUp()
        self.as_suggested("mac", OWNER)
        self.told.clear()

    def test_the_odd_hours(self):
        self.go({"house.odd": "10:30 pm to 6 am"}, "odd")
        self.assertEqual((hr.read().odd, setup_house.hours()), (("22:30", "06:00"), "10:30 PM to 6:00 AM"))
        self.assertIn("The odd hours", self.told[0])
        s = self.open("odd")
        for bad in ("late", "11 pm", "5 am to 5 am", "25:00 to 5:00"):
            with self.assertRaises(engine.DoesntFit, msg=bad):
                s.answer(bad)

    def test_what_the_macs_screen_says(self):
        for word, kept in (("nothing", hr.NOTHING), ("all of it", hr.ALL), ("less", hr.LESS)):
            self.go({"house.screen": word}, "screen")
            self.assertEqual(hr.read().screen, kept)
        self.assertEqual(setup_house.screen_now(), "only that something happened")

    def test_return_through_a_change_changes_nothing(self):
        was = copy.deepcopy(hr.read())
        self.go({"house.line": ["the Mac", "your phone", "done"], "house.which": ["all of them", "done", "all of them", "done"]}, "change")
        self.assertEqual(hr.read(), was)
        self.assertEqual(self.told, [])

    def test_opening_something_up_is_told_and_closing_it_isnt(self):
        change = {"house.line": ["the Mac", "done"], "house.which": ["Disarm the alarm, or quiet a siren", "done"]}
        self.go({**copy.deepcopy(change), "house.mac.disarm": "yes"}, "change")
        self.assertEqual(len(self.told), 1)
        self.assertIn("Disarm the alarm", self.told[0])
        self.go({**copy.deepcopy(change), "house.mac.disarm": "no, and tell me"}, "change")
        self.assertEqual(len(self.told), 1)
        self.go({"house.line": ["the Mac", "done"], "house.which": ["The same thing over and over", "done"], "house.mac.often": "no"}, "change")
        self.assertEqual((len(self.told), self.mine("mac")["often"]), (2, False))
        self.go({"house.line": ["your phone", "done"], "house.which": ["Always checking before unlocking or opening", "done"], f"house.{OWNER}.check": "yes"}, "change")
        self.assertEqual((len(self.told), self.mine()["check"]), (2, True))
        self.go({"house.line": ["your phone", "done"], "house.which": ["use the suggestions", "done"]}, "change")
        self.assertFalse(self.mine()["check"])

    def test_a_switch_put_back_brings_its_own_question(self):
        self.assertIn("switch.opener", {eid for eid, *_ in setup_house._left_now()})
        self.home.states = {k: v for k, v in self.home.states.items() if k != "cover.garage"}
        self.home.rows = {k: v for k, v in self.home.rows.items() if k != "cover.garage"}
        ha.read_lists()

        def made(house):
            for d in house["lines"].values():
                d["answers"].pop("garage")
            return house
        hr.save(made)
        self.assertEqual(hb.unanswered(), [])
        self.told.clear()
        seen = self.go({"house.left": ["garage opener", "none of them"], "house.left.as": "garage", "house.who": "use the suggestions"}, "left")
        self.assertEqual(seen["house.left.as"][0].keep, "out")
        self.assertIn("many garage relays only toggle", "\n".join(seen["house.left.as"][0].about))
        self.assertEqual((hr.back(), hb.unanswered()), ({"switch.opener": "garage"}, []))
        self.assertIn("Open a garage door", "\n".join(seen["house.who"][0].about))
        self.assertIn("put back in", self.told[0])
        self.go({"house.left": ["garage opener", "none of them"], "house.left.as": "leave it out"}, "left")
        self.assertEqual(hr.back(), {})

    def test_something_new_is_asked_about_and_the_rest_isnt(self):
        hh.set_house_lines(["mac", OWNER, KID])
        self.assertEqual(hb.unanswered(), [KID])
        q = self.go({"house.who": "use the suggestions"})["house.who"][0]
        self.assertIn("Robin Example's phone", "\n".join(q.about))
        self.assertNotIn("The Mac, for", "\n".join(q.about))
        self.home.states["cover.window"], self.home.rows["cover.window"] = ("closed", {"device_class": "window"}), row("Skylight")
        ha.read_lists()

        def made(house):                                                   # it had no door like that when they answered
            for d in house["lines"].values():
                d["answers"].pop("door", None)
            return house
        hr.save(made)
        self.assertEqual(set(hb.unanswered()), {"mac", OWNER, KID})
        about = "\n".join(self.go({"house.who": "use the suggestions"})["house.who"][0].about)
        self.assertIn("motorized window", about)
        self.assertNotIn("Unlock a lock", about)
        self.assertEqual(hb.unanswered(), [])

    def test_the_macs_answers_are_shown_again_when_the_household_changes(self):
        d = hh.raw()
        d["people"]["kim"] = {"name": "Kim Example", "tier": "guest"}
        hh.save(d)
        self.assertEqual(hb.unanswered(), ["mac"])
        self.assertIn("Done", self.says("turn on the den lamp", hb.CONTROL, "mac", do="on", what=["den lamp"]))      # they count meanwhile
        self.go({"house.mac.again": "not now"})
        self.assertEqual(hb.unanswered(), ["mac"])
        seen = self.go({"house.mac.again": "keep them"})
        self.assertIsNone(seen["house.mac.again"][0].keep)
        self.assertEqual(hb.unanswered(), [])

    def test_damaged_answers_are_all_asked_again(self):
        d = hh.raw()
        d["house"]["lines"]["mac"]["answers"]["unlock"] = {"usual": "sure"}
        hh.path().write_text(json.dumps(d))
        self.assertTrue(hr.read().damaged)
        self.assertIn("damaged", setup_house.now())
        self.assertIn("can't be read", self.says("turn on the den lamp", hb.CONTROL, do="on", what=["den lamp"]))
        self.go({"house.who": "use the suggestions"})
        self.assertIn("were damaged", " ".join(self.said))
        self.assertEqual((hr.read().damaged, hb.unanswered()), (False, []))

    def test_a_phone_that_goes_to_somebody_else_has_no_answers(self):
        hh.set_house_lines(["mac", OWNER, KID])
        self.as_suggested(KID)
        d = hh.raw()
        d["lines"][KID]["person"] = "jo"
        hh.save(d)
        self.assertEqual(hb.unanswered(), [KID])
        self.assertIn("so nothing in it can be worked", self.says("turn on the den lamp", hb.CONTROL, KID, do="on", what=["den lamp"]))


if __name__ == "__main__":
    unittest.main()
