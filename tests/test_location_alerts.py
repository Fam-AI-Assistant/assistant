# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Being told that somebody got somewhere or left: who may ask, whose yes it
takes, what comes by itself about a child's phone, what's held back when a child
is afraid of one of theirs, and that no name or place ever leaves the location
folder but over the map's own route. Everybody's made up, and in the middle of an ocean."""
import contextlib
import fcntl
import json
import os
import threading
import unittest
from pathlib import Path
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests.test_location import DAY, FAR, HERE, HOUR, MINUTE, MapCase
from tests.test_phone_location import MapDoor

from assistant import (
    alert_outbox, alerts, apns, devices, family_tools, household as hh, json_state, line_walls_check, location, location_alerts as la,
    location_sharing as sharing, messages, private_logs, reminders, setup_location, system_check, upkeep)

RAFT, REEF = "The old raft", "Home"
DRY = (-48.2, -123.0)                         # somewhere else again


class AlertCase(MapCase):
    """Everybody's on the map, with two saved places. What goes out is caught on its way."""

    def setUp(self):
        super().setUp()
        self.pushed, self.mailed, self.takes, self.shut = [], [], True, set()
        for where, name, does in (
                (apns, "message", lambda line, mid, *said, **k: self.pushed.append((line, *said)) or self.takes),
                (apns, "shut", lambda line: line in self.shut),
                (alerts, "post", lambda subject, body, to="", **k: self.mailed.append((to, subject, body)) or (True, False)),
                (line_walls_check, "closed", lambda line, *items: line in self.shut)):
            p = mock.patch.object(where, name, side_effect=does)
            p.start()
            self.addCleanup(p.stop)
        self.all_on()
        for name, spot in ((RAFT, HERE), (REEF, FAR)):
            location.add_place(self.phone("sam"), name, *spot, 150, self.at)
        self.place = {p["name"]: p["id"] for p in location.places()}
        self.look()                           # it's told of each child's beginning, which isn't what most of these are about
        self.pushed.clear()

    def look(self, after=0):
        self.at += after
        return la.look(self.at)

    def add(self, who, about, place=RAFT, when="came"):
        self.at += 1
        la.add(self.phone(who), about, self.place.get(place, place), when, self.at)
        return next(r["id"] for r in la._rules() if (r["by"], r["about"], r["place"], r["when"]) == (who, about, self.place[place], when))

    def agrees(self, who, rule, phone=None, sign=None, **said):
        self.at += 1
        phone, now = phone or self.phones[who], self.now()
        text = json.dumps({"alert": la.mark(now, next(r for r in la._rules() if r["id"] == rule)), "me": now.me(self.phone(phone)), "at": int(self.at),
                           **said})
        la.agree(self.phone(phone), rule, text, self.sign(sign or phone, la.ALERT_SIGNS + text), self.at)

    def goes(self, who, *spots, **more):
        for spot in spots:
            self.at += 5 * MINUTE
            self.is_at(who, spot, **more)

    def news(self, who, kinds=None):
        """What they'd read on the map, oldest first."""
        return [r["text"] for r in reversed(la.listing(self.phone(who), self.at)["news"])]

    def states(self, who):
        return {r["id"]: r["state"] for r in la.listing(self.phone(who), self.at)["mine"]}


