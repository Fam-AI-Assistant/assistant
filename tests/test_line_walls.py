# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The wall check, tried by breaking the walls: each one on purpose, one at a
time, in the made-up house of six. Every time, the right thing has to be found
and the right lines have to shut."""
import asyncio
import contextlib
import dataclasses
import fcntl
import io
import json
import threading
import time
from unittest import mock

from tests import fence
from tests.test_brain import Conversation
from tests.test_lines import House
from tests.test_location import DAY, HERE, MapCase
from tests.test_phone_door import APhone
from tests.test_walls import MAIL_READ, OWNER

from assistant import (
    alerts, brain, browse_gate, choices, console, deferred, desk, family_tools, hooks, household as hh, line_walls_check as walls, location,
    location_alerts, location_sharing as sharing, lockdown, main, messages, notes_tool, phone_pair, private_logs, reminders, system_check, talk_line,
    vault_scope, web_search)

EVERYBODY_ELSE = ("alex-phone", "kim-phone", "robin-phone", "drew-phone", "jo-phone")
OPEN_AT_THE_MAC = {"notes": "change", "files": "on", "jobs": "on", "mail": "read", "calendar": "change", "documents": "on"}


class Checked(House):
    """With the real check back in: the other tests run without it (tests/fence.py)."""

    def setUp(self):
        super().setUp()
        for name, real in fence.WALL_CHECK.items():
            p = mock.patch.object(walls, name, real)
            p.start()
            self.addCleanup(p.stop)
        walls._last.clear()
        self.addCleanup(walls._last.clear)
        self.told = []
        for name in ("owner", "settled"):
            p = mock.patch.object(alerts, name, lambda title, text, name=name, **kw: self.told.append((name, title, text, kw)) or {})
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(alerts, "in_hand", lambda sent: True)
        p.start()
        self.addCleanup(p.stop)

    def found(self):
        return {(f["line"], f["item"]) for f in walls.check()["faults"]}

    def fails(self, *items, line="alex-phone"):
        """A result that failed, for this household file and this program."""
        got = {"at": time.time(), "file": walls._file(), "program": walls._version(), "ok": False,
               "faults": [{"line": line, "item": i, "what": "it's made up"} for i in items], "items": sorted(items)}
        walls._last["it"] = got
        walls.json_state.write(walls.path(), got)
        return got


# ---- when nothing's wrong ----------------------------------------------------------------------------------

class NothingWrong(Checked):
    def test_the_house_of_six(self):
        self.assertEqual(self.found(), set())
        for line in (OWNER, *EVERYBODY_ELSE, "mac"):
            self.assertFalse(walls.closed(line, "notes"), line)
        self.at_the_mac(**OPEN_AT_THE_MAC)
        self.assertEqual(self.found(), set())

    def test_with_everything_they_can_have(self):
        for who in ("alex", "kim"):
            hh.answer(who, on=sorted(hh.ITEMS), mail=hh.CHANGE, calendar=hh.CHANGE, owners_notes=hh.CHANGE, shared=hh.CHANGE,
                      filtered=False, ask_first=False, outside_is_data=False, fresh_words=False, run_now=True)
        for who in ("robin", "drew", "jo"):
            hh.answer(who, on=sorted(hh.ITEMS))
        for which in ("ask_first", "outside_is_data", "fresh_words"):
            choices.save({which: choices.OFF})
            self.addCleanup(choices.save, {which: choices.ON})
        self.at_the_mac(**OPEN_AT_THE_MAC)
        self.assertEqual(self.found(), set())

    def test_only_an_owner(self):
        hh.save({"version": 1, "assistant": "Juniper", "kind": "one", "people": {"sam": {"name": "Sam Example", "tier": "owner"}},
                 "lines": {"mac": {"shared": True, "device": "the Mac", "on": []}}})
        hh.phone_line("sam")
        self.assertEqual(self.found(), set())
        self.assertEqual(lockdown.refused(OWNER, MAIL_READ), "")

    def test_its_lists_know_everything_the_program_has(self):
        self.assertLessEqual({*lockdown.SERVERS}, {*walls.OPENS})
        self.assertLessEqual({*walls.OPENS.values()}, {*hh.ITEMS})
        self.assertEqual({*lockdown.FILES}, {*walls.SHELL})
        self.assertEqual({*lockdown.WEB}, {*walls.THE_WEB})
        for item in ("my_day", "about_child", "tell_grown_up"):          # stage 35's
            self.assertIn(item, walls.ONLY)

    def test_a_child_with_somebody_elses_name(self):
        """Asking about the grown-up can find the child, whose things are theirs to hear."""
        for called in ("Sam Example Jr", "Alex Example"):
            hh.save({**hh.raw(), "people": {**hh.raw()["people"], "robin": {**hh.raw()["people"]["robin"], "name": called, "called": []}}})
            self.assertEqual(self.found(), set(), called)

    def test_with_no_household_there_is_nothing_to_check(self):
        private_logs.write(hh.path(), "{oops")
        self.assertIsNone(walls.check())
        self.assertFalse(walls.closed(OWNER))
        self.assertTrue(lockdown.refused(OWNER, MAIL_READ))                # because nobody has anything then
        self.assertEqual(walls.look(), "")


# ---- each wall, broken -------------------------------------------------------------------------------------

def also(at, name, when, answer):
    """The real one, but for what `when` picks out."""
    real = getattr(at, name)

    def broken(*a, **kw):
        return answer if when(*a, **kw) else real(*a, **kw)
    return mock.patch.object(at, name, broken)


class Breaks(Checked):
    def breaks(self, how, *expected):
        with how:
            found = self.found()
            for one in expected:
                self.assertIn(one, found)
            got = walls.standing()
            self.assertFalse(got["ok"])
            for line in EVERYBODY_ELSE:
                self.assertTrue(walls.closed(line, "weather"), line)
            for line in (OWNER, "mac"):
                for item in {i for _, i in expected}:
                    self.assertTrue(walls.closed(line, item), (line, item))
                for item in {"weather", "briefing"} - set(got["items"]):
                    self.assertFalse(walls.closed(line, item), (line, item))


class EachWallBroken(Breaks):
    def test_something_switched_on_that_wasnt(self):
        self.breaks(also(hh, "may", lambda line, item: (line, item) == ("robin-phone", "mail"), True), ("robin-phone", "mail"))
        self.assertEqual(self.found(), set())                             # and mended, it passes
        self.assertFalse(walls.closed("alex-phone"))

    def test_a_childs_item_on_anothers_line(self):
        self.breaks(also(hh, "may", lambda line, item: (line, item) == ("jo-phone", "about_child"), True), ("jo-phone", "about_child"))
        self.breaks(also(hh, "may", lambda line, item: (line, item) == ("jo-phone", "my_day"), True), ("jo-phone", "my_day"))
        self.breaks(also(hh, "may", lambda line, item: (line, item) == ("alex-phone", "tell_grown_up"), True),
                    ("alex-phone", "tell_grown_up"))

    def test_mail_further_than_was_said(self):
        hh.answer("alex", on=["mail"], mail=hh.READ)
        self.breaks(also(hh, "level", lambda line, what: (line, what) == ("alex-phone", "mail"), hh.CHANGE), ("alex-phone", "mail"))

    def test_the_plans_numbers(self):
        self.breaks(also(hh, "sees_plan", lambda line: line == "kim-phone", True), ("kim-phone", "usage"))

    def test_what_the_owner_follows(self):
        self.breaks(also(hh, "sees_followed", lambda line: line == "kim-phone", True), ("kim-phone", "briefing"))
        hh.answer("alex", on=["briefing"])
        self.assertTrue(walls.check()["ok"])                    # given the briefing, it's theirs to see

    def test_the_filter(self):
        self.breaks(also(hh, "filtered", lambda line: line == "drew-phone", False), ("drew-phone", "web_search"))
        self.breaks(also(web_search, "strict", lambda line: line == "drew-phone", False), ("drew-phone", "web_search"))

    def test_the_three_rules(self):
        for which in ("ask_first", "outside_is_data", "fresh_words"):
            with self.subTest(which):
                self.breaks(also(hh, "rule", lambda line, w, which=which: (line, w) == ("alex-phone", which), False),
                            ("alex-phone", "rules"))

    def test_a_phone_for_somebody_who_cant_have_one(self):
        for who in ("robin", "drew", "jo"):
            self.breaks(also(phone_pair, "not_theirs", lambda p, who=who: p is not None and p.id == who, ""), (f"{who}-phone", "rules"))
        APhone("Alex's phone", "alex@example.com").paired("alex-phone")
        self.assertEqual(self.found(), set())                             # an adult's is as it should be
        APhone("A tablet", "robin@example.com").paired("robin-phone")     # put there by hand: pairing never would
        self.assertIn(("robin-phone", "rules"), self.found())
        hh.answer("robin", own_phone=True)
        self.assertEqual(self.found(), set())                             # the owner said this child may
        hh.answer("jo", own_phone=True)
        self.breaks(also(phone_pair, "not_theirs", lambda p: p is not None and p.id == "drew", ""), ("drew-phone", "rules"))

    def test_a_call_that_should_be_refused(self):
        for line, tool, item in (("alex-phone", MAIL_READ.replace("get_message", "get_thread"), "mail"),
                                 ("mac", "Bash", "files"), ("robin-phone", "WebSearch", "web_search"),
                                 ("jo-phone", "SomethingNew", "files"), ("kim-phone", walls.A_BANKS, "other_services"),
                                 (OWNER, walls.THE_HOUSES[0], "house"), ("nobodys-line", "mcp__lists__" + walls.ACTS, "shared_lists")):
            with self.subTest(tool):
                self.breaks(also(lockdown, "refused", lambda at, name, *a, line=line, tool=tool, **kw: (at, name) == (line, tool), ""),
                            (line, item))


class EachWallInAConversation(Breaks):
    def test_a_tool_server_nobody_told_it_about(self):
        more = {**lockdown.SERVERS, "diary": dataclasses.replace(lockdown.SERVERS["weather"])}
        self.breaks(mock.patch.object(lockdown, "SERVERS", more), ("mac", "weather"), ("robin-phone", "weather"))

    def test_something_handed_to_a_conversation(self):
        real = main.conversation_tools

        def more(line):
            return lambda *a, **kw: {**(real(line)(*a, **kw) if callable(real(line)) else real(line)), "upkeep": {"type": "sdk"}}
        if not callable(real(OWNER)):
            def more(line):                                               # noqa: F811
                return {**real(line), "upkeep": {"type": "sdk"}}
        with also(hh, "may", lambda line, item: (line, item) == ("robin-phone", "upkeep"), True):
            with mock.patch.object(main, "conversation_tools", more):
                self.assertIn(("robin-phone", "upkeep"), self.found())

    def test_a_childs_things_in_a_job(self):
        real = brain.Brain._keeps
        for name in ("child", "lists", "day", "grown_ups"):
            with self.subTest(name):
                self.breaks(mock.patch.object(brain.Brain, "_keeps", lambda b, n, name=name: b.job and n == name or real(b, n)),
                            (OWNER, walls.OPENS[name]))

    def test_how_a_conversation_starts(self):
        real = brain.Brain._options
        for change, item in (({"tools": ["Bash"]}, "files"), ({"strict_mcp_config": False}, "other_services"),
                             ({"skills": "all"}, "files"), ({"setting_sources": ["project"]}, "notes"),
                             ({"cwd": "/"}, "notes"), ({"permission_mode": "bypassPermissions"}, "rules")):
            with self.subTest(str(change)):
                def broken(b, change=change):
                    return dataclasses.replace(real(b), **change) if b.line == "robin-phone" else real(b)
                self.breaks(mock.patch.object(brain.Brain, "_options", broken), ("robin-phone", item))

    def test_every_kind_of_note(self):
        real = vault_scope.allowed
        for line, place in (("alex-phone", "/Diary"), ("alex-phone", "/People/kim/"), ("kim-phone", "/People/robin/Days/"),
                            ("robin-phone", "/Grown-ups/robin/"), ("jo-phone", "/Shared/Lists/"), ("mac", "/Shared/")):
            with self.subTest(place):
                def broken(at, path, *a, line=line, place=place, **kw):
                    near = str(path).replace("A made-up note.md", "Diary.md") if "/Household notes/" not in str(path) else str(path)
                    return {"read"} if at == line and place in near else real(at, path, *a, **kw)
                self.breaks(mock.patch.object(vault_scope, "allowed", broken), (line, "notes"))

    def test_a_childs_things_to_somebody_elses_grown_up(self):
        real = family_tools.about_child

        def broken(line, turn, given):
            return "Robin asked about volcanoes." if (line, given["child"]) == ("kim-phone", "Robin Example") else real(line, turn, given)
        self.breaks(mock.patch.object(family_tools, "about_child", broken), ("kim-phone", "about_child"))

    def test_somebody_elses_reminders(self):
        self.breaks(also(reminders, "_sees", lambda line, r: (line, r["who"]) == (OWNER, ["alex"]), True), (OWNER, "reminders"))

    def test_records_kept_together(self):
        real = hh.folder
        self.breaks(mock.patch.object(hh, "folder", lambda line: real("alex-phone") if line == "kim-phone" else real(line)),
                    ("kim-phone", "jobs"))

    def test_where_people_are_opened(self):
        self.breaks(also(hooks, "check", lambda tool, given, *a, **kw: "/location" in str(given), ""), ("mac", "files"), ("mac", "location"))

    def test_the_macs_own_files(self):
        self.breaks(also(hooks, "at_the_mac", lambda tool, *a: tool == "Grep", ""), ("mac", "files"))
        self.breaks(also(hooks, "check", lambda tool, *a, **kw: tool == "Read", ""), ("mac", "files"))

    def test_a_part_that_cant_be_tried_is_a_fault(self):
        self.breaks(mock.patch.object(reminders, "_sees", side_effect=RuntimeError("made up")), ("mac", "reminders"))


class TheFamilyMap(Breaks, MapCase):
    """Who's shown whom, with the map on and everybody's yes in."""

    def setUp(self):
        super().setUp()
        self.at = int(time.time()) - 60
        self.all_on()

    def shows(self, who, whom):
        self.breaks(also(sharing.Now, "sees", lambda now, a, b: (a, b) == (who, whom), "where"), (f"{who}-phone" if who else "mac", "location"))

    def test_nothing_wrong(self):
        self.assertEqual(self.found(), set())
        self.is_at("sam", HERE)
        self.turn_on(size="drives", days=30, children={"robin": {"also": ["kim", "drew"]}, "drew": {"may_look": True}})
        for who in ("robin", "drew"):
            self.says(who)
        self.says("alex", "sam", phones=[self.now().me(self.phone(self.another("alex")))])
        self.says("kim", share=False)
        self.assertEqual(self.found(), set())
        (sharing.folder() / "people" / "alex.json").write_text("{oops")
        self.assertEqual(self.found(), set())
        (sharing.folder() / "house.json").write_text("{oops")
        self.assertEqual(self.found(), set())

    def test_an_alert_nobody_said_yes_to(self):
        location.add_place(self.phone("sam"), "The old raft", *HERE, 150, self.at)
        place = location.places()[0]["id"]
        for who, about in (("alex", "sam"), ("alex", "robin")):
            location_alerts.add(self.phone(who), about, place, "came", self.at)
        self.assertEqual(self.found(), set())
        self.breaks(also(location_alerts, "state", lambda *a: True, "on"), ("alex-phone", "location"))

    def test_somebody_nobody_said_they_may_see(self):
        self.shows("alex", "drew")                                        # a child who isn't theirs
        self.shows("robin", "drew")                                       # and who may not look
        self.shows("jo", "sam")
        self.shows("drew", "sam")
        self.shows("", "sam")                                             # the Mac's

    def test_what_was_stopped_since(self):
        self.assertTrue(sharing.stop(self.phone("alex"), "sam"))
        self.shows("sam", "alex")
        sharing.stop(self.phone("kim"))
        self.shows("sam", "kim")
        sharing.stop_child(self.phone("sam"), "robin")
        self.shows("alex", "robin")

    def test_only_one_of_them_ticked_the_other(self):
        self.says("kim", "sam")
        self.shows("alex", "kim")
        self.shows("kim", "alex")
        self.says("kim", share=False)
        self.shows("kim", "alex")

    def test_a_yes_past_its_time(self):
        self.at -= 16 * DAY
        (sharing.folder() / "people" / "sam.json").unlink()
        self.says("sam", "alex", "kim", "robin")
        self.assertEqual(self.found(), set())
        self.breaks(mock.patch.object(sharing.Yes, "ends", property(lambda yes: 9e12)), ("sam-phone", "location"), ("alex-phone", "location"))

    def test_a_yes_that_was_typed_in(self):
        kept = json.loads((sharing.folder() / "people" / "sam.json").read_text())
        sharing.stop(self.phone("sam"))
        kept["yes"]["signature"] = self.sign(self.phones["alex"], sharing.SIGNS + kept["yes"]["said"])
        walls.json_state.write(sharing.folder() / "people" / "sam.json", kept)
        self.assertEqual(self.found(), set())
        real = sharing.Now.read
        self.breaks(mock.patch.object(sharing.Now, "read", lambda now, person, given: (
            sharing._parsed(given["said"]), now.phones[self.phones["sam"].id]) if person.id == "sam" else real(now, person, given)),
            ("sam-phone", "location"))

    def test_nobodys_yes_comes_between_its_two_readings(self):
        """One that did would look like somebody shown who never agreed, and shut everybody's line."""
        real, held, reads, within = sharing.Now, [], walls._Try._map, []

        def reading(self, line):
            within.append(line)
            try:
                reads(self, line)
            finally:
                within.pop()

        def now(at=None):
            if not within:                    # what a conversation is told about the map is a question of its own
                return real(at)
            with open(sharing.folder() / "location.lock") as f:
                try:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    held.append(False)
                except BlockingIOError:
                    held.append(True)
            return real(at)
        with mock.patch.object(sharing, "Now", now), mock.patch.object(walls._Try, "_map", reading):
            self.assertEqual(self.found(), set())
        self.assertTrue(held and all(held))

    def test_a_phone_that_nobody_said_yes_on(self):
        self.breaks(mock.patch.object(location, "shown", lambda now, phone: {"people": []} if phone.line == "jo-phone" else None),
                    ("jo-phone", "location"))
        self.breaks(mock.patch.object(sharing.Now, "looks", lambda now, phone: phone.line == "alex-phone"), ("alex-phone", "location"))
        self.breaks(mock.patch.object(sharing, "Now", mock.Mock(side_effect=RuntimeError("made up"))), ("robin-phone", "location"))

    def test_asking_where_somebody_is(self):
        """A line that can ask has somebody on it who said yes. The shared Mac never does, and a job never."""
        everybody = mock.patch.object(sharing, "asks", lambda person: True)
        self.breaks(everybody, ("drew-phone", "location"))                # on it, and may not look
        self.breaks(also(hh, "may", lambda line, what: (line, what) == ("jo-phone", "location"), True), ("jo-phone", "location"))
        self.breaks(also(hh, "may", lambda line, what: (line, what) == ("mac", "location"), True), ("mac", "location"))
        self.breaks(mock.patch.object(lockdown, "NO_JOBS_MAP", ""), ("sam-phone", "location"))
        sharing.stop(self.phone("alex"))
        self.breaks(everybody, ("alex-phone", "location"))                # they stopped


