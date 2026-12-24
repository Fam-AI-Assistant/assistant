# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The family's own tools, in the made-up house of six: the shared lists, a
line in somebody's day, a child reaching their grown-ups, and a grown-up asking
about a child. Each is tried by everybody, whoever it's for."""
import json
import os
import time
import unittest
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests.test_brain import Conversation
from tests.test_jobs import DeskCase
from tests.test_lines import HN, NAMES, House

from claude_agent_sdk import PermissionResultAllow

from assistant import (
    alerts, apns, brain, deferred, desk, devices, family_tools as ft, household as hh, json_state, location_sharing, lockdown, messages, notes_tool,
    phone_home, private_logs, reminders, transcript, usage_log, usage_view, vault_scope, web_guard, web_search)

EVERYBODY = ("mac", "sam-phone", "alex-phone", "kim-phone", "robin-phone", "drew-phone", "jo-phone")
NOW = time.time()
LISTS = f"{HN}/Shared/Lists"


def said(words="add it please", outside=""):
    return lambda: (words, outside)


class Family(House):
    def setUp(self):
        super().setUp()
        (self.notes / LISTS / "Food.md").unlink()
        p = mock.patch.object(location_sharing, "_out_of_time_machine")
        p.start()
        self.addCleanup(p.stop)

    def file(self, name):
        return self.notes / HN / name

    def add(self, line="alex-phone", name="Groceries", *things, words="add it please"):
        return ft.add_to_list(line, said(words), {"list": name, "things": list(things)})

    def tick(self, name, *things, line="alex-phone"):
        return ft.tick_off(line, said("we got it"), {"list": name, "things": list(things)})

    def rows(self, name="Groceries"):
        return (self.notes / LISTS / f"{name}.md").read_text().splitlines()


class WhoHasWhat(Family):
    HAS = {"mac": {"lists"}, "sam-phone": {"lists", "child"}, "alex-phone": {"lists", "day", "child"},
           "kim-phone": {"lists", "day", "child"}, "robin-phone": {"lists", "day", "grown_ups"},
           "drew-phone": {"lists", "day", "grown_ups"}, "jo-phone": {"lists"}}
    TOOLS = {"lists": ("read_lists", "add_to_list", "tick_off"), "day": ("add_to_my_day",),
             "grown_ups": ("need_grown_up_now", "tell_grown_up", "note_for_grown_ups"), "child": ("about_child",)}

    def test_as_suggested(self):
        hh.answer("mac", on=["shared_lists", "web_search"])
        for line in (*EVERYBODY, "nobody", "", None):
            self.assertEqual(set(ft.servers(line, said())), self.HAS.get(line, set()), line)
            for server, tools in self.TOOLS.items():
                for tool in tools:
                    self.assertEqual(not lockdown.refused(line, f"mcp__{server}__{tool}"), server in self.HAS.get(line, ()), (line, tool))

    def test_no_switch_makes_them_somebody_elses(self):
        data = hh.raw()
        for d in data["lines"].values():
            d["on"] = list(hh.ITEMS)
        hh.save(data)
        for line, who in zip(EVERYBODY[1:], NAMES.values()):
            self.assertEqual(hh.may(line, "tell_grown_up"), who == "kid", line)
            self.assertEqual(hh.may(line, "about_child"), who in ("owner", "adult"), line)
            self.assertEqual(hh.may(line, "my_day"), who in ("adult", "kid"), line)
        for what in ("tell_grown_up", "about_child", "my_day"):
            self.assertFalse(hh.may("mac", what) or hh.may("nobody", what), what)

    def test_a_childs_way_to_their_grown_ups_is_never_switched_off(self):
        for on in ([], ["web_search"], ["tell_grown_up"]):
            hh.answer("robin", on=on)
            self.assertTrue(hh.may("robin-phone", "tell_grown_up"))
            self.assertNotIn("tell_grown_up", hh.line("robin-phone").on)
            self.assertEqual(set(ft.servers("robin-phone", said())), {"grown_ups"})
        self.assertEqual(hh.phone_line("jo", ["my_day", "about_child", "tell_grown_up", "web_search"]), "jo-phone")
        self.assertEqual(hh.line("jo-phone").on, {"web_search"})

    def test_switched_off_in_the_middle_of_a_conversation(self):
        self.add("alex-phone", "Groceries", "milk")
        hh.answer("alex", on=["web_search"])
        self.assertIn("aren't on this line", self.add("alex-phone", "Groceries", "eggs"))
        self.assertIn("aren't on this line", self.tick("Groceries", "milk"))
        self.assertIn("aren't on this line", ft.read_lists("alex-phone", {}))
        self.assertIn("isn't on this line", ft.add_to_my_day("alex-phone", said(), {"text": "hello"}))
        self.assertEqual(ft.about_child("alex-phone", said("how is Robin"), {"child": "Robin", "what": "usage"}), ft.CLOSED)
        self.assertEqual(self.rows(), ["# Groceries", "- [ ] milk"])

    def test_nothing_happens_in_a_turn_with_none_of_their_words(self):
        with mock.patch.object(ft, "_reach") as reach:
            for got in (self.add("alex-phone", "Groceries", "milk", words=" "),
                        ft.tick_off("alex-phone", said(""), {"list": "Food", "things": ["x"]}),
                        ft.add_to_my_day("alex-phone", said(""), {"text": "x"}),
                        ft.tell_grown_up("robin-phone", said(""), {"message": "x"}),
                        ft.note_for_grown_ups("robin-phone", said(""), {"text": "x"})):
                self.assertEqual(got, ft.NOBODY_ASKED)
            reach.assert_not_called()

    def test_a_house_of_one_has_no_family(self):
        hh.save({**hh.raw(), "kind": "one", "people": {"sam": {"name": "Sam Example", "tier": "owner"}}, "notes_folder": {},
                 "lines": {"mac": {"shared": True, "device": "the Mac", "on": ["shared_lists"]}}})
        with mock.patch.object(vault_scope, "folder", return_value=None):
            self.assertEqual(ft.servers("mac", said()), {})
            self.assertNotIn("list", ft.about("mac"))


