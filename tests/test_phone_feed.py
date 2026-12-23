# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Alerts that can't get lost, and how an open app hears of them: an email
that's tried until it's taken, the request that waits, reminders a phone rings
by itself, clearing an alert from the phone, and the day the app runs out. The
mail server, the screen and the phone are stand-ins, and nothing is sent."""
import copy
import json
import smtplib
import threading
import time
import unittest
from datetime import datetime
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests import test_phone_door as door_tests
from tests.test_phone_door import ME, APhone
from tests.test_reminders import EMAIL, FRIDAY, NOW, REAL_SEND, RemCase
from tests.test_walls import HOUSE, OWNER

from assistant import (
    alert_outbox, alerts, config, credentials, deferred, devices, household as hh, json_state, line_walls_check, line_watchdog, mac_use,
    messages, phone_door, phone_feed, private_logs, reminders, system_check, upkeep)

NO = alerts.NotSent("the mail server couldn't be reached")
NOT_THIS = alerts.NotSent("the mail service wouldn't take it", only_this=True)
MIN, HOUR, DAY = 60, 3600, 86400


class FeedCase(RemCase):
    """Email on, and a mail server that does what `self.mailed` says."""

    def setUp(self):
        super().setUp()
        self.email_on()
        self.logged = []
        for m in (alert_outbox, phone_feed, phone_door):
            self.patch(m, "log", self.logged.append)

    def patch(self, where, name, value):
        p = mock.patch.object(where, name, value)
        p.start()
        self.addCleanup(p.stop)
        return value

    def waiting(self):
        return alert_outbox.everything()

    def entry(self, line, title):
        return next(m for m in messages.all_of(line) if m["title"] == title)


# ---- an email that's tried until it's taken ------------------------------------------------------------

class Outbox(FeedCase):
    def put(self, body="Something stopped.", now=NOW, **how):
        eid = alert_outbox.put("Juniper: test", body, now=now, **how)
        self.assertIsNotNone(eid)
        return eid

    def test_one_that_goes_leaves_nothing_behind(self):
        went = alerts.owner("Line stopped", "It stopped.")
        self.assertEqual((went["email"], went["kept"], self.waiting()), (True, True, []))
        self.assertTrue(alerts.in_hand(went))

    def test_its_written_down_before_anything_else(self):
        """Cut off anywhere after that, it still goes."""
        def cut_off(*a, **k):
            self.assertEqual(len(self.waiting()), 1)
            raise KeyboardInterrupt
        with mock.patch.object(alerts, "on_the_mac", cut_off), self.assertRaises(KeyboardInterrupt):
            alerts.owner("Line stopped", "It stopped.")
        self.mailed.assert_not_called()
        now = time.time()
        self.assertEqual(alert_outbox.flush(now + 10), {"sent": 0})     # whoever wrote it may still be at it
        self.assertEqual(alert_outbox.flush(now + alert_outbox.MINE_S + 5), {"sent": 1})
        self.assertEqual(self.mailed.call_args.args, ("Juniper: Line stopped", "It stopped."))
        self.assertEqual(self.waiting(), [])

    def test_its_tried_again_less_and_less_often_until_its_taken(self):
        self.mailed.return_value = NO
        self.assertFalse(alert_outbox.try_now(self.put(), NOW))
        at, gaps = NOW, []
        for _ in range(9):
            was, tries = at, self.mailed.call_count
            while self.mailed.call_count == tries:
                at += 30
                alert_outbox.flush(at)
            gaps.append(at - was)
        self.assertEqual(gaps, [60, 60, 120, 300, 600, 1800, 3600, 3600, 3600])
        self.mailed.return_value = True
        self.assertEqual(alert_outbox.flush(at + HOUR), {"sent": 1})
        self.assertEqual((self.waiting(), alert_outbox.flush(at + 2 * HOUR)), ([], {"sent": 0}))

    def test_the_same_email_every_time(self):
        """One that goes twice by accident is one email to most mail apps."""
        self.mailed.return_value = NO
        alert_outbox.try_now(self.put(), NOW)
        alert_outbox.flush(NOW + MIN)
        first, again = [c.kwargs["stamp"] for c in self.mailed.call_args_list]
        self.assertEqual(first, again)
        self.assertRegex(first["Message-ID"], r"^<.+@example\.com>$")
        with mock.patch.object(alerts.smtplib, "SMTP") as box:
            self.assertTrue(REAL_SEND("x", "y", stamp=first))
        sent = box.return_value.send_message.call_args.args[0]
        self.assertEqual((sent["Message-ID"], sent["Date"]), (first["Message-ID"], first["Date"]))

    def test_a_late_one_says_when_its_from(self):
        self.mailed.return_value = NO
        alert_outbox.try_now(self.put("The disk is full."), NOW)
        self.mailed.return_value = True
        alert_outbox.flush(NOW + 2 * HOUR)
        body = self.mailed.call_args.args[1]
        self.assertIn("from Tuesday at 9:00 AM", body)
        self.assertTrue(body.endswith("The disk is full."))

    def test_two_senders_dont_both_send_it(self):
        self.put()
        alert_outbox._change(self.waiting()[0]["id"], lambda e: e.update(held=0))
        inside = []

        def slow(*a, **k):
            inside.append(alert_outbox.flush(NOW + 1))                  # the other program's pass, meanwhile
            return True
        self.mailed.side_effect = slow
        self.assertEqual(alert_outbox.flush(NOW), {"sent": 1})
        self.assertEqual((inside, self.mailed.call_count), ([{"sent": 0}], 1))

    def test_one_the_other_program_took_since_this_pass_began_is_left_to_it(self):
        self.put(now=NOW - 1000)
        eid = self.waiting()[0]["id"]
        real = alert_outbox._give_up

        def meanwhile(now):                                              # it's sending it, a while into this pass
            alert_outbox._change(eid, lambda e: e.update(held=NOW + 15 + alert_outbox.MINE_S))
            real(now)
        with mock.patch.object(alert_outbox, "_give_up", meanwhile):
            self.assertEqual(alert_outbox.flush(NOW), {"sent": 0})
        self.mailed.assert_not_called()

    def test_not_now_about_one_doesnt_hold_up_the_rest(self):
        later = alerts.NotSent("the mail service isn't taking any just now", just_now=True)
        self.mailed.side_effect = lambda subject, body, stamp=None: later if "odd" in body else True
        for body in ("odd", "fine", "fine too"):
            self.put(body, now=NOW - 1000)
        self.assertEqual(alert_outbox.flush(NOW), {"sent": 2})
        self.mailed.side_effect = None
        self.mailed.return_value = later
        self.mailed.reset_mock()
        for n in range(4):
            self.put(str(n), now=NOW - 1000)
        alert_outbox.flush(NOW + MIN)
        self.assertEqual(self.mailed.call_count, 2)                      # twice is an answer

    def test_a_server_thats_down_is_asked_once_a_pass_and_not_for_each(self):
        self.mailed.return_value = NO
        for n in range(4):
            self.put(f"Number {n}", now=NOW - 1000)
        alert_outbox.flush(NOW)
        self.assertEqual(self.mailed.call_count, 1)
        alert_outbox.flush(NOW + 30)
        self.assertEqual(self.mailed.call_count, 1)
        self.mailed.return_value = True
        self.assertEqual(alert_outbox.flush(NOW + MIN), {"sent": 4})

    def test_one_the_server_wont_take_holds_up_no_other(self):
        self.mailed.side_effect = lambda subject, body, stamp=None: NOT_THIS if "bad" in body else True
        self.put("bad", now=NOW - 1000)
        self.put("fine", now=NOW - 1000)
        self.assertEqual(alert_outbox.flush(NOW), {"sent": 1})
        self.assertEqual([e["body"] for e in self.waiting()], ["bad"])
        self.assertEqual(alert_outbox._state(), {})                      # the server's fine
        self.assertIn("1 email to you couldn't be sent yet", alert_outbox.problems(NOW)[0])

    def test_news_about_the_same_thing_takes_its_place_but_never_a_security_alerts(self):
        self.put("old", tag="disk")
        self.put("new", tag="disk")
        self.put("else", tag="line")
        self.assertEqual([e["body"] for e in self.waiting()], ["new", "else"])
        self.put("a", tag="phone", security=True)
        self.put("b", tag="phone", security=True)
        alert_outbox.withdraw("phone")
        alert_outbox.withdraw("disk")
        self.assertEqual([e["body"] for e in self.waiting()], ["else", "a", "b"])

    def test_good_news_takes_the_alert_off(self):
        self.mailed.return_value = NO
        st = {}
        upkeep.check_disk(NOW, st, free=15)
        self.assertEqual((len(self.waiting()), st["disk_told"]), (1, NOW))   # it's in hand, so it isn't raised again
        upkeep.check_disk(NOW + 60, st, free=200)
        self.assertEqual(self.waiting(), [])

    def test_given_up_after_a_week_and_said(self):
        self.mailed.return_value = NO
        alert_outbox.try_now(self.put(), NOW)
        alert_outbox.try_now(self.put("Bins", good_for_s=DAY), NOW)
        alert_outbox.flush(NOW + DAY + 1)
        self.assertEqual(len(self.waiting()), 1)
        self.assertIn("An email to you never went", [m["title"] for m in messages.all_of(hh.MAC)])
        alert_outbox.flush(NOW + 7 * DAY + 1)
        self.assertEqual(self.waiting(), [])

    def test_trouble_is_said_once_and_so_is_the_end_of_it(self):
        self.with_a_phone()
        self.mailed.return_value = NO
        alert_outbox.try_now(self.put(), NOW)
        for m in range(1, 60):
            alert_outbox.flush(NOW + m * MIN)
        said = [t for t, _ in self.shown.seen]
        self.assertEqual(said, ["Juniper: Alert emails aren't getting through"])
        text = self.entry(OWNER, "Alert emails aren't getting through")["body"]
        self.assertIn("since 9:00 AM: the mail server couldn't be reached.", text)
        self.assertIn("no alert email has gone since 9:00 AM", alerts.alert_outbox.problems(NOW + HOUR)[0])
        self.mailed.return_value = True
        alert_outbox.flush(NOW + 3 * HOUR)
        for line in (hh.MAC, OWNER):                                     # in its place, and without a sound
            self.assertEqual([m["title"] for m in messages.all_of(line)], ["Alert emails are getting through again"])
        self.assertEqual((len(self.shown.seen), alert_outbox.problems(NOW + 3 * HOUR)), (1, []))

    def test_a_short_hiccup_isnt_news(self):
        self.mailed.return_value = NO
        alert_outbox.try_now(self.put(), NOW)
        self.mailed.return_value = True
        alert_outbox.flush(NOW + MIN)
        self.assertEqual((self.shown.seen, messages.all_of(hh.MAC), alert_outbox._state()), ([], [], {}))

    def test_nor_is_one_that_ended_before_its_alert_went(self):
        self.mailed.return_value = NO
        alert_outbox.try_now(self.put(tag="outage"), NOW)
        alert_outbox.withdraw("outage")
        alert_outbox.flush(NOW + HOUR)
        self.assertEqual((self.shown.seen, alert_outbox._state(), alert_outbox.problems(NOW + HOUR)), ([], {}, []))

    def test_a_test_that_arrives_ends_the_trouble(self):
        self.mailed.return_value = NO
        alert_outbox.try_now(self.put(), NOW)
        alert_outbox.flush(NOW + HOUR)
        self.mailed.return_value = True
        self.email_on()
        self.assertEqual(alert_outbox._state(), {})
        self.assertEqual(messages.all_of(hh.MAC)[0]["title"], "Alert emails are getting through again")

    def test_one_thats_turned_down_again_and_again_is_said_once_a_day(self):
        self.mailed.return_value = NOT_THIS
        for n in range(3):
            alert_outbox.try_now(self.put(f"Number {n}"), NOW)
        for m in range(0, 6 * 60, 5):
            alert_outbox.flush(NOW + m * MIN)
        self.assertEqual([t for t, _ in self.shown.seen], ["Juniper: An alert email keeps being turned down"])
        self.assertIn("answers, but wouldn't take it.", self.shown.seen[0][1])

    def test_turned_off_and_what_was_waiting_goes_to_the_mac(self):
        """Only what the shared screen may say; and not while it's just being changed."""
        self.mailed.return_value = NO
        alerts.owner("A backup needs you", "The drive is full.")
        alerts.owner("A reminder didn't go out", "\"Call the vet\"", on_screen="(a personal one)")
        now = time.time()
        self.shown.seen.clear()
        alert_outbox.flush(now + 20 * MIN)
        self.assertTrue(alert_outbox._state()["told"])
        self.shown.seen.clear()
        now += 20 * MIN
        config.change(alert_email={"address": ""})
        alert_outbox.flush(now + MIN)
        self.assertEqual(alert_outbox._state(), {})                      # and how they were going is over
        self.assertEqual([e["way"] for e in self.waiting()], ["email", "email"])
        alert_outbox.flush(now + 2 * HOUR)
        self.assertEqual([e["way"] for e in self.waiting()], ["mac", "mac"])
        alert_outbox.flush(now + 2 * HOUR + DAY + MIN)
        self.assertEqual([t for t, _ in self.shown.seen],
                         ["Juniper: A backup needs you (from yesterday)",
                          "Juniper: A reminder didn't go out (from yesterday)"])
        self.assertNotIn("vet", json.dumps(self.shown.seen))

    def test_changed_and_proved_within_the_hour_keeps_its_email(self):
        self.mailed.return_value = NO
        alerts.owner("A backup needs you", "The drive is full.")
        now = time.time()
        config.change(alert_email={"address": "other@example.com"})
        alert_outbox.flush(now + MIN)
        self.mailed.return_value = True
        self.email_on()
        self.assertEqual(alert_outbox.flush(now + 2 * HOUR), {"sent": 1})
        self.assertNotIn("off", alert_outbox._all_state())

    def test_signed_in_again_takes_the_warning_off(self):
        from assistant import signin_expiry
        self.mailed.return_value = NO
        self.assertTrue(signin_expiry._tell("out", None, "it says so"))
        self.assertEqual(len(self.waiting()), 1)
        later = datetime.fromtimestamp(NOW + 300 * DAY).astimezone()
        json_state.write(signin_expiry._state_path(), {"out_since": NOW, "out_told": NOW})
        signin_expiry.run(NOW + HOUR, reader=lambda: ("in", later, ""))
        self.assertEqual(self.waiting(), [])

    def test_proving_the_settings_again_sends_whats_waiting(self):
        self.mailed.return_value = NO
        for _ in range(3):
            alert_outbox.try_now(self.put(now=NOW), NOW)
        self.mailed.return_value = True
        self.email_on()
        self.assertEqual(alert_outbox.flush(NOW + 1), {"sent": 3})

    def test_other_settings_wait_until_theyre_proved(self):
        self.mailed.return_value = NO
        alert_outbox.try_now(self.put(), NOW)
        config.change(alert_email={"address": "other@example.com"})
        self.mailed.reset_mock()
        alert_outbox.flush(NOW + HOUR)
        self.mailed.assert_not_called()                                  # never to an address nobody proved
        self.assertEqual(len(self.waiting()), 1)

    def test_a_sign_in_that_cant_be_read_doesnt_lose_it(self):
        with mock.patch.object(credentials, "get", side_effect=PermissionError):
            self.mailed.side_effect = REAL_SEND
            went = alerts.owner("Line stopped", "It stopped.")
        self.assertEqual((went["email"], went["kept"]), (False, True))
        self.assertEqual(len(self.waiting()), 1)

    def test_one_that_cant_be_written_down_is_still_tried(self):
        alert_outbox.path().parent.mkdir(parents=True, exist_ok=True)
        with mock.patch.object(alert_outbox, "_held", side_effect=OSError("full")):
            went = alerts.owner("Line stopped", "It stopped.")
        self.assertEqual((went["email"], went["kept"]), (True, False))
        self.mailed.assert_called_once()

    def test_a_damaged_list_is_said_and_never_written_over(self):
        self.put()
        alert_outbox.path().write_text("{oops")
        json_state._spare(alert_outbox.path()).write_text("{oops")       # and no good copy to mend it from
        self.assertEqual(alert_outbox.flush(NOW), {"sent": 0})
        self.assertIn("can't be read", alert_outbox.problems(NOW)[0])
        self.assertEqual(alert_outbox.path().read_text(), "{oops")
        self.assertTrue(alerts.owner("Line stopped", "It stopped.")["email"])
        reminders.tell_list_trouble(time.time() + HOUR)
        self.assertIn("The list of alerts still to send", " ".join(m["body"] for m in messages.all_of(hh.MAC)))

    def test_a_clock_put_back_doesnt_hold_it_forever(self):
        self.mailed.return_value = NO
        alert_outbox.try_now(self.put(now=NOW + 30 * DAY), NOW + 30 * DAY)
        self.mailed.return_value = True
        self.assertEqual(alert_outbox.flush(NOW), {"sent": 1})

    def test_never_more_than_it_can_hold(self):
        self.patch(alert_outbox, "MOST", 3)
        self.put("security", security=True)
        for n in range(4):
            self.put(str(n))
        self.assertEqual([e["body"] for e in self.waiting()], ["security", "2", "3"])

    def test_both_programs_keep_at_it(self):
        self.mailed.return_value = NO
        alert_outbox.try_now(self.put(), NOW)
        for pass_ in (line_watchdog.check, upkeep.tick):
            with mock.patch.object(alert_outbox, "flush") as flush, mock.patch.object(phone_feed, "look"), \
                    mock.patch.object(line_watchdog, "loaded", return_value=(False, None)), \
                    mock.patch.object(upkeep.signin_expiry, "run"), mock.patch.object(upkeep.vendor_status, "run"):
                pass_(NOW + 5)
            flush.assert_called_once_with(NOW + 5)

    def test_not_kept_in_a_backup(self):
        from assistant import backups
        self.assertIn(alert_outbox.path().parent.name, backups.NOT_KEPT)
        self.assertIn(devices.folder().name, backups.NOT_KEPT)


