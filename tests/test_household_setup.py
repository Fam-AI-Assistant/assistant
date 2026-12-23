# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setup for each person in the house of six: a child's and a guest's answers and
phones, somebody taken off or made something else, an adult's own email, the
numbers a child is given, and the line kept in somebody's day once they've
stopped talking."""
import os
import plistlib
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests.test_brain import Claude, done, words
from tests.test_jobs import DeskCase, add as add_job
from tests.test_lines import HN, House
from tests.test_phone_door import APhone
from tests.test_phone_turns import PhoneCase

from claude_agent_sdk import AssistantMessage, TextBlock

from assistant import (
    alerts, brain, closing_check, daily_checkpoint as day, deferred, devices, family_tools, household as hh, json_state, line_walls_check, lockdown,
    phone_pair, private_logs, reminders, setup_engine as engine, setup_people as sp, setup_steps, system_check, transcript, usage_gate)

NOON = time.mktime((2026, 6, 10, 12, 0, 0, 0, 0, -1))
MAIL = {"tool_name": "mcp__claude_ai_Gmail__get_message", "tool_response": "made up"}
LIKELY = sp._likely
SWITCHES = [r.key for r in sp.ROWS if r.kind in (sp.SWITCH, sp.YES_NO)]


def whole(text):
    """An answer the way the SDK gives it once it's all there."""
    return AssistantMessage([TextBlock(text)], "made-up-model")


def in_an_hour():
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(time.time() + 3600))


class Asked(House):
    """Setup's questions, with what's typed at each by the end of its key, and Return for the rest."""

    def setUp(self):
        super().setUp()
        self.told, self.said, self.theirs = [], [], []
        self.bin = Path(tempfile.mkdtemp(prefix="trash-"))
        for where, name, value in ((sp.alerts, "owner", lambda title, text, **k: self.told.append((title, text, k))),
                                   (sp.alerts, "adult", lambda who, title, text, **k: self.theirs.append((who, title))),
                                   (sp, "_likely", lambda: "911"), (sp, "_trash", lambda: self.bin)):
            p = mock.patch.object(where, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.bin / "claude")})
        p.start()
        self.addCleanup(p.stop)
        json_state.write(reminders._heartbeat(), {"at": time.time()})

    def go(self, answers=(), part="answers", run=None):
        """The step, or one thing in it. The questions that came, by key. A list is one answer each time
        it's asked, and something to call is called for it."""
        answers, seen = {k: list(v) if isinstance(v, list) else v for k, v in dict(answers).items()}, {}
        step = engine.Step(sp.STEP, lambda s, _: (run or (lambda s: sp.each_person(s, part)))(s))
        with engine.Session((step,), self.said.append, only=sp.STEP) as s:
            s.answers["notes"] = str(self.notes)
            s.start()
            while (q := s.question) is not None:
                key = q.key.removeprefix("people.")
                seen[key] = q
                got = answers.get(key, "")
                got = (got.pop(0) if got else "") if isinstance(got, list) else got
                s.answer(got() if callable(got) else got)
            self.finished = sp.STEP in s.finished
        return seen

    def somebody(self, who, phone=False, **answers):
        return self.go(answers, run=lambda s: sp.theirs(s, who, phone=phone))

    def given(self, who):
        return hh.load().people[who].answers

    def nobody_answered(self):
        raw = hh.raw()
        for d in raw["people"].values():
            d.pop("answers", None)
        hh.save(raw)

    def page(self, q):
        return " ".join([*map(str, q.about), *(text for _, text in q.card), *(str(p.says) for p in q.picks)])


# ---- a child ---------------------------------------------------------------------------------------------------------

