# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Drives on the family map: what makes one, who sees it, that none is kept past
its days or for somebody who only shares where they are, and "how was my drive?".
Everybody's made up, and drives across the middle of an ocean."""
import json
import unittest

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests.test_location import DAY, HERE, HOUR, MINUTE, MapCase
from tests.test_location_asks import Asks
from tests.test_phone_location import MapDoor

from assistant import config, live_drive, location, location_sharing as sharing, location_tool as tool

STEP = 0.0018                                 # degrees north in ten seconds: about 200 metres, so 20 metres a second


class Driving(MapCase):
    def setUp(self):
        super().setUp()
        self.all_on(size="drives", days=7)

    def drives(self, who, minutes=10, every=10, speed=20.0, start=None, **more):
        """They drive north for this long, ending now. Gives back when it began."""
        start = self.at + 1 if start is None else start
        points = [{"at": start + s, "lat": HERE[0] + STEP * s / 10, "lon": HERE[1], "acc": 10, "precise": True, "car": True, "speed": speed, **more}
                  for s in range(0, minutes * 60 + 1, every)]
        self.at = max(self.at, points[-1]["at"])
        for i in range(0, len(points), 150):
            self.assertEqual(location.report(self.phone(who), points[i:i + 150], self.at)["do"], "go")
        return start

    def past(self, who, whom):
        return live_drive.past(self.phone(who), whom, self.at)

    def later(self, seconds):
        self.at += seconds
        location.tidy(self.at)


class WhatMakesOne(Driving):
    def test_one_from_beginning_to_end(self):
        began = self.drives("alex")
        self.assertEqual(self.past("sam", "alex"), [])                    # it's under way
        line = self.dot("sam", "alex")["line"]
        self.assertEqual((line[0], len(line)), ([HERE[0], HERE[1]], 61))
        ended, self.at = self.at, self.at + 11 * MINUTE
        [d] = self.past("sam", "alex")
        self.assertEqual((d["began"], d["ended"], d["top"]), (began, ended, 20))
        self.assertAlmostEqual(d["metres"], 12_000, delta=100)
        whole = live_drive.one(self.phone("sam"), "alex", d["id"], self.at)
        self.assertEqual(len(whole["line"]), 61)
        self.assertNotIn("line", self.dot("sam", "alex"))

    def test_a_stop_for_petrol_is_still_the_same_drive_and_a_long_one_isnt(self):
        self.drives("alex")
        self.drives("alex", start=self.at + 8 * MINUTE)
        self.at += 11 * MINUTE
        self.assertEqual(len(self.past("sam", "alex")), 1)
        self.drives("alex")
        self.at += 11 * MINUTE
        self.assertEqual(len(self.past("sam", "alex")), 2)

    def test_walking_a_vague_spot_and_a_moment_in_a_car_arent_one(self):
        for more in ({"car": False}, {"acc": 500}, {"precise": False}):
            self.drives("alex", **more)
        self.later(11 * MINUTE)
        self.drives("alex", minutes=1)
        self.later(11 * MINUTE)
        self.assertEqual(self.past("sam", "alex"), [])
        self.assertFalse(live_drive.folder("alex").exists())

    def test_the_same_report_twice_changes_nothing(self):
        start = self.drives("alex")
        [f] = live_drive.folder("alex").iterdir()
        was = f.read_text()
        self.drives("alex", start=start)
        self.assertEqual(f.read_text(), was)

    def test_a_speed_one_reading_alone_claims_isnt_believed(self):
        start = self.at + 1
        self.at = start + 300
        location.report(self.phone("alex"), [
            {"at": start + s, "lat": HERE[0] + STEP * s / 10, "lon": HERE[1], "acc": 10, "precise": True, "car": True,
             "speed": 85 if s == 150 else 20} for s in range(0, 301, 10)], self.at)
        self.at += 11 * MINUTE
        self.assertEqual(self.past("sam", "alex")[0]["top"], 20)

    def test_a_damaged_one_is_nobodys_and_goes(self):
        self.drives("alex")
        [f] = live_drive.folder("alex").iterdir()
        for broken in ("{", "[]", "null", '{"began": 1}', json.dumps({**json.loads(f.read_text()), "line": [["x", 1, 2]]})):
            f.write_text(broken)
            self.assertEqual(self.dot("sam", "alex")["line"], [], broken)
            self.assertEqual(self.past("sam", "alex"), [])
        location.tidy(self.at)
        self.assertFalse(f.exists())


class WhoSeesOne(Driving):
    def test_every_pair(self):
        self.at += HOUR
        for who in ("sam", "alex", "kim", "robin", "drew"):
            self.drives(who, start=self.at - 9 * MINUTE)
        self.at += 11 * MINUTE
        seen = self.seen()
        for who in self.phones:
            for whom in (*self.phones, "nobody", None, "../sam"):
                got = self.past(who, whom)
                may = whom in seen.get(who, ()) and self.now().looks(self.phone(who))
                self.assertEqual(bool(got), may, (who, whom))
                if not may and whom in self.phones and live_drive._ids(whom):       # nor by its own id
                    self.assertIsNone(live_drive.one(self.phone(who), whom, live_drive._ids(whom)[0], self.at), (who, whom))
        self.assertIsNone(live_drive.one(self.phone("sam"), "alex", "../spot", self.at))

    def test_none_from_before_they_agreed(self):
        self.says("alex", "sam")              # not Kim any more
        self.drives("alex")
        self.at += 11 * MINUTE
        self.assertEqual(self.past("kim", "alex"), [])
        self.says("alex", "sam", "kim")
        self.assertIn("alex", self.seen()["kim"])
        self.assertEqual(self.past("kim", "alex"), [])
        self.assertEqual(len(self.past("sam", "alex")), 1)              # who was ticked all along
        self.drives("alex")
        self.at += 11 * MINUTE
        self.assertEqual((len(self.past("kim", "alex")), len(self.past("sam", "alex"))), (1, 2))

    def test_a_house_or_a_person_that_only_shares_where(self):
        self.drives("alex")
        self.at += 11 * MINUTE
        sharing.answer(size="where")
        self.assertEqual(self.past("sam", "alex"), [])
        self.assertNotIn("line", self.dot("sam", "alex"))
        location.tidy(self.at)
        self.assertFalse(live_drive.folder("alex").exists())
        self.says("alex", "sam")              # a card that said only where
        sharing.answer(size="drives")
        self.drives("alex")
        self.assertFalse(live_drive.folder("alex").exists())


