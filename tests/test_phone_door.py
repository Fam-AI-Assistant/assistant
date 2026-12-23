# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The phone's door: every wall a request meets, in order, and what keeps the
door open or shut. The phone, its login and Tailscale are all stand-ins made
here; the door itself is real, on a port macOS picked."""
import asyncio
import base64
import contextlib
import hashlib
import http.client
import json
import os
import shutil
import socket
import subprocess
import threading
import time
import unittest
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests.test_walls import HOUSE

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from assistant import config, devices, heartbeat, household as hh, line_walls_check, phone_door, phone_pair, private_logs, system_check, tailnet

NAME, LOGIN = "the-mac.example.test", "sam@example.com"
ME = tailnet.Me(NAME, LOGIN)
ALEXS = "alex@example.com"
LINE = "sam-phone"


class APhone:
    """What the app does: a key of its own, and every request signed with it."""

    def __init__(self, name="Sam's test phone", login=LOGIN):
        self.name, self.login = name, login
        self.secret = ec.generate_private_key(ec.SECP256R1())
        raw = self.secret.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        self.key, self.id = base64.b64encode(raw).decode(), hashlib.sha256(raw).hexdigest()[:20]

    def headers(self, method, path, body=b"", at=None, once=None):
        at = str(int(time.time() if at is None else at))
        once = once or base64.urlsafe_b64encode(os.urandom(16)).decode().rstrip("=")
        words = "\n".join(["assistant-phone-1", method, path, hashlib.sha256(body).hexdigest(), at, once])
        sig = self.secret.sign(words.encode(), ec.ECDSA(hashes.SHA256()))
        return {"X-Phone": self.id, "X-Phone-Time": at, "X-Phone-Once": once,
                "X-Phone-Signature": base64.b64encode(sig).decode()}

    def paired(self, line=LINE, login=None):
        login = self.login = login or self.login
        devices.add(self.key, self.name, line, devices.login_mark(self.id, login))
        return self


FROM_SERVE = {"Host": NAME, "Tailscale-User-Login": LOGIN, "X-Forwarded-For": "192.0.2.10", "X-Forwarded-Proto": "https"}


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Case(unittest.TestCase):
    def setUp(self):
        hh.save(HOUSE)
        self.addCleanup(shutil.rmtree, private_logs.HOME, ignore_errors=True)
        self.told, self.logged = [], []
        for where, name, fn in (
                (phone_door.alerts, "owner", lambda title, text, **k: self.told.append((title, text, k)) or {"mac": True}),
                (phone_door, "log", self.logged.append), (phone_pair, "log", self.logged.append),
                (devices, "log", self.logged.append)):
            self.patch(where, name, fn)

    def patch(self, where, name, value):
        p = mock.patch.object(where, name, value)
        p.start()
        self.addCleanup(p.stop)

    def until(self, what, most=5.0):
        end = time.monotonic() + most
        while not what() and time.monotonic() < end:
            time.sleep(0.02)
        self.assertTrue(what())


class DoorCase(Case):
    routes = phone_door.ROUTES

    def setUp(self):
        super().setUp()
        self.phone = APhone().paired()
        self.door = self.open()

    def open(self):
        door = phone_door.Server(0, ME, self.routes)
        self.addCleanup(lambda: door.shut.is_set() or door.close())
        return door

    def send(self, method, path, headers, body=b""):
        """(status, headers, body)"""
        c = http.client.HTTPConnection("127.0.0.1", self.door.server_port, timeout=5)
        try:
            c.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            for k, v in headers.items() if isinstance(headers, dict) else headers:
                c.putheader(k, v)
            if body:
                c.putheader("Content-Length", str(len(body)))
            c.endheaders(body or None)
            got = c.getresponse()
            return got.status, dict(got.getheaders()), got.read()
        finally:
            c.close()

    def ask(self, method="GET", path="/me", body=b"", phone=None, extra=(), without=(), **signing):
        phone = phone or self.phone
        h = {**FROM_SERVE, "Tailscale-User-Login": phone.login, **phone.headers(method, path, body, **signing), **dict(extra)}
        return self.send(method, path, {k: v for k, v in h.items() if k not in without}, body)

    def refused(self, got, status):
        self.assertEqual((got[0], json.loads(got[2])),
                         (status, phone_door.NOT_PAIRED if status == 401 else phone_door.NOTHING))


# ---- who gets in ------------------------------------------------------------------------------------

class Walls(DoorCase):
    def test_a_paired_phone(self):
        status, headers, body = self.ask()
        self.assertEqual(status, 200)
        got = json.loads(body)
        self.assertEqual((got["assistant"], got["person"], got["name"]), ("Juniper", "Sam Example", "Sam's test phone"))
        self.assertEqual(set(got["menu"]), set(hh.PHONE_ITEMS))
        self.assertEqual((headers["Cache-Control"], headers["X-Content-Type-Options"]), ("no-store", "nosniff"))
        self.assertNotIn("Set-Cookie", headers)
        self.assertFalse([h for h in headers if h.startswith("Access-Control")])

    def test_it_only_listens_inside_this_mac(self):
        self.assertEqual(self.door.server_address[0], "127.0.0.1")
        self.assertEqual(set(config.DEFAULTS["phone"]), {"on", "port", "address_port", "address_to"})      # no setting for where
        self.assertFalse(config.DEFAULTS["phone"]["on"])

    def test_alive_says_yes_inside_the_mac_and_nothing_else(self):
        self.assertTrue(phone_door.alive(self.door.server_port))
        status, _, body = self.send("GET", "/alive", {})
        self.assertEqual((status, body), (200, b"yes"))
        self.refused(self.send("GET", "/alive", {"X-Forwarded-For": "192.0.2.10"}), 403)
        self.refused(self.send("GET", "/alive", FROM_SERVE), 401)         # from the phone's side it's a path like any other
        self.refused(self.send("POST", "/alive", {}), 403)
        self.assertFalse(phone_door.alive(free_port()))

    def test_only_the_owners_login_by_our_name_and_never_a_web_page(self):
        good = {**FROM_SERVE, **self.phone.headers("GET", "/me")}
        for what, headers in (
                ("no login", {k: v for k, v in good.items() if k != "Tailscale-User-Login"}),
                ("an empty one", {**good, "Tailscale-User-Login": " "}),
                ("another", {**good, "Tailscale-User-Login": "robin@example.com"}),
                ("two", [*good.items(), ("Tailscale-User-Login", LOGIN)]),
                ("Funnel", {**good, "Tailscale-Funnel-Request": "?1"}),
                ("another name", {**good, "Host": "elsewhere.example.test"}),
                ("a number", {**good, "Host": "127.0.0.1"}),
                ("a longer name", {**good, "Host": NAME + ".example.com"}),
                ("no name", {k: v for k, v in good.items() if k != "Host"}),
                ("a web page", {**good, "Origin": f"https://{NAME}"}),
                ("a page that won't say", {**good, "Origin": "null"}),
                ("a picture in a page", {**good, "Sec-Fetch-Site": "cross-site"})):
            with self.subTest(what):
                self.refused(self.send("GET", "/me", headers), 403)
        self.assertEqual(self.ask(extra={"Host": NAME.upper() + ":8443", "Tailscale-User-Login": LOGIN.upper()})[0], 200)

    def test_only_a_phone_that_signs(self):
        for what, how in (("nobody we know", {"phone": APhone()}), ("no signature", {"without": ("X-Phone-Signature",)}),
                          ("no id", {"without": ("X-Phone",)}), ("too old", {"at": time.time() - 330}),
                          ("ahead", {"at": time.time() + 330}), ("no time", {"without": ("X-Phone-Time",)}),
                          ("nonsense", {"extra": {"X-Phone-Signature": "AAAA"}}),
                          ("not a number once", {"once": "x"})):
            with self.subTest(what):
                self.refused(self.ask(**how), 401)
        other = APhone().paired()
        self.refused(self.ask(extra={"X-Phone": other.id}), 401)          # one phone's signature under another's id

    def test_a_signature_is_for_that_one_request(self):
        h = self.phone.headers("GET", "/me")
        for method, path, body in (("POST", "/me", b""), ("GET", "/me?x=1", b""), ("GET", "/me", b"hello"),
                                   ("POST", "/leave", b"")):
            self.refused(self.send(method, path, {**FROM_SERVE, **h}, body), 401)
        self.assertEqual(self.send("GET", "/me", {**FROM_SERVE, **h})[0], 200)
        self.refused(self.send("GET", "/me", {**FROM_SERVE, **h}), 401)       # not twice
        self.door.close()
        self.door = self.open()
        self.refused(self.send("GET", "/me", {**FROM_SERVE, **h}), 401)       # nor after a restart
        self.assertEqual(self.ask()[0], 200)

    def test_nothing_gets_in_that_cant_be_written_down(self):
        with mock.patch.object(phone_door.private_logs, "append", side_effect=OSError):
            with self.assertRaises((OSError, http.client.HTTPException)):
                self.ask()
        self.assertEqual(self.ask()[0], 200)

    def test_old_numbers_go(self):
        once = phone_door.Once(1000.0)
        self.assertTrue(once.take("a", "x", 1000, 1000))
        self.assertFalse(once.take("a", "x", 1000, 1001))
        self.assertTrue(once.take("b", "x", 1000, 1001))
        self.assertTrue(once.take("a", "y", 1400, 1400))
        self.assertEqual(len(phone_door.Once(1400.0)._used), 1)

    def test_a_damaged_list_of_them_isnt_a_way_in_or_the_end_of_it(self):
        h = self.phone.headers("GET", "/me", at=time.time() - 5)
        self.door.close()
        phone_door.Once()._path.write_bytes(b"\xff\xfe oops")
        self.door = self.open()
        self.refused(self.send("GET", "/me", {**FROM_SERVE, **h}), 401)       # it may have been used
        time.sleep(1.1)
        self.assertEqual(self.ask()[0], 200)

    def test_its_line_is_read_fresh(self):
        self.assertEqual(self.ask()[0], 200)
        for part, which, what, now in (("lines", LINE, "person", "robin"), ("people", "sam", "tier", "adult")):
            data = json.loads(json.dumps(HOUSE))
            data[part][which][what] = now
            if part == "people":
                data["people"]["alex"]["tier"] = "owner"
            hh.save(data)
            self.refused(self.ask(), 401)
            hh.save(HOUSE)
            self.assertEqual(self.ask()[0], 200)
        private_logs.write(hh.path(), "{oops")
        self.refused(self.ask(), 401)
        hh.save(HOUSE)
        private_logs.write(devices.path(), "{oops")
        self.refused(self.ask(), 401)

    def test_one_taken_off_while_it_was_still_sending(self):
        h = {**FROM_SERVE, **self.phone.headers("GET", "/me", b"hello"), "Content-Length": "5"}
        with socket.create_connection(("127.0.0.1", self.door.server_port), timeout=5) as s:
            s.sendall(b"GET /me HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in h.items()).encode() + b"\r\nhell")
            time.sleep(0.1)
            devices.remove(self.phone.id)
            s.sendall(b"o")
            self.assertIn(b" 401 ", s.recv(1000).split(b"\r\n")[0])

    def test_leaving_is_answered_however_long_telling_the_owner_takes(self):
        self.patch(phone_door, "SWEEP_S", 0.02)
        self.door.close()
        self.door = self.open()
        done = threading.Event()
        self.addCleanup(done.set)
        self.patch(phone_door.alerts, "owner", lambda *a, **k: done.wait(5))
        began = time.monotonic()
        status, _, body = self.ask("POST", "/leave")
        self.assertEqual((status, json.loads(body)), (200, {"ok": True}))
        self.assertLess(time.monotonic() - began, 2)
        self.refused(self.ask(), 401)

    def test_one_taken_off(self):
        other = APhone().paired()
        self.assertTrue(devices.remove(self.phone.id))
        self.refused(self.ask(), 401)
        self.assertEqual(self.ask(phone=other)[0], 200)                   # the other one still works
        self.assertEqual(self.ask("POST", "/leave", phone=other)[0], 200)
        self.refused(self.ask(phone=other), 401)
        self.assertEqual(devices.every(), [])
        self.assertEqual([t[0] for t in self.told], ["A phone was taken off"])

    def test_another_login(self):
        """Refused either way. Only a phone of ours that signs it is worth telling about, once a day."""
        elses = {"Tailscale-User-Login": "robin@example.com"}
        self.refused(self.ask(phone=APhone(), extra=elses), 403)
        self.assertEqual(self.told, [])
        for _ in range(3):
            self.refused(self.ask(extra=elses), 403)
        self.until(lambda: self.told)
        time.sleep(0.05)
        self.assertEqual([t[0] for t in self.told], ["A paired phone asked with another Tailscale login"])
        self.assertTrue(self.told[0][2]["security"])

    def test_the_mac_signed_in_as_somebody_else(self):
        self.door.me = tailnet.Me(NAME, "robin@example.com")
        self.refused(self.ask(extra={"Tailscale-User-Login": "robin@example.com"}), 401)
        self.until(lambda: self.told)

    def test_bad_signatures_make_one_alert_a_day(self):
        for _ in range(phone_door.BAD_MOST + 1):
            self.ask(without=("X-Phone",))                                # something lost, not something trying
        for _ in range(phone_door.BAD_MOST - 1):
            self.ask(phone=APhone())
        time.sleep(0.05)
        self.assertEqual(self.told, [])
        for _ in range(4):
            self.ask(extra={"X-Phone-Signature": "AAAA"})
        self.until(lambda: self.told)
        time.sleep(0.05)
        self.assertEqual([t[0] for t in self.told], ["Somebody tried the phone's door"])

    def test_knocking_doesnt_fill_the_log(self):
        for _ in range(20):
            self.ask(extra={"Tailscale-User-Login": "robin@example.com"}, phone=APhone())
        time.sleep(0.05)
        self.assertEqual(self.logged, ["[phone] the door: refused, another login"])
        self.door._said["the door: refused, another login"][0] -= phone_door.SAY_S
        self.ask(extra={"Tailscale-User-Login": "robin@example.com"}, phone=APhone())
        self.until(lambda: self.logged[1:] == ["[phone] the door: refused, another login (20 times)"])

    def test_the_log_is_quiet(self):
        self.ask()
        self.ask(path="/me?words=hello")
        self.ask(path="/nothing-like-it")
        self.ask(phone=APhone())
        self.ask(extra={"Tailscale-User-Login": "robin@example.com"})
        self.ask("POST", "/leave")
        self.until(lambda: "[phone] leave: 200" in self.logged)
        said = "\n".join(self.logged)
        self.assertIn("[phone] me: 200", said)
        for private in (self.phone.id, self.phone.key, self.phone.name, LOGIN, "robin@", "192.0.2", "hello", "nothing-like",
                        NAME, "Sam"):
            self.assertNotIn(private, said)


# ---- what's listed, and how much -------------------------------------------------------------------

def _slowly(asked):
    def pieces():
        yield b"one "
        time.sleep(0.4)
        yield b"two"
    return pieces()


class TheirWalls(DoorCase):
    """Another adult's phone, on a Tailscale login of their own."""
    routes = (*phone_door.ROUTES, phone_door.Route("GET", "/open", "open", lambda a: {"line": a.line}),
              phone_door.Route("GET", "/even-so", "even so", lambda a: {"line": a.line}, shut=True))

    def setUp(self):
        super().setUp()
        self.alexs = APhone("Alex's phone", ALEXS).paired("alex-phone")

    def test_theirs_gets_in_as_them(self):
        got = json.loads(self.ask(phone=self.alexs)[2])
        self.assertEqual((got["person"], got["name"]), ("Alex Example", "Alex's phone"))
        self.assertEqual(json.loads(self.ask(path="/open", phone=self.alexs)[2]), {"line": "alex-phone"})
        self.assertEqual(json.loads(self.ask(path="/open")[2]), {"line": LINE})
        self.assertEqual(self.ask(phone=self.alexs, extra={"Tailscale-User-Login": ALEXS.upper()})[0], 200)

    def test_their_phone_with_another_login(self):
        self.refused(self.ask(phone=self.alexs, extra={"Tailscale-User-Login": LOGIN}), 401)          # the owner's own
        self.until(lambda: self.told)
        self.assertEqual([t[0] for t in self.told], ["A paired phone asked with another Tailscale login"])
        self.refused(self.ask(phone=self.alexs, extra={"Tailscale-User-Login": "kim@example.com"}), 403)
        self.refused(self.ask(extra={"Tailscale-User-Login": ALEXS}), 403)                            # and the owner's phone with theirs

    def test_their_login_with_another_phone(self):
        self.refused(self.ask(phone=APhone("Kim's phone", ALEXS)), 403)
        other = APhone("Kim's phone", ALEXS)
        other.id = self.alexs.id                                           # saying it's Alex's, signed with its own key
        self.refused(self.ask(phone=other), 401)

    def test_somebody_elses_phone_is_never_let_in_as_the_owners_login(self):
        self.refused(self.ask(phone=APhone("Alex's other phone", LOGIN).paired("alex-phone")), 401)
        self.refused(self.ask(phone=APhone("Sam's other phone", ALEXS).paired(LINE)), 403)

    def test_a_childs_or_a_guests_isnt_let_in(self):
        for line, login in (("robin-tablet", "robin@example.com"), ("jo-phone", "jo@example.com")):
            self.refused(self.ask(phone=APhone("Theirs", login).paired(line)), 401)

    def test_they_became_a_child_or_the_line_somebody_elses(self):
        data = json.loads(json.dumps(HOUSE))
        data["people"]["alex"]["tier"] = "kid"
        hh.save(data)
        self.refused(self.ask(phone=self.alexs), 401)

    def test_pairing_takes_any_login_only_while_its_window_is_for_somebody_else(self):
        new = APhone("Kim's phone", "kim@example.com")
        self.refused(self.ask("POST", "/pair", b"{}", phone=new), 403)
        with mock.patch.object(phone_pair, "for_somebody_else", lambda: True), mock.patch.object(phone_pair, "window_open", lambda: True):
            self.assertNotEqual(self.ask("POST", "/pair", b"{}", phone=new)[0], 403)
            self.refused(self.ask(phone=new), 403)                         # and nothing else
            self.refused(self.ask(path="/open", phone=new), 403)

    def test_while_the_wall_check_has_their_line_shut(self):
        self.patch(line_walls_check, "closed", lambda line, *items: line != LINE)
        self.assertEqual(self.ask(path="/open", phone=self.alexs)[0], 503)
        self.assertEqual(self.ask(path="/even-so", phone=self.alexs)[0], 200)
        self.assertEqual(self.ask(phone=self.alexs)[0], 200)
        self.assertEqual(self.ask(path="/open")[0], 200)                   # the owner's goes on
        self.assertEqual(self.ask("POST", "/leave", phone=self.alexs)[0], 200)

    def test_which_routes_stay_while_its_shut(self):
        """Written out here, so a new one is thought about: each sees to it itself, or has nothing of anybody's in it."""
        from assistant import phone_browser, phone_feed, phone_screens, phone_turns
        turns = phone_turns.Phones(lambda line: {}, asyncio.Event())
        every = [*phone_door.ROUTES, *phone_feed.routes(), *turns.routes(), *phone_browser.routes(), *phone_screens.Screens().routes()]
        self.assertEqual({r.path for r in every if r.shut}, {
            "/me", "/leave", "/feed", "/holding", "/shown", "/seen", "/push", "/say", "/talk", "/handsfree", "/held", "/wake", "/photo",
            "/reply", "/answer", "/stop"})


