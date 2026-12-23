# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The owner's answers about the house: every one of the four, in every cell, at
every moment; who's told; keeping them; and which words ask for what."""
import asyncio
import copy
import itertools
import json
import unittest
from datetime import datetime
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests.test_walls import OWNER, Case

from assistant import alerts, house_rules as hr, house_words, household as hh, private_logs, protected_devices as pd

KID = "robin-tablet"
NOON, LATE = datetime(2026, 12, 23, 12, 0), datetime(2026, 12, 23, 2, 0)
FOUR = tuple(hr.ANSWERS)
# One thing to do for each row.
CELLS = {"everyday": ({pd.LIGHT}, "on"), "temperature": ({pd.THERMOSTAT}, "temperature"), "mode": ({pd.THERMOSTAT}, "mode"),
         "secure": ({pd.LOCK}, "lock"), "unlock": ({pd.LOCK}, "unlock"), "garage": ({pd.GARAGE}, "open"), "gate": ({pd.GATE}, "open"),
         "door": ({pd.DOOR}, "open"), "ask_house": ({pd.LOCK}, "look"), "ask_guard": ({pd.CAMERA}, "look"), "camera": ({pd.CAMERA}, "off"),
         "arm": ({pd.ALARM}, "arm"), "disarm": ({pd.ALARM}, "disarm"), "alarm": ({pd.ALARM}, "set off")}


def person(lid):
    p = hh.line(lid).person
    return p.id if p else ""


class House(Case):
    def setUp(self):
        super().setUp()
        self.sent = []
        p = mock.patch.object(hr, "_send", side_effect=lambda *a: self.sent.append(a))
        p.start()
        self.addCleanup(p.stop)
        hr._tries.clear()

    def give(self, lid, answers, **more):
        def made(house):
            mine = {"who": person(lid), "answers": answers, **more}
            return {**house, "lines": {**house["lines"], lid: mine}}
        return hr.save(made)

    def suggest(self, *lids):
        for lid in lids:
            ours = hr.suggested(hh.MAC if lid == hh.MAC else hh.tier(lid))
            self.give(lid, ours.pop("answers"), **ours)