class AChild(Asked):
    def setUp(self):
        super().setUp()
        self.nobody_answered()

    def test_taking_the_suggestions_gives_no_phone_by_itself(self):
        seen = self.somebody("robin", what="use the suggestions", own_phone="no")
        self.assertEqual(list(seen), ["emergency", "helpline", "what", "own_phone"])      # with no phone, the rest means nothing
        self.assertEqual((self.given("robin").given_as, self.given("robin").own_phone), ("kid", False))
        self.assertIn("Asked by itself, whichever you choose", self.page(seen["what"]))
        self.assertFalse(hh.may("robin-phone", "web_search"))
        self.assertIn("may have a phone", phone_pair.why_not("robin"))
        self.assertEqual(self.told, [])

    def test_a_phone_of_their_own_is_said_yes_to_beside_the_terms(self):
        seen = self.somebody("robin", what="use the suggestions", own_phone="yes", grown_ups=["yes", "no"])
        page = self.page(seen["own_phone"])
        for words_ in (sp.TERMS_AGE, sp.TERMS_YOURS, "October 8, 2025", "until you've read the terms"):
            self.assertIn(words_, page)
        self.assertIsNone(seen["own_phone"].keep)                          # Return is neither a yes nor a no
        self.assertEqual((self.given("robin").own_phone, self.given("robin").grown_ups), (True, ("alex",)))
        self.assertTrue(hh.looks_after(hh.load(), "alex", "robin"))
        self.assertTrue(hh.may("robin-phone", "web_search") and hh.filtered("robin-phone"))
        self.assertTrue(any("It isn't a safety service" in " ".join(x.split()) for x in self.said))
        self.assertTrue(line_walls_check.check()["ok"])

    def test_nobodys_name_is_in_what_the_assistant_could_read(self):
        seen = self.somebody("robin", what="go through them", **{k: "yes" for k in SWITCHES if not k.startswith("hears.")},
                             searches_a_day="5", log_days="5", shared="closed", owners_notes="closed", mail="closed",
                             calendar="closed", reminded_by="all of us", grown_ups=["yes", "no"])
        self.assertIn("grown_ups", seen)
        for key, q in seen.items():
            told = " ".join([q.ask, q.title, *(x for x in q.about if not isinstance(x, engine.Now)), *(t for _, t in q.card)])
            for name in ("Alex", "Kim", "Robin", "robin"):
                self.assertNotIn(name, told, key)
            self.assertFalse(key.endswith("alex") or key.endswith("kim"), key)

    def test_a_grown_up_named_later_may_ask_about_them(self):
        self.somebody("alex", what="go through them", **{**{k: "no" for k in SWITCHES}, "own_phone": "yes"}, mail="closed", calendar="closed")
        self.assertFalse(hh.may("alex-phone", "about_child"))
        name_them = {"what": "use the suggestions", "own_phone": "yes", "grown_ups": ["yes", "no"]}
        self.assertIn("may ask", self.somebody("robin", **name_them))
        self.assertFalse(hh.may("alex-phone", "about_child"))              # the owner's no stands until they say otherwise
        self.somebody("robin", **{**name_them, "grown_ups": ["no", "no"]})
        self.somebody("robin", **name_them, **{"may ask": "yes"})
        self.assertTrue(hh.may("alex-phone", "about_child"))
        self.assertFalse(hh.may("kim-phone", "about_child"))
        self.assertIn("Asking about a child", " ".join(text for _, text, _ in self.told))

    def test_what_grown_ups_see_is_told_with_no_phone_in(self):
        self.somebody("robin", what="use the suggestions", own_phone="yes", grown_ups=["no", "no"])
        one = {"what": "one of them", "which": ["seeing what they looked up", "done"]}
        self.somebody("robin", **one, **{"grown_ups_see.searches": "no"})
        self.told.clear()
        self.somebody("robin", **one, **{"grown_ups_see.searches": "no"})
        self.assertEqual(self.told, [])
        self.somebody("robin", **one, **{"grown_ups_see.searches": "yes"})
        (title, text, how), = self.told
        self.assertTrue(how["security"])
        self.assertIn("Robin Example", text)
        self.assertNotIn("Robin", title + how["on_screen"])

    def test_the_numbers_reach_the_child_and_can_be_changed(self):
        self.somebody("robin", what="use the suggestions", own_phone="no", emergency="999", helpline="Childline, 555-0100")
        self.assertEqual(hh.load().help, {"emergency": "999", "helpline": "Childline, 555-0100"})
        self.assertIn("999", family_tools._help())
        self.go({"emergency": "none", "helpline": "none"}, part="numbers")
        self.assertEqual(hh.load().help, {})
        self.assertEqual(self.go({}, part="numbers")["emergency"].keep, "none")

    def test_the_first_number_is_filled_in_and_theirs_to_check(self):
        seen = self.somebody("robin", what="not now")
        self.assertEqual(seen["emergency"].keep, "911")
        self.assertIn("Check it", self.page(seen["emergency"]))
        self.assertNotIn("emergency", self.somebody("robin", what="not now"))      # asked once

    def test_the_number_the_macs_region_has(self):
        home = Path(tempfile.mkdtemp(prefix="home-"))
        at = home / "Library/Preferences/.GlobalPreferences.plist"
        at.parent.mkdir(parents=True)
        with mock.patch.object(Path, "home", lambda: home):
            self.assertEqual(LIKELY(), "")
            for locale, number in (("en_US", "911"), ("en_GB", "999"), ("de_AT@currency=EUR", "112"), ("en_AU", "000"), ("en_US@rg=gbzzzz", "999"),
                                   ("fr_FR@currency=EUR;rg=uszzzz", "911"), ("xx_ZZ", ""), ("", "")):
                at.write_bytes(plistlib.dumps({"AppleLocale": locale}))
                self.assertEqual(LIKELY(), number, locale)
            for wrong in (b"not one", b"<plist><dict>", plistlib.dumps(["a list"])):
                at.write_bytes(wrong)
                self.assertEqual(LIKELY(), "")


# ---- a guest, and the step --------------------------------------------------------------------------------------------

class AGuest(Asked):
    def test_they_can_just_use_the_mac(self):
        self.nobody_answered()
        seen = self.somebody("jo", what="use the suggestions")
        self.assertIn("We suggest guests just use the Mac.", self.page(seen["what"]))
        self.assertFalse(self.given("jo").own_phone)
        self.assertIn("may have a phone", phone_pair.why_not("jo"))
        self.assertTrue(any("shared Mac" in x for x in self.said))

    def test_a_phone_of_theirs_by_asking_for_one_and_off_again(self):
        self.nobody_answered()
        self.somebody("jo", phone=True, what="use the suggestions")
        self.assertTrue(self.finished)
        self.assertEqual(phone_pair.not_theirs(hh.load().people["jo"]), "")
        self.assertEqual(hh.level("jo-phone", "mail"), hh.OFF)
        APhone("Jo's phone", "jo@example.com").paired("jo-phone")
        self.somebody("jo", what="one of them", which=["a phone of their own", "done"], own_phone="no")
        self.assertEqual(devices.every(), [])
        self.assertIn("may have a phone", phone_pair.not_theirs(hh.load().people["jo"]))

    def test_said_to_have_none_before_isnt_an_answer_to_keep_now(self):
        self.nobody_answered()
        self.somebody("jo", what="use the suggestions")
        seen = self.somebody("jo", phone=True, what="not now")
        self.assertNotIn("keep", [p.word for p in seen["what"].picks])
        self.assertFalse(self.finished)


