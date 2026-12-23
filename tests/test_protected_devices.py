# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Sorting what's in a house: a made-up one, built to break it. Nothing here
talks to anything."""
import unittest

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)

from assistant import protected_devices as pd

BACK = "switch.garage_opener"


def thing(name, device="", **more):
    return {"name": name, "listed": True, "platform": "made_up", "device": device, "area": "", "labels": [], "hidden": False,
            "disabled": False, "setting": False, "kind": "", "group": False, "members": [], **more}


def device(**more):
    return {"name": "", "area": "", "via": "", "part_of": "", "twins": [], "labels": [], **more}


THINGS = {
    "lock.video": thing("Front lock", "video-lock"), "camera.video_lock": thing("Front lock camera", "video-lock"),
    "switch.auto_lock": thing("Auto bolt", "plain-lock"), "lock.back": thing("Back door", "plain-lock"),
    "camera.drive": thing("Drive", "flood"), "light.floodlight": thing("Floodlight", "flood"),
    "camera.yard": thing("Yard", "on-recorder"), "switch.yard_motion": thing("Yard sees things", "on-recorder"),
    "switch.recorder": thing("Recorder", "recorder"),
    "camera.split": thing("Split", "split-a"), "switch.split_privacy": thing("Split shutter", "split-b"),
    "light.split_part": thing("Split light", "split-part"),
    "alarm_control_panel.home": thing("Alarm", "panel"), "light.panel": thing("Panel light", "panel"),
    "switch.hub_chime": thing("Chime", "hub"), "light.on_the_hub": thing("Hall lamp", "hub-lamp"),
    "siren.hall": thing("Siren", "siren"), "switch.siren_led": thing("Its little light", "siren"),
    "cover.big": thing("Garage door"), "cover.shutter": thing("The garage", kind="shutter"), "cover.what": thing("Something"),
    "cover.drive": thing("Drive gate", kind="gate"), "cover.patio": thing("Patio window", kind="window"),
    "cover.den": thing("Den blind", kind="blind"), "cover.door_shade": thing("Door shade", kind="shade"),
    BACK: thing("Garage opener"), "switch.freezer": thing("Freezer plug"), "switch.gateway": thing("Gateway"),
    "switch.kettle": thing("Kettle"), "switch.oven": thing("Oven", platform="home_connect"), "switch.port_4": thing("Port 4", platform="unifi"),
    "light.front_door_light": thing("Front door light"), "switch.outdoor": thing("Outdoor lights"), "light.hidden": thing("Hidden one", hidden=True),
    "switch.child_lock": thing("Slow start", setting=True), "light.stand_in": thing("Stand-in", platform="switch_as_x"),
    "light.ghost": thing("Not listed", listed=False), "fan.den": thing("Den fan", "den-fan"), "climate.hall": thing("Hall"),
    "light.mixed": thing("Downstairs", group=True, members=["light.front_door_light", "light.floodlight"]),
    "light.nested": thing("Whole house", group=True, members=["light.mixed", "fan.den"]),
    "light.plain_group": thing("Both", group=True, members=["light.front_door_light", "light.hidden"]),
    "light.unknown_group": thing("Who knows", group=True, members=["light.front_door_light", "light.gone"]),
    "light.empty_group": thing("A room", group=True), "light.loop_a": thing("Loop", group=True, members=["light.loop_b"]),
    "light.loop_b": thing("Loop", group=True, members=["light.loop_a"]),
    "light.kept_out": thing("Aquarium", labels=["l-off"]), "switch.treated": thing("Pond pump", "pond"),
    "scene.night": thing("Night"), "script.disarm": thing("Disarm"), "automation.x": thing("X"), "button.open": thing("Open"),
    "input_boolean.x": thing("X"), "valve.main": thing("Water"), "lawn_mower.x": thing("Mower"), "light.off": thing("Off", disabled=True),
    "light.Bad Id": thing("Bad")}
DEVICES = {"video-lock": device(), "plain-lock": device(), "flood": device(), "recorder": device(), "on-recorder": device(via="recorder"),
           "split-a": device(twins=["split-b"]), "split-b": device(twins=["split-a"]), "split-part": device(part_of="split-b"),
           "hub": device(), "panel": device(via="hub"), "hub-lamp": device(via="hub"), "siren": device(), "den-fan": device(),
           "pond": device(area="yard")}
LISTS = {"things": THINGS, "devices": DEVICES, "areas": {"yard": {"name": "Yard", "floor": "ground", "labels": ["l-on"]}},
         "floors": {"ground": "Ground floor"}, "labels": {"l-off": "Assistant off", "l-on": "assistant  PROTECTED"}}


class Sorting(unittest.TestCase):
    def setUp(self):
        self.got = pd.sort(LISTS)

    def kinds(self, eid):
        return set(self.got.things[eid].kinds) if eid in self.got.things else None

    def test_what_each_thing_is(self):
        for eid, want in {
                "lock.video": {pd.LOCK}, "lock.back": {pd.LOCK}, "camera.video_lock": {pd.CAMERA}, "light.floodlight": {pd.CAMERA},
                "switch.yard_motion": {pd.CAMERA}, "switch.recorder": {pd.CAMERA}, "switch.split_privacy": {pd.CAMERA},
                "light.split_part": {pd.CAMERA}, "alarm_control_panel.home": {pd.ALARM}, "light.panel": {pd.GUARD},
                "switch.hub_chime": {pd.GUARD}, "light.on_the_hub": {pd.LIGHT}, "siren.hall": {pd.SIREN}, "switch.siren_led": {pd.GUARD},
                "cover.big": {pd.GARAGE}, "cover.shutter": {pd.GARAGE}, "cover.what": {pd.DOOR}, "cover.drive": {pd.GATE},
                "cover.patio": {pd.DOOR}, "cover.den": {pd.BLIND}, "cover.door_shade": {pd.BLIND}, "switch.kettle": {pd.SWITCH},
                "switch.gateway": None, "light.front_door_light": {pd.LIGHT}, "switch.outdoor": {pd.SWITCH}, "fan.den": {pd.FAN}, "climate.hall": {pd.THERMOSTAT},
                "switch.treated": {pd.SWITCH, pd.CAMERA}}.items():
            self.assertEqual(self.kinds(eid), want, eid)

    def test_a_group_is_everything_in_it_all_the_way_down(self):
        self.assertEqual(self.kinds("light.mixed"), {pd.LIGHT, pd.CAMERA})
        self.assertEqual(self.kinds("light.nested"), {pd.LIGHT, pd.CAMERA, pd.FAN})
        self.assertEqual(set(self.got.things["light.nested"].members), {"light.front_door_light", "light.floodlight", "fan.den"})
        self.assertEqual(self.kinds("light.plain_group"), {pd.LIGHT})      # a group often hides what's in it
        self.assertFalse(self.got.things["light.hidden"].alone)
        for eid in ("light.unknown_group", "light.empty_group", "light.loop_a", "light.loop_b"):
            self.assertNotIn(eid, self.got.things, eid)

    def test_what_isnt_a_thing_here_at_all(self):
        for eid in THINGS:
            if eid.partition(".")[0] not in pd.DOMAINS or eid in ("light.kept_out", "light.off", "light.Bad Id"):
                self.assertNotIn(eid, self.got.things, eid)
                self.assertNotIn(eid, self.got.left, eid)

    def test_what_was_left_out_has_its_reason_and_can_come_back(self):
        for eid in (BACK, "switch.freezer", "switch.gateway", "switch.oven", "switch.port_4", "switch.auto_lock", "switch.child_lock",
                    "light.stand_in", "light.ghost", "light.hidden"):
            self.assertTrue(self.got.left[eid][1], eid)
            self.assertFalse(eid in self.got.things and self.got.things[eid].alone, eid)
            for as_ in pd.PUT_BACK:
                t = pd.sort(LISTS, {eid: as_}).things[eid]
                self.assertTrue(t.back and t.alone, eid)
                self.assertEqual(t.kinds, {{"light": pd.LIGHT, "switch": pd.SWITCH}[t.domain] if as_ == pd.EVERYDAY else as_})

    def test_nothing_makes_a_cameras_light_or_a_locks_camera_ordinary(self):
        """Putting something back only ever counts for what was left out."""
        for eid in ("light.floodlight", "switch.siren_led", "camera.drive", "lock.back", "switch.split_privacy"):
            self.assertEqual(pd.sort(LISTS, {eid: pd.EVERYDAY}).things[eid].kinds, self.got.things[eid].kinds, eid)
        self.assertNotIn("light.kept_out", pd.sort(LISTS, {"light.kept_out": pd.EVERYDAY}).things)

    def test_rooms_and_floors(self):
        self.assertEqual((self.got.things["switch.treated"].area, self.got.things["switch.treated"].floor), ("Yard", "Ground floor"))

    def test_with_no_lists_only_whats_plain(self):
        bare = pd.sort({"things": {k: {"name": v["name"], "group": v["group"], "members": v["members"]} for k, v in THINGS.items()}, "bare": True})
        self.assertEqual({t.domain for t in bare.things.values()}, {"lock", "light", "fan", "climate"})

    def test_nonsense_is_an_empty_house(self):
        for lists in (None, {}, [], {"things": None}, {"things": []}):
            self.assertEqual(pd.sort(lists), pd.Sorted({}, {}))


if __name__ == "__main__":
    unittest.main()