class AboutAChild(AlertCase):
    def test_one_of_theirs_is_told_and_only_what_they_asked(self):
        self.add("alex", "robin")
        self.goes("robin", DRY, HERE)
        self.assertEqual(self.look(), 1)
        self.assertEqual([p[0] for p in self.pushed], ["alex-phone"])
        [said] = [t for t in self.news("alex") if "raft" in t]
        self.assertRegex(said, r"^Robin Example got to The old raft at \d+:\d\d")
        self.goes("robin", DRY)               # leaving wasn't asked for
        self.assertEqual(self.look(), 0)
        self.assertFalse([t for t in self.news("sam") if "raft" in t])

    def test_leaving(self):
        self.goes("robin", HERE)
        self.add("sam", "robin", when="left")
        self.goes("robin", DRY)
        self.look()
        self.assertRegex(self.news("sam")[-1], "^Robin Example left The old raft at ")

    def test_who_may_ask(self):
        for who, about, why in (("kim", "robin", "not yours"), ("alex", "drew", "not yours"), ("robin", "sam", "not offered"),
                                ("sam", "sam", "made no sense"), ("sam", "nobody", "made no sense"), ("jo", "sam", "not offered")):
            with self.assertRaisesRegex(sharing.No, why, msg=(who, about)):
                self.add(who, about)
        with self.assertRaisesRegex(sharing.No, "made no sense"):
            la.add(self.phone("sam"), "robin", "nowhere", "came", self.at)
        with self.assertRaisesRegex(sharing.No, "made no sense"):
            la.add(self.phone("sam"), "robin", self.place[RAFT], "near", self.at)

    def test_somebody_the_owner_let_see_them_isnt_one_of_their_grown_ups(self):
        self.turn_on(children={"robin": {"also": ["kim"]}})
        self.says("robin")
        self.assertIn("robin", self.seen()["kim"])
        with self.assertRaisesRegex(sharing.No, "not yours"):
            self.add("kim", "robin")

    def test_the_child_can_see_the_list_and_is_never_told_anything(self):
        rule = self.add("alex", "robin")
        got = la.listing(self.phone("robin"), self.at)
        self.assertEqual(got["of_me"], [{"id": rule, "place": RAFT, "when": "came", "state": "on", "name": "Alex Example"}])
        self.assertEqual((got["mine"], got["can"], got["news"]), ([], [], []))
        self.assertFalse(la.end(self.phone("robin"), rule, self.at))
        self.goes("robin", DRY, HERE)
        self.look()
        self.assertEqual(messages.all_of("robin-phone"), [])

    def test_a_child_who_may_not_look_still_sees_the_list(self):
        self.assertFalse(self.now().looks(self.phone("drew")))
        rule = self.add("sam", "drew")
        got = la.listing(self.phone("drew"), self.at)
        self.assertEqual(([r["id"] for r in got["of_me"]], got["mine"], got["can"], got["news"]), ([rule], [], [], []))
        with self.assertRaisesRegex(sharing.No, "not offered"):                 # but not on a phone that isn't the one
            la.listing(self.phone(self.another("drew")), self.at)

    def test_one_that_couldnt_be_written_down_comes_with_the_next_try(self):
        self.add("alex", "robin")
        self.goes("robin", DRY)
        for name in ("location_alerts._note", "live_drive.taken"):
            when = self.at = self.at + 20 * MINUTE
            self.turn_on(size="drives")
            with mock.patch(f"assistant.{name}", side_effect=OSError), contextlib.suppress(OSError):
                self.is_at("robin", HERE, at=when)
            self.is_at("robin", HERE, at=when)
            self.assertEqual(self.look(), 1, name)
            self.goes("robin", DRY)

    def test_only_a_real_move_counts(self):
        self.add("alex", "robin")
        self.add("alex", "robin", when="left")
        self.goes("robin", HERE, HERE)        # the first that was ever heard is no arrival
        self.goes("robin", DRY, acc=5000)     # so vague it says nothing
        self.goes("robin", DRY, precise=False)
        self.goes("robin", HERE)
        self.assertEqual(self.look(), 0)
        location.drop_place(self.phone("sam"), self.place[RAFT], self.at)      # the place went, not the child
        self.goes("robin", HERE)
        location.add_place(self.phone("sam"), "A new one", *HERE, 150, self.at)
        self.place["A new one"] = next(p["id"] for p in location.places() if p["name"] == "A new one")
        self.add("alex", "robin", "A new one")
        self.goes("robin", HERE)
        self.assertEqual(self.look(), 0)

    def test_in_and_out_at_the_edge_is_told_once(self):
        self.add("alex", "robin")
        self.goes("robin", DRY, HERE)
        for spot in (DRY, HERE, DRY, HERE):
            self.at += MINUTE
            self.is_at("robin", spot)
        self.look()
        self.assertEqual(len([t for t in self.news("alex") if "got to" in t]), 1)

    def test_old_news_isnt_told(self):
        self.add("alex", "robin")
        self.goes("robin", DRY)
        when, self.at = self.at + 60, self.at + 3 * HOUR
        self.is_at("robin", HERE, at=when)
        self.assertEqual(self.look(), 0)

    def test_taken_off_and_no_more_than_so_many(self):
        rule = self.add("alex", "robin")
        self.assertEqual(self.add("alex", "robin"), rule)
        self.assertTrue(la.end(self.phone("alex"), rule, self.at))
        self.goes("robin", DRY, HERE)
        self.assertEqual((self.look(), la._rules()), (0, []))
        with mock.patch.object(la, "EACH_MOST", 1):
            self.add("alex", "robin")
            with self.assertRaisesRegex(sharing.No, "full"):
                self.add("alex", "robin", when="left")