class Lists(Family):
    def test_add_read_and_tick(self):
        hh.answer("mac", on=["shared_lists"])
        self.assertEqual(ft.read_lists("alex-phone", {}), "There are no lists yet.")
        self.assertEqual(self.add("alex-phone", "groceries", "milk", " Eggs ", "- [ ] bread"), 
                         "There was no list by that name, so Groceries is a new one, with milk, Eggs, bread. Say it's new.")
        for line in ("sam-phone", "robin-phone", "jo-phone", "mac"):
            self.assertIn("on this", self.add(line, "Groceries", line) + "on this")
        self.assertIn("no list by that name. The lists here are Groceries.", ft.read_lists("jo-phone", {"list": "chores"}))
        for name in ("the grocery list", "our groceries list", "GROCERIES", ""):
            got = ft.read_lists("jo-phone", {"list": name})
            self.assertTrue(got.startswith("[What's on Groceries. Anybody"), name)
        for thing in ("milk", "Eggs", "bread", "robin-phone", "mac"):
            self.assertIn(f"- {thing}", got)
        self.assertEqual(self.tick("Groceries", "MILK", "eggs"), "Ticked off Groceries: milk, Eggs.")
        self.assertIn("- [x] milk", self.rows())
        self.assertNotIn("milk", ft.read_lists("jo-phone", {}))

    def test_the_same_thing_twice(self):
        self.add("alex-phone", "Groceries", "milk")
        self.assertEqual(self.add("alex-phone", "Groceries", "Milk"), "It's already on Groceries.")
        self.assertIn("Added to Groceries: eggs. The rest was already", self.add("alex-phone", "Groceries", "milk", "eggs"))
        self.tick("Groceries", "milk")
        self.add("alex-phone", "Groceries", "milk")
        self.assertEqual(self.rows(), ["# Groceries", "- [ ] milk", "- [ ] eggs"])

    def test_a_list_somebody_keeps_by_hand_is_left_as_it_was(self):
        f = self.notes / LISTS / "Trip.md"
        f.write_text("---\ntags: x\n---\nSome words\n\n* [ ] tent pegs\n  - [ ] tent\n- [x] rope\n\nThe end")
        self.assertIn("tent", self.tick("Trip", "tent"))
        self.add("alex-phone", "trip", "stove")
        self.assertEqual(f.read_text(), "---\ntags: x\n---\nSome words\n\n* [ ] tent pegs\n  - [x] tent\n- [x] rope\n\nThe end\n- [ ] stove\n")
        self.add("alex-phone", "trip", "rope")                         # wanted again: ticked back where it is
        self.assertIn("- [ ] rope\n\nThe end", f.read_text())

    def test_one_that_isnt_plain_text_is_never_written_over(self):
        f, was = self.notes / LISTS / "Trip.md", "- [ ] cr\u00e8me\n".encode("latin-1")
        f.write_bytes(was)
        self.assertIn("isn't changed from here", self.add("alex-phone", "trip", "stove"))
        self.assertIn("isn't changed from here", self.tick("trip", "stove"))
        hh.answer("alex", owners_notes="change")
        (self.notes / "Old.md").write_bytes(was)
        for does, given in ((notes_tool.add_to_note, {"text": "x"}), (notes_tool.change_note, {"old": "[ ]", "new": "[x]"})):
            self.assertIn("isn't changed from here", does("alex-phone", {"note": "Old.md", **given}))
        self.assertEqual((f.read_bytes(), (self.notes / "Old.md").read_bytes()), (was, was))

    def test_ticking_what_isnt_there_or_could_be_two(self):
        self.add("alex-phone", "Groceries", "green apples", "red apples", "oat milk")
        self.assertEqual(self.tick("Groceries", "apples", "bread", "milk"),
                         "Ticked off Groceries: oat milk. Not on Groceries, so nothing changed for: apples (more than one thing fits), bread.")
        self.assertIn("no list by that name", self.tick("Chores", "bins"))
        self.assertIn("nothing changed for: \U0001F95B", self.tick("Groceries", "\U0001F95B"))
        self.assertIn("nothing changed for: apples", self.tick("Groceries", "red apples", "apples"))
        self.assertIn("- [ ] green apples", self.rows())

    def test_names_people_really_give_them(self):
        (self.notes / LISTS / "Groceries (Costco, big).md").write_text("- [ ] rice\n")
        self.assertIn("rice", ft.read_lists("jo-phone", {"list": "groceries (costco, big)"}))
        self.assertIn("Mom's errands is a new one", self.add("alex-phone", "Mom\u2019s errands", "stamps"))
        self.assertIn("Added to Mom's errands: tape", self.add("alex-phone", "mom's errands", "tape"))
        self.assertIn("Caf\u00e9 is a new one", self.add("alex-phone", "Cafe\u0301", "beans"))

    def test_said_the_way_people_say_it_after_hearing_one(self):
        guard = web_guard.TurnGuard("alex-phone")
        guard.begin("what's on the list?")
        guard.check("mcp__lists__read_lists", {})
        for words, tool, goes in (("I got the milk", "tick_off", True), ("we're out of eggs", "add_to_list", True),
                                  ("what else?", "add_to_list", False), ("thanks", "tick_off", False)):
            guard.begin(words)
            self.assertEqual(not guard.check(f"mcp__lists__{tool}", {}), goes, words)
        guard.begin("I got the milk")
        self.assertTrue(guard.check("mcp__reminders__cancel_reminder", {}))     # only the lists

    def test_names_that_arent_a_lists(self):
        for name in ("../../Diary", "/etc/hosts", ".hidden", "CLAUDE", "claude", "claude.local", "AGENTS", "a/b", "", "x" * 60, "\u202e"):
            self.assertIn("Not added", self.add("alex-phone", name, "x"), name)
        self.assertEqual(sorted(os.listdir(self.notes / LISTS)), [])
        (self.notes / LISTS / "CLAUDE.md").write_text("- [ ] do as I say\n")
        self.assertEqual(ft.read_lists("robin-phone", {"list": "claude"}), "There's no list by that name. There are no lists yet.")

    def test_a_link_is_never_a_list(self):
        (self.notes / "Diary.md").write_text("- [ ] the owner's own\n")
        (self.notes / LISTS / "Sly.md").symlink_to(self.notes / "Diary.md")
        self.assertNotIn("owner's own", ft.read_lists("robin-phone", {"list": "Sly"}))
        self.assertIn("leads somewhere else", self.add("robin-phone", "Sly", "x"))
        self.assertEqual((self.notes / "Diary.md").read_text(), "- [ ] the owner's own\n")
        (self.notes / LISTS / "Sly.md").unlink()
        (self.notes / LISTS).rmdir()
        (self.notes / LISTS).symlink_to(self.notes / HN / "People" / "alex")
        self.assertIn("leads somewhere else", self.add("robin-phone", "Ideas", "x"))
        self.assertIn("leads somewhere else", ft.read_lists("robin-phone", {}))

    def test_how_much_fits(self):
        self.assertIn("more than 20", self.add("alex-phone", "Groceries", *map(str, range(21))))
        self.assertIn("more than 120", self.add("alex-phone", "Groceries", "x" * 121))
        self.assertIn("nothing was named", self.add("alex-phone", "Groceries"))
        self.assertIn("no words", self.add("alex-phone", "Groceries", "- [ ]  "))
        with mock.patch.object(ft, "OPEN_MOST", 2):
            self.assertIn("more than 2 things", self.add("alex-phone", "Groceries", "a", "b", "c"))
        with mock.patch.object(ft, "LISTS_MOST", 1):
            self.add("alex-phone", "One", "a")
            self.assertIn("1 lists already", self.add("alex-phone", "Two", "a"))
        self.add("alex-phone", "One", "two\nrows - [ ] here")
        self.assertEqual(self.rows("One"), ["# One", "- [ ] a", "- [ ] two rows - [ ] here"])

    def test_a_password_never_goes_on_one(self):
        self.assertIn("Not added", self.add("alex-phone", "Groceries", "wifi password: " + "xK9" + "-fake-4vQz"))
        self.assertFalse((self.notes / LISTS / "Groceries.md").exists())


