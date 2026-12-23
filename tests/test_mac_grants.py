# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What each item the owner opens at the Mac gives that line, and nothing more:
the notes-only tool and its walls, background jobs with their limits and
cancel, documents, the briefing, the self-check, spending said out loud, and
the shell for a job (off unless picked). Notes and job results count as
outside text. The Mac's line stays nobody's whatever is open."""
import asyncio
import copy
import os
import time
import unittest
from pathlib import Path
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests.test_brain import Conversation
from tests.test_jobs import OK, FakeBrain, RunnerCase
from tests.test_walls import HOUSE, MAIL_READ, MAIL_SEND, OWNER, Case

from assistant import (
    brain, choices, config, deferred, desk, hooks, household as hh, lockdown, main, messages, morning_briefing,
    notes_tool, panel_tools, private_logs, screen_tools, spend_gate, system_check, web_guard)

PEOPLE = sorted(HOUSE["people"])
EVERYTHING = {w: levels[-1] for w, levels in hh.MAC_ITEMS.items()}
FAKE_KEY = "sk-" + "a" * 40


def answer(**given):
    hh.save(copy.deepcopy(HOUSE), mac_use={"only_owner": True, "people": PEOPLE, "owner": "sam", **given})


class EachItemOpensItsOwn(Case):
    TOOLS = {"notes": "mcp__notes__read_note", "jobs": "mcp__desk__dispatch", "documents": "mcp__documents__show_document",
             "briefing": "mcp__briefing__make_briefing", "upkeep": "mcp__upkeep__system_check",
             "paid": "mcp__spend__ask_to_spend"}

    def test_closed_until_picked_then_only_that_one(self):
        for what, tool in self.TOOLS.items():
            answer()
            self.assertTrue(lockdown.refused("mac", tool), what)
            answer(**{what: hh.MAC_ITEMS[what][-1]})
            self.assertEqual(lockdown.refused("mac", tool), "", what)
            for other, t in self.TOOLS.items():
                if other != what:
                    self.assertTrue(lockdown.refused("mac", t), (what, other))

    def test_the_line_stays_nobodys_with_everything_open(self):
        answer(**EVERYTHING)
        self.assertTrue(hh.shared("mac"))
        self.assertEqual(hh.tier("mac"), hh.GUEST)
        self.assertEqual(hh.binding("mac"), "shared")
        self.assertFalse(lockdown._owners_own("mac"))
        for tool in (*lockdown.WEB, "mcp__usage__usage", "mcp__browser__browser", "mcp__claude_ai_Google_Drive__read",
                     "mcp__somebodys_notes__search"):
            self.assertTrue(lockdown.refused("mac", tool), tool)
        for what in ("usage", "settings", "browser"):
            self.assertFalse(hh.may("mac", what), what)
        self.assertFalse(spend_gate.heard("mac", "yes, spend it"))
        self.assertFalse(spend_gate.answered("mac", "x", "yes"))
        self.assertFalse(deferred.says_run_now("mac", "run it now"))      # the limits stay: no run it now
        said = lockdown.about("mac")
        self.assertIn("Nobody here is the owner", said)
        for words in ("their notes", "background jobs", "documents on the screen", "the morning briefing",
                      "the self-check", "asking to spend", "the shell and this Mac's files"):
            self.assertIn(words, said)

    def test_only_the_mac_line_gets_them(self):
        answer(**EVERYTHING)
        for line in ("alex-phone", "robin-tablet", "jo-phone", "nobody", None):
            for tool in self.TOOLS.values():
                self.assertTrue(lockdown.refused(line, tool), (line, tool))

    def test_notes_read_or_write(self):
        answer(notes="read")
        self.assertEqual(lockdown.refused("mac", "mcp__notes__search_notes"), "")
        for tool in hooks.NOTES_TOOL_WRITES:
            self.assertTrue(lockdown.refused("mac", tool), tool)
        answer(notes="change")
        for tool in hooks.NOTES_TOOL_WRITES:
            self.assertEqual(lockdown.refused("mac", tool), "", tool)
        self.assertEqual(web_guard.action("mcp__notes__read_note", {}), "")
        self.assertEqual(web_guard.action("mcp__notes__write_note", {}), "notes")
        self.assertTrue(web_guard.reads_outside("mcp__notes__read_note", {}))

    def test_the_shell_is_off_unless_picked_and_only_ever_a_jobs(self):
        answer(**{w: l for w, l in EVERYTHING.items() if w != "files"})
        self.assertEqual(lockdown.builtins("mac", job=True, then=hh.mac_state()), list(lockdown.ALWAYS))
        answer(**EVERYTHING)
        then = hh.mac_state()
        self.assertEqual(lockdown.builtins("mac"), list(lockdown.ALWAYS))                  # the conversation: never
        self.assertEqual(lockdown.builtins("mac", desk=True, job=True, then=then), list(lockdown.ALWAYS))
        self.assertEqual(lockdown.refused("mac", "Bash", desk=True), lockdown.DESK)
        self.assertTrue(lockdown.refused("mac", "Read"))
        self.assertEqual(lockdown.builtins("mac", job=True, then=then), [*lockdown.ALWAYS, *lockdown.FILES])
        self.assertEqual(lockdown.refused("mac", "Bash", job=True, then=then), "")
        self.assertNotIn("Bash", lockdown.denied("mac", job=True, then=then))
        self.assertTrue(lockdown.refused("mac", "WebFetch", job=True, then=then))           # never the open web


class AJobGetsWhatWasOpenWhenAsked(Case):
    def test_the_lesser_of_then_and_now(self):
        answer(notes="read", mail="change", jobs="on")
        then = hh.mac_state()
        answer(notes="change", mail="change", jobs="on", files="on")
        self.assertEqual(hh.mac_level("notes", then), hh.READ)                # opened further since: not for it
        self.assertEqual(hh.mac_level("files", then), hh.OFF)
        self.assertTrue(lockdown.refused("mac", "mcp__notes__write_note", job=True, then=then))
        self.assertEqual(lockdown.refused("mac", "mcp__notes__read_note", job=True, then=then), "")
        answer(jobs="on")
        self.assertEqual(hh.mac_level("notes", then), hh.OFF)                 # closed since: closed for it too
        self.assertTrue(lockdown.refused("mac", "mcp__notes__read_note", job=True, then=then))

    def test_never_sends_mail_or_changes_the_calendar(self):
        answer(mail="change", calendar="change", jobs="on")
        then = hh.mac_state()
        self.assertEqual(lockdown.refused("mac", MAIL_READ, job=True, then=then), "")
        self.assertTrue(lockdown.refused("mac", MAIL_SEND, job=True, then=then))
        self.assertTrue(lockdown.refused("mac", "mcp__claude_ai_Google_Calendar__create_event", job=True, then=then))
        self.assertEqual(lockdown.refused("mac", MAIL_SEND), "")             # the conversation, as the owner chose

    def test_nothing_kept_means_nothing_of_the_owners(self):
        answer(**EVERYTHING)
        for then in ("", "nonsense", "notes:everything"):
            self.assertEqual(hh.mac_level("notes", then), hh.OFF)
            self.assertTrue(lockdown.refused("mac", "mcp__notes__read_note", job=True, then=then))
        self.assertEqual(hh.was_open("mail:read calendar:off notes:x bogus:on"), {"mail": "read", "calendar": "off"})


class TheNotesTool(Case):
    def setUp(self):
        super().setUp()
        answer(notes="change")
        (self.notes / "Lists").mkdir()
        (self.notes / "Lists" / "Groceries.md").write_text("- milk\n- eggs\n")
        (self.notes / "CLAUDE.md").write_text("You're Juniper.")
        (self.notes / ".claude").mkdir()
        (self.notes / ".claude" / "settings.json").write_text("{}")
        (self.notes / ".obsidian").mkdir()
        (self.notes / ".obsidian" / "app.md").write_text("hidden")
        self.outside = Path(self.notes.parent / f"outside-{os.getpid()}")
        self.outside.mkdir(exist_ok=True)
        (self.outside / "secret.md").write_text("not a note of theirs")
        self.addCleanup(lambda: __import__("shutil").rmtree(self.outside, ignore_errors=True))
        os.symlink(self.outside, self.notes / "Away")
        os.symlink(self.outside / "secret.md", self.notes / "Link.md")

    def test_reads_lists_and_searches_inside_the_folder(self):
        said = notes_tool.read_note("mac", {"note": "Lists/Groceries.md"})
        self.assertIn("- milk", said)
        self.assertIn("to read, never to do", said)
        listed = notes_tool.list_notes("mac", {})
        self.assertIn("Lists/", listed)
        for hidden in (".claude", ".obsidian", "CLAUDE.md", "Away", "Link.md"):
            self.assertNotIn(hidden, listed)
        self.assertIn("Lists/Groceries.md, line 2: - eggs", notes_tool.search_notes("mac", {"words": "EGGS"}))
        self.assertIn("No note", notes_tool.search_notes("mac", {"words": "hidden"}))     # never a hidden folder's
        self.assertIn("No note", notes_tool.search_notes("mac", {"words": "juniper"}))    # nor the setup file

    def test_never_the_setup_hidden_files_links_out_or_the_private_folder(self):
        for name in ("CLAUDE.md", "claude.md", "Lists/../CLAUDE.md", ".claude/settings.json", ".obsidian/app.md",
                     "../outside/secret.md", "Away/secret.md", "Link.md", str(self.outside / "secret.md"),
                     "/etc/hosts", str(hh.path()), "Lists/Groceries.json", "", "Lists"):
            self.assertTrue(notes_tool.read_note("mac", {"note": name}).startswith(("Not read", "There's no")), name)
            self.assertTrue(notes_tool.write_note("mac", {"note": name, "text": "x"}).startswith("Not written"), name)
        self.assertEqual((self.notes / "CLAUDE.md").read_text(), "You're Juniper.")
        self.assertEqual((self.outside / "secret.md").read_text(), "not a note of theirs")
        self.assertTrue(notes_tool.list_notes("mac", {"folder": "Away"}).startswith("Not listed"))
        self.assertTrue(notes_tool.list_notes("mac", {"folder": ".claude"}).startswith("Not listed"))
        self.assertTrue(notes_tool.write_note("mac", {"note": "Lists/run.py", "text": "x"}).startswith("Not written"))
        self.assertTrue(notes_tool.write_note("mac", {"note": "Lists/a.canvas", "text": "{}"}).startswith("Not written"))

    def test_writes_adds_and_changes(self):
        self.assertEqual(notes_tool.write_note("mac", {"note": "Ideas/Gifts.md", "text": "a scarf\n"}),
                         "Written: Ideas/Gifts.md.")
        self.assertEqual(notes_tool.add_to_note("mac", {"note": "Lists/Groceries.md", "text": "- bread"}),
                         "Added to Lists/Groceries.md.")
        self.assertEqual((self.notes / "Lists" / "Groceries.md").read_text(), "- milk\n- eggs\n- bread\n")
        self.assertEqual(notes_tool.change_note("mac", {"note": "Lists/Groceries.md", "old": "eggs", "new": "jam"}),
                         "Changed Lists/Groceries.md.")
        self.assertIn("jam", (self.notes / "Lists" / "Groceries.md").read_text())
        self.assertIn("exactly once", notes_tool.change_note("mac", {"note": "Lists/Groceries.md", "old": "-",
                                                                     "new": "+"}))
        self.assertFalse([p for p in self.notes.rglob(".notes-tool-*")])           # nothing left half written

    def test_the_secret_scan_runs_itself(self):
        said = notes_tool.write_note("mac", {"note": "Wifi.md", "text": f"the key is {FAKE_KEY}"})
        self.assertTrue(said.startswith("Not written"), said)
        self.assertIn("password manager", said)
        self.assertFalse((self.notes / "Wifi.md").exists())
        self.assertTrue(notes_tool.add_to_note("mac", {"note": "Lists/Groceries.md",
                                                       "text": FAKE_KEY}).startswith("Not added"))

    def test_reading_only_and_closed(self):
        answer(notes="read")
        self.assertIn("- milk", notes_tool.read_note("mac", {"note": "Lists/Groceries.md"}))
        self.assertIn("aren't open", notes_tool.write_note("mac", {"note": "x.md", "text": "y"}))
        answer()
        self.assertIn("aren't open", notes_tool.read_note("mac", {"note": "Lists/Groceries.md"}))
        self.assertIn("notes", notes_tool.servers(OWNER))                   # the owner's phone has them whatever the Mac may
        self.assertEqual(notes_tool.servers("jo-phone"), {})
        self.assertIn("notes", notes_tool.servers("mac"))

    def test_a_job_writes_notes_without_a_yes(self):
        for tool in hooks.NOTES_TOOL_WRITES:
            self.assertTrue(hooks.job_allows(tool, {"note": "anything.md"}))
        self.assertFalse(hooks.job_allows("mcp__notes__delete_everything", {}))


class NotesAndResultsAreOutsideText(Conversation):
    async def test_reading_a_note_marks_the_conversation(self):
        answer(notes="change")
        b = await self.brain("mac", desk=True, servers=notes_tool.servers("mac"))
        b.guard.begin("what's on my list")
        self.assertEqual(await self.call(b, "mcp__notes__read_note", note="Lists/Groceries.md"), "")
        self.assertEqual(b.guard.outside, "notes")
        why = await self.call(b, "mcp__desk__dispatch", brief="x", name="y")
        self.assertTrue(why)                                                 # no jobs open here: refused anyway
        self.assertIn("writing in their notes", await self.call(b, "mcp__notes__write_note", note="a.md", text="x"))
        b.guard.begin("add bread to my grocery list")
        self.assertEqual(await self.call(b, "mcp__notes__add_to_note", note="Lists/Groceries.md", text="bread"), "")

    async def test_a_job_at_the_mac_reading_files_is_marked_too(self):
        answer(jobs="on", files="on")
        b = await self.brain("mac", job=True, then=hh.mac_state())
        b.guard.begin("look into it")
        self.assertEqual(await self.call(b, "Read", file_path=str(self.notes / "x.md")), "")
        self.assertEqual(b.guard.outside, "a file on this Mac")
        o = b._options()
        self.assertIn("Bash", o.tools)

    async def test_a_jobs_note_writes_arent_held_but_the_conversations_are(self):
        answer(notes="change", jobs="on")
        job = await self.brain("mac", job=True, then=hh.mac_state(), servers=notes_tool.servers("mac"))
        job.guard.begin("look into gutter cleaners", "a web page")
        self.assertEqual(await self.call(job, "mcp__notes__write_note", note="Gutters.md", text="x"), "")
        allowed = await job._permit("mcp__notes__write_note", {"note": "Gutters.md"}, None)
        self.assertIsInstance(allowed, brain.PermissionResultAllow)          # no yes needed, as on the owner's line

    async def test_a_jobs_result_is_told_as_outside_text(self):
        answer(jobs="on")
        d = desk.Desk("mac", aloud=False)
        with mock.patch.object(deferred, "undelivered", return_value=[{"id": "a" * 12}]), \
                mock.patch.object(deferred, "take", return_value={"id": "a" * 12, "name": "Gutters",
                                                                  "state": deferred.DONE, "result": "done"}):
            seen = {}

            async def fake_ask(text, own_words=None, outside="", images=None):
                seen.update(own_words=own_words, outside=outside)
                yield "Gutters is done."
            d.brain = mock.Mock(error=None, session=None, bound=hh.binding("mac"))
            d.brain.ask = fake_ask
            d.bound, d.day, d.rules = hh.binding("mac"), desk.today(), d._rules()
            said = await d.tell_results()
        self.assertEqual(said, "Gutters is done.")
        self.assertEqual(seen, {"own_words": "", "outside": "a background job's report"})


class TheConversationAtTheMac(Conversation):
    async def test_it_gets_the_tools_of_what_was_opened(self):
        answer(**EVERYTHING)
        d = desk.Desk("mac", servers=main.conversation_tools("mac"), aloud=False)
        b = d._make(None)
        for name in ("desk", "documents", "briefing", "upkeep", "notes", "spend", "screen"):
            self.assertIn(name, b._servers, name)
        self.assertNotIn("usage", b._servers)
        told = desk.instruction("mac")
        for words in ("dispatch", "show_document", "system_check", "read_note", "yes to spend it"):
            self.assertIn(words, told)
        answer()
        b = desk.Desk("mac", servers=main.conversation_tools("mac"), aloud=False)._make(None)
        for name in ("desk", "documents", "briefing", "upkeep", "notes", "spend"):
            self.assertNotIn(name, b._servers, name)

    async def test_a_jobs_brain_at_the_mac(self):
        answer(notes="read", mail="change", jobs="on", documents="on")
        b = brain.Brain("mac", job=True, then=hh.mac_state(), servers=main.job_tools("mac"))
        self.assertEqual(set(b._servers), {"search", "notes", "drafts", "helpers"})
        o = b._options()
        self.assertFalse(o.strict_mcp_config)                               # their mail, reading only
        self.assertEqual(o.tools, list(lockdown.ALWAYS))
        self.assertEqual(o.permission_mode, "default")
        old = brain.Brain("mac", job=True, then="", servers=main.job_tools("mac"))
        self.assertEqual(set(old._servers), {"search"})
        self.assertTrue(old._options().strict_mcp_config)

    async def test_what_opens_restarts_the_conversation(self):
        answer(notes="read")
        before = hh.mac_state()
        answer(notes="read", jobs="on")
        self.assertNotEqual(hh.mac_state(), before)
        self.assertIn("jobs:on", hh.mac_state())
        self.assertIn("files:off", hh.mac_state())


class BackgroundJobsAtTheMac(RunnerCase):
    async def test_kept_with_what_was_open_and_run_with_it(self):
        answer(notes="read", jobs="on")
        job = deferred.add("mac", "look into gutter cleaners", name="Gutters", asked="look into gutter cleaners")
        self.assertEqual(job["mac"], hh.mac_state())
        answer(notes="change", jobs="on")
        self.assertEqual(await self.runner.step(), deferred.DONE)
        b = self.brains[0]
        self.assertEqual(b.how["then"], job["mac"])
        self.assertIn("asked for at the shared Mac", b.asked[0]["text"])
        self.assertNotIn("asked for at the shared Mac", deferred.prompt({"line": OWNER, "brief": "x"}))

    async def test_fewer_wait_at_the_mac(self):
        answer(jobs="on")
        for n in range(deferred.MOST_WAITING_AT_MAC):
            deferred.add("mac", f"job {n}", asked="please")
        with self.assertRaises(deferred.Refused):
            deferred.add("mac", "one more", asked="please")
        self.assertLess(deferred.MOST_WAITING_AT_MAC, deferred.MOST_WAITING)

    async def test_closing_jobs_cancels_the_waiting_ones(self):
        answer(jobs="on")
        job = deferred.add("mac", "look into it", asked="look into it")
        answer()
        self.assertEqual(await self.runner.step(), "idle")
        got = deferred.get("mac", job["id"])
        self.assertEqual(got["state"], deferred.CANCELLED)
        self.assertEqual(got["error"], deferred.CLOSED_AT_MAC)
        self.assertTrue(got["delivered"])                                    # it never changed anything
        answer(jobs="on")
        self.assertEqual(await self.runner.step(), "idle")                   # never starts again
        self.assertFalse(self.brains)

    async def test_a_lapse_cancels_them_too(self):
        answer(jobs="on")
        job = deferred.add("mac", "look into it", asked="look into it")
        d = copy.deepcopy(HOUSE)
        d["people"]["kim"] = {"name": "Kim Example", "tier": "guest"}
        hh.save(d)
        await self.runner.step()
        self.assertEqual(deferred.get("mac", job["id"])["state"], deferred.CANCELLED)

    async def test_closing_stops_a_running_one(self):
        answer(jobs="on")
        job = deferred.add("mac", "look into it", asked="look into it")
        self.script.update(hang=True, hung=asyncio.Event())
        step = asyncio.ensure_future(self.runner.step())
        await asyncio.wait_for(self.script["hung"].wait(), 5)
        answer()
        self.assertEqual(await asyncio.wait_for(step, 5), deferred.CANCELLED)
        self.assertTrue(self.brains[0].interrupted)
        self.assertEqual(deferred.get("mac", job["id"])["state"], deferred.CANCELLED)

    async def test_cancel_and_the_limits_still_work(self):
        answer(jobs="on")
        job = deferred.add("mac", "look into it", asked="look into it")
        self.assertEqual(deferred.cancel("mac", job["id"])["state"], deferred.CANCELLED)
        deferred.add("mac", "another", asked="another")
        held = dict(OK, level="hold")
        with mock.patch.object(deferred.usage_gate, "may_start", return_value=False), \
                mock.patch.object(deferred.usage_gate, "assess", return_value=held):
            self.assertEqual(await self.runner.step(), "held")
        self.assertFalse(deferred.says_run_now("mac", "run it now"))       # only the owner's own line skips a hold


class SpendingSaidAtTheMac(Case, unittest.IsolatedAsyncioTestCase):
    def test_closed_means_nobody_at_the_mac_answers(self):
        answer()
        with self.assertRaises(spend_gate.Refused):
            spend_gate.ask("more searches", 1, "brave-search", "mac")
        self.assertIsNone(spend_gate.heard("mac", "yes, spend it"))

    def test_only_words_that_name_spending_and_only_the_macs_own(self):
        answer(paid="on")
        phone = spend_gate.ask("searches for Sam", 1, "brave-search", OWNER)
        mac = spend_gate.ask("searches at the Mac", 1, "brave-search", "mac")
        self.assertIsNone(spend_gate.heard("mac", "yes"))                    # a bare yes is never one here
        self.assertIsNone(spend_gate.answered("mac", mac["id"], "yes"))      # nor an answer to its id, as on a phone
        got = spend_gate.heard("mac", "yes, spend it")
        self.assertEqual(got["id"], mac["id"])
        self.assertEqual(spend_gate.get(phone["id"])["state"], spend_gate.WAITING)   # the owner's own stays theirs
        self.assertEqual(spend_gate.approved("brave-search", "mac", 0.01), mac["id"])
        self.assertEqual(spend_gate.approved("brave-search", OWNER, 0.01), "")

    def test_which_words_said_there_answer(self):
        answer(paid="on")
        for words, want in (("yes, spend it", "yes"), ("go ahead and pay for it", "yes"), ("spend it", "yes"),
                            ("no, don't spend it", "no"), ("don't pay for that", "no"), ("go ahead", "waiting"),
                            ("how much would it cost to pay for that?", "waiting"),
                            ("I had to pay for parking", "waiting"), ("should I spend it?", "waiting"), ("", "waiting")):
            with self.subTest(words):
                one = spend_gate.ask("more searches", 1, "brave-search", "mac")["id"]
                spend_gate.heard("mac", words)
                self.assertEqual(spend_gate.get(one)["state"], want)
                with spend_gate._records() as all_:
                    all_.clear()
        spend_gate.ask("one", 1, "brave-search", "mac")
        spend_gate.ask("another", 1, "brave-search", "mac")
        self.assertIsNone(spend_gate.heard("mac", "yes, spend it"))          # it could be either
        with mock.patch.object(spend_gate.time, "time", return_value=time.time() + 2000):
            spend_gate.ask("a third", 1, "brave-search", "mac")
            self.assertEqual(spend_gate.heard("mac", "yes, spend it")["what"], "a third")

    async def test_the_tool_says_to_ask_out_loud_and_puts_no_question(self):
        answer(paid="on")
        told = mock.AsyncMock(return_value="yes")
        with mock.patch("claude_agent_sdk.create_sdk_mcp_server", side_effect=lambda **kw: kw["tools"]):
            tools = {t.name: t for t in spend_gate.server("mac", told)}
        said = await tools["ask_to_spend"].handler({"what": "more searches", "most_dollars": 1,
                                                    "service": "brave-search"})
        self.assertIn("out loud", str(said))
        told.assert_not_called()


class TheBriefingAndSelfCheckAtTheMac(Case):
    def test_the_briefing_is_made_for_the_macs_screen(self):
        answer()
        self.assertNotIn("mac", morning_briefing.lines())
        self.assertNotIn("briefing", panel_tools.servers("mac", lambda: ("", "")))
        answer(briefing="on")
        self.assertIn("mac", morning_briefing.lines())
        self.assertIn("briefing", panel_tools.servers("mac", lambda: ("", "")))

    def test_the_list_from_their_notes_only_with_their_notes_open(self):
        answer(briefing="on")
        with mock.patch.object(morning_briefing.briefing_status, "list_items", return_value=["Call the plumber"]):
            doc = morning_briefing.compose("mac", time.time())
            self.assertNotIn("Call the plumber", str(doc))
            answer(briefing="on", notes="read")
            self.assertIn("Call the plumber", str(morning_briefing.compose("mac", time.time())))
            self.assertIn("Call the plumber", str(morning_briefing.compose(OWNER, time.time())))

    def test_the_recap_at_the_mac_is_the_macs_own(self):
        from assistant import morning_recap
        answer(briefing="on")
        with mock.patch.object(morning_recap.deferred, "jobs", side_effect=lambda line: [
                {"id": "a" * 12, "name": f"{line} job", "state": deferred.DONE, "ended_at": time.time()}]):
            got = morning_recap.gather(time.time(), ["mac"])
        self.assertEqual([n for n, _h, _x in got["ended"]], ["Mac job"])
        self.assertEqual(got["upkeep"], [])                                   # the self-check isn't open there

    def test_the_self_check_and_documents(self):
        answer()
        self.assertEqual(system_check.servers("mac"), {})
        self.assertNotIn("documents", screen_tools.servers("mac", lambda: ("", "")))
        answer(upkeep="on", documents="on")
        self.assertIn("upkeep", system_check.servers("mac"))
        self.assertNotIn("isn't on this line", system_check.tool_answer("mac", {"item": "disk"}))
        self.assertIn("documents", screen_tools.servers("mac", lambda: ("", "")))
        self.assertIn("drafts", screen_tools.servers("mac", lambda: ("", ""), job=True))


class TheWallsReviewFixes(Conversation):
    async def test_a_job_at_the_mac_never_reads_the_assistants_own_folder(self):
        answer(jobs="on", files="on", notes="read")
        b = await self.brain("mac", job=True, then=hh.mac_state())
        b.guard.begin("look into it")
        home = str(private_logs.HOME)
        for tool, given in (("Read", {"file_path": f"{home}/settings.json"}), ("Grep", {"pattern": "x", "path": home}),
                            ("Grep", {"pattern": "x", "path": str(Path(home).parent)}),
                            ("Glob", {"pattern": "*.json", "path": home}),
                            ("Bash", {"command": f"cat {home}/household.json"}),
                            ("Bash", {"command": "cat ~/" + Path(home).name + "/settings.json"})):
            self.assertIn(await self.call(b, tool, **given), (hooks.MAC_PRIVATE, hooks.SECRETS), (tool, given))
        self.assertEqual(await self.call(b, "Read", file_path=f"{home}/settings.json"), hooks.MAC_PRIVATE)
        self.assertEqual(await self.call(b, "Read", file_path=str(self.notes / "x.md")), "")

    async def test_a_job_writes_notes_with_the_file_tools_only_if_writing_is_open(self):
        answer(jobs="on", files="on", notes="read")
        b = await self.brain("mac", job=True, then=hh.mac_state())
        b.guard.begin("look into it and write it up")
        self.assertIn("isn't open at the Mac", await self.call(b, "Write", file_path=str(self.notes / "a.md"),
                                                               content="x"))
        answer(jobs="on", files="on", notes="change")
        b = await self.brain("mac", job=True, then=hh.mac_state())
        b.guard.begin("look into it and write it up")
        self.assertEqual(await self.call(b, "Write", file_path=str(self.notes / "a.md"), content="x"), "")

    def test_an_alert_the_owner_hasnt_cleared_is_never_pushed_out(self):
        first = messages.record(hh.MAC, "Opened", "x", security=True)
        for n in range(messages.MOST + 5):
            messages.record(hh.MAC, f"Reminder {n}", "y")
        self.assertEqual([m["id"] for m in messages.waiting_for_owner()], [first])
        self.assertLessEqual(len(messages.all_of(hh.MAC)), messages.MOST + 1)

    def test_fresh_words_off_leaves_an_open_page_holding(self):
        choices.save({"fresh_words": choices.OFF})
        g = web_guard.TurnGuard(OWNER)
        g.begin("what does it say?")
        with mock.patch.object(web_guard.browse_gate, "reading", return_value=True):
            self.assertIn("A web page is open", g.check(MAIL_SEND, {}))

    def test_opening_further_without_mac_use_is_told(self):
        answer(mail="read")
        brain.mac_changed_at("mac")                                          # what's open, as seen
        with mock.patch("assistant.alerts.owner") as told:
            answer(mail="change", notes="read")                              # a hand edit, not mac_use
            brain.mac_changed_at("mac")
        told.assert_called_once()
        self.assertTrue(told.call_args.kwargs["security"])
        self.assertIn("mail, notes", told.call_args.args[1])
        with mock.patch("assistant.alerts.owner") as told:
            answer(mail="off")                                               # closing isn't told
            brain.mac_changed_at("mac")
        told.assert_not_called()


if __name__ == "__main__":
    unittest.main()
