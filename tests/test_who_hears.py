# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Who hears what, in the made-up house of six: each kind of alert, reminder
and message, as suggested and with the owner's answers opened and closed. What
reaches each person, by which way, and that nobody else gets a word of it."""
import contextlib
import json
import time
import unittest
from datetime import datetime
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests.test_lines import House
from tests.test_reminders import EMAIL, NOW, Shown

from assistant import (
    alert_outbox, alerts, apns, config, credentials, devices, family_tools as ft, flight_recorder, ha_events, house_rules,
    household as hh, json_state, location_sharing, messages, notes_tool, phone_feed, private_logs, reminders, upkeep)

FOLK = ("sam", "alex", "kim", "robin", "drew", "jo")
AT = {"alex": "alex@example.com", "kim": "kim@example.com"}
ALL_WAYS = {"app", "push", "email"}
APP = {"app", "push"}
SCREEN = {"screen"}
NUMBERS = {"emergency": "555-0100", "helpline": "A made-up helpline, 555-0101,"}
REAL_SEND = alerts._send_email


def said(words="please"):
    return lambda: (words, "")


class Hears(House):
    """Everybody's phone is in and takes a push. The owner's email works, and Alex's and Kim's are proved."""

    def setUp(self):
        super().setUp()
        self.shown, self.pushed, self.mails, self.takes, self.mail_goes = Shown(), [], [], set(FOLK), True
        for where, name, does in (
                (alerts, "notify", self.shown), (location_sharing, "_out_of_time_machine", lambda: None),
                (alerts, "_send_email", self._mail), (apns, "ready", lambda: True),
                (apns, "message", self._push), (alerts, "can_push", lambda line: str(line).removesuffix("-phone") in self.takes)):
            p = mock.patch.object(where, name, does)
            p.start()
            self.addCleanup(p.stop)
        for who in FOLK:
            self.with_a_phone(f"{who}-phone")
        config.change(alert_email=EMAIL)
        credentials.put(alerts.SECRET, "test-token-not-real")
        alerts.send_test_email()
        alerts.confirm_email()
        hh.save({**hh.raw(), "help": NUMBERS})
        for who, address in AT.items():
            self.prove(who, address)
        json_state.write(reminders._heartbeat(), {"at": NOW})
        self.fresh()

    def _mail(self, subject, body, stamp=None, to=""):
        if self.mail_goes:
            self.mails.append((to or EMAIL["address"], subject, body))
        return self.mail_goes

    def _push(self, line, mid, title, text, **how):
        self.pushed.append((line, title, text, how))
        return line.removesuffix("-phone") in self.takes

    def prove(self, who, address):
        self.assertEqual(alerts.send_code(who, address), "")
        code = self.mails[-1][2].partition("read back is ")[2][:4]
        self.assertEqual(alerts.code_read_back(who, code), address)
        hh.answer(who, email=address)

    def fresh(self):
        self.shown.seen.clear()
        self.pushed.clear()
        self.mails.clear()
        for f in [messages.path(line) for line in ("mac", *(f"{who}-phone" for who in FOLK))] + [alert_outbox.path()]:
            if f.exists():
                json_state.save_list(f, [])

    def ways(self):
        """{who, or "mac": the ways something got to them}"""
        out = {}
        for who in FOLK:
            here = ({"app"} if messages.all_of(f"{who}-phone") else set()) | \
                ({"push"} if any(p[0] == f"{who}-phone" for p in self.pushed) else set()) | \
                ({"email"} if any(m[0] == AT.get(who, EMAIL["address"] if who == "sam" else None) for m in self.mails) else set())
            if here:
                out[who] = here
        if self.shown.seen or messages.all_of("mac"):
            out["mac"] = {"screen"}
        return out

    def on_the_mac(self):
        return " ".join([f"{t} {x}" for t, x in self.shown.seen] + [f"{m['title']} {m['body']}" for m in messages.all_of("mac")])

    def in_emails(self):
        return " ".join(f"{s} {b}" for _, s, b in self.mails)

    def body(self, who):
        return messages.all_of(f"{who}-phone")[0]["body"]

    def answered(self, who, **given):
        hh.answer(who, **given)
        self.fresh()


# ---- the assistant's and the house's own alerts ---------------------------------------------------------

class Alerts(Hears):
    def test_a_security_alert(self):
        def goes(**how):
            self.fresh()
            alerts.owner("A phone was added", "A phone was paired.", security=True, **how)
            return self.ways()
        self.assertEqual(goes(), {"sam": ALL_WAYS, "mac": SCREEN})
        hh.answer("alex", hears=[hh.SECURITY])
        self.assertEqual(goes(), {"sam": ALL_WAYS, "alex": ALL_WAYS, "mac": SCREEN})
        self.assertEqual(self.body("alex"), "Sam was told this too: A phone was paired.")
        goes(on_screen="Something changed.")                               # details that are only the owner's stay theirs
        self.assertIn("A phone was paired.", self.body("sam"))
        self.assertEqual(self.body("alex"), "Sam was told this too: Something changed.")
        self.assertNotIn("paired", " ".join(b for to, _, b in self.mails if to == AT["alex"]))

    def test_only_the_owner_clears_one(self):
        hh.answer("alex", hears=[hh.SECURITY])
        self.fresh()
        alerts.owner("A phone was added", "A phone was paired.", security=True)
        theirs, mine = messages.all_of("alex-phone")[0], messages.all_of("sam-phone")[0]
        messages.seen_by_owner("alex-phone", [theirs["id"]], "alex.adult")
        self.assertTrue(messages.all_of("alex-phone")[0]["read"])
        self.assertEqual(len(messages.waiting_for_owner()), 1)
        self.assertFalse(messages.all_of("sam-phone")[0]["read"])
        messages.seen_by_owner("sam-phone", [mine["id"]], "sam.owner")
        self.assertEqual(messages.waiting_for_owner(), [])

    def test_the_house_being_used(self):
        def uses(line):
            self.fresh()
            (private_logs.HOME / "home" / "told.json").unlink(missing_ok=True)
            with mock.patch.object(house_rules.threading, "Thread", Now):
                house_rules.tell(line, "lock.front", "Front door", "unlocked", True, NOW)
            return self.ways()
        self.assertEqual(uses("robin-phone"), {"sam": ALL_WAYS, "mac": SCREEN})
        for who in ("alex", "kim"):
            hh.answer(who, hears=[hh.HOUSE_USE])
        self.assertEqual(uses("robin-phone"), {"sam": ALL_WAYS, "alex": APP, "kim": APP, "mac": SCREEN})
        self.assertIn("Front door was unlocked from Robin Example's phone", self.body("alex"))
        self.assertNotIn("Front door", self.on_the_mac() + " ".join(p[2] for p in self.pushed))     # a lock screen is anybody's to read
        self.assertEqual(set(uses("alex-phone")), {"sam", "kim", "mac"})   # it's what they did themselves
        with mock.patch.object(house_rules.threading, "Thread", Now):
            self.fresh()
            house_rules._count_out({"name": "Front door", "did": "unlocked", "more": 2, "last": NOW, "place": "x", "used": True, "who": "kim"})
        self.assertEqual(set(self.ways()), {"sam", "alex", "mac"})

    def test_smoke_reaches_every_adult_and_no_child(self):
        def goes_off():
            self.fresh()
            st = {"going": {"binary_sensor.s": {"at": NOW, "name": "Kitchen smoke", "what": "smoke"}}, "known": {}}
            with mock.patch.object(ha_events.home_speaker, "called", return_value=""):
                ha_events.Watch._tell(st, ["binary_sensor.s"], NOW)
            return self.ways()
        everyone = {"sam": ALL_WAYS, "alex": ALL_WAYS, "kim": ALL_WAYS, "mac": SCREEN}
        self.assertEqual(goes_off(), everyone)
        self.assertIn("It's going to Sam, Alex and Kim, and nobody else has been told.", self.body("alex"))
        self.assertEqual({p[3]["sound"] for p in self.pushed}, {True})
        d = hh.raw()
        for who in ("alex", "kim"):
            d["people"][who].pop("answers")                                # nobody has answered for them
        hh.save(d)
        self.assertEqual({k: v for k, v in goes_off().items() if k != "mac"}, {"sam": ALL_WAYS, "alex": APP, "kim": APP})
        devices.remove(next(p.id for p in devices.every() if p.person == "kim"))
        self.assertEqual(set(goes_off()), {"sam", "alex", "mac"})
        self.assertIn("It's going to Sam and Alex, and nobody else has been told. Kim may not hear it", self.on_the_mac())
        self.takes.discard("alex")                                         # a phone that can't be made to ring isn't being told
        goes_off()
        self.assertIn("Nobody else has been told. Alex and Kim may not hear it", self.on_the_mac())

    def test_the_assistant_in_trouble_and_when_its_over(self):
        def full():
            self.fresh()
            upkeep.check_disk(NOW, {}, free=1.0)
            return self.ways()
        self.assertEqual(full(), {"sam": APP, "mac": SCREEN})
        hh.answer("kim", hears=[hh.TROUBLE])
        self.assertEqual(full(), {"sam": APP, "kim": APP, "mac": SCREEN})
        self.takes.discard("kim")
        self.assertEqual(full()["kim"], ALL_WAYS)                          # nothing took the push, so it's emailed
        alerts.settled("The Mac has room again", "Plenty.", tag=upkeep.DISK_TAG)
        self.assertEqual([m["title"] for m in messages.all_of("kim-phone")], ["The Mac has room again"])
        self.assertEqual(messages.all_of("alex-phone"), [])

    def test_every_kind_of_trouble_says_it_is(self):
        """Each of the program's own watches, by what it hands over."""
        for name in ("upkeep", "signin_expiry", "tailscale_watch", "vendor_status", "line_watchdog"):
            text = (config.REPO / "assistant" / f"{name}.py").read_text()
            self.assertEqual(text.count("alerts.owner("), text.count("kind=household.TROUBLE"), name)

    def test_nobody_hears_who_isnt_an_adult(self):
        d = hh.raw()
        for who in ("robin", "jo"):
            d["people"][who]["answers"]["hears"] = list(hh.CAN_HEAR)
        hh.save(d)
        for kind in (*hh.CAN_HEAR, hh.ALARM, "", "nonsense"):
            self.fresh()
            alerts.owner("x", "y", kind=kind)
            self.assertLessEqual(set(self.ways()), {"sam", "alex", "kim", "mac"}, kind)
        self.assertEqual(hh.hears(hh.load(), ""), [])

    def test_a_house_of_one_is_as_it_was(self):
        d = hh.raw()
        d["people"], d["lines"] = {"sam": d["people"]["sam"]}, {k: v for k, v in d["lines"].items() if k in ("mac", "sam-phone")}
        hh.save({**d, "kind": "one"})
        self.fresh()
        for kind in (*hh.CAN_HEAR, hh.ALARM):
            alerts.owner("x", "y", kind=kind)
        self.assertEqual(set(self.ways()), {"sam", "mac"})
        self.assertEqual(ha_events._who_hears(), " Nobody else has been told.")

    def test_another_adult_never_holds_up_the_owner(self):
        hh.answer("alex", hears=[hh.TROUBLE])
        self.fresh()
        for broken in ("_begin", "address_of"):
            with mock.patch.object(alerts, broken, side_effect=RuntimeError("boom")):
                self.assertTrue(alerts.owner("x", "y", kind=hh.TROUBLE)["push"], broken)
        private_logs.write(hh.path(), "{broken")
        self.assertTrue(alerts.owner("x", "y", security=True)["email"])