def _forever(asked):
    while True:
        yield b"."
        time.sleep(0.02)


class Routes(DoorCase):
    routes = (*phone_door.ROUTES,
              phone_door.Route("POST", "/mail", "mail", lambda a: {"line": a.line, "size": len(a.body)}, needs="mail"),
              phone_door.Route("POST", "/voice", "voice", lambda a: {"size": len(a.body)}, most=phone_door.MB),
              phone_door.Route("GET", "/slowly", "slowly", _slowly), phone_door.Route("GET", "/forever", "forever", _forever),
              phone_door.Route("GET", "/broken", "broken", lambda a: 1 / 0))

    def test_switched_off_looks_just_like_not_there(self):
        self.assertEqual(json.loads(self.ask("POST", "/mail", b"{}")[2]), {"line": LINE, "size": 2})
        data = json.loads(json.dumps(HOUSE))
        data["lines"][LINE]["on"] = ["calendar"]
        hh.save(data)

        def plain(got):
            return got[0], {k: v for k, v in got[1].items() if k != "Date"}, got[2]
        off, nothing, method = (plain(self.ask(*x)) for x in (("POST", "/mail"), ("POST", "/no-such"), ("GET", "/mail")))
        self.assertEqual(off, nothing)
        self.assertEqual(off, method)
        self.assertEqual(off[0], 404)

    def test_pair_isnt_there_unless_the_window_is(self):
        self.assertEqual(self.ask("POST", "/pair", b"{}")[0], 404)
        self.refused(self.ask("POST", "/pair", b"{}", phone=APhone()), 401)

    def test_sizes(self):
        big = b"x" * (phone_door.SMALL + 1)
        self.assertEqual(self.ask("POST", "/mail", big)[0], 413)
        self.assertEqual(self.ask("POST", "/no-such", big)[0], 413)
        self.assertEqual(json.loads(self.ask("POST", "/voice", big)[2]), {"size": len(big)})
        h = self.phone.headers("POST", "/mail")
        for odd in ({"Transfer-Encoding": "chunked"}, {"Content-Length": "-1"}, {"Content-Length": "1e3"},
                    {"Content-Length": "9" * 10}):
            self.assertEqual(self.send("POST", "/mail", {**FROM_SERVE, **h, **odd})[0], 413, odd)

    def test_an_answer_in_pieces(self):
        c = http.client.HTTPConnection("127.0.0.1", self.door.server_port, timeout=5)
        self.addCleanup(c.close)
        c.request("GET", "/slowly", headers={**FROM_SERVE, **self.phone.headers("GET", "/slowly")})
        got = c.getresponse()
        began = time.monotonic()
        self.assertEqual(got.read1(100), b"one ")
        self.assertLess(time.monotonic() - began, 0.3)                   # not kept back for the rest
        self.assertEqual(got.read(), b"two")

    def test_taking_a_phone_off_drops_what_its_in_the_middle_of(self):
        self.patch(phone_door, "SWEEP_S", 0.05)
        self.door.close()
        self.door = self.open()
        c = http.client.HTTPConnection("127.0.0.1", self.door.server_port, timeout=5)
        self.addCleanup(c.close)
        c.request("GET", "/forever", headers={**FROM_SERVE, **self.phone.headers("GET", "/forever")})
        got = c.getresponse()
        self.assertTrue(got.read1(10))
        devices.remove(self.phone.id)
        with contextlib.suppress(http.client.HTTPException, OSError):
            got.read()                                                    # it ends, or this would never come back
        self.until(lambda: not self.door.conns)

    def test_something_broken_says_nothing_about_it(self):
        status, _, body = self.ask(path="/broken")
        self.assertEqual((status, json.loads(body)), (500, {"error": "that went wrong here"}))
        self.until(lambda: "[phone] broken: went wrong (ZeroDivisionError)" in self.logged)