class TheServer(FeedCase):
    """What the mail server said, and what that means for the others waiting."""

    def send(self, **how):
        with mock.patch.object(alerts.smtplib, "SMTP") as box:
            for name, e in how.items():
                getattr(box.return_value, name).side_effect = e
            return REAL_SEND("x", "y"), box.return_value

    def test_a_bad_goodbye_isnt_a_failure(self):
        got, _ = self.send(quit=smtplib.SMTPServerDisconnected("gone"))
        self.assertIs(got, True)                                         # it was taken: trying again would send it twice

    def test_which_are_about_this_one_only(self):
        for name, e, only in (("login", smtplib.SMTPAuthenticationError(535, b"no"), False),
                              ("send_message", smtplib.SMTPRecipientsRefused({}), True),
                              ("send_message", smtplib.SMTPDataError(552, b"too big"), True),
                              ("send_message", smtplib.SMTPDataError(451, b"too many today"), False),
                              ("send_message", smtplib.SMTPRecipientsRefused({"x": (450, b"later")}), False),
                              ("send_message", smtplib.SMTPServerDisconnected("gone"), False),
                              ("starttls", alerts.ssl.SSLError("bad"), False),
                              ("starttls", TimeoutError(), False)):
            with self.subTest(type(e).__name__):
                got, conn = self.send(**{name: e})
                self.assertFalse(got)
                self.assertEqual(got.only_this, only)
                conn.close.assert_called()
                self.assertNotIn("@", got.why)