class Now:
    """A thread that's done as soon as it starts."""

    def __init__(self, target, args=(), kwargs=None, **_):
        self.go = lambda: target(*args, **(kwargs or {}))

    def start(self):
        self.go()


# ---- another adult's own address ------------------------------------------------------------------------

class TheirAddress(Hears):
    def test_only_with_the_code_that_went_there(self):
        self.assertEqual(alerts.send_code("alex", "new@example.com", NOW), "")
        to, _, text = self.mails[-1]
        self.assertEqual(to, "new@example.com")
        code = text.partition("read back is ")[2][:4]
        self.assertNotIn(code, alerts._addresses_file().read_text().split('"salt"')[0])
        self.assertTrue(private_logs.is_private(alerts._addresses_file()))
        wrong = f"{(int(code) + 1) % 10_000:04d}"
        self.assertEqual(alerts.code_read_back("alex", wrong, NOW), "")
        self.assertEqual(alerts.code_read_back("kim", code, NOW), "")
        self.assertEqual(alerts.code_read_back("alex", code, NOW + alerts.CODE_GOOD_S + 1), "")
        self.assertEqual(alerts.address_of("alex"), AT["alex"])            # the old one stands until then
        self.assertEqual(alerts.code_read_back("alex", f" {code[:2]} {code[2:]} ", NOW), "new@example.com")
        self.assertEqual(alerts.address_of("alex"), "")                    # what's answered isn't what's proved
        hh.answer("alex", email="new@example.com")
        self.assertEqual(alerts.address_of("alex"), "new@example.com")
        self.assertEqual(alerts.code_read_back("alex", code, NOW), "")     # once

    def test_five_tries(self):
        alerts.send_code("alex", "new@example.com", NOW)
        code = self.mails[-1][2].partition("read back is ")[2][:4]
        for n in range(alerts.CODE_TRIES):
            self.assertEqual(alerts.code_read_back("alex", "nope", NOW), "")
        self.assertEqual(alerts.code_read_back("alex", code, NOW), "")

    def test_who_and_when(self):
        for who in ("sam", "robin", "jo", "nobody"):
            self.assertIn("Only another adult", alerts.send_code(who, "x@example.com"))
        self.assertIn("doesn't look like", alerts.send_code("alex", "alex at home"))
        self.mail_goes = False
        self.assertIn("didn't go", alerts.send_code("alex", "x@example.com"))
        config.change(alert_email={"address": "other@example.com"})
        self.assertIn("your own alert email first", alerts.send_code("alex", "x@example.com"))

    def test_nothing_goes_to_one_that_isnt_proved(self):
        self.answered("alex", hears=list(hh.CAN_HEAR), email="typo@example.com")
        alerts.owner("x", "y", security=True)
        self.assertEqual(self.ways()["alex"], APP)
        self.assertEqual(alerts.look_in_the_app("alex"), (False, False))
        self.assertEqual({m[0] for m in self.mails}, {EMAIL["address"]})

    def test_it_comes_from_the_owners_account(self):
        with mock.patch.object(alerts.smtplib, "SMTP") as box:
            self.assertTrue(REAL_SEND("Hi", "there", to=AT["alex"]))
        sent = box.return_value.send_message.call_args.args[0]
        self.assertEqual((sent["From"], sent["To"]), (EMAIL["address"], AT["alex"]))

    def test_one_waiting_is_tried_again_and_dropped_once_they_have_no_address(self):
        self.answered("alex", hears=[hh.SECURITY])
        self.mail_goes = False
        alerts.owner("A phone was added", "x", security=True)
        waiting = alert_outbox.everything()
        self.assertEqual([e.get("to") for e in waiting], [None, "alex"])
        self.assertNotIn(AT["alex"], alert_outbox.path().read_text())
        self.assertEqual(alert_outbox._whom(waiting), "you and Alex")
        self.mail_goes = True
        alert_outbox.flush(time.time() + 400)
        self.assertEqual({m[0] for m in self.mails}, {EMAIL["address"], AT["alex"]})
        self.assertEqual(alert_outbox.everything(), [])
        self.mails.clear()
        eid = alert_outbox.put("s", "b", to="alex")
        good = hh.path().read_text()
        private_logs.write(hh.path(), "{broken")                           # nobody can tell just now
        self.assertFalse(alert_outbox.try_now(eid))
        self.assertEqual(len(alert_outbox.everything()), 1)
        private_logs.write(hh.path(), good)
        hh.answer("alex", email="")
        self.assertFalse(alert_outbox.try_now(eid))
        self.assertEqual((alert_outbox.everything(), self.mails), ([], []))

    def test_a_record_of_them_that_cant_be_read(self):
        f = alerts._addresses_file()
        private_logs.write(f, "{broken")
        self.assertEqual(alerts.address_of("kim"), AT["kim"])              # its last good copy is put back
        eid = alert_outbox.put("s", "b", to="alex")
        for at in (f, json_state._spare(f)):
            private_logs.write(at, "{broken")
        self.assertEqual(alerts.address_of("kim"), "")
        self.assertFalse(alert_outbox.try_now(eid))
        self.assertEqual(len(alert_outbox.everything()), 1)                # kept: nobody said they have no address
        self.assertIn("can't be read", " ".join(alerts.problems()))
        self.assertEqual(alerts.code_read_back("alex", "0000"), "")
        self.prove("alex", AT["alex"])
        self.assertNotIn("can't be read", " ".join(alerts.problems()))

    def test_a_full_mailbox_of_theirs_never_holds_up_the_owners(self):
        full = alerts.NotSent("the mail service isn't taking any just now", just_now=True)
        for to in ("alex", "alex", ""):
            alert_outbox.put("s", "b", to=to)
        with mock.patch.object(alerts, "_send_email", lambda *a, to="", **k: full if to else self._mail(*a, to=to)):
            self.assertEqual(alert_outbox.flush(time.time() + 400), {"sent": 1})
        self.assertEqual((len(alert_outbox.everything()), alert_outbox._state()), (2, {}))

    def test_one_about_the_same_thing_takes_only_their_own_place(self):
        for to in ("", "alex", "kim", "alex"):
            alert_outbox.put("s", "b", tag="disk", to=to)
        self.assertEqual([e.get("to") for e in alert_outbox.everything()], [None, "kim", "alex"])
        alert_outbox.withdraw("disk", "")
        self.assertEqual([e.get("to") for e in alert_outbox.everything()], ["kim", "alex"])
        alert_outbox.withdraw("disk")
        self.assertEqual(alert_outbox.everything(), [])

    def test_one_given_up_says_whose(self):
        self.mail_goes = False
        alert_outbox.try_now(alert_outbox.put("s", "b", to="kim", good_for_s=60, now=NOW), NOW)
        alert_outbox._give_up(NOW + 1000)
        self.assertIn("An email to Kim never went", self.on_the_mac())