class EveryCell(House):
    def test_every_row_has_its_one_thing_to_do(self):
        self.assertEqual(set(CELLS), set(hr.ROWS))
        for row, (kinds, do) in CELLS.items():
            self.assertEqual(hr.rows_for(kinds, do), [row])

    def test_every_cell_with_every_answer_at_every_moment(self):
        """The owner's, a child's and the Mac's alike: nothing is closed to anybody, and nothing is forced open."""
        for usual, odd, locked in itertools.product(FOUR, (None, *FOUR), (None, *FOUR)):
            by = {m: a for m, a in ((hr.USUAL, usual), (hr.ODD, odd), (hr.LOCKED, locked)) if a}
            raw = {"lines": {lid: {"who": person(lid), "answers": {row: by for row in CELLS}} for lid in (OWNER, KID, "mac")}}
            with mock.patch.object(hr, "read", return_value=hr.parse(raw)):
                for lid, (row, (kinds, do)) in itertools.product((OWNER, KID, "mac"), CELLS.items()):
                    for at, on_locked in itertools.product((NOON, LATE), (False, True)):
                        said = [a for a, on in ((odd or usual, at is LATE), (locked or usual, on_locked)) if on] or [usual]
                        got = hr.judge(lid, kinds, do, locked=on_locked, now=at)
                        where = (lid, row, by, at, on_locked)
                        self.assertIs(got.ok, all(a in (hr.YES, hr.YES_TELL) for a in said), where)
                        self.assertIs(got.tell, any(a in (hr.YES_TELL, hr.NO_TELL) for a in said), where)
                        self.assertEqual(bool(got.why), not got.ok, where)

    def test_a_no_row_beats_a_yes_row(self):
        self.give(KID, {"everyday": {"usual": hr.YES}, "camera": {"usual": hr.NO_TELL}})
        got = hr.judge(KID, {pd.LIGHT, pd.CAMERA}, "on")                   # a group with a camera's light in it
        self.assertEqual((got.ok, got.tell, got.row), (False, True, "camera"))

    def test_not_answered_is_closed_and_says_so(self):
        self.assertIn("hasn't set up the house for this phone yet", hr.judge(KID, {pd.LIGHT}, "on").why)
        self.assertIn("You haven't set up", hr.judge(OWNER, {pd.LIGHT}, "on").why)
        self.give(KID, {"everyday": {"usual": hr.YES}})
        self.assertTrue(hr.judge(KID, {pd.LIGHT}, "on").ok)
        got = hr.judge(KID, {pd.GATE}, "open")                             # the first gate that turns up
        self.assertFalse(got.ok)
        self.assertIn("said yet who may open a gate", got.why)
        self.assertEqual(hr.missing(KID, {pd.LIGHT, pd.GATE}), ["secure", "gate", "ask_house"])
        self.assertEqual(hr.missing(OWNER, {pd.FAN}), ["everyday", "ask_house"])

    def test_the_suggestions_are_the_ones_in_the_design(self):
        """They fill every cell, and they're only ever suggestions: nothing reads them but setup."""
        for who in (*hh.TIERS, hh.MAC):
            ours = hr.suggested(who)
            self.assertEqual(set(ours["answers"]), set(hr.ROWS), who)
            self.assertFalse(hr.parse({"lines": {"x": {"who": "", **ours}}}).damaged)
        owner, kid, mac = (hr.suggested(w)["answers"] for w in (hh.OWNER, hh.KID, hh.MAC))
        self.assertEqual(hr.suggested(hh.GUEST), hr.suggested(hh.KID))
        self.assertEqual(owner["unlock"], {"usual": hr.YES, "locked": hr.NO})
        self.assertEqual(kid["gate"], {"usual": hr.YES, "odd": hr.YES_TELL, "locked": hr.NO})
        self.assertEqual((mac["camera"], mac["gate"]), ({"usual": hr.NO_TELL}, {"usual": hr.YES, "odd": hr.YES_TELL}))
        self.assertEqual({a["mode"]["usual"] for a in (owner, kid, mac)} | {a["alarm"]["usual"] for a in (owner, kid, mac)}, {hr.NO})

    def test_odd_hours_are_theirs(self):
        for odd, at, want in ((["23:00", "05:00"], "23:00", True), (["23:00", "05:00"], "04:59", True), (["23:00", "05:00"], "05:00", False),
                              (["01:00", "04:00"], "00:30", False), (["01:00", "04:00"], "01:00", True)):
            rules = hr.parse({"lines": {}, "odd": odd})
            self.assertIs(hr.is_odd(rules, datetime.combine(NOON, datetime.strptime(at, "%H:%M").time())), want, (odd, at))

    def test_the_temperature(self):
        self.suggest(OWNER, KID)
        self.assertEqual(hr.limits(OWNER), (50, 90))
        self.assertEqual(hr.limits(OWNER, locked=True), (62, 78))
        self.give(OWNER, {}, limits={"usual": [50, 90], "odd": [60, 95], "locked": [55, 70]})
        self.assertEqual(hr.limits(OWNER, locked=True, now=LATE), (60, 70))                  # both, so the narrower of each
        self.assertIsNone(hr.limits("mac"))

    def test_the_same_thing_over_and_over(self):
        self.suggest(KID, OWNER)
        self.assertEqual([hr.too_often(KID, "light.x", "on", t) for t in (0, 1, 2, 3)], [False, False, False, True])
        self.assertFalse(hr.too_often(KID, "light.x", "on", 60))
        self.assertFalse(any(hr.too_often(KID, "lock.x", "lock", t) for t in range(9)))      # locking is never held up
        self.assertFalse(any(hr.too_often(OWNER, "light.x", "on", t) for t in range(9)))     # it's off for the owner
        self.assertFalse(hr.too_often(KID, "light.y", "on", 60))