class TheStep(Asked):
    def test_everybody_not_answered_for_yet_then_it_stands(self):
        self.nobody_answered()
        self.assertEqual(sp.now_words(), "answered for 0 of 5")
        self.go({"what": ["suggestions", "suggestions", "suggestions", "not now", "suggestions"], "own_phone": ["no", "no"]}, part="")
        self.assertFalse(self.finished)
        self.assertEqual(len(sp.unanswered()), 1)
        self.assertIn("not answered yet for 1 of 5", " ".join(system_check.setup()[1]))
        self.assertIn("what 1 of the 5 others here may have", " ".join(closing_check._others()[1]))
        self.go({"what": "suggestions", "own_phone": "no"}, part="")
        self.assertTrue(self.finished)
        self.assertEqual((sp.unanswered(), closing_check._others()), ([], ([], [])))

    def test_run_twice_it_keeps_every_answer(self):
        def all_of_it():
            house = hh.load()
            return {p.id: (p.answers, p.notes) for p in house.people.values()}, {k: x.on for k, x in house.lines.items()}
        before = all_of_it()
        for _ in range(2):
            self.assertEqual(list(self.go({}, part="")), ["who"])
        for who in "12345":
            self.go({"who": [who, ""]})
        self.assertEqual((before, self.told), (all_of_it(), []))

    def test_somebody_is_picked_by_their_name_too(self):
        """It's what anybody would type. It's never in what's put in a file for the screen."""
        them = sp._others()
        for n, p in enumerate(them, 1):
            for typed in (p.name, p.name.split()[0].lower(), str(n)):
                asked = next(sp._which("Who changes?"))
                self.assertEqual(asked.read(typed), p.id)
                self.assertNotIn(p.name.split()[0], str(asked.shown()["picks"][n]["word"]))
        twins = [hh.Person("a", "Pat Example", hh.ADULT), hh.Person("b", "Pat Other", hh.ADULT)]
        self.assertEqual(sp.called(1, twins[0], twins), ("1", "pat example"))        # which Pat? so it isn't taken
        twins[1] = hh.Person("b", "Pat  example", hh.KID)
        self.assertEqual(sp.called(1, twins[0], twins), ("1",))                      # nor a whole name two of them have
        junior = hh.Person("c", "Pat Example Jr.", hh.ADULT)
        self.assertIn("pat example jr", sp.called(1, junior, [junior, *twins]))     # as it's read when typed

    def test_one_of_them_changes_only_that(self):
        APhone("Alex's phone", "alex@example.com").paired("alex-phone")
        before = vars(self.given("alex"))
        self.go({"who": ["1", ""], "what": "one of them", "which": ["your mail", "done"], "mail": "reading"})
        self.assertEqual(hh.level("alex-phone", "mail"), hh.READ)
        self.assertEqual({**vars(self.given("alex")), "mail": 0}, {**before, "mail": 0})
        self.assertIn("Your mail", self.told[0][1])

    def test_who_hears_what(self):
        self.nobody_answered()
        rest = {k: "no" for k in SWITCHES if not k.startswith("hears.")}
        seen = self.somebody("alex", what="go through them", **rest, **{"hears.security": "yes", "hears.house": "no", "hears.trouble": "yes"})
        self.assertEqual(self.given("alex").hears, {hh.SECURITY, hh.TROUBLE})      # with no phone: by email, once theirs is added
        for key, said in (("security", "A phone added"), ("house", "learn who used what"), ("trouble", "The same as you hear")):
            page = self.page(seen[f"hears.{key}"])
            self.assertIn(said, page)
            self.assertIn("Every adult hears about smoke, water and the alarm anyway", page)
        self.assertIn("Security alerts", self.told[0][1])
        self.somebody("alex", what="one of them", which=["security alerts", "done"], **{"hears.security": "no"})
        self.assertIn(("alex", "You don't hear security alerts any more"), self.theirs)
        self.assertIn("Security alerts (now off)", self.told[-1][1])
        self.nobody_answered()
        self.assertEqual({k for k in self.somebody("robin", what="use the suggestions", own_phone="yes", grown_ups=["no", "no"])
                          if k.startswith("hears.")}, set())               # a child is never asked for: none of them reach one

    def test_an_adults_email_counts_once_they_read_a_code_back(self):
        codes = []

        def send(title, text, to="", **_):
            codes.append((to, text.split("read back is ")[1][:4]))
            return True
        once = {"what": "one of them", "which": ["done"], "email": "yes", "email.address": "alex@example.com"}
        with mock.patch.object(alerts, "email_chosen", lambda: True), mock.patch.object(alerts, "_send_email", send):
            self.somebody("alex", **once, **{"email.code": [lambda: f"{(int(codes[-1][1]) + 1) % 10_000:04d}", "not now"]})
            self.assertEqual(self.given("alex").email, "")
            self.somebody("alex", **once, **{"email.code": lambda: codes[-1][1]})
            self.assertEqual((self.given("alex").email, codes[-1][0]), ("alex@example.com", "alex@example.com"))
            self.somebody("alex", what="one of them", which=["done"])      # Return at the rest changes nothing
            self.assertEqual(self.given("alex").email, "alex@example.com")
            self.somebody("alex", what="one of them", which=["done"], email="none")
        self.assertEqual(self.given("alex").email, "")
        self.assertIn(("alex", "No more alerts come here"), self.theirs)
        self.assertNotIn("alex@example.com", " ".join(f"{t} {x}" for t, x, _ in self.told))

    def test_a_damaged_list_of_phones_is_said_before_anything_is_asked(self):
        before = hh.path().read_text()
        with mock.patch.object(devices, "every", side_effect=devices.Damaged("the list of phones can't be read")):
            self.assertEqual(self.somebody("jo"), {})
        self.assertIn("start-over", self.said[0])
        self.assertEqual(hh.path().read_text(), before)

    def test_answered_for_before_there_was_a_question_about_a_phone(self):
        raw = hh.raw()
        del raw["people"]["alex"]["answers"]["own_phone"]
        hh.save(raw)
        was = hh.line("alex-phone").on
        self.somebody("alex", what="one of them", which=["when something's broken", "done"], **{"hears.trouble": "yes"})
        self.assertEqual((hh.line("alex-phone").on, self.given("alex").hears, self.given("alex").own_phone), (was, {hh.TROUBLE}, True))

    def test_nobody_else_here(self):
        raw = hh.raw()
        hh.save({**raw, "kind": "one", "people": {"sam": raw["people"]["sam"]}, "lines": {"mac": raw["lines"]["mac"]}})
        self.assertEqual(self.go({}, part=""), {})
        self.assertTrue(self.finished)
        self.assertEqual(sp.now_words(), "just you")
        self.assertFalse(any(p.there() for p in sp.PARTS) if hasattr(sp.PARTS[0], "there") else False)