class Limits(DoorCase):
    def setUp(self):
        self.patch(phone_door, "SWEEP_S", 0.05)
        self.patch(phone_door, "HEADERS_S", 0.3)
        self.patch(phone_door, "SMALL_S", 0.3)
        self.patch(phone_door, "AT_ONCE", 3)
        super().setUp()

    def raw(self, first=b""):
        s = socket.create_connection(("127.0.0.1", self.door.server_port), timeout=5)
        self.addCleanup(s.close)
        s.sendall(first)
        return s

    def ends_soon(self, first):
        s, began = self.raw(first), time.monotonic()
        with contextlib.suppress(ConnectionError):
            while s.recv(1000):
                pass
        self.assertLess(time.monotonic() - began, 3)

    def test_a_slow_one_is_hung_up_on(self):
        for first in (b"", b"GET /me HTTP/1.1\r\nHost: x\r\n"):
            self.ends_soon(first)
        h = {**FROM_SERVE, **self.phone.headers("POST", "/leave", b"hello"), "Content-Length": "5"}
        self.ends_soon(b"POST /leave HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in h.items()).encode() + b"\r\nhe")
        self.assertEqual(len(devices.every()), 1)

    def test_only_so_many_at_once(self):
        self.patch(phone_door, "HEADERS_S", 30)
        held = [self.raw(b"GET ") for _ in range(3)]
        self.until(lambda: len(self.door.conns) == 3)
        with contextlib.suppress(ConnectionError):
            self.assertEqual(self.raw().recv(10), b"")
        self.assertTrue(phone_door.alive(self.door.server_port))          # full isn't dead: nothing is restarted for it
        self.until(lambda: "[phone] too many at once, so one was turned away" in self.logged)
        for s in held:
            s.close()
        self.until(lambda: not self.door.conns)
        self.assertEqual(self.ask()[0], 200)

    def test_shutting_it_drops_everything(self):
        self.patch(phone_door, "HEADERS_S", 30)
        s = self.raw(b"GET ")
        self.until(lambda: self.door.conns)
        self.door.close()
        with contextlib.suppress(ConnectionError):
            self.assertEqual(s.recv(10), b"")
        with self.assertRaises(OSError):
            self.raw()


# ---- the list of phones ----------------------------------------------------------------------------------

class TheList(Case):
    def test_what_it_keeps(self):
        p = APhone("Sam\u2019s <b>phone</b>\n\u202e" + "x" * 60).paired()
        one = devices.every()[0]
        self.assertEqual((one.id, one.line, one.person, one.tier), (p.id, LINE, "sam", "owner"))
        self.assertEqual(one.name, ("Sam\u2019s b phone b " + "x" * 60)[:30])
        self.assertNotIn(LOGIN, devices.path().read_text())
        self.assertTrue(private_logs.is_private(devices.path()))
        self.assertTrue(private_logs.is_private(devices.folder()))

    def test_only_a_real_key_for_a_line_somebody_has(self):
        good = APhone().key
        for key, line in (("AAAA", LINE), (base64.b64encode(b"\x04" + b"\x01" * 64).decode(), LINE), (None, LINE),
                          (good, "mac"), (good, "nobody")):
            with self.assertRaises(ValueError):
                devices.add(key, "x", line, "m")
        self.assertEqual(devices.every(), [])

    def test_a_damaged_list_lets_nobody_in_and_isnt_written_over(self):
        p = APhone().paired()
        good = json.loads(devices.path().read_text())
        for bad in ("{oops", "[]", json.dumps({**good, "version": 9}),
                    json.dumps({"version": 1, "phones": {p.id: {**good["phones"][p.id], "key": APhone().key}}}),
                    json.dumps({"version": 1, "phones": {p.id: {}}})):
            private_logs.write(devices.path(), bad)
            self.assertEqual(devices.standing(p.id), (None, False))
            with self.assertRaises(devices.Damaged):
                devices.every()
            with self.assertRaises(devices.Damaged):
                APhone().paired()
            self.assertEqual(devices.path().read_text(), bad)
        devices.start_over()
        self.assertEqual(devices.every(), [])

    def test_last_seen(self):
        p = APhone().paired()
        one = devices.every()[0]
        devices.saw(one, one.seen + 5)
        first = devices.every()[0]
        self.assertEqual(first.seen, one.seen + 5)                         # the first time says pairing worked
        devices.saw(first, one.seen + 60)
        self.assertEqual(devices.every()[0].seen, one.seen + 5)            # then not every time
        devices.saw(first, one.seen + 5000)
        self.assertEqual(devices.every()[0].seen, one.seen + 5000)
        devices.remove(p.id)
        devices.saw(one, one.seen + 50000)
        self.assertEqual(devices.every(), [])                              # being seen never brings one back


# ---- Tailscale ------------------------------------------------------------------------------------------------

def up(**changed):
    return {"BackendState": "Running", "Self": {"UserID": 7, "DNSName": NAME.upper() + "."},
            "User": {"7": {"LoginName": LOGIN}}, "CertDomains": [NAME], **changed}


class ATailscale:
    """Its command: a status, and what `serve` carries."""

    def __init__(self):
        self.status, self.serve, self.ran, self.gone, self.stuck, self.name = up(), {}, [], False, False, NAME

    def carry(self, port, to, funnel=False):
        self.serve.setdefault("TCP", {})[str(port)] = {"HTTPS": True}
        self.serve.setdefault("Web", {})[f"{self.name}:{port}"] = {"Handlers": {"/": {"Proxy": to}}}
        if funnel:
            self.serve.setdefault("AllowFunnel", {})[f"{self.name}:{port}"] = True

    def ports(self):
        return sorted(self.serve.get("TCP", {}), key=int)

    def __call__(self, args):
        if self.gone:
            raise tailnet.Trouble("Tailscale isn't on this Mac")
        self.ran.append(args)
        out = ""
        if args == ["status", "--json"]:
            out = json.dumps(self.status)
        elif args == ["serve", "status", "--json"]:
            out = json.dumps(self.serve)
        elif args[:2] == ["serve", "--bg"]:
            self.carry(args[2].partition("=")[2], args[3])
        elif args[0] == "serve" and args[2] == "off":
            port = args[1].partition("=")[2]
            if not self.stuck:
                del self.serve["TCP"][port], self.serve["Web"][f"{self.name}:{port}"]
        else:
            raise AssertionError(args)
        return subprocess.CompletedProcess(args, 0, out, "")


class Tailscale(Case):
    def setUp(self):
        super().setUp()
        self.ts = ATailscale()
        self.patch(tailnet, "run", self.ts)

    def test_who_the_mac_is(self):
        self.assertEqual(tailnet.me(), ME)
        for changed, why in (({"BackendState": "NeedsLogin"}, "isn't signed in"), ({"BackendState": "Stopped"}, "switched off"),
                             ({"Self": {"UserID": 7, "DNSName": NAME + ".", "Tags": ["tag:mac"]}}, "tagged"),
                             ({"User": {}}, "whose Mac"), ({"CertDomains": None}, "HTTPS isn't switched on"),
                             ({"Self": None}, "whose Mac")):
            self.ts.status = up(**changed)
            with self.assertRaisesRegex(tailnet.Trouble, why):
                tailnet.me()

    def test_it_never_touches_what_isnt_ours(self):
        self.ts.carry(443, "http://127.0.0.1:3000")
        self.assertEqual(tailnet.put_up(8797, NAME), 8443)
        self.assertEqual(tailnet.put_up(8797, NAME, 8443), 8443)                 # ours already
        self.assertEqual(self.ts.ports(), ["443", "8443"])
        self.assertTrue(tailnet.take_down(443, 8797))                      # not ours, so not ours to take down
        self.assertEqual(self.ts.ports(), ["443", "8443"])
        self.assertTrue(tailnet.take_down(8443, 8797))
        self.assertEqual(self.ts.ports(), ["443"])
        for port in (8443, 10443):
            self.ts.carry(port, "http://127.0.0.1:3000")
        with self.assertRaisesRegex(tailnet.Trouble, "every address"):
            tailnet.put_up(8797, NAME)
        with self.assertRaisesRegex(tailnet.Trouble, "the address the phone knows"):
            tailnet.put_up(8797, NAME, 8443)
        self.assertFalse([a for a in self.ts.ran if "reset" in a or "funnel" in a])

    def test_the_mac_was_renamed(self):
        self.assertEqual(tailnet.put_up(8797, NAME), 443)
        new = "another-name.example.test"
        self.ts.name, self.ts.status = new, up(Self={"UserID": 7, "DNSName": new + "."}, CertDomains=[new])
        self.assertEqual(tailnet.put_up(8797, new, 443), 443)
        self.assertEqual(set(self.ts.serve["Web"]), {f"{NAME}:443", f"{new}:443"})
        self.assertTrue(tailnet.take_down(443, 8797))                      # what's left is a name that leads nowhere
        self.assertEqual(set(self.ts.serve["Web"]), {f"{NAME}:443"})

    def test_what_an_open_window_carries_counts(self):
        self.ts.serve = {"Foreground": {"abc": {"TCP": {"443": {"HTTPS": True}}, "Web": {f"{NAME}:443": {"Handlers": {}}},
                                                "AllowFunnel": {f"{NAME}:8443": True}}}}
        self.assertFalse(tailnet.free(self.ts.serve, 443))
        self.assertTrue(tailnet.public(self.ts.serve, 8443))
        self.assertEqual(tailnet.put_up(8797, NAME), 10443)


# ---- keeping it as the setting says --------------------------------------------------------------------------------

class Keeping(Case):
    def setUp(self):
        super().setUp()
        self.ts, self.port = ATailscale(), free_port()
        self.patch(tailnet, "run", self.ts)
        config.change(phone={"port": self.port})
        self.phone = APhone().paired()
        self.keeper = phone_door.Keeper()
        self.addCleanup(lambda: self.keeper._shut())

    def on(self):
        phone_door.switch(True)
        self.keeper.look(0)

    def test_off_is_nothing_at_all(self):
        self.keeper.look(0)
        self.assertEqual(self.ts.ran, [])
        self.assertFalse(phone_door.alive(self.port))
        self.assertIsNone(heartbeat.last(heartbeat.PHONE))
        self.assertNotIn(heartbeat.PHONE, heartbeat.expected())

    def test_on_and_off_again(self):
        self.on()
        self.assertTrue(phone_door.alive(self.port))
        self.assertEqual(self.ts.ports(), ["443"])
        self.assertEqual(config.load()["phone"]["address_port"], 443)
        got = phone_door.state()
        self.assertEqual((got["open"], got["why"], got["name"], got["port"]), (True, "", NAME, 443))
        self.assertEqual(heartbeat.state(heartbeat.PHONE), heartbeat.OK)
        self.assertIn(heartbeat.PHONE, heartbeat.expected())
        phone_door.switch(False)
        self.keeper.look(1)
        self.assertFalse(phone_door.alive(self.port))
        self.assertEqual((self.ts.ports(), config.load()["phone"]["address_port"]), ([], 0))
        self.assertIsNone(heartbeat.last(heartbeat.PHONE))
        self.assertEqual((phone_door.state(), self.told), ({}, []))

    def test_on_for_nobody_is_switched_off(self):
        """After the last phone came off, a setup that was closed partway, or settings back from a backup."""
        self.on()
        with phone_pair.adding():                                          # setup is about to add one
            devices.remove(self.phone.id)
            self.keeper.look(5)
            self.assertTrue(config.load()["phone"]["on"])
        self.keeper.look(10)
        self.assertEqual((config.load()["phone"]["on"], phone_door.alive(self.port), self.ts.ports()), (False, False, []))
        self.assertEqual((config.load()["phone"]["address_port"], self.told), (0, []))
        self.assertTrue([x for x in self.logged if "no phone is in" in x])

    def test_a_list_that_cant_be_read_leaves_it_as_it_is(self):
        self.on()
        devices.path().write_text("{")
        self.keeper.look(5)
        self.assertTrue(config.load()["phone"]["on"])
        phone_pair.start_over()                                            # an empty one is nobody
        self.assertFalse(config.load()["phone"]["on"])

    def test_the_last_one_off_by_any_way_switches_it_off(self):
        self.on()
        other = APhone().paired()
        phone_pair.take_off(other.id)
        self.assertTrue(config.load()["phone"]["on"])
        phone_pair.take_off(self.phone.id)
        self.assertFalse(config.load()["phone"]["on"])

    def test_switched_off_while_the_program_was_stopped(self):
        self.on()
        self.keeper._shut()
        phone_door.switch(False)
        self.ts.gone = True
        self.keeper = phone_door.Keeper()
        self.keeper.look(0)
        self.keeper.look(5)
        self.assertEqual(len([x for x in self.logged if "taken down yet" in x]), 1)
        self.ts.gone = False
        self.keeper.look(10)
        self.assertEqual((self.ts.ports(), config.load()["phone"]["address_port"]), ([], 0))

    def test_its_address_is_put_back(self):
        self.on()
        self.ts.serve = {}
        self.keeper.look(30)
        self.assertEqual(self.ts.ports(), [])                              # looked at once a minute
        self.keeper.look(61)
        self.assertEqual(self.ts.ports(), ["443"])

    def test_funnel_shuts_it(self):
        self.on()
        self.ts.carry(443, f"http://127.0.0.1:{self.port}", funnel=True)
        self.keeper.look(61)
        self.assertFalse(phone_door.alive(self.port))
        self.assertIn("Funnel", phone_door.state()["why"])
        self.assertEqual(heartbeat.state(heartbeat.PHONE), heartbeat.OK)   # shut on purpose isn't stopped
        self.keeper.look(122)
        self.assertEqual([t[0] for t in self.told], ["The phone's door is shut"])
        self.assertTrue(self.told[0][2]["security"])
        self.ts.serve["AllowFunnel"] = {}
        self.keeper.look(183)
        self.assertTrue(phone_door.alive(self.port))

    def test_somebody_else_has_the_port(self):
        self.on()
        self.keeper._shut()
        with socket.socket() as theirs:
            theirs.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            theirs.bind(("", self.port))                                   # everywhere, where macOS would let us sit over it
            theirs.listen()
            real = phone_door.open_door
            with mock.patch.object(phone_door, "open_door", lambda p, me, routes: real(p, me, routes, sleep=lambda s: None)):
                self.keeper.look(61)
                self.keeper.look(122)
        self.assertIsNone(self.keeper.server)
        self.assertEqual(self.ts.ports(), [])                              # so the phone's traffic doesn't go to it
        self.assertEqual([t[0] for t in self.told], ["The phone can't reach the assistant"])
        self.keeper.look(183)
        self.assertTrue(phone_door.alive(self.port))
        self.assertEqual(self.ts.ports(), ["443"])

    def test_somebody_else_has_it_and_the_address_wont_come_down(self):
        self.on()
        self.keeper._shut()
        self.ts.stuck = True
        with mock.patch.object(phone_door, "open_door", side_effect=phone_door.Taken):
            self.keeper.look(61)
            self.assertEqual([t[0] for t in self.told], ["Don't use the phone with the assistant for now"])
            self.ts.stuck = False
            self.keeper.look(122)
        self.assertEqual(self.ts.ports(), [])
        self.assertEqual([t[0] for t in self.told][1:], ["The phone can't reach the assistant"])

    def test_the_door_moves_to_another_port(self):
        self.on()
        was, now = self.port, free_port()
        config.change(phone={"port": now})
        self.keeper.look(5)
        self.assertTrue(phone_door.alive(now))
        self.assertFalse(phone_door.alive(was))
        self.assertEqual(self.ts.ports(), ["443"])
        self.assertEqual(self.ts.serve["Web"][f"{NAME}:443"]["Handlers"]["/"]["Proxy"], f"http://127.0.0.1:{now}")
        config.change(phone={"port": free_port()})                         # moved, then switched off before it was looked at
        phone_door.switch(False)
        self.keeper.look(6)
        self.assertEqual((self.ts.ports(), config.load()["phone"]["address_port"]), ([], 0))

    def test_something_broken_isnt_restarted_over(self):
        self.on()
        with mock.patch.object(self.keeper, "look", side_effect=ValueError("private words")):
            self.keeper._went_wrong(ValueError("private words"), 0)
            self.keeper._went_wrong(ValueError("private words"), 301)
        self.assertEqual(heartbeat.state(heartbeat.PHONE), heartbeat.OK)
        self.assertEqual(len(self.told), 1)
        self.assertNotIn("private", self.told[0][1])
        self.assertIn("ValueError", phone_door.state()["why"])
        heartbeat.beat(heartbeat.PROGRAM)
        self.assertIn("the phone can't reach the assistant", " ".join(system_check.running()[0]))
        self.assertIn("the phone can't reach the assistant", " ".join(system_check._door()))

    def test_tailscale_not_answering_for_a_while(self):
        self.on()
        self.ts.gone = True
        self.keeper.look(61)
        self.assertTrue(phone_door.alive(self.port))
        self.assertEqual(phone_door.state()["why"], "Tailscale isn't on this Mac")
        self.keeper.look(361)
        self.assertFalse(phone_door.alive(self.port))
        self.assertEqual(self.told, [])
        for later in (422, 483):
            self.keeper.look(later)
        self.assertEqual([(t[0], t[2]["security"]) for t in self.told], [("The phone can't reach the assistant", False)])
        self.assertIn("Tailscale isn't on this Mac", self.told[0][1])
        self.ts.gone = False
        self.keeper.look(544)
        self.assertTrue(phone_door.alive(self.port))
        self.assertEqual(system_check._door(), [])

    def test_it_runs_beside_the_other_loops(self):
        phone_door.switch(True)

        async def go():
            keeper = phone_door.Keeper(0.02)
            running = asyncio.ensure_future(keeper.run())
            for _ in range(200):
                await asyncio.sleep(0.02)
                if phone_door.state().get("open"):
                    break
            was = await asyncio.to_thread(phone_door.alive, self.port)
            keeper.stop()
            await asyncio.wait_for(running, 5)
            return was
        self.assertTrue(asyncio.run(go()))
        self.assertFalse(phone_door.alive(self.port))
        self.until(lambda: not [t for t in threading.enumerate() if t.name.startswith("phone-door")])


if __name__ == "__main__":
    unittest.main()