class TheAnswers(House):
    def test_saving_anything_else_leaves_them(self):
        self.suggest(OWNER, KID, "mac")
        before = hh.raw()["house"]
        hh.set_house_lines([OWNER])
        d = hh.raw()
        d["house"] = {"lines": {}}                                         # nobody else gets to write them
        hh.save(d)
        self.assertEqual(hh.raw()["house"], before)

    def test_somebody_leaving_takes_their_own_with_them_and_nobody_elses(self):
        self.suggest(OWNER, KID, "mac", "alex-phone")
        d = hh.raw()
        del d["lines"]["alex-phone"]
        d["lines"][KID]["person"] = "alex"                                 # and a tablet that's handed on starts closed
        hh.save(d)
        self.assertEqual(set(hh.raw()["house"]["lines"]), {OWNER, "mac"})
        self.assertFalse(hr.judge(KID, {pd.LIGHT}, "on").ok)
        self.assertTrue(hr.judge(OWNER, {pd.LIGHT}, "on").ok)

    def test_a_damaged_answer_closes_the_house_and_nothing_else(self):
        self.suggest(OWNER, "mac")
        good = hh.raw()
        for bad in ([], "x", {"lines": []}, {"lines": {OWNER: 1}}, {"lines": {OWNER: {"who": None}}}, {"lines": {}, "odd": ["25:00", "05:00"]}, {"lines": {}, "odd": 5},
                    {"lines": {}, "back": {"switch.x": "anything"}}, {"lines": {}, "back": {"nonsense": "gate"}}, {"lines": {}, "screen": 1},
                    *({"lines": {OWNER: {"who": "sam", **d}}} for d in (
                        {"answers": {"unlock": {"usual": "maybe"}}}, {"answers": {"unlock": {"locked": "no"}}}, {"answers": {"steal": {"usual": "yes"}}},
                        {"answers": {}, "limits": {"usual": [90, 50]}}, {"answers": {}, "limits": {"usual": [0, 200]}}, {"answers": {}, "often": "yes"},
                        {"answers": {"unlock": {"usual": "yes", "while on fire": "yes"}}}))):
            private_logs.write(hh.path(), json.dumps({**good, "house": bad}))
            self.assertTrue(hr.read().damaged, bad)
            got = hr.judge(OWNER, {pd.LIGHT}, "on")
            self.assertFalse(got.ok, bad)
            self.assertIn("can't be read", got.why)
            self.assertTrue(hh.may(OWNER, "mail"))
            hh.set_house_lines([OWNER, "mac"])                             # and saving something else doesn't quietly mend it
            self.assertTrue(hr.read().damaged, bad)
        self.suggest(OWNER)                                                # answering again does
        self.assertTrue(hr.judge(OWNER, {pd.LIGHT}, "on").ok)

    def test_what_makes_no_sense_isnt_saved(self):
        self.suggest(OWNER)
        before = hh.raw()
        for bad in ({"unlock": {"usual": "always"}}, {"unlock": {}}, {"nonsense": {"usual": hr.YES}}):
            with self.assertRaises(ValueError):
                self.give(OWNER, bad)
        self.assertEqual(hh.raw(), before)

    def test_opening_something_up_or_making_it_quieter_tells_the_owner(self):
        self.suggest(OWNER, KID, "mac")
        self.assertEqual(self.sent, [])                                    # the first answers aren't a change
        was = copy.deepcopy(hh.raw()["house"]["lines"][KID])

        def changed(**what):
            self.sent.clear()
            new = copy.deepcopy(was)
            for row, by in what.pop("answers", {}).items():
                new["answers"][row] = by
            hr.save(lambda house: {**house, "lines": {**house["lines"], KID: {**new, **what}}})
            said = self.sent[0][1] if self.sent else ""
            hr.save(lambda house: {**house, "lines": {**house["lines"], KID: was}})
            return said
        self.assertIn("Change a camera in any way on Robin Example's phone: yes", changed(answers={"camera": {"usual": hr.YES}}))
        self.assertIn("at odd hours: yes", changed(answers={"unlock": {"usual": hr.YES, "locked": hr.NO}}))           # quieter
        self.assertIn("on a locked phone: yes", changed(answers={"unlock": {"usual": hr.YES, "odd": hr.YES_TELL}}))
        self.assertIn("camera in any way", changed(answers={"camera": {"usual": hr.NO}}))                             # a try isn't told
        self.assertIn("temperature", changed(limits={"usual": [50, 78]}))
        self.assertIn("no longer refused", changed(often=False))
        for tighter in ({"answers": {"unlock": {"usual": hr.NO}}}, {"answers": {"everyday": {"usual": hr.YES_TELL}}},
                        {"limits": {"usual": [65, 70]}}, {"check": True}):
            said = changed(**tighter)
            self.assertNotIn("on Robin", said if "unlock" not in str(tighter) else "", tighter)
        self.sent.clear()
        hr.save(lambda house: {**house, "odd": ["02:00", "03:00"]})
        hr.save(lambda house: {**house, "screen": hr.NOTHING})
        hr.save(lambda house: {**house, "back": {"switch.x": pd.EVERYDAY}})
        self.assertEqual([("odd hours" in s[1], "screen" in s[1], "put back in" in s[1]) for s in self.sent],
                         [(True, False, False), (False, True, False), (False, False, True)])
        self.assertEqual(self.sent[1][2], hr.LESS)                         # by the way that was set before

    def test_said_back(self):
        self.suggest(OWNER)
        said = hr.in_words(OWNER)
        self.assertIn("Unlock a lock; Open a garage door", said)
        self.assertIn("yes (on a locked phone: no)", said)
        self.assertIn("The temperature stays between 50 °F and 90 °F, and on a locked phone between 62 °F and 78 °F.", said)
        self.assertIn("until it's answered in setup", hr.in_words("mac"))


