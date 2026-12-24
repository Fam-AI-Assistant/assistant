# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setup's questions about what another adult may have (a child, a guest and
everything after are in test_household_setup.py), and what may be looked up at the Mac: the owner's to answer, nothing anybody's until they have, every
risk said, and nothing kept of what was stopped halfway."""
import contextlib
import copy
import io
import unittest
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests.test_phone_door import APhone
from tests.test_walls import HOUSE, OWNER, Case

from assistant import (
    devices, household as hh, line_walls_check, mac_use, pictures, setup, setup_engine as engine, setup_home, setup_house, setup_people as sp,
    system_check, vault_scope, wake_word, web_search)

ALEX = "alex-phone"


class People(Case):
    def setUp(self):
        super().setUp()
        self.told, self.said = [], []
        p = mock.patch.object(sp.alerts, "owner", lambda title, text, **k: self.told.append((title, text, k)))
        p.start()
        self.addCleanup(p.stop)

    def open(self, who="alex"):
        step = engine.Step("people", lambda s, part: sp.theirs(s, who))
        s = engine.Session((step,), self.said.append, only="people")
        self.addCleanup(s.close)
        s.answers["notes"] = str(self.notes)
        s.start()
        return s

    def go(self, answers, who="alex", stop=None):
        """Through all of it: answers by the end of a question's key, and Return for the rest. The questions, by key."""
        s, seen = self.open(who), {}
        while (q := s.question) is not None and q.key != stop:
            seen[q.key] = q
            s.answer(answers.get(q.key.removeprefix("people."), ""))
        s.close()
        return seen

    def alex(self):
        return hh.load().people["alex"].answers


class TheFirstTime(People):
    def test_all_of_it_is_shown_and_return_isnt_an_answer(self):
        s = self.open()
        q = s.question
        self.assertEqual((q.key, q.keep), ("people.what", None))
        page = " ".join(map(str, q.about))
        for words in ("We don't set any rule for you", "Alex Example", "Looking things up: yes", "The filter: no", "Your mail: closed",
                      "Searches a day: as many as they like", "Asking first: yes", "Who may remind them: both of you", "The risks we know of",
                      "you can open any file on this Mac", "A phone of their own: yes", "A line in their day by itself: yes",
                      "Security alerts: no", "make your Account available to anyone else"):
            self.assertIn(words, page)
        with self.assertRaises(engine.DoesntFit):
            s.answer("")
        self.assertFalse(sp.answered("alex"))

    def test_the_suggestions(self):
        self.go({"what": "use the suggestions"})
        a, line = self.alex(), hh.line(ALEX)
        on, given = hh.suggested(hh.ADULT)
        self.assertEqual(a.given_as, "adult")
        self.assertEqual({f for f in line.on if f != "house"}, {*on})
        for k in ("filtered", "searches_a_day", "log_days", "shared", "owners_notes", "ask_first", "own_reminders", "phone_reminders",
                  "daily_note", "own_phone"):
            self.assertEqual(getattr(a, k), given[k], k)
        self.assertEqual(a.reminded_by, set(hh.MAY_REMIND))
        for item in ("mail", "calendar", "other_services", "paid", "deep_model", "files", "settings"):
            self.assertFalse(hh.may(ALEX, item), item)
        self.assertTrue(hh.load().people["alex"].notes)                    # and a folder of their own in the notes
        self.assertIsNotNone(vault_scope.folder())
        self.assertEqual(self.told, [])                                    # with no phone in, there's nobody it opened anything to
        self.assertEqual((a.hears, a.email), (frozenset(), ""))

    def test_one_at_a_time(self):
        seen = self.go({"what": "go through them", "own_phone": "yes", "daily_note": "no", "about_child": "no", "hears.security": "no",
                        "hears.house": "no", "hears.trouble": "no", "web_search": "yes", "filtered": "yes", "searches_a_day": "12", "log_days": "30",
                        "mild_pictures": "yes", "shared_lists": "no", "my_day": "no", "notes": "yes", "shared": "reading",
                        "owners_notes": "closed", "jobs": "yes", "run_now": "no", "documents": "no", "browser": "no", "hands_free": "no",
                        "usage": "no", "deep_model": "no", "mail": "reading", "calendar": "changing", "other_services": "no",
                        "briefing": "no", "paid": "no", "ask_first": "yes", "outside_is_data": "yes", "fresh_words": "no",
                        "own_reminders": "yes", "phone_reminders": "yes", "reminded_by": "only them"})
        a = self.alex()
        self.assertEqual((a.filtered, a.searches_a_day, a.log_days, a.mild_pictures, a.shared, a.run_now, a.fresh_words),
                         (True, 12, 30, True, hh.READ, False, False))
        self.assertEqual((hh.level(ALEX, "mail"), hh.level(ALEX, "calendar"), a.reminded_by), (hh.READ, hh.CHANGE, {hh.BY_SELF}))
        self.assertEqual({f for f in hh.line(ALEX).on if f != "house"}, {"web_search", "notes", "jobs", "mail", "calendar"})
        for key, q in seen.items():                                        # what it does, what it risks and what we'd say, each time
            if key != "people.what":
                self.assertIsNone(q.keep, key)
                self.assertIn("We recommend", str(q.card), key)

    def test_what_doesnt_apply_isnt_asked(self):
        seen = self.go({"what": "go through them", **{r.key: "no" for r in sp.ROWS}, "phone_reminders": "no", "own_reminders": "no",
                        "shared_lists": "no"})
        for key in ("searches_a_day", "log_days", "mild_pictures", "filtered", "shared", "owners_notes", "run_now", "reminded_by"):
            self.assertNotIn("people." + key, seen)
        self.assertEqual(hh.may(ALEX, "web_search"), False)

    def test_stopped_halfway_or_not_now_keeps_nothing(self):
        before = hh.path().read_text()
        self.go({"what": "go through them", "own_phone": "yes", "web_search": "yes", "filtered": "no", "searches_a_day": "5"}, stop="people.log_days")
        self.assertEqual(hh.path().read_text(), before)
        self.go({"what": "not now"})
        self.assertEqual(hh.path().read_text(), before)
        self.assertTrue(any("no phone" in x for x in self.said))

    def test_only_what_fits(self):
        s = self.open()
        for step in ("go through them", "yes", "yes", "no"):
            s.answer(step)
        for wrong in ("lots", "-1", "99999999", "4.5"):
            with self.assertRaises(engine.DoesntFit):
                s.answer(wrong)
        s.answer("As many as they like.")
        for wrong in ("forever", "99999"):
            with self.assertRaises(engine.DoesntFit):
                s.answer(wrong)

    def test_never_the_owner_or_nobody(self):
        for who in ("sam", "nobody"):
            self.assertEqual(self.go({}, who), {}, who)
        self.assertTrue(all("nobody else here by that name" in x for x in self.said))

    def test_they_became_somebody_else_meanwhile(self):
        s = self.open()
        data = copy.deepcopy(hh.raw())
        data["people"]["alex"]["tier"] = "kid"
        hh.save(data)
        with contextlib.suppress(hh.Problem, engine.Problem):
            s.answer("use the suggestions")
        self.assertFalse(sp.answered("alex"))                              # an adult's answers are never a child's

    def test_every_answer_they_can_have_is_asked_or_listed_as_not_yet(self):
        """A new item, or a new answer, gets its question."""
        asked = {r.key.partition(".")[0] for r in (*sp.ROWS, *sp._grown_up_rows(hh.load()))}
        self.assertEqual(set(hh.ITEMS) - asked, {"files", "settings", "house", "tell_grown_up", *hh.ALWAYS_ON, "upkeep", "location"})
        self.assertEqual(set(hh.Answers.__dataclass_fields__) - asked, {"given_as", "email"})      # an email is asked for by itself
        self.assertEqual({r.key.partition(".")[2] for r in sp.ROWS if r.key.startswith("hears.")}, set(hh.CAN_HEAR))
        self.assertEqual({r.key.partition(".")[2] for r in sp.ROWS if r.key.startswith("grown_ups_see.")}, set(hh.CAN_SEE))

    def test_hands_free_only_once_the_app_can_listen(self):
        for items in ((), ("hands_free",)):
            with mock.patch.object(wake_word, "items", lambda: items):
                self.assertEqual("hands_free" in {r.key for r in sp._rows("alex")}, bool(items))