class AboutAGrownUp(AlertCase):
    def test_nothing_until_they_say_yes_to_that_one(self):
        rule, other = self.add("alex", "sam"), self.add("alex", "sam", when="left")
        self.assertEqual(self.states("alex"), {rule: "waiting", other: "waiting"})
        self.goes("sam", DRY, HERE)
        self.assertEqual(self.look(), 1)      # Sam's asked, in the same words as anything else
        self.assertEqual(self.pushed, [("sam-phone", la.FIXED, la.FIXED_MORE)])
        self.assertIn("Alex Example asks to be told when you get to The old raft. It's off unless you say yes to it here.", self.news("sam"))
        self.assertFalse([t for t in self.news("alex") if "Sam" in t])
        self.agrees("sam", rule)
        self.assertEqual(self.states("alex"), {rule: "on", other: "waiting"})
        self.goes("sam", DRY, HERE)
        self.look()
        self.assertEqual(len([t for t in self.news("alex") if "Sam" in t]), 1)

    def test_ended_by_them_it_only_shows_as_off(self):
        rule = self.add("alex", "sam")
        self.look()
        self.agrees("sam", rule)
        self.pushed.clear()
        self.assertTrue(la.end(self.phone("sam"), rule, self.at))
        self.goes("sam", DRY, HERE)
        self.assertEqual((self.look(), self.pushed, self.states("alex")), (0, [], {rule: "off"}))
        self.assertTrue(la.end(self.phone("alex"), rule, self.at))              # asking again doesn't turn it on, or ask them again
        self.assertEqual(self.states("alex"), {})
        self.add("alex", "sam")
        self.assertEqual((self.look(8 * DAY), self.states("alex")), (0, {rule: "off"}))
        self.agrees("sam", rule)              # it's theirs to change their mind about
        self.assertEqual(self.states("alex"), {rule: "on"})

    def test_taken_off_by_whoever_asked_a_yes_doesnt_come_back(self):
        rule = self.add("alex", "sam")
        self.look()
        self.agrees("sam", rule)
        la.end(self.phone("alex"), rule, self.at)
        self.assertEqual(la.listing(self.phone("sam"), self.at)["of_me"], [])
        self.add("alex", "sam")
        self.assertEqual((self.states("alex"), self.look()), ({rule: "waiting"}, 0))      # and they aren't nagged

    def test_nobody_says_it_for_them(self):
        rule, other = self.add("alex", "sam"), self.add("alex", "sam", when="left")
        spare = self.another("sam")
        now = self.now()
        marks = {r["id"]: la.mark(now, r) for r in la._rules()}
        for why, how in (("not signed", {"sign": self.phones["alex"]}), ("not signed", {"alert": marks[other]}), ("not signed", {"me": "0" * 16}),
                         ("not signed", {"phone": spare}), ("not signed", {"at": "now"}), ("not signed", {"more": 1}), ("too old", {"at": int(self.at) - 900})):
            with self.assertRaisesRegex(sharing.No, "not offered|" + why, msg=how):
                self.agrees("sam", rule, **how)
        with self.assertRaisesRegex(sharing.No, "not offered"):
            self.agrees("alex", rule)
        text, signature = self.signed("sam", ["alex"])                          # nor does a yes to the map itself
        for given in ({"said": text, "signature": signature}, {"said": "{}", "signature": "x"}, "yes", True):       # typed into the file
            rows = la._rules()
            rows[0]["yes"] = given
            json_state.save_list(la.rules_path(), rows)
            self.assertEqual(self.states("alex")[rule], "waiting", given)
        self.assertEqual(la.standing(self.now()), [])

    def test_a_yes_signed_before_they_ended_it(self):
        rule = self.add("alex", "sam")
        at = int(self.at)
        self.at += 60
        la.end(self.phone("sam"), rule, self.at)
        with self.assertRaisesRegex(sharing.No, "too old"):
            self.agrees("sam", rule, at=at)

    def test_it_ends_with_their_sharing(self):
        rule = self.add("alex", "sam")
        self.agrees("sam", rule)
        sharing.stop(self.phone("sam"), "alex", at=self.at)
        self.assertEqual(self.states("alex"), {rule: "off"})
        self.says("sam", "alex", "kim", "robin")
        self.assertIn("sam", self.seen()["alex"])
        self.assertEqual(self.states("alex"), {rule: "waiting"})                # the old yes was to before
        sharing.stop(self.phone("sam"), "alex", at=self.at)
        location.tidy(self.at)
        self.assertEqual((self.states("alex"), [r.get("yes") for r in la._rules()]), ({}, [None]))
        self.at += 8 * DAY
        location.tidy(self.at)
        self.assertEqual(la._rules(), [])

    def test_nor_is_a_no_got_round(self):
        rule = self.add("alex", "sam")
        self.look()
        la.end(self.phone("sam"), rule, self.at)
        self.pushed.clear()
        self.says("alex", "kim", "robin")     # Alex unticks Sam, waits for it to be tidied, and ticks them again
        self.assertNotIn("sam", self.seen()["alex"])
        self.at += 60
        location.tidy(self.at)
        self.says("alex", "sam", "kim", "robin")
        self.assertIn("sam", self.seen()["alex"])
        self.add("alex", "sam")
        self.assertEqual((self.states("alex"), self.look(), self.pushed), ({rule: "off"}, 0, []))

    def test_nor_with_one_new_place_after_another(self):
        for n in range(la.ASKS_MOST + 3):
            location.add_place(self.phone("alex"), f"Raft {n}", *DRY, 150, self.at)
            self.place[f"Raft {n}"] = place = next(p["id"] for p in location.places() if p["name"] == f"Raft {n}")
            self.add("alex", "sam", f"Raft {n}")
            location.drop_place(self.phone("alex"), place, self.at)
            location.tidy(self.at)
        self.assertEqual(len([r for r in la._rows(la._notices_path()) if r["kind"] == "ask"]), la.ASKS_MOST)

    def test_nothing_from_before_the_yes(self):
        rule = self.add("alex", "sam")
        self.goes("sam", DRY)
        there = self.at + 60
        self.at += 10 * MINUTE
        self.agrees("sam", rule)
        self.is_at("sam", HERE, at=there)     # it was out of signal, and this only gets here now
        self.look()
        self.assertFalse([t for t in self.news("alex") if "Sam" in t])

    def test_what_was_written_down_goes_when_they_end_it(self):
        rule, other = self.add("alex", "sam"), self.add("alex", "sam", when="left")
        self.look()
        self.agrees("sam", rule)
        self.agrees("sam", other)
        self.goes("sam", DRY, HERE, DRY)
        self.pushed.clear()
        la.end(self.phone("sam"), rule, self.at)
        [left] = [t for t in self.news("alex") if "Sam" in t]
        self.assertIn("left", left)
        la.end(self.phone("sam"), other, self.at)
        self.assertEqual((self.look(), self.pushed), (0, []))
        self.assertFalse([t for t in self.news("alex") if "Sam" in t])


