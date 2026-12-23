# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setup's phone step: what it asks and in which order, that the door is on only
once everything else is ready and a phone is in, that nothing private on the
screen reaches the assistant, and the two dates that would shut a phone out.
The door is real; the phone, Tailscale and macOS's drawing are stand-ins."""
import contextlib
import fcntl
import io
import json
import os
import subprocess
import time
import unittest
from datetime import datetime, timedelta
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests.test_phone_door import APhone, LINE, ME, NAME
from tests.test_phone_pair import PairCase
from tests.test_walls import HOUSE

from assistant import (
    alert_outbox, alerts, closing_check, config, devices, heartbeat, household as hh, json_state, line_walls_check, main as program, morning_briefing, phone_door,
    phone_pair, private_logs, setup, setup_engine, setup_extras, setup_phone, setup_record, setup_steps, setup_window as sw,
    signals, system_check, tailnet, tailscale_watch as tw, upkeep, what_they_have)

ROWS = ["1" * 21, *["10" * 10 + "1"] * 20]     # not a code anything could scan
APP_HERE = setup_phone.app_here
NOW = datetime(2027, 1, 20, 10, 0).astimezone()


class PhoneCase(PairCase):
    """Everything ready but the door, which is off, and no phone in. The app is here."""

    def setUp(self):
        super().setUp()
        config.change(phone={"on": False})
        self.said, self.asked, self.windows, self.wrong = [], [], [], ""
        real = phone_pair.Window

        class Window(real):
            def __init__(inner, *who):
                super().__init__(*who)
                self.windows.append(inner)

            def picture(inner):
                return list(ROWS)
        for where, name, value in (
                (setup_phone, "app_here", lambda: True), (setup_phone, "HEARD_S", 0), (phone_pair, "Window", Window),
                (tailnet, "me", self.me), (what_they_have, "mac", lambda: what_they_have.Mac(False, True, 16)),
                (what_they_have, "other_accounts", lambda: False), (program, "agents_set", lambda: ["main"]),
                (program, "running_with_the_mac", lambda: True)):
            self.patch(where, name, value)

    def me(self, https=True):
        if self.wrong and (https or self.wrong != tailnet.NO_HTTPS):
            raise tailnet.Trouble(self.wrong)
        return ME

    def scan(self, q=None):
        """The phone reads the code that's up."""
        self.assertEqual(self.pair(self.windows[-1].code)[1], {"state": "waiting"})
        return setup_engine.DONE

    # What's answered at each question unless a test says otherwise. A list: one each time it's asked.
    USUAL = {"phone": "yes", "phone.always on": "yes", "phone.apple": "free", "phone.tailscale": "yes",
             "phone.name": "it's all right", "phone.menu": "leave it like this", "phone.app": "it's on there already",
             "phone.whose": "yours", "phone.door": setup_engine.DONE, "phone.same": "yes", "phone.another": "no", "phone.new code": "no"}

    def go(self, part="", **answers):
        """The step, asked by itself. Whether it was finished."""
        answers = {**self.USUAL, "phone.scan": self.scan, **{k if "." in k else k.replace("__", ".").replace("_", " "): v for k, v in answers.items()}}
        with setup_engine.Session(setup_steps.STEPS, self.said.append, only="phone", part=part) as s:
            s.start()
            while (q := s.question) is not None:
                self.asked.append(q)
                got = answers[q.key]
                got = got.pop(0) if isinstance(got, list) else got
                got = got(q) if callable(got) else got
                if got == setup_engine.DONE:
                    self.assertTrue(q.look()[1], q.key)
                    s.watched()
                else:
                    s.answer(got)
        return "phone" in s.finished

    def keys(self):
        return [q.key for q in self.asked]

    def on(self):
        return config.load()["phone"]["on"]