class NoEmail(RemCase):
    """With no alert email, an alert is kept at on the Mac's screen instead."""

    def test_one_that_couldnt_be_shown_is_shown_later(self):
        self.shown.works = False
        now = time.time()
        went = alerts.owner("Line stopped", "It stopped.", tag="line")
        self.assertEqual((went["mac"], went["email"], went["kept"]), (False, None, True))
        self.assertTrue(alerts.in_hand(went))
        alert_outbox.flush(now + MIN + 5)
        self.shown.works = True
        alert_outbox.flush(now + 3 * MIN)
        self.assertEqual([t for t, _ in self.shown.seen], ["Juniper: Line stopped"] * 3)
        alert_outbox.flush(now + 4 * MIN)
        self.assertEqual(len(self.shown.seen), 3)
        alert_outbox.flush(now + DAY + 5 * MIN)                          # and once more, since nobody opened it
        self.assertEqual(self.shown.seen[-1][0], "Juniper: Line stopped (from yesterday)")
        self.assertEqual(alert_outbox.everything(), [])
        self.mailed.assert_not_called()

    def test_one_somebody_opened_is_over(self):
        now = time.time()
        alerts.owner("Line stopped", "It stopped.")
        messages.set_read(hh.MAC, None)
        alert_outbox.flush(now + DAY + MIN)
        self.assertEqual((len(self.shown.seen), alert_outbox.everything()), (1, []))

    def test_what_the_shared_screen_mustnt_say_isnt_said_later_either(self):
        self.shown.works = False
        alerts.owner("A reminder didn't go out", "\"Call the vet\"", on_screen="(a personal one)")
        self.assertNotIn("vet", json.dumps(alert_outbox.everything()))

    def test_only_saved_is_never_told(self):
        self.with_a_phone()
        with mock.patch.object(alert_outbox, "_held", side_effect=OSError("full")):
            self.shown.works = False
            went = alerts.owner("Line stopped", "It stopped.")
        self.assertTrue(went["phone"])
        self.assertFalse(alerts.in_hand(went))