class Again(People):
    def setUp(self):
        super().setUp()
        self.go({"what": "use the suggestions"})

    def test_return_keeps_them(self):
        before = hh.path().read_text()
        seen = self.go({})
        self.assertEqual((list(seen), hh.path().read_text()), (["people.what"], before))
        self.assertIn("How it is now", str(seen["people.what"].about[0]))
        page = " ".join(map(str, seen["people.what"].about))
        self.assertIn(sp.listed("alex", sp._suggested("alex")), page)      # what "use the suggestions" would give them, shown first
        self.assertIn("The risks we know of.", page)
        seen = self.go({"what": "go through them"})
        self.assertEqual({q.keep is None for q in seen.values()}, {False})
        self.assertEqual({**self.alex().__dict__}, {**hh.load().people["alex"].answers.__dict__})
        self.assertEqual(hh.may(ALEX, "mail"), False)

    def test_opened_further_with_a_phone_in_is_told(self):
        self.go({"what": "go through them", "mail": "reading"})
        self.assertEqual(self.told, [])                                    # no phone yet
        APhone("Alex's phone", "alex@example.com").paired(ALEX)
        self.go({"what": "go through them", "mail": "closed", "filtered": "yes", "ask_first": "yes"})
        self.assertEqual(self.told, [])                                    # closing something isn't news
        self.go({"what": "go through them", "mail": "sending", "ask_first": "no", "filtered": "no"})
        (title, text, how), = self.told
        self.assertTrue(how["security"])
        for name in ("Alex Example", "Your mail", "Asking first", "The filter"):
            self.assertIn(name, text)
        for private in ("Alex", "mail"):
            self.assertNotIn(private, how["on_screen"])                    # what anybody at the Mac can read
        self.assertNotIn("Alex", title)

    def test_what_they_have_already_isnt_lost_by_taking_the_suggestions(self):
        """What the suggestions say nothing about stays. The rest is as the page said it would be."""
        hh.answer("alex", on=[*hh.line(ALEX).on, "upkeep"], hears=["house"], email="alex@example.com")
        self.go({"what": "use the suggestions"})
        self.assertIn("upkeep", hh.line(ALEX).on)
        self.assertEqual((self.alex().hears, self.alex().email), (frozenset(), "alex@example.com"))