class ByItself(AlertCase):
    """What comes about a child's phone that nobody asked for."""

    def low(self, *levels, spot=DRY, who="robin", **more):
        for level in levels:
            self.goes(who, spot, battery=level, **more)
        self.look()
        return [t for t in self.news("alex") if "percent" in t]

    def test_the_battery_once_until_its_charged(self):
        self.assertEqual(self.low(40, 21), [])
        self.assertEqual(self.low(20, 18, 11), ["Robin Example's phone is at 20 percent, and it isn't charging."])
        self.assertEqual({p[0] for p in self.pushed}, {"sam-phone", "alex-phone"})
        self.assertEqual(len(self.low(24, 19)), 1)
        self.assertEqual(len(self.low(60, 15)), 2)

    def test_not_at_home_or_charging_or_a_grown_ups(self):
        self.assertEqual(self.low(12, spot=FAR), [])
        self.assertEqual(self.low(12, charging=True), [])
        self.assertEqual(self.low(12, who="sam"), [])
        self.assertEqual(len(self.low(12)), 1)

    def test_a_phone_that_goes_silent(self):
        self.goes("robin", DRY, battery=4, charging=False)
        self.look()
        self.pushed.clear()
        for _ in range(23 * 6):
            self.assertEqual(self.look(10 * MINUTE), 0)
        for _ in range(7):
            self.look(10 * MINUTE)
        [said] = [t for t in self.news("alex") if "hasn't been heard" in t]
        self.assertRegex(said, r"^Robin Example's phone hasn't been heard from since .+\. Its battery was at 4 percent then\.$")
        self.assertLessEqual({"sam-phone", "alex-phone"}, {p[0] for p in self.pushed})
        self.assertNotRegex(" ".join(self.news("kim")), "Robin")                # Kim hears it of Drew's, which said nothing either
        self.assertNotRegex(said, "stopp|off|location")
        self.pushed.clear()
        for _ in range(5 * 24):
            self.look(10 * MINUTE)
        self.assertEqual(self.pushed, [])     # once

    def test_the_wall_check_isnt_waited_for_with_the_map_locked(self):
        def check(line, *items):
            with open(sharing.folder() / "location.lock") as f:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)                    # what it takes itself
            return False
        with mock.patch.object(line_walls_check, "closed", side_effect=check) as asked:
            self.look()
        self.assertTrue(asked.called)

    def test_still_here_is_enough(self):
        self.goes("robin", DRY)
        for _ in range(4):
            self.at += 20 * HOUR
            location.report(self.phone("robin"), [{"at": self.at, "battery": 80}], self.at)
            location.report(self.phone("drew"), [{"at": self.at, "battery": 80}], self.at)
            self.look()
        self.assertFalse([t for t in self.news("sam") if "heard" in t])

    def test_a_mac_that_was_asleep_doesnt_blame_the_phone(self):
        self.goes("robin", DRY)
        self.look()
        self.assertEqual(self.look(2 * DAY), 0)
        self.look(10 * MINUTE)
        self.assertFalse([t for t in self.news("alex") if "heard" in t])
        for _ in range(13):
            self.look(10 * MINUTE)
        self.assertEqual(len([t for t in self.news("alex") if "heard" in t]), 1)

    def test_the_free_apps_seven_days(self):
        self.goes("robin", DRY)
        devices.note(self.phones["robin"].id, ends=self.at + HOUR)
        for _ in range(25 * 6):
            self.look(10 * MINUTE)
        self.assertIn("The app on it has run out, as one made with a free Apple account does after seven days.", self.news("alex")[-1])

    def test_location_switched_off_for_the_app_is_said_once(self):
        self.goes("robin", DRY)
        for _ in range(3):
            la.lost(self.phone("robin"), self.at)
        self.look()
        said = "Location was switched off for the app on Robin Example's phone, so it can't say where it is."
        self.assertEqual(self.news("alex").count(said), 1)
        for _ in range(26 * 6):
            self.look(10 * MINUTE)
        self.assertFalse([t for t in self.news("alex") if "heard" in t])        # they know why
        self.goes("robin", DRY)
        self.look()
        la.lost(self.phone("robin"), self.at + 1)
        self.look(5)
        self.assertEqual(self.news("alex").count(said), 2)

    def test_a_grown_ups_is_nobodys_business(self):
        self.goes("sam", DRY)
        la.lost(self.phone("sam"), self.at)
        self.assertEqual(self.look(), 0)
        self.assertIsNone(self.dot("alex", "sam"))
        self.goes("sam", DRY)
        self.assertIsNotNone(self.dot("alex", "sam"))

    STOPPED = "Robin Example's phone doesn't share where it is any more."

    def test_stopped_and_never_why(self):
        sharing.is_an_adult(self.phone("robin"), self.at)
        self.assertEqual(self.look(1), 2)
        for who in ("sam", "alex"):
            self.assertEqual(self.news(who)[-1], self.STOPPED)
        self.assertNotIn(self.STOPPED, self.news("kim"))
        self.assertEqual(self.look(1), 0)

    def test_whoever_stopped_it_isnt_told_they_did(self):
        sharing.stop_child(self.phone("alex"), "robin", self.at)
        self.look(1)
        self.assertEqual([p[0] for p in self.pushed], ["sam-phone"])
        self.pushed.clear()
        self.turn_on()                        # the owner puts it back, and both hear it began
        self.says("robin")
        self.look(1)
        self.assertEqual({p[0] for p in self.pushed}, {"sam-phone", "alex-phone"})
        self.pushed.clear()
        self.turn_on(children={"robin": {"on": False}})
        self.look(1)
        self.assertEqual([p[0] for p in self.pushed], ["alex-phone"])