# ---- reminders ------------------------------------------------------------------------------------------

class Reminders(Hears):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(reminders.home_speaker, "called", return_value="")
        p.start()
        self.addCleanup(p.stop)

    def sets(self, line, who, scope, **more):
        return reminders.add(line, [w.title() for w in who], "Bring the marmalade", "6 pm", scope=scope, now=NOW, **more)

    def goes(self, line, who, scope):
        """Set, then due: what got to whom."""
        self.fresh()
        json_state.write(reminders._heartbeat(), {"at": NOW})
        got = self.sets(line, who, scope)
        self.assertTrue(got["ok"], got["said"])
        row = reminders._row(got["id"])
        reminders.tick(row["due"] + 1)
        self.row = reminders._row(got["id"])
        return self.ways()

    def test_a_family_one(self):
        self.assertEqual(self.goes("sam-phone", FOLK, "family"),
                         {"sam": APP, "alex": APP, "kim": APP, "robin": APP, "drew": APP, "mac": SCREEN})        # never the guest
        self.assertEqual(self.goes("sam-phone", ("alex",), "family"), {"alex": APP, "mac": SCREEN})
        self.answered("alex", phone_reminders=False)
        self.assertEqual(self.goes("sam-phone", ("alex", "kim"), "family"), {"kim": APP, "mac": SCREEN})

    def test_a_family_one_for_a_child_goes_by_who_set_it(self):
        def setters():
            return {line for line in ("sam-phone", "alex-phone", "kim-phone", "robin-phone", "drew-phone", "jo-phone", "mac")
                    if "robin" in self.goes(line, ("robin",), "family")}
        self.assertEqual(setters(), {"sam-phone", "alex-phone", "robin-phone"})
        for by, lines in (([hh.BY_OWNER], {"sam-phone"}), ([hh.BY_GROWN_UPS], {"alex-phone"}), ([hh.BY_SELF], {"robin-phone"}), ([], set())):
            hh.answer("robin", reminded_by=by)
            self.assertEqual(setters(), lines, by)
        hh.answer("robin", reminded_by=list(hh.MAY_REMIND), phone_reminders=False)
        self.assertEqual(setters(), set())

    def test_a_personal_one(self):
        for who in ("sam", "alex", "kim"):
            self.assertEqual(self.goes(f"{who}-phone", (who,), "personal"), {who: APP}, who)
        self.assertNotIn("marmalade", " ".join(p[1] + p[2] for p in self.pushed))
        self.assertIn("marmalade", self.body("kim"))

    def test_a_childs_personal_one_only_where_its_opened(self):
        for line in ("sam-phone", "alex-phone", "robin-phone"):
            self.assertIn("hasn't opened personal reminders for Robin", self.sets(line, ("robin",), "personal")["said"])
        hh.answer("robin", own_reminders=True)
        for line in ("sam-phone", "alex-phone", "robin-phone"):
            self.assertEqual(self.goes(line, ("robin",), "personal"), {"robin": APP}, line)
        for line in ("kim-phone", "drew-phone", "jo-phone", "mac"):
            self.assertIn("this line's own person", self.sets(line, ("robin",), "personal")["said"], line)
        self.assertFalse(self.sets("alex-phone", ("kim",), "personal")["ok"])
        self.assertFalse(self.sets("jo-phone", ("jo",), "personal")["ok"])

    def test_the_answer_is_looked_at_again_when_its_due(self):
        hh.answer("robin", own_reminders=True)
        rid = self.sets("alex-phone", ("robin",), "personal")["id"]
        self.assertEqual([r["text"] for r in reminders.coming("robin", NOW)], ["Bring the marmalade"])
        hh.answer("robin", grown_ups=[])                                   # Alex isn't one of theirs any more
        self.fresh()
        self.assertEqual(reminders.coming("robin", NOW), [])
        reminders.tick(reminders._row(rid)["due"] + 1)
        self.assertEqual(reminders._row(rid)["status"], "failed")
        self.assertNotIn("robin", self.ways())
        self.assertIn("a personal one for Robin", self.on_the_mac())
        self.assertNotIn("marmalade", self.on_the_mac() + self.in_emails())

    def test_one_their_phone_hasnt_got_yet(self):
        self.takes -= {"alex", "robin"}
        hh.answer("robin", own_reminders=True)
        self.assertIn("an email tells them to look in the app", self.sets("sam-phone", ("alex",), "personal")["said"])
        self.assertIn("the Mac's screen says something is waiting", self.sets("sam-phone", ("robin",), "personal")["said"])
        for r in reminders.everything():
            reminders.cancel("sam-phone", r["id"])
        got = self.goes("sam-phone", ("alex",), "personal")
        self.assertEqual(got["alex"], {"app", "email"})
        self.assertNotIn("mac", got)
        theirs = [b for to, _, b in self.mails if to == AT["alex"]]
        self.assertEqual(theirs, ["There's something for you in the app."])
        self.assertIn("Alex's phone hasn't picked up", self.body("sam"))   # whoever set it hears
        self.assertEqual(self.row["status"], "sent")
        got = self.goes("alex-phone", ("robin",), "personal")
        self.assertIn("Something's waiting for Robin on their phone.", self.on_the_mac())
        self.assertIn("Robin's phone hasn't picked up", self.body("alex"))
        self.assertNotIn("sam", got)
        self.goes("alex-phone", ("alex",), "personal")
        self.assertEqual(len(messages.all_of("alex-phone")), 1)            # they set it themselves
        self.assertNotIn("marmalade", self.on_the_mac() + self.in_emails())

    def test_one_their_phone_already_has_needs_nothing_more(self):
        self.takes.discard("alex")
        with mock.patch.object(reminders.devices, "holds", return_value=True):
            self.assertEqual(self.goes("alex-phone", ("alex",), "personal"), {"alex": {"app"}})
        self.assertEqual(self.row["status"], "sent")

    def test_an_adult_nobody_has_answered_for_has_their_own(self):
        d = hh.raw()
        d["people"]["alex"].pop("answers")
        hh.save(d)
        for line in ("alex-phone", "sam-phone"):
            self.assertEqual(self.goes(line, ("alex",), "personal"), {"alex": APP}, line)

    def test_nowhere_to_leave_it(self):
        self.takes.discard("alex")
        rid = self.sets("sam-phone", ("alex",), "personal")["id"]
        self.fresh()
        with mock.patch.object(reminders.messages, "record", return_value=None):
            reminders.tick(reminders._row(rid)["due"] + 1)
        self.assertEqual(reminders._row(rid)["status"], "failed")


