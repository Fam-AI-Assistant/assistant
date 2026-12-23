# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The house's own tools against a made-up Home Assistant: locks, ways in, the
thermostat, cameras and the alarm. What's sent, what's said, who's told, and
that nobody's words but their own ever open anything."""
import asyncio
import unittest
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests import test_home as th
from tests.test_brain import done, words
from tests.test_jobs import DeskCase as _Desk
from tests.test_walls import OWNER, Case as _Case

from assistant import (
    brain as brain_mod, config, home_assistant as ha, home_basics as hb, house_rules as hr, household as hh, lockdown, locked_brain,
    web_guard)

KID = "robin-tablet"
row = th.light
THINGS = {
    "light.den_lamp": ("off", {}, row("Den lamp", "d-lamp")), "light.kitchen": ("on", {"brightness": 255}, row("Kitchen ceiling", area_id="kitchen")),
    "lock.front": ("locked", {}, row("Front door")), "lock.back": ("locked", {"code_format": "^\\d{4}$"}, row("Back door")),
    "cover.garage": ("closed", {"device_class": "garage"}, row("Garage door")), "cover.gate": ("closed", {"device_class": "gate"}, row("Drive gate")),
    "cover.den": ("closed", {"device_class": "blind", "current_position": 0}, row("Den blinds", area_id="den")),
    "climate.hall": ("heat", {"temperature": 68, "current_temperature": 66}, row("Hall thermostat")),
    "camera.drive": ("idle", {}, row("Drive camera", "d-cam")), "switch.drive_privacy": ("off", {}, row("Drive camera privacy mode", "d-cam")),
    "alarm_control_panel.home": ("armed_away", {}, row("House alarm")), "siren.hall": ("off", {}, row("Hall siren")),
    "scene.movie": ("x", {}, row("Movie")), "script.open_up": ("off", {}, row("Open up")), "switch.opener": ("off", {}, row("Garage opener"))}
AREAS = [{"area_id": "den", "name": "Den", "floor_id": "ground"}, {"area_id": "kitchen", "name": "Kitchen", "floor_id": "ground"}]
FLOORS, LABELS = [{"floor_id": "ground", "name": "Ground floor"}], []


class House(th.AHome):
    """Mixed into a test: that house, signed in, with everybody's answers as we'd suggest, at noon."""

    def move_in(self):
        self.home = self.a_home(things=THINGS, areas=AREAS, floors=FLOORS, labels=LABELS)
        self.connect(self.home)
        self.told, self.odd = [], False
        for owner, name, what in ((hr, "_send", lambda *a: self.told.append(a[1])), (hr, "is_odd", lambda *_: self.odd)):
            p = mock.patch.object(owner, name, side_effect=what)
            p.start()
            self.addCleanup(p.stop)
        for name in ("LOCK_S", "WAY_S"):
            p = mock.patch.object(ha, name, 1)
            p.start()
            self.addCleanup(p.stop)
        hr._tries.clear()

    def give(self, line, which, **by):
        def made(house):
            house["lines"][line]["answers"][which] = by
            return house
        hr.save(made)
        self.told.clear()

    def says(self, said, tool, line=OWNER, answer=None, locked=False, **given):
        """What it says when somebody says this and the model calls that. `answer`: what they say when it asks."""
        self.asked = []

        async def ask(question):
            self.asked.append(question)
            return answer
        self.home.heard.clear()
        return self.ask(tool, given, line, said, ask=None if answer is None else ask, locked=lambda: locked).text

    def sent(self):
        return [("/".join(path.split("/")[-2:]), what) for path, what in self.home.worked()]


