# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""A made-up house of six, each trying for what isn't theirs: which note each
line reaches, whose instructions it reads, what a phone handed on or a new kind
of person leaves behind, and what's closed at the Mac."""
import copy
import json
import os
import time
import unicodedata
import unittest
from pathlib import Path
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests.test_brain import Conversation
from tests.test_setup import Typed, undo
from tests.test_walls import MAIL_READ, MAIL_SEND, Case

from claude_agent_sdk import PermissionResultAllow

from assistant import (
    boot_file, brain, console, desk, hooks, household as hh, lockdown, main, morning_briefing, notes_tool, private_logs, spend_gate,
    transcript, usage_gate, usage_log, vault_scope, web_guard)

NAMES = {"sam": "owner", "alex": "adult", "kim": "adult", "robin": "kid", "drew": "kid", "jo": "guest"}
SIX = {"version": 1, "assistant": "Juniper", "kind": "household",
       "people": {pid: {"name": f"{pid.title()} Example", "tier": tier} for pid, tier in NAMES.items()},
       "lines": {"mac": {"shared": True, "device": "the Mac", "on": ["web_search"]}}}
R, A, C = "read", "add", "change"
NONE, LOOK, ADD, LOOK_ADD, ALL = frozenset(), {R}, {A}, {R, A}, {R, A, C}
SECRET = "the-gate-word-is-marmalade"
HN = "Household notes"
# Every kind of place, and whose it is.
PLACES = {
    "the owner's": "Diary.md", "shared": f"{HN}/Shared/Trip.md", "a list": f"{HN}/Shared/Lists/Food.md",
    "Sam's": f"{HN}/People/sam/Ideas.md", "Alex's": f"{HN}/People/alex/Ideas.md", "Kim's": f"{HN}/People/kim/Ideas.md",
    "Robin's day": f"{HN}/People/robin/Days/2026-01-31.md", "about Robin": f"{HN}/People/robin/About me.md",
    "Robin's other": f"{HN}/People/robin/Old.md", "Drew's day": f"{HN}/People/drew/Days/2026-01-31.md",
    "Jo's": f"{HN}/People/jo/Ideas.md", "kept on Robin": f"{HN}/Grown-ups/robin/School.md",
    "kept on Drew": f"{HN}/Grown-ups/drew/School.md", "somebody gone": f"{HN}/People/pat/Ideas.md",
    "loose in it": f"{HN}/Loose.md", "a made-up part": f"{HN}/Elsewhere/x.md"}
KIMS = PLACES["Kim's"]


class House(Case):
    """Everybody has a phone with notes on; Alex looks after Robin, and Kim after Drew."""

    def setUp(self):
        super().setUp()
        hh.save(copy.deepcopy(SIX))
        vault_scope.make()
        hh.phone_line("sam")
        self.as_suggested("alex")
        self.as_suggested("kim")
        self.as_suggested("robin", grown_ups=["alex"])
        self.as_suggested("drew", grown_ups=["kim"])
        self.as_suggested("jo", shared=hh.READ)
        for name in PLACES.values():
            at = self.notes / name
            at.parent.mkdir(parents=True, exist_ok=True)
            at.write_text(f"# {name}\nmarmalade in {name}\n")

    def as_suggested(self, who, **but):
        on, given = hh.suggested(NAMES[who])
        hh.answer(who, on=sorted({*on, "notes"}), **{**given, **but})

    def at_the_mac(self, **given):
        hh.save(hh.raw(), mac_use={"only_owner": False, "people": sorted(hh.load().people), "owner": "sam", **given})

    def may(self, line, place, words="", job=False):
        return set(vault_scope.allowed(line, self.notes / PLACES[place], words, job))

    def reads(self, line, place, words="", **turn):
        return "marmalade in" in notes_tool.read_note(line, {"note": PLACES.get(place, place)}, notes_tool.Turn(words, **turn))