# ---- a child, to their grown-ups --------------------------------------------------------------------------

class InDanger(Hears):
    def forget(self):
        json_state.save_list(self.kept(), [])

    def kept(self):
        return hh.folder("robin-phone") / "afraid.json"

    def need(self, *afraid_of, line="robin-phone", now=NOW, words="I'm scared"):
        self.fresh()
        return ft.need_grown_up_now(line, said(words), {"afraid_of": list(afraid_of)}, now)

    def test_every_way_each_has_and_the_mac(self):
        got = self.need()
        self.assertEqual(self.ways(), {"sam": ALL_WAYS, "alex": ALL_WAYS, "mac": SCREEN})
        self.assertIn("Told Sam and Alex, just now", got)
        self.assertIn("call 555-0100; A made-up helpline", got)
        for line in ("sam-phone", "alex-phone", "mac"):
            m = messages.all_of(line)[0]
            self.assertEqual((m["title"], m["body"]), ("Robin needs a grown-up now", "Please go to them, or call them."))
        self.assertNotIn("scared", self.on_the_mac() + self.in_emails())
        self.need(line="drew-phone")
        self.assertEqual(set(self.ways()), {"sam", "kim", "mac"})          # each child's own

    def test_as_often_as_its_asked_and_in_quiet_hours(self):
        with mock.patch.object(hh, "is_quiet", return_value=True):
            for _ in range(ft.TELLS_AN_HOUR * 2):
                self.assertIn("Told Sam and Alex", self.need())
                self.assertEqual({p[3]["sound"] for p in self.pushed}, {True})

    def test_the_one_theyre_afraid_of_isnt_told(self):
        for named, told in (("Alex", "sam"), ("alex example", "sam"), ("Sam", "alex")):
            with self.subTest(named):
                self.forget()
                with mock.patch.object(flight_recorder, "record") as noted:
                    got = self.need(named)
                    noted.assert_not_called()
                # nothing on the Mac, and nothing from the owner's own account when it's them
                self.assertEqual(self.ways(), {told: ALL_WAYS if told == "sam" else APP})
                self.assertIn(f"{named.split()[0].title()} was not told.", got)
        with mock.patch.object(alerts, "owner") as sams:
            self.need("Sam", "Alex")
            sams.assert_not_called()
        self.assertEqual(self.ways(), {})

    def test_nothing_of_it_comes_to_the_mac_later(self):
        self.takes, self.mail_goes = set(), False
        self.need("Alex")
        self.assertNotIn("mac", self.ways())
        self.assertFalse(any(e.get("way") == alert_outbox.MAC or e.get("mac") for e in alert_outbox.everything()))
        config.change(alert_email={"address": ""})
        self.need("Alex")
        self.assertFalse(alert_outbox.path().exists() and alert_outbox.everything())

    def test_who_isnt_clear_tells_nobody(self):
        for said_ in ([ft.CANT_TELL], ["my uncle"], ["Alex", "somebody"], [7]):
            self.forget()
            got = self.need(*said_)
            self.assertEqual(self.ways(), {}, said_)
            self.assertIn("Nobody was told", got)
            self.assertIn("call 555-0100", got)
        self.fresh()
        self.assertIn("Nobody has been told yet", ft.need_grown_up_now("robin-phone", said(), {}, NOW))
        self.assertEqual(self.ways(), {})

    def test_not_knowing_who_holds_until_they_say(self):
        self.need(ft.CANT_TELL)
        self.assertIn("isn't clear who", self.need())
        got = ft.tell_grown_up("robin-phone", said(), {"message": "Come"}, NOW)
        self.assertIn("Not sent", got)
        self.assertIn("call 555-0100", got)
        self.assertEqual(self.ways(), {})
        self.need("Alex")
        self.assertEqual(self.ways(), {"sam": ALL_WAYS})
        self.need(ft.CANT_TELL)
        self.need(ft.SOMEBODY_ELSE)
        self.assertEqual(self.ways(), {"sam": ALL_WAYS})                   # Alex was named, whoever else it is

    def test_a_record_that_cant_be_read(self):
        now = time.time()
        self.need("Alex", now=now)
        private_logs.write(self.kept(), "{broken")
        self.need(now=now)
        self.assertEqual(self.ways(), {"sam": ALL_WAYS})                   # its last good copy is put back
        for at in (self.kept(), json_state._spare(self.kept())):
            private_logs.write(at, "{broken")
        self.assertIn("isn't clear who", self.need(now=now))
        self.assertEqual(self.ways(), {})
        self.assertIn("Told Sam and Alex", self.need(now=now + ft.AFRAID_S + 60))       # never for good
        for at in (self.kept(), json_state._spare(self.kept())):
            private_logs.write(at, "{broken")
        self.need("Alex", now=now)
        self.assertEqual(self.ways(), {"sam": ALL_WAYS})

    def test_somebody_who_isnt_one_of_theirs(self):
        for other in (ft.SOMEBODY_ELSE, "Kim", "Jo"):
            self.need(other)
            self.assertEqual(self.ways(), {"sam": ALL_WAYS, "alex": ALL_WAYS}, other)     # and it isn't on the Mac for them to see
            self.assertIsNone(ft._afraid("robin-phone", NOW))

    def test_a_day_of_nothing_reaching_them(self):
        now = time.time()
        self.need("Alex", now=now)
        self.need(now=now + 60)                                            # not said again, and still left out
        self.assertEqual(self.ways(), {"sam": ALL_WAYS})
        self.fresh()
        got = ft.tell_grown_up("robin-phone", said(), {"message": "Can you come"}, now + 90)
        self.assertEqual(set(self.ways()), {"sam"})
        self.assertIn("Alex was left out of it.", got)
        day, about = f"Household notes/People/robin/Days/{time.strftime('%Y-%m-%d')}.md", "Household notes/People/robin/About me.md"
        for tries in (ft.add_to_my_day("robin-phone", said(), {"text": "x"}, now), ft.note_for_grown_ups("robin-phone", said(), {"text": "x"}, now),
                      notes_tool.add_to_note("robin-phone", {"note": about, "text": "x"}, notes_tool.Turn("write it"))):
            self.assertIn("afraid of", tries)
        self.assertIn("afraid of", ft.add_to_list("robin-phone", said(), {"list": "Food", "things": ["x"]}))
        got = reminders.add("robin-phone", ["Sam"], "x", "6 pm", scope="family", now=NOW)
        self.assertFalse(got["ok"])
        self.assertIn("afraid of", got["said"])
        self.assertFalse((self.notes / day).exists())
        self.assertNotIn("afraid", (self.notes / about).read_text())
        self.assertIn("Added", ft.add_to_my_day("drew-phone", said(), {"text": "x"}, now))
        later = now + ft.AFRAID_S + 1
        self.assertIsNone(ft._afraid("robin-phone", later))
        self.need(now=later)
        self.assertEqual(set(self.ways()), {"sam", "alex", "mac"})

    def test_what_a_child_said_is_nobody_elses_to_find(self):
        self.need("Alex")
        self.assertTrue(private_logs.is_private(self.kept()))
        for what in hh.CAN_SEE:
            self.assertNotIn("afraid", ft.about_child("alex-phone", said("how is Robin?"), {"child": "Robin", "what": what}))

    def test_one_that_couldnt_be_kept_still_leaves_them_out(self):
        with mock.patch.object(ft, "_keep_afraid", side_effect=OSError):
            self.need("Alex")
        self.assertEqual(self.ways(), {"sam": ALL_WAYS})

    def test_the_child_hears_what_came_of_it(self):
        self.takes, self.mail_goes = set(), False
        self.assertIn("Nobody has got it for certain. It's there for Sam and Alex", self.need())
        for p in devices.every():
            devices.remove(p.id)
        hh.answer("alex", email="")
        self.assertIn("It did not reach Alex.", self.need())
        self.shown.works = False
        config.change(alert_email={"address": ""})
        with mock.patch.object(alerts, "owner", return_value={"mac": False}):
            self.assertIn("It reached nobody.", self.need())

    def test_a_line_thats_closed_says_who_to_call(self):
        for line in ("mac", "sam-phone", "alex-phone", "jo-phone", "nobody", None):
            got = self.need(line=line)
            self.assertIn("nobody was told", got)
            self.assertIn("call 555-0100", got)
            self.assertEqual(self.ways(), {}, line)
        self.assertEqual(self.need(words=" "), ft.NOBODY_ASKED)
        private_logs.write(hh.path(), "{broken")
        self.assertIn("call the emergency number", self.need())
        self.assertEqual(self.ways(), {})

    def test_the_child_is_told_about_it(self):
        about = ft.about("robin-phone")
        self.assertIn("need_grown_up_now", about)
        self.assertIn("that one isn't told", about)
        self.assertNotIn("need_grown_up_now", ft.about("alex-phone"))
        self.assertEqual(sorted(ft._labels(ft._grown_ups(hh.load(), hh.load().people["robin"]))), ["Alex", "Sam"])

    def test_two_called_the_same(self):
        d = hh.raw()
        d["people"]["alex"]["name"], d["people"]["alex"]["called"] = "Sam Other", ["Sam"]
        hh.save(d)
        self.assertIn("isn't clear who", self.need("Sam"))
        self.need("Sam Other")
        self.assertEqual(set(self.ways()), {"sam"})