class TheStep(PhoneCase):
    def test_with_no_app_it_asks_nothing_and_opens_nothing(self):
        self.patch(setup_phone, "app_here", lambda: False)
        self.assertTrue(self.go())
        self.assertEqual((self.asked, self.on()), ([], False))
        self.assertIn("can't be put on a phone in this version yet", self.said[0])
        self.assertIn("phone", setup.progress()["done"])
        self.assertNotIn("add a phone", [i.name for i in setup_steps.items()])
        self.patch(setup_phone, "app_here", lambda: True)
        self.assertNotIn("phone", setup.progress()["done"])                # it's asked once there is one
        self.assertIn("add a phone", [i.name for i in setup_steps.items()])

    def test_the_app_is_looked_for_in_this_folder(self):
        project, maker = (private_logs.HOME / f for f in ("ios/project.yml", "tools/build_app.py"))
        with mock.patch.object(config, "REPO", private_logs.HOME):
            self.assertFalse(APP_HERE())
            for f in (project, maker):
                f.parent.mkdir(parents=True)
                f.write_text("made up")
            self.assertTrue(APP_HERE())
            project.unlink()
            self.assertFalse(APP_HERE())
            project.write_text("made up")
            maker.unlink()                     # an app nobody can put on a phone is no app yet
            self.assertFalse(APP_HERE())

    def test_from_the_first_question_to_a_phone_that_gets_in(self):
        seen = []

        def opening(q):
            seen.append(self.on())
            return setup_engine.DONE
        self.assertTrue(self.go(phone__menu=lambda q: self.assertFalse(self.on()) or "no", phone__door=opening))
        self.assertEqual(self.keys(), ["phone", "phone.always on", "phone.apple", "phone.tailscale", "phone.name", "phone.menu",
                                       "phone.app", "phone.door", "phone.scan", "phone.same"])
        self.assertEqual(seen, [True])
        self.assertTrue(self.on())
        self.assertEqual(self.ask()[0], 200)
        self.assertEqual([p.name for p in devices.every()], ["Sam's odd phone"])
        self.assertEqual(setup.progress()["answers"]["phone"], "on")
        self.assertEqual([e["name"] for e in setup_record.added() if e["kind"] == "elsewhere"], [phone_door.ADDRESS])
        self.assertEqual(setup_phone.phone_now({}), "on, 1 phone")

    def test_what_theyre_told_before_they_agree(self):
        self.patch(what_they_have, "other_accounts", lambda: True)
        self.go()
        read = {q.key: " ".join([*q.about, *(t for _, t in q.card), *(p.says for p in q.picks)]) for q in self.asked}
        for key, said in (("phone", "awake"), ("phone", "six people"), ("phone.always on", "awake"), ("phone.apple", "seven days"),
                          ("phone.apple", "only with the paid one"), ("phone.tailscale", "one VPN at a time"),
                          ("phone.tailscale", "two-step sign-in"), ("phone.tailscale", "other accounts"),
                          ("phone.name", "public records"), ("phone.name", "home-mac"), ("phone.menu", "never are")):
            self.assertIn(said, read[key])
        order = self.keys()
        self.assertLess(order.index("phone.name"), order.index("phone.door"))

    def test_no_switches_it_off_and_keeps_the_phones(self):
        self.go()
        self.assertTrue(self.go(phone="no"))
        self.assertFalse(self.on())
        self.assertEqual(len(devices.every()), 1)
        self.assertEqual([e for e in setup_record.added() if e["kind"] == "elsewhere"], [])
        self.assertEqual(setup_phone.phone_now({}), "off")
        self.asked.clear()
        self.assertTrue(self.go())                                         # and yes again needs no new phone
        self.assertEqual(self.keys()[-1], "phone.another")
        self.assertTrue(self.on())

    def test_return_keeps_it_off(self):
        self.assertTrue(self.go(phone=""))
        self.assertEqual((self.keys(), self.on()), (["phone"], False))

    def test_stopping_before_a_phone_is_in_leaves_the_door_off(self):
        for what in ({"phone__name": ""}, {"phone__scan": "not now"}, {"phone__door": "not now"}, {"phone__same": "no"},
                     {"phone__tailscale": ""}):
            with self.subTest(what):
                self.assertFalse(self.go(**what))
                self.assertFalse(self.on())
                self.assertEqual(devices.every(), [])
                self.assertFalse(phone_pair.window_open())
                self.assertFalse([e for e in setup_record.added() if e["kind"] == "elsewhere"])

    def test_nor_does_closing_the_window_partway(self):
        for key in ("phone.door", "phone.scan", "phone.same"):
            with self.subTest(key):
                def gone(q):
                    if key == "phone.same":
                        self.assertTrue(q.about)
                    raise EOFError
                with self.assertRaises(EOFError):
                    self.go(**{key.replace(".", "__"): gone})
                self.assertFalse(self.on())
                self.assertFalse(phone_pair.window_open())

    def test_stopped_just_as_its_added_leaves_the_phone_in(self):
        real, sessions = phone_pair._tell, []

        def stopped(title, *given):
            if title == "A phone was added":
                raise KeyboardInterrupt
            real(title, *given)
        self.patch(phone_pair, "_tell", stopped)
        with self.assertRaises(KeyboardInterrupt), mock.patch.object(
                setup_engine.Session, "close", autospec=True, side_effect=lambda s, real=setup_engine.Session.close: (
                    real(s), sessions.append(s.kept))):
            self.go()
        self.assertEqual((len(devices.every()), self.on()), (1, True))
        self.assertGreater(sessions[-1], 0)                                # so it's never said that nothing changed

    def test_nor_does_its_program_being_ended(self):
        """Nothing of setup's runs then. The door's own keeper sees that nobody holds it open."""
        phone_door.switch(True)
        with phone_pair.adding():
            self.assertFalse(phone_door.nobody_left())
        self.assertTrue(phone_door.nobody_left())
        self.assertFalse(self.on())
        self.assertFalse([e for e in setup_record.added() if e["kind"] == "elsewhere"])
        self.assertFalse(phone_door.nobody_left())

    def test_another_name_is_asked_about_again(self):
        self.go()
        self.asked.clear()
        self.go()
        self.assertNotIn("phone.name", self.keys())
        self.asked.clear()
        self.patch(tailnet, "me", lambda https=True: tailnet.Me("sams-mac.tail1.example.test", ME.login))
        self.assertFalse(self.go(phone__name="not now"))
        self.assertEqual(self.keys()[-1], "phone.name")
        self.assertNotIn(NAME, setup_engine.path().read_text())            # it goes in backups

    def test_an_email_set_here_leaves_the_recap_to_be_asked_again(self):
        json_state.write(setup_engine.path(), {"version": 1, "done": ["household", "alert email", "morning recap"], "when": {},
                                               "answers": {}})
        with setup_engine.Session(setup_steps.STEPS, self.said.append, only="phone") as s:
            s.start()
            s.undo("morning recap")
            s.undo("morning recap")
            s.undo("start")                                                # not done yet, and still to come
            self.assertEqual(s.left, ["morning recap"])

    def test_a_window_that_closed_itself_says_why_and_can_be_tried_again(self):
        def wrong(q):
            for _ in range(phone_pair.WRONG_MOST):
                self.pair("not the code")
            return setup_engine.DONE
        self.assertTrue(self.go(**{"phone.scan": [wrong, self.scan], "phone.new code": "yes"}))
        self.assertIn("Five wrong codes", " ".join(self.said))
        self.assertEqual(len(self.windows), 2)
        self.assertNotEqual(self.windows[0].code, self.windows[1].code)

    def test_tailscale_is_put_right_before_the_name_and_https(self):
        self.wrong = tailnet.NOT_SIGNED_IN
        told = []

        def mended(q):
            told.append(q.about[-1])
            self.wrong = tailnet.NO_HTTPS
            return "check again"

        def switched(q):
            told.append(q.about[-1])
            self.wrong = ""
            return "yes"
        self.assertTrue(self.go(**{"phone.tailscale on": mended, "phone.https": switched}))
        self.assertIn("choose Log in", told[0])
        self.assertIn("Enable HTTPS", told[1])
        order = self.keys()
        self.assertLess(order.index("phone.tailscale on"), order.index("phone.name"))
        self.assertLess(order.index("phone.name"), order.index("phone.https"))       # it's public only after they've seen it

    def test_a_name_with_theirs_in_it_is_pointed_out(self):
        self.go(phone__name="not now")
        self.assertNotIn("change it first", " ".join(self.asked[-1].about))
        for name, tells in (("sams-macbook", True), ("example-mini", True), ("home-mac", False)):
            self.assertEqual(setup_phone._tells_on_them(name + ".tail1.example.test"), tells, name)

    def test_without_an_alert_email_there_is_no_phone(self):
        why = ["it's off"]
        self.patch(alerts, "email_problem", lambda: why[0])

        def email(s, part, done=False):
            if done:
                why[0] = ""
            yield setup_engine.Question("alert email", "Your email address:", keep="none")
            return done
        self.patch(setup_extras, "email", email)
        self.assertFalse(self.go(alert_email="none"))
        self.assertIn("No phone can be added yet: it's off.", self.said)
        self.assertFalse(self.on())
        self.patch(setup_extras, "email", lambda s, part: email(s, part, True))
        self.assertTrue(self.go(alert_email="sam@example.com"))
        self.assertIn("alert email", setup.progress()["done"])             # so setup doesn't ask it again

    def test_a_damaged_list_can_be_started_over(self):
        (devices.path()).write_text("{")
        self.assertFalse(self.go(**{"phone.start over": "no"}))
        self.assertFalse(self.on())
        self.assertTrue(self.go(**{"phone.start over": "yes"}))
        self.assertEqual(len(devices.every()), 1)
        self.assertIn("Every phone was taken off", [t[0] for t in self.told])

    def test_and_the_door_is_off_if_it_stops_there(self):
        self.go()
        for part, answers in (("off", {}), ("add", {"phone__door": "not now"})):
            with self.subTest(part):
                phone_door.switch(True)
                devices.path().write_text("{")
                self.go(part, **{"phone.start over": "yes"}, **answers)
                self.assertEqual((devices.every(), self.on()), ([], False))