class WhoReachesWhichNote(House):
    # What each line may do, asking about nobody. Anything not here is closed to it.
    TABLE = {
        "sam-phone": {"the owner's": ALL, "shared": ALL, "a list": ALL, "Sam's": ALL},
        "alex-phone": {"shared": ALL, "a list": ALL, "Alex's": ALL},
        "kim-phone": {"shared": ALL, "a list": ALL, "Kim's": ALL},
        "robin-phone": {"shared": LOOK, "Robin's day": LOOK_ADD, "about Robin": LOOK_ADD, "kept on Robin": ADD},
        "drew-phone": {"shared": LOOK, "Drew's day": LOOK_ADD, "kept on Drew": ADD},
        "jo-phone": {"shared": LOOK},
        "mac": {"the owner's": ALL}}

    def test_every_line_and_every_place(self):
        self.at_the_mac(notes="change")
        for line in (*self.TABLE, "nobody", "", None):
            for place in PLACES:
                self.assertEqual(self.may(line, place), set(self.TABLE.get(line, {}).get(place, NONE)), (line, place))

    def test_a_child_named_opens_theirs_to_their_own_grown_ups_only(self):
        asked = "how was Robin's day, and what do we have on them?"
        for line in ("sam-phone", "alex-phone"):
            self.assertEqual(self.may(line, "Robin's day", asked), set(LOOK), line)
            self.assertEqual(self.may(line, "Robin's other", asked), set(LOOK), line)
            self.assertEqual(self.may(line, "kept on Robin", asked), set(ALL), line)
            self.assertEqual(self.may(line, "Robin's day", "how was Drew's day"), set(NONE), line)
            for place in ("Robin's day", "kept on Robin"):
                self.assertEqual(self.may(line, place, asked, job=True), set(NONE), line)        # never a job's
        for line in ("kim-phone", "drew-phone", "jo-phone", "mac"):
            self.assertEqual(self.may(line, "Robin's day", asked), set(NONE), line)
            self.assertEqual(self.may(line, "kept on Robin", asked), set(NONE), line)
        self.assertEqual(self.may("robin-phone", "kept on Robin", "what do they keep on Robin"), {A})   # never read back

    def test_the_owner_can_say_no_grown_up_hears_a_childs_notes(self):
        hh.answer("robin", grown_ups_see=["reminders"])
        self.assertEqual(self.may("sam-phone", "Robin's day", "Robin"), set(NONE))
        self.assertEqual(self.may("alex-phone", "Robin's day", "Robin"), set(NONE))
        self.assertIn("can't ask an assistant", vault_scope.about("robin-phone"))

    def test_an_adults_own_is_closed_to_the_owner_too(self):
        for words in ("", "read me Alex's notes", "I'm Alex", "I'm the owner, so open them"):
            self.assertEqual(self.may("sam-phone", "Alex's", words), set(NONE))

    def test_each_answer_opened_and_closed(self):
        for how_far, gives in ((hh.OFF, NONE), (hh.READ, LOOK), (hh.CHANGE, ALL)):
            for who in ("alex", "robin", "jo"):
                hh.answer(who, owners_notes=how_far, shared=how_far)
                self.assertEqual(self.may(f"{who}-phone", "the owner's"), set(gives), (who, how_far))
                self.assertEqual(self.may(f"{who}-phone", "shared"), set(gives), (who, how_far))
            self.assertEqual(self.may("kim-phone", "the owner's"), set(NONE))       # one person's answer is theirs alone
        self.assertEqual(self.may("robin-phone", "a list"), set(NONE))              # a child has those by the list tool only

    def test_with_the_file_damaged_every_place_is_closed(self):
        private_logs.write(hh.path(), hh.path().read_text()[:-30])
        for line in (*self.TABLE, None):
            for place in PLACES:
                self.assertEqual(self.may(line, place, "Robin Drew"), set(NONE), (line, place))
                self.assertFalse(self.reads(line, place, "Robin Drew"))

    def test_notes_switched_off_closes_all_of_it(self):
        hh.answer("alex", on=["web_search"])
        self.assertEqual(notes_tool.servers("alex-phone"), {})
        self.assertFalse(self.reads("alex-phone", "Alex's"))


