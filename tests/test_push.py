# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Apple's push, with a paid account: the key, one push, which phones count,
what each push says, what's emailed when one isn't taken, the cards for jobs,
and setup's question. Apple is a stand-in that keeps what it was sent, and
nothing leaves this Mac."""
import asyncio
import base64
import contextlib
import io
import json
import time
import unittest
from pathlib import Path
from unittest import mock

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests.test_jobs import RunnerCase, add
from tests.test_morning import MorningCase
from tests.test_phone_door import APhone
from tests.test_phone_feed import FeedCase
from tests.test_phone_setup import PhoneCase
from tests.test_reminders import NOW
from tests.test_walls import HOUSE, OWNER

from assistant import (
    alert_outbox, alerts, apns, config, credentials, dashboards, deferred, devices, household as hh, json_state, line_walls_check, live_activity, messages,
    morning_recap, phone_door, phone_feed, private_logs, reminders, setup_phone, setup_record, system_check)

KEY_ID, TEAM = "TESTKEY001", "TESTTEAM01"
APP = {"id": "com.example.juniper", "team": TEAM, "free": False, "made": 1, "version": "9.9", "ends": 0}
HERE, THERE = "ab" * 32, "cd" * 32
PEM = (serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
_KEY = ec.generate_private_key(ec.SECP256R1())
WORDS = _KEY.private_bytes(*PEM).decode()
FIRST = "Alerts can come up here now, with the app closed too."


def unpacked(part):
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


class Apple:
    """Takes every push, unless `says` has another answer for it: (status, reason)."""

    def __init__(self):
        self.got, self.says = [], lambda push: (200, "")

    def __call__(self, request):
        push = {"host": request.url.host, "path": request.url.path, "headers": dict(request.headers), "body": json.loads(request.content)}
        self.got.append(push)
        status, reason = self.says(push)
        return httpx.Response(status, json={"reason": reason} if reason else None)

    def client(self):
        return httpx.Client(transport=httpx.MockTransport(self))

    def bodies(self):
        """What came up on the phone, but for the first push."""
        return [b for p in self.got for b in [p["body"]] if FIRST not in json.dumps(b)]

    def alerts(self):
        return [(b["aps"]["alert"]["title"], b["aps"]["alert"]["body"]) for b in self.bodies()]


class Pushes:
    """A paid account, the owner's key saved, and Apple as a stand-in. For a test case."""

    def push_on(self, phone=True):
        self.apple = Apple()
        self.pushlog = []
        for where, name, value in ((apns, "_client", self.apple.client), (apns, "log", self.pushlog.append), (live_activity, "log", self.pushlog.append)):
            p = mock.patch.object(where, name, value)
            p.start()
            self.addCleanup(p.stop)
        json_state.write(private_logs.HOME / "app.json", APP)
        apns.keep(WORDS, KEY_ID, TEAM)
        if phone:
            self.phone = self.a_phone()

    def a_phone(self, line=OWNER, where=HERE, ok=True):
        app = APhone().paired(line)
        phone = devices.standing(app.id)[0]
        if where:
            devices.note(phone.id, push={"address": where, "test": True, "ok": ok})
        return phone


class PushCase(FeedCase, Pushes):
    def setUp(self):
        super().setUp()
        self.push_on()


# ---- the key -------------------------------------------------------------------------------------------------