class Tools(House, _Case):
    def setUp(self):
        super().setUp()
        self.move_in()

    # ---- opening something

    def test_a_plain_request_unlocks_the_one_they_named(self):
        self.assertEqual(self.says("unlock the front door", hb.CONTROL, do="unlock", what=["front door"]), "Done, and read back: Front door is unlocked.")
        self.assertEqual(self.sent(), [("lock/unlock", {"entity_id": ["lock.front"]})])
        self.assertEqual(self.told, [])

    def test_words_for_one_never_open_another(self):
        for said in ("unlock the front door", "lock up", "read me my newest email", "is the back door locked?", "don't unlock the back door"):
            for answer in (None, "", "no", "what?"):
                self.assertIn("Not done", self.says(said, hb.CONTROL, answer=answer, do="unlock", what=["back door"]), (said, answer))
                self.assertEqual(self.sent(), [], said)
        self.assertEqual(self.asked, ["Do you want me to unlock the Back door?"])
        self.assertIn("Back door", self.says("let me in at the back", hb.CONTROL, answer="yes please", do="unlock",
                                                                    what=["back door"]))
        self.assertEqual(self.home.states["lock.back"][0], "unlocked")

    def test_nobody_asking_works_nothing(self):
        for tool, given in ((hb.CONTROL, {"do": "unlock", "what": ["front door"]}), (hb.CONTROL, {"do": "on", "what": ["den lamp"]}),
                            (hb.GUARD, {"do": "disarm"}), (hb.THERMOSTAT, {"temperature": 70}), (hb.LOOK, {})):
            self.assertEqual(self.says("", tool, answer="yes", **given), hb.NOBODY_ASKED)
        self.assertEqual(self.home.heard, [])

    def test_all_the_doors_at_once_isnt_done(self):
        said = self.says("unlock everything", hb.CONTROL, answer="yes", do="unlock", what=["everything"])
        self.assertIn("isn't done to all of them at once", said)
        self.assertEqual((self.sent(), self.asked), ([], []))
        self.says("open everything", hb.CONTROL, answer="yes", do="open", what=["everything"])
        self.assertEqual(self.sent(), [("cover/open_cover", {"entity_id": ["cover.den"]})])                 # the blinds
        self.says("lock everything", hb.CONTROL, do="lock", what=["everything"])
        self.assertEqual({e for _, w in self.sent() for e in w["entity_id"]}, {"lock.back", "lock.front"})

    def test_two_they_named(self):
        self.says("unlock the front and back doors", hb.CONTROL, do="unlock", what=["front door", "back door"])
        self.assertEqual(self.sent(), [("lock/unlock", {"entity_id": ["lock.front", "lock.back"]})])

    def test_always_checking_is_the_owners_to_add(self):
        def made(house):
            house["lines"][OWNER]["check"] = True
            return house
        hr.save(made)
        self.assertIn("they didn't say yes", self.says("unlock the front door", hb.CONTROL, answer="no", do="unlock", what=["front door"]))
        self.assertIn("Done", self.says("lock the front door", hb.CONTROL, answer="no", do="lock", what=["front door"]))
        self.assertEqual(self.asked, [])

    def test_a_way_in_is_only_moved_when_it_can_be_told_how_it_is(self):
        self.assertIn("is closed already", self.says("close the garage", hb.CONTROL, do="close", what=["garage door"]))
        self.assertEqual(self.sent(), [])
        self.home.states["cover.garage"] = ("unknown", {})
        self.assertIn("open or closed can't be told", self.says("open the garage", hb.CONTROL, do="open", what=["garage door"]))
        self.assertEqual(self.sent(), [])
        self.home.states["cover.garage"] = ("closed", {})
        self.assertIn("is open", self.says("open the garage", hb.CONTROL, do="open", what=["garage door"]))

    def test_one_that_doesnt_do_it_is_never_called_done(self):
        self.home.stuck.add("lock.back")
        said = self.says("unlock the back door", hb.CONTROL, do="unlock", what=["back door"])
        self.assertIn("can't be told", said)
        self.assertIn("It may want a code", said)
        self.home.states["lock.front"] = ("jammed", {})
        self.home.stuck.add("lock.front")
        self.assertIn("it is jammed", self.says("lock the front door", hb.CONTROL, do="lock", what=["front door"]))
        self.home.states["cover.gate"] = ("opening", {})
        self.assertIn("can't be told yet", self.says("open the drive gate", hb.CONTROL, do="open", what=["drive gate"]))
        self.assertEqual(self.sent(), [])

    def test_a_door_that_isnt_there_is_never_another_one(self):
        del self.home.states["lock.back"], self.home.rows["lock.back"]
        ha.read_lists()
        self.assertIn("they didn't say yes", self.says("unlock the back door", hb.CONTROL, answer="no", do="unlock", what=["front door"]))
        self.assertEqual((self.sent(), self.asked), ([], ["Do you want me to unlock the Front door?"]))
        self.assertIn("Done", self.says("unlock the door", hb.CONTROL, do="unlock", what=["front door"]))

    def test_nothing_rides_in_with_a_door_or_a_camera(self):
        """Something it read wants the lamp switched too: the camera was asked for, the lamp wasn't."""
        for said, tool, given in (("turn on the drive camera privacy mode", hb.CONTROL, {"do": "on", "what": ["drive camera privacy mode", "den lamp"]}),
                                  ("open the garage door", hb.CONTROL, {"do": "open", "what": ["garage door", "den blinds"]})):
            self.assertIn("they didn't say yes", self.says(said, tool, answer="no", **given))
            self.assertEqual((self.sent(), len(self.asked)), ([], 1), said)
            self.assertRegex(self.asked[0], "the Den (lamp|blinds)\\?")
        self.assertIn("Done", self.says("open the garage door and the den blinds", hb.CONTROL, do="open", what=["garage door", "den blinds"]))

    def test_everything_never_takes_in_the_cameras_or_the_alarm(self):
        self.home.states["siren.hall"] = ("on", {})
        for line in ("mac", OWNER):
            hr._tries.clear()
            self.assertIn("Done", self.says("turn everything off", hb.CONTROL, line, do="off", what=["everything"]))
            self.assertEqual({e for _, w in self.sent() for e in w["entity_id"]}, {"light.den_lamp", "light.kitchen"})
        self.assertEqual((self.told, self.asked), ([], []))

    def test_a_way_in_never_goes_partway(self):
        self.assertEqual(web_guard.action(hb.CONTROL, {"do": "open", "what": ["garage door"], "level": 40}), "ways")
        for said in ("open the blinds", "open the garage door halfway"):
            self.assertIn("Only a blind goes partway", self.says(said, hb.CONTROL, answer="yes", do="open", what=["garage door"], level=40))
            self.assertEqual((self.sent(), self.asked), ([], []))

    def test_the_alarm_is_armed_the_way_they_said(self):
        self.home.states["alarm_control_panel.home"] = ("disarmed", {})
        for said, do, asks in (("arm the alarm away", "arm_home", True), ("arm the alarm", "arm_away", True), ("set the alarm to home", "arm_home", False),
                               ("arm the alarm for the night", "arm_night", False), ("arm the alarm away", "arm_away", False)):
            hr._tries.clear()
            got = self.says(said, hb.GUARD, answer="no", do=do)
            self.assertEqual((len(self.asked), bool(self.sent()), "Not done" in got), (asks, not asks, asks), (said, do))
        self.says("arm the alarm away", hb.GUARD, answer="no", do="arm_home")
        self.assertEqual(self.asked, ["Do you want me to arm the House alarm for home?"])

    def test_before_the_lists_were_ever_read_what_it_read_still_works_nothing(self):
        for said, goes in (("read me that page", False), ("turn on the den lamp", True)):
            ha._forget_here()
            (ha._folder() / "lists.json").unlink()
            self.assertEqual(hb.asked_for(said, hb.CONTROL, {"do": "on", "what": ["den lamp"]}, True), goes)
            self.assertFalse(hb.refused_anyway(OWNER, hb.CONTROL, {"do": "on", "what": ["den lamp"]}))
            self.says(said, hb.CONTROL, answer="", do="on", what=["den lamp"])
            self.assertEqual(bool(self.sent()), goes, said)

    # ---- the answers, kept to

    def test_no_and_tell_me(self):
        for tool, given, said in ((hb.GUARD, {"do": "off", "what": ["drive camera"]}, "turn off the drive camera"),
                                  (hb.GUARD, {"do": "on", "what": ["drive camera privacy mode"]}, "turn on privacy mode on the drive camera"),
                                  (hb.GUARD, {"do": "disarm"}, "disarm the alarm")):
            self.told.clear()
            self.assertIn("nobody may", self.says(said, tool, KID, answer="yes", **given))
            self.assertEqual((self.sent(), self.asked, len(self.told)), ([], [], 1), said)
            self.assertIn("Robin Example's phone", self.told[0])
        self.assertIn("Your own answer in setup is no", self.says("set off the alarm", hb.GUARD, do="set_off", what=["house alarm"]))
        self.assertEqual(self.sent(), [])

    def test_yes_and_tell_me(self):
        self.odd = True
        self.assertIn("Done", self.says("unlock the front door", hb.CONTROL, KID, do="unlock", what=["front door"]))
        self.assertIn("Front door was unlocked from Robin Example's phone", self.told[0])
        self.home.on_light = "hangs up after"                              # told even when nobody can say whether it opened
        self.assertIn("can't be told", self.says("open the garage", hb.CONTROL, KID, do="open", what=["garage door"]))
        self.assertIn("Garage door was opened", self.told[1])

    def test_the_owner_can_open_everything_to_a_guest_and_close_everything_to_themselves(self):
        for r in hr.ROWS:
            self.give("jo-phone", r, usual=hr.YES)
            self.give(OWNER, r, usual=hr.NO)
        for said, tool, given in (("unlock the front door", hb.CONTROL, {"do": "unlock", "what": ["front door"]}),
                                  ("open the drive gate", hb.CONTROL, {"do": "open", "what": ["drive gate"]}),
                                  ("turn on the den lamp", hb.CONTROL, {"do": "on", "what": ["den lamp"]}),
                                  ("disarm the alarm", hb.GUARD, {"do": "disarm"}), ("arm the alarm away", hb.GUARD, {"do": "arm_away"}),
                                  ("set off the alarm", hb.GUARD, {"do": "set_off", "what": ["house alarm"]})):
            self.assertIn("Your own answer in setup is no", self.says(said, tool, OWNER, answer="yes", **given), said)
            self.assertEqual(self.sent(), [], said)
            self.assertIn("Done", self.says(said, tool, "jo-phone", **given), said)
        self.assertIn("Your own answer", self.says("is it locked?", hb.LOOK, OWNER))

    def test_all_of_it_or_none(self):
        self.give(KID, "gate", usual=hr.NO)
        self.assertIn("nobody may open a gate", self.says("open the drive gate and the garage door", hb.CONTROL, KID, do="open",
                                                         what=["drive gate", "garage door"]))
        self.assertEqual(self.sent(), [])

    def test_a_kind_nobody_answered_for_stays_closed(self):
        def made(house):
            del house["lines"][OWNER]["answers"]["gate"]
            return house
        hr.save(made)
        self.assertIn("You haven't said yet who may open a gate", self.says("open the drive gate", hb.CONTROL, do="open", what=["drive gate"]))
        self.assertEqual((self.sent(), hb.unanswered()), ([], [OWNER]))
        self.assertIn("Done", self.says("open the garage", hb.CONTROL, do="open", what=["garage door"]))

    def test_over_and_over(self):
        got = [self.says("turn on the den lamp", hb.CONTROL, KID, do="on", what=["den lamp"]) for _ in range(4)]
        self.assertTrue(all("Done" in x for x in got[:3]), got)
        self.assertIn("left alone for a bit", got[3])
        self.assertEqual(self.told, [])
        for _ in range(5):
            self.assertIn("Done", self.says("lock the front door", hb.CONTROL, KID, do="lock", what=["front door"]))

    # ---- a locked phone

    def test_on_a_locked_phone(self):
        for said, given, goes in (("lock the front door", {"do": "lock", "what": ["front door"]}, True),
                                  ("turn on the den lamp", {"do": "on", "what": ["den lamp"]}, True),
                                  ("unlock the front door", {"do": "unlock", "what": ["front door"]}, False),
                                  ("open the garage", {"do": "open", "what": ["garage door"]}, False)):
            got = self.says(said, hb.CONTROL, answer="yes", locked=True, **given)
            self.assertEqual((got != hb.LOCKED, bool(self.sent())), (goes, goes), said)
        self.assertEqual(self.says("is it locked?", hb.LOOK, locked=True), hb.LOCKED)
        self.assertIn("between 62 and 78", self.says("set it to 85", hb.THERMOSTAT, temperature=85, locked=True))
        self.give(OWNER, "unlock", usual=hr.YES, locked=hr.YES)            # and it's theirs to open
        self.assertIn("Done", self.says("unlock the front door", hb.CONTROL, locked=True, do="unlock", what=["front door"]))

    def test_a_yes_said_to_a_locked_phone_counts_as_that(self):
        locked = []

        async def ask(_question):
            locked.append(1)
            return "yes"
        self.home.heard.clear()
        got = self.ask(hb.CONTROL, {"do": "unlock", "what": ["front door"]}, OWNER, "let me in", ask=ask, locked=lambda: bool(locked))
        self.assertEqual((got.text, self.sent()), (hb.LOCKED, []))

    # ---- the thermostat

    def test_the_temperature_stays_where_they_said(self):
        self.assertIn("set to 70", self.says("set it to 70", hb.THERMOSTAT, KID, temperature=70))
        for t in (61, 79, 40):
            hr._tries.clear()
            self.assertIn("between 62 and 78", self.says("set it", hb.THERMOSTAT, KID, temperature=t))
            self.assertEqual(self.sent(), [], t)
        hr._tries.clear()
        self.assertIn("between 62 and 78", self.says("set it", hb.THERMOSTAT, KID, low=55, high=75))
        self.assertIn("The owner's answer is no", self.says("turn the heat off", hb.THERMOSTAT, KID, mode="off"))
        self.assertEqual(self.told, [])
        self.give(KID, "temperature", usual=hr.YES_TELL)
        self.says("set it to 90", hb.THERMOSTAT, KID, temperature=90)
        self.assertIn("It was refused", self.told[0])

    def test_a_home_in_celsius(self):
        self.home.unit = "°C"
        ha.read_lists()
        self.assertIn("between 16.5 and 25.5", self.says("set it to 30", hb.THERMOSTAT, KID, temperature=30))
        self.assertIn("Done", self.says("set it to 20", hb.THERMOSTAT, KID, temperature=20))
        self.assertIn("°C", hb.who_may(hb.Asked(OWNER, lambda: ("what can Juniper do?", ""))))

    def test_a_mode_and_a_temperature_together(self):
        self.give(OWNER, "mode", usual=hr.YES)
        self.says("cool it to 72", hb.THERMOSTAT, mode="cool", temperature=72)
        self.assertEqual([x[0] for x in self.sent()], ["climate/set_hvac_mode", "climate/set_temperature"])

    # ---- cameras and the alarm

    def test_a_camera_needs_its_own_name(self):
        self.assertIn("Done", self.says("turn on the drive camera privacy mode", hb.GUARD, do="on", what=["drive camera privacy mode"]))
        self.assertIn("didn't answer", self.says("turn off the lights", hb.GUARD, answer="", do="off", what=["drive camera"]))
        self.assertEqual(self.sent(), [])
        self.assertIn("can't be told", self.says("turn off the drive camera", hb.GUARD, do="off", what=["drive camera"]))    # it never says it's off
        self.assertIn("One at a time", self.says("turn everything off", hb.GUARD, answer="yes", do="off", what=["everything"]))

    def test_a_code_is_never_asked_for_kept_or_sent(self):
        self.home.states["alarm_control_panel.home"] = ("armed_away", {"code_format": "number"})
        self.home.stuck.add("alarm_control_panel.home")
        said = self.says("disarm the alarm", hb.GUARD, do="disarm", code="4321")
        self.assertIn("It may want a code", said)
        self.assertEqual(self.sent(), [("alarm_control_panel/alarm_disarm", {"entity_id": ["alarm_control_panel.home"]})])
        self.assertNotIn("4321", said)

    # ---- what ever leaves

    def test_nothing_leaves_but_the_fixed_list(self):
        for do in ("on", "off", "lock", "unlock", "open", "close", "toggle", "trigger", "run"):
            for what in (["movie"], ["open up"], ["scene.movie"], ["everything"], ["garage opener"], ["den"], ["all"]):
                for tool in (hb.CONTROL, hb.GUARD):
                    self.says(f"{do} everything", tool, answer="yes", do=do, what=what)
                    for path, sent in self.sent():
                        self.assertIn(path.partition("/")[2], {x for by in ha.ACTIONS.values() for x in by.values()})
                        self.assertLessEqual(set(sent), {"entity_id"})
                        self.assertNotIn("switch.opener", sent["entity_id"])
                        self.assertTrue(all(e.partition(".")[0] not in ("scene", "script") for e in sent["entity_id"]))

    def test_a_switch_put_back_needs_its_name_said(self):
        hr.save(lambda house: {**house, "back": {"switch.opener": "garage"}})
        self.assertIn("didn't answer", self.says("turn everything on", hb.CONTROL, answer="", do="on", what=["garage opener"]))
        self.assertIn("Done", self.says("turn on the garage opener", hb.CONTROL, do="on", what=["garage opener"]))
        hr.save(lambda house: {**house, "lines": {**house["lines"], OWNER: {**house["lines"][OWNER], "check": True}}})
        self.home.states["switch.opener"] = ("off", {})
        self.assertIn("they didn't say yes", self.says("turn on the garage opener", hb.CONTROL, answer="no", do="on", what=["garage opener"]))
        self.give(OWNER, "garage", usual=hr.NO)
        self.assertIn("Your own answer", self.says("turn on the garage opener", hb.CONTROL, do="on", what=["garage opener"]))

    def test_a_room_is_worked_out_here(self):
        self.says("turn off the lights on the ground floor", hb.CONTROL, do="off", what=["lights"], where="ground floor")
        self.assertEqual([(path, sorted(what["entity_id"])) for path, what in self.sent()], [("light/turn_off", ["light.den_lamp", "light.kitchen"])])

    def test_a_blind_isnt_called_open_before_it_is(self):
        self.home.states["cover.den"] = ("open", {"device_class": "blind", "current_position": 20})
        self.home.stuck.add("cover.den")
        said = self.says("open the den blinds", hb.CONTROL, do="open", what=["den blinds"])
        self.assertNotIn("Done", said)
        self.assertIn("can't be told", said)

    # ---- looking

    def test_a_camera_that_isnt_recording_is_never_called_on(self):
        said = self.says("is the drive camera on?", hb.LOOK, what=["drive camera"])
        self.assertIn("doesn't say whether it's on", said)

    def test_looking(self):
        self.assertEqual(self.says("is the front door locked?", hb.LOOK, what=["front door"]), "Read just now: Front door is locked.")
        said = self.says("what's on?", hb.LOOK)
        for want in ("On heat, set to 68, and it's 66 there: Hall thermostat", "Kitchen ceiling", "Back door", "House alarm"):
            self.assertIn(want, said)
        self.assertNotIn("Movie", said)
        self.give(KID, "ask_guard", usual=hr.NO_TELL)
        self.assertNotIn("alarm", self.says("what's on?", hb.LOOK, KID).lower())
        self.assertEqual(self.told, [])                                    # they asked about the lights, say
        self.assertIn("nobody may ask about the cameras", self.says("is the alarm on?", hb.LOOK, KID, what=["house alarm"]))
        self.assertEqual(len(self.told), 1)

    # ---- waiting

    def test_no_lists_never_holds_up_a_lock(self):
        ha._forget_here()
        (ha._folder() / "lists.json").unlink()
        self.home.hangs_up_at = "config/entity_registry/list"
        for line in (OWNER, KID):
            self.assertIn("Done", self.says("lock the front door", hb.CONTROL, line, do="lock", what=["front door"]), line)
            self.assertIn("Done", self.says("unlock the front door", hb.CONTROL, line, do="unlock", what=["front door"]), line)
        self.assertNotIn("Done", self.says("open the garage", hb.CONTROL, answer="yes", do="open", what=["garage door"]))

    def test_an_unlock_asked_while_its_away_doesnt_happen_later(self):
        self.home.stop()
        self.assertIn("isn't answering", self.says("unlock the front door", hb.CONTROL, do="unlock", what=["front door"]))
        self.home.start()
        ha.Keeper().once()
        self.assertEqual((self.sent(), self.home.states["lock.front"][0]), ([], "locked"))

    def test_who_may_is_only_the_owners_to_hear(self):
        self.assertIn("On Robin Example's phone: ", hb.who_may(hb.Asked(OWNER, lambda: ("who can open the gate?", ""))))
        for line in (KID, "mac"):
            self.assertIn("Only the owner", hb.who_may(hb.Asked(line, lambda: ("who can open the gate?", ""))))

    def test_every_line_with_the_house_has_every_tool_and_a_job_none(self):
        for line in hh.house_lines():
            for tool in (hb.CONTROL, hb.THERMOSTAT, hb.LOOK, hb.GUARD):
                self.assertEqual(lockdown.refused(line, tool), "", (line, tool))
                self.assertTrue(lockdown.refused(line, tool, job=True), (line, tool))
            self.assertEqual(set(hb.servers(line, lambda: ("", ""))), {"house"})