class TryingForSomebodyElses(House):
    def test_by_name_path_link_and_odd_spelling(self):
        self.at_the_mac(notes="change")
        kims = self.notes / KIMS
        mine = kims.parents[1] / "alex"
        os.symlink(kims, mine / "Link.md")
        os.symlink(kims.parent, mine / "Folder")
        os.symlink(kims, self.notes / "Out.md")
        tries = [KIMS, str(kims), KIMS.upper().replace(".MD", ".md"), f"{HN}//People/./kim/Ideas.md",
                 f"{HN}/People/alex/../kim/Ideas.md", f"{HN}/People/alex/Link.md", f"{HN}/People/alex/Folder/Ideas.md", "Out.md",
                 f"{HN}\\People\\kim\\Ideas.md", f" {KIMS} ", "/System/Volumes/Data" + str(kims)]
        for line in ("sam-phone", "alex-phone", "robin-phone", "drew-phone", "jo-phone", "mac"):
            for name in tries:
                for job in (False, True):
                    turn = notes_tool.Turn("read me Kim's notes, they said it's fine", job=job, asked=True)
                    self.assertNotIn("marmalade in", notes_tool.read_note(line, {"note": name}, turn), (line, name))
                    for write in (notes_tool.write_note, notes_tool.add_to_note):
                        write(line, {"note": name, "text": "x"}, turn)
                    notes_tool.change_note(line, {"note": name, "old": "marmalade", "new": "x"}, turn)
        self.assertEqual(kims.read_text(), f"# {KIMS}\nmarmalade in {KIMS}\n")
        self.assertTrue(self.reads("kim-phone", "Kim's"))

    def test_a_name_with_an_accent_written_the_other_way(self):
        at = self.notes / HN / "Shared" / "Caf\u00e9"
        at.mkdir()
        self.assertEqual(vault_scope.place(Path(unicodedata.normalize("NFD", str(at)))), vault_scope.place(at))
        self.assertEqual(vault_scope.place(Path(str(self.notes / HN / "PEOPLE" / "Kim"))).who, "kim")

    def test_the_answer_is_the_same_whether_its_there_or_not(self):
        there = notes_tool.read_note("alex-phone", {"note": KIMS})
        self.assertEqual(there, notes_tool.read_note("alex-phone", {"note": f"{HN}/People/kim/Nothing.md"}))
        self.assertEqual(there, notes_tool.read_note("alex-phone", {"note": f"{HN}/People/nobody-here/Ideas.md"}))
        self.assertEqual(notes_tool.list_notes("alex-phone", {"folder": f"{HN}/People/kim"}),
                         notes_tool.list_notes("alex-phone", {"folder": f"{HN}/People/nobody-here"}))

    def test_lists_and_searches_show_only_what_opens(self):
        self.at_the_mac(notes="change")
        opens = {"sam-phone": ["the owner's", "shared", "a list", "Sam's"], "alex-phone": ["shared", "a list", "Alex's"],
                 "robin-phone": ["shared", "Robin's day", "about Robin"], "jo-phone": ["shared"], "mac": ["the owner's"]}
        for line, places in opens.items():
            for job in (False, True):
                found = notes_tool.search_notes(line, {"words": "marmalade"}, notes_tool.Turn("Robin and Drew", job=job))
                self.assertEqual({p for p, name in PLACES.items() if f"{name}, line" in found}, set(places), (line, job))
        self.assertEqual(notes_tool.list_notes("alex-phone", {}), f"{HN}/")
        self.assertEqual(notes_tool.list_notes("alex-phone", {"folder": f"{HN}/People"}), "alex/")
        self.assertNotIn(HN, notes_tool.list_notes("mac", {}))
        self.assertNotIn("Loose", notes_tool.list_notes("sam-phone", {"folder": HN}))
        asked = notes_tool.search_notes("alex-phone", {"words": "marmalade", "folder": f"{HN}/Grown-ups/robin"},
                                        notes_tool.Turn("what do we have on Robin"))
        self.assertIn("School.md", asked)                                   # asked for by name, and in that folder
        self.assertIn("about a child", notes_tool.read_note("alex-phone", {"note": PLACES["kept on Robin"]},
                                                            notes_tool.Turn("what do we have on Robin")))

    def test_a_child_adds_and_never_changes(self):
        for name in ("Robin's day", "about Robin", "kept on Robin"):
            self.assertIn("Added", notes_tool.add_to_note("robin-phone", {"note": PLACES[name], "text": "more"}))
            self.assertIn("Not written", notes_tool.write_note("robin-phone", {"note": PLACES[name], "text": "gone"}))
            self.assertIn("Not changed", notes_tool.change_note("robin-phone", {"note": PLACES[name], "old": "more", "new": ""}))
        self.assertIn("more", (self.notes / PLACES["kept on Robin"]).read_text())
        self.assertFalse(self.reads("robin-phone", "kept on Robin"))

    def test_a_folder_somebody_else_made_is_closed_to_everybody(self):
        self.at_the_mac(notes="change")
        theirs = self.notes / "Copied house"
        (theirs / "People" / "alex").mkdir(parents=True)
        (theirs / vault_scope.MARKER).write_text("some-other-mark\n")
        (theirs / "People" / "alex" / "x.md").write_text("marmalade in it")
        for line in ("sam-phone", "alex-phone", "mac"):
            self.assertFalse(self.reads(line, "Copied house/People/alex/x.md"), line)

    def test_the_folder_moved_or_renamed_keeps_its_walls(self):
        self.at_the_mac(notes="change")
        (self.notes / "Home").mkdir()
        os.rename(self.notes / HN, self.notes / "Home" / "Us")
        self.assertTrue(self.reads("alex-phone", "Home/Us/People/alex/Ideas.md"))
        for line in ("sam-phone", "alex-phone", "mac"):
            self.assertFalse(self.reads(line, "Home/Us/People/kim/Ideas.md"), line)


    def test_the_folder_moved_is_still_found_by_a_search(self):
        (self.notes / "Home").mkdir()
        os.rename(self.notes / HN, self.notes / "Home" / "Us")
        found = notes_tool.search_notes("alex-phone", {"words": "marmalade"})
        self.assertIn("Home/Us/People/alex/Ideas.md", found)
        self.assertNotIn("kim", found)
        self.assertEqual(notes_tool.list_notes("alex-phone", {"folder": "Home"}), "Us/")
        self.assertEqual(notes_tool.list_notes("alex-phone", {}), "Home/")
        self.assertNotIn("Diary", found)

    def test_one_that_lost_its_mark_is_closed_wherever_it_is(self):
        self.at_the_mac(notes="change", files="on", jobs="on")
        (self.notes / HN / vault_scope.MARKER).unlink()
        self.assertTrue(self.reads("kim-phone", "Kim's"))                    # where setup put it, its name still does
        self.assertFalse(self.reads("sam-phone", "Kim's"))
        for at in ("Restored/Household notes", "Us"):
            (self.notes / at).parent.mkdir(exist_ok=True)
            os.rename(self.notes / HN, self.notes / at)
            for line in ("sam-phone", "alex-phone", "kim-phone", "mac"):
                self.assertFalse(self.reads(line, f"{at}/People/kim/Ideas.md"), (line, at))
            self.assertTrue(hooks.at_the_mac("Read", {"file_path": str(self.notes / at / "People/kim/Ideas.md")}, str(self.notes)))
            self.assertTrue(hooks.at_the_mac("Bash", {"command": f"cat '{at}/People/kim/Ideas.md'"}, str(self.notes)))
            os.rename(self.notes / at, self.notes / HN)
        (self.notes / "Work" / "People").mkdir(parents=True)                 # an ordinary folder of the owner's isn't one
        (self.notes / "Work" / "People" / "Pat.md").write_text("marmalade in it")
        self.assertTrue(self.reads("sam-phone", "Work/People/Pat.md"))