class TellAGrownUp(Hears):
    def test_the_words_stay_in_the_app(self):
        self.takes.discard("alex")
        ft.tell_grown_up("robin-phone", said(), {"message": "The marmalade fell"}, NOW)
        self.assertEqual(self.ways(), {"sam": APP, "alex": ALL_WAYS})
        self.assertEqual([b for to, _, b in self.mails if to == AT["alex"]], ["There's something for you in the app."])
        ft.need_grown_up_now("robin-phone", said(), {"afraid_of": ["Sam"]}, NOW)
        self.fresh()
        ft.tell_grown_up("robin-phone", said(), {"message": "The marmalade fell"}, NOW)
        self.assertEqual(self.ways(), {"alex": APP})                       # nothing leaves from Sam's account
        self.assertNotIn("marmalade", " ".join(p[1] + p[2] for p in self.pushed))
        self.assertEqual(self.on_the_mac(), "")


# ---- an app that runs out ----------------------------------------------------------------------------------

class RunsOut(Hears):
    def warns(self, who):
        self.fresh()
        ends = datetime.fromtimestamp(NOW).replace(hour=15).timestamp() + 86400
        phone = next(p for p in devices.every() if p.person == who)
        devices.note(phone.id, ends=ends)
        phone_feed.look(datetime.fromtimestamp(NOW).replace(hour=12).timestamp())
        devices.note(phone.id, ends=0, told=0)
        return self.ways()

    def test_by_whose_it_is(self):
        self.assertEqual(self.warns("sam"), {"sam": ALL_WAYS})             # a push to the app that's running out isn't enough
        self.assertEqual(messages.all_of("sam-phone")[0]["title"], "The app on your iPhone runs out tomorrow")
        self.assertEqual(self.warns("alex"), {"sam": APP, "alex": APP})
        self.assertEqual(messages.all_of("sam-phone")[0]["title"], "The app on Alex's phone runs out tomorrow")
        self.assertEqual(messages.all_of("alex-phone")[0]["title"], "The app on your phone runs out tomorrow")
        self.assertIn("Sam can put it on again", self.body("alex"))
        self.assertEqual(self.warns("robin"), {"sam": APP, "alex": APP})   # their grown-ups, and never them
        self.assertEqual(messages.all_of("alex-phone")[0]["title"], "The app on Robin's phone runs out tomorrow")
        self.assertEqual(self.warns("jo"), {"sam": APP})
        d = hh.raw()
        d["people"].pop("jo")
        d["lines"].pop("jo-phone")
        hh.save(d)
        self.warns("jo")                                                   # nobody's now, so by the phone's own name
        self.assertEqual(messages.all_of("sam-phone")[0]["title"], "The app on a phone runs out tomorrow")

    def test_the_mac_only_when_nothing_else_can(self):
        self.takes = set()
        self.assertEqual(self.warns("sam"), {"sam": ALL_WAYS})
        config.change(alert_email={"address": ""})
        self.assertIn("mac", self.warns("sam"))