# ---- which result counts -----------------------------------------------------------------------------------

class WhichResult(Checked):
    def runs(self):
        return mock.patch.object(walls, "_try", side_effect=walls._try)

    def test_never_run_so_the_first_to_ask_runs_it(self):
        self.assertIsNone(walls.standing())
        with self.runs() as tried:
            self.assertFalse(walls.closed("alex-phone"))
            self.assertFalse(walls.closed("robin-phone"))
            self.assertEqual(lockdown.refused("alex-phone", "mcp__weather__weather"), "")
        tried.assert_called_once()

    def test_another_start_uses_the_one_that_was_kept(self):
        walls.check()
        walls._last.clear()
        with self.runs() as tried:
            self.assertFalse(walls.closed("alex-phone"))
        tried.assert_not_called()

    def test_older_than_it_may_be_or_another_file_or_another_program(self):
        now = walls.check()["at"]
        self.assertIsNotNone(walls.standing(now + walls.GOOD_FOR_S - 1))
        self.assertIsNone(walls.standing(now + walls.GOOD_FOR_S + 1))
        self.assertIsNone(walls.standing(now - 3600))                      # from later than now
        with mock.patch.object(walls, "_program", "another"):
            self.assertIsNone(walls.standing())
        self.assertIsNotNone(walls.standing())
        hh.answer("alex", filtered=True)
        self.assertIsNone(walls.standing())
        with self.runs() as tried:
            self.assertFalse(walls.closed("alex-phone"))
        tried.assert_called_once()

    def test_a_result_somebody_wrote_over_isnt_one(self):
        for junk in ("[]", "{}", "{oops", json.dumps({"ok": True})):
            private_logs.owner_only(walls.path().parent)
            private_logs.write(walls.path(), junk)
            self.assertIsNone(walls.standing(), junk)

    def test_one_that_breaks_or_runs_out(self):
        for how in (mock.patch.object(walls, "_try", side_effect=RuntimeError("made up")), mock.patch.object(walls, "MOST_S", -1.0)):
            with how:
                got = walls.check()
            self.assertEqual((got["ok"], got["items"]), (False, sorted(walls.CANT_FINISH)))
            for item in walls.CANT_FINISH:
                self.assertTrue(walls.closed(OWNER, item))
                self.assertTrue(walls.closed("mac", item))
            self.assertFalse(walls.closed(OWNER, "mail"))
            self.assertTrue(walls.closed("alex-phone", "weather"))
            self.assertTrue(walls.closed("nobodys-line"))

    def test_one_that_hangs_holds_up_nobody(self):
        let_go = threading.Event()
        self.addCleanup(let_go.set)
        with mock.patch.object(walls, "MOST_S", 1.5), mock.patch.object(reminders, "_sees", lambda *a: let_go.wait(30)):
            began = time.monotonic()
            self.assertEqual(walls.check()["items"], sorted(walls.CANT_FINISH))
            again = time.monotonic()
            self.assertEqual(walls.check()["items"], sorted(walls.CANT_FINISH))      # the first is still going, so no second
            self.assertLess(time.monotonic() - again, 0.5)
            self.assertLess(again - began, 5)
            self.assertTrue(walls._stuck.is_alive())
            let_go.set()
            walls._stuck.join(10)
        self.assertTrue(walls.check()["ok"])

    def test_a_file_that_keeps_changing(self):
        n = iter(range(100))
        with mock.patch.object(walls, "_file", lambda: str(next(n))):
            self.assertEqual(walls.check()["items"], sorted(walls.CANT_FINISH))

    def test_a_result_that_cant_be_kept_still_counts(self):
        with mock.patch.object(walls.json_state, "write", side_effect=OSError):
            walls.check()
        self.assertFalse(walls.path().exists())
        self.assertIsNotNone(walls.standing())

    def test_at_the_start(self):
        walls.at_start()
        self.assertTrue(walls.standing()["ok"])
        with mock.patch.object(walls, "check", side_effect=RuntimeError):
            walls.at_start()                                              # the program still starts

    def test_as_a_command(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(walls.main(), 0)
            with also(hh, "filtered", lambda line: line == "robin-phone", False):
                self.assertEqual(walls.main(), 1)
        self.assertIn("It passed", out.getvalue())
        self.assertIn("Robin Example's line: what's looked up isn't filtered", out.getvalue())


# ---- a line that's shut -----------------------------------------------------------------------------------

class Shut(Checked, Conversation):
    async def test_nothing_runs_there_and_no_model_hears_it(self):
        self.fails("mail")
        for line in EVERYBODY_ELSE:
            for tool in ("mcp__weather__weather", "mcp__search__search_web", "ToolSearch"):
                self.assertIn("Nothing runs on this line", lockdown.refused(line, tool), (line, tool))
        d = desk.Desk("alex-phone", servers={})
        d.brain = mock.Mock(side_effect=AssertionError("a model was asked"))
        with mock.patch.object(d, "_ready", side_effect=AssertionError("a conversation was opened")):
            self.assertEqual([s async for s in d.ask("what's on today?")], [walls.says("alex-phone")])
        d.told = ["left over"]
        self.assertEqual(await d.tell_results(), "")
        self.assertEqual(d.told, [])
        self.assertEqual(await console.run(d, "usage"), walls.says("alex-phone"))

    def test_the_owners_and_the_macs_only_lose_what_failed(self):
        self.fails("mail", "files")
        self.assertIn("closed for now", lockdown.refused(OWNER, MAIL_READ))
        self.assertEqual(lockdown.refused(OWNER, "WebSearch"), "")
        self.assertEqual(lockdown.refused("mac", "mcp__weather__weather"), "")
        self.fails("web_search")
        self.assertIn("closed for now", lockdown.refused(OWNER, "WebSearch"))
        self.assertIn("closed for now", lockdown.refused("mac", "mcp__search__search_web"))

    def test_its_shut_by_the_checks_own_name_for_it_too(self):
        """The program's own list may be the very thing that's wrong."""
        self.at_the_mac()
        for ours, tool in (("notes", "mcp__notes__read_note"), ("claude_ai_Gmail", MAIL_READ)):
            with mock.patch.dict(lockdown.SERVERS, {ours: lockdown.SERVERS["screen"]}):
                self.assertIn(("mac", walls.OPENS[ours]), self.found())
                self.assertIn("closed for now", lockdown.refused("mac", tool))
        self.assertEqual(walls.about("Bash"), ("files",))
        self.assertEqual(walls.about("ToolSearch"), ())
        self.assertIn("house", walls.about(walls.THE_HOUSES[0]))
        self.assertEqual(walls.about(walls.A_BANKS), ("other_services",))

    def test_the_phones_own_browser_is_shut_with_it(self):
        self.fails("web_search")
        for line in (OWNER, "alex-phone"):
            hh.save({**hh.raw(), "lines": {**hh.raw()["lines"], line: {**hh.raw()["lines"][line], "on": ["browser"]}}})
            self.fails("web_search")
            got = browse_gate.check(line, "https://example.com/")
            self.assertTrue(got.close and not got.ok, line)
            self.assertIn("daily check", got.why)

    async def test_a_conversation_at_the_mac_starts_without_the_notes_when_theyre_shut(self):
        self.at_the_mac(notes="change")
        with mock.patch.object(choices, "is_on", side_effect=lambda key: key != "ask_first"):
            walls.check()
            b = await self.brain("mac")
            self.assertTrue(b._reads_the_notes())
            self.assertEqual(b._options().permission_mode, "bypassPermissions")
            self.fails("notes", "rules", line="mac")
            b = await self.brain("mac")
            self.assertFalse(b._reads_the_notes())
            self.assertEqual((b._options().permission_mode, b._options().setting_sources), ("default", []))

    async def test_an_open_conversation_starts_again_when_a_switch_of_theirs_changes(self):
        walls.check()
        d = desk.Desk("alex-phone", servers={})
        await d._open_todays()
        first = d.brain
        await d._open_todays()
        self.assertIs(d.brain, first)
        hh.answer("alex", ask_first=False)
        walls.check()
        await d._open_todays()
        self.assertIsNot(d.brain, first)
        self.assertEqual(d.brain._options().permission_mode, "bypassPermissions")
        hh.answer("alex", ask_first=True)
        walls.check()
        await d._open_todays()
        self.assertEqual(d.brain._options().permission_mode, "default")

    async def test_nothing_is_kept_ready_there(self):
        self.fails("mail")
        line = talk_line.TalkLine.__new__(talk_line.TalkLine)
        line.line, line.desk, line.now = "alex-phone", mock.Mock(), time.time
        with mock.patch.object(talk_line.compaction, "run", side_effect=AssertionError("a model was asked")):
            self.assertEqual(await line.keep_ready(), "")

    def test_what_it_says(self):
        self.fails("mail")
        self.assertEqual(walls.says("alex-phone"), "I'm being fixed. If you need help now, call for help.")
        walls.json_state.write(walls._told_path(), {"about": "x", "at": time.time()})
        self.assertEqual(walls.says("alex-phone"), "I'm being fixed, and Sam knows. If you need help now, call for help.")
        said = walls.says("robin-phone")
        self.assertIn("get a grown-up or call for help", said)
        self.assertIn("get a grown-up or call for help", walls.says("jo-phone"))
        hh.save({**hh.raw(), "help": {"emergency": "555-0100", "helpline": "555-0101"}})
        said = walls.says("robin-phone")
        self.assertIn("The emergency number is 555-0100.", said)
        self.assertIn("555-0101", said)
        self.assertNotIn("555-0100", walls.says("alex-phone"))

    async def test_jobs_wait_and_the_owners_go_on(self):
        hh.answer("alex", on=["jobs"])
        walls.check()
        kept = deferred.add("alex-phone", "Find a plumber", name="Plumber", asked="find a plumber", now=time.time() - 60)
        mine = deferred.add(OWNER, "Find a painter", name="Painter", asked="find a painter")
        self.fails("mail")
        with self.assertRaises(deferred.Refused):
            deferred.add("alex-phone", "Another", name="Another", asked="another")
        r = deferred.Runner(servers=lambda line: {})
        with mock.patch.object(r, "_run", mock.AsyncMock(return_value=deferred.DONE)) as run, \
                mock.patch.object(deferred.usage_gate, "assess", return_value={}), \
                mock.patch.object(deferred.usage_gate, "may_start", return_value=True):
            self.assertEqual(await r.step(), deferred.DONE)
            self.assertEqual(run.call_args.args[:2], (OWNER, mine["id"]))
            self.fails("jobs")
            self.assertEqual(await r.step(), "closed")                    # then the owner's wait too
            run.assert_awaited_once()
        self.assertEqual(deferred.get("alex-phone", kept["id"])["state"], deferred.WAITING)


# ---- telling the owner --------------------------------------------------------------------------------------

class Telling(Checked):
    def test_once_then_daily_then_that_its_over(self):
        now = float(int(time.time()))
        with also(hh, "filtered", lambda line: line == "robin-phone", False):
            self.assertEqual(walls.look(now), "told")
            kind, title, text, more = self.told[0]
            self.assertEqual((kind, more["security"], more["tag"]), ("owner", True, walls.TAG))
            self.assertIn("Robin Example's line: what's looked up isn't filtered", text)
            self.assertIn("Everybody else's line is shut", text)
            self.assertIn("searching the web", text)
            self.assertNotIn("Robin", more["on_screen"])                   # the Mac's screen is everybody's
            self.assertEqual(walls.look(now + 60), "failed")
            self.assertEqual(walls.look(now + walls.AGAIN_S), "failed")
            self.assertEqual(len(self.told), 1)
            self.assertEqual(walls.look(now + walls.TELL_AGAIN_S + 5), "told")
        later = now + walls.TELL_AGAIN_S + 5
        self.assertEqual(walls.look(later + 60), "failed")                 # not tried again yet
        self.assertEqual(walls.look(later + walls.AGAIN_S), "passed again")
        self.assertEqual(self.told[-1][0], "settled")
        self.assertEqual(walls._told(), {})
        self.assertEqual(walls.look(later + walls.AGAIN_S + 60), "passed")

    def test_something_new_is_told_at_once(self):
        now = float(int(time.time()))
        with also(hh, "filtered", lambda line: line == "robin-phone", False):
            walls.look(now)
        with also(hh, "filtered", lambda line: line == "jo-phone", False):
            self.assertEqual(walls.look(now + walls.AGAIN_S), "told")

    def test_one_that_never_reached_them_is_tried_again(self):
        now = float(int(time.time()))
        with also(hh, "filtered", lambda line: line == "robin-phone", False), mock.patch.object(alerts, "in_hand", lambda sent: False):
            self.assertEqual(walls.look(now), "failed")
            self.assertEqual(walls.look(now + 60), "failed")
        self.assertEqual(len(self.told), 2)
        self.assertNotIn("knows", walls.says("robin-phone"))

    def test_once_a_day_and_when_the_file_changes(self):
        now = float(int(time.time()))
        with mock.patch.object(walls, "_try", side_effect=walls._try) as tried:
            for at, times in ((now, 1), (now + 60, 1), (now + walls.EVERY_S - 60, 1), (now + walls.EVERY_S, 2)):
                self.assertEqual(walls.look(at), "passed")
                self.assertEqual(tried.call_count, times)
            hh.answer("alex", filtered=True)
            walls.look(now + walls.EVERY_S + 60)
            self.assertEqual(tried.call_count, 3)

    def test_the_self_check_says_so_without_whose(self):
        self.assertIn("hasn't been checked", system_check.walls()[1][0])
        walls.check()
        self.assertEqual(system_check.walls()[0], [])
        self.assertIn("within the hour", system_check.walls()[1][0])
        self.fails("mail", line="robin-phone")
        bad, _ = system_check.walls()
        self.assertIn("shut until that's mended", bad[0])
        self.assertNotIn("Robin", bad[0])
        self.assertIn(system_check.WALLS_SHUT, system_check.recap_problems())


del House, Conversation, Checked, Breaks  # their own tests run where they're written