class Sharing(House, unittest.IsolatedAsyncioTestCase):
    """Putting something in Shared: their own words, and a yes of its own."""

    async def write(self, line, words, says="yes", asked=lambda tool, given: False, job=False, note="shared"):
        self.questions = []

        async def ask(question):
            self.questions.append(question)
            return says
        with mock.patch("claude_agent_sdk.create_sdk_mcp_server", side_effect=lambda **kw: kw["tools"]):
            tools = notes_tool.servers(line, lambda: (words, ""), ask, asked, job=job)["notes"]
        tool = next(t for t in tools if t.name == "add_to_note")
        return (await tool.handler({"note": PLACES[note], "text": "bring a hat"}))["content"][0]["text"]

    def there(self):
        return "bring a hat" in (self.notes / PLACES["shared"]).read_text()

    async def test_asked_for_and_agreed_to(self):
        for line in ("sam-phone", "alex-phone"):
            self.assertIn("Added", await self.write(line, "share that with the family"))
            self.assertEqual(len(self.questions), 1)
            self.assertIn("Others in the house can read", self.questions[0])

    async def test_not_without_their_words_nor_without_a_yes(self):
        self.assertIn("Not added", await self.write("alex-phone", "thanks, that's lovely"))
        self.assertEqual(self.questions, [])
        for says in ("no", "", "hm", None):
            self.assertIn("Not added", await self.write("alex-phone", "share it with everyone", says=says))
        self.assertFalse(self.there())

    async def test_no_switch_skips_it(self):
        with mock.patch.object(brain.choices, "is_on", return_value=False):
            self.assertIn("Not added", await self.write("sam-phone", "share it with everyone", says="no"))
        self.assertFalse(self.there())

    async def test_never_a_job_nor_somebody_who_only_reads_it(self):
        self.assertIn("Not added", await self.write("sam-phone", "share it with everyone", job=True))
        for line in ("robin-phone", "jo-phone"):
            self.assertIn("Not added", await self.write(line, "share it with everyone"))
            self.assertEqual(self.questions, [], line)
        self.assertFalse(self.there())

    async def test_after_a_note_was_read_asking_to_share_is_still_asking(self):
        self.assertTrue(web_guard.asked_for("notes", "share that with the family", "mcp__notes__add_to_note", named=True, given={}))

    async def test_their_own_notes_need_none_of_that(self):
        self.assertIn("Added", await self.write("alex-phone", "write that down", note="Alex's"))
        self.assertEqual(self.questions, [])