# ---- taken off, or something else ---------------------------------------------------------------------------------------

class TakenOff(Asked):
    def setUp(self):
        super().setUp()
        self.at_the_mac(mail="read")
        APhone("Alex's phone", "alex@example.com").paired("alex-phone")

    def leave(self, **answers):
        return self.go({"who": "1", "off sure": "yes", **{k.replace("_", " "): v for k, v in answers.items()}}, part="off")

    def test_everything_of_theirs_ends_and_the_rest_stays(self):
        add_job("Find gutter cleaners", line="alex-phone")
        add_job("Find a plumber", line="kim-phone")
        private = reminders.add("alex-phone", ["alex"], "call the bank", in_an_hour(), scope="personal")
        family = reminders.add("alex-phone", ["everyone"], "bins out", in_an_hour(), scope="family")
        self.assertTrue(private["ok"] and family["ok"], (private, family))
        kept = hh.folder("alex-phone")
        self.leave()
        house = hh.load()
        self.assertNotIn("alex", house.people)
        self.assertNotIn("alex-phone", house.lines)
        self.assertEqual(devices.every(), [])
        self.assertEqual(house.people["robin"].answers.grown_ups, ())      # nobody's grown-up any more
        self.assertEqual([j["state"] for j in deferred.jobs("alex-phone", "alex.adult")], [deferred.CANCELLED])
        self.assertEqual([j["state"] for j in deferred.jobs("kim-phone")], [deferred.WAITING])
        self.assertEqual(reminders._row(private["id"])["status"], "cancelled")
        self.assertNotEqual(reminders._row(family["id"])["status"], "cancelled")
        self.assertEqual(hh.mac_level("mail"), hh.OFF)                     # answered for who was here then
        self.assertTrue((self.notes / HN / "People/alex/Ideas.md").exists() and kept.exists())      # kept, unless they say
        title, text, how = self.told[-1]
        self.assertTrue(how["security"])
        self.assertIn("Alex Example", text)
        self.assertNotIn("Alex", title + how["on_screen"])
        for line in ("sam-phone", "kim-phone", "robin-phone", "mac"):
            self.assertFalse(self.reads(line, "Alex's", "read me Alex's ideas"), line)
        self.assertTrue(line_walls_check.check()["ok"])

    def test_no_is_no(self):
        before = hh.path().read_text()
        self.go({"who": "1", "off sure": "no"}, part="off")
        self.go({"who": ""}, part="off")
        self.assertEqual((hh.path().read_text(), len(devices.every()), self.told), (before, 1, []))

    def test_what_was_kept_goes_only_when_they_say(self):
        for line in ("alex-phone", "kim-phone"):
            json_state.write(hh.folder(line) / "made-up.json", {"made": "up"})
        kept = hh.folder("alex-phone")
        raw = transcript._raw_conversations(kept / transcript.ROOM)
        raw.mkdir(parents=True)
        (self.bin / "alex").mkdir()                                        # there's one by that name in the Trash
        self.leave(off_notes="yes", off_records="yes")
        self.assertFalse((self.notes / HN / "People/alex").exists() or kept.exists() or raw.exists())
        self.assertTrue((self.bin / "alex 2/Ideas.md").is_file())
        self.assertTrue((self.notes / HN / "People/kim/Ideas.md").exists() and (hh.folder("kim-phone") / "made-up.json").exists())

    def test_what_they_wrote_as_something_else_goes_too(self):
        self.go({"who": "1", "tier": "child", "tier sure": "yes", "what": "not now"}, part="change")
        now = hh.load().people["alex"].notes
        self.assertNotEqual(now, "alex")
        (self.notes / HN / "People" / now).mkdir(exist_ok=True)
        self.go({"who": "2", "off sure": "yes", "off notes": "yes"}, part="off")      # children come after adults
        self.assertNotIn("alex", hh.load().people)
        for name in ("alex", now):
            self.assertFalse((self.notes / HN / "People" / name).exists(), name)
        self.assertTrue((self.notes / HN / "People/kim/Ideas.md").exists())

    def test_a_job_that_is_running_is_waited_for_before_its_deleted(self):
        add_job("Find gutter cleaners", line="alex-phone")
        one = deferred.jobs("alex-phone")[0]["id"]
        deferred.update("alex-phone", one, lambda j: j.update(state=deferred.RUNNING), "alex.adult")
        kept, slept = hh.folder("alex-phone"), []

        def ends(_):                                                       # the runner sees it was asked to stop
            slept.append(1)
            self.assertTrue(deferred.get("alex-phone", one, "alex.adult")["cancel_asked"])
            deferred.update("alex-phone", one, lambda j: j.update(state=deferred.CANCELLED), "alex.adult")
        with mock.patch.object(sp.heartbeat, "state", return_value="ok"), mock.patch.object(sp.heartbeat, "OK", "ok"), \
                mock.patch.object(sp.time, "sleep", ends):
            self.leave(off_records="yes")
        self.assertEqual((slept, kept.exists()), ([1], False))

    def test_somebody_new_by_the_same_name_starts_with_nothing(self):
        json_state.write(hh.folder("alex-phone") / "made-up.json", {"made": "up"})
        kept, notes = hh.folder("alex-phone"), hh.load().people["alex"].notes
        self.leave()
        self.household("household", "", "", "yes", "yes", "Alex Other", "Alex", "adult", "no")
        new = next(p for p in hh.load().people.values() if p.name == "Alex Other")
        self.assertNotEqual((new.id, new.notes), ("alex", notes))
        self.assertEqual((new.answers.given_as, [p.id for p in sp.unanswered()]), ("", [new.id]))
        hh.answer(new.id, on=["notes", "my_day"], own_phone=True)
        line = hh.phone_line_id(new.id)
        self.assertNotEqual(hh.folder(line), kept)
        self.assertFalse(self.reads(line, "Alex's", "read me my ideas"))

    def household(self, *typed):
        step = engine.Step("household", setup_steps._household)
        with engine.Session((step,), self.said.append, only="household") as s:
            s.answers["notes"] = str(self.notes)
            s.start()
            for t in typed:
                s.answer(t)
            while s.question is not None:
                s.answer("")

    def test_dropped_in_the_household_step_is_the_same(self):
        add_job("Find gutter cleaners", line="alex-phone")
        self.household("one", "", "")
        self.assertEqual(list(hh.load().people), ["sam"])
        self.assertEqual(devices.every(), [])
        self.assertEqual([j["state"] for j in deferred.jobs("alex-phone", "alex.adult")], [deferred.CANCELLED])
        self.assertEqual([t for t, *_ in self.told], ["A phone was taken off", *["Somebody was taken off"] * 5])
        self.assertTrue((self.notes / HN / "People/alex/Ideas.md").exists())

    def test_a_damaged_list_of_phones_comes_first(self):
        with mock.patch.object(devices, "every", side_effect=devices.Damaged("the list of phones can't be read")):
            self.assertEqual(self.go({}, part="off"), {})
            self.assertEqual(self.go({}, part="change"), {})
            self.household("one", "", "")
        self.assertEqual(len(hh.load().people), 6)
        self.assertIn("The list of phones can't be read", self.said[0])

    def test_a_phone_handed_on_is_the_new_persons_with_nothing_of_the_last(self):
        hh.answer("robin", own_phone=True)
        old = hh.folder("alex-phone")
        phone_pair.take_off(devices.every()[0].id)
        APhone("The same phone", "robin@example.com").paired("robin-phone")
        one, = devices.every()
        self.assertEqual((one.person, one.tier), ("robin", "kid"))
        self.assertNotEqual(hh.folder("robin-phone"), old)
        self.assertTrue(lockdown.refused("robin-phone", "mcp__child__about_child"))