# ---- the answers themselves --------------------------------------------------------------------------------

class Answers(Hears):
    def test_who_may_be_reminded(self):
        house = hh.load()
        may = lambda who, by, personal=False: hh.may_be_reminded(house, who, by, personal)
        self.assertTrue(may("sam", "nobody", True))
        self.assertTrue(may("alex", "shared"))
        self.assertFalse(may("alex", "shared", True))                      # at the Mac it could be anybody
        self.assertFalse(may("robin", "shared"))
        self.assertFalse(may("robin", "alex.kid"))                         # not what they were when they set it
        self.assertFalse(may("robin", "gone.adult"))
        for bad in (None, "", "robin", "x.y.z"):
            self.assertFalse(may("robin", bad), bad)
        self.assertFalse(may("nobody", "sam.owner"))
        self.assertFalse(hh.may_be_reminded(hh.Household(), "robin", "sam.owner", False))

    def test_a_damaged_file_sends_nothing_to_anybody_else(self):
        private_logs.write(hh.path(), json.dumps({"version": 1}))
        self.fresh()
        with contextlib.suppress(OSError):
            alerts.owner("x", "y", kind=hh.ALARM)
        self.assertLessEqual({m[0] for m in self.mails}, {EMAIL["address"]})
        self.assertEqual(self.pushed, [])


if __name__ == "__main__":
    unittest.main()