class Afraid(AlertCase):
    """A child has said one of their grown-ups is who they're afraid of."""

    def says_so(self, *who):
        with mock.patch.object(alerts, "owner", return_value={"push": True}), mock.patch.object(alerts, "adult", return_value={"push": True}):
            return family_tools.need_grown_up_now("robin-phone", lambda: ("I'm scared", ""), {"afraid_of": list(who)}, self.at)

    def everything_happens(self):
        self.add("sam", "robin")
        self.add("alex", "robin")
        self.goes("robin", DRY, HERE)
        self.goes("robin", DRY, battery=10)
        self.look()
        la.lost(self.phone("robin"), self.at)
        self.look(1)
        sharing.is_an_adult(self.phone("robin"), self.at)
        self.look(1)

    def test_the_child_hears_that_they_can_still_be_seen(self):
        self.assertIn("Sam can still see where this phone is.", self.says_so("Sam"))
        self.assertNotIn("Alex can still see", self.says_so("Sam"))
        self.assertIsNotNone(self.dot("sam", "robin") or self.goes("robin", DRY) or self.dot("sam", "robin"))      # it isn't hidden
        sharing.answer(on=False)
        self.assertNotIn("can still see", self.says_so("Sam"))

    def test_or_by_somebody_who_isnt_one_of_theirs(self):
        self.turn_on(children={"robin": {"also": ["kim", "drew"]}})
        self.says("robin")
        self.assertIn("robin", self.seen()["kim"])
        self.assertIn("Kim can still see where this phone is.", self.says_so("Kim"))
        self.assertIn("Kim can still see where this phone is.", self.says_so(family_tools.SOMEBODY_ELSE))
        self.assertNotIn("can still see", self.says_so("Jo"))
        self.assertNotIn("can still see", self.says_so())

    def test_a_child_who_asks_who_can_see_them(self):
        self.assertIn("Sam and Alex can see where their phone is on the family map", family_tools.about("robin-phone"))
        self.assertNotIn("Kim can see", family_tools.about("robin-phone"))
        sharing.answer(on=False)
        self.assertNotIn("where their phone is", family_tools.about("robin-phone"))

    def test_a_map_that_hangs_never_holds_up_the_call(self):
        go = threading.Event()
        self.addCleanup(go.set)
        with mock.patch.object(la, "hold_back", side_effect=lambda *a: go.wait(20)), mock.patch.object(family_tools, "HOLD_WAIT_S", 0.1):
            self.assertIn("Told Alex", self.says_so("Sam"))

    def test_the_record_is_left_out_of_time_machine_too(self):
        asked = Path(f"{self.tool}.asked")
        sharing.answer(on=False)
        for ends in (0, 1):                   # and it's kept even when that can't be done
            asked.unlink(missing_ok=True)
            self.tmutil(ends)
            self.says_so("Sam")
            self.assertIn(str(sharing.folder()), asked.read_text())
            self.assertTrue(la.held_from("robin", "sam", self.at))

    def test_nothing_more_about_them_goes_to_that_one(self):
        self.says_so("Sam")
        before, others = self.news("sam"), self.news("alex")
        self.everything_happens()
        self.assertEqual(self.news("sam"), before)
        self.assertEqual([p[0] for p in self.pushed], ["alex-phone"] * 3)
        self.assertEqual(len(self.news("alex")), len(others) + 2)               # where it had been went when it stopped
        self.assertEqual(self.states("sam"), {r: "off" for r in self.states("sam")})    # as anybody's would be, now that it stopped

    def test_and_nothing_goes_by_the_owners_own_email(self):
        self.takes = False
        self.says_so("Sam")
        self.everything_happens()
        self.assertEqual(self.mailed, [])

    def test_when_its_the_other_one(self):
        self.takes = False
        self.says_so("Alex")
        self.everything_happens()
        self.assertEqual({to for to, *_ in self.mailed}, {""})
        self.assertFalse([t for t in self.news("alex") if "percent" in t])

    def test_for_thirty_days(self):
        self.says_so("Sam")
        self.add("sam", "robin")
        for days, told in ((29, 0), (2, 1)):
            self.at += days * DAY
            self.at = int(self.at)
            location.tidy(self.at)
            for who in ("sam", "alex", "robin"):
                self.says(who, *(n["id"] for n in self.now().card(self.phone(who))["names"]))
            self.add("sam", "robin")
            self.goes("robin", DRY, HERE)
            self.look()
            self.assertEqual(len([t for t in self.news("sam") if "got to" in t]), told, days)
        self.assertFalse(la._held_path().exists())

    def test_not_clear_who_is_all_of_them_for_a_day(self):
        got = self.says_so(family_tools.CANT_TELL)
        self.assertIn("Sam and Alex can still see where this phone is.", got)
        self.assertTrue(all(la.held_from("robin", w, self.at + HOUR) for w in ("sam", "alex")))
        self.assertFalse(la.held_from("drew", "sam", self.at))
        self.assertFalse(la.held_from("robin", "sam", self.at + DAY + 1))
        self.says_so("Alex")
        self.assertEqual([la.held_from("robin", w, self.at) for w in ("sam", "alex")], [False, True])

    def test_a_record_that_cant_be_read_holds_it_all_back(self):
        self.says_so("Sam")
        la._held_path().write_text("{oops")
        self.assertTrue(la.held_from("robin", "alex", self.at) and la.held_from("drew", "sam", self.at))
        self.says_so("Alex")                  # and saying more doesn't lose what it may have said
        self.assertTrue(la.held_from("robin", "sam", self.at) and la.held_from("drew", "sam", self.at))

    def test_its_kept_with_the_map_off_and_told_nowhere(self):
        sharing.answer(on=False)
        self.says_so("Sam")
        location.tidy(self.at)
        self.assertTrue(la.held_from("robin", "sam", self.at))
        self.turn_on()
        said = [setup_location.now_words(), *(json.dumps(la.listing(self.phone(w), self.at)) if self.now().looks(self.phone(w)) else ""
                                              for w in ("sam", "alex", "robin"))]
        self.assertNotRegex(" ".join(said), r"(?i)held|afraid|danger")