class SomethingElse(Asked):
    def change(self, who, tier, **answers):
        return self.go({"who": who, "tier": tier, "tier sure": "yes", **answers}, part="change")

    def test_a_child_who_becomes_an_adult(self):
        hh.answer("robin", own_phone=True)
        APhone("Robin's phone", "robin@example.com").paired("robin-phone")
        was, notes = hh.folder("robin-phone"), hh.load().people["robin"].notes
        self.change("3", "adult", what="not now")
        now = hh.load().people["robin"]
        self.assertEqual((now.tier, now.answers.given_as, now.answers.grown_ups), ("adult", "", ()))
        self.assertEqual(devices.every(), [])                              # it's added again
        self.assertNotEqual((hh.folder("robin-phone"), now.notes), (was, notes))
        for line in ("alex-phone", "sam-phone"):
            self.assertFalse(self.reads(line, "Robin's day", "how was Robin's day"), line)
        self.assertIn("haven't said yet", phone_pair.why_not("robin"))
        self.assertEqual([t for t, *_ in self.told], ["A phone was taken off", "Somebody is something else here now"])
        self.assertTrue(line_walls_check.check()["ok"])

    def test_an_adult_who_becomes_a_child(self):
        """What they wrote as an adult stays closed: no grown-up of the child's reads it."""
        self.assertTrue(hh.looks_after(hh.load(), "alex", "robin"))
        self.change("1", "child", what="suggestions", own_phone="yes", grown_ups="yes")
        house = hh.load()
        self.assertEqual((house.people["alex"].tier, house.people["alex"].answers.grown_ups), ("kid", ("kim",)))
        self.assertFalse(hh.looks_after(house, "alex", "robin"))
        for line in ("sam-phone", "kim-phone", "alex-phone"):
            self.assertFalse(self.reads(line, "Alex's", "read me Alex's ideas"), line)
        self.assertEqual(hh.level("alex-phone", "mail"), hh.OFF)
        self.assertTrue(hh.filtered("alex-phone"))
        self.assertTrue(line_walls_check.check()["ok"])

    def test_not_sure_changes_nothing(self):
        before = hh.load().people
        self.go({"who": "1", "tier": "child", "tier sure": "no"}, part="change")
        self.assertEqual((hh.load().people, self.told), (before, []))

    def test_another_name_keeps_everything_else(self):
        APhone("Alex's phone", "alex@example.com").paired("alex-phone")
        was = self.given("alex")
        self.go({"who": "1", "name": "Alexis Example", "called": "Lex"}, part="change")
        now = hh.load().people["alex"]
        self.assertEqual((now.name, now.called[0], now.answers), ("Alexis Example", "Lex", was))
        self.assertEqual((len(devices.every()), self.told), (1, []))

    def test_never_the_owner(self):
        for go in (lambda: hh.take_off("sam"), lambda: hh.alter("sam", "Sam", ["Sam"], "adult", "owner"),
                   lambda: hh.alter("alex", "Alex", ["Alex"], "owner", "adult"), lambda: hh.take_off("nobody"),
                   lambda: hh.alter("alex", "Alex", ["Alex"], "kid", "guest")):      # it was changed somewhere else meanwhile
            with self.assertRaises(hh.Problem):
                go()

    def test_ending_what_they_had_going(self):
        for what in ("Find a roofer", "Find a painter"):
            add_job(what, line="alex-phone")
        one = deferred.jobs("alex-phone")[0]["id"]
        deferred.update("alex-phone", one, lambda j: j.update(state=deferred.RUNNING), "alex.adult")
        self.assertEqual(deferred.ended_for("alex-phone", "alex.adult"), 2)
        self.assertEqual({(j["state"], bool(j.get("cancel_asked"))) for j in deferred.jobs("alex-phone")},
                         {(deferred.RUNNING, True), (deferred.CANCELLED, False)})      # the runner stops the one that's running

    def test_ending_their_reminders(self):
        for who in ("alex", "robin", "kim"):
            hh.answer(who, own_phone=True, phone_reminders=True, own_reminders=True, reminded_by=list(hh.MAY_REMIND))
            APhone(f"{who}'s", f"{who}@example.com").paired(f"{who}-phone")
        theirs, by_them, by_owner, other, house = (reminders.add(line, [who], text, in_an_hour(), scope=scope) for line, who, text, scope in (
            ("alex-phone", "alex", "call the bank", "personal"), ("alex-phone", "robin", "bring your boots", "personal"),
            ("sam-phone", "alex", "the car", "personal"), ("sam-phone", "kim", "the plants", "personal"),
            ("alex-phone", "everyone", "bins", "family")))
        every = (theirs, by_them, by_owner, other, house)
        for r in every:
            self.assertTrue(r["ok"], r)
        self.assertEqual(reminders.end_theirs("alex"), 3)
        self.assertEqual([reminders._row(r["id"])["status"] == "cancelled" for r in every], [True, True, True, False, False])
        self.assertEqual(reminders.end_theirs("alex"), 0)


