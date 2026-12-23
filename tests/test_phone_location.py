# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The family map over the phone's own door: what a phone may ask, what it's told
to do, and that nothing it's told, and nothing in the log, says more than it
should. Everybody's made up, and in the middle of an ocean."""
import json
import time
import unittest
from pathlib import Path
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests.test_location import HERE, MapCase
from tests.test_phone_door import APhone, DoorCase

from assistant import devices, line_walls_check, location, location_sharing as sharing, main, phone_door, phone_location


class MapDoor(MapCase):
    routes = phone_door.ROUTES + phone_location.routes()
    open, send, ask = DoorCase.open, DoorCase.send, DoorCase.ask

    def setUp(self):
        super().setUp()
        self.logged = []
        for where in (phone_door, phone_location, sharing, location, devices):
            p = mock.patch.object(where, "log", lambda text: self.logged.append(str(text)))
            p.start()
            self.addCleanup(p.stop)
        self.at = int(time.time()) - 60
        self.door = self.open()

    def tells(self, on, do, **said):
        phone = on if isinstance(on, APhone) else self.phones[on]
        status, _, body = self.ask("POST", "/map", json.dumps({"do": do, **said}).encode(), phone=phone)
        self.assertEqual(status, 200, (do, said))
        return json.loads(body)

    def yes(self, who, *to, **said):
        self.at += 1
        text, signature = self.signed(who, to, **said)
        return self.tells(who, "yes", said=text, signature=signature)

    def reports(self, who, **more):
        return self.tells(who, "report", points=[{"at": time.time() - 1, "lat": HERE[0], "lon": HERE[1], "acc": 10, "precise": True, **more}])


ALL = ({"do": "how"}, {"do": "yes", "said": "{}", "signature": "x"}, {"do": "not_now"}, {"do": "end"}, {"do": "end", "who": "sam"},
       {"do": "end_child", "child": "robin"}, {"do": "report", "points": []}, {"do": "look", "open": True},
       {"do": "add_place", "name": "The raft", "lat": 0, "lon": 0}, {"do": "drop_place", "place": "x"})