class TheKey(FeedCase, Pushes):
    def setUp(self):
        super().setUp()
        self.push_on(phone=False)

    def file(self, words=WORDS, name=f"AuthKey_{KEY_ID}.p8"):
        folder = private_logs.HOME / "downloads"
        folder.mkdir(exist_ok=True)
        (folder / name).write_text(words)
        return folder / name

    def test_its_kept_for_the_owner_alone_and_never_in_the_settings(self):
        self.assertTrue(apns.ready())
        self.assertTrue(private_logs.is_private(private_logs.HOME / "secrets" / apns.SECRET))
        self.assertNotIn("PRIVATE KEY", (config.HOME / "settings.json").read_text())
        self.assertEqual([e["name"] for e in setup_record.added()], ["Apple push key"])
        apns.post(HERE, True, {"aps": {}})
        apns.forget()
        self.assertEqual((apns.problem(), apns.problems()), ("Apple's push isn't set up", []))
        self.assertEqual([credentials.get(s) for s in (apns.SECRET, apns.SIGNED)], ["", ""])
        self.assertEqual(setup_record.added(), [])

    def test_only_a_key_of_that_kind(self):
        odd = [ec.generate_private_key(ec.SECP384R1()), rsa.generate_private_key(65537, 2048)]
        for words in ("", "hello", "\u2019", *(k.private_bytes(*PEM).decode() for k in odd)):
            with self.assertRaises(apns.NoKey) as e:
                apns.keep(words, KEY_ID, TEAM)
            self.assertNotIn("PRIVATE", str(e.exception))
        for ids in (("short", TEAM), (KEY_ID, ""), (KEY_ID.lower(), TEAM)):
            with self.assertRaises(apns.NoKey):
                apns.keep(WORDS, *ids)

    def test_from_the_file_apple_gives(self):
        apns.forget()
        apns.keep_file(self.file())
        self.assertEqual(config.load()["apple_push"], {"key_id": KEY_ID, "team_id": TEAM})
        self.file("not a key", "AuthKey_OTHERKEY01.p8")
        newer = self.file(name=f"AuthKey_{KEY_ID} (1).p8")
        import os
        os.utime(newer, (time.time() + 60,) * 2)
        self.file(name="notes.p8")
        self.assertEqual(apns.newest(newer.parent), newer)
        self.assertIsNone(apns.newest(newer.parent / "nowhere"))
        for bad in (self.file(name="key.p8"), self.file("x" * 20_000), newer.parent / "AuthKey_NOTTHERE01.p8"):
            with self.assertRaises(apns.NoKey):
                apns.keep_file(bad)
        json_state.write(private_logs.HOME / "app.json", {**APP, "free": True})
        with self.assertRaisesRegex(apns.NoKey, "paid"):
            apns.keep_file(newer)

    def test_what_stands_in_the_way_is_said(self):
        for app, why in (({}, "hasn't been put"), ({**APP, "free": True}, "free Apple account"), ({**APP, "team": "OTHERTEAM1"}, "another Apple account"),
                         ({**APP, "id": "../x"}, "hasn't been put")):
            json_state.write(private_logs.HOME / "app.json", app)
            self.assertIn(why, apns.problem())
            self.assertIn(why, apns.problems()[0])
            self.assertFalse(apns.post(HERE, True, {}))
        self.assertEqual(self.apple.got, [])
        json_state.write(private_logs.HOME / "app.json", APP)
        (private_logs.HOME / "secrets" / apns.SECRET).chmod(0o644)
        self.assertIn("PermissionError", apns.problem())
        credentials.forget(apns.SECRET)
        self.assertIn("hasn't been saved", apns.problem())

    def test_one_that_works_isnt_lost_to_one_that_doesnt(self):
        other = ec.generate_private_key(ec.SECP256R1()).private_bytes(*PEM).decode()
        self.apple.says = lambda p: (403, "InvalidProviderToken")
        self.assertIn("from before is still in use", apns.take_file(self.file(other, "AuthKey_OTHERKEY01.p8")))
        self.assertEqual((credentials.get(apns.SECRET), config.load()["apple_push"]["key_id"]), (WORDS.strip(), KEY_ID))
        self.assertEqual(apns._trouble(), "")
        self.apple.says = lambda p: (400, "BadDeviceToken")
        self.assertEqual(apns.take_file(self.file(other, "AuthKey_OTHERKEY01.p8")), "")
        self.assertEqual(credentials.get(apns.SECRET), other.strip())

    def test_by_hand(self):
        def says(*argv):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = apns.main(list(argv))
            return code, out.getvalue()
        self.apple.says = lambda p: (400, "BadDeviceToken")               # what Apple says of an address nobody has, once it knows the key
        self.assertEqual(says("key", str(self.file()))[0], 0)
        self.apple.says = lambda p: (403, "InvalidProviderToken")
        code, said = says("key", str(self.file()))
        self.assertEqual(code, 1)
        self.assertIn("doesn't know the push key", said)
        self.assertIn("doesn't know the push key", says()[1])
        self.assertEqual(says("key", "nothing.p8")[0], 1)
        self.assertEqual(says("off")[0], 0)
        self.assertIn("isn't set up", says("status")[1])
        self.assertEqual(says("what")[0], 2)


# ---- one push ------------------------------------------------------------------------------------------------

