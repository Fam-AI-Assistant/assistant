# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The family map on the Mac: who said yes, who sees whom, what's kept and for
how long. The house of six is made up, every phone is made here and signs with a
key of its own, and everybody is in the middle of an ocean."""
import base64
import copy
import json
import os
import shutil
import stat
import subprocess
import time
import unittest
from pathlib import Path
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests.test_lines import House
from tests.test_phone_door import APhone

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

from assistant import devices, household as hh, json_state, location, location_sharing as sharing, private_logs, reminders

T = 1_900_000_000
MINUTE, HOUR, DAY = 60, 3600, 86400
HERE = (-48.0, -123.0)                        # as far from land as it gets
NEAR = (-48.0005, -123.0)                     # 56 metres off
FAR = (-48.1, -123.0)                         # 11 kilometres off
EVERYBODY = ("sam", "alex", "kim", "robin", "drew", "jo")


class MapCase(House):
    """The house of six, each with a phone. Nothing's on until a test says so."""

    def setUp(self):
        super().setUp()
        self.at = T
        for who in ("robin", "drew", "jo"):   # a child's or a guest's phone is only let in once the owner said so
            hh.answer(who, own_phone=True)
        self.phones = {who: self.another(who) for who in EVERYBODY}
        self.tool = Path(private_logs.HOME) / "stand-in-tmutil"
        self.tmutil(0)
        self.disk = Path(private_logs.HOME) / "stand-in-fdesetup"
        self.filevault("true")
        for name, tool in (("TMUTIL", self.tool), ("FDESETUP", self.disk)):
            p = mock.patch.object(sharing, name, str(tool))
            p.start()
            self.addCleanup(p.stop)

    def filevault(self, says):
        self.disk.write_text(f'#!/bin/sh\necho "{says}"\n')
        self.disk.chmod(0o755)

    def tmutil(self, ends):
        self.tool.write_text(f'#!/bin/sh\necho "$@" >> "{self.tool}.asked"\nexit {ends}\n')
        self.tool.chmod(0o755)

    def another(self, who):
        return APhone(f"{who}'s test phone", f"{who}@example.com").paired(f"{who}-phone")

    def phone(self, who):
        one = who if isinstance(who, APhone) else self.phones[who]
        return devices.standing(one.id)[0]

    def now(self):
        return sharing.Now(self.at)

    def turn_on(self, **given):
        """The house, with both adults offered it and both children's on."""
        children = {"robin": {"on": True, "may_look": True}, "drew": {"on": True}}
        return sharing.answer(**{"on": True, "offered": ["alex", "kim"], "children": children, **given})

    def signed(self, who, to=(), **said):
        """(what they say, the signature), as their phone's card has it now."""
        phone = who if isinstance(who, APhone) else self.phones[who]
        card = self.now().card(self.phone(phone)) or {"kind": "yes", "me": "0" * 16, "size": "where", "days": 0, "names": []}
        names = {n["id"]: n["mark"] for n in card["names"]}
        d = {"kind": card["kind"], "me": card["me"], "with": names if card["kind"] == "child" else {i: names[i] for i in to},
             "share": True, "phones": [], "size": card["size"], "days": card["days"], "again": False, "at": int(self.at), **said}
        text = json.dumps(d)
        return text, self.sign(phone, sharing.SIGNS + text)

    @staticmethod
    def sign(phone, text):
        return base64.b64encode(phone.secret.sign(text.encode(), ec.ECDSA(hashes.SHA256()))).decode()

    def says(self, who, *to, **said):
        self.at += 1                          # no two at the same second
        sharing.take(self.phone(who), *self.signed(who, to, **said), at=self.at)

    def refused(self, why, who, *to, **said):
        self.at += 1
        with self.assertRaisesRegex(sharing.No, why):
            sharing.take(self.phone(who), *self.signed(who, to, **said), at=self.at)

    def all_on(self, **given):
        """Everybody who can said yes to everybody they can."""
        self.turn_on(**given)
        for who in ("robin", "drew", "sam", "alex", "kim"):
            self.says(who, *(n["id"] for n in self.now().card(self.phone(who))["names"]))

    def seen(self):
        """{who: whom they see}, for everybody who sees anybody."""
        now = self.now()
        got = {who: {w for w in (*EVERYBODY, "", "mac") if now.sees(who, w)} for who in (*EVERYBODY, "", "mac")}
        return {who: them for who, them in got.items() if them}

    def is_at(self, who, spot=HERE, at=None, **more):
        point = {"at": self.at if at is None else at, "lat": spot[0], "lon": spot[1], "acc": 10, "precise": True, **more}
        return location.report(self.phone(who), [point], self.at)

    def dot(self, who, whom):
        view = location.view(self.phone(who), self.at)
        return next(p["dot"] for p in view["people"] if p["id"] == whom)

    def change(self, f):
        data = copy.deepcopy(hh.raw())
        f(data)
        hh.save(data)


# ---- who sees whom ------------------------------------------------------------------------------------------