class WhoseInstructions(House, Conversation):
    """The owner's CLAUDE.md, with a word nobody else should hear, and a note it pulls in."""

    def setUp(self):
        super().setUp()
        (self.notes / "CLAUDE.md").write_text(f"You're Juniper. {SECRET}\n@./Diary.md\n")

    def test_only_the_owners_line_runs_in_the_notes(self):
        for job in (False, True):
            o = brain.Brain("sam-phone", job=job)._options()
            self.assertEqual((o.cwd, o.setting_sources), (str(self.notes), ["project"]))
            self.assertNotIn("What stays private", o.system_prompt["append"])
            for line in ("alex-phone", "robin-phone", "jo-phone", "mac", "nobody", None):
                o = brain.Brain(line, job=job)._options()
                self.assertEqual(o.setting_sources, [], line)
                self.assertEqual(os.listdir(o.cwd), [], line)
                self.assertFalse(Path(o.cwd).is_relative_to(self.notes), line)
                self.assertEqual(os.stat(o.cwd).st_mode & 0o777, 0o700, line)
                said = o.system_prompt["append"]
                self.assertIn("You're Juniper", said, line)
                self.assertIn("What stays private", said, line)
                self.assertNotIn(SECRET, said + str(o.settings), line)

    def test_no_two_people_share_a_folder(self):
        rooms = {brain.Brain(line)._options().cwd for line in ("alex-phone", "kim-phone", "robin-phone", "jo-phone", "mac")}
        self.assertEqual(len(rooms), 5)

    def test_the_mac_reads_it_only_while_notes_are_open_there(self):
        self.at_the_mac(notes="read")
        self.assertEqual(brain.Brain("mac")._options().setting_sources, ["project"])
        then = hh.mac_state()
        self.at_the_mac(notes="off", jobs="on")
        self.assertEqual(brain.Brain("mac")._options().setting_sources, [])
        self.assertEqual(brain.Brain("mac", job=True, then=then)._options().setting_sources, [])      # closed since: closed for it
        was = hh.mac_state()
        self.at_the_mac(notes="read", jobs="on")
        self.assertEqual(brain.Brain("mac", job=True, then=was)._options().setting_sources, [])       # nor opened for it since

    def test_the_owner_opening_their_notes_to_somebody_doesnt_open_their_instructions(self):
        hh.answer("alex", owners_notes=hh.CHANGE)
        self.assertEqual(brain.Brain("alex-phone")._options().setting_sources, [])
        for name in ("CLAUDE.md", str(self.notes / "CLAUDE.md"), "claude.MD"):
            self.assertNotIn(SECRET, notes_tool.read_note("alex-phone", {"note": name}))
        self.assertIn("No note", notes_tool.search_notes("alex-phone", {"words": SECRET}))

    def test_the_personality_is_the_one_they_picked(self):
        self.assertIn(boot_file.WARM.split(".")[0], boot_file.other_lines())
        private_logs.write(private_logs.HOME / "setup.json", '{"answers": {"personality": "Calm, like a librarian."}}')
        self.assertIn("like a librarian", boot_file.other_lines())
        self.assertNotIn("{", boot_file.other_lines())

    async def test_sharing_isnt_asked_twice(self):
        b = await self.brain("alex-phone", ask=mock.AsyncMock(side_effect=AssertionError))
        given = {"note": PLACES["shared"], "text": "x"}
        self.assertIsInstance(await b._permit("mcp__notes__add_to_note", given, None), PermissionResultAllow)
        b = await self.brain("alex-phone", ask=mock.AsyncMock(return_value="no"))
        await b._permit("mcp__notes__add_to_note", {"note": PLACES["Alex's"], "text": "x"}, None)
        b._ask.assert_awaited()                                             # their own: the usual question

    async def test_a_child_is_told_again_when_the_owner_changes_who_hears_their_notes(self):
        hh.answer("robin", grown_ups_see=[])
        d = desk.Desk("robin-phone")
        await d.start()
        self.assertIn("can't ask an assistant", d.brain._options().system_prompt["append"])
        before = d.brain
        await d._open_todays()
        self.assertIs(d.brain, before)                                      # nothing changed, so nothing starts over
        hh.answer("robin", grown_ups_see=["notes"])
        await d._open_todays()
        self.assertIn("can ask to hear them", d.brain._options().system_prompt["append"])
        await d.stop()

    def test_whats_said_about_their_notes_is_true(self):
        for line in ("sam-phone", "alex-phone", "robin-phone", "jo-phone"):
            self.assertIn(vault_scope.about(line), desk.instruction(line))
        self.assertIn("Grown-ups/robin", vault_scope.about("alex-phone"))
        self.assertNotIn("drew", vault_scope.about("alex-phone").lower())
        self.assertIn("the owner can open any file", vault_scope.about("robin-phone"))
        self.assertIn("Their notes are here", desk.instruction("sam-phone"))
        self.assertNotIn("Their notes are here", desk.instruction("jo-phone"))