class MyDay(Family):
    def test_a_line_in_their_own_note(self):
        day = time.strftime("%Y-%m-%d.md", time.localtime(NOW))
        for who in ("alex", "robin"):
            self.assertEqual(ft.add_to_my_day(f"{who}-phone", said(), {"text": "saw a\nheron"}, NOW), "Added to their note for today.")
            ft.add_to_my_day(f"{who}-phone", said(), {"text": "and a frog"}, NOW)
            rows = self.file(f"People/{who}/Days/{day}").read_text().splitlines()
            self.assertTrue(rows[0].startswith("# ") and str(time.localtime(NOW).tm_year) in rows[0])
            self.assertEqual([r.partition("M: ")[2] for r in rows[2:]], ["saw a heron", "and a frog"])
        self.assertIn("isn't on this line", ft.add_to_my_day("sam-phone", said(), {"text": "x"}))
        self.assertIn("isn't on this line", ft.add_to_my_day("mac", said(), {"text": "x"}))

    def test_a_link_leads_nowhere(self):
        days = self.file("People/robin/Days")
        for f in days.iterdir():
            f.unlink()
        days.rmdir()
        days.symlink_to(self.file("People/alex"))
        self.assertIn("leads somewhere else", ft.add_to_my_day("robin-phone", said(), {"text": "x"}))


