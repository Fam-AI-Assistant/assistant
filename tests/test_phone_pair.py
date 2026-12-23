# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Adding the owner's phone at the Mac: the one-time code, the four digits, the
owner's yes, and everything that stops anybody else. The door is real, on a
port macOS picked; the phone, Tailscale and macOS's drawing are stand-ins."""
import contextlib
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests.test_phone_door import ALEXS, APhone, DoorCase, FROM_SERVE, LINE, LOGIN, NAME

from assistant import (
    alerts, apns, config, devices, heartbeat, household as hh, json_state, line_walls_check, lockdown, messages, phone_door, phone_pair, private_logs,
    setup_people)


class PairCase(DoorCase):
    """Everything ready for a phone to be added, and none added yet."""

    def setUp(self):
        super().setUp()
        devices.start_over()
        config.change(phone={"on": True})
        self.ready()
        self.patch(alerts, "email_problem", lambda: "")
        self.phone = APhone("Sam's odd phone")

    def ready(self, **changed):
        for name in (heartbeat.PROGRAM, heartbeat.PHONE):
            heartbeat.beat(name)
        json_state.write(phone_door._state_path(), {"open": True, "why": "", "name": NAME, "port": 443, **changed})

    def window(self, who=""):
        w = phone_pair.Window(who)
        self.addCleanup(w.close)
        return w

    def pair(self, code, phone=None, signer=None, key=None, login=LOGIN, **said):
        phone = phone or self.phone
        body = json.dumps({"key": key or phone.key, "code": code, "name": phone.name, **said}).encode()
        status, _, got = self.send("POST", "/pair", {**FROM_SERVE, **(signer or phone).headers("POST", "/pair", body),
                                                     "X-Phone": phone.id, "Tailscale-User-Login": login}, body)
        return status, json.loads(got)