# ---- the phone, through the real door -----------------------------------------------------------------------

class DoorFeed(FeedCase):
    send, ask, refused, until = (getattr(door_tests.DoorCase, n) for n in ("send", "ask", "refused", "until"))

    def setUp(self):
        super().setUp()
        self.patch(phone_feed, "LOOK_S", 0.02)
        self.patch(phone_feed, "HOLD_S", 0.3)
        self.phone = APhone().paired()
        self.door = phone_door.Server(0, ME, phone_door.ROUTES + phone_feed.routes())
        self.addCleanup(self.door.close)

    def feed(self, since="", wait=0, phone=None):
        status, _, body = self.ask(path=f"/feed?since={since}&wait={wait}", phone=phone)
        self.assertEqual(status, 200, body)
        return json.loads(body)

    def post(self, path, said, phone=None):
        status, _, body = self.ask("POST", path, json.dumps(said).encode(), phone=phone)
        return status, json.loads(body)


class Feed(DoorFeed):
    def test_what_it_has(self):
        mid = messages.record(OWNER, "Hello", "Just Sam's")
        messages.record(hh.MAC, "Not this", "The Mac's")
        messages.record("alex-phone", "Nor this", "Alex's")
        got = self.feed()
        self.assertEqual([(m["id"], m["title"], m["body"], m["read"], m["new"]) for m in got["messages"]],
                         [(mid, "Hello", "Just Sam's", False, True)])
        self.assertNotIn("alert", got["messages"][0])
        self.assertEqual((got["reminders"], got["finished"]), ([], []))
        self.assertEqual(self.feed(got["mark"]), {"mark": got["mark"], "same": True})

    def test_what_came_before_the_phone_isnt_new_and_no_story_goes_along(self):
        messages.record(OWNER, "Old", "Before", now=time.time() - HOUR,
                        packet={"what": "the story", "origin": "code", "sender": "x"})
        row = self.feed()["messages"][0]
        self.assertEqual(set(row), {"id", "at", "title", "body", "read"})

    def test_it_waits_and_answers_the_moment_theres_something(self):
        self.patch(phone_feed, "HOLD_S", 4)
        mark, got = self.feed()["mark"], []
        t = threading.Thread(target=lambda: got.append((self.feed(mark, 1), time.monotonic())))
        t.start()
        time.sleep(0.3)
        self.assertEqual(got, [])
        sent = time.monotonic()
        messages.record(OWNER, "Now", "Something happened")
        t.join(4)
        self.assertEqual(got[0][0]["messages"][0]["title"], "Now")
        self.assertLess(got[0][1] - sent, 1)

    def test_nothing_new_is_said_after_a_while(self):
        mark = self.feed()["mark"]
        self.assertEqual(self.feed(mark, 1), {"mark": mark, "same": True})

    def test_only_the_newest_request_waits(self):
        self.patch(phone_feed, "HOLD_S", 3)
        mark, done = self.feed()["mark"], []
        t = threading.Thread(target=lambda: done.append(self.feed(mark, 1)) or done.append(time.monotonic()))
        t.start()
        time.sleep(0.2)
        began = time.monotonic()
        self.feed(mark, 0)
        t.join(4)
        self.assertLess(done[1] - began, 1)
        self.assertTrue(done[0]["same"])

    def test_a_line_that_changes_hands_while_it_waits(self):
        self.patch(phone_feed, "HOLD_S", 2)
        mark, got = self.feed()["mark"], []
        t = threading.Thread(target=lambda: got.append(self.ask(path=f"/feed?since={mark}&wait=1")))
        t.start()
        time.sleep(0.2)
        data = copy.deepcopy(HOUSE)
        data["lines"][OWNER]["person"] = "robin"
        hh.save(data)
        messages.record(OWNER, "Robin's", "Not for Sam")
        t.join(4)
        self.assertNotIn(b"Robin's", got[0][2])
        self.refused(self.ask(path="/feed?wait=0"), 401)

    def test_what_it_cant_make_sense_of(self):
        for path in ("/feed?since=x", "/feed?wait=2", "/feed?what=1", "/feed?since=" + "a" * 25):
            self.assertEqual(self.ask(path=path)[0], 400, path)
        for path, said in (("/holding", {"reminders": "x"}), ("/holding", {"reminders": ["../x"]}),
                           ("/holding", {"reminders": [], "ends": "soon"}), ("/holding", {"ends": True}),
                           ("/holding", {"ends": 10 ** 15}), ("/holding", {"reminders": ["aaaaaaaa-1234567890"] * 65}),
                           ("/shown", {"messages": [1]}), ("/seen", {"messages": ["zz"]}), ("/seen", [])):
            self.assertEqual(self.post(path, said)[0], 400, (path, said))
        self.assertEqual(devices.notes(self.phone.id), {})

    def test_a_list_that_cant_be_read_isnt_an_empty_one(self):
        with mock.patch.object(reminders, "everything", side_effect=json_state.Unreadable("damaged")):
            self.assertNotIn("reminders", self.feed())                   # the phone keeps what it has
        with mock.patch.object(messages, "all_of", side_effect=json_state.Unreadable("damaged")):
            self.assertEqual(self.ask(path="/feed?wait=0")[0], 503)

    def test_shown_ones_arent_new_any_more_and_only_on_that_phone(self):
        other = APhone().paired()
        mid = messages.record(OWNER, "Hello", "there")
        self.assertEqual(self.post("/shown", {"messages": [mid]}), (200, {"ok": True}))
        self.assertNotIn("new", self.feed()["messages"][0])
        self.assertTrue(self.feed(phone=other)["messages"][0]["new"])
        self.assertFalse(messages.is_read(OWNER, mid))

    def test_a_job_that_ended(self):
        with mock.patch.object(deferred, "undelivered", return_value=[
                {"id": "ab12", "state": "done", "request": "Look up boats", "result": "secret words"}]) as asked:
            got = self.feed()
        self.assertEqual([(j["id"], j["state"]) for j in got["finished"]], [("ab12", "done")])
        self.assertNotIn("secret words", json.dumps(got))
        asked.assert_called_with(OWNER, "sam.owner")

    def test_a_hold_on_a_job_is_in_their_messages_and_not_said_twice(self):
        deferred._say(OWNER, "It's waiting for Claude's limit.")
        deferred._say(OWNER, "The plan is nearly used up.")               # one doesn't push out the other
        self.assertEqual([m["body"] for m in self.feed()["messages"]],
                         ["The plan is nearly used up.", "It's waiting for Claude's limit."])
        deferred._say(hh.MAC, "The Mac's own")
        self.assertEqual(messages.all_of(hh.MAC), [])

    def test_asking_all_day_doesnt_fill_the_log_but_a_refusal_is_there(self):
        self.feed()
        self.post("/holding", {"reminders": []})
        self.assertEqual([s for s in self.logged if "200" in s], [])
        self.ask(path="/feed?since=x")
        self.until(lambda: any("what's new: 400" in s for s in self.logged))