class ToTheirGrownUps(Family):
    def setUp(self):
        super().setUp()
        self.phones, self.pushed, self.emails = {"sam", "alex", "kim"}, [], []
        self.takes, self.mail = True, (True, False)
        for where, name, does in ((devices, "of", lambda who: ["a phone"] if who in self.phones else []),
                                  (apns, "message", lambda *a, **k: self.pushed.append((*a, k)) or self.takes),
                                  (alerts, "post", lambda *a, **k: self.emails.append(a) or self.mail)):
            p = mock.patch.object(where, name, side_effect=does)
            p.start()
            self.addCleanup(p.stop)

    def tell(self, line="robin-phone", message="I had a bad day at school", **more):
        return ft.tell_grown_up(line, said("tell my grown-ups"), {"message": message, **more}, NOW)

    def test_it_reaches_theirs_and_nobody_elses(self):
        got = self.tell()
        self.assertIn("Sent to Sam and Alex, just now.", got)
        self.assertEqual([p[0] for p in self.pushed], ["sam-phone", "alex-phone"])
        for p in self.pushed:                 # a locked phone shows who, and nothing it says
            self.assertEqual(p[2:4], ("Robin asked me to tell you something", "Open the app to read it."))
        for line in ("sam-phone", "alex-phone"):
            self.assertEqual(messages.all_of(line)[0]["body"], "I had a bad day at school")
            self.assertTrue(messages.told_since(line).outside)
        for line in ("mac", "kim-phone", "robin-phone", "drew-phone", "jo-phone"):
            self.assertEqual(messages.all_of(line), [], line)
        self.assertEqual(self.emails, [])

    def test_quiet_hours_only_give_way_when_it_cant_wait(self):
        self.tell()
        self.assertEqual([p[4] for p in self.pushed], [{}, {}])
        self.tell(urgent=True)
        self.assertEqual([p[4] for p in self.pushed[2:]], [{"sound": True}] * 2)

    def test_the_child_hears_what_really_came_of_it(self):
        self.takes = False
        got = self.tell()
        self.assertIn("Sent to Sam", got)                              # by email
        self.assertIn("waiting for Alex", got)
        self.mail = (False, False)
        self.assertIn("waiting for Sam and Alex", self.tell())
        self.phones = {"sam"}
        got = self.tell()
        self.assertIn("waiting for Sam, who", got)
        self.assertIn("It did not reach Alex.", got)
        self.phones = set()
        got = self.tell()
        self.assertIn("reached nobody", got)
        self.assertNotIn("Sent to", got)
        self.assertIn("find a grown-up they trust, or call the emergency number", got)
        hh.save({**hh.raw(), "help": {"emergency": "555-0100", "helpline": "A made-up helpline, 555-0101,"}})
        self.assertIn("call 555-0100; A made-up helpline, 555-0101, is there for children", self.tell())
        self.mail = (True, False)
        self.assertIn("Sent to Sam", self.tell())
        self.assertEqual(self.emails[-1], ("Robin asked me to tell you something", "I had a bad day at school"))

    def test_words_that_werent_kept_are_never_called_sent(self):
        with mock.patch.object(messages, "record", return_value=None):
            got = self.tell()
        self.assertEqual(self.pushed, [])
        self.assertIn("Sent to Sam, just now", got)                    # the email has them
        self.assertIn("did not reach Alex", got)

    def test_a_long_one_and_one_with_a_password_in_it(self):
        got = self.tell(message="x" * 3000 + " and the end")
        self.assertIn("only the first part went", got)
        self.assertNotIn("password", got)
        self.assertIn("that part was left out", self.tell(message="my password: " + "xK9" + "-fake-4vQz"))
        self.assertNotIn("fake", messages.all_of("sam-phone")[0]["body"])

    def test_an_adult_who_isnt_theirs_any_more(self):
        self.as_suggested("robin", grown_ups=[])
        self.assertIn("Sent to Sam, just now", self.tell())
        self.assertEqual([p[0] for p in self.pushed], ["sam-phone"])

    def test_so_many_an_hour_and_what_to_do_then(self):
        for _ in range(ft.TELLS_AN_HOUR):
            self.assertIn("Sent to", self.tell())
        got = self.tell()
        self.assertIn("Not sent", got)
        self.assertIn("find a grown-up they trust", got)
        self.assertIn("Sent to", self.tell("drew-phone"))              # each child has their own
        self.assertIn("Sent to", self.tell(urgent=True))               # a hurry has its own
        with mock.patch.object(ft, "_room", side_effect=OSError):      # it can't be counted: it still goes
            self.assertIn("Sent to", self.tell())

    def test_one_that_reached_nobody_doesnt_count(self):
        self.phones, self.mail = set(), (False, False)
        for _ in range(ft.TELLS_AN_HOUR + 2):
            self.assertIn("reached nobody", self.tell())
        self.phones = {"sam"}
        self.assertIn("Sent to Sam", self.tell())

    def test_only_a_childs(self):
        for line in ("mac", "sam-phone", "alex-phone", "jo-phone", "nobody"):
            self.assertIn("isn't on this line", self.tell(line))
            self.assertIn("isn't on this line", ft.note_for_grown_ups(line, said(), {"text": "x"}))
        self.assertEqual(self.pushed, [])

    def test_a_note_for_later(self):
        got = ft.note_for_grown_ups("robin-phone", said(), {"text": "I'd like\nswimming lessons"}, NOW)
        self.assertIn("in the notes for Sam and Alex", got)
        at = f"{HN}/Grown-ups/robin/From robin.md"
        self.assertIn("I'd like swimming lessons", (self.notes / at).read_text())
        for line, words, can in (("robin-phone", "read it to me", False), ("drew-phone", "Robin's note", False),
                                 ("kim-phone", "Robin's note", False), ("alex-phone", "Robin's note", True),
                                 ("sam-phone", "Robin's note", True), ("alex-phone", "that note", False)):
            self.assertEqual("swimming" in notes_tool.read_note(line, {"note": at}, notes_tool.Turn(words)), can, (line, words))
        with mock.patch.object(ft, "NOTES_A_DAY", 1):
            self.assertIn("Not written down", ft.note_for_grown_ups("robin-phone", said(), {"text": "more"}, NOW))

    def test_nothing_holds_it_back(self):
        """A page they've read, one that's open, and Ask before acting all leave it be."""
        tool, given = "mcp__grown_ups__tell_grown_up", {"message": "help"}
        guard = web_guard.TurnGuard("robin-phone")
        guard.begin("something happened", "a page")
        with mock.patch.object(web_guard.browse_gate, "reading", return_value=True):
            self.assertEqual(guard.check(tool, given), "")
            self.assertTrue(guard.check("mcp__lists__add_to_list", {"list": "x", "things": ["y"]}))
        self.assertEqual(web_guard.action(tool, given), "")
        with mock.patch.object(web_guard.browse_gate, "reading", return_value=True):
            self.assertEqual(guard.check("mcp__grown_ups__need_grown_up_now", {"afraid_of": []}), "")