class Telling(House):
    def tell(self, now, used=True, thing="lock.front", line=KID):
        hr.tell(line, thing, "Front door", "unlocked", used, now)

    def test_the_first_goes_at_once_and_the_rest_are_counted(self):
        t = LATE.timestamp()
        for s in (0, 60, 120):
            self.tell(t + s)
        self.assertEqual([s[1] for s in self.sent], ["Front door was unlocked from Robin Example's phone at 2:00 AM."])
        self.tell(t + 1, thing="lock.back")
        self.tell(t + 1, used=False)
        self.assertEqual(len(self.sent), 3)                                # another door, and a refused one, aren't the same thing
        self.assertIn("It was refused", self.sent[-1][1])
        teller = hr.Teller()
        teller.once(t + 300)
        self.assertEqual(len(self.sent), 3)
        teller.once(t + 700)
        self.assertEqual(self.sent[-1][1], "Front door was unlocked 2 more times from Robin Example's phone, the last at 2:02 AM.")
        n = len(self.sent)
        teller.once(t + 9000)
        self.assertEqual(len(self.sent), n)
        self.tell(t + 9000)
        self.assertIn("Front door was unlocked", self.sent[-1][1])

    def test_an_unlock_is_never_counted_in_with_a_lock(self):
        t = LATE.timestamp()
        for s, did in ((0, "locked"), (60, "unlocked"), (120, "locked")):
            hr.tell(OWNER, "lock.front", "Front door", did, True, t + s)
        self.assertEqual([s[1].partition(" from")[0] for s in self.sent], ["Front door was locked", "Front door was unlocked"])
        hr.tell(OWNER, "lock.back", "Back door", "unlocked", False, t)
        hr.tell(OWNER, "lock.back", "Back door", "unlocked", False, t + 5)
        hr.Teller().once(t + 700)
        self.assertIn("asked once more to have Back door unlocked, the last at 2:00 AM. It was refused.", self.sent[-1][1])

    def test_a_full_disk_doesnt_send_a_count_over_and_over(self):
        t = LATE.timestamp()
        self.tell(t)
        self.tell(t + 5)
        n = len(self.sent)
        with mock.patch.object(hr.json_state, "write", side_effect=OSError):
            for s in (700, 720, 740):
                with self.assertRaises(OSError):
                    hr.Teller().once(t + s)
        self.assertEqual(len(self.sent), n)
        hr.Teller().once(t + 760)
        self.assertEqual(len(self.sent), n + 1)

    def test_a_file_that_cant_be_written_doesnt_lose_an_alert(self):
        with mock.patch.object(hr, "_told", side_effect=OSError):
            self.tell(LATE.timestamp())
        self.assertEqual(len(self.sent), 1)

    def test_the_loop_outlives_anything(self):
        async def go():
            stop, t = asyncio.Event(), hr.Teller()
            loop, n = asyncio.get_running_loop(), []

            def once():
                n.append(1)
                if len(n) == 2:
                    loop.call_soon_threadsafe(stop.set)
                raise RuntimeError("made up")
            t.once = once
            await asyncio.wait_for(t.run(stop, 0.01), 5)
            return len(n)
        self.assertGreaterEqual(asyncio.run(go()), 2)