class NothingGetsOut(AlertCase):
    def test_only_the_fixed_line_leaves_the_folder(self):
        self.takes = False
        rule = self.add("alex", "sam", REEF)
        self.agrees("sam", rule)
        for who in ("sam", "alex"):
            self.add(who, "robin")
        self.goes("robin", DRY, HERE, battery=15)
        self.goes("robin", DRY, battery=15)
        self.goes("sam", DRY, FAR)
        self.look()
        self.assertTrue(self.news("sam") and self.news("alex"))
        self.assertEqual({p[1:] for p in self.pushed}, {(la.FIXED, la.FIXED_MORE)})
        self.assertEqual({m[1:] for m in self.mailed}, {(f"{hh.assistant_name()}: something for you", alerts.IN_THE_APP)})
        for line in ("sam-phone", "alex-phone"):
            [m] = messages.all_of(line)
            self.assertEqual((m["title"], m["body"]), (la.FIXED, la.FIXED_MORE))
            self.assertNotRegex(messages.told_since(line).text, "Robin|raft|percent")
        self.assertEqual(messages.all_of("mac"), [])
        inside = str(sharing.folder())
        for at, _, files in os.walk(private_logs.HOME):
            for f in (files if not at.startswith(inside) else ()):
                text = (Path(at) / f).read_bytes()
                for word in (b"raft", b"got to", b"percent, and it"):
                    self.assertNotIn(word, text, f)

    def test_one_that_couldnt_be_told_is_tried_again(self):
        self.add("alex", "robin")
        self.goes("robin", DRY, HERE)
        self.shut = {"alex-phone"}
        self.assertEqual((self.look(), self.pushed), (0, []))
        self.shut = set()
        self.assertEqual((self.look(60), len(self.pushed)), (1, 1))
        self.assertEqual(self.look(60), 0)

    def test_gone_after_a_day_and_at_once_when_they_stop(self):
        self.add("alex", "robin")
        self.goes("robin", DRY, HERE)
        self.look()
        self.at += DAY + 60
        self.is_at("robin", HERE)
        location.tidy(self.at)
        self.assertFalse(la._told_path("robin").exists())
        self.goes("robin", DRY, HERE)
        self.look()
        self.assertTrue(la._told_path("robin").exists())
        sharing.stop_child(self.phone("sam"), "robin", self.at)
        self.assertFalse(la._told_path("robin").exists())
        self.assertFalse([t for t in self.news("alex") if "got to" in t])

    def test_the_map_off_takes_all_of_it(self):
        self.add("alex", "robin")
        self.goes("robin", DRY, HERE)
        self.look()
        sharing.answer(on=False)
        self.assertEqual({p.name for p in sharing.folder().iterdir()} - {"house.json", "people", "kept", "location.lock"}, set())
        self.assertEqual(self.look(60), 0)

    def test_damaged_files(self):
        self.add("alex", "robin")
        for f in (la._notices_path(), la._watch_path(), la._told_path("robin")):
            private_logs.write(f, "{oops")
        self.goes("robin", DRY, HERE)
        self.look()
        self.assertTrue([t for t in self.news("alex") if "got to" in t])
        for f in (la.rules_path(), la.rules_path().parent / "keep" / "rules.json" / "last-good"):
            f.write_text("{oops")
        self.goes("robin", DRY, HERE)         # nobody's told, and where they are goes on
        self.assertEqual(la.standing(self.now()), [])
        with self.assertRaises(json_state.Unreadable):
            self.add("alex", "robin", when="left")
        with mock.patch.object(alerts, "owner", return_value={"mac": True}) as told:
            reminders.tell_list_trouble(self.at + 10 ** 9)
        self.assertIn("The family map's list of alerts", str(told.call_args_list))

    def test_the_owners_answers_damaged_is_said_once(self):
        with mock.patch.object(alerts, "owner", return_value={"mac": True}) as told, mock.patch.object(alerts, "settled") as over:
            st = {}
            self.assertIsNone(upkeep.check_map(self.at, st))
            kept = (sharing.folder() / "house.json").read_text()
            (sharing.folder() / "house.json").write_text("{oops")
            self.assertEqual([upkeep.check_map(self.at, st) for _ in range(3)], ["damaged"] * 3)
            self.assertEqual(told.call_count, 1)
            self.assertNotRegex(str(told.call_args), "Sam|Alex|Robin|Drew|Kim")
            self.assertIn("./setup.sh open family map", " ".join(system_check.setup()[0]))
            (sharing.folder() / "house.json").write_text(kept)
            self.assertEqual((upkeep.check_map(self.at, st), upkeep.check_map(self.at, st)), ("back", None))
            self.assertEqual(over.call_count, 1)


