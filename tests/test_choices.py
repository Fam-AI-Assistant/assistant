# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The owner's other choices: our recommendation until they answer, kept apart
from the household file, changed only at the keyboard, and clean language told
to every conversation whatever the personality says."""
import copy
import io
import os
import unittest
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests.test_brain import Conversation
from tests.test_walls import HOUSE, MAIL_SEND, OWNER, Case

from assistant import (
    boot_file, brain, choices, config, hooks, household as hh, private_logs, system_check, web_guard)


class WhatsChosen(Case):
    def test_unanswered_is_our_recommendation(self):
        self.assertFalse(choices.path().exists())
        self.assertEqual(choices.get("clean_language"), choices.ON)
        self.assertFalse(choices.answered("clean_language"))
        self.assertEqual(choices.words(), choices.CLEAN)
        self.assertEqual(choices.problem(), "")
        self.assertIn("our recommendation; not answered yet", " ".join(choices.describe()))

    def test_the_owners_answer_holds(self):
        choices.save({"clean_language": choices.OFF})
        self.assertEqual(choices.get("clean_language"), choices.OFF)
        self.assertTrue(choices.answered("clean_language"))
        self.assertEqual(choices.words(), "")
        self.assertTrue(private_logs.is_private(choices.path()))
        self.assertIn("Clean language: off", choices.describe())

    def test_a_file_that_cant_be_used_is_our_recommendation_and_the_self_check_says_so(self):
        for bad in ("{oops", '{"version": 1, "choices": {"clean_language": "maybe"}}', '{"version": 9}', "[]"):
            private_logs.write(choices.path(), bad)
            self.assertEqual(choices.get("clean_language"), choices.ON, bad)
        private_logs.write(choices.path(), '{"version": 1, "choices": {"clean_language": "off"}}')
        choices.path().chmod(0o644)                                       # someone else could have written it
        self.assertEqual(choices.get("clean_language"), choices.ON)
        self.assertIn("other accounts", choices.problem())
        self.assertIn("choices file can't be used", " ".join(system_check.setup()[0]))

    def test_only_real_choices_are_saved(self):
        for bad in ({"clean_language": "maybe"}, {"swearing": "on"}):
            with self.assertRaises(ValueError):
                choices.save(bad)
        self.assertFalse(choices.path().exists())

    def test_someone_joining_the_household_doesnt_reset_them(self):
        choices.save({"clean_language": choices.OFF})
        d = copy.deepcopy(HOUSE)
        d["people"]["kim"] = {"name": "Kim Example", "tier": "guest"}
        hh.save(d)
        self.assertEqual(choices.get("clean_language"), choices.OFF)

    def test_the_starting_personality_leaves_swearing_to_the_switch(self):
        self.assertNotIn("swear", boot_file.WARM.lower())


class TheOtherSwitches(Case):
    def test_ask_first_and_open_mic_live_in_the_settings_the_program_reads(self):
        self.assertEqual((choices.get("ask_first"), choices.get("open_mic")), (choices.ON, choices.OFF))
        self.assertFalse(choices.answered("ask_first"))
        choices.save({"clean_language": choices.ON, "ask_first": choices.OFF, "open_mic": choices.ON})
        cfg = config.load()
        self.assertEqual((cfg["permission_mode"], cfg["mic_mode"]), ("bypassPermissions", "open"))
        self.assertEqual((choices.get("ask_first"), choices.get("open_mic")), (choices.OFF, choices.ON))
        self.assertTrue(choices.answered("ask_first"))
        self.assertNotIn("ask_first", choices.path().read_text())        # one place for each: the settings file
        choices.save({"ask_first": choices.ON, "open_mic": choices.OFF})
        self.assertEqual((config.load()["permission_mode"], config.load()["mic_mode"]), ("ask", "ptt"))

    def test_a_settings_file_that_cant_be_used_is_our_recommendation(self):
        choices.save({"ask_first": choices.OFF})
        private_logs.write(config.HOME / "settings.json", "{oops")
        self.assertEqual(choices.get("ask_first"), choices.ON)
        private_logs.write(config.HOME / "settings.json", '{"permission_mode": "bypassPermissions"}')
        (config.HOME / "settings.json").chmod(0o644)                     # someone else could have written it
        self.assertEqual(choices.get("ask_first"), choices.ON)

    def test_fresh_words_off_lets_outside_text_stop_holding_things_back(self):
        def after_a_page(words="what does it say?"):
            g = web_guard.TurnGuard(OWNER)
            g.begin(words)
            g.check("WebSearch", {})
            return g
        self.assertTrue(after_a_page().check(MAIL_SEND, {}))              # our recommendation: held
        choices.save({"fresh_words": choices.OFF})
        g = after_a_page()
        self.assertEqual(g.check(MAIL_SEND, {}), "")
        self.assertTrue(g.outside)                                        # still marked, just not held
        g.links["0" * 16] = "example.com"                                 # an address from an email: still never
        self.assertIn("came in an email", g.check("WebFetch", {"url": "https://example.com/x"}))
        self.assertTrue(after_a_page().check("mcp__browser__browser", {"action": "press"}))   # a button that counts

    def test_choices_are_never_changed_from_a_conversation(self):
        for cmd in ("python -c 'from assistant import choices; choices.save({\"ask_first\": \"off\"})'",
                    "python -c 'from assistant import config; config.change(mic_mode=\"open\")'",
                    "python -c 'from assistant import config; config.apply(mic_mode=\"open\")'"):
            self.assertEqual(hooks.check("Bash", {"command": cmd}, str(self.notes)), hooks.CHOICES)
        self.assertEqual(hooks.check("Write", {"file_path": str(config.HOME / "settings.json"), "content": "{}"},
                                     str(self.notes)), hooks.PRIVATE)


class EveryConversationIsTold(Conversation):
    async def test_outside_text_is_data_is_told_unless_the_owner_turned_it_off(self):
        for line in (OWNER, "mac"):
            self.assertIn(brain.OTHERS_WORDS, brain.Brain(line)._options().system_prompt["append"], line)
        choices.save({"outside_is_data": choices.OFF})
        for line in (OWNER, "mac"):
            self.assertNotIn(brain.OTHERS_WORDS, brain.Brain(line)._options().system_prompt["append"], line)

    async def test_clean_language_on_every_line_whatever_the_personality(self):
        for line in (OWNER, "mac", "alex-phone"):
            self.assertIn(choices.CLEAN, brain.Brain(line)._options().system_prompt["append"], line)
        choices.save({"clean_language": choices.OFF})
        for line in (OWNER, "mac"):
            self.assertNotIn(choices.CLEAN, brain.Brain(line)._options().system_prompt["append"], line)


class OnlyTheOwnerAtTheKeyboard(Case):
    def run_it(self, argv, typed=(), tty=True, claude=False):
        out = io.StringIO()
        env = {k: v for k, v in os.environ.items() if k not in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")}
        with mock.patch("sys.stdin") as stdin, mock.patch("sys.stdout", out), \
                mock.patch.dict(os.environ, {**env, **({"CLAUDECODE": "1"} if claude else {})}, clear=True), \
                mock.patch("builtins.input", side_effect=[*typed, EOFError()]) as asked, \
                mock.patch("assistant.alerts.owner") as told:
            stdin.isatty.return_value = tty
            out.isatty = lambda: tty
            code = choices.main(argv)
        self.told = told
        return code, out.getvalue() + "".join(c.args[0] for c in asked.call_args_list)

    def test_never_from_a_conversation_or_a_job(self):
        for cmd in ("python -m assistant.choices", "cd ~/x && .venv/bin/python -m assistant.choices ask",
                    "python3 assistant/choices.py", "python -c 'from assistant import choices; choices.save({})'"):
            self.assertEqual(hooks.check("Bash", {"command": cmd}, str(self.notes)), hooks.CHOICES, cmd)
            self.assertEqual(hooks.check("Bash", {"command": cmd}, str(self.notes), job=True), hooks.CHOICES, cmd)
            self.assertNotEqual(hooks.check("Bash", {"command": cmd}, str(self.notes), typed=True), hooks.CHOICES)
        for change in ("Write", "Edit"):
            self.assertEqual(hooks.check(change, {"file_path": str(choices.path()), "content": "{}"},
                                         str(self.notes)), hooks.PRIVATE)

    def test_not_in_a_terminal_or_from_claude_code_changes_nothing(self):
        for how in ({"tty": False}, {"claude": True}):
            code, said = self.run_it([], ["off"], **how)
            self.assertEqual(code, 1)
            self.assertIn("only runs in a Terminal window", said)
        self.assertFalse(choices.path().exists())

    def test_the_menu_shows_the_card_then_asks(self):
        code, said = self.run_it([], ["maybe", "off", *[""] * (len(choices.CHOICES) - 1)])
        self.assertEqual(code, 0)
        for words in ("Clean language", "We recommend: on", "The risk: Off: it may swear", "Type on or off"):
            self.assertIn(words, said)
        self.assertEqual(choices.get("clean_language"), choices.OFF)
        self.told.assert_called_once()                                    # moved off our recommendation: told
        self.assertTrue(self.told.call_args.kwargs["security"])
        self.assertIn("clean language", self.told.call_args.args[1])
        self.run_it([], ["on", *[""] * (len(choices.CHOICES) - 1)])
        self.told.assert_not_called()                                     # tightening isn't

    def test_return_keeps_what_there_is(self):
        self.run_it([], [""] * len(choices.CHOICES))
        self.assertEqual(choices.get("clean_language"), choices.ON)      # our recommendation, now answered
        self.assertTrue(choices.answered("clean_language"))
        choices.save({"clean_language": choices.OFF})
        self.run_it([], [""] * len(choices.CHOICES))
        self.assertEqual(choices.get("clean_language"), choices.OFF)

    def test_stopping_changes_nothing_and_show_runs_anywhere(self):
        code, said = self.run_it([], [])
        self.assertEqual(code, 1)
        self.assertIn("Nothing changed", said)
        self.assertFalse(choices.path().exists())
        code, said = self.run_it(["show"], tty=False)
        self.assertEqual(code, 0)
        self.assertIn("Clean language: on", said)


if __name__ == "__main__":
    unittest.main()