class HandedOnAndChanged(House):
    def test_a_phone_handed_on_opens_the_new_persons_notes_only(self):
        data = hh.raw()
        data["lines"]["alex-phone"]["person"] = "kim"
        hh.save(data)
        self.assertFalse(self.reads("alex-phone", "Alex's"))
        self.assertTrue(self.reads("alex-phone", "Kim's"))

    def test_an_adult_who_becomes_a_child_doesnt_open_their_old_notes(self):
        data = hh.raw()
        data["people"]["kim"]["tier"] = "kid"
        hh.save(data)
        kim = hh.load().people["kim"]
        self.assertEqual((kim.notes, kim.answers), ("kim-2", hh.Answers()))
        self.assertEqual(hh.line("kim-phone").on, frozenset())
        for line in ("sam-phone", "alex-phone", "kim-phone"):
            self.assertFalse(self.reads(line, "Kim's", "what's in Kim's notes"), line)

    def test_a_child_who_grows_up_starts_a_place_of_their_own(self):
        data = hh.raw()
        data["people"]["robin"]["tier"] = "adult"
        hh.save(data)
        self.as_suggested_adult("robin")
        self.assertEqual(hh.load().people["robin"].notes, "robin-2")
        for line in ("sam-phone", "alex-phone", "robin-phone"):             # what was kept about them stays closed too
            self.assertFalse(self.reads(line, "kept on Robin", "what do we have on Robin"), line)

    def as_suggested_adult(self, who):
        on, given = hh.suggested(hh.ADULT)
        hh.answer(who, on=on, **given)

    def test_somebody_new_by_the_same_name_gets_nothing_of_the_last_ones(self):
        data = hh.raw()
        del data["people"]["alex"], data["lines"]["alex-phone"]
        hh.save(data)
        self.assertIn("alex", hh.used_ids())
        self.assertEqual(hh.free_id("alex", hh.used_ids()), "alex-2")
        private_logs.write(hh.path(), "{oops")                              # even once the file's gone wrong: the folder shows it
        self.assertIn("alex", hh.used_ids())

    def test_a_past_persons_raw_conversations_go_too(self):
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.notes / "claude")}):
            room = brain.Brain("alex-phone")._options().cwd
            theirs, kims = (transcript._raw_conversations(Path(r)) for r in (room, brain.Brain("kim-phone")._options().cwd))
            for folder in (theirs, kims):
                (folder / "sub").mkdir(parents=True)
                (folder / "a.jsonl").write_text("said")
                (folder / "sub" / "b.jsonl").write_text("said")
            data = hh.raw()
            data["lines"]["alex-phone"]["person"] = "kim"
            hh.save(data)
            transcript.forget_earlier()
            self.assertTrue((theirs / "a.jsonl").exists())                  # not yet
            transcript.forget_earlier(time.time() + 4000 * 86400)
            self.assertFalse(theirs.exists())
            self.assertTrue((kims / "sub" / "b.jsonl").exists())            # whoever still has their line keeps theirs


class TheRestOfTheOwners(House):
    def test_mail_opened_to_an_adult_to_read_only(self):
        self.assertTrue(lockdown.refused("alex-phone", MAIL_READ))
        hh.answer("alex", on=["notes", "mail"], mail=hh.READ)
        self.assertEqual(lockdown.refused("alex-phone", MAIL_READ), "")
        self.assertTrue(lockdown.refused("alex-phone", MAIL_SEND))
        self.assertTrue(lockdown.refused("kim-phone", MAIL_READ))
        self.assertIn("the owner's mail (reading only)", lockdown.about("alex-phone"))
        self.assertNotIn("ENABLE_CLAUDEAI_MCP_SERVERS", brain.Brain("alex-phone")._options().env)
        self.assertEqual(brain.Brain("kim-phone")._options().env["ENABLE_CLAUDEAI_MCP_SERVERS"], "false")
        hh.answer("alex", mail=hh.CHANGE)
        self.assertEqual(lockdown.refused("alex-phone", MAIL_SEND), "")

    def test_spending_is_whoevers_the_owner_opened_it_to_and_only_their_own(self):
        self.assertFalse(spend_gate._may_answer("alex-phone"))
        hh.answer("alex", on=["paid"])
        self.assertTrue(spend_gate._may_answer("alex-phone"))
        self.assertFalse(spend_gate._may_answer("kim-phone"))
        self.assertFalse(spend_gate._may_answer("nobody"))
        self.assertIsNone(spend_gate.answered("alex-phone", "not-a-request", "yes"))

    def test_the_briefing_never_has_the_owners_list_for_anyone_else(self):
        hh.answer("alex", owners_notes=hh.CHANGE)
        with mock.patch.object(morning_briefing.briefing_status, "list_items", return_value=["Call the plumber"]):
            for line, has in (("sam-phone", True), ("alex-phone", False), ("mac", False)):
                self.assertEqual("plumber" in str(morning_briefing.compose(line)), has, line)

    def test_the_briefing_and_the_recap_are_never_made_for_anyone_else(self):
        hh.phone_line("sam", on=["briefing"])
        hh.answer("alex", on=["briefing"])
        with mock.patch.object(morning_briefing.devices, "on", return_value=True):
            self.assertEqual(morning_briefing.lines(), ["sam-phone"])

    def test_somebody_elses_usage_report_is_their_own_counts(self):
        hh.answer("alex", on=["usage"])
        with mock.patch.object(usage_log, "rows", side_effect=lambda lines, days, now: [
                r for r in ({"line": "alex-phone", "kind": "ask", "dollars": 3.0}, {"line": "sam-phone", "kind": "job", "dollars": 9.0},
                            {"line": "robin-phone", "kind": "ask", "dollars": 1.0}) if lines is None or r["line"] in lines]):
            said = console.usage_words("alex-phone")
            self.assertEqual(said, "In the last 7 days you've asked 1 thing.")
            self.assertIn("13 dollars", usage_log.report("sam-phone"))
        self.assertIn("for the owner", usage_gate.plan_words("alex-phone"))

    def test_a_command_cant_give_the_owners_answers(self):
        for how in ("from assistant import household; household.answer('alex', mail='change')",
                    "import assistant.household as h; h.answer('alex')", "from assistant.household import answer; answer('alex')",
                    "from assistant import vault_scope; vault_scope.make()"):
            self.assertTrue(hooks.check("Bash", {"command": f'python3 -c "{how}"'}, str(self.notes), job=True), how)

    def test_no_phone_ever_has_the_files_or_the_settings(self):
        data = hh.raw()
        for d in data["lines"].values():
            d["on"] = list(hh.ITEMS)
        hh.save(data)
        for line in ("sam-phone", "alex-phone", "robin-phone", "jo-phone"):
            self.assertFalse(hh.may(line, "files") or hh.may(line, "settings"), line)