class SomebodyElses(DoorFeed):
    """Another adult's phone: their own line and nothing else, and a house alarm whatever's shut."""

    def setUp(self):
        super().setUp()
        self.alexs = APhone("Alex's phone", door_tests.ALEXS).paired("alex-phone")
        self.shut = False
        self.patch(line_walls_check, "closed", lambda line, *items: self.shut and line != OWNER)

    def test_only_what_is_theirs(self):
        messages.record(OWNER, "Hello", "Just Sam's")
        mid = messages.record("alex-phone", "Hi", "Just Alex's")
        self.assertEqual([m["id"] for m in self.feed(phone=self.alexs)["messages"]], [mid])
        self.assertEqual([m["title"] for m in self.feed()["messages"]], ["Hello"])
        self.post("/seen", {"id": messages.all_of(OWNER)[0]["id"]}, phone=self.alexs)
        self.assertFalse(messages.all_of(OWNER)[0].get("read"))

    def test_while_its_shut_only_a_house_alarm(self):
        messages.record("alex-phone", "Hi", "Just Alex's")
        alerts.owner("Smoke in the house", "The hall's smoke sensor went off.", security=True, loud=True, kind=hh.ALARM)
        whole = self.feed(phone=self.alexs)
        self.assertEqual({m["title"] for m in whole["messages"]}, {"Hi", "Smoke in the house"})
        self.assertIn("reminders", whole)
        self.shut = True
        got = self.feed(phone=self.alexs)
        self.assertEqual([m["title"] for m in got["messages"]], ["Smoke in the house"])
        self.assertNotIn("reminders", got)
        self.assertIn("reminders", self.feed())                            # the owner's own is as it was
        self.shut = False
        self.assertEqual(len(self.feed(phone=self.alexs)["messages"]), 2)

    def test_an_alarm_isnt_lost_behind_the_ones_it_cant_have(self):
        alerts.owner("Smoke in the house", "The hall's smoke sensor went off.", security=True, loud=True, kind=hh.ALARM)
        for n in range(3):
            messages.record("alex-phone", f"Hi {n}", "Just Alex's")
        self.patch(phone_feed, "MESSAGES_MOST", 2)
        self.shut = True
        self.assertEqual([m["title"] for m in self.feed(phone=self.alexs)["messages"]], ["Smoke in the house"])

    def test_the_owners_alerts_arent_theirs(self):
        alerts.owner("Line stopped", "It stopped.", security=True)
        self.assertEqual(self.feed(phone=self.alexs)["messages"], [])


