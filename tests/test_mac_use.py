# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""How the owner wants their Mac handled: asked at the keyboard, never assumed,
item by item, and what each answer opens at the Mac (only the items whose grant
is built, never the owner's whole line), on a Mac others use too if the owner
says so."""
import copy
import io
import os
import unittest
import time
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests.test_brain import Claude, Conversation
from tests.test_walls import EVENT, HOUSE, MAIL_READ, MAIL_SEND, OWNER, Case

from assistant import (
    alerts, brain, deferred, flight_recorder, hooks, household as hh, lockdown, mac_use, messages, private_logs, spend_gate,
    system_check, transcript)

PEOPLE = sorted(HOUSE["people"])
CAL_READ = "mcp__claude_ai_Google_Calendar__list_events"
NEVER_AT_THE_MAC = (*lockdown.FILES, *lockdown.WEB, "mcp__somebodys_notes__search", "mcp__claude_ai_Google_Drive__read",
                    "mcp__spend__ask_to_spend", "mcp__desk__dispatch", "mcp__usage__usage", "mcp__upkeep__system_check",
                    "mcp__browser__browser", "mcp__documents__put_up", "mcp__briefing__make_briefing")


def answer(**given):
    hh.save(copy.deepcopy(HOUSE), mac_use={"only_owner": True, "people": PEOPLE, "owner": "sam", **given})


class WhatEachAnswerOpens(Case):
    def test_unanswered_keeps_everything_private_closed(self):
        self.assertFalse(hh.mac_answered())
        for tool in (MAIL_READ, MAIL_SEND, CAL_READ, EVENT, *NEVER_AT_THE_MAC):
            self.assertTrue(lockdown.refused("mac", tool), tool)
        self.assertNotIn("One exception", lockdown.about("mac"))

    def test_reading_only(self):
        answer(mail="read", calendar="off")
        self.assertEqual(lockdown.refused("mac", MAIL_READ), "")
        self.assertEqual(lockdown.refused("mac", "mcp__claude_ai_Gmail__search_threads"), "")
        for tool in (MAIL_SEND, "mcp__claude_ai_Gmail__create_draft", "mcp__claude_ai_Gmail__trash_thread", CAL_READ, EVENT):
            self.assertTrue(lockdown.refused("mac", tool), tool)
        self.assertIn("their mail (reading only)", lockdown.about("mac"))
        self.assertNotIn("calendar", lockdown.about("mac"))
        self.assertNotIn("mcp__claude_ai_Gmail", lockdown.denied("mac"))
        self.assertIn("mcp__claude_ai_Google_Calendar", lockdown.denied("mac"))

    def test_reading_and_changing(self):
        answer(mail="change", calendar="change")
        for tool in (MAIL_READ, MAIL_SEND, CAL_READ, EVENT):
            self.assertEqual(lockdown.refused("mac", tool), "", tool)
        self.assertIn("their mail and their calendar can be reached here", lockdown.about("mac"))

    def test_it_never_opens_anything_else_or_makes_the_mac_the_owners(self):
        answer(mail="change", calendar="change")
        for tool in NEVER_AT_THE_MAC:
            self.assertTrue(lockdown.refused("mac", tool), tool)
            self.assertTrue(lockdown.refused("mac", tool, desk=True), tool)
        self.assertEqual(lockdown.builtins("mac"), list(lockdown.ALWAYS))
        self.assertTrue(hh.shared("mac"))
        self.assertEqual(hh.tier("mac"), hh.GUEST)
        self.assertEqual(hh.binding("mac"), "shared")
        self.assertFalse(lockdown._owners_own("mac"))
        self.assertIn("Nobody here is the owner", lockdown.about("mac"))
        for what in ("notes", "files", "jobs", "settings", "paid", "usage", "upkeep", "documents", "briefing", "browser"):
            self.assertFalse(hh.may("mac", what), what)

    def test_only_the_mac_and_only_the_two(self):
        answer(mail="change", calendar="change")
        for line in ("alex-phone", "robin-tablet", "jo-phone", "nobody", "", None):
            for tool in (MAIL_READ, MAIL_SEND, CAL_READ, EVENT):
                self.assertTrue(lockdown.refused(line, tool), (line, tool))
            self.assertFalse(hh.may(line, "mail"))
        self.assertEqual(lockdown.refused(OWNER, MAIL_SEND), "")

    def test_on_a_mac_others_use_the_owner_still_decides(self):
        answer(only_owner=False)
        self.assertTrue(hh.mac_answered())
        for tool in (MAIL_READ, CAL_READ):
            self.assertTrue(lockdown.refused("mac", tool), tool)        # nothing picked, so closed
        answer(only_owner=False, mail="read", calendar="off")
        self.assertEqual(lockdown.refused("mac", MAIL_READ), "")
        for tool in (MAIL_SEND, CAL_READ, *NEVER_AT_THE_MAC):
            self.assertTrue(lockdown.refused("mac", tool), tool)
        self.assertTrue(hh.shared("mac"))
        self.assertEqual(hh.binding("mac"), "shared")

    def test_every_item_is_built_and_opens_only_what_its_answer_says(self):
        self.assertEqual(set(hh.AT_THE_MAC), set(hh.MAC_ITEMS))
        self.assertEqual(set(hh.CONNECTED), {"mail", "calendar"})
        answer(mail="change", calendar="change")
        for what in set(hh.MAC_ITEMS) - {"mail", "calendar"}:
            self.assertEqual(hh.mac_level(what), hh.OFF, what)          # not picked, so closed
            self.assertFalse(hh.may("mac", what), what)

    def test_each_item_takes_only_its_own_levels(self):
        answer(mail="on", calendar="sending")
        self.assertEqual((hh.mac_level("mail"), hh.mac_level("calendar")), (hh.OFF, hh.OFF))
        self.assertEqual(set(hh.MAC_ITEMS), set(mac_use.MENU))
        self.assertTrue(set(hh.AT_THE_MAC) <= set(hh.MAC_ITEMS))
        self.assertNotIn("settings", hh.MAC_ITEMS)                        # changed at the keyboard only

    def test_a_new_person_puts_it_back_to_closed(self):
        answer(mail="change", calendar="read")
        d = copy.deepcopy(HOUSE)
        d["people"]["kim"] = {"name": "Kim Example", "tier": "guest"}
        hh.save(d)
        self.assertFalse(hh.mac_answered())
        self.assertTrue(lockdown.refused("mac", MAIL_READ))
        del d["people"]["jo"], d["lines"]["jo-phone"], d["people"]["kim"]
        hh.save(d)
        self.assertTrue(lockdown.refused("mac", MAIL_READ))

    def test_anything_that_doesnt_make_sense_is_closed(self):
        for bad in ("yes", ["mail"], {"only_owner": "true", "people": PEOPLE, "mail": "read"},
                    {"only_owner": True, "people": PEOPLE, "mail": "everything"},
                    {"only_owner": True, "people": PEOPLE[::-1], "mail": "read"},
                    {"only_owner": True, "mail": "read"},
                    {"only_owner": True, "people": PEOPLE, "mail": "read"},
                    {"only_owner": True, "people": PEOPLE, "owner": "alex", "mail": "read"}):
            hh.save(copy.deepcopy(HOUSE), mac_use=bad)
            self.assertEqual(hh.mac_level("mail"), hh.OFF, bad)
            self.assertTrue(lockdown.refused("mac", MAIL_READ), bad)
            self.assertEqual(lockdown.refused(OWNER, MAIL_READ), "")     # the rest of the file still works

    def test_a_new_owner_hasnt_answered(self):
        answer(mail="change", calendar="change")
        d = copy.deepcopy(HOUSE)
        d["people"]["sam"]["tier"], d["people"]["alex"]["tier"] = "adult", "owner"
        hh.save(d)
        self.assertFalse(hh.mac_answered())
        self.assertTrue(lockdown.refused("mac", MAIL_READ))

    def test_nothing_else_that_saves_the_file_can_open_it(self):
        d = copy.deepcopy(HOUSE)
        d["mac_use"] = {"only_owner": True, "people": PEOPLE, "owner": "sam", "mail": "change", "calendar": "change"}
        hh.save(d)
        self.assertFalse(hh.mac_answered())
        self.assertTrue(lockdown.refused("mac", MAIL_SEND))
        answer(mail="read", calendar="off")
        d["mac_use"]["mail"] = "change"
        hh.save(d)                                                # keeps what's on disk, never what it was handed
        self.assertEqual(hh.mac_level("mail"), hh.READ)
        private_logs.write(hh.path(), "{oops")
        hh.save(copy.deepcopy(HOUSE))                             # a broken file had no answer to keep
        self.assertFalse(hh.mac_answered())

    def test_owner_line_checks_elsewhere_still_say_no_for_the_mac(self):
        answer(mail="change", calendar="change")
        self.assertIsNone(spend_gate.heard("mac", "yes, spend it"))
        self.assertFalse(deferred.says_run_now("mac", "run it now"))
        self.assertTrue(deferred.says_run_now(OWNER, "run it now"))
        with mock.patch.object(flight_recorder.json_state, "read_log", return_value=[]) as read:
            flight_recorder.recent("mac")
        self.assertEqual(read.call_count, 1)                      # only its own events, never the house's


class TheConversationAtTheMac(Conversation):
    async def test_connectors_load_only_when_the_owner_opened_something(self):
        o = brain.Brain("mac")._options()
        self.assertTrue(o.strict_mcp_config)
        self.assertEqual(o.env["ENABLE_CLAUDEAI_MCP_SERVERS"], "false")
        answer(mail="read", calendar="off")
        o = brain.Brain("mac")._options()
        self.assertFalse(o.strict_mcp_config)
        self.assertNotIn("ENABLE_CLAUDEAI_MCP_SERVERS", o.env)
        # Still nobody's line: no skills, never the owner's bypass, no shell or files, the address hidden.
        self.assertEqual(o.skills, [])
        self.assertEqual(o.permission_mode, "default")
        self.assertEqual(o.tools, list(lockdown.ALWAYS))
        self.assertFalse(brain.Brain("mac")._owners())
        answer(only_owner=False)
        self.assertTrue(brain.Brain("mac")._options().strict_mcp_config)

    async def test_a_server_using_one_of_our_names_isnt_ours(self):
        answer(mail="read", calendar="off")
        b = await self.brain("mac")
        self.assertEqual(await self.call(b, "mcp__weather__forecast"), brain.NOT_OURS)
        self.assertEqual(await self.call(b, "mcp__search__search_web"), brain.NOT_OURS)
        self.assertEqual(await self.call(b, MAIL_READ), "")

    async def test_closing_it_starts_a_new_conversation_with_nothing_from_before(self):
        p = mock.patch.dict(brain.CFG, {"resume_last_session": True})
        p.start()
        self.addCleanup(p.stop)
        answer(mail="read", calendar="off")
        b = await self.brain("mac")
        b.session = "11111111-2222-3333-4444-555555555555"
        b._ended()
        self.assertEqual(brain.last_session("mac"), b.session)
        brain.json_state.write(hh.folder("mac") / "mac-open.json", {"state": hh.mac_state(), "since": 0})
        transcript.append("mac", False, "what was in that email")
        transcript.append("mac", True, "it was about the appointment")
        self.assertIn("appointment", transcript.catch_up("mac", since=brain.mac_changed_at("mac")))
        first = Claude.made[-1]
        answer(only_owner=False)
        self.assertIsNone(brain.last_session("mac"))              # never carried on once it's closed
        await self.say(b, "hello")
        self.assertFalse(first.open)
        self.assertIsNot(Claude.made[-1], first)
        self.assertTrue(Claude.made[-1].options.strict_mcp_config)
        self.assertNotIn("appointment", str(Claude.made[-1].said))
        self.assertGreater(brain.mac_changed_at("mac"), time.time() - 60)

    async def test_its_hook_follows_the_answer(self):
        answer(mail="read", calendar="off")
        b = await self.brain("mac")
        self.assertEqual(await self.call(b, MAIL_READ), "")
        self.assertTrue(await self.call(b, MAIL_SEND))
        self.assertTrue(await self.call(b, "mcp__claude_ai_Google_Drive__search"))
        self.assertTrue(await self.call(b, "Bash", command="ls"))
        self.assertIsNotNone(b._hide)


class OnlyTheOwnerAtTheKeyboard(Case):
    def run_it(self, argv, typed=(), tty=True, claude=False):
        out = io.StringIO()
        env = {k: v for k, v in os.environ.items() if k not in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")}
        with mock.patch("sys.stdin") as stdin, mock.patch("sys.stdout", out), \
                mock.patch.dict(os.environ, {**env, **({"CLAUDECODE": "1"} if claude else {})}, clear=True), \
                mock.patch("builtins.input", side_effect=[*typed, EOFError()]) as asked, \
                mock.patch.object(mac_use.alerts, "owner") as told:
            stdin.isatty.return_value = tty
            out.isatty = lambda: tty
            code = mac_use.main(argv)
        return code, out.getvalue() + "".join(c.args[0] for c in asked.call_args_list), told

    def test_never_from_a_conversation_or_a_job(self):
        for cmd in ("python -m assistant.mac_use close", "cd ~/x && python3 -m assistant.mac_use",
                    "uv run python -m assistant.MAC_USE ask", "python -c 'import assistant.mac_use'"):
            self.assertEqual(hooks.check("Bash", {"command": cmd}, str(self.notes)), hooks.MAC_USE, cmd)
            self.assertEqual(hooks.check("Bash", {"command": cmd}, str(self.notes), job=True), hooks.MAC_USE, cmd)
            self.assertNotEqual(hooks.check("Bash", {"command": cmd}, str(self.notes), typed=True), hooks.MAC_USE)

    def test_not_in_a_terminal_or_from_claude_code_changes_nothing(self):
        before = hh.path().read_text()
        for argv in ([], ["ask"], ["close"]):
            for how in ({"tty": False}, {"claude": True}):
                code, said, _ = self.run_it(argv, ["no", "change", "change"], **how)
                self.assertEqual(code, 1)
                self.assertIn("only runs in a Terminal window", said)
        self.assertEqual(hh.path().read_text(), before)

    def test_only_me_then_choices(self):
        code, said, told = self.run_it([], ["no", "yes", "read", "changing", *[""] * 8])
        self.assertEqual(code, 0)
        self.assertIn("Alex Example", said)                       # the others listed are named before it's believed
        self.assertEqual(hh.mac_level("mail"), hh.READ)
        self.assertEqual(hh.mac_level("calendar"), hh.CHANGE)
        self.assertIn("whoever is at the Mac can answer", said)
        self.assertIn("We recommend: up to you", said)                  # each item's card, then the pick
        self.assertIn("The risk: Anyone at the Mac can ask it to read your mail", said)
        self.assertNotIn("Not offered here yet", said)                   # every item is asked now
        self.assertIn("The shell and the Mac's files here: on or closed?", said)
        self.assertEqual(hh.mac_level("files"), hh.OFF)                    # Return leaves the shell closed
        told.assert_called_once()
        self.assertIn("mail and calendar were opened", told.call_args[0][1])

    def test_others_use_it_and_it_stays_closed_as_recommended(self):
        code, said, told = self.run_it([], ["yes", "", ""])
        self.assertEqual(code, 0)
        self.assertTrue(hh.mac_answered())
        self.assertEqual((hh.mac_level("mail"), hh.mac_level("calendar")), (hh.OFF, hh.OFF))
        self.assertIn("we recommend keeping everything private to you closed here", said)
        self.assertNotIn("Your mail here:", said)
        told.assert_not_called()

    def test_others_use_it_and_the_owner_opens_one_anyway(self):
        code, said, told = self.run_it([], ["yes", "no", "read", "", *[""] * 8])
        self.assertEqual(code, 0)
        self.assertEqual((hh.mac_level("mail"), hh.mac_level("calendar")), (hh.READ, hh.OFF))
        self.assertIn("children included", said)                         # the stronger warning, on each item
        self.assertIn("We recommend: closed, since others use this Mac", said)
        self.assertFalse(hh.load().mac_use["only_owner"])
        told.assert_called_once()
        self.assertTrue(told.call_args.kwargs["security"])

    def test_return_leaves_an_item_closed(self):
        code, _, told = self.run_it([], ["no", "yes", "", "", *[""] * 8])
        self.assertEqual(code, 0)
        self.assertTrue(hh.mac_answered())
        self.assertEqual((hh.mac_level("mail"), hh.mac_level("calendar")), (hh.OFF, hh.OFF))
        told.assert_not_called()

    def test_return_keeps_what_was_opened_before(self):
        answer(mail="change", calendar="read", jobs="on")
        was = hh.mac_state()
        code, said, told = self.run_it([], [""] * 12)
        self.assertEqual(code, 0, said)
        self.assertEqual(hh.mac_state(), was)
        self.assertTrue(hh.load().mac_use["only_owner"])
        self.assertIn("Return keeps it as it is, reading and sending", said)
        self.assertIn("Return keeps it as it is, on", said)
        self.assertIn("Return leaves it closed", said)                  # the ones never opened
        told.assert_not_called()
        self.run_it([], ["", "", "closed", *[""] * 9])                  # one closed by typing it
        self.assertEqual((hh.mac_level("mail"), hh.mac_level("calendar"), hh.mac_level("jobs")),
                         (hh.OFF, hh.READ, hh.ON))

    def test_return_keeps_it_on_a_mac_others_use_too(self):
        answer(only_owner=False, mail="read")
        was = hh.mac_state()
        code, said, told = self.run_it([], [""] * 12)
        self.assertEqual(code, 0, said)
        self.assertEqual(hh.mac_state(), was)
        self.assertFalse(hh.load().mac_use["only_owner"])
        self.assertIn("Open here now: your mail (reading only).", said)
        told.assert_not_called()
        self.run_it([], ["", "yes", ""])
        self.assertEqual(hh.mac_level("mail"), hh.OFF)

    def test_others_using_it_now_takes_a_typed_answer_about_what_was_open(self):
        answer(mail="read")
        code, said, _ = self.run_it([], ["yes", ""])                    # Return alone isn't an answer here
        self.assertEqual(code, 1)
        self.assertIn("Type yes or no.", said)
        self.assertEqual(hh.mac_level("mail"), hh.READ)                  # stopped, so nothing changed
        self.run_it([], ["yes", "yes", ""])
        self.assertEqual(hh.mac_level("mail"), hh.OFF)
        self.assertFalse(hh.load().mac_use["only_owner"])

    def test_not_sure_about_the_others_listed_means_others(self):
        self.run_it([], ["no", "no", "", ""])
        self.assertEqual(hh.mac_level("mail"), hh.OFF)
        self.assertFalse(hh.load().mac_use["only_owner"])

    def test_asks_again_until_it_understands_and_stopping_changes_nothing(self):
        before = hh.path().read_text()
        code, said, _ = self.run_it([], ["maybe", "no", "yes", "everything"])
        self.assertEqual(code, 1)
        self.assertIn("Type one of", said)
        self.assertIn("Nothing changed", said)
        self.assertEqual(hh.path().read_text(), before)

    def test_close_mends_what_it_can_and_says_when_it_cant(self):
        answer(mail="change", calendar="change")
        hh.path().chmod(0o644)                                    # a problem the file can still be read through
        self.assertTrue(hh.load().problem)
        code, said, _ = self.run_it(["close"])
        self.assertEqual(code, 0)
        self.assertFalse(hh.load().problem)
        self.assertEqual(hh.mac_level("mail"), hh.OFF)
        private_logs.write(hh.path(), "{oops")
        code, said, _ = self.run_it(["close"])
        self.assertEqual(code, 1)
        self.assertIn("run close again", said)

    def test_putting_back_a_lapsed_answer_is_told(self):
        answer(mail="change", calendar="off")
        d = copy.deepcopy(HOUSE)
        del d["people"]["jo"], d["lines"]["jo-phone"]
        hh.save(d)
        self.assertEqual(hh.mac_level("mail"), hh.OFF)
        code, _, told = self.run_it([], ["no", "yes", "sending", "closed", *[""] * 8])
        self.assertEqual(code, 0)
        self.assertEqual(hh.mac_level("mail"), hh.CHANGE)
        told.assert_called_once()
        self.assertTrue(told.call_args.kwargs["security"])

    def test_close_and_show(self):
        answer(mail="change", calendar="change")
        code, said, told = self.run_it(["close"])
        self.assertEqual(code, 0)
        told.assert_not_called()
        self.assertEqual((hh.mac_level("mail"), hh.mac_level("calendar")), (hh.OFF, hh.OFF))
        code, said, _ = self.run_it(["show"], tty=False)
        self.assertEqual(code, 0)
        self.assertIn("others use this Mac", said)

    def test_show_says_what_each_choice_opens(self):
        self.assertIn("Not answered yet", " ".join(mac_use.describe()))
        answer(mail="read", calendar="change")
        said = " ".join(mac_use.describe())
        self.assertIn("reading only", said)
        self.assertIn("ask it to change events", said)
        self.assertNotIn("Not offered here yet", said)
        self.assertIn("Your notes: closed here.", said)
        self.assertIn("The shell and the Mac's files: closed here.", said)

    def test_the_self_check_says_whether_its_answered(self):
        self.assertIn("not answered yet", " ".join(system_check.setup()[1]))
        answer(mail="read")
        self.assertIn("answered by the owner", " ".join(system_check.setup()[1]))


class ClearingAlertsAtTheKeyboard(OnlyTheOwnerAtTheKeyboard):
    def test_none_waiting(self):
        code, said, _ = self.run_it(["alerts"])
        self.assertEqual(code, 0)
        self.assertIn("No security alerts waiting", said)

    def test_seen_then_cleared_on_a_yes_only(self):
        first = messages.record(hh.MAC, "Your Mac settings changed", "Your notes were opened further.", security=True)
        messages.record(hh.MAC, "Just a note", "nothing", security=False)
        code, said, _ = self.run_it(["alerts"], ["", ])
        self.assertIn("Your notes were opened further.", said)
        self.assertIn("Left as they are.", said)
        self.assertEqual([m["id"] for m in messages.waiting_for_owner()], [first])
        messages.set_read(hh.MAC, None)                                    # closing it on the screen isn't clearing
        self.assertEqual(len(messages.waiting_for_owner()), 1)
        code, said, _ = self.run_it(["alerts"], ["yes"])
        self.assertEqual(code, 0)
        self.assertIn("Cleared 1.", said)
        self.assertEqual(messages.waiting_for_owner(), [])
        self.assertTrue(messages.get(hh.MAC, first)["cleared"])

    def test_with_no_phone_or_email_the_owners_list_says_all_of_it(self):
        whole, screen = "Front door was unlocked from the Mac at 1:17 PM.", "Something in the house was used."
        with mock.patch.object(alerts, "notify", return_value=True) as shown:
            alerts.owner("Your house", whole, security=True, on_screen=screen)
        self.assertEqual(shown.call_args.args[1], screen)
        entry = messages.all_of(hh.MAC)[0]
        self.assertEqual(entry["body"], screen)                            # what a screen or a conversation reads
        self.assertNotIn(whole, repr([entry, messages.get(hh.MAC, entry["id"]), messages.waiting_for_owner()]))
        self.assertIn(whole, self.run_it(["alerts"], ["yes"])[1])
        self.assertNotIn(whole, messages.path(hh.MAC).read_text())      # cleared, it isn't kept
        with mock.patch.object(alerts, "notify", return_value=True), \
                mock.patch.object(alerts, "owners_phone_lines", return_value=["wren-phone"]):
            alerts.owner("Your house", whole, security=True, on_screen=screen)
        self.assertNotIn(whole, self.run_it(["alerts"], [""])[1])          # their phone has it

    def test_only_at_the_keyboard(self):
        messages.record(hh.MAC, "Odd", "x", security=True)
        for how in ({"tty": False}, {"claude": True}):
            code, said, _ = self.run_it(["alerts"], ["yes"], **how)
            self.assertEqual(code, 1)
        self.assertEqual(len(messages.waiting_for_owner()), 1)
        for cmd in ("python -m assistant.mac_use alerts", "python -c 'from assistant import messages; "
                    "messages.clear_for_owner([])'",
                    "python -c 'from assistant import messages; messages.seen_by_owner(\"mac\", [], \"\")'",
                    "python -c 'from assistant import messages as m; m._clear(\"mac\", bool)'",
                    "python -c 'import assistant.phone_feed as p; p._seen(None)'",
                    "python -c 'from assistant import alert_outbox as o; o.withdraw(\"disk\")'",
                    "python -c 'from assistant import alerts; alerts.alert_outbox.withdraw(\"disk\")'",
                    "python -c 'from assistant import (\n reminders,\n phone_feed)'"):
            got = hooks.check("Bash", {"command": cmd}, str(self.notes))
            self.assertTrue(got, cmd)
        self.assertFalse(hooks.check("Bash", {"command": "echo it is all clear"}, str(self.notes)))


if __name__ == "__main__":
    unittest.main()