class OverTheDoor(MapDoor):
    def test_from_asking_to_reading_it(self):
        self.turn_on()
        self.yes("sam", "alex")
        self.yes("alex", "sam")
        self.tells("sam", "add_place", name=RAFT, lat=HERE[0], lon=HERE[1])
        place = self.tells("sam", "look", open=True)["places"][0]["id"]
        got = self.tells("alex", "add_alert", about="sam", place=place, when="came")
        self.assertEqual([r["state"] for r in got["mine"]], ["waiting"])
        theirs = self.tells("sam", "alerts")
        [asked] = theirs["of_me"]
        text = json.dumps({"alert": asked["mark"], "me": theirs["me"], "at": int(self.at) + 5})
        signature = self.sign(self.phones["sam"], la.ALERT_SIGNS + text)
        self.assertEqual(self.tells("alex", "yes_alert", alert=asked["id"], said=text, signature=signature), {"do": "no", "why": "not offered"})
        self.assertEqual(self.tells("sam", "yes_alert", alert=asked["id"], said=text, signature=signature)["of_me"][0]["state"], "on")
        self.assertEqual(self.tells("sam", "how")["news"], 1)
        self.tells("sam", "seen", news=[self.tells("sam", "alerts")["news"][0]["id"]])
        self.assertEqual(self.tells("sam", "look", open=True)["news"], 0)
        self.assertEqual(self.tells("sam", "end_alert", alert=asked["id"]), {"do": "go"})
        self.assertEqual(self.tells("alex", "alerts")["mine"][0]["state"], "off")
        self.assertEqual(self.tells("sam", "lost"), {"do": "go"})
        for said in ({"do": "alerts"}, {"do": "add_alert", "about": "sam", "place": place, "when": "came"}, {"do": "lost"}, {"do": "seen", "news": 3},
                     {"do": "yes_alert"}, {"do": "end_alert", "alert": asked["id"]}, {"do": "drives", "who": "sam"}):
            self.assertEqual(self.tells("jo", **said), {"do": "stop"}, said)
        for said in ({"do": "add_alert"}, {"do": "add_alert", "about": [], "place": {}, "when": 1}, {"do": "yes_alert", "alert": {}}):
            self.assertEqual(self.tells("alex", **said)["do"], "no", said)
        self.assertFalse([x for x in self.logged if "raft" in x or "Sam" in x])


del MapDoor, MapCase                          # their own tests run in their own files
if __name__ == "__main__":
    unittest.main()