class Deleted(Driving):
    def test_after_its_days(self):
        self.drives("alex")
        self.later(7 * DAY - HOUR)
        self.assertEqual(len(live_drive._ids("alex")), 1)
        self.later(2 * HOUR)
        self.assertFalse(live_drive.folder("alex").exists())

    def test_sooner_when_the_owner_says_so(self):
        self.drives("alex")
        self.at += DAY + HOUR
        sharing.answer(days=1)
        self.assertEqual(self.past("sam", "alex"), [])
        location.tidy(self.at)
        self.assertFalse(live_drive.folder("alex").exists())

    def test_with_everything_else_when_they_stop(self):
        self.drives("alex")
        sharing.stop(self.phone("alex"), at=self.at)
        self.assertFalse(sharing.kept("alex").exists())

    def test_or_left_to_run_out_with_nobody_looking(self):
        self.drives("alex")
        sharing.stop(self.phone("alex"), forget=False, at=self.at)
        self.later(DAY)
        self.assertEqual(len(live_drive._ids("alex")), 1)
        self.assertEqual((self.past("sam", "alex"), self.past("alex", "alex")), ([], []))
        self.later(6 * DAY + HOUR)
        self.assertFalse(sharing.kept("alex").exists())

    def test_the_map_off(self):
        self.drives("alex")
        sharing.answer(on=False)
        self.assertFalse(sharing.kept("alex").exists())


class OutLoud(Asks):
    def how(self, who="sam", text="how was my drive", unlocked=True, line=""):
        self.told.clear()

        def here(says, kept, aloud):
            self.told.append((says, kept, aloud))
            return True
        return tool.drive(line or f"{who}-phone", text, self.screen(who, line), here, unlocked, self.at)

    drives = Driving.drives

    def test_in_numbers_and_to_nobody_else(self):
        self.all_on(size="drives")
        self.assertEqual((self.how(), self.told[0][0]), (tool.ANSWERED, live_drive.NONE_YET))
        self.drives("sam", minutes=20)
        self.assertEqual((self.how(), self.told[0][0]), (tool.ANSWERED, live_drive.NOT_OVER))
        ended, self.at = self.at, self.at + HOUR
        self.assertEqual(self.how(), tool.ANSWERED)
        self.assertEqual(self.told, [(f"Your last drive was 15 miles in 20 minutes, and ended at {tool.since(ended, self.at)}. The fastest was 45 miles "
                                      "an hour.", "[how their drive was]", True)])
        config.apply(weather={"units": "c"})
        self.how()
        self.assertIn("24 kilometers in 20 minutes", self.told[0][0])
        self.assertIn("72 kilometers an hour", self.told[0][0])

    def test_when_it_isnt_answered(self):
        self.all_on(size="drives")
        self.assertEqual(self.how(unlocked=False), tool.LOCKED)
        self.assertEqual(self.how(text="what's for dinner"), tool.NO_DRIVE_ASKED)
        self.assertEqual(self.how(text="how was Alex's drive"), tool.NO_DRIVE_ASKED)
        for who in ("drew", "jo"):            # a child who may not look, and a guest
            self.assertEqual(self.how(who), tool.NOT_HERE)
        self.assertEqual(self.how(line="mac"), tool.NOT_HERE)
        self.assertEqual(self.told, [])

    def test_a_house_without_them(self):
        self.all_on()
        self.assertEqual((self.how(), self.told[0][0]), (tool.ANSWERED, live_drive.NOT_KEPT))
        self.assertNotIn("my_drive", tool.about("sam-phone"))
        sharing.answer(size="drives")
        self.assertIn("my_drive", tool.about("sam-phone"))


class OverTheDoor(MapDoor):
    def test_the_list_and_one_of_them(self):
        self.turn_on(size="drives", offered=["alex", "kim"])
        self.at -= 2 * HOUR
        self.says("sam", "alex")
        self.says("alex", "sam")
        self.says("kim")
        Driving.drives(self, "alex")
        [d] = self.tells("sam", "drives", who="alex")["drives"]
        self.assertEqual(len(self.tells("sam", "drive", who="alex", drive=d["id"])["drive"]["line"]), 61)
        self.assertEqual(self.tells("kim", "drives", who="alex"), {"do": "go", "drives": []})
        self.assertEqual(self.tells("kim", "drive", who="alex", drive=d["id"]), {"do": "go", "drive": None})
        self.assertEqual(self.tells("sam", "drives"), {"do": "go", "drives": []})
        self.assertEqual(self.tells("jo", "drives", who="alex"), {"do": "stop"})


del Asks, MapDoor, MapCase                    # their own tests run in their own files
if __name__ == "__main__":
    unittest.main()