class WhoSeesWhom(MapCase):
    def test_nothing_is_on_to_begin_with(self):
        self.assertFalse(sharing.house().on)
        for who in EVERYBODY:
            self.assertIsNone(self.now().card(self.phone(who)), who)
            self.refused("not offered", who)
            self.assertEqual(self.is_at(who), {"do": "stop"}, who)
            self.assertIsNone(location.view(self.phone(who), self.at), who)
        self.assertEqual(self.seen(), {})
        self.assertEqual([p.name for p in sharing.folder().iterdir()], ["location.lock"])

    def test_turned_on_and_nobody_has_said_yes(self):
        self.turn_on()
        self.assertEqual(self.seen(), {})
        for who in EVERYBODY:
            self.assertEqual(self.is_at(who), {"do": "stop"}, who)
        self.assertEqual({w for w in EVERYBODY if self.now().card(self.phone(w))}, {"sam", "alex", "kim", "robin", "drew"})
        self.assertFalse((sharing.folder() / "kept").exists())

    def test_two_grown_ups_only_when_each_ticked_the_other(self):
        self.turn_on()
        self.says("sam", "alex")
        self.says("alex")
        self.assertEqual(self.seen(), {"sam": {"sam"}, "alex": {"alex"}})
        self.says("alex", "kim")
        self.assertEqual(self.seen(), {"sam": {"sam"}, "alex": {"alex"}})
        self.says("alex", "sam", "kim")
        self.assertEqual(self.seen(), {"sam": {"sam", "alex"}, "alex": {"alex", "sam"}})

    def test_everybody_said_yes_to_everybody(self):
        self.all_on(children={"robin": {"on": True, "may_look": True, "also": ["kim", "drew"]}, "drew": {"on": True}})
        self.assertEqual(self.seen(), {
            "sam": {"sam", "alex", "kim", "robin", "drew"},
            "alex": {"alex", "sam", "kim", "robin"},            # Drew isn't theirs to look after
            "kim": {"kim", "sam", "alex", "robin", "drew"},     # the owner picked them for Robin
            "robin": {"robin", "sam", "alex", "kim"},           # Drew never may look, so not Drew
            })

    def test_a_child_sees_only_who_ticked_them(self):
        self.turn_on()
        self.says("robin")
        self.says("sam", "robin")
        self.says("alex")
        self.assertEqual(self.seen()["robin"], {"robin", "sam"})
        self.assertNotIn("drew", {n["id"] for n in self.now().card(self.phone("sam"))["names"]})       # they can't look
        self.turn_on(children={"robin": {"may_look": False}})
        self.assertNotIn("robin", self.seen())

    def test_a_grown_up_can_look_at_their_child_and_share_nothing(self):
        self.turn_on(children={"robin": {"on": True, "also": ["kim"]}})
        self.says("robin")
        self.says("alex", share=False)
        self.says("kim", share=False)
        self.assertEqual(self.seen(), {"alex": {"robin"}})      # Kim isn't Robin's grown-up, so only for sharing in return
        self.assertEqual(self.is_at("alex"), {"do": "stop"})
        self.at += 400 * DAY
        self.assertEqual(self.seen(), {"alex": {"robin"}})      # nothing's shared, so there's nothing to be reminded of

    def test_a_childs_starts_once_their_own_phone_has_shown_who_can(self):
        self.turn_on()
        self.says("sam")
        self.assertEqual(self.seen(), {"sam": {"sam"}})
        self.says("drew")
        self.assertEqual(self.seen()["sam"], {"sam", "drew"})
        self.assertEqual({n["id"] for n in self.now().card(self.phone("drew"))["names"]}, {"sam", "kim"})
        self.says("alex")
        self.turn_on(children={"drew": {"also": ["alex"]}})
        self.assertEqual(self.seen()["alex"], {"alex"})         # Drew hasn't been told of them
        self.assertFalse(self.now().told_enough(self.now().home.people["drew"]))
        self.says("drew")
        self.assertEqual(self.seen()["alex"], {"alex", "drew"})
        self.turn_on(children={"drew": {"also": []}})
        self.assertEqual(self.seen()["alex"], {"alex"})

    def test_no_more_than_either_of_them_agreed_to(self):
        self.turn_on()
        self.says("sam", "alex")
        self.turn_on(size="drives", days=30)
        self.says("alex", "sam")
        now = self.now()
        self.assertEqual([now.sees(a, b) for a, b in (("sam", "alex"), ("alex", "sam"), ("alex", "alex"))], ["where", "where", "drives"])
        self.says("sam", "alex")
        self.assertEqual((self.now().sees("alex", "sam"), self.now().yes["sam"].days), ("drives", 30))
        self.turn_on(days=7)
        self.assertEqual(self.now().yes["sam"].days, 7)         # less than they said comes at once
        self.turn_on(size="where")
        self.assertEqual((self.now().sees("alex", "sam"), self.now().yes["sam"].days), ("where", 0))

    def test_another_phone_of_theirs_only_once_it_was_approved(self):
        self.turn_on()
        second = self.another("alex")
        self.says("alex")
        self.assertTrue(self.now().looks(self.phone("alex")))
        self.assertFalse(self.now().looks(self.phone(second)))
        self.says("alex", phones=[self.now().me(self.phone(second))])
        self.assertTrue(self.now().looks(self.phone(second)))
        self.assertEqual(location.report(self.phone(second), [], self.at), {"do": "stop"})       # it looks, and never reports
        self.refused("another phone", second)
        self.refused("changed", "alex", phones=[self.now().me(self.phone("sam"))])