class OnePush(FeedCase, Pushes):
    def setUp(self):
        super().setUp()
        self.push_on(phone=False)

    def test_what_apple_gets(self):
        self.assertTrue(apns.post(HERE, True, {"aps": {"alert": "h\u00e9"}}, name="message-" + "a" * 90, now=NOW))
        self.assertTrue(apns.post(THERE, False, {"aps": {}}, kind=apns.CARD, priority=5, now=NOW))
        first, card = self.apple.got
        self.assertEqual((first["host"], first["path"]), ("api.sandbox.push.apple.com", "/3/device/" + HERE))
        self.assertEqual(first["body"], {"aps": {"alert": "h\u00e9"}})
        h = first["headers"]
        self.assertEqual((h["apns-topic"], h["apns-push-type"], h["apns-priority"]), ("com.example.juniper", "alert", "10"))
        self.assertEqual((h["apns-expiration"], len(h["apns-collapse-id"])), (str(int(NOW + 86400)), 64))
        self.assertEqual(card["host"], "api.push.apple.com")
        h = card["headers"]
        self.assertEqual((h["apns-topic"], h["apns-push-type"], h["apns-priority"]),
                         ("com.example.juniper.push-type.liveactivity", "liveactivity", "5"))
        self.assertNotIn("apns-collapse-id", h)

    def test_its_signed_the_way_apple_checks(self):
        apns.post(HERE, True, {}, now=NOW)
        how, note = self.apple.got[0]["headers"]["authorization"].split(" ")
        head, said, sig = note.split(".")
        self.assertEqual((how, json.loads(unpacked(head))), ("bearer", {"alg": "ES256", "kid": KEY_ID}))
        self.assertEqual(json.loads(unpacked(said)), {"iss": TEAM, "iat": int(NOW)})
        raw = unpacked(sig)
        self.assertEqual(len(raw), 64)
        _KEY.public_key().verify(encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")),
                                 f"{head}.{said}".encode(), ec.ECDSA(hashes.SHA256()))

    def test_one_note_does_for_forty_minutes_and_for_both_programs(self):
        def note(now):
            apns.post(HERE, True, {}, now=now)
            return self.apple.got[-1]["headers"]["authorization"]
        first = note(NOW)
        self.assertEqual(note(NOW + 2300), first)                         # read back from the file, as the other program would
        self.assertTrue(private_logs.is_private(private_logs.HOME / "secrets" / apns.SIGNED))
        later = note(NOW + 2500)
        self.assertNotEqual(later, first)
        self.assertNotEqual(note(NOW), later)                             # one from ahead of the clock isn't used
        credentials.put(apns.SIGNED, "nonsense")
        self.assertTrue(apns.post(HERE, True, {}, now=NOW))
        apns.keep(ec.generate_private_key(ec.SECP256R1()).private_bytes(*PEM).decode(), KEY_ID, TEAM)
        self.assertNotEqual(note(NOW), first)                             # another key is another note

    def test_one_apple_calls_too_old_is_made_again_once(self):
        old = []
        self.apple.says = lambda p: (403, "ExpiredProviderToken") if not old.append(1) and len(old) == 1 else (200, "")
        self.assertTrue(apns.post(HERE, True, {}, now=NOW))
        self.assertEqual(len({p["headers"]["authorization"] for p in self.apple.got}), 2)
        self.assertEqual(apns._trouble(), "")
        self.apple.says = lambda p: (403, "ExpiredProviderToken")
        got = apns.post(HERE, True, {}, now=NOW)
        self.assertEqual((bool(got), got.key, len(self.apple.got)), (False, True, 4))
        self.assertIn("clock", apns._trouble())

    def test_what_each_no_means(self):
        for answer, gone, key in (((400, "BadDeviceToken"), True, False), ((400, "DeviceTokenNotForTopic"), True, False),
                                  ((410, "Unregistered"), True, False), ((410, ""), True, False), ((403, "InvalidProviderToken"), False, True),
                                  ((403, ""), False, True), ((400, "TopicDisallowed"), False, True), ((429, "TooManyRequests"), False, False),
                                  ((500, "InternalServerError"), False, False), ((400, "<script>"), False, False), ((301, ""), False, False)):
            apns._said("")
            self.apple.says = lambda p: answer
            got = apns.post(HERE, True, {})
            self.assertEqual((bool(got), got.gone, got.key, bool(apns._trouble())), (False, gone, key, key), answer)
        self.apple.says = lambda p: (200, "")
        self.assertTrue(apns.post(HERE, True, {}))
        self.assertEqual(apns._trouble(), "")                             # one that's taken settles it
        self.assertNotIn("<script>", "".join(self.pushlog))

    def test_no_internet_and_no_address(self):
        def down(p):
            raise httpx.ConnectError(f"couldn't reach {p['path']}")
        self.apple.says = down
        got = apns.post(HERE, True, {})
        self.assertEqual((bool(got), got.gone, got.key), (False, False, False))
        self.assertNotIn(HERE, "".join(self.pushlog))                     # nor in the log
        for odd in ("", "x", HERE + "/../x", HERE.upper(), None):
            self.assertTrue(apns.post(odd, True, {}).gone)
        self.assertEqual(len(self.apple.got), 1)

    def test_the_real_way_out_can_be_made(self):
        """It speaks HTTP/2, which is all Apple takes, and goes through nobody's proxy."""
        mock.patch.stopall()
        with mock.patch.dict("os.environ", {"HTTPS_PROXY": "http://proxy.example.com:1"}), apns._client() as client:
            self.assertTrue(client._transport._pool._http2)
            self.assertEqual(client._mounts, {})
            self.assertFalse(client.follow_redirects)


# ---- which phones count ------------------------------------------------------------------------------------------