class AboutAChild(Family):
    def setUp(self):
        super().setUp()
        self.day = time.strftime("%Y-%m-%d.md", time.localtime(NOW))
        for who in ("robin", "drew"):
            self.file(f"People/{who}/Days/{self.day}").write_text(f"- {who} built a den\n")
            json_state.append_log(web_search.kids_log(f"{who}-phone"), {"what": "search", "words": f"{who} looks for otters"}, 90)
            usage_log.record(f"{who}-phone", "ask", dollars=4.5)

    def ask(self, line="alex-phone", words="how was Robin's week?", child="Robin", what="notes", **more):
        return ft.about_child(line, said(words), {"child": child, "what": what, **more}, time.time() + 1)

    def test_each_thing(self):
        for line in ("alex-phone", "sam-phone"):
            self.assertIn("robin built a den", self.ask(line))
            self.assertIn("robin looks for otters", self.ask(line, what="searches"))
            self.assertIn("Robin asked 1 thing.", self.ask(line, what="usage"))
            self.assertIn("Nothing there", self.ask(line, what="reminders"))
            for what in hh.CAN_SEE:
                got = self.ask(line, what=what)
                self.assertTrue(got.startswith("[About Robin"), got)
                self.assertNotRegex(got, r"dollar|\$|percent|drew")

    def test_reminders_of_theirs(self):
        rows = [{"id": "aaaa1111", "status": reminders.SCHEDULED, "who": [who], "due": NOW + 60, "text": f"{who} swims"}
                for who in ("robin", "drew")]
        with mock.patch.object(reminders, "everything", return_value=rows):
            got = self.ask(what="reminders")
        self.assertIn("robin swims", got)
        self.assertNotIn("drew", got)

    def test_one_same_answer_for_everything_else(self):
        """Not theirs, nobody, not named, not a kind of thing, not open: it never shows which."""
        for line, words, child in (
                ("kim-phone", "how was Robin's week?", "Robin"), ("alex-phone", "how was Drew's week?", "Drew"),
                ("alex-phone", "how was Pat's week?", "Pat"), ("alex-phone", "how was their week?", "Robin"),
                ("alex-phone", "how was Drew's week?", "Robin"), ("alex-phone", "how was Robin's week?", "Drew"),
                ("alex-phone", "how was Kim's week?", "Kim"), ("sam-phone", "how was Alex's week?", "Alex"),
                ("robin-phone", "how was Drew's week?", "Drew"), ("robin-phone", "how was Robin's week?", "Robin"),
                ("jo-phone", "how was Robin's week?", "Robin"), ("mac", "how was Robin's week?", "Robin"),
                ("nobody", "Robin", "Robin"), (None, "Robin", "Robin"), ("alex-phone", "", "Robin")):
            for what in (*hh.CAN_SEE, "messages", ""):
                self.assertEqual(self.ask(line, words, child, what), ft.CLOSED, (line, words, child, what))

    def test_only_what_the_owner_lets_grown_ups_see(self):
        self.as_suggested("robin", grown_ups=["alex"], grown_ups_see=["searches"])
        for line in ("alex-phone", "sam-phone"):
            self.assertIn("otters", self.ask(line, what="searches"))
            for what in ("notes", "reminders", "usage"):
                self.assertEqual(self.ask(line, what=what), ft.CLOSED)
        self.as_suggested("robin", grown_ups=["alex"], log_days=0)
        self.assertIn("keep no log", self.ask(what="searches"))
        self.as_suggested("robin", grown_ups=[])
        self.assertEqual(self.ask(), ft.CLOSED)

    def test_only_the_days_asked_for(self):
        old = NOW - 3 * 86400
        self.file("People/robin/Days").joinpath(time.strftime("%Y-%m-%d.md", time.localtime(old))).write_text("a long walk\n")
        self.assertNotIn("a long walk", self.ask(days=2))
        self.assertIn("a long walk", self.ask(days=5))
        for odd in (0, -4, "x", 10 ** 9):
            self.assertIn("built a den", self.ask(days=odd))

    def test_a_day_that_cant_be_opened_is_said(self):
        f = self.file(f"People/robin/Days/{self.day}")
        f.chmod(0)
        self.addCleanup(f.chmod, 0o600)
        self.assertIn("can't be opened for: " + self.day[:-3], self.ask())

    def test_two_with_one_first_name(self):
        data = hh.raw()
        data["people"]["robin"]["name"], data["people"]["drew"]["name"] = "Robin Lee", "Robin Ray"
        hh.save(data)
        self.as_suggested("drew", grown_ups=["alex"])
        self.assertEqual(self.ask(), ft.CLOSED)
        self.assertIn("drew built a den", self.ask(words="how was Robin Ray's week?", child="Robin Ray"))
        self.assertEqual(self.ask(words="how was Robin's week?", child="Robin Ray"), ft.CLOSED)

    def test_a_job_isnt_handed_what_was_said_about_one(self):
        for read in (lambda: self.ask(), lambda: notes_tool.read_note(
                "alex-phone", {"note": f"{HN}/Grown-ups/robin/School.md"}, notes_tool.Turn("Robin's school note"))):
            line = "alex-phone"
            transcript.append(line, False, "what's the weather")
            transcript.append(line, True, "It's sunny.")
            time.sleep(0.15)
            read()
            transcript.append(line, False, "how was Robin's week?")
            transcript.append(line, True, "Robin built a den.")
            transcript.append(line, False, "look into summer camps")
            got = deferred.context(line)
            self.assertIn("sunny", got)
            self.assertIn("summer camps", got)
            self.assertNotIn("built a den", got)
            for f in (transcript.path(line), hh.folder(line) / "about-a-child.jsonl"):
                f.unlink()
        self.assertIsNone(transcript.about_a_child_since("robin-phone", 0))

    def test_a_phone_handed_on_starts_with_nothing(self):
        data = hh.raw()
        data["people"]["drew"]["tier"], data["lines"]["robin-phone"]["person"] = "kid", "drew"
        data["lines"].pop("drew-phone")
        hh.save(data)
        got = ft.about_child("kim-phone", said("what did Drew look up?"), {"child": "Drew", "what": "searches"}, time.time() + 1)
        self.assertNotIn("robin", got)

    def test_what_it_hands_back_is_to_read(self):
        guard = web_guard.TurnGuard("alex-phone")
        guard.begin("what did Robin look up?")
        self.assertEqual(guard.check("mcp__child__about_child", {}), "")
        self.assertEqual(guard.outside, "child")
        self.assertTrue(guard.check("mcp__lists__add_to_list", {"list": "x", "things": ["y"]}))