# ---- a yes ---------------------------------------------------------------------------------------------------

class AYes(MapCase):
    def setUp(self):
        super().setUp()
        self.turn_on()

    def stays(self, who="sam"):
        self.assertIsNone(self.now().yes[who])

    def test_only_what_the_phone_signed(self):
        text, good = self.signed("sam", ["alex"])
        for signature in ("", "x", None, self.sign(self.phones["alex"], sharing.SIGNS + text), self.sign(self.phones["sam"], text), 7):
            with self.assertRaisesRegex(sharing.No, "not signed"):
                sharing.take(self.phone("sam"), text, signature, at=self.at)
        self.stays()
        with self.assertRaisesRegex(sharing.No, "not signed"):
            sharing.take(self.phone("alex"), text, good, at=self.at)
        sharing.take(self.phone("sam"), text, good, at=self.at)
        self.assertEqual(self.now().yes["sam"].phone, self.phones["sam"].id)

    def test_what_it_says_has_to_be_what_the_card_said(self):
        marks = {n["id"]: n["mark"] for n in self.now().card(self.phone("sam"))["names"]}
        for wrong in ({"with": {"alex": marks["kim"]}}, {"with": {"jo": "0" * 16}}, {"with": {"drew": "0" * 16}}, {"size": "drives", "days": 7},
                      {"days": 7}, {"phones": ["0" * 16]}, {"again": True}):
            self.refused("changed", "sam", **wrong)
        for wrong in ({"with": {"alex": "x"}}, {"with": ["alex"]}, {"share": 1}, {"days": True}, {"at": self.at + .5}, {"more": 1},
                      {"kind": "maybe"}, {"phones": "x"}, {"size": "all"}, {"with": {"../x": "0" * 16}},
                      {"share": False, "with": {"alex": marks["alex"]}}):
            self.refused("made no sense", "sam", **wrong)
        for text in (None, 5, "", "[]", "{", "x" * 9000, "[" * 5000, '{"kind": "yes", "kind": "yes"}'):
            with self.assertRaisesRegex(sharing.No, "made no sense"):
                sharing.take(self.phone("sam"), text, "x", at=self.at)
        self.stays()

    def test_an_old_one_never_comes_back(self):
        self.refused("too old", "sam", at=self.at - 400)
        self.refused("too old", "sam", at=self.at + 400)
        first = self.signed("sam", ["alex"])
        sharing.take(self.phone("sam"), *first, at=self.at)
        sharing.stop(self.phone("sam"))
        with self.assertRaisesRegex(sharing.No, "too old"):
            sharing.take(self.phone("sam"), *first, at=self.at)
        self.stays()

    def test_a_yes_held_up_on_the_way_never_undoes_a_stop(self):
        """Pressed, stuck, stopped, and then it arrives."""
        late = {who: self.signed(who, ["sam"] if who == "alex" else []) for who in ("sam", "alex", "robin", "drew", "kim")}
        self.at += 3
        sharing.stop(self.phone("sam"), at=self.at)              # there was nothing here yet to stop
        sharing.not_now(self.phone("alex"), at=self.at)
        sharing.stop_child(self.phone("sam"), "robin", at=self.at)
        self.turn_on()                                           # the owner puts Robin's back on
        sharing.end("kim", at=self.at)
        for who in ("sam", "alex", "robin", "kim"):
            with self.assertRaisesRegex(sharing.No, "too old"):
                sharing.take(self.phone(who), *late[who], at=self.at)
        sharing.is_an_adult(self.phone("drew"), at=self.at)
        with self.assertRaisesRegex(sharing.No, "not offered"):
            sharing.take(self.phone("drew"), *late["drew"], at=self.at)
        self.assertEqual(self.seen(), {})
        self.says("sam", "alex")                                 # and a new one counts
        late = self.signed("sam", ["alex"], at=int(self.at) + 1)
        self.at += 2
        sharing.stop(self.phone("sam"), "alex", at=self.at)
        with self.assertRaisesRegex(sharing.No, "too old"):
            sharing.take(self.phone("sam"), *late, at=self.at)
        self.assertEqual(self.now().yes["sam"].ticked, {})

    def test_a_childs_card_is_all_or_nothing(self):
        self.refused("changed", "robin", **{"with": {}})
        self.refused("changed", "robin", share=False)
        self.refused("not signed", "robin", kind="yes")
        self.refused("not signed", "sam", kind="child")
        self.stays("robin")

    def test_nobody_can_type_one_in(self):
        """Without the phone's key there's no yes, whatever is in the file."""
        self.says("alex", "sam")
        f = sharing.folder() / "people" / "sam.json"
        text, _ = self.signed("sam", ["alex"])
        json_state.write(f, {"yes": {"said": text, "signature": self.sign(self.phones["alex"], sharing.SIGNS + text)}, "asked": True})
        self.assertEqual(self.seen(), {"alex": {"alex"}})
        json_state.write(f, {"yes": {"said": text}, "at": self.at})
        self.stays()
        self.assertEqual(self.is_at("sam"), {"do": "stop"})

    def test_the_phones_reminder(self):
        self.says("sam", "alex")
        self.says("alex", "sam")
        said = self.at - 1
        self.assertEqual(self.now().yes["sam"].look_by, said + DAY)
        self.at = said + 10 * DAY
        self.says("alex", "sam", again=True)                    # opened, and nothing new
        self.assertEqual(self.now().yes["alex"].look_by, self.at + 30 * DAY)
        self.at = said + 15 * DAY
        self.assertEqual(self.seen()["alex"], {"alex", "sam"})
        self.at += 1
        self.assertEqual(self.seen(), {"alex": {"alex"}})
        self.at = said + 10 * DAY + 44 * DAY + 60
        self.assertEqual(self.seen(), {})

    def test_the_reminder_never_adds_anything(self):
        self.says("sam", "alex")
        self.refused("changed", "sam", "alex", "kim", again=True)
        self.says("sam", again=True)                            # less is fine
        self.refused("changed", "sam", "alex", again=True)
        self.says("sam", share=False)
        self.refused("changed", "sam", again=True)
        self.refused("changed", "robin", again=True)
        self.assertFalse(self.now().yes["sam"].share)