class ThePhones(PushCase):
    def test_one_counts_once_apple_has_taken_something_for_it(self):
        devices.note(self.phone.id, push={"address": HERE, "test": True, "ok": False})
        self.assertFalse(alerts.can_push(OWNER))
        self.assertTrue(alerts.email_needed())
        self.assertIn("open the app on it", apns.problems()[0])
        self.assertTrue(apns.hello(self.phone))
        self.assertTrue(alerts.can_push(OWNER))
        self.assertFalse(alerts.email_needed())
        self.assertEqual(apns.problems(), [])

    def test_one_in_a_drawer_isnt_told_for_the_other(self):
        other = self.a_phone(where=None)
        self.assertFalse(alerts.can_push(OWNER))
        self.assertFalse(apns.tell(OWNER, "x", "y"))
        self.assertEqual(len(self.apple.got), 1)                          # the one that can is pushed all the same
        devices.remove(other.id)
        self.assertTrue(apns.tell(OWNER, "x", "y"))

    def test_no_phone_no_line_and_a_key_in_trouble(self):
        for line in ("mac", "alex-phone", "nobody", "", None):
            self.assertFalse(alerts.can_push(line))
            self.assertFalse(apns.tell(line, "x", "y"))
        apns._said("Apple turned the push key down")
        self.assertFalse(alerts.can_push(OWNER))
        self.assertIn("turned the push key down", alerts.problems()[0])
        self.assertTrue(apns.tell(OWNER, "x", "y"))                       # it's tried all the same, so it heals by itself
        self.assertTrue(alerts.can_push(OWNER))

    def test_what_apple_had_against_the_key_is_tried_again_after_a_while(self):
        apns._said("its clock may be wrong")
        with mock.patch.object(apns.time, "time", return_value=time.time() + apns.TROUBLE_S + 1):
            self.assertTrue(alerts.can_push(OWNER))
            self.assertIn("clock", alerts.problems()[0])                  # still said, until one is taken

    def test_two_lines_of_the_owners_both_have_to_be_told(self):
        d = json.loads(json.dumps(HOUSE))
        d["lines"]["sam-other"] = {**d["lines"][OWNER]}
        hh.save(d)
        self.a_phone("sam-other", THERE)
        self.assertFalse(alerts.email_needed())
        self.apple.says = lambda p: (500, "") if p["path"].endswith(THERE) else (200, "")
        went = alerts.owner("Something", "x")
        self.assertEqual((went["push"], went["email"]), (False, True))
        self.add(who=["me"], text="Up", scope="personal")
        self.tick(NOW + 9 * 3600)
        self.assertEqual(self.mailed.call_count, 2)

    def test_an_address_thats_gone_is_dropped_but_not_a_newer_one(self):
        self.apple.says = lambda p: (410, "Unregistered")
        self.assertFalse(apns.tell(OWNER, "x", "y"))
        self.assertEqual(apns.address(self.phone), {})
        devices.note(self.phone.id, push={"address": THERE, "test": True, "ok": True})
        apns.dropped(self.phone, HERE)
        apns._took(self.phone, HERE)
        self.assertEqual(apns.address(self.phone)["address"], THERE)

    def test_a_line_handed_on_isnt_pushed_to(self):
        d = json.loads(json.dumps(HOUSE))
        d["lines"][OWNER]["person"] = "alex"
        hh.save(d)
        self.assertFalse(apns.tell(OWNER, "x", "y"))
        self.assertEqual(self.apple.got, [])

    def test_what_a_push_says(self):
        apns.tell(OWNER, "T" * 200, "The wifi password: hunter2hunter2 " + "w" * 900, {"message": "00000000000a"})
        push = self.apple.got[0]
        self.assertEqual(push["body"]["message"], "00000000000a")
        self.assertEqual(push["headers"]["apns-collapse-id"], "message-00000000000a")
        says = push["body"]["aps"]["alert"]
        self.assertEqual(len(says["title"]), 80)
        self.assertNotIn("hunter2", json.dumps(push["body"]))
        apns.tell(OWNER, "x", "\U0001f600" * 900)
        body = self.apple.got[1]["body"]
        self.assertEqual(len(body["aps"]["alert"]["body"]), 300)
        self.assertLess(len(json.dumps(body)), 4096)                      # the most Apple takes

    def test_quiet_hours_are_quiet_unless_its_time_for_it(self):
        with mock.patch.object(hh, "is_quiet", return_value=True):
            apns.tell(OWNER, "x", "y")
            apns.tell(OWNER, "x", "y", sound=True)
        apns.tell(OWNER, "x", "y")
        self.assertEqual(["sound" in p["body"]["aps"] for p in self.apple.got], [False, True, True])


class TheDoor(PushCase):
    """What the app sends, through the same functions the door calls."""

    def asked(self, path, said):
        do = next(r.do for r in phone_feed.routes() if r.path == path)
        return do(mock.Mock(phone=self.phone, line=OWNER, body=json.dumps(said).encode()))

    def first_push(self, *a, **k):
        import threading
        for t in threading.enumerate():
            if t.name == "first-push":
                t.join(5)

    def test_the_app_is_told_only_while_it_works(self):
        me = phone_door._me(mock.Mock(line=OWNER, phone=self.phone))
        self.assertIs(me["push"], True)
        apns.forget()
        self.assertNotIn("push", phone_door._me(mock.Mock(line=OWNER, phone=self.phone)))
        self.assertEqual(self.asked("/push", {"address": THERE, "test": True}), phone_feed.NO_PUSH)
        self.assertEqual(self.asked("/card", {"job": "a" * 12, "address": THERE}), phone_feed.NO_PUSH)
        self.assertEqual(self.asked("/push", {"address": ""}), {"ok": True})

    def test_a_new_address_gets_a_first_push_and_then_counts(self):
        self.assertEqual(self.asked("/push", {"address": THERE, "test": False}), {"ok": True})
        self.first_push()
        self.assertEqual(apns.address(self.phone), {"address": THERE, "test": False, "ok": True})
        self.assertEqual((self.apple.got[0]["host"], self.apple.got[0]["body"]["aps"]["alert"]["body"]), (apns.LIVE, FIRST))
        self.asked("/push", {"address": THERE, "test": False})            # the same again says nothing
        self.first_push()
        self.assertEqual(len(self.apple.got), 1)

    def test_none_when_ios_wont_show_any(self):
        self.asked("/push", {"address": "", "test": True})
        self.assertEqual(apns.address(self.phone), {})
        self.assertTrue(alerts.email_needed())

    def test_nonsense(self):
        for said in ({}, {"address": 5}, {"address": "xyz"}, {"address": HERE, "test": "yes"}, {"address": "ab"}, {"address": "ab" * 400}):
            self.assertEqual(self.asked("/push", said)[0], 400, said)
        for said in ({}, {"job": "x"}, {"job": 5, "address": HERE}, {"job": "a" * 12, "address": ""}):
            self.assertEqual(self.asked("/card", said)[0], 400, said)
        self.assertEqual(self.asked("/card", {"job": "../../x", "address": HERE}), phone_feed.NO_JOB)
        self.assertEqual(next(r.needs for r in phone_feed.routes() if r.path == "/card"), "jobs")