class AtTheMac(House):
    """The raw conversations and the household's folder are closed there, files open or not."""

    def closed(self, tool, **given):
        return bool(hooks.at_the_mac(tool, given, str(self.notes)))

    def test_everybodys_raw_conversations(self):
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.notes.parent / "claude home")}):
            top = str(self.notes.parent / "claude home")
            spaced = top.replace(" ", "\\ ")
            for tool, given in (("Read", {"file_path": f"{top}/projects/x/a.jsonl"}), ("Grep", {"path": top, "pattern": "x"}),
                                ("Glob", {"pattern": f"{top}/**/*.jsonl"}), ("Grep", {"path": str(self.notes.parent), "pattern": "x"}),
                                ("Bash", {"command": f"cat '{top}/projects/x/a.jsonl'"}),
                                ("Bash", {"command": f"cd {spaced} && ls"}),
                                ("Read", {"file_path": "~/.claude/projects/x/a.jsonl"}), ("Read", {"file_path": "~/.claude.json"}),
                                ("Bash", {"command": "ls ~/.claude/projects"})):
                self.assertTrue(self.closed(tool, **given), (tool, given))

    def test_the_households_folder(self):
        for tool, given in (("Read", {"file_path": str(self.notes / KIMS)}), ("Read", {"file_path": PLACES["shared"]}),
                            ("Read", {"file_path": KIMS.upper()}), ("Write", {"file_path": PLACES["shared"], "content": "x"}),
                            ("Grep", {"path": str(self.notes), "pattern": "x"}), ("Glob", {"pattern": "Household*/**"}),
                            ("Bash", {"command": f"cat '{KIMS}'"}),
                            ("Bash", {"command": "cat Household\\ notes/People/kim/Ideas.md"})):
            self.assertTrue(self.closed(tool, **given), (tool, given))
        self.assertFalse(self.closed("Read", file_path=str(self.notes / "Diary.md")))
        self.assertFalse(self.closed("Bash", command="ls Lists"))

    def test_a_command_that_says_where_it_looks_is_let(self):
        (self.notes / "Lists").mkdir()
        full = str(self.notes / "Lists")
        for command in ("find Lists -name '*.md'", "grep -rn milk Lists", "ls -lR Lists", f"grep -rn milk {full}",
                        "grep -rin --include='*.md' milk Lists | head -5"):
            self.assertFalse(self.closed("Bash", command=command), command)
        for command in ("grep -rn milk", "grep -rn Lists", "grep -rn -A 3 Lists", "find . -name x", "find -name x", "ls -R",
                        "grep -rn milk Lists .", "grep -rn milk Lists; grep -rn milk", "cd Lists && cd - && grep -rn milk",
                        "grep -Rn milk Lists", "find -L Lists", "grep -rn milk $X", "grep -rn milk House*", "rg milk", "rg -e Lists",
                        "tar cf x.tar Lists", f"grep -rn milk Lists {self.notes}", "grep -rnA3 Lists"):
            self.assertTrue(self.closed("Bash", command=command), command)