# ---- what ends one -----------------------------------------------------------------------------------------------

class WhatEndsOne(MapCase):
    def setUp(self):
        super().setUp()
        self.all_on()
        for who in ("sam", "alex", "kim", "robin", "drew"):
            self.is_at(who)

    def kept(self, who):
        return sharing.kept(who).exists()

    def ended(self, who):
        now = self.now()
        self.assertIsNone(now.yes[who])
        self.assertFalse(self.kept(who), who)
        self.assertEqual([w for w in EVERYBODY if now.sees(w, who)], [])

    def test_the_phone_is_taken_off(self):
        self.assertTrue(self.kept("alex"))
        devices.remove(self.phones["alex"].id)
        self.ended("alex")
        self.phones["alex"].paired("alex-phone")                # and paired again, it's a new question
        self.ended("alex")
        self.assertTrue(self.now().card(self.phone("alex")))

    def test_the_owner_says_a_child_isnt_to_have_a_phone(self):
        hh.answer("robin", own_phone=False)
        self.assertEqual([w for w in EVERYBODY if self.now().sees(w, "robin")], [])
        location.tidy(self.at)
        self.ended("robin")
        self.assertTrue(self.kept("drew"))

    def test_the_list_is_started_over(self):
        devices.start_over()
        for who in ("sam", "alex", "robin"):
            self.ended(who)

    def test_deleting_that_goes_wrong_never_keeps_a_phone_on(self):
        with mock.patch.object(sharing, "tidy", side_effect=OSError("made up")), mock.patch.object(devices, "log") as said:
            self.assertTrue(devices.remove(self.phones["alex"].id))
        self.assertNotIn("alex", " ".join(str(c) for c in said.call_args_list).lower().replace("alex's test phone", ""))
        self.assertNotIn("alex", self.seen())
        location.tidy(self.at)
        self.ended("alex")

    def test_what_they_are_changes_and_changes_back(self):
        for tier in ("kid", "adult"):
            self.change(lambda d: d["people"]["alex"].update(tier=tier))
            sharing.tidy(self.at)
            self.ended("alex")
        self.assertIsNone(self.now().card(self.phone("alex")))

    def test_the_owner_stops_it(self):
        sharing.end("alex")
        self.ended("alex")
        self.says("alex", "sam")
        sharing.answer(offered=["kim"])
        self.ended("alex")
        sharing.answer(children={"robin": {"on": False}})
        self.ended("robin")
        location.add_place(self.phone("sam"), "The raft", *HERE, at=self.at)
        location.add_place(self.phone("sam"), "The buoy", *FAR, at=self.at)
        sharing.answer(on=False)
        for who in ("sam", "kim", "drew"):
            self.ended(who)
        self.assertEqual({p.name for p in sharing.folder().iterdir() if p.is_file()}, {"house.json", "location.lock"})
        self.assertFalse((sharing.folder() / "keep").exists())
        sharing.answer(on=True)
        self.assertEqual(self.seen(), {})                       # everybody's asked again

    def test_somebody_leaves_the_house(self):
        self.change(lambda d: (d["people"].pop("alex"), d["lines"].pop("alex-phone")))
        sharing.tidy(self.at)
        self.assertFalse(self.kept("alex"))
        self.assertFalse((sharing.folder() / "people" / "alex.json").exists())

    def test_they_stop(self):
        self.assertTrue(sharing.stop(self.phone("alex")))
        self.ended("alex")
        self.says("kim", "sam")
        self.is_at("kim")
        self.assertTrue(sharing.stop(self.phone("kim"), forget=False))
        self.assertEqual([w for w in EVERYBODY if self.now().sees(w, "kim")], [])
        location.tidy(self.at + DAY)
        self.assertTrue(self.kept("kim"))                       # it runs out by itself
        location.tidy(self.at + 3 * DAY + 1)
        self.assertFalse(self.kept("kim"))

    def test_what_was_left_to_run_out_isnt_for_a_new_yes(self):
        sharing.stop(self.phone("alex"), forget=False)
        self.assertTrue(self.kept("alex"))
        self.says("alex", "sam")
        self.assertFalse(self.kept("alex"))
        self.assertIsNone(self.dot("sam", "alex"))
        self.is_at("alex", FAR)
        self.says("alex", "sam", "kim")                         # while it goes on, it goes on
        self.assertTrue(self.dot("sam", "alex"))

    def test_they_stop_with_one_person(self):
        self.assertTrue(sharing.stop(self.phone("alex"), "sam"))
        self.assertNotIn("sam", self.seen()["alex"])
        self.assertNotIn("alex", self.seen()["sam"])
        self.assertIn("alex", self.seen()["kim"])
        self.assertTrue(self.kept("alex"))
        self.refused("changed", "alex", "sam", again=True)      # opening the reminder doesn't bring it back
        self.says("alex", "sam")
        self.assertIn("alex", self.seen()["sam"])
        with self.assertRaises(ValueError):
            sharing.stop(self.phone("alex"), "../sam")

    def test_any_of_their_phones_can_stop_it(self):
        self.assertTrue(sharing.stop(self.phone(self.another("alex"))))
        self.ended("alex")

    def test_a_phone_that_was_taken_off_stops_nothing(self):
        second = self.another("alex")
        was = self.phone(second)
        devices.remove(second.id)
        for did in (sharing.stop(was), sharing.stop_child(was, "robin"), sharing.is_an_adult(was)):
            self.assertFalse(did)
        self.assertTrue(self.kept("alex") and self.kept("robin"))

    def test_a_child_cant_stop_it_but_their_grown_ups_can(self):
        self.assertFalse(sharing.stop(self.phone("robin")))
        self.assertFalse(sharing.stop_child(self.phone("kim"), "robin"))
        self.assertFalse(sharing.stop_child(self.phone("robin"), "robin"))
        self.assertFalse(sharing.stop_child(self.phone("sam"), "alex"))
        self.assertTrue(self.kept("robin"))
        self.assertTrue(sharing.stop_child(self.phone("alex"), "robin"))
        self.ended("robin")
        self.assertIsNone(self.now().card(self.phone("robin")))
        self.assertEqual(sharing.answer(children={"robin": {"may_look": True}}), {})
        self.ended("robin")
        self.assertEqual(sharing.answer(children={"robin": {"on": True}}), {"robin": "alex"})     # so they can be told
        self.assertTrue(self.now().card(self.phone("robin")))

    def test_somebody_who_says_they_are_grown(self):
        self.assertFalse(sharing.is_an_adult(self.phone("alex")))
        self.assertTrue(sharing.is_an_adult(self.phone("robin")))
        self.ended("robin")
        self.assertEqual(sharing.answer(children={"robin": {"on": True}}), {})
        self.assertIsNone(self.now().card(self.phone("robin")))                       # the owner can't put it back
        self.change(lambda d: d["people"]["robin"].update(tier="adult"))
        sharing.answer(offered=["robin"])
        self.phones["robin"] = self.another("robin")                                    # the old one stopped with what they were
        self.says("robin")                                                              # their own yes can
        self.assertTrue(self.now().shares("robin"))
        self.change(lambda d: d["people"]["robin"].update(tier="kid"))
        sharing.answer(children={"robin": {"on": True}})
        self.assertFalse(self.now().may_be_on(self.now().home.people["robin"]))         # and what they said stands

    def test_the_yes_moves_to_another_phone(self):
        new = self.another("alex")
        self.refused("another phone", new)
        sharing.stop(self.phone("alex"))
        self.at += 1
        self.says(new, "sam", "kim")
        self.assertNotIn("alex", self.seen()["sam"])            # Sam ticked the one on the old phone
        self.assertNotIn("sam", self.seen()["alex"])
        self.says("sam", "alex", "robin")
        self.assertIn("alex", self.seen()["sam"])

    def test_something_damaged_shows_nobody_and_ends_nothing(self):
        for f in (hh.path(), devices.path(), sharing.folder() / "house.json"):
            was = f.read_bytes()
            f.write_text("{oops")
            location.tidy(self.at)
            self.assertEqual(self.seen(), {}, f)
            self.assertIsNone(location.view(devices.Phone(self.phones["sam"].id, "", "sam-phone", "sam", "owner", "", "", 0, 0), self.at))
            f.write_bytes(was)
            self.assertIn("alex", self.seen()["sam"], f.name)
            self.assertTrue(self.kept("alex"))

    def test_a_file_that_cant_be_read_for_a_moment(self):
        """Read once each time, so that never looks like every phone taken off."""
        for where, name in ((devices, "_read"), (hh, "load")):
            real, asked = getattr(where, name), []

            def flaky(*a, **kw):
                asked.append(1)
                if len(asked) > 1:
                    raise devices.Damaged("made up") if where is devices else OSError("made up")
                return real(*a, **kw)
            with mock.patch.object(where, name, flaky):
                now = self.now()
            self.assertTrue(now.yes["alex"] and now.yes["robin"], name)
            self.assertEqual(len(asked), 1, name)

    def test_one_persons_damaged_record(self):
        for who in ("alex", "robin"):
            (sharing.folder() / "people" / f"{who}.json").write_text("{oops")
            location.tidy(self.at)
            self.ended(who)
        self.says("alex", "sam")
        self.assertTrue(self.now().shares("alex"))
        self.assertIsNone(self.now().card(self.phone("robin")))
        sharing.answer(children={"robin": {"on": True}})
        self.assertIsNone(self.now().card(self.phone("robin")))                       # they may have said they're grown