# ---- alerts, and the email behind them ------------------------------------------------------------------------------

class AnAlert(PushCase):
    def test_pushed_it_isnt_emailed(self):
        went = alerts.owner("The disk is nearly full", "About two gigabytes are left.")
        mid = self.entry(OWNER, "The disk is nearly full")["id"]
        self.assertEqual((went["push"], went["email"], went["kept"]), (True, None, False))
        self.assertTrue(alerts.in_hand(went))
        self.mailed.assert_not_called()
        self.assertEqual(self.waiting(), [])
        body = self.apple.bodies()[0]
        self.assertEqual((body["message"], body["aps"]["alert"]), (mid, {"title": "The disk is nearly full", "body": "About two gigabytes are left."}))

    def test_cut_off_during_the_push_its_emailed_after_all(self):
        def cut(p):
            self.assertEqual(len(self.waiting()), 1)
            raise KeyboardInterrupt
        self.apple.says = cut
        with self.assertRaises(KeyboardInterrupt):
            alerts.owner("The disk is nearly full", "x")
        self.assertEqual(alert_outbox.flush(time.time() + alert_outbox.MINE_S + 5), {"sent": 1})

    def test_not_taken_its_emailed_at_once(self):
        for answer in ((410, "Unregistered"), (403, "InvalidProviderToken"), (500, "")):
            devices.note(self.phone.id, push={"address": HERE, "test": True, "ok": True})
            self.apple.says = lambda p: answer
            went = alerts.owner("Something", "x")
            self.assertEqual((went["push"], went["email"]), (False, True), answer)
        self.assertEqual(self.mailed.call_count, 3)

    def test_while_somebody_elses_line_is_shut_only_a_house_alarm(self):
        self.a_phone("alex-phone", THERE)
        self.patch(line_walls_check, "closed", lambda line, *items: line != OWNER)
        self.assertFalse(apns.message("alex-phone", "0" * 12, "Hello", "Something of theirs"))
        self.assertFalse(alerts.adult("alex", "Hello", "Something of theirs")["push"])
        self.assertEqual(self.apple.bodies(), [])
        alerts.owner("Smoke in the house", "The hall's sensor went off.", security=True, loud=True, kind=hh.ALARM)
        self.assertEqual(sorted(p["path"].rpartition("/")[2] for p in self.apple.got if "Smoke" in json.dumps(p["body"])), sorted([HERE, THERE]))
        self.assertTrue(apns.message(OWNER, "0" * 12, "Hello", "The owner's own"))

    def test_a_security_alert_is_emailed_too(self):
        went = alerts.owner("A phone was added", "Was it you?", security=True)
        self.assertEqual((went["push"], went["email"]), (True, True))

    def test_with_no_email_the_push_is_what_counts(self):
        config.change(alert_email={"address": ""})
        went = alerts.owner("Something", "x")
        self.assertEqual((went["push"], went["kept"], self.waiting()), (True, False, []))
        self.apple.says = lambda p: (500, "")
        self.assertTrue(alerts.owner("Something else", "x")["kept"])      # shown on the Mac until it's opened
        self.apple.says = lambda p: (200, "")
        self.assertTrue(alerts.owner("A phone was added", "x", security=True)["kept"])

    def test_an_older_one_about_the_same_thing_doesnt_come_back(self):
        config.change(alert_email={"address": ""})
        self.apple.says = lambda p: (500, "")
        alerts.owner("The disk is filling up", "18", tag="disk")
        self.assertEqual(len(self.waiting()), 1)
        self.apple.says = lambda p: (200, "")
        alerts.owner("The disk is nearly full", "2", tag="disk")
        self.assertEqual(self.waiting(), [])

    def test_with_pushes_on_its_still_said_that_theres_no_email(self):
        config.change(alert_email={"address": ""})
        self.assertIn("in case it's the phone that's gone", " ".join(alerts.problems()))

    def test_a_lock_screen_says_what_the_macs_screen_may(self):
        alerts.owner("A reminder didn't go out", "The 9:00 \"test results\" didn't reach Sam.", on_screen="A personal one didn't reach Sam.")
        self.assertEqual(self.apple.alerts(), [("A reminder didn't go out", "A personal one didn't reach Sam.")])
        self.assertIn("test results", self.entry(OWNER, "A reminder didn't go out")["body"])

    def test_trouble_with_the_emails_comes_up_there_too(self):
        alert_outbox._on_the_screen("Alert emails aren't getting through", "None has gone.")
        self.assertEqual([t for t, _ in self.apple.alerts()], ["Alert emails aren't getting through"])

    def test_by_hand_it_says_which_way_worked(self):
        with mock.patch("builtins.print") as out:
            system_check.main(["test-alert"])
        said = [c.args[0] for c in out.call_args_list]
        self.assertIn("a push to your phone: Apple took it", said)
        self.assertIn("email: not needed, since the push went", said)

    def test_a_free_account_is_as_it_was(self):
        json_state.write(private_logs.HOME / "app.json", {**APP, "free": True})
        went = alerts.owner("Something", "x")
        self.assertEqual((went["push"], went["email"], self.apple.got), (None, True, []))