class Pairing(PairCase):
    def test_from_the_code_to_the_first_question(self):
        w = self.window()
        says = json.loads(w.says)
        self.assertEqual(says, {"assistant": 1, "host": NAME, "port": 443, "code": w.code})      # and never a key
        self.assertGreaterEqual(len(w.code), 22)
        self.assertIsNone(w.phone())
        self.assertEqual(self.ask()[0], 401)
        self.assertEqual(self.pair(w.code), (200, {"state": "waiting"}))
        name, digits = w.phone()
        self.assertEqual((name, digits), ("Sam's odd phone", phone_pair.digits(w.code, self.phone.key)))
        self.assertRegex(digits, r"^\d{4}$")
        self.assertEqual(devices.every(), [])                              # nothing until the yes
        self.assertEqual(self.ask()[0], 401)
        self.assertIn("Added", w.answer(True, digits))
        self.assertEqual(self.pair(w.code), (200, {"state": "in", "assistant": "Juniper"}))      # an answer lost on the way
        self.assertEqual(self.pair(w.code)[1]["state"], "in")
        self.assertEqual(self.ask()[0], 200)
        one = devices.every()[0]
        self.assertEqual((one.line, one.person, one.tier), (LINE, "sam", "owner"))
        self.assertEqual([(t[0], t[2]["security"]) for t in self.told], [("A phone was added", True)])
        w.close()
        self.assertEqual(self.pair(w.code)[0], 404)                        # no window, no /pair
        self.assertFalse(phone_pair._path().exists())

    def test_the_first_phone_makes_the_line(self):
        data = json.loads(json.dumps(hh.raw()))
        del data["lines"][LINE]
        hh.save(data)
        w = self.window()
        self.pair(w.code)
        w.answer(True, w.phone()[1])
        self.assertEqual(devices.every()[0].line, LINE)
        self.assertEqual(self.ask()[0], 200)
        self.assertTrue(hh.may(LINE, "mail"))
        self.assertFalse(hh.may(LINE, "other_services"))
        self.assertNotIn("odd", lockdown.about(LINE))                      # it isn't told what the phone is called

    def test_no(self):
        w = self.window()
        self.pair(w.code)
        self.assertEqual(w.answer(False, w.phone()[1]), "Not added.")
        self.assertEqual(self.pair(w.code)[1], {"state": "no"})
        with self.assertRaises(phone_pair.CantPair):
            w.answer(True, phone_pair.digits(w.code, self.phone.key))
        self.assertEqual((devices.every(), self.told), ([], []))

    def test_a_yes_is_only_for_the_phone_they_saw(self):
        w = self.window()
        self.pair(w.code)
        other = next(f"{n:04d}" for n in range(3) if f"{n:04d}" != w.phone()[1])
        with self.assertRaises(phone_pair.CantPair):
            w.answer(True, other)
        self.assertEqual(self.pair(w.code, phone=APhone())[1], {"state": "another phone"})        # one phone to a code
        self.assertEqual(w.phone()[0], "Sam's odd phone")
        self.assertEqual(devices.every(), [])

    def test_five_wrong_codes_close_it(self):
        w = self.window()
        for n in range(phone_pair.WRONG_MOST - 1):
            self.assertEqual(self.pair("wrong")[1], {"state": "no"}, n)
        self.assertEqual(self.pair("wrong")[1], {"state": "closed"})
        self.assertEqual(self.pair(w.code)[0], 401)                        # the right one too
        with self.assertRaisesRegex(phone_pair.CantPair, "five wrong codes"):
            w.phone()
        w.close()
        self.assertIsNone(self.window().phone())                           # and they can start again

    def test_ten_minutes(self):
        w = self.window()
        self.pair(w.code)
        digits = w.phone()[1]
        kept = json_state.read(phone_pair._path(), {})
        json_state.write(phone_pair._path(), {**kept, "until": 1})
        w.until = 1
        self.assertFalse(phone_pair.window_open())
        self.assertEqual(self.pair(w.code)[0], 401)
        with self.assertRaisesRegex(phone_pair.CantPair, "ten minutes"):
            w.answer(True, digits)
        json_state.write(phone_pair._path(), {**kept, "phone": None})
        with self.assertRaisesRegex(phone_pair.CantPair, "ten minutes"):
            w.phone()

    def test_a_phone_can_only_bring_its_own_key(self):
        w, other = self.window(), APhone()
        self.assertEqual(self.pair(w.code, signer=other)[0], 401)
        self.assertEqual(self.pair(w.code, key=other.key)[0], 401)
        self.assertEqual(self.pair(w.code, key="AAAA")[0], 401)
        self.assertEqual(self.pair(w.code, login="robin@example.com")[0], 403)
        self.assertEqual(self.pair(["x"])[1], {"state": "no"})
        self.assertEqual(self.pair(w.code, key=5)[0], 401)
        self.assertEqual(self.pair(w.code, name={"<b>": 1})[1], {"state": "waiting"})
        self.assertEqual(w.phone()[0], "' b ' 1")
        w.answer(False, w.phone()[1])
        h = {**FROM_SERVE, **self.phone.headers("POST", "/pair", b"[]")}
        self.assertEqual(self.send("POST", "/pair", h, b"[]")[0], 400)
        self.assertEqual(devices.every(), [])

    def test_a_window_that_was_killed_is_closed(self):
        w = self.window()
        self.assertTrue(phone_pair.window_open())
        w._held.close()                                                    # as macOS does when a program ends
        self.assertFalse(phone_pair.window_open())
        self.assertEqual(self.pair(w.code)[0], 401)

    def test_one_window_at_a_time(self):
        self.window()
        with self.assertRaisesRegex(phone_pair.CantPair, "another window"):
            phone_pair.Window()

    def test_the_household_changed_meanwhile(self):
        w = self.window()
        self.pair(w.code)
        data = json.loads(json.dumps(hh.raw()))
        data["people"]["sam"]["tier"], data["people"]["alex"]["tier"] = "adult", "owner"
        hh.save(data)
        with self.assertRaisesRegex(phone_pair.CantPair, "household changed"):
            w.answer(True, w.phone()[1])
        self.assertEqual(devices.every(), [])

    def test_the_code_the_digits_and_the_name_stay_in_that_folder(self):
        w = self.window()
        self.pair("wrong")
        self.pair(w.code)
        digits = w.phone()[1]
        w.answer(True, digits)
        self.ask()
        said = "\n".join([*self.logged, *(f"{t[0]} {t[1]} {t[2]}" for t in self.told), lockdown.about(LINE), lockdown.about("mac")])
        for private in (w.code, digits, "odd phone", self.phone.id):
            self.assertNotIn(private, said)
        for f in private_logs.HOME.rglob("*"):
            if f.is_file() and private_logs.HOME / "phone" not in f.parents:
                text = f.read_text(errors="replace")
                self.assertFalse([x for x in (w.code, "odd phone") if x in text], f)
        self.assertNotIn(w.code, phone_pair._path().read_text())           # and on disk, only what it hashes to
        for f in (private_logs.HOME / "phone").iterdir():
            self.assertTrue(private_logs.is_private(f), f)