class Clearing(DoorFeed):
    def test_an_alert_opened_on_the_phone_is_cleared_everywhere(self):
        alerts.owner("Something was opened", "The shell is on at the Mac.", security=True)
        row = self.feed()["messages"][0]
        self.assertEqual((row["security"], row["alert"]), (True, True))
        self.assertEqual(self.post("/seen", {"messages": [row["id"]]}), (200, {"ok": True, "at_the_mac": []}))
        self.assertEqual((messages.waiting_for_owner(), messages.waiting_for_owner(OWNER)), ([], []))
        self.assertTrue(all(m["read"] for line in (hh.MAC, OWNER) for m in messages.all_of(line)))

    def test_one_about_the_phones_is_only_cleared_at_the_mac(self):
        """Somebody with a stolen phone can't take away the news that it got in."""
        phone_door._tell("Another phone tried", "It was refused.", "phone-door")
        row = self.feed()["messages"][0]
        self.assertTrue(row["only_at_the_mac"])
        self.assertEqual(self.post("/seen", {"messages": [row["id"]]})[1]["at_the_mac"], [row["id"]])
        self.assertEqual([len(messages.waiting_for_owner(line)) for line in (hh.MAC, OWNER)], [1, 1])
        self.assertFalse(messages.all_of(hh.MAC)[0]["read"])
        messages.clear_for_owner([messages.waiting_for_owner()[0]["id"]])
        self.assertEqual([len(messages.waiting_for_owner(line)) for line in (hh.MAC, OWNER)], [0, 0])

    def test_a_newer_one_in_its_place_isnt_cleared_with_it(self):
        """The owner tapped the old one; the new one they haven't seen."""
        alerts.owner("Low on space", "18 gigabytes", tag="disk")
        old = self.feed()["messages"][0]["id"]
        alerts.owner("Low on space", "2 gigabytes", tag="disk")
        self.post("/seen", {"messages": [old]})
        self.assertEqual([m["read"] for line in (OWNER, hh.MAC) for m in messages.all_of(line)], [False, False])

    def test_what_couldnt_be_saved_isnt_said_to_be_done(self):
        alerts.owner("Something was opened", "The shell is on.", security=True)
        mid = self.feed()["messages"][0]["id"]
        with mock.patch.object(messages.json_state, "save_list", side_effect=OSError("full")):
            self.assertEqual(self.post("/seen", {"messages": [mid]})[0], 503)
        self.assertEqual(self.post("/seen", {"messages": [mid]}), (200, {"ok": True, "at_the_mac": []}))
        self.assertEqual(messages.waiting_for_owner(), [])

    def test_nobody_elses_phone_clears_an_alert(self):
        alerts.owner("Something was opened", "The shell is on.", security=True)
        mark = messages.all_of(hh.MAC)[0]["alert"]
        mine = messages.record("alex-phone", "x", "y", security=True, alert=mark)
        self.assertEqual(messages.seen_by_owner("alex-phone", [mine], "alex.adult"), [])
        self.assertEqual(len(messages.waiting_for_owner()), 1)
        self.assertTrue(messages.is_read("alex-phone", mine))
        theirs = messages.all_of(OWNER)[0]["id"]                          # and the owner's old phone, once the line is Alex's
        messages.seen_by_owner(OWNER, [theirs], "alex.adult")
        self.assertEqual(len(messages.waiting_for_owner()), 1)

    def test_an_id_from_another_line_finds_nothing(self):
        alerts.owner("Something was opened", "The shell is on.", security=True)
        self.post("/seen", {"messages": [messages.all_of(hh.MAC)[0]["id"]]})
        self.assertEqual(len(messages.waiting_for_owner()), 1)


# ---- reminders a phone rings by itself ------------------------------------------------------------------------