# ---- reminders ---------------------------------------------------------------------------------------------------------

class AReminder(PushCase):
    def test_a_personal_one_is_pushed_without_its_words(self):
        r = self.add(who=["me"], text="Test results", scope="personal")
        self.assertIn("to their phone", r["said"])
        self.tick(NOW + 9 * 3600)
        mid = messages.all_of(OWNER)[0]["id"]
        self.assertEqual(self.apple.alerts(), [("A personal reminder", "Open the app to read it.")])
        self.assertEqual(self.apple.bodies()[0]["message"], mid)
        self.assertNotIn("results", json.dumps(self.apple.got))
        self.mailed.assert_not_called()
        self.assertEqual(self.status(r["id"]), "waiting")                 # opening it can be seen, so it comes once more tomorrow
        messages.set_read(OWNER, [mid])
        self.tick(NOW + 9 * 3600 + 60)
        self.assertEqual(self.status(r["id"]), "acknowledged")

    def test_it_rings_even_in_quiet_hours(self):
        self.add(who=["me"], text="Up", scope="personal")
        with mock.patch.object(hh, "is_quiet", return_value=True):
            self.tick(NOW + 9 * 3600)
        self.assertEqual(self.apple.bodies()[0]["aps"]["sound"], "default")

    def test_not_taken_its_emailed_and_goes_once(self):
        r = self.add(who=["me"], text="Test results", scope="personal", urgent=True)
        self.apple.says = lambda p: (500, "")
        self.tick(NOW + 9 * 3600)
        self.assertEqual(self.mailed.call_args.args, ("Juniper: Reminder", "Test results"))
        self.assertEqual(self.status(r["id"]), "sent")

    def test_an_urgent_one_is_pushed_again_until_its_opened(self):
        at = NOW + 9 * 3600
        r = self.add(who=["me"], text="Pills", scope="personal", urgent=True)
        self.tick(at)
        self.tick(at + 301)
        self.tick(at + 602)
        self.assertEqual(len(self.apple.bodies()), 3)
        self.assertEqual(len({p["headers"]["apns-collapse-id"] for p in self.apple.got}), 1)      # one on the phone, not three
        messages.set_read(OWNER, None)
        self.tick(at + 903)
        self.assertEqual((self.status(r["id"]), len(self.apple.bodies())), ("acknowledged", 3))

    def test_one_the_phone_rings_itself_isnt_pushed(self):
        self.add(who=["me"], text="Up", scope="personal")
        devices.note(self.phone.id, holds=[o["key"] for o in reminders.coming("sam", NOW)], held_at=NOW, ends=0)
        self.tick(NOW + 9 * 3600)
        self.assertEqual(self.apple.got, [])

    def test_a_family_one_goes_to_each_grown_ups_phone_that_can_be_pushed_to(self):
        self.a_phone("alex-phone", THERE)
        self.add(text="Bins out tonight", urgent=True)
        self.tick(NOW + 9 * 3600)
        self.assertEqual(sorted(p["path"][-64:] for p in self.apple.got), [HERE, THERE])
        self.assertEqual({b for _, b in self.apple.alerts()}, {"Bins out tonight"})
        self.tick(NOW + 9 * 3600 + 301)
        self.assertEqual(len(self.apple.got), 4)
        self.mailed.assert_not_called()

    def test_a_family_one_not_taken_is_emailed_to_the_owner_alone(self):
        self.a_phone("alex-phone", THERE)
        self.apple.says = lambda p: (500, "")
        self.add(text="Bins out tonight")
        self.tick(NOW + 9 * 3600)
        self.assertEqual(self.mailed.call_count, 1)


class TheRecap(MorningCase, Pushes):
    def test_a_phone_hears_only_that_its_there(self):
        self.push_on()
        with mock.patch.object(dashboards, "refresh_all"), mock.patch.object(alerts, "email_ready", return_value=True), \
                mock.patch.object(alerts, "email_owner", return_value=True) as sent:
            out = morning_recap.send(NOW)
            self.assertEqual((out["push"], out["email"]), (True, None))
            self.assertEqual(self.apple.alerts(), [("Morning recap", "It's in the app.")])
            sent.assert_not_called()
            self.apple.says = lambda p: (500, "")
            self.assertTrue(morning_recap.send(NOW)["email"])


# ---- jobs ----------------------------------------------------------------------------------------------------------------