# ---- the owner's answers -------------------------------------------------------------------------------------------

class TheOwnersAnswers(MapCase):
    def test_the_folder_is_left_out_of_time_machine_first(self):
        self.tmutil(1)
        with self.assertRaises(sharing.CantTurnOn):
            self.turn_on()
        self.assertFalse(sharing.house().on)
        for goes in (FileNotFoundError(), subprocess.TimeoutExpired("x", 30)):
            with mock.patch.object(sharing.subprocess, "run", side_effect=goes), self.assertRaises(sharing.CantTurnOn):
                self.turn_on()
        self.assertFalse((sharing.folder() / "house.json").exists())
        self.tmutil(0)
        self.turn_on()
        self.assertIn(f"addexclusion {sharing.folder()}", Path(f"{self.tool}.asked").read_text())
        self.assertTrue(sharing.house().on)

    def test_nonsense_changes_nothing(self):
        self.turn_on()
        was = (sharing.folder() / "house.json").read_bytes()
        for wrong in ({"size": "everything"}, {"days": 8}, {"on": "yes"}, {"offered": ["jo"]}, {"offered": ["sam"]}, {"offered": ["pat"]},
                      {"children": {"alex": {"on": True}}}, {"children": {"robin": {"on": 1}}}, {"children": {"robin": {"also": ["jo"]}}},
                      {"children": {"robin": {"also": ["robin"]}}}, {"children": {"pat": {"on": True}}}):
            with self.assertRaises(ValueError, msg=wrong):
                sharing.answer(**wrong)
        self.assertEqual((sharing.folder() / "house.json").read_bytes(), was)

    def test_an_answer_is_about_who_they_were(self):
        self.all_on()
        self.change(lambda d: d["people"]["robin"].update(tier="adult"))
        self.change(lambda d: d["people"]["robin"].update(tier="kid"))
        self.assertFalse(self.now().may_be_on(self.now().home.people["robin"]))
        sharing.answer(children={"robin": {"may_look": True}})
        self.assertFalse(self.now().child(self.now().home.people["robin"]).on)          # the rest isn't brought along

    def test_only_this_user_can_open_the_files(self):
        self.all_on()
        self.is_at("sam")
        for f in (sharing.folder(), *sharing.folder().rglob("*")):
            self.assertEqual(stat.S_IMODE(f.stat().st_mode) & 0o077, 0, f)
        os.chmod(sharing.folder() / "house.json", 0o666)
        self.assertEqual(self.seen(), {})