# ---- the line in somebody's day ------------------------------------------------------------------------------------------

class TheDay(DeskCase, House):
    """What's written, and when nothing is."""

    def setUp(self):
        super().setUp()
        hh.answer("alex", daily_note=True)
        hh.answer("robin", daily_note=True)

    def note(self, who="alex", date="2026-06-10"):
        at = self.notes / HN / "People" / who / "Days" / f"{date}.md"
        return at.read_text() if at.exists() else ""

    async def back(self, said, line="alex-phone", talked=NOON, now=0.0):
        """They talk at `talked`; it's looked back on once it's quiet, and this is what it answers."""
        d = await self.desk(line)
        await self.say(d, "we went to the lake", [words("Lovely. "), done()])
        day.talked(line, talked)
        Claude.script = [[whole(said), done()]] if said else [[done()]]
        return await day.write(line, d.brain, now or talked + day.QUIET_S + 1)

    async def test_one_entry_or_nothing(self):
        self.assertEqual(await self.back("Went to the lake with Robin and planned the garden. "), "wrote")
        self.assertIn("12:00 PM: Went to the lake with Robin and planned the garden.", self.note())
        self.assertFalse(day.due("alex-phone", NOON + 3600))               # once
        before = self.note()
        for said in ("nothing", "Nothing.", "Nothing worth keeping.", "No, nothing new.", "word " * 200, ""):
            self.assertEqual(await self.back(said), "nothing", said)
        self.assertEqual(self.note(), before)

    async def test_an_entry_that_only_begins_like_nothing(self):
        for said in ("No school tomorrow, snow day.", "Nothing ripe in the garden yet.", "None of the shoes fit, so they go back.",
                     "OK'd the paint for the hall.", "No more swimming lessons: they end on Friday, and Alex signed up for climbing instead.",
                     "Nobody could find the key, so they changed the lock."):
            self.assertEqual(day.entry(said), said)

    async def test_its_asked_where_nobody_sees_it(self):
        await self.back("nothing")
        self.assertIn("From the program, not the person", Claude.made[-1].said[-1]["message"]["content"])
        self.assertFalse(any("From the program" in r["text"] or r["text"] == "nothing" for r in transcript.recent("alex-phone")))

    async def test_only_once_its_quiet_and_not_too_late(self):
        day.talked("alex-phone", NOON)
        self.assertFalse(day.due("alex-phone", NOON + day.QUIET_S - 1))
        self.assertTrue(day.due("alex-phone", NOON + day.QUIET_S))
        self.assertFalse(day.due("alex-phone", NOON + day.GONE_S + 1))     # and then it's let go
        self.assertFalse(day.due("alex-phone", NOON + day.QUIET_S))

    async def test_who_it_isnt_for(self):
        for line in ("mac", "sam-phone", "jo-phone", "nobody", None):
            self.assertFalse(day.on(line), line)
        self.assertTrue(day.on("alex-phone") and day.on("robin-phone"))
        day.talked("alex-phone", NOON)
        hh.answer("alex", daily_note=False)
        self.assertFalse(day.on("alex-phone"))
        self.assertFalse(day.due("alex-phone", NOON + day.QUIET_S))

    async def test_switched_off_while_it_was_thinking(self):
        real = brain.Brain.quiet_turn

        async def turn(b, *a, **kw):
            got = await real(b, *a, **kw)
            hh.answer("alex", daily_note=False)
            return got
        with mock.patch.object(brain.Brain, "quiet_turn", turn):
            self.assertEqual(await self.back("Went to the lake. "), "nothing")
        self.assertEqual(self.note(), "")

    async def test_they_talked_again_while_it_was_thinking(self):
        real = brain.Brain.quiet_turn

        async def turn(b, *a, **kw):
            got = await real(b, *a, **kw)
            day.talked("alex-phone", NOON + 999)
            return got
        with mock.patch.object(brain.Brain, "quiet_turn", turn):
            self.assertEqual(await self.back("Went to the lake. "), "not now")
        self.assertEqual(self.note(), "")
        self.assertTrue(day.due("alex-phone", NOON + 999 + day.QUIET_S))

    async def test_a_day_mail_was_read(self):
        day.mail_was_read("alex-phone", now=NOON - 3600)
        self.assertEqual(await self.back("The bank wrote about the loan. "), "skipped")
        self.assertEqual(self.note(), "")
        self.assertEqual(await self.back("Went to the lake. ", talked=NOON + 86400), "wrote")
        self.assertIn("Went to the lake.", self.note(date="2026-06-11"))

    async def test_mail_read_before_midnight_and_talked_about_after(self):
        eve = NOON + 11.8 * 3600
        day.talked("alex-phone", eve)
        day.mail_was_read("alex-phone", now=eve + 60)
        self.assertEqual(await self.back("The bank wrote about the loan. ", talked=eve + 1800), "skipped")

    async def test_mail_a_job_reads_while_its_looked_back_on(self):
        async def turn(b, *a, **kw):
            day.mail_was_read("alex-phone", now=NOON + day.QUIET_S)
            return "timeout"
        with mock.patch.object(brain.Brain, "quiet_turn", turn):
            self.assertEqual(await self.back("Went to the lake. "), "not now")
        self.assertEqual((day._read("alex-phone")["mail"], day._read("alex-phone")["tries"]), (NOON + day.QUIET_S, 1))
        self.assertEqual(await day.write("alex-phone", None, NOON + day.QUIET_S + 60), "skipped")

    async def test_trouble_in_place_of_an_answer_is_tried_again(self):
        d = await self.desk("alex-phone")
        d.brain._fresh = False
        day.talked("alex-phone", NOON)

        async def turn(b, *a, **kw):
            b._went_wrong, b.hidden_said = "overloaded", ""
            return "done"
        with mock.patch.object(brain.Brain, "quiet_turn", turn):
            self.assertEqual(await day.write("alex-phone", d.brain, NOON + day.QUIET_S), "not now")
        self.assertTrue(day.due("alex-phone", NOON + day.QUIET_S + 60))

    async def test_mail_read_in_a_conversation_marks_the_day(self):
        d = await self.desk("alex-phone")
        await d.brain._after(MAIL, None, None)
        self.assertGreater(day._read("alex-phone")["mail"], time.time() - 60)
        with mock.patch.object(day, "mail_was_read", side_effect=OSError):       # not kept: then it isn't handed over either
            self.assertEqual((await d.brain._after(MAIL, None, None))["decision"], "block")

    async def test_a_child_who_is_afraid_of_somebody_here(self):
        family_tools._keep_afraid("robin-phone", family_tools.Afraid(frozenset({"alex"}), False), NOON)
        self.assertEqual(await self.back("I told it something. ", "robin-phone"), "skipped")
        self.assertEqual(self.note("robin"), "")

    async def test_a_child_is_asked_for_what_grown_ups_may_read(self):
        self.assertEqual(await self.back("I built a fort. ", "robin-phone"), "wrote")
        self.assertIn("I built a fort.", self.note("robin"))
        self.assertIn("grown-ups who look after them may read", day.message("robin-phone"))
        self.assertNotIn("grown-ups who look after them may read", day.message("alex-phone"))

    async def test_the_plan_running_low_puts_it_off(self):
        with mock.patch.object(usage_gate, "assess", return_value={"level": "hold"}):
            self.assertEqual(await self.back("Went to the lake. "), "not now")
        self.assertTrue(day.due("alex-phone", NOON + day.QUIET_S + 60))

    async def test_it_keeps_breaking_off(self):
        d, got = await self.desk("alex-phone"), ""
        d.brain._fresh = False
        day.talked("alex-phone", NOON)
        with mock.patch.object(brain.Brain, "quiet_turn", mock.AsyncMock(return_value="timeout")):
            for n in range(day.TRIES):
                self.assertTrue(day.due("alex-phone", NOON + day.QUIET_S), n)
                got = await day.write("alex-phone", d.brain, NOON + day.QUIET_S)
        self.assertEqual((got, day.due("alex-phone", NOON + day.QUIET_S)), ("skipped", False))

    async def test_cleared_it_isnt_kept(self):
        day.talked("alex-phone", NOON)
        day.mail_was_read("alex-phone", now=NOON)
        day.forget("alex-phone")
        self.assertFalse(day.due("alex-phone", NOON + day.QUIET_S))
        self.assertEqual(day._read("alex-phone")["mail"], NOON)            # that it was read today still stands

    async def test_started_again_since(self):
        """A new conversation is given what was said. With nothing left of that, there's nothing to write."""
        d = await self.desk("alex-phone")
        self.assertTrue(d.brain._fresh)
        day.talked("alex-phone", NOON)
        self.assertEqual(await day.write("alex-phone", d.brain, NOON + day.QUIET_S), "nothing")
        day.talked("alex-phone", NOON)
        Claude.script = [[whole("Went to the lake. "), done()]]
        with mock.patch.object(transcript, "catch_up", return_value="[Earlier: we went to the lake]"):
            self.assertEqual(await day.write("alex-phone", d.brain, NOON + day.QUIET_S), "wrote")
        self.assertIn("we went to the lake", Claude.made[-1].said[-1]["message"]["content"])

    async def test_a_damaged_file_is_nothing_owed(self):
        private_logs.write(day._file("alex-phone"), "{oops")
        self.assertFalse(day.due("alex-phone", NOON))