class AJobThatsOver(RunnerCase, Pushes):
    def setUp(self):
        super().setUp()
        self.push_on()

    async def test_its_name_and_how_it_went_and_never_what_it_found(self):
        job = add()
        await self.runner.step()
        self.assertEqual(self.apple.alerts(), [("Gutter quotes", "It's finished. Open the app for more.")])
        self.assertEqual(self.apple.bodies()[0]["job"], job["id"])
        self.assertFalse(deferred.get(OWNER, job["id"])["delivered"])     # the push says it's there; the app tells it

    async def test_told_already_it_isnt_pushed(self):
        self.runner.done = lambda job: deferred.take(OWNER, job["id"])
        add()
        await self.runner.step()
        self.assertEqual(self.apple.got, [])

    async def test_one_left_by_a_restart(self):
        job = add()
        deferred._set(OWNER, job["id"], state=deferred.RUNNING, first_write_at=5.0)
        await self.runner.step()
        self.assertIn(("Gutter quotes", "It didn't finish. Open the app for more."), self.apple.alerts())

    def test_not_one_at_the_mac_off_the_menu_or_of_somebody_before(self):
        job = add()
        deferred._set(OWNER, job["id"], state=deferred.DONE)
        self.assertFalse(deferred.push_ended("mac", job["id"], "shared"))
        self.assertFalse(deferred.push_ended(OWNER, job["id"], "alex.adult"))
        self.assertFalse(deferred.push_ended(OWNER, "nothing", "sam.owner"))
        self.switch(OWNER, [])
        self.assertFalse(deferred.push_ended(OWNER, job["id"], "sam.owner"))
        self.assertEqual(self.apple.got, [])

    async def test_apple_being_slow_holds_nothing_else_up(self):
        import threading
        seen = []
        self.apple.says = lambda p: seen.append(threading.current_thread() is threading.main_thread()) or (200, "")
        self.runner.tell = deferred._say
        await self.runner._notice(OWNER, "k", "Gutter quotes is waiting.")
        self.assertEqual(seen, [False])

    def test_a_hold_is_pushed_with_its_message(self):
        deferred._say(OWNER, "Gutter quotes is waiting: it's quiet hours.")
        self.assertEqual(self.apple.bodies()[0]["message"], messages.all_of(OWNER)[0]["id"])

    async def test_the_runner_keeps_the_cards_true_and_stops_when_it_does(self):
        looked, self.runner.every_s = asyncio.Event(), 0.05
        loop = asyncio.get_running_loop()
        with mock.patch.object(live_activity, "look", lambda: loop.call_soon_threadsafe(looked.set)):
            stop = asyncio.Event()
            task = asyncio.ensure_future(self.runner.forever(stop))
            await asyncio.wait_for(looked.wait(), 5)
            stop.set()
            await asyncio.wait_for(task, 5)
        self.assertEqual([t for t in asyncio.all_tasks() if t.get_coro().__name__ in ("keep", "keep_beating")], [])


class Cards(PushCase):
    def setUp(self):
        super().setUp()
        self.job = add()
        deferred._set(OWNER, self.job["id"], state=deferred.RUNNING, started_at=NOW - 60)

    def up(self, now=NOW):
        self.assertTrue(live_activity.given(self.phone, self.job["id"], THERE, now))

    def cards(self):
        return live_activity._cards(self.phone)

    def test_an_open_app_hears_whats_running(self):
        now = phone_feed.now_for(self.phone)
        self.assertEqual(now["working"], {"id": self.job["id"], "name": "Gutter quotes", "since": round(NOW - 60), "more": 0})
        apns.forget()
        self.assertNotIn("working", phone_feed.now_for(self.phone))       # with no pushes there are no cards

    def test_its_moved_along_and_ended(self):
        self.up()
        self.assertEqual(live_activity.look(NOW + 5), 0)                  # it says so already
        deferred._set(OWNER, self.job["id"], state=deferred.PAUSED)
        self.assertEqual(live_activity.look(NOW + 10), 1)
        push = self.apple.got[-1]
        self.assertEqual((push["path"], push["headers"]["apns-topic"], push["headers"]["apns-priority"]),
                         ("/3/device/" + THERE, "com.example.juniper.push-type.liveactivity", "10"))
        self.assertEqual(push["body"], {"aps": {"timestamp": int(NOW + 10), "event": "update", "stale-date": int(NOW + 910), "content-state": {
            "name": "Gutter quotes", "state": "paused", "since": round(NOW - 60), "more": 0}}})
        deferred._set(OWNER, self.job["id"], state=deferred.DONE, ended_at=NOW + 20, result="Three quotes: the cheapest is made up.")
        self.assertEqual(live_activity.look(NOW + 25), 1)
        aps = self.apple.got[-1]["body"]["aps"]
        self.assertEqual((aps["event"], aps["dismissal-date"], aps["content-state"]["ended"]), ("end", int(NOW + 25 + 3600), round(NOW + 20)))
        self.assertNotIn("cheapest", json.dumps(self.apple.got))
        self.assertEqual((self.cards(), live_activity.look(NOW + 30)), ({}, 0))

    def test_a_shut_line_has_none_moved(self):
        self.up()
        deferred._set(OWNER, self.job["id"], state=deferred.PAUSED)
        with mock.patch.object(apns, "shut", lambda line: True):
            self.assertEqual(live_activity.look(NOW + 10), 0)
        self.assertEqual(live_activity.look(NOW + 15), 1)

    def test_one_still_true_is_said_again_quietly_before_ios_doubts_it(self):
        self.up()
        self.assertEqual([live_activity.look(NOW + t) for t in (300, 590, 605, 610)], [0, 0, 1, 0])
        self.assertEqual(self.apple.got[-1]["headers"]["apns-priority"], "5")
        self.assertLess(live_activity.AGAIN_S + live_activity.LOOK_S, live_activity.SURE_S)

    def test_over_before_the_card_was_known(self):
        deferred._set(OWNER, self.job["id"], state=deferred.FAILED, ended_at=NOW - 1)
        self.up()
        self.assertEqual(live_activity.look(NOW), 1)
        self.assertEqual(self.apple.got[-1]["body"]["aps"]["event"], "end")

    def test_one_that_doesnt_go_is_tried_again_ever_less_often(self):
        self.up()
        self.apple.says = lambda p: (500, "")
        deferred._set(OWNER, self.job["id"], state=deferred.DONE, ended_at=NOW)
        tried = []
        for t in range(0, 2500, 5):
            was = len(self.apple.got)
            live_activity.look(NOW + t)
            if len(self.apple.got) > was:
                tried.append(t)
        self.assertEqual(tried, [0, 30, 90, 210, 510, 1110, 1710, 2310])
        live_activity.look(NOW + live_activity.GIVE_UP_S + 60)
        self.assertEqual(self.cards(), {})

    def test_a_card_thats_gone_and_a_newer_one(self):
        self.up()
        deferred._set(OWNER, self.job["id"], state=deferred.PAUSED)

        def meanwhile(p):                                                 # the app gives a new address while the old one is tried
            live_activity.given(self.phone, self.job["id"], "ef" * 32, NOW)
            return 410, "Unregistered"
        self.apple.says = meanwhile
        live_activity.look(NOW)
        self.assertEqual(self.cards()[self.job["id"]]["address"], "ef" * 32)
        self.apple.says = lambda p: (410, "Unregistered")
        live_activity.look(NOW + 700)
        self.assertEqual(self.cards(), {})
        self.assertEqual(apns.address(self.phone)["address"], HERE)       # the phone's own is another address

    def test_jobs_off_the_menu_end_it(self):
        self.up()
        self.switch(OWNER, [])
        live_activity.look(NOW)
        self.assertEqual(self.apple.got[-1]["body"]["aps"]["content-state"]["state"], "cancelled")
        self.assertEqual(self.cards(), {})

    def test_a_job_thats_gone_somebody_elses_and_too_many(self):
        self.assertFalse(live_activity.given(self.phone, "f" * 12, THERE))
        self.assertFalse(live_activity.given(self.a_phone("alex-phone"), self.job["id"], THERE))
        self.up()
        (deferred._folder(OWNER) / f"{self.job['id']}.json").unlink()
        self.assertEqual((live_activity.look(NOW), self.cards()), (0, {}))
        for n in range(live_activity.MOST + 2):
            live_activity.given(self.phone, add(f"job {n}")["id"], THERE)
        self.assertEqual(len(self.cards()), live_activity.MOST)

    def test_a_phone_thats_taken_off_or_a_list_thats_damaged(self):
        self.up()
        deferred._set(OWNER, self.job["id"], state=deferred.PAUSED)
        devices.path().write_text("{")
        self.assertEqual(live_activity.look(NOW), 0)
        devices.start_over()
        self.assertEqual((live_activity.look(NOW), self.apple.got), (0, []))