class TheParts(PhoneCase):
    def test_the_menu_is_saved_before_a_phone_is_in_and_the_phone_gets_it(self):
        data = json.loads(json.dumps(HOUSE))
        del data["lines"][LINE]
        hh.save(data)
        self.go(phone__menu=["mail", "spending", "leave it like this"])
        self.assertFalse(hh.may(LINE, "mail"))
        self.assertTrue(hh.may(LINE, "paid"))
        self.assertTrue(hh.may(LINE, "calendar"))
        for p in devices.every():                                          # the line by itself is no way to reach anybody
            self.assertEqual((alerts.owners_phone_lines(), morning_briefing.lines()), ([LINE], [LINE]))
            devices.remove(p.id)
        self.assertEqual((alerts.owners_phone_lines(), morning_briefing.lines()), ([], []))
        self.phone.paired()
        got = json.loads(self.ask()[2])["menu"]
        self.assertEqual((got["mail"], got["paid"], got["other_services"]), (False, True, False))
        self.assertFalse(hh.may(LINE, "files"))

    def test_opening_more_for_a_phone_thats_in_is_told(self):
        self.go()
        self.told.clear()
        with mock.patch.object(alerts, "owner", side_effect=lambda title, text, **k: self.told.append((title, text, k))):
            self.assertTrue(self.go("menu", phone__menu=["spending", ""]))
            self.assertTrue(self.go("menu", phone__menu=["spending", ""]))     # closing it isn't
        self.assertEqual([(t[0], t[2]["security"]) for t in self.told], [("Your phone's menu changed", True)])
        self.assertIn("spending was switched on", self.told[0][1])

    def test_every_item_has_words(self):
        self.assertEqual(list(setup_phone.MENU), list(hh.PHONE_ITEMS))
        words = [setup_phone.MENU[w][0] for w in hh.PHONE_ITEMS]
        self.assertEqual(len(set(words)), len(words))

    def test_add_a_phone_goes_straight_to_it_once_its_set_up(self):
        self.go()
        self.asked.clear()
        self.phone = APhone("Another")
        self.assertTrue(self.go("add"))
        self.assertEqual(self.keys(), ["phone.whose", "phone.app", "phone.door", "phone.scan", "phone.same"])
        self.assertEqual(len(devices.every()), 2)
        self.phone = APhone("A third")
        self.assertFalse(self.go("add", phone__scan="not now"))
        self.assertTrue(self.on())                                         # it was on before, with phones in

    def test_and_through_all_of_it_before_that(self):
        self.assertTrue(self.go("add"))
        self.assertEqual(self.keys()[0], "phone")
        self.assertIn("phone", setup.progress()["done"])

    def test_taking_the_last_one_off_switches_the_door_off(self):
        self.go()
        first = self.phone
        self.phone = APhone("Another")
        self.go("add")
        self.asked.clear()
        self.assertTrue(self.go("off", **{"phone.off": "", "phone.off sure": "yes"}))
        self.assertEqual(len(devices.every()), 2)
        self.assertTrue(self.go("off", **{"phone.off": first.name, "phone.off sure": "no"}))
        self.assertEqual(len(devices.every()), 2)
        self.assertTrue(self.go("off", **{"phone.off": first.name, "phone.off sure": "yes"}))
        self.assertTrue(self.on())
        self.assertEqual(self.ask(phone=first)[0], 401)
        self.assertTrue(self.go("off", **{"phone.off": "1", "phone.off sure": "yes"}))
        self.assertEqual((devices.every(), self.on()), ([], False))
        self.assertIn("admin page", " ".join(self.said))
        self.assertTrue(self.go("off"))
        self.assertIn("No phone has been added.", self.said)

    def test_somebody_elses_has_a_second_step_of_its_own(self):
        self.go()
        APhone("Alex's phone", "alex@example.com").paired("alex-phone")
        self.said.clear()
        self.assertTrue(self.go("off", **{"phone.off": "Alex's phone", "phone.off sure": "yes"}))
        self.assertIn(phone_pair.THEN_THEIRS, " ".join(self.said))
        self.assertNotIn(phone_pair.THEN, " ".join(self.said))

    def add_theirs(self, whose, login, **answers):
        self.phone = APhone("Somebody's odd phone", login)
        self.asked.clear()

        def scan(q):
            self.assertEqual(self.pair(self.windows[-1].code, login=login)[1], {"state": "waiting"})
            return setup_engine.DONE
        return self.go("add", **{"phone.whose": whose, "phone.scan": scan, "people.what": "use the suggestions", "phone.theirs ready": "yes",
                                 "people.emergency": "", "people.helpline": "", **answers})

    def test_somebody_elses_is_added_from_here_too(self):
        self.patch(line_walls_check, "check", lambda *a: {"ok": True})
        self.go()
        self.assertTrue(self.add_theirs("adult 1", "alex@example.com"))
        self.assertEqual(self.keys(), ["phone.whose", "people.what", "phone.theirs ready", "phone.app", "phone.door", "phone.scan", "phone.same"])
        self.assertEqual(sorted(p.person for p in devices.every()), ["alex", "sam"])
        same, ready = self.asked[-1], self.asked[2]
        self.assertIn("signed in to Tailscale as alex@example.com", " ".join(same.about))
        self.assertIn("autogroup:shared", " ".join(ready.about))
        for q in self.asked:                                               # whose it is is only ever on the page
            told = " ".join([q.ask, q.title, *(x for x in q.about if not isinstance(x, setup_engine.Now)), *(p.word for p in q.picks)])
            self.assertNotIn("Alex", told, q.key)
            self.assertNotIn("alex@", told, q.key)

    def test_a_childs_only_once_its_said_beside_the_terms(self):
        self.patch(line_walls_check, "check", lambda *a: {"ok": True})
        self.go()
        self.assertFalse(self.add_theirs("child 2", "robin@example.com", **{"people.own_phone": "no"}))
        self.assertEqual(self.keys()[-1], "people.own_phone")              # no code, and nothing about sharing the Mac
        self.assertEqual([p.person for p in devices.every()], ["sam"])
        self.assertTrue(self.add_theirs("child 2", "robin@example.com", **{"people.own_phone": "yes", "people.grown_ups": "no"}))
        self.assertEqual(sorted(p.person for p in devices.every()), ["robin", "sam"])

    def test_their_phone_waits_until_the_sharing_is_done(self):
        self.go()
        self.assertFalse(self.add_theirs("guest 3", "jo@example.com", **{"phone.theirs ready": "no"}))
        self.assertEqual([p.person for p in devices.every()], ["sam"])
        self.assertIn("What you answered is kept", " ".join(self.said))

    def test_a_program_that_isnt_running_is_waited_for(self):
        self.go()
        heartbeat.forget(heartbeat.PROGRAM)

        def started(q):
            self.assertIn("set to start with the Mac", q.about[0])
            self.ready()
            return "check again"
        self.phone = APhone("Another")
        self.assertTrue(self.go("add", **{"phone.running": started}))