class TheHouse(People):
    def test_asked_right_after_when_its_connected(self):
        lines, whole = [], []

        def some(s, only):
            lines.append(only)
            return True
            yield

        def ask(s):
            whole.append(1)
            return True
            yield
        with mock.patch.object(setup_home, "_connected", lambda: True), mock.patch.object(setup_home, "_lines", some), \
                mock.patch.object(setup_house, "ask", ask):
            self.go({"what": "use the suggestions"})
            self.assertEqual((lines, whole), ([[ALEX]], [1]))
            hh.save(copy.deepcopy(HOUSE))
            self.go({"what": "not now"})
        self.assertEqual((lines, whole), ([[ALEX]], [1]))


class AtTheKeyboard(People):
    def run_it(self, typed, **how):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch("builtins.input", side_effect=[*typed, EOFError()]):
            try:
                got = sp.at_the_keyboard("alex", **how)
            except EOFError:
                got = "stopped"
        return got, " ".join(out.getvalue().split())

    def test_whether_they_stand_and_how_sharing_is_done(self):
        got, said = self.run_it(["suggestions"], for_a_phone=True)
        self.assertIs(got, True)
        for words in ("Never yours", "Share", "autogroup:shared", '"ip": ["443"]', "docs/phone.md"):
            self.assertIn(words, said)
        self.assertLess(said.index("autogroup:shared"), said.index("choose Share"))      # the rule's there before anybody has the link
        self.assertNotIn("autogroup", self.run_it([""])[1])
        self.assertIs(self.run_it([""])[0], True)

    def test_not_now_or_stopped_is_no(self):
        self.assertIs(self.run_it(["not now"], for_a_phone=True)[0], False)
        self.assertNotEqual(self.run_it([])[0], True)
        self.assertFalse(sp.answered("alex"))
        self.assertIs(sp.at_the_keyboard("nobody"), False)

    def test_setup_open_somewhere_else(self):
        with mock.patch.object(setup, "_go", side_effect=engine.Problem("Setup is open in another window.")):
            got, said = self.run_it(["suggestions"])
        self.assertEqual((got, "another window" in said), (False, True))


class TheMac(People):
    def asked(self, *answers):
        ask, given = sp.the_mac(), list(answers)
        try:
            q = next(ask)
            while True:
                q = ask.send(q.read(given.pop(0)))
        except StopIteration as done:
            return done.value

    def test_return_the_first_time_leaves_it_as_it_was(self):
        before = hh.path().read_text()
        sp.save_the_mac(self.asked(""))
        self.assertEqual(hh.path().read_text(), before)
        self.assertEqual(sp.mac_words(), "")
        self.assertIn("not answered yet, so it's filtered", " ".join(system_check.setup()[1]))

    def test_the_suggestions(self):
        sp.save_the_mac(self.asked("use the suggestions"))
        card = hh.line("mac").card
        self.assertEqual((card.given_as, card.filtered, card.searches_a_day, card.log_days), ("mac", True, 40, 90))
        self.assertTrue(hh.may("mac", "shared_lists") and hh.may("mac", "web_search"))
        self.assertIn("40 a day", sp.mac_words())
        self.assertIn("Looking things up here", " ".join(mac_use.describe()))
        self.assertIn("answered by the owner", " ".join(x for x in system_check.setup()[1] if "looked up" in x))
        self.assertEqual(self.told, [])                                    # each of them is as it was, or closer

    def test_opened_further_is_told(self):
        sp.save_the_mac(self.asked("go through them", "yes", "no", "as many as they like", "0", "no", "no"))
        self.assertFalse(web_search.strict("mac"))
        self.assertFalse(hh.may("mac", "shared_lists"))
        (title, text, how), = self.told
        self.assertTrue(how["security"])
        for name in ("The filter", "The search log"):
            self.assertIn(name, text)
        self.told.clear()
        sp.save_the_mac(self.asked("go through them", "", "yes", "", "", "yes", ""))
        self.assertTrue(web_search.strict("mac") and pictures.mild("mac"))
        self.assertEqual(self.told, [])

    def test_what_the_mac_opens_of_the_owners_isnt_touched(self):
        hh.save(copy.deepcopy(HOUSE), mac_use={"only_owner": True, "people": sorted(HOUSE["people"]), "owner": "sam", "mail": "read"})
        was = hh.mac_state()
        sp.save_the_mac(self.asked("use the suggestions"))
        self.assertEqual(hh.mac_state(), was)
        self.assertTrue(line_walls_check.check() is not None)


if __name__ == "__main__":
    unittest.main()