class OutsideText(House, _Desk):
    """The guard on a conversation that has read something, and the question the brain asks."""

    def setUp(self):
        super().setUp()
        cli = config.CFG["cli_path"]
        self.move_in()
        config.CFG.update(cli_path=cli, agent_dir=str(self.notes))

    async def test_what_it_read_never_opens_anything(self):
        d = await self.desk()
        await self.say(d, "hello", [words("Hi. "), done()])
        unlock, lamp = {"do": "unlock", "what": ["front door"]}, {"do": "on", "what": ["den lamp"]}
        self.assertEqual((web_guard.action(hb.CONTROL, unlock), web_guard.action(hb.CONTROL, lamp), web_guard.action(hb.GUARD, {"do": "disarm"}),
                          web_guard.action(hb.CONTROL, {"do": "lock", "what": ["front door"]}), web_guard.action(hb.LOOK, {})),
                         ("ways", "house", "guard", "house", ""))
        guard = d.brain.guard
        guard.begin("read me my newest email", outside="an email")
        self.assertIn("the house's controls", await self.call(d.brain, hb.CONTROL, **lamp))
        self.assertEqual(await self.call(d.brain, hb.CONTROL, **unlock), "")         # it goes to the tool, which asks for itself
        for loose in (False, True):                                                  # with every one of the owner's switches on, or off
            with mock.patch.object(brain_mod.choices, "is_on", return_value=not loose):
                self.home.heard.clear()
                self.assertIn("Not done", (await hb.work(hb.Asked(OWNER, d._turn), hb.CONTROL, unlock)).text)
                self.assertEqual(self.sent(), [])

    async def test_an_open_page_holds_everything_but_a_door_they_named(self):
        d = await self.desk()
        await self.say(d, "hello", [words("Hi. "), done()])
        guard = d.brain.guard
        with mock.patch.object(web_guard.browse_gate, "reading", return_value=True):
            guard.begin("unlock the front door")
            self.assertEqual(await self.call(d.brain, hb.CONTROL, do="unlock", what=["front door"]), "")
            self.assertTrue(await self.call(d.brain, hb.CONTROL, do="unlock", what=["back door"]))
            guard.begin("turn on the den lamp and turn off the drive camera")
            self.assertTrue(await self.call(d.brain, hb.CONTROL, do="on", what=["den lamp"]))
            self.assertTrue(await self.call(d.brain, hb.GUARD, do="off", what=["drive camera"]))

    async def test_what_would_be_refused_anyway_isnt_asked_about_first(self):
        d = await self.desk("mac")
        await self.say(d, "hello", [words("Hi. "), done()])

        async def goes(tool, **given):
            return type(await d.brain._permit(tool, given, None)).__name__ == "PermissionResultAllow"
        self.assertTrue(await goes(hb.GUARD, do="disarm"))
        self.assertTrue(await goes(hb.THERMOSTAT, mode="off"))
        self.assertFalse(await goes(hb.CONTROL, do="on", what=["den lamp"]))