class SomebodyElses(PairCase):
    """Another adult's phone. The answers about them are in, and the walls hold, unless a test says otherwise."""

    def setUp(self):
        super().setUp()
        hh.answer("alex", on=["web_search"])
        self.walls = {"ok": True}
        self.patch(line_walls_check, "check", lambda *a: self.walls)
        self.phone = APhone("Alex's odd phone", ALEXS)

    def pair(self, code, login=ALEXS, **more):
        return super().pair(code, login=login, **more)

    def test_from_the_code_to_the_first_question(self):
        self.assertEqual(self.pair("x")[0], 403)                           # before there's a window, nobody else's login gets this far
        w = self.window("alex")
        self.assertNotIn("alex", w.says.lower())                           # the code doesn't say who
        self.assertEqual(self.pair(w.code), (200, {"state": "waiting"}))
        self.assertEqual((w.login(), w.whose()), (ALEXS, "Alex Example's, an adult here"))
        self.assertIn("Added", w.answer(True, w.phone()[1]))
        self.assertEqual(self.pair(w.code)[1]["state"], "in")
        w.close()
        one = devices.every()[0]
        self.assertEqual((one.line, one.person, one.tier), ("alex-phone", "alex", "adult"))
        self.assertEqual(json.loads(self.ask()[2])["person"], "Alex Example")
        self.assertEqual(self.ask(extra={"Tailscale-User-Login": LOGIN})[0], 401)
        (title, text, how), = [t for t in self.told if t[0] == "A phone was added"]
        self.assertTrue(how["security"])
        self.assertIn("for Alex Example", text)
        for private in ("Alex", ALEXS, "odd phone"):
            self.assertNotIn(private, how["on_screen"])
        self.assertNotIn(ALEXS, text)

    def test_the_login_is_kept_nowhere(self):
        w = self.window("alex")
        self.pair(w.code)
        w.answer(True, w.phone()[1])
        w.close()
        self.ask()
        self.assertNotIn(ALEXS, "\n".join([*self.logged, *(f"{t}" for t in self.told), lockdown.about("alex-phone")]))
        for f in private_logs.HOME.rglob("*"):
            if f.is_file():
                self.assertNotIn(ALEXS, f.read_text(errors="replace"), f)

    def test_signed_in_as_the_owner_closes_it(self):
        w = self.window("alex")
        self.assertEqual(self.pair(w.code, login=LOGIN), (200, {"state": "closed"}))      # the phone isn't told why
        with self.assertRaisesRegex(phone_pair.CantPair, "signed in to Tailscale as you"):
            w.phone()
        with self.assertRaises(phone_pair.CantPair):
            w.answer(True, phone_pair.digits(w.code, self.phone.key))
        self.assertEqual(devices.every(), [])

    def test_one_login_for_two_people(self):
        data = json.loads(json.dumps(hh.raw()))
        data["people"]["kim"] = {"name": "Kim Example", "tier": "adult"}
        hh.save(data)
        hh.answer("kim", on=["web_search"])
        hh.phone_line("kim")
        APhone("Kim's phone", ALEXS).paired("kim-phone")
        w = self.window("alex")
        self.assertEqual(self.pair(w.code)[1], {"state": "closed"})
        with self.assertRaisesRegex(phone_pair.CantPair, "same Tailscale login as somebody else"):
            w.phone()
        w.close()
        devices.start_over()
        w = self.window("alex")                                            # or it came in while this window was open
        self.pair(w.code)
        APhone("Kim's phone", ALEXS).paired("kim-phone")
        with self.assertRaisesRegex(phone_pair.CantPair, "same Tailscale login"):
            w.answer(True, w.phone()[1])
        self.assertEqual([p.person for p in devices.every()], ["kim"])

    def test_two_phones_of_one_persons_are_fine(self):
        for name in ("One", "Two"):
            self.phone = APhone(name, ALEXS)
            w = self.window("alex")
            self.pair(w.code)
            w.answer(True, w.phone()[1])
            w.close()
        self.assertEqual({p.line for p in devices.every()}, {"alex-phone"})
        self.assertEqual(len(devices.every()), 2)

    def test_they_hear_of_another_one(self):
        """Somebody at the Mac could add their own as somebody else's, and read along."""
        said = []
        self.patch(alerts, "adult", lambda who, title, text, **how: said.append((who, title, text, how)) or {})
        for name in ("One", "Two"):
            self.assertEqual(said, [])
            self.phone = APhone(f"The {name} phone", ALEXS)
            w = self.window("alex")
            self.pair(w.code)
            w.answer(True, w.phone()[1])
            w.close()
        (who, title, text, how), = said
        self.assertEqual((who, title, how["every_way"], how["packet"]["origin"]), ("alex", "Another phone was added for you", True, "code"))
        self.assertIn("ask Sam", text)
        for private in ("Two phone", ALEXS, self.phone.id):
            self.assertNotIn(private, repr(said))
        self.assertEqual(len([t for t in self.told if t[0] == "A phone was added"]), 2)      # and the owner hears of each

    def test_a_child_hears_of_another_one(self):
        hh.answer("robin", own_phone=True, on=["web_search"])
        pushed = []
        self.patch(apns, "message", lambda *a, **how: pushed.append(a) or True)
        for name in ("One", "Two"):
            self.assertEqual(messages.all_of("robin-phone"), [])
            self.phone = APhone(name, "robin@example.com")
            w = self.window("robin")
            self.pair(w.code, login="robin@example.com")
            w.answer(True, w.phone()[1])
            w.close()
        one, = messages.all_of("robin-phone")
        self.assertEqual(one["title"], "Another phone was added for you")
        self.assertIn("ask a grown-up", one["body"])
        self.assertEqual(pushed, [("robin-phone", one["id"], one["title"], "Open the app to read it.")])

    def test_the_owners_window_never_takes_another_login(self):
        w = self.window()
        self.assertEqual(self.pair(w.code)[0], 403)
        self.assertIsNone(w.phone())
        self.assertFalse(phone_pair.for_somebody_else())

    def test_the_walls_are_looked_at_before_the_code_and_at_the_yes(self):
        self.walls = {"ok": False}
        self.assertIn("line_walls_check", phone_pair.why_not("alex"))
        self.assertEqual(phone_pair.why_not(), "")                         # the owner's own doesn't wait for it
        with self.assertRaises(phone_pair.CantPair):
            self.window("alex")
        self.walls = {"ok": True}
        w = self.window("alex")
        self.pair(w.code)
        for self.walls in ({"ok": False}, None):
            with self.assertRaisesRegex(phone_pair.CantPair, "can reach what"):
                w.answer(True, w.phone()[1])
            self.assertEqual(devices.every(), [])
        self.walls = {"ok": True}
        self.assertIn("Added", w.answer(True, w.phone()[1]))

    def test_who_cant(self):
        self.assertIn("haven't said this child may", phone_pair.why_not("robin"))
        self.assertIn("haven't said this guest may", phone_pair.why_not("jo"))
        self.assertIn("nobody here", phone_pair.why_not("somebody"))
        for who in ("robin", "jo", "somebody"):
            with self.assertRaises(phone_pair.CantPair):
                phone_pair.Window(who)
        hh.save(json.loads(json.dumps({**hh.raw(), "people": {**hh.raw()["people"], "alex": {"name": "Alex Example", "tier": "adult"}}})))
        self.assertIn("haven't said yet", phone_pair.why_not("alex"))

    def test_a_childs_or_a_guests_once_the_owner_has_said_so(self):
        for who, kind in (("robin", "a child"), ("jo", "a guest")):
            hh.answer(who, on=["web_search"])                              # everything else answered isn't that
            self.assertIn("may have a phone of their own", phone_pair.why_not(who))
            hh.answer(who, own_phone=True)
            self.assertEqual(phone_pair.why_not(who), "")
            login = f"{who}@example.com"
            self.phone = APhone(f"{who}'s odd phone", login)
            w = self.window(who)
            self.assertIn(kind + " here", w.whose())
            self.assertEqual(self.pair(w.code, login=login)[1], {"state": "waiting"})
            w.answer(True, w.phone()[1])
            w.close()
            self.assertEqual(self.ask()[0], 200)
            hh.answer(who, own_phone=False)                                # and it's shut at the door by the same answer
            self.assertEqual(self.ask()[0], 401)

    def test_a_childs_phone_signed_in_as_the_owner(self):
        hh.answer("robin", own_phone=True, on=["web_search"])
        self.phone = APhone("Robin's odd phone", LOGIN)
        w = self.window("robin")
        self.assertEqual(self.pair(w.code, login=LOGIN)[1], {"state": "closed"})
        with self.assertRaisesRegex(phone_pair.CantPair, "signed in to Tailscale as you"):
            w.phone()
        self.assertEqual(devices.every(), [])

    def test_they_changed_while_it_was_open(self):
        w = self.window("alex")
        self.pair(w.code)
        data = json.loads(json.dumps(hh.raw()))
        data["people"]["alex"]["tier"] = "kid"
        hh.save(data)
        with self.assertRaisesRegex(phone_pair.CantPair, "household changed"):
            w.answer(True, w.phone()[1])
        self.assertEqual(devices.every(), [])

    def test_taken_off_says_whose_but_not_on_the_screen(self):
        self.phone.paired("alex-phone")
        self.assertIn("Alex Example's, added", phone_pair.about(devices.every()[0]))
        self.assertIn("stop sharing", phone_pair.then(devices.every()[0]))
        phone_pair.take_off(self.phone.id)
        (title, text, how), = self.told
        self.assertIn("It was Alex Example's", text)
        self.assertNotIn("Alex", f"{title} {how['on_screen']}")