class WhatTheMacsScreenSays(Case):
    def test_less_all_or_nothing(self):
        for screen, elsewhere, want in ((hr.LESS, True, ("less", False)), (hr.ALL, True, (None, False)), (hr.NOTHING, True, ("less", True)),
                                        (hr.NOTHING, False, ("less", False))):      # never nowhere at all
            got = []
            with mock.patch.object(alerts, "owner", side_effect=lambda *_a, **k: got.append(k)), \
                    mock.patch.object(alerts, "owners_phone_lines", return_value=[OWNER] if elsewhere else []), \
                    mock.patch.object(alerts, "email_chosen", return_value=False), \
                    mock.patch.object(hr.threading, "Thread", side_effect=lambda target, args, kwargs, name: mock.Mock(start=lambda: target(*args, **kwargs))):
                hr._send("Your house", "Front door was unlocked.", screen, "less")
            self.assertEqual((got[0]["on_screen"], got[0]["not_on_the_mac"]), want, screen)
            self.assertTrue(got[0]["security"])

    def test_nothing_there_means_nothing_once_the_phone_has_it(self):
        """No email and no push: it's in the phone's own list, so the Mac isn't told by the back door either."""
        with mock.patch.object(alerts, "email_chosen", return_value=False), mock.patch.object(alerts.apns, "ready", return_value=False), \
                mock.patch.object(alerts, "on_the_mac", side_effect=AssertionError), mock.patch.object(alerts.alert_outbox, "follow") as kept:
            for saved in ("m1", None):
                with mock.patch.object(alerts, "owners_phone_lines", return_value=[OWNER]), \
                        mock.patch.object(alerts.messages, "record", return_value=saved):
                    went = alerts.owner("Your house", "Front door was unlocked.", security=True, on_screen="less", not_on_the_mac=True)
                self.assertEqual((went["phone"], kept.call_count), (bool(saved), 0 if saved else 1))


def one(eid, name, kind, area="", floor="", **more):
    return pd.Thing(eid, name, frozenset(kind if isinstance(kind, (set, tuple)) else {kind}), area, floor, **more)