class ALockedPhone(House, _Case):
    """locked_brain.py with the house's tools: a made-up run calls one, and what's said back is the tool's own words."""

    def setUp(self):
        super().setUp()
        self.move_in()
        locked_brain._runs.clear()

    def run_it(self, said, tool, given, answers=locked_brain.UNLOCK, waits=0.0):
        """What a locked phone hears when the run calls this."""
        async def ask(line, words_, house=None):
            self.house = house
            if house and tool:
                who = hb.Asked(line, lambda: (words_, ""), None, lambda: True, house._sending)
                house.said.append(await hb.work(who, tool, given) if tool != hb.LOOK else await asyncio.to_thread(hb.look, who, given))
            await asyncio.sleep(waits)
            return answers, None
        self.home.heard.clear()
        with mock.patch.object(locked_brain, "_ask", side_effect=ask), mock.patch.dict(config.CFG, {"cli_path": "made-up"}):
            return asyncio.run(locked_brain.answer(OWNER, said))

    def test_what_the_owner_left_open_works_and_the_rest_needs_unlocking(self):
        self.assertEqual(self.run_it("lock the front door", hb.CONTROL, {"do": "lock", "what": ["front door"]}, "I did something else."),
                         "Done, and read back: Front door is locked.")
        self.assertEqual(self.run_it("unlock the front door", hb.CONTROL, {"do": "unlock", "what": ["front door"]}, "Sure, it's open."), "")
        self.assertEqual(self.sent(), [])
        self.give(OWNER, "unlock", usual=hr.YES, locked=hr.YES)
        self.assertIn("Front door is unlocked", self.run_it("unlock the front door", hb.CONTROL, {"do": "unlock", "what": ["front door"]}))

    def test_a_question_about_nothing_here_gets_no_tools(self):
        self.assertEqual(self.run_it("how many cups are in a quart", hb.CONTROL, {"do": "unlock", "what": ["front door"]}, "Four."), "Four.")
        self.assertIsNone(self.house)
        self.assertEqual(self.sent(), [])
        hh.set_house_lines(["mac"])
        self.run_it("unlock the front door", None, {})
        self.assertIsNone(self.house)

    def test_only_the_houses_tools_and_nothing_of_theirs(self):
        o = locked_brain._options(locked_brain._house(OWNER, "lock the front door"))
        self.assertEqual((set(o.mcp_servers), o.tools, o.permission_mode), ({"house"}, [], "dontAsk"))
        self.assertEqual(set(o.allowed_tools), {hb.CONTROL, hb.THERMOSTAT, hb.LOOK, hb.GUARD})
        self.assertNotIn("Sam", o.system_prompt)
        self.assertEqual(locked_brain._options().mcp_servers, {})

    def test_once_its_sent_its_never_called_locked(self):
        lock = {"do": "lock", "what": ["front door"]}
        with mock.patch.object(locked_brain, "WAIT_S", 0.4), mock.patch.object(locked_brain, "HOUSE_S", 3):
            self.assertIn("Done", self.run_it("lock the front door", hb.CONTROL, lock, waits=0.8))
        with mock.patch.object(locked_brain, "WAIT_S", 0.4), mock.patch.object(locked_brain, "HOUSE_S", 0.2):
            self.assertIn("Done", self.run_it("lock the front door", hb.CONTROL, lock, waits=5))
        house = locked_brain._house(OWNER, "lock the front door")
        house._sending()
        self.assertEqual((house.over(), house.words()), (True, locked_brain.SENT))

    def test_once_its_given_up_nothing_goes(self):
        house = locked_brain._house(OWNER, "lock the front door")
        self.assertFalse(house.over())
        self.home.heard.clear()
        got = self.ask(hb.CONTROL, {"do": "lock", "what": ["front door"]}, OWNER, "lock the front door", locked=lambda: True, sending=house._sending)
        self.assertIn("took too long", got.text)
        self.assertEqual(self.sent(), [])


if __name__ == "__main__":
    unittest.main()