class WhyNot(PairCase):
    def test_what_stops_it(self):
        self.assertEqual(phone_pair.why_not(), "")
        with mock.patch.object(alerts, "email_problem", lambda: "no email has been tested"):
            self.assertIn("couldn't reach you", phone_pair.why_not())
            with self.assertRaises(phone_pair.CantPair):
                phone_pair.Window()
        self.ready(open=False, why="Tailscale is switched off on this Mac")
        self.assertIn("Tailscale", phone_pair.why_not())
        self.ready(open=False)
        self.assertIn("isn't open yet", phone_pair.why_not())
        self.ready()
        heartbeat.forget(heartbeat.PROGRAM)
        self.assertIn("isn't running", phone_pair.why_not())
        self.ready()
        private_logs.write(devices.path(), "{oops")
        self.assertIn("list of phones", phone_pair.why_not())
        devices.start_over()
        config.change(phone={"on": False})
        self.assertIn("switched off", phone_pair.why_not())
        private_logs.write(hh.path(), "{oops")
        self.assertIn("household file", phone_pair.why_not())


# ---- the picture, and the command ----------------------------------------------------------------------------

class Terminal(PairCase):
    def draws(self, does):
        """Stands in for macOS's own drawing program."""
        fd, path = tempfile.mkstemp(prefix="osascript-")
        with os.fdopen(fd, "w") as f:
            f.write(f"#!{sys.executable}\nimport sys\n{does}\n")
        os.chmod(path, stat.S_IRWXU)
        self.addCleanup(os.unlink, path)
        self.patch(phone_pair, "OSASCRIPT", path)

    def run_it(self, *argv, answers=(), terminal=True, env=()):
        out, answers = io.StringIO(), list(answers)
        out.isatty = lambda: terminal
        clean = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE")}
        with mock.patch.object(sys, "stdin", mock.Mock(isatty=lambda: terminal)), contextlib.redirect_stdout(out), \
                mock.patch.dict(os.environ, {**clean, **dict(env)}, clear=True), \
                mock.patch("builtins.input", lambda q="": print(q) or answers.pop(0)):
            code = phone_pair.main(list(argv))
        return code, out.getvalue()

    def test_the_picture(self):
        w = self.window()
        self.draws("print('\\n'.join(['10' * 11 + '1'] * 23)) if '\"code\"' in sys.stdin.read() and 'code\"' not in str(sys.argv) else 0")
        rows = w.picture()                                                 # said to it, not in words any account can see
        self.assertEqual((len(rows), {len(r) for r in rows}), (23, {23}))
        shown = phone_pair.drawn(rows).splitlines()
        self.assertEqual({len(x) for x in shown}, {len(shown[0])})
        self.assertEqual(shown[0], "\033[30;107m" + " " * 29 + "\033[0m")   # the white edge a camera needs
        for does in ("print('no')", "sys.exit(1)", "print('\\n'.join(['1' * 23] * 22))"):
            self.draws(does)
            with self.assertRaises(phone_pair.CantPair):
                w.picture()

    def test_adding_one_there(self):
        self.draws("print('\\n'.join(['10' * 11 + '1'] * 23))")
        real, self.seen = phone_pair.Window, []

        def window(who=""):
            self.seen.append(real(who))
            return self.seen[-1]
        self.patch(phone_pair, "Window", window)
        self.patch(phone_pair.time, "sleep", lambda s: self.pair(self.seen[-1].code) if s == 1 else None)
        with mock.patch.object(phone_pair._add, "__defaults__", (lambda q: print(q) or ("1" if "number" in q else "yes"), phone_pair.time.sleep)):
            code, said = self.run_it()
        self.assertEqual(code, 0)
        self.assertIn("1. yours\n  2. Alex Example's, an adult\n  3. Robin Example's, a child\n  4. Jo Example's, a guest", said)
        self.assertIn(phone_pair.digits(self.seen[0].code, self.phone.key), said)
        self.assertIn("Added", said)
        self.assertNotIn(self.seen[0].code, said)                          # it's in the picture only
        self.assertFalse(phone_pair.window_open())
        self.assertEqual(self.ask()[0], 200)

    def test_adding_somebody_elses_there(self):
        self.patch(line_walls_check, "check", lambda *a: {"ok": True})
        self.phone = APhone("Alex's odd phone", ALEXS)
        self.draws("print('\\n'.join(['10' * 11 + '1'] * 23))")
        real, self.seen, asked = phone_pair.Window, [], []
        self.patch(phone_pair, "Window", lambda who="": self.seen.append(real(who)) or self.seen[-1])
        self.patch(phone_pair.time, "sleep", lambda s: self.pair(self.seen[-1].code, login=ALEXS) if s == 1 else None)
        said_yes = (lambda q: print(q) or ("2" if "number" in q else "yes"), phone_pair.time.sleep)
        with mock.patch.object(phone_pair._add, "__defaults__", said_yes), \
                mock.patch.object(setup_people, "at_the_keyboard", lambda who, **k: asked.append((who, k)) or False):
            code, said = self.run_it()
        self.assertEqual((code, self.seen, asked), (1, [], [("alex", {"for_a_phone": True})]))     # not answered, so no code
        self.assertIn("No phone was added", said)
        hh.answer("alex", on=["web_search"])
        with mock.patch.object(phone_pair._add, "__defaults__", said_yes), \
                mock.patch.object(setup_people, "at_the_keyboard", lambda who, **k: True):
            code, said = self.run_it()
        self.assertEqual(code, 0, said)
        self.assertIn(f"signed in to Tailscale as {ALEXS}", said)
        self.assertIn("Alex Example's, an adult here", said)
        self.assertEqual([p.person for p in devices.every()], ["alex"])

    def only_sam(self):
        was = json.loads(json.dumps(hh.raw()))
        hh.save({**was, "people": {"sam": was["people"]["sam"]}, "lines": {"mac": was["lines"]["mac"]}})

    def test_the_answers_again(self):
        asked, typed = [], ["4", "no", "1"]
        with mock.patch.object(setup_people, "at_the_keyboard", lambda who, **k: asked.append(who) or True), \
                mock.patch.object(phone_pair._answers, "__defaults__", (lambda q: typed.pop(0),)):
            code, said = self.run_it("answers")
            self.assertEqual((code, asked), (0, ["alex"]))
            self.assertNotIn("yours", said)
            self.assertIn("a number from 1 to 3", said)
            self.only_sam()
            self.assertEqual(self.run_it("answers")[0], 1)
        self.assertEqual(asked, ["alex"])

    def test_alone_nobody_is_asked_whose_it_is(self):
        self.only_sam()
        with contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual(phone_pair._who(lambda q: self.fail(q)), "")
        self.assertEqual(said.getvalue(), "")

    def test_only_typed_by_the_owner(self):
        for how in ({"terminal": False}, {"env": {"CLAUDECODE": "1"}}, {"env": {"CLAUDE_CODE_ENTRYPOINT": "cli"}}):
            for argv in ((), ("list",), ("answers",), ("off", "1")):
                code, said = self.run_it(*argv, **how)
                self.assertEqual(code, 1)
                self.assertIn("never from Claude Code", said)
        self.assertEqual(self.run_it("on")[0], 2)
        self.assertEqual(self.run_it("off")[0], 2)

    def test_the_list_and_taking_one_off(self):
        self.assertIn("No phone", self.run_it("list")[1])
        self.phone.paired()
        self.assertIn("1. Sam's odd phone, added", self.run_it("list")[1])
        self.assertEqual(self.run_it("off", "2")[0], 1)
        self.assertEqual(self.run_it("off", "1", answers=["no"])[0], 1)
        self.assertEqual(len(devices.every()), 1)
        code, said = self.run_it("off", "1", answers=["yes"])
        self.assertEqual((code, devices.every()), (0, []))
        self.assertIn("Tailscale's admin page", said)                      # the second step
        self.assertEqual(self.ask()[0], 401)
        private_logs.write(devices.path(), "{oops")
        code, said = self.run_it("list")
        self.assertEqual(code, 1)
        self.assertIn("list of phones", said)

    def test_stopped_just_after_the_yes(self):
        def stopped(*_):
            self.phone.paired()
            raise KeyboardInterrupt
        self.patch(phone_pair, "_add", stopped)
        self.assertIn("The phone was added", self.run_it()[1])
        self.assertIn("Nothing was added", self.run_it()[1])               # it was in already
        w = self.window()
        self.phone = APhone()
        self.pair(w.code)
        digits, real = w.phone()[1], json_state.write
        with mock.patch.object(phone_pair.json_state, "write", lambda path, data: real(path, data)
                               if path != phone_pair._path() else (_ for _ in ()).throw(OSError())):
            self.assertIn("Added", w.answer(True, digits))
        self.assertEqual([t[0] for t in self.told], ["A phone was added"])

    def test_starting_a_damaged_list_over(self):
        private_logs.write(devices.path(), "{oops")
        self.assertIn("start-over", self.run_it("list")[1])
        self.assertEqual(self.run_it("start-over", answers=["no"])[0], 1)
        self.assertEqual(devices.path().read_text(), "{oops")
        self.assertEqual(self.run_it("start-over", answers=["yes"])[0], 0)
        self.assertEqual(devices.every(), [])
        self.assertEqual([t[0] for t in self.told], ["Every phone was taken off"])

    def test_run_as_a_program_it_refuses_here_too(self):
        got = subprocess.run([sys.executable, "-m", "assistant.phone_pair"], capture_output=True, text=True,
                             stdin=subprocess.DEVNULL, cwd=config.REPO, timeout=60)
        self.assertEqual(got.returncode, 1)
        self.assertIn("Terminal window", got.stdout)


if __name__ == "__main__":
    unittest.main()