# ---- where they are -------------------------------------------------------------------------------------------------

class WhereTheyAre(MapCase):
    def setUp(self):
        super().setUp()
        self.turn_on()
        self.says("sam", "alex")
        self.says("alex", "sam")

    def spot(self, who="sam"):
        return json.loads((sharing.kept(who) / "spot.json").read_text())

    def test_a_dot(self):
        self.assertEqual(self.is_at("sam", battery=80, charging=True), {"do": "go", "size": "where", "places": []})
        got = self.dot("alex", "sam")
        self.assertEqual((got["lat"], got["lon"], got["battery"], got["charging"], got["old"], got["place"]), (*HERE, 80, True, False, ""))
        self.assertNotIn("speed", got)
        view = location.view(self.phone("alex"), self.at)
        self.assertEqual({p["id"]: p["dot"] is not None for p in view["people"]},
                         {"sam": True, "alex": False, "kim": False, "robin": False, "drew": False})        # and no guest
        self.assertEqual([p["id"] for p in view["people"] if p["me"]], ["alex"])

    def test_not_sharing_looks_the_same_as_not_sharing_with_you(self):
        self.says("kim", "sam")
        self.is_at("kim")
        people = {p["id"]: p for p in location.view(self.phone("alex"), self.at)["people"]}
        self.assertEqual({**people["kim"], "id": "", "name": ""}, {**people["drew"], "id": "", "name": ""})

    def test_nothing_from_before_their_yes(self):
        self.is_at("sam", FAR, self.at - 10)
        self.assertFalse(sharing.kept("sam").exists())
        began = self.now().yes["sam"].at
        self.at += HOUR
        self.says("sam", "alex", again=True)
        self.is_at("sam", FAR, began + 60)                      # said since they began, and only just sent
        self.assertEqual(self.spot()["at"], began + 60)

    def test_what_was_half_written_when_the_power_went(self):
        self.is_at("sam")
        for stray in (sharing.kept("sam") / ".spot.json.abc123", sharing.folder() / ".places.json.abc123"):
            stray.write_text(json.dumps(HERE))
            location.tidy(self.at)
            self.assertFalse(stray.exists())
        self.assertTrue(self.spot())

    def test_only_the_newest_is_kept(self):
        self.at += 2 * HOUR
        self.is_at("sam", FAR, self.at - HOUR)
        self.is_at("sam", HERE)
        for spot, at in ((FAR, self.at - HOUR), (FAR, self.at - 5), (HERE, self.at)):
            self.is_at("sam", spot, at)
        self.assertEqual((self.spot()["lat"], self.spot()["at"]), (HERE[0], self.at))
        self.assertEqual([p.name for p in sharing.kept("sam").iterdir()], ["spot.json"])
        self.assertNotIn(str(FAR[0]), (sharing.kept("sam") / "spot.json").read_text())
        self.assertEqual(self.dot("alex", "sam")["since"], self.at)

    def test_since_when(self):
        start = self.at
        self.is_at("sam")
        self.at += HOUR
        self.is_at("sam", NEAR)
        self.assertEqual((self.dot("alex", "sam")["since"], self.dot("alex", "sam")["at"]), (start, self.at))
        self.at += HOUR
        self.is_at("sam", FAR)
        self.assertEqual(self.dot("alex", "sam")["since"], self.at)

    def test_still_here(self):
        self.is_at("sam", battery=50)
        was = self.at
        self.at += 20 * MINUTE
        location.report(self.phone("sam"), [{"at": self.at, "battery": 40}], self.at)
        got = self.dot("alex", "sam")
        self.assertEqual((got["at"], got["heard"], got["battery"]), (was, self.at, 40))
        location.report(self.phone("sam"), [{"at": self.at - 5, "battery": 90}], self.at)
        self.assertEqual(self.dot("alex", "sam")["battery"], 40)

    def test_what_makes_no_sense_is_left_out(self):
        nan, inf = float("nan"), float("inf")
        good = {"at": self.at, "lat": 1, "lon": 1, "acc": 5}
        for wrong in ({"at": self.at - DAY - 1}, {"at": self.at + 301}, {"at": nan}, {"at": None}, {"at": True}, {"lat": 91}, {"lat": nan},
                      {"lat": "1"}, {"lon": inf}, {"lon": None}, {"acc": -1}, {"acc": nan}, {"acc": None}):
            self.assertEqual(location.report(self.phone("sam"), [{**good, **wrong}], self.at)["do"], "go")
            self.assertFalse(sharing.kept("sam").exists(), wrong)
        location.report(self.phone("sam"), [None, 3, "x", [], {}, {"at": self.at}], self.at)
        self.assertFalse(sharing.kept("sam").exists())
        location.report(self.phone("sam"), [{**good, "at": self.at + 60, "battery": nan, "note": "x", "place": "x"}], self.at)
        self.assertEqual((self.spot()["at"], self.spot()["precise"], self.spot()["place"]), (self.at, False, ""))
        self.assertNotIn("note", self.spot())
        for wrong in (None, {}, "x", [good] * 201):
            with self.assertRaises(ValueError):
                location.report(self.phone("sam"), wrong, self.at)

    def test_only_from_the_phone_that_said_yes(self):
        second = self.another("sam")
        self.assertEqual(self.is_at(second), {"do": "stop"})
        self.assertFalse(sharing.kept("sam").exists())
        house = sharing.folder() / "house.json"
        was = house.read_bytes()
        house.write_text("{oops")
        self.assertEqual(self.is_at("sam"), {"do": "not_now"})                # it keeps what it has, for later
        house.write_bytes(was)
        self.assertEqual(self.is_at("sam")["do"], "go")

    def test_speed_only_when_the_house_shares_drives(self):
        self.is_at("sam", speed=20, car=True)
        self.assertNotIn("speed", self.spot())
        self.turn_on(size="drives")
        self.at += 1
        self.is_at("sam", speed=20, car=True)
        self.assertNotIn("speed", self.spot())                                # it isn't what they said yes to
        self.says("sam", "alex")
        self.is_at("sam", speed=20, car=True)
        self.assertEqual((self.spot()["speed"], self.spot()["car"]), (20, True))
        self.assertNotIn("speed", self.dot("alex", "sam"))                    # nor what Alex did
        self.says("alex", "sam")
        self.assertEqual((self.dot("alex", "sam")["speed"], self.dot("alex", "sam")["car"]), (20, True))
        self.at += 4 * MINUTE
        self.assertNotIn("speed", self.dot("alex", "sam"))

    def test_how_old_a_dot_is(self):
        self.is_at("sam")
        self.at += 30 * MINUTE
        self.assertFalse(self.dot("alex", "sam")["old"])
        self.at += 1
        self.assertTrue(self.dot("alex", "sam")["old"])
        location.add_place(self.phone("sam"), "The raft", *HERE, at=self.at)
        self.at += 5 * HOUR
        self.assertEqual((self.dot("alex", "sam")["old"], self.dot("alex", "sam")["place"]), (False, "The raft"))      # quiet is no news there
        self.at += 3 * DAY
        self.assertIsNone(self.dot("alex", "sam"))
        location.tidy(self.at)
        self.assertFalse(sharing.kept("sam").exists())

    def test_a_spot_that_cant_be_read_is_deleted(self):
        self.is_at("sam")
        for wrong in ("{oops", "[]", '{"at": 1}'):
            (sharing.kept("sam") / "spot.json").write_text(wrong)
            self.assertIsNone(self.dot("alex", "sam"))
            location.tidy(self.at)
            self.assertFalse(sharing.kept("sam").exists())
            self.is_at("sam")

    def test_tidying_with_no_map_makes_nothing(self):
        shutil.rmtree(sharing.folder())
        location.tidy()
        self.assertFalse(sharing.folder().exists())

    def test_old_spots_go_even_when_something_else_is_damaged(self):
        self.is_at("sam")
        (sharing.folder() / "house.json").write_text("{oops")
        location.tidy(self.at + 3 * DAY + 1)
        self.assertFalse(sharing.kept("sam").exists())