class TheApp(PhoneCase):
    """The step that makes the app, with a stand-in for tools/build_app.py. What that does is in test_app_build.py."""

    def setUp(self):
        super().setUp()
        tools = private_logs.HOME / "tools"
        tools.mkdir()
        self.tool = tools / "build_app.py"
        self.patch(config, "REPO", private_logs.HOME)
        self.made = {"made": time.time(), "ends": time.time() + 7 * 86400, "free": True, "version": "9.9"}

    def stand_in(self, says, code=0, waits=False):
        """What it says and how it ends. Its own children are in its group, as Xcode's are."""
        self.tool.write_text(f"""import json, pathlib, subprocess, sys, time
print("Starting on it", *sys.argv[1:], flush=True)
if {waits}:
    subprocess.Popen([sys.executable, "-c", "import fcntl, sys, time; f = open(sys.argv[1], 'w'); fcntl.flock(f, fcntl.LOCK_EX); "
                      "f.write('here'); f.flush(); time.sleep(60)", {str(private_logs.HOME / 'child')!r}])
    time.sleep(60)
if not {code}:
    pathlib.Path({str(private_logs.HOME / 'app.json')!r}).write_text({json.dumps(self.made)!r})
print({says!r}, flush=True)
sys.exit({code})
""")

    def ended(self, q):
        end = time.monotonic() + 20
        while not q.look()[1] and time.monotonic() < end:
            time.sleep(0.02)
        return setup_engine.DONE

    def child(self):
        """Whether the tool's own child has begun, and whether it's still there: it holds this file as long as it is."""
        path = private_logs.HOME / "child"
        if not path.exists() or path.read_text() != "here":
            return False, False
        with open(path) as f:
            try:
                fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return True, True
        return True, False

    def test_its_put_on_and_then_the_phone_is_added(self):
        self.stand_in("It's on Sam's odd phone, and open there.")
        self.assertEqual(setup_phone._app_now(), "not yet")
        self.assertTrue(self.go(phone__app="put it on", phone__making=self.ended))
        keys = self.keys()
        self.assertEqual(keys[keys.index("phone.app"):], ["phone.app", "phone.making", "phone.door", "phone.scan", "phone.same"])
        self.assertIn("reminded the day before", " ".join(self.said))
        self.assertNotIn("Sam's odd phone", " ".join(self.said))
        self.assertIn("Starting on it --account free", (private_logs.HOME / "app/making.log").read_text())
        self.assertEqual((private_logs.HOME / "app/making.log").stat().st_mode & 0o777, 0o600)
        self.assertTrue(setup_phone._app_now().startswith("until "))
        self.asked.clear()
        self.phone = APhone("Another")
        self.assertTrue(self.go("add", phone__app=""))                                 # it's made: Return goes on from there
        self.assertNotIn("phone.making", self.keys())

    def test_return_makes_nothing(self):
        self.patch(setup_phone, "Making", mock.Mock(side_effect=AssertionError))
        self.assertFalse(self.go(phone__app=""))
        self.assertEqual((self.keys()[-1], self.on()), ("phone.app", False))

    def test_what_went_wrong_is_told_and_asked_again(self):
        self.stand_in("No iPhone is connected. Plug it in to Sam's Mac.", code=1)
        self.assertFalse(self.go(**{"phone.app": ["put it on", "not now"], "phone.making": self.ended}))
        again = self.asked[-1]
        self.assertEqual((again.key, again.about), ("phone.app", ("No iPhone is connected. Plug it in to Sam's Mac.",)))
        self.assertIsInstance(again.about[0], setup_engine.Now)                        # a phone's name can be in it
        self.assertEqual((self.on(), devices.every(), setup_phone._app_now()), (False, [], "not yet"))

    def test_stop_and_closing_the_window_end_all_of_it(self):
        def running(q):
            end = time.monotonic() + 20
            while not self.child()[1] and time.monotonic() < end:
                time.sleep(0.02)
            self.assertEqual(self.child(), (True, True))
            self.assertFalse(q.look()[1])
            self.assertIsInstance(q.look()[0][0], setup_engine.Now)

        def stops(q):
            running(q)
            return "stop"

        def closes(q):
            running(q)
            raise EOFError
        for how in (stops, closes):
            with self.subTest(how.__name__):
                self.stand_in("never said", waits=True)
                (private_logs.HOME / "child").unlink(missing_ok=True)
                answers = {"phone.app": ["put it on", "not now"], "phone.making": how}
                if how is closes:
                    with self.assertRaises(EOFError):
                        self.go("app", **answers)
                else:
                    self.assertTrue(self.go("app", **answers))
                    self.assertIn("It was stopped", self.asked[-1].about[0])
                end = time.monotonic() + 10
                while self.child()[1] and time.monotonic() < end:
                    time.sleep(0.02)
                self.assertEqual(self.child(), (True, False))

    def test_opened_alone_it_only_puts_the_app_on(self):
        json_state.write(private_logs.HOME / "app.json", self.made)
        self.stand_in("It's on there.")
        self.assertTrue(self.go("app", phone__app="put it on", phone__making=self.ended))
        self.assertEqual(self.keys(), ["phone.app", "phone.making"])
        self.assertNotIn("it's on there already", [p.word for p in self.asked[0].picks])
        self.assertFalse(self.on())
        self.assertIn("put the app on a phone", [i.name for i in setup_steps.items()])

    def test_the_list_says_how_it_stands(self):
        (private_logs.HOME / "pyproject.toml").write_text('[project]\nversion = "9.9"\n')
        for change, says in (({}, "until "), ({"version": "9.8"}, "from an older version"), ({"ends": time.time() - 60}, "ran out on "),
                             ({"ends": 0}, "it's on there"), ({"made": 0}, "not yet")):
            json_state.write(private_logs.HOME / "app.json", {**self.made, **change})
            self.assertTrue(setup_phone._app_now().startswith(says), (change, setup_phone._app_now()))