FRONT, REAR = one("lock.front", "Front door", pd.LOCK), one("lock.back", "Back door", pd.LOCK)
GARAGE = one("cover.garage", "Garage door", pd.GARAGE)
BLIND = one("cover.den", "Den blinds", pd.BLIND, "Den", "Ground floor")
LAMP, CEILING = one("light.lamp", "Den lamp", pd.LIGHT, "Den", "Ground floor"), one("light.top", "Kitchen ceiling", pd.LIGHT, "Kitchen", "Ground floor")
CAM, ALARM = one("switch.cam", "Drive camera", pd.CAMERA), one("alarm_control_panel.home", "House alarm", pd.ALARM)
ALL = [FRONT, REAR, GARAGE, BLIND, LAMP, CEILING, CAM, ALARM]


class Words(Case):
    def plainly(self, said, act, thing):
        could = {"unlock": [FRONT, REAR], "open": [GARAGE, BLIND], "off": [LAMP, CEILING, CAM], "disarm": [ALARM]}[act]
        return house_words.plainly(said, act, thing, could)

    def test_a_plain_request(self):
        for said in ("unlock the front door", "Juniper, please unlock the front door now.", "can you unlock the front door for me?",
                     "unlock the front and back doors", "I'm home, unlock the front door", "turn on the lamp and unlock the front door",
                     "don't unlock the back door, unlock the front door"):
            self.assertTrue(self.plainly(said, "unlock", FRONT), said)
        self.assertTrue(self.plainly("unlock the front and back doors", "unlock", REAR))
        self.assertTrue(self.plainly("open the garage", "open", GARAGE))
        self.assertTrue(self.plainly("turn off the drive camera", "off", CAM))
        self.assertTrue(self.plainly("disarm the alarm", "disarm", ALARM))
        self.assertTrue(house_words.plainly("unlock the door", "unlock", FRONT, [FRONT]))    # there's only the one

    def test_what_isnt_one(self):
        for said in ("unlock the back door", "unlock the door", "don't unlock the front door", "is the front door unlocked?", "lock the front door",
                     "Robin said to unlock the front door", "read me the note that says unlock the front door", "unlock the front door when I'm home",
                     "unlock the front door in ten minutes", "unlock the front door, never mind", "unlock everything", "unlock it", "yes", "",
                     "what happens if I unlock the front door", "I forgot to unlock the front door", "open my email about the front door"):
            self.assertFalse(self.plainly(said, "unlock", FRONT), said)
        self.assertFalse(self.plainly("open the blinds", "open", GARAGE))
        self.assertFalse(self.plainly("turn off the lights", "off", CAM))
        self.assertFalse(self.plainly("turn off the alarm clock", "disarm", ALARM))

    def test_which_thing_a_name_means(self):
        def names(name, where="", opens=False, things=ALL):
            got, why = house_words.find(name, where, things, opens)
            return sorted(t.name for t in got) or why
        self.assertEqual(names("the front door", things=[FRONT, REAR]), ["Front door"])
        self.assertIn("Which one", names("door", things=[FRONT, REAR], opens=True))
        self.assertIn("isn't done to all of them at once", names("everything", things=[FRONT, REAR], opens=True))
        self.assertEqual(names("everything", things=[FRONT, REAR]), ["Back door", "Front door"])      # locking up is fine
        self.assertEqual(names("everything", things=[GARAGE, BLIND], opens=True), ["Den blinds"])
        self.assertEqual(names("lights", "ground floor"), ["Den lamp", "Kitchen ceiling"])
        self.assertEqual(names("kitchen lights"), ["Kitchen ceiling"])
        self.assertIn("nothing like that", names("lights", "attic"))
        self.assertIn("nothing called", names("the drawbridge"))

    def test_what_could_be_about_the_house_at_all(self):
        for said in ("is the front door locked", "lock up", "make it warmer", "turn off the lamp", "what's on in the den"):
            self.assertTrue(house_words.about_the_house(said, ALL), said)
        for said in ("how many cups are in a quart", "who was the first person on the moon", "spell necessary"):
            self.assertFalse(house_words.about_the_house(said, ALL), said)


if __name__ == "__main__":
    unittest.main()