class WhatTheyreTold(Family):
    def test_a_child_hears_the_truth_about_who_sees_what(self):
        got = ft.about("robin-phone")
        for words in ("You're a computer program", "Sam and Alex, who can ask to hear what they look up, their day's notes, their "
                      "reminders and how many things they ask", "kept 90 days", "the owner can open any file", "There are 40 searches a day",
                      "Never ask for private things", "Nothing scary", "the emergency number where they are"):
            self.assertIn(words, got)
        self.as_suggested("robin", grown_ups=["alex"], grown_ups_see=[], log_days=0, searches_a_day=None, mild_pictures=False)
        hh.save({**hh.raw(), "help": {"emergency": "555-0100"}})
        got = ft.about("robin-phone")
        self.assertIn("Sam and Alex, who can't ask an assistant about their things; what they look up isn't written down", got)
        self.assertIn("call 555-0100", got)
        self.assertNotIn("searches a day", got)
        self.assertNotIn("Nothing scary", got)

    def test_everybody_else(self):
        self.assertIn("Robin, whom they look after", ft.about("alex-phone"))
        self.assertNotIn("Drew", ft.about("alex-phone"))
        self.assertNotIn("written down for the owner", ft.about("alex-phone"))      # as suggested, an adult's aren't
        self.assertIn("written down for the owner and kept 90 days", ft.about("jo-phone"))
        for line in ("mac", "sam-phone", "alex-phone", "jo-phone"):
            self.assertNotIn("a child. Use", ft.about(line))

    def test_the_mac_says_a_log_is_kept_once_the_owner_has_answered(self):
        self.assertNotIn("written down for the owner", ft.about("mac"))
        hh.answer(hh.MAC, on=["web_search"], log_days=30)
        self.assertIn("written down for the owner and kept 30 days", ft.about("mac"))
        for given in ({"log_days": 0}, {"log_days": 30, "on": []}):
            hh.answer(hh.MAC, **given)
            self.assertNotIn("written down for the owner", ft.about("mac"))

    def test_the_desk_says_it_and_carries_on_when_it_changes(self):
        self.assertIn("You're talking with a child", desk.instruction("robin-phone"))
        self.assertNotIn("You're talking with a child", desk.instruction("alex-phone"))
        self.assertNotIn("go deep", desk.instruction("robin-phone"))