class WhatTheAssistantSees(PhoneCase):
    """Through the orb's own window, where a conversation can ask what's on it."""

    def window(self, page=sw.PAGE):
        json_state.write(setup_engine.path(), {"version": 1, "done": [s.name for s in setup_steps.STEPS if s.name != "phone"],
                                               "when": {}, "answers": {"notice": {"wording": setup_steps.NOTICE_DATE,
                                                                                  "understood": "January 1"}}})
        shown, records, opened = [], [], []
        real = signals.set_setup
        self.patch(signals, "set_setup", lambda now: (records.append(now), real(now)))
        self.patch(sw.install_steps, "open_orb", lambda **_: None)

        def take():
            now = shown[-1]
            if now["view"] == "list" and not opened:
                opened.append(1)
                got = {"do": "open", "words": "add a phone"}
            elif now["view"] != "asking":
                return ""
            else:
                key = now["question"]["key"]
                if key in ("phone.scan", "phone.door"):                    # nothing's clicked: it goes on by itself
                    if key == "phone.scan":
                        self.scan()
                    end = time.monotonic() + 10
                    while shown[-1] is now and time.monotonic() < end:
                        time.sleep(0.02)
                    return '{"n": 0}\n' if shown[-1] is not now else ""
                got = {"do": "answer", "words": self.USUAL[key]}
            return json.dumps({"n": now["n"], **got}) + "\n"
        sw.Window(take, lambda line: shown.append(json.loads(line)), page).run("list")
        return shown, [r for r in records if r]

    def test_never_the_code_the_digits_or_a_name(self):
        shown, records = self.window()
        self.assertEqual(len(devices.every()), 1)
        four = phone_pair.digits(self.windows[0].code, self.phone.key)
        drawn = json.dumps(shown)
        for private in (four, "Sam's odd phone", NAME, ROWS[1]):
            self.assertIn(private, drawn)                                  # whoever is at the Mac reads it
        logs = "".join(f.read_text(errors="replace") for f in private_logs.HOME.rglob("*.log"))
        told = json.dumps(records) + json.dumps([t[:2] for t in self.told]) + "".join(self.logged) + logs
        for private in (four, "odd phone", NAME, ROWS[1], self.windows[0].code):
            self.assertNotIn(private, told)
        asked = [r for r in records if r["view"] == "asking"]
        self.assertIn("Does your phone show the same four digits?", [r["ask"] for r in asked])
        self.assertTrue(all("picture" not in r for r in records))
        self.assertNotIn(self.windows[0].code, drawn)                      # only as a picture

    def test_an_orb_from_before_it_says_so(self):
        shown, _ = self.window(page=2)
        scan = next(s["question"] for s in shown if s["question"] and s["question"]["key"] == "phone.scan")
        self.assertIn(sw.CANT_DRAW, scan["about"])

    def test_the_card_after_the_start_names_whats_left(self):
        said = []
        w = sw.Window(lambda: "", lambda line: None)
        self.patch(sw.setup_steps, "at_start", dict)
        self.patch(sw.setup_steps, "take_hold", lambda *_: True)
        self.patch(w, "_left_behind", lambda title, words=(), **k: said.append(" ".join(words)))
        here = {"home assistant": True}
        for done, has, words in ((["phone"], {}, "One thing is left: a last check"), ([], {}, "Two things are left: your phone, and a last check"),
                                 (["phone"], here, "Two things are left: Home Assistant, and a last check"),
                                 ([], here, "Three things are left: your phone, Home Assistant, and a last check"),
                                 (["phone", "Home Assistant"], here, "One thing is left: a last check"), ([], None, "Two things are left: your phone")):
            s = mock.MagicMock(question=True, finished=["start"], done=done, answers={"start": "on", "has": has})
            s.__enter__.return_value = s
            self.patch(w, "_ask", mock.Mock(side_effect=sw.Closed))
            with mock.patch.object(sw.setup_engine, "Session", return_value=s), self.assertRaises(sw.Closed):
                w._through("", "")
            self.assertIn(words, said[-1])
        self.patch(setup_phone, "app_here", lambda: False)
        with mock.patch.object(sw.setup_engine, "Session", return_value=s), self.assertRaises(sw.Closed):
            w._through("", "")
        self.assertIn("One thing is left", said[-1])                       # there's no app to put on one yet

    def test_a_terminal_window_draws_the_code(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            setup._show(setup_engine.Question("x", "?", setup_engine.WATCH, picture=tuple(ROWS), look=lambda: ((), True)))
        self.assertIn(phone_pair.drawn(ROWS), out.getvalue())


class AfterIt(PhoneCase):
    def test_its_only_called_tested_once_the_phone_has_come_back(self):
        self.assertEqual(closing_check._phone(), ([], []))
        self.go()
        self.assertIn("open its app", closing_check._phone()[1][0])
        phone = devices.every()[0]
        with mock.patch.object(devices.time, "time", return_value=phone.paired + 3600):
            devices.saw(phone)
        self.assertIn("Your phone: it reached the assistant", closing_check._phone()[0][0])

    def test_why_the_phone_cant_get_in_comes_with_what_to_do(self):
        config.change(phone={"on": True})
        self.ready(open=False, why=tailnet.SWITCHED_OFF)
        self.assertEqual(len(system_check._door()), 1)
        self.assertIn("switched off on this Mac. Click Tailscale's icon", system_check._door()[0])
        self.ready(open=False, why="something new")
        self.assertEqual(system_check._door(), ["the phone can't reach the assistant: something new"])

    def test_every_trouble_has_a_way_out(self):
        for why in (tailnet.NOT_HERE, tailnet.NOT_SIGNED_IN, tailnet.SWITCHED_OFF, tailnet.NOT_RUNNING, tailnet.NOT_SAID,
                    tailnet.NOBODYS, tailnet.NO_HTTPS):
            self.assertTrue(tw.how(why).endswith("."), why)
        self.assertEqual(tw.how(tailnet.TAGGED), "")
        self.assertEqual(tw.how("something else"), "")


class TheDates(PhoneCase):
    def setUp(self):
        super().setUp()
        config.change(phone={"on": True})
        self.signed_in, self.certificate, self.reached = NOW + timedelta(days=100), NOW + timedelta(days=60), True
        self.patch(tailnet, "signed_in_until", lambda: self.signed_in)
        self.patch(tw, "certificate_ends", lambda name, port: self.certificate)
        self.patch(alerts, "owner", lambda title, text, **k: self.told.append((title, text, k)) or {"mac": self.reached})
        self.patch(alerts, "in_hand", lambda went: went["mac"])
        self.told.clear()

    def look(self, days=0, hour=10):
        return tw.look((NOW + timedelta(days=days)).replace(hour=hour).timestamp())

    def test_two_weeks_ahead_and_two_days_ahead_once_each(self):
        self.signed_in = NOW + timedelta(days=16)
        self.assertEqual(self.look(1), {})
        self.assertEqual(self.look(2, hour=8), {})                         # not before nine
        self.assertEqual(self.look(2), {"sign-in": "first"})
        self.assertEqual(self.look(3), {})
        self.assertEqual(self.look(14), {"sign-in": "last"})
        self.assertEqual(self.look(15), {})
        self.assertEqual({t[0] for t in self.told}, {"This Mac's Tailscale sign-in ends soon"})
        self.assertIn("Disable key expiry", self.told[0][1])

    def test_a_certificate_that_isnt_renewed(self):
        self.certificate = NOW + timedelta(days=10)
        self.assertEqual(self.look(), {"certificate": "first"})
        self.assertIn("something is stopping it", self.told[0][1])
        self.assertEqual(len(tw.problems(NOW.timestamp())), 1)
        self.assertIn("runs out in 10 days", tw.problems(NOW.timestamp())[0])
        self.certificate = NOW + timedelta(days=90)                        # renewed: nothing more to say
        self.assertEqual(self.look(1), {})
        self.assertEqual(tw.problems(NOW.timestamp()), [])

    def test_one_that_reached_nobody_is_tried_again(self):
        self.certificate, self.reached = NOW + timedelta(days=10), False
        self.assertEqual(self.look(), {})
        self.reached = True
        self.assertEqual(self.look(), {"certificate": "first"})

    def test_what_cant_be_read_is_no_news(self):
        self.certificate = NOW + timedelta(days=1)
        self.look()
        self.certificate = self.signed_in = None
        self.assertEqual(self.look(2), {})
        self.assertIn("has run out", tw.problems((NOW + timedelta(days=2)).timestamp())[0])
        self.ready(open=False)
        self.patch(tw, "certificate_ends", mock.Mock(side_effect=AssertionError))      # nobody's there to ask
        self.look(3)

    def test_a_sign_in_set_never_to_end_is_forgotten(self):
        """What the warning says to do: "Disable key expiry"."""
        self.signed_in = NOW + timedelta(days=10)
        self.assertEqual(self.look(), {"sign-in": "first"})
        back = []
        self.patch(alert_outbox, "withdraw", back.append)
        self.signed_in = tailnet.NEVER
        for _ in range(2):
            self.assertEqual(self.look(1), {})
        self.assertEqual((back, tw.problems(NOW.timestamp())), ([tw.TAGS["sign-in"]], []))
        self.assertIn("no end date", tw.status_lines()[0])

    def test_nothing_is_looked_at_with_the_phone_off(self):
        self.certificate = NOW + timedelta(days=1)
        self.look()
        self.assertTrue(tw._path().exists())
        config.change(phone={"on": False})
        self.patch(tailnet, "signed_in_until", mock.Mock(side_effect=AssertionError))
        self.assertEqual((self.look(), tw.problems(NOW.timestamp())), ({}, []))
        self.assertFalse(tw._path().exists())
        self.assertEqual(tw.status_lines(), ["The phone is switched off."])

    def test_what_it_last_saw(self):
        self.assertIn("haven't been looked at", tw.status_lines()[0])
        self.certificate = None
        self.look()
        self.assertIn("good until", tw.status_lines()[0])
        self.assertIn("no end date", tw.status_lines()[1])

    def test_the_upkeep_checks_look_once_an_hour(self):
        for name in ("vendor_status.run", "signin_expiry.run", "check_disk", "check_backups", "check_watchdog", "closing_check.look",
                     "phone_feed.look", "alert_outbox.flush"):
            where, _, what = name.rpartition(".")
            self.patch(getattr(upkeep, where) if where else upkeep, what, lambda *a, **k: None)
        looks = []
        self.patch(tw, "look", looks.append)
        for minutes in (0, 1, 59, 60, 61):
            upkeep.tick(1_800_000_000 + 60 * minutes)
        self.assertEqual(len(looks), 2)


class Dates(unittest.TestCase):
    """Read from what Tailscale and the certificate themselves say."""

    def says(self, **mine):
        got = subprocess.CompletedProcess([], 0, json.dumps({"BackendState": "Running", "Self": mine}), "")
        with mock.patch.object(tailnet, "run", return_value=got):
            return tailnet.signed_in_until()

    def test_the_macs_own_sign_in(self):
        self.assertEqual(self.says(KeyExpiry="2027-06-01T12:00:00Z"), datetime.fromisoformat("2027-06-01T12:00:00+00:00"))
        for never in ({}, {"KeyExpiry": None}, {"KeyExpiry": "0001-01-01T00:00:00Z"}):
            self.assertIs(self.says(ID="n1", **never), tailnet.NEVER)
        for unread in ({}, {"KeyExpiry": "soon"}, {"KeyExpiry": 5}, {"KeyExpiry": "2027-06-01T12:00:00"}):
            self.assertIsNone(self.says(**unread))

    def test_the_certificate(self):
        tls = mock.MagicMock()
        tls.__enter__.return_value.getpeercert.return_value = {"notAfter": "Jun  1 12:00:00 2027 GMT"}
        with mock.patch.object(tw.socket, "create_connection") as to, mock.patch.object(tw.ssl, "create_default_context") as made:
            made.return_value.wrap_socket.return_value = tls
            self.assertEqual(tw.certificate_ends(NAME, 443), datetime.fromisoformat("2027-06-01T12:00:00+00:00"))
            self.assertEqual(to.call_args.args[0], (NAME, 443))
            self.assertEqual(made.return_value.wrap_socket.call_args.kwargs, {"server_hostname": NAME})
            tls.__enter__.return_value.sendall.assert_not_called()
            to.side_effect = OSError
            self.assertIsNone(tw.certificate_ends(NAME, 443))


if __name__ == "__main__":
    unittest.main()