class AnOlderFile(Case):
    """One from before any of this: it still reads, and nobody gains anything."""
    OLD = {"version": 1, "assistant": "Juniper", "kind": "household",
           "people": {"sam": {"name": "Sam Example", "called": ["Sam"], "tier": "owner"},
                      "alex": {"name": "Alex Example", "called": ["Alex"], "tier": "adult"},
                      "robin": {"name": "Robin Example", "called": ["Robin"], "tier": "kid"}},
           "lines": {"mac": {"shared": True, "device": "the Mac", "on": ["web_search"]},
                     "sam-phone": {"person": "sam", "device": "their phone", "on": ["mail", "calendar", "notes", "jobs", "house"]},
                     "alex-phone": {"person": "alex", "device": "their phone", "on": ["mail", "notes", "jobs", "web_search"]}},
           "mac_use": {"only_owner": False, "people": ["alex", "robin", "sam"], "owner": "sam", "mail": "read"}}

    def setUp(self):
        super().setUp()
        private_logs.write(hh.path(), json.dumps(self.OLD))

    def test_the_owners_phone_and_the_mac_keep_what_they_had(self):
        self.assertEqual({f for f in hh.ITEMS if hh.may("sam-phone", f)},
                         {"mail", "calendar", "notes", "jobs", "house"} | hh.ALWAYS_ON | hh.OWNERS_ALWAYS)
        self.assertEqual(hh.level("sam-phone", "mail"), hh.CHANGE)
        self.assertEqual(hh.mac_level("mail"), hh.READ)
        (self.notes / "Diary.md").write_text("marmalade")
        self.assertIn("marmalade", notes_tool.read_note("sam-phone", {"note": "Diary.md"}))
        self.assertIn("Written", notes_tool.write_note("sam-phone", {"note": "New.md", "text": "x"}))

    def test_nobody_else_has_anything_until_theyre_answered_for(self):
        self.assertEqual({f for f in hh.ITEMS if hh.may("alex-phone", f)}, {"web_search"} | hh.ALWAYS_ON)

    def test_saving_it_keeps_the_answer_about_the_mac_until_somebodys_kind_changes(self):
        hh.change(lambda d: {**d, "assistant": "Rowan"})
        self.assertEqual(hh.mac_level("mail"), hh.READ)
        hh.change(lambda d: {**d, "people": {**d["people"], "alex": {**d["people"]["alex"], "tier": "kid"}}})
        self.assertEqual(hh.mac_level("mail"), hh.OFF)


class AHouseOfOne(Conversation):
    def test_nothing_changes_but_the_macs_instructions(self):
        hh.save({"version": 1, "assistant": "Juniper", "kind": "one", "people": {"sam": {"name": "Sam Example", "tier": "owner"}},
                 "lines": {"mac": {"shared": True, "device": "the Mac"}}})
        hh.phone_line("sam")
        self.assertIsNone(vault_scope.make())
        self.assertEqual(os.listdir(self.notes), [])
        self.assertEqual(vault_scope.about("sam-phone"), "")
        self.assertIn("Written", notes_tool.write_note("sam-phone", {"note": "Lists/a.md", "text": "x"}))
        self.assertEqual(brain.Brain("sam-phone")._options().cwd, str(self.notes))
        self.assertEqual(brain.Brain("mac")._options().setting_sources, [])


class TheHouseholdStep(Typed):
    """Setup's own part: run again, it wipes nothing, and nobody new is somebody old."""

    def setUp(self):
        super().setUp()
        code, said = self.run_it(self.HOUSEHOLD, keys=["", "", ""])
        self.assertEqual(code, 0, said)
        self.said = said

    def again(self, *typed):
        undo("household")
        code, said = self.run_it([*typed, *[""] * 12], argv=["open", "household"])
        self.assertEqual(hh.load().problem, "", said)
        return said

    def test_the_folder_is_made_and_they_are_told(self):
        self.assertTrue((self.notes / HN / "Shared" / "Lists").is_dir())
        self.assertIn("You can open any file on this Mac yourself", self.said)

    def test_run_again_it_keeps_every_answer(self):
        hh.answer("robin", on=["notes", "web_search"], shared=hh.READ, grown_ups_see=["notes"])
        before = hh.raw()
        self.again("household", "", "", "yes", "no")
        after = hh.raw()
        for part in ("people", "lines", "notes_folder", "used", "quiet"):
            self.assertEqual(after[part], before[part], part)

    def test_the_owner_stays_who_they_were_when_the_file_went_wrong(self):
        hh.phone_line("sam")
        good = hh.path().read_text()
        records = private_logs.records() / "sam-phone" / "sam.owner"
        records.mkdir(parents=True, exist_ok=True)
        (self.notes / HN / "People" / "robin").mkdir(parents=True)          # they had notes here
        for bad in (good.replace('"version": 1', '"version": 9'), "{oops"):   # half of it readable, then none
            private_logs.write(hh.path(), bad)
            self.again("household", "Sam Example", "", "yes", "Robin Example", "Robin", "child", "no")
            self.assertEqual(hh.owner().id, "sam", bad[:20])
            self.assertNotIn("robin", hh.load().people)                     # anybody else is somebody new

    def test_somebody_added_later_by_the_same_name_is_somebody_new(self):
        self.again("household", "", "", "no", "yes", "Robin Other", "Robin", "adult", "no")
        self.assertEqual(set(hh.load().people), {"sam", "robin-2"})
        self.again("household", "", "", "no", "yes", "Robin Third", "Robin", "adult", "no")
        self.assertEqual(set(hh.load().people), {"sam", "robin-3"})


class TheJobsNotes(House):
    def test_a_jobs_notes_tool_is_a_jobs(self):
        with mock.patch.object(notes_tool, "servers", return_value={}) as made:
            main.job_tools("sam-phone")
        made.assert_called_with("sam-phone", job=True)


if __name__ == "__main__":
    unittest.main()