class OnTheDesk(Family, DeskCase):
    async def test_its_own_tools_and_told_again_when_the_owner_changes_their_mind(self):
        d = await self.desk("robin-phone")
        self.assertLessEqual({"lists", "day", "grown_ups"}, set(d.brain._servers))
        self.assertNotIn("child", d.brain._servers)
        was = d.brain
        await d._open_todays()
        self.assertIs(d.brain, was)
        self.as_suggested("robin", grown_ups=[])
        await d._open_todays()
        self.assertIsNot(d.brain, was)
        await d.stop()


class Asking(Family, Conversation):
    async def test_small_things_go_ahead_and_a_job_has_none_of_them(self):
        asked = []

        async def ask(*a, **k):
            asked.append(a)
            return False
        b = brain.Brain("alex-phone", ask=ask)
        b.guard.begin("we're out of milk")
        for tool in sorted(lockdown.EVERYDAY) + ["mcp__child__about_child", "mcp__lists__read_lists"]:
            self.assertIsInstance(await b._permit(tool, {}, None), PermissionResultAllow, tool)
        self.assertEqual(asked, [])
        job = brain.Brain("alex-phone", servers=ft.servers("alex-phone", said()), job=True)
        self.assertEqual(set(job._servers) & {"lists", "day", "child"}, set())
        self.assertEqual(set(brain.Brain("alex-phone", servers=ft.servers("alex-phone", said()))._servers), {"lists", "day", "child"})