# ---- setup ------------------------------------------------------------------------------------------------------------------

class InSetup(PhoneCase, Pushes):
    def setUp(self):
        super().setUp()
        self.push_on(phone=False)
        apns.forget()
        self.apple.says = lambda p: (400, "BadDeviceToken") if p["path"].endswith("0" * 64) else (200, "")
        self.folder = private_logs.HOME / "downloads"
        self.folder.mkdir()
        self.patch(setup_phone, "DOWNLOADS", self.folder)

    def key(self, words=WORDS):
        (self.folder / f"AuthKey_{KEY_ID}.p8").write_text(words)

    def test_asked_with_a_paid_account_and_never_in_the_way(self):
        self.assertTrue(self.go(phone__push="not now"))
        keys = self.keys()
        self.assertEqual(keys[keys.index("phone.app"):], ["phone.app", "phone.push", "phone.door", "phone.scan", "phone.same"])
        self.assertFalse(apns.chosen())

    def test_never_with_a_free_one(self):
        json_state.write(private_logs.HOME / "app.json", {**APP, "free": True})
        self.assertTrue(self.go())
        self.assertNotIn("phone.push", self.keys())
        self.assertFalse(next(p for p in setup_phone.PARTS if p.key == "push").there())

    def test_the_key_is_found_saved_and_tried(self):
        def none_yet(q):
            return "it's there"

        def a_bad_one(q):
            self.assertIn("no key in Downloads", q.about[0])
            self.key("oops")
            return "it's there"

        def one_apple_doesnt_know(q):
            self.assertIn("isn't a key from Apple", q.about[0])
            self.key()
            self.apple.says = lambda p: (403, "InvalidProviderToken")
            return "it's there"

        def and_now_it_does(q):
            self.assertIn("doesn't work yet: Apple doesn't know", q.about[0])
            self.apple.says = lambda p: (400, "BadDeviceToken")
            return "it's there"
        self.assertTrue(self.go("push", phone__push=[none_yet, a_bad_one, one_apple_doesnt_know, and_now_it_does]))
        self.assertTrue(apns.ready())
        self.assertEqual(setup_phone._push_now(), "on")
        self.assertIn("Apple knows the key", " ".join(self.said))
        self.assertNotIn("PRIVATE KEY", " ".join(self.said))
        self.asked.clear()
        self.assertTrue(self.go("push", phone__push="take the key off this Mac"))
        self.assertEqual((apns.chosen(), setup_phone._push_now()), (False, "off"))


if __name__ == "__main__":
    unittest.main()