class Handed(DoorFeed):
    def setUp(self):
        super().setUp()

    def key_of(self, rid):
        return reminders.key(reminders._row(rid))

    def due(self, rid):
        return reminders._row(rid)["due"]

    def held(self, rid, at=None, ends=0):
        at = self.due(rid) - HOUR if at is None else at
        devices.note(self.phone.id, holds=[self.key_of(rid)], held_at=at, ends=ends)

    def test_whats_coming(self):
        mine = self.add(who=["me"], scope="personal", text="Call the vet", at="7 pm")["id"]
        family = self.add(who=["everyone"], text="Bins out", at="6 pm", urgent=True)["id"]
        self.add(who=["Alex"], text="Alex only", at="8 pm")
        self.add(who=["me"], text="Far off", at="in 200 hours")
        got = reminders.coming("sam", NOW)
        self.assertEqual([(g["key"], g["text"], g["kind"], g["urgent"]) for g in got],
                         [(self.key_of(family), "Bins out", "family", True),
                          (self.key_of(mine), "Call the vet", "personal", False)])
        self.assertEqual([g["text"] for g in reminders.coming("alex", NOW)], ["Bins out", "Alex only"])
        for person in ("robin", "jo", "nobody"):                          # a child's phone isn't handed any
            self.assertEqual(reminders.coming(person, NOW), [])

    def test_each_time_of_a_repeating_one_keeps_its_name(self):
        rid = self.add(who=["me"], every="day")["id"]
        first, second = [g["key"] for g in reminders.coming("sam", NOW)][:2]
        self.assertEqual(first, self.key_of(rid))
        self.assertEqual(len(reminders.coming("sam", NOW)), 7)
        self.tick(self.due(rid))
        self.assertEqual(reminders.coming("sam", self.due(rid) + 1)[0]["key"], second)

    def test_never_too_many(self):
        self.patch(reminders, "HAND_OVER_MOST", 5)
        for n in range(4):
            self.add(who=["me"], every="day", text=f"Number {n}")
        self.assertEqual(len(reminders.coming("sam", NOW)), 5)

    def test_one_the_phone_holds_isnt_emailed(self):
        rid = self.add(who=["me"], scope="personal", text="Call the vet")["id"]
        self.held(rid)
        self.tick(self.due(rid))
        self.mailed.assert_not_called()
        self.assertEqual((self.status(rid), reminders._row(rid)["sent"]["sam"]["way"]), ("sent", "phone"))
        self.assertEqual(messages.all_of(OWNER)[0]["reminder"], f"{rid}-{round(self.due(rid))}")

    def test_one_it_may_not_have_is(self):
        """It never said so, it hasn't been heard from for days, or its app will have run out."""
        for what, held in (("nothing", None), ("long ago", {"at": NOW - 4 * DAY}),
                           ("run out", {"ends": round(NOW + HOUR)})):
            with self.subTest(what):
                self.mailed.reset_mock()
                self.beat(NOW)
                rid = self.add(who=["me"], scope="personal", text="Call the vet")["id"]
                if held is not None:
                    self.held(rid, **held)
                self.tick(self.due(rid))
                self.mailed.assert_called_once()
                devices.note(self.phone.id, holds=[], held_at=0, ends=0)

    def test_holding_another_time_of_it_doesnt_count(self):
        rid = self.add(who=["me"], scope="personal", text="Call the vet")["id"]
        devices.note(self.phone.id, holds=[f"{rid}-{round(self.due(rid)) + 60}"], held_at=NOW)
        self.tick(self.due(rid))
        self.mailed.assert_called_once()

    def test_a_phone_taken_off_holds_nothing(self):
        rid = self.add(who=["me"], scope="personal", text="Call the vet")["id"]
        self.held(rid)
        devices.remove(self.phone.id)
        self.assertFalse(devices._notes_path(self.phone.id).exists())
        self.tick(self.due(rid))
        self.mailed.assert_called_once()

    def test_a_family_one_for_the_owner_reaches_them_away_from_the_mac(self):
        for line in (OWNER, hh.MAC):                                      # whoever set it
            self.mailed.reset_mock()
            self.beat(NOW)
            rid = self.add(line=line, who=["Sam", "Alex"])["id"]
            self.tick(self.due(rid))
            self.mailed.assert_called_once()
            self.assertEqual(self.status(rid), reminders.WAITING)
            self.assertEqual(messages.all_of(OWNER)[0]["reminder"], f"{rid}-{round(self.due(rid))}")
            reminders.done(OWNER, rid)
        self.mailed.reset_mock()
        self.beat(NOW)
        rid = self.add(who=["Alex"])["id"]
        self.tick(self.due(rid))
        self.mailed.assert_not_called()                                   # it isn't for the owner

    def test_its_kept_until_the_mac_has_got_to_it(self):
        """The runner looks every half minute, and the phone says what it holds in between."""
        rid = self.add(who=["me"], scope="personal", text="Call the vet", every="day")["id"]
        at = self.due(rid)
        self.assertEqual(reminders.coming("sam", at + 20)[0]["key"], self.key_of(rid))
        first = self.key_of(rid)
        self.held(rid)
        self.tick(at + 25)
        self.assertNotIn(first, [g["key"] for g in reminders.coming("sam", at + 26)])

    def test_the_phone_rang_it_while_the_mac_slept(self):
        """It wasn't missed, and it wasn't late."""
        for late in (2 * HOUR, 20 * MIN):
            with self.subTest(late):
                self.beat(NOW)
                rid = self.add(who=["me"], scope="personal", text="Call the vet")["id"]
                self.held(rid)
                self.tick(self.due(rid) + late)
                self.assertEqual((self.status(rid), self.owner_alerts()), ("sent", []))
        self.beat(NOW)
        rid = self.add(who=["Sam", "Alex"])["id"]
        self.held(rid)
        self.tick(self.due(rid) + 2 * HOUR)
        self.assertEqual(self.status(rid), "missed")                      # nobody told Alex
        self.assertIn("for Alex never went out", self.owner_alerts()[0]["body"])
        self.beat(NOW)
        rid = self.add(who=["Sam", "Alex"], text="Again")["id"]           # nor does Sam opening it tell Alex
        reminders.opened_on_phone("sam", self.key_of(rid), self.due(rid) + 2 * HOUR)
        self.tick(self.due(rid) + 2 * HOUR)
        self.assertEqual(self.status(rid), "missed")

    def test_rung_and_let_go_before_the_mac_looked(self):
        for opened in (True, False):
            with self.subTest(opened=opened):
                self.beat(NOW)
                rid = self.add(who=["me"], scope="personal", text="Call the vet")["id"]
                at, key = self.due(rid), self.key_of(rid)
                self.held(rid)
                if opened:
                    reminders.opened_on_phone("sam", key, at + 3)
                    devices.note(self.phone.id, holds=[])
                else:
                    with mock.patch.object(phone_feed.time, "time", return_value=at + 3):
                        phone_feed._holding(phone_door.Asked(self.phone_now(), "", b'{"reminders": []}'))
                self.tick(at + 25)
                self.mailed.assert_not_called()
                self.assertEqual(self.status(rid), "sent")

    def test_seen_or_done_or_cancelled_and_its_email_neednt_go(self):
        self.mailed.return_value = NO
        family = self.add(who=["me"], text="One")["id"]
        personal = self.add(who=["me"], scope="personal", text="Two")["id"]
        other = self.add(who=["me"], text="Three")["id"]
        self.tick(self.due(family))
        self.assertEqual(len(self.waiting()), 3)
        reminders.done(OWNER, family)
        reminders.cancel(OWNER, other)
        self.assertEqual([e["body"] for e in self.waiting()], ["Two"])
        with mock.patch.object(phone_feed.reminders.time, "time", return_value=self.due(personal) + 5):
            two = next(m["id"] for m in messages.all_of(OWNER) if m["body"] == "Two")
            phone_feed._seen(phone_door.Asked(self.phone_now(), "", json.dumps({"messages": [two]}).encode()))
        self.assertEqual(self.waiting(), [])

    def phone_now(self):
        return devices.standing(self.phone.id)[0]

    def test_repeats_of_an_urgent_one_arent_emailed_each_time(self):
        rid = self.add(who=["me"], urgent=True)["id"]
        for m in range(0, 12):
            self.tick(self.due(rid) + m * MIN)
        self.mailed.assert_called_once()

    def test_opened_on_the_phone_that_rang_it(self):
        rid = self.add(who=["me"], urgent=True)["id"]
        self.held(rid)
        at, key = self.due(rid), self.key_of(rid)
        self.assertFalse(reminders.opened_on_phone("sam", key, at - HOUR))  # not before its time
        self.assertFalse(reminders.opened_on_phone("alex", key, at))
        self.tick(at)
        self.assertTrue(reminders.opened_on_phone("sam", key, at + 5))
        self.tick(at + 6 * MIN)
        self.assertEqual((self.status(rid), len(self.shown.seen)), ("acknowledged", 1))

    def test_opened_a_moment_before_the_mac_got_to_it(self):
        rid = self.add(who=["me"], every="day", urgent=True)["id"]
        at = self.due(rid)
        self.assertTrue(reminders.opened_on_phone("sam", self.key_of(rid), at))
        self.tick(at + 20)
        self.tick(at + 50)
        self.assertEqual(self.status(rid), "acknowledged")
        nxt = next(r for r in reminders.everything() if r.get("after") == rid)
        self.assertNotIn("opened_on_phone", nxt)                          # tomorrow's is still to come

    def test_an_email_the_server_wont_take_is_kept_and_said_without_its_words(self):
        rid = self.add(who=["me"], scope="personal", text="Call the vet")["id"]
        self.mailed.return_value = NO
        self.tick(self.due(rid))
        self.assertEqual(self.status(rid), "sent")
        self.assertIn("a personal one for Sam", self.entry(hh.MAC, "A reminder hasn't been emailed yet")["body"])
        self.assertNotIn("vet", json.dumps([messages.all_of(hh.MAC), self.shown.seen]))
        self.mailed.return_value = True
        alert_outbox.flush(time.time() + 2 * MIN)
        self.assertIn("Call the vet", self.mailed.call_args.args[1])

    def test_what_its_told_when_its_set(self):
        self.assertIn("on their phone, or by email if it hasn't picked it up",
                      self.add(who=["me"], scope="personal", text="Call the vet")["said"])
        devices.remove(self.phone.id)
        self.assertIn(", by email:", self.add(who=["me"], scope="personal", text="Call the vet")["said"])

    def test_the_phone_says_what_it_holds_and_what_was_opened(self):
        self.beat(time.time())
        rid = reminders.add(OWNER, ["me"], "Call the vet", "in 20 minutes", scope="personal")["id"]
        got = self.feed()["reminders"]
        self.assertEqual([(g["key"], g["at"]) for g in got], [(self.key_of(rid), round(self.due(rid)))])
        ends = int(time.time()) + 6 * DAY
        self.assertEqual(self.post("/holding", {"reminders": [got[0]["key"]], "ends": ends}), (200, {"ok": True}))
        self.assertTrue(devices.holds("sam", got[0]["key"], self.due(rid), time.time()))
        self.assertEqual(self.post("/holding", {"reminders": []})[0], 200)  # all of them, each time
        self.assertFalse(devices.holds("sam", got[0]["key"], self.due(rid), time.time()))
        with mock.patch.object(reminders, "opened_on_phone") as opened:
            self.assertEqual(self.post("/seen", {"reminders": [got[0]["key"]]}), (200, {"ok": True, "at_the_mac": []}))
        opened.assert_called_once_with("sam", got[0]["key"])

    def test_a_cancelled_one_is_gone_from_the_phones_list(self):
        self.beat(time.time())
        rid = reminders.add(OWNER, ["me"], "Call the vet", "in 20 minutes", scope="personal")["id"]
        mark = self.feed()["mark"]
        reminders.cancel(OWNER, rid)
        got = self.feed(mark, 1)
        self.assertEqual(got["reminders"], [])