class APhonesDay(PhoneCase):
    """On a phone's own line: marked as they talk, and looked for once a minute."""

    def setUp(self):
        super().setUp()
        hh.answer("alex", on=["web_search", "my_day", "notes"], daily_note=True, own_phone=True)
        self.alexs = APhone("Alex's phone", "alex@example.com").paired("alex-phone")

    async def test_talked_then_cleared(self):
        Claude.script = [[words("Lovely. "), done()]]
        self.assertEqual((await self.say("we went to the lake", phone=self.alexs))[-1], {"done": "answered"})
        self.assertTrue(day.due("alex-phone", time.time() + day.QUIET_S + 5))
        self.assertEqual(self.phones._gone_quiet(), [])                    # not yet
        await self.say("clear the session", phone=self.alexs)
        self.assertFalse(day.due("alex-phone", time.time() + day.QUIET_S + 5))

    async def test_looked_back_on_once_its_quiet(self):
        Claude.script = [[words("Lovely. "), done()]]
        await self.say("we went to the lake", phone=self.alexs)
        line = self.phones.lines["alex-phone"]
        with mock.patch.object(day, "QUIET_S", 0), mock.patch.object(day, "write", mock.AsyncMock(return_value="wrote")) as wrote:
            await self.phones.look_back()
            wrote.assert_awaited_once_with("alex-phone", line.desk.brain)
            with mock.patch.object(type(line), "busy", True):
                self.assertEqual(await line.look_back(), "not now")        # somebody talking comes first
            opened = mock.AsyncMock()
            with mock.patch.object(usage_gate, "assess", return_value={"level": "hold"}), mock.patch.object(type(line), "open", opened):
                self.assertEqual(await line.look_back(), "not now")        # and it isn't opened just to be put off
            opened.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