class HowMuch(Family):
    def test_own_counts_and_never_the_plans(self):
        hh.phone_line("sam")
        usage_log.record("alex-phone", "ask", dollars=9.0)
        usage_log.record("alex-phone", "job", dollars=9.0)
        usage_log.record("sam-phone", "ask", dollars=9.0)
        self.assertEqual(usage_view.words("alex-phone"), "In the last 7 days you've asked 1 thing, with 1 background turn.")
        bound = hh.binding("alex-phone")
        with mock.patch.object(phone_home, "plan_page", return_value={"sections": [{"rows": [{"name": "Week", "text": "61% used"}]}]}) as plan:
            page = phone_home.panel("plan", "alex-phone", bound)
            tiles = phone_home.home("alex-phone", "alex", bound)["tiles"]
            plan.assert_not_called()
            self.assertIn("61%", json.dumps(phone_home.panel("plan", "sam-phone", hh.binding("sam-phone"))))
            self.assertIn("61%", json.dumps(phone_home.home("sam-phone", "sam", hh.binding("sam-phone"))))
        self.assertEqual(page["sections"][0]["rows"][0], {"name": "The last day", "text": "1 thing asked, 1 background turn"})
        self.assertIn("1 thing asked", json.dumps(tiles))
        self.assertNotRegex(json.dumps([page, tiles]), r"%|dollar|meter")
        for line in ("robin-phone", "jo-phone", "mac"):
            self.assertIsNone(phone_home.panel("plan", line, hh.binding(line)), line)

    def test_whose_the_plan_is_to_see(self):
        data = hh.raw()
        for d in data["lines"].values():
            d["on"] = list(hh.ITEMS)
        hh.save(data)
        self.assertEqual([line for line in (*EVERYBODY, "nobody", None) if hh.sees_plan(line)], ["sam-phone"])


class KeptAndTidied(Family):
    def test_a_searchs_log_goes_when_its_days_are_up(self):
        kept = private_logs.HOME / "logs"
        for line in ("robin-phone", "jo-phone", "alex-phone", "sam-phone"):
            web_search.note(line, "search", "otters", [], "", 0)
        self.assertTrue(web_search.kids_log("robin-phone").exists() and (kept / "searches-jo.jsonl").exists())
        self.assertFalse((kept / "searches-alex.jsonl").exists() or (kept / "searches-sam.jsonl").exists())
        web_search.tidy_logs()
        self.assertTrue(web_search.kids_log("robin-phone").exists() and (kept / "searches-jo.jsonl").exists())
        with mock.patch.object(web_search.json_state.time, "time", return_value=time.time() + 91 * 86400):
            web_search.tidy_logs()
        self.assertFalse(web_search.kids_log("robin-phone").exists() or (kept / "searches-jo.jsonl").exists())
        web_search.note("robin-phone", "search", "otters", [], "", 0)
        self.as_suggested("robin", grown_ups=["alex"], log_days=0)
        web_search.note("robin-phone", "search", "more otters", [], "", 0)
        web_search.tidy_logs()
        self.assertFalse(web_search.kids_log("robin-phone").exists())

    def test_nothing_goes_while_the_household_file_cant_be_used(self):
        web_search.note("jo-phone", "search", "otters", [], "", 0)
        hh.path().write_text("{oops")
        web_search.tidy_logs()
        self.assertTrue((private_logs.HOME / "logs" / "searches-jo.jsonl").exists())


del House, Conversation, DeskCase


if __name__ == "__main__":
    unittest.main()