class Places(MapCase):
    def setUp(self):
        super().setUp()
        self.all_on()

    def add(self, who, name, spot=HERE, **more):
        location.add_place(self.phone(who), name, *spot, at=self.at, **more)

    def names(self, who="sam"):
        return [(p["name"], p["mine"]) for p in location.view(self.phone(who), self.at)["places"]]

    def test_who_can_change_them(self):
        self.add("alex", "The raft")
        self.add("sam", "The buoy", FAR)
        self.assertEqual(self.names("alex"), [("The raft", True), ("The buoy", False)])
        self.assertEqual(self.names("robin"), [("The raft", False), ("The buoy", False)])
        for who in ("robin", "drew", "jo"):
            with self.assertRaisesRegex(sharing.No, "not offered"):
                self.add(who, "Mine")
        with self.assertRaisesRegex(sharing.No, "not offered"):
            self.add(self.another("alex"), "Mine")                            # a phone nobody approved
        raft, buoy = (p["id"] for p in json.loads((sharing.folder() / "places.json").read_text()))
        with self.assertRaisesRegex(sharing.No, "not yours"):
            location.drop_place(self.phone("kim"), raft, self.at)
        location.drop_place(self.phone("sam"), raft, self.at)
        location.drop_place(self.phone("sam"), "no such one", self.at)
        self.assertEqual(self.names(), [("The buoy", True)])
        self.assertEqual(self.is_at("alex")["places"], [{"id": buoy, "lat": FAR[0], "lon": FAR[1], "radius": 150}])       # no names

    def test_what_one_can_be(self):
        self.add("sam", "  The <b>raft</b>\n&  Co. ")
        self.assertEqual(self.names(), [("The b raft b & Co.", True)])
        self.add("sam", "x" * 500)
        self.assertEqual(self.names()[1][0], "x" * 40)
        for wrong in (("", *HERE), (None, *HERE), ("<>", *HERE), ("A", 91, 0), ("A", None, 0), ("A", 0, float("nan")),
                      ("A", *HERE, 20), ("A", *HERE, 5000)):
            with self.assertRaisesRegex(sharing.No, "made no sense"):
                location.add_place(self.phone("sam"), *wrong, at=self.at)
        with self.assertRaisesRegex(sharing.No, "same name"):
            self.add("sam", "X" * 40)
        for n in range(8):
            self.add("sam", f"Place {n}")
        with self.assertRaisesRegex(sharing.No, "full"):
            self.add("sam", "One more")

    def test_at_one(self):
        self.add("sam", "The raft", radius=100)
        at = lambda metres: (HERE[0] + metres / 111_195, HERE[1])             # noqa: E731
        for metres, place in ((90, "The raft"), (190, "The raft"), (210, ""), (190, ""), (90, "The raft")):       # in, then drifting, then gone
            self.at += 1
            self.is_at("sam", at(metres))
            self.assertEqual(self.dot("alex", "sam")["place"], place, metres)
        since = self.dot("alex", "sam")["since"]
        for spot, acc in ((HERE, 201), (at(700), 900)):          # a vague one doesn't say they left
            self.at += 1
            self.is_at("sam", spot, acc=acc)
            self.assertEqual((self.dot("alex", "sam")["place"], self.dot("alex", "sam")["since"]), ("The raft", since), acc)
        for spot, vague in ((at(700), {"acc": 400}), (HERE, {"acc": 201}), (HERE, {"precise": False}), (HERE, {"acc": 1001})):
            self.at += 1                                         # nor that they came
            self.is_at("sam", spot, **vague)
            self.assertEqual(self.dot("alex", "sam")["place"], "", vague)

    def test_the_list_lost_is_never_taken_for_empty(self):
        self.add("sam", "The raft")
        self.is_at("sam")
        for f in (sharing.folder() / "places.json", *(sharing.folder() / "keep").rglob("*")):
            if f.is_file():
                f.write_text("{oops")
        for do in (lambda: self.add("sam", "Another"), lambda: location.drop_place(self.phone("sam"), "x", self.at)):
            with self.assertRaises(OSError):
                do()
        self.at += 1
        self.assertNotIn("places", self.is_at("sam", FAR))
        self.assertEqual(self.dot("alex", "sam")["lat"], FAR[0])               # where they are goes on without them
        told = []
        with mock.patch.object(reminders.alerts, "owner", lambda title, text, **k: told.append(text) or {}):
            reminders.tell_list_trouble()
            reminders.tell_list_trouble(time.time() + 2 * DAY)
        self.assertEqual(len(told), 1)
        self.assertIn("The family map's list of saved places can't be read", told[0])


if __name__ == "__main__":
    unittest.main()