class OverTheDoor(MapDoor):
    def test_its_one_of_the_programs_routes(self):
        self.assertEqual([(r.method, r.path, r.often, r.shut) for r in phone_location.routes()], [("POST", "/map", True, True)])
        self.assertIn("+ phone_location.routes()", Path(main.__file__).read_text())

    def test_while_its_off_the_answer_is_stop_to_everything(self):
        for who in self.phones:
            for said in ALL:
                self.assertEqual(self.tells(who, **said), {"do": "stop"}, (who, said))
        self.assertEqual([p.name for p in sharing.folder().iterdir() if p.is_file()], ["location.lock"])
        self.turn_on(offered=["kim"])
        for who in ("alex", "jo"):                              # and for somebody it isn't offered to
            for said in ALL:
                if said["do"] != "end_child":
                    self.assertEqual(self.tells(who, **said), {"do": "stop"}, (who, said))

    def test_from_the_card_to_the_map(self):
        self.turn_on()
        how = self.tells("sam", "how")
        self.assertEqual((how["do"], how["ask"], how["shares"], how["looks"], how["owner"]), ("go", True, False, False, "Sam Example"))
        self.assertEqual({n["name"] for n in how["card"]["names"]}, {"Alex Example", "Kim Example", "Robin Example"})
        self.assertEqual(self.tells("sam", "look", open=True), {"do": "stop"})
        self.assertEqual(self.reports("sam"), {"do": "stop"})
        how = self.yes("sam", "alex")
        self.assertEqual((how["ask"], how["shares"], how["looks"], how["ticked"], how["more"]), (False, True, True, ["alex"], False))
        self.assertLess(how["remind"], how["until"])
        self.yes("alex", "sam")
        self.assertEqual(self.reports("sam")["do"], "go")
        seen = self.tells("alex", "look", open=True)
        self.assertEqual({p["id"] for p in seen["people"] if p["dot"]}, {"sam"})
        self.assertEqual(self.tells("alex", "look"), {"do": "not_now"})                 # only with the app open
        self.assertEqual(self.tells("alex", "look", open=1), {"do": "not_now"})
        self.assertEqual(self.tells("sam", "end", who="alex"), {"do": "go"})
        self.assertFalse([p for p in self.tells("alex", "look", open=True)["people"] if p["dot"]])
        self.assertEqual(self.tells("sam", "end"), {"do": "stop"})
        self.assertFalse(sharing.kept("sam").exists())
        self.assertEqual(self.reports("sam"), {"do": "stop"})
        self.assertFalse(self.tells("sam", "how")["ask"])                               # stopped, so it isn't put up again

    def test_not_now(self):
        self.turn_on()
        self.assertEqual(self.tells("alex", "not_now"), {"do": "go"})
        self.assertFalse(self.tells("alex", "how")["ask"])
        self.turn_on()
        self.assertFalse(self.tells("alex", "how")["ask"])                              # the owner can't have it asked again

    def test_a_childs(self):
        self.turn_on()
        how = self.tells("robin", "how")
        self.assertEqual((how["card"]["kind"], how["ask"], how["children"]), ("child", True, []))
        self.assertEqual({n["id"] for n in how["card"]["names"]}, {"sam", "alex"})
        self.assertEqual(self.yes("robin")["ask"], False)
        self.assertEqual((self.tells("robin", "how")["remind"], self.tells("robin", "how")["until"]), (0, 0))
        self.assertEqual(self.tells("robin", "end"), {"do": "no", "why": "not yours"})
        self.assertEqual(self.tells("alex", "how")["children"], [{"id": "robin", "name": "Robin Example"}])
        self.assertEqual(self.tells("kim", "how")["children"], [])
        self.assertEqual(self.tells("kim", "end_child", child="robin"), {"do": "no", "why": "not yours"})
        self.turn_on(children={"robin": {"also": ["kim"]}})
        self.assertTrue(self.tells("robin", "how")["ask"])                              # it says more than they were shown
        self.yes("robin")
        self.assertEqual(self.tells("alex", "end_child", child="robin"), {"do": "go"})
        self.assertEqual(self.tells("robin", "how"), {"do": "stop"})
        self.assertEqual(self.tells("drew", "grown"), {"do": "stop"})
        self.assertEqual(self.tells("drew", "how"), {"do": "stop"})
        self.assertEqual(self.tells("alex", "grown"), {"do": "no", "why": "not yours"})

    def test_a_child_who_may_not_look_any_more_goes_on_sharing(self):
        self.turn_on()
        self.yes("robin")
        self.assertEqual(self.tells("robin", "look", open=True)["do"], "go")
        self.turn_on(children={"robin": {"may_look": False}})
        self.assertEqual(self.tells("robin", "look", open=True), {"do": "no", "why": "not offered"})
        self.assertEqual(self.reports("robin")["do"], "go")

    def test_another_phone_of_theirs(self):
        self.turn_on()
        second = self.another("alex")
        self.yes("alex", "sam")
        self.yes("sam", "alex")
        how = self.tells(second, "how")
        self.assertEqual((how["other"], how["shares"], how["looks"], how["ask"], how["phones"]), ("alex's test phone", False, False, False, []))
        self.assertEqual(self.yes(second), {"do": "no", "why": "another phone"})
        self.assertEqual(self.tells(second, "look", open=True), {"do": "stop"})
        other, = self.tells("alex", "how")["phones"]
        self.assertFalse(other["looks"])
        self.yes("alex", "sam", phones=[other["id"]])
        self.assertEqual(self.tells(second, "look", open=True)["do"], "go")
        self.assertEqual(self.reports(second), {"do": "stop"})
        self.assertEqual(self.tells(second, "end"), {"do": "stop"})
        self.at = int(time.time()) + 5        # their stop was just now
        self.yes(second, "sam")
        how = self.tells("sam", "how")
        self.assertEqual((how["ticked"], how["again"]), ([], ["alex"]))                 # "Alex has a new phone. Keep sharing?"

    def test_saved_places(self):
        self.turn_on()
        self.yes("sam")
        self.assertEqual(self.tells("sam", "add_place", name="The raft", lat=HERE[0], lon=HERE[1]), {"do": "go"})
        self.assertEqual(self.tells("sam", "add_place", name="the raft", lat=0, lon=0), {"do": "no", "why": "same name"})
        self.assertEqual(self.tells("sam", "add_place", name="X", lat="0", lon=0), {"do": "no", "why": "made no sense"})
        self.assertEqual(self.tells("alex", "add_place", name="X", lat=0, lon=0), {"do": "no", "why": "not offered"})
        place, = self.tells("sam", "look", open=True)["places"]
        self.assertEqual((place["name"], place["mine"]), ("The raft", True))
        self.assertEqual(self.tells("sam", "drop_place", place=place["id"]), {"do": "go"})
        self.assertEqual(self.tells("sam", "look", open=True)["places"], [])

    def test_what_makes_no_sense(self):
        self.turn_on()
        self.yes("sam", "alex")
        for body in (b"", b"{", b"[]", b'"how"', b"{}", b'{"do": 5}', b'{"do": "everything"}', b'{"do": "report"}', b'{"do": "report", "points": {}}',
                     b'{"do": "end", "who": 0}', b'{"do": "end", "who": ["alex"]}', b'{"do": "end", "who": "../alex"}', b'{"do": ["how"]}'):
            self.assertEqual(self.ask("POST", "/map", body, phone=self.phones["sam"])[0], 400, body)
        self.assertTrue(self.now().shares("sam"))
        self.assertEqual(self.now().yes["sam"].ticked.keys(), {"alex"})
        self.assertEqual(self.ask("GET", "/map", phone=self.phones["sam"])[0], 404)

    def test_a_phone_that_isnt_paired_gets_nowhere(self):
        self.turn_on()
        self.yes("alex")
        devices.remove(self.phones["alex"].id)
        self.assertEqual(self.ask("POST", "/map", b'{"do": "how"}', phone=self.phones["alex"])[0], 403)          # their login isn't anybody's now

    def test_with_the_walls_shut_only_stopping_works(self):
        self.turn_on()
        for who, to in (("sam", "alex"), ("alex", "sam"), ("robin", None)):
            self.yes(who, *filter(None, [to]))
        self.reports("alex")
        with mock.patch.object(line_walls_check, "closed", return_value=True):
            for said in ALL:
                if said["do"] not in phone_location.ENDS:
                    self.assertEqual(self.tells("alex", **said), {"do": "not_now"}, said)
            self.assertEqual(self.tells("alex", "end_child", child="robin"), {"do": "go"})
            self.assertEqual(self.tells("alex", "end"), {"do": "stop"})
        self.assertFalse(sharing.kept("alex").exists())
        self.assertFalse(self.now().shares("alex") or self.now().shares("robin"))

    def test_with_something_damaged_the_phone_keeps_what_it_has(self):
        self.turn_on()
        self.yes("sam", "alex")
        self.reports("sam")
        f = sharing.folder() / "house.json"
        was = f.read_bytes()
        f.write_text("{oops")
        for said in ALL:
            if said["do"] not in phone_location.ENDS:
                self.assertEqual(self.tells("sam", **said), {"do": "not_now"}, said)
        f.write_bytes(was)
        for f in (sharing.folder() / "places.json", sharing.folder() / "keep" / "places.json"):
            f.parent.mkdir(exist_ok=True)
            f.write_text("{oops")
        got = self.reports("sam")
        self.assertEqual((got["do"], "places" in got), ("go", False))                   # where they are goes on; it keeps the places it has
        self.assertEqual(self.tells("sam", "look", open=True)["places"], [])
        self.assertEqual(self.tells("sam", "add_place", name="The raft", lat=0, lon=0), {"do": "not_now"})

    def test_the_log_says_nothing(self):
        self.turn_on()
        self.yes("sam", "alex")
        self.yes("alex", "sam")
        self.reports("sam")
        self.tells("alex", "look", open=True)
        self.tells("sam", "add_place", name="The raft", lat=HERE[0], lon=HERE[1])
        self.tells("sam", "end", who="alex")
        self.tells("sam", "end")
        self.tells("jo", "how")
        self.assertEqual([x for x in self.logged if "map" in x], [])
        self.ask("POST", "/map", b"{", phone=self.phones["sam"])
        time.sleep(.05)
        said = "\n".join(self.logged)
        for private in ("raft", str(HERE[0]), str(HERE[1]), "alex", "Alex", "report", "look"):
            self.assertNotIn(private, said)


if __name__ == "__main__":
    unittest.main()