# ---- the app that's about to run out ------------------------------------------------------------------------------

class RunsOut(FeedCase):
    def setUp(self):
        super().setUp()
        self.phone = APhone().paired()
        self.ends = datetime.fromisoformat(f"{FRIDAY} 15:30").timestamp()
        devices.note(self.phone.id, ends=int(self.ends))
        self.told = []
        self.patch(alerts, "owner", lambda title, text, **k: self.told.append((title, text)) or {"email": True})

    def at(self, days, hour):
        return datetime.fromtimestamp(self.ends - days * DAY).replace(hour=hour, minute=0).timestamp()

    def test_told_the_day_before_in_the_daytime_once(self):
        for days, hour in ((3, 12), (2, 20), (1, 8)):
            self.assertEqual(phone_feed.look(self.at(days, hour)), 0, (days, hour))
        self.assertEqual(phone_feed.look(self.at(1, 9)), 1)
        title, text = self.told[0]
        self.assertEqual(title, "The app on your iPhone runs out tomorrow")
        self.assertIn("Friday", text)
        self.assertIn("3:30 PM", text)
        self.assertEqual((phone_feed.look(self.at(1, 10)), phone_feed.look(self.at(0, 10))), (0, 0))
        self.assertIn("runs out on Friday", phone_feed.problems(self.at(1, 10))[0])
        self.assertIn("ran out on Friday", phone_feed.problems(self.ends + HOUR)[0])

    def test_built_again_is_a_new_date(self):
        phone_feed.look(self.at(1, 9))
        devices.note(self.phone.id, ends=int(self.ends + 7 * DAY))
        self.assertEqual((phone_feed.look(self.at(1, 10)), phone_feed.problems(self.at(1, 10))), (0, []))
        self.assertEqual(phone_feed.look(self.at(1, 9) + 7 * DAY), 1)

    def test_two_phones_have_two_dates(self):
        other = APhone("Sam's old phone").paired()
        phone_feed.look(self.at(1, 9))
        self.assertEqual(self.told[0][0], "The app on Sam's test phone runs out tomorrow")
        with mock.patch.object(alert_outbox, "withdraw") as gone:
            body = json.dumps({"reminders": [], "ends": 0}).encode()
            phone_feed._holding(phone_door.Asked(devices.standing(other.id)[0], "", body))
            gone.assert_not_called()                                      # it never had one
            body = json.dumps({"reminders": [], "ends": int(time.time()) + 7 * DAY}).encode()
            phone_feed._holding(phone_door.Asked(devices.standing(other.id)[0], "", body))
            gone.assert_called_once_with(f"phone-app:{other.id}")

    def test_not_told_is_tried_again(self):
        with mock.patch.object(alerts, "owner", return_value={"mac": False, "phone": True, "email": None, "kept": False}):
            self.assertEqual(phone_feed.look(self.at(1, 9)), 0)
        self.assertEqual(phone_feed.look(self.at(1, 10)), 1)

    def test_an_app_that_doesnt_run_out_and_one_taken_off(self):
        devices.note(self.phone.id, ends=0)
        self.assertEqual((phone_feed.look(self.at(1, 9)), phone_feed.problems(self.at(1, 9))), (0, []))
        devices.note(self.phone.id, ends=int(self.ends))
        devices.remove(self.phone.id)
        self.assertEqual((phone_feed.look(self.at(1, 9)), phone_feed.problems(self.at(1, 9))), (0, []))

    def test_the_self_check_says_so(self):
        self.assertTrue(any("has to be made again" in p for p in system_check.reaching(self.at(1, 9))[0]))


class Pieces(FeedCase):
    def test_the_program_hands_the_door_these(self):
        import inspect
        from assistant import main
        self.assertIn("phone_feed.routes()", inspect.getsource(main))
        self.assertEqual({(r.method, r.path) for r in phone_feed.routes()},
                         {("GET", "/feed"), ("POST", "/holding"), ("POST", "/shown"), ("POST", "/seen"), ("POST", "/push"),
                          ("POST", "/card")})

    def test_the_test_alert_says_which_way_worked(self):
        with mock.patch("builtins.print") as out:
            system_check.main(["test-alert"])
        self.assertIn("your phone's Messages: no phone yet", [c.args[0] for c in out.call_args_list])
        self.with_a_phone()
        with mock.patch("builtins.print") as out:
            system_check.main(["test-alert"])
        said = [c.args[0] for c in out.call_args_list]
        self.assertEqual(said, ["the Mac's screen: shown",
                                "your phone's Messages: saved, and the app shows it while it's open",
                                "a push to your phone: not set up",
                                "email: sent"])

    def test_a_phones_notes_are_the_owners_alone(self):
        phone = APhone().paired()
        devices.note(phone.id, ends=5)
        self.assertTrue(private_logs.is_private(devices._notes_path(phone.id)))
        with self.assertRaises(ValueError):
            devices.notes("../devices")

    def test_the_keyboard_clears_the_phones_copy_too(self):
        self.with_a_phone()
        alerts.owner("Something was opened", "The shell is on.", security=True)
        self.assertEqual(len(messages.waiting_for_owner(OWNER)), 1)
        messages.clear_for_owner([m["id"] for m in messages.waiting_for_owner()])
        self.assertEqual(messages.waiting_for_owner(OWNER), [])
        self.assertIn("own phone", mac_use.__doc__)


if __name__ == "__main__":
    unittest.main()
