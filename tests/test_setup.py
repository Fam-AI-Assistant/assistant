# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setup, typed by the owner in a Terminal window: every step asked and
checked, saved as it goes, picked up where it stopped, keys kept hidden and
private, and never run from a conversation, a job or Claude Code."""
import io
import json
import os
import re
import shutil
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)

from assistant import (
    boot_file, choices, closing_check, config, connections, credentials, hooks, household as hh, install_steps, json_state, mac_use,
    main as program, obsidian, orb_build, permissions, private_logs, setup, setup_engine, setup_record, setup_steps,
    signin_expiry, voice_samples, web_search, what_they_have)

STEPS = [s.name for s in setup_steps.STEPS]
FAKE_KEY = "test-token-brave-0123456789"       # made up


def undo(step):
    """As if that step had been left for later."""
    with setup_engine.Session(setup_steps.STEPS, print) as s:
        s.undo(step)


class Heard:
    """The talk key, tried: somebody held it and said this."""
    def __init__(self, want, key=""):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def now(self):
        return {"state": "heard", "words": "what's for dinner"}


def flat(*lists):
    return [x for one in lists for x in one]


class Typed(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(private_logs.HOME, ignore_errors=True)
        self.addCleanup(shutil.rmtree, private_logs.HOME, ignore_errors=True)
        self.notes = Path(tempfile.mkdtemp(prefix="notes-")).resolve() / "Assistant"
        self.addCleanup(shutil.rmtree, self.notes.parent, ignore_errors=True)
        cli = self.notes.parent / "claude"
        cli.write_text("")
        self.agents = []                       # what macOS is set to start, here only
        for p in (mock.patch.dict(config.CFG, {"agent_dir": str(self.notes)}),
                  mock.patch.dict(os.environ, {"HOME": str(self.notes.parent)}),        # the notes go in a home folder
                  mock.patch.object(obsidian, "app", return_value=self.notes.parent / "Obsidian.app"),
                  mock.patch.object(obsidian, "is_open", return_value=True),
                  mock.patch.object(obsidian, "install", side_effect=AssertionError),
                  mock.patch.object(obsidian, "open_notes", side_effect=AssertionError),
                  mock.patch.object(permissions, "Trying", Heard),
                  mock.patch.object(permissions, "open_settings", side_effect=AssertionError),
                  mock.patch.object(permissions, "asked_macos", False),
                  mock.patch.object(what_they_have, "mac", return_value=what_they_have.Mac(False, True, 16)),
                  mock.patch.object(what_they_have, "home_assistant", side_effect=AssertionError),
                  mock.patch.object(what_they_have, "home_assistant_address", side_effect=AssertionError),
                  mock.patch.object(voice_samples, "play", side_effect=AssertionError),       # nothing makes a sound
                  mock.patch.object(signin_expiry, "read", return_value=("in", __import__("datetime").datetime(
                      2027, 1, 15).astimezone(), "")),
                  mock.patch.object(program, "install_agents", side_effect=self._install),
                  mock.patch.object(program, "remove_agents", side_effect=self._remove),
                  mock.patch.object(program, "agents_set", side_effect=lambda: list(self.agents)),
                  mock.patch.object(program, "running_with_the_mac", side_effect=lambda: bool(self.agents)),
                  mock.patch.object(closing_check, "boot", return_value="this start"),
                  mock.patch.object(closing_check, "missing", return_value=[]),
                  mock.patch.object(mac_use.alerts, "owner"),
                  mock.patch.object(connections, "check", return_value={"mail": "connected", "calendar": "connected"})):
            p.start()
            self.addCleanup(p.stop)
        config.change(agent_dir=str(self.notes), cli_path=str(cli))

    def _install(self):
        self.agents[:] = ["main", "watchdog"]
        return ["The assistant: set to start."]

    def _remove(self):
        self.agents.clear()
        return ["The assistant: stopped and taken out."]

    def run_it(self, typed, keys=(), argv=(), tty=True, claude=False, notice=True):
        """Setup with these answers typed, and these pasted at the hidden prompts.
        The notice is answered first when it hasn't been yet (`notice`)."""
        if notice and not setup.acknowledged():
            typed = ["I understand", *typed]
        out = io.StringIO()
        env = {k: v for k, v in os.environ.items() if k not in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")}
        with mock.patch("sys.stdin") as stdin, mock.patch("sys.stdout", out), \
                mock.patch.dict(os.environ, {**env, **({"CLAUDECODE": "1"} if claude else {})}, clear=True), \
                mock.patch("termios.tcflush"), mock.patch("builtins.input", side_effect=[*typed, EOFError()]) as asked, \
                mock.patch("getpass.getpass", side_effect=[*keys, EOFError()]) as hidden:
            stdin.isatty.return_value = tty
            out.isatty = lambda: tty
            code = setup.main(list(argv))
        prompts = "".join(str(c.args[0]) for c in asked.call_args_list + hidden.call_args_list if c.args)
        return code, out.getvalue() + prompts

    # A household: the Option key, not tried, their own words for how it talks, the owner and a child, the usual
    # quiet hours, one key, the Mac shared and everything there kept closed as recommended, the choices as recommended.
    ANSWERS = {
        "talk key": ["right_option", "no"], "this Mac": ["no"], "name": ["Juniper"],
        "personality": ["own", "Calm and brief, like a librarian who likes jokes."], "voice": [""],
        "premium voice": [""],
        "household": ["household", "Sam Example", "", "yes", "Robin Example", "Robin", "child", "no"],
        "quiet hours": [""], "memory": [""], "keys": ["no"], "the Mac": ["yes", "", ""],
        "choices": [""] * len(choices.CHOICES), "weather": [""], "what to follow": ["", "", ""], "alert email": [""],
        "morning recap": [],                        # it isn't asked while there's no way for one to reach them
        "traffic": [""], "globe": [""], "looks": ["", ""], "backups": ["", ""],
        "each person": ["", "", "suggestions", "no"],   # the numbers for a child, then what Robin may have: no phone
        "start": ["yes"],
        "phone": ["no"], "family map": [],              # with no phone that can show it, it asks nothing
        "Home Assistant": [],          # with none here, it asks nothing
        "wake name": [],                                # nor with no app that listens
        "last check": ["restart"]}
    HOUSEHOLD = flat(*ANSWERS.values())

    def but(self, **other):
        """The same answers, with these steps' ("talk_key") answered otherwise."""
        if other.get("start") == ["no"]:       # then there's no restart to try
            other.setdefault("last_check", [""])
        return flat(*{**self.ANSWERS, **{k.replace("_", " ").replace("the mac", "the Mac"): v for k, v in other.items()}}.values())

    def up_to(self, step):
        """Those before this step, and those from it on."""
        at = list(self.ANSWERS).index(step)
        return flat(*list(self.ANSWERS.values())[:at]), flat(*list(self.ANSWERS.values())[at:])

    def alone(self, mac, **other):
        """One person's."""
        return self.but(**{"household": ["one", "Sam Example", ""], "each_person": [], "personality": ["butler"], "talk_key": ["f13", "no"],
                           "the_mac": mac, **other})


class Setup(Typed):
    def test_a_household_from_start_to_finish(self):
        code, said = self.run_it(self.HOUSEHOLD, keys=[FAKE_KEY, "", ""])
        self.assertEqual(code, 0, said)
        house = hh.load()
        self.assertEqual(house.problem, "")
        self.assertEqual((house.assistant, house.kind), ("Juniper", "household"))
        self.assertEqual({p.name: p.tier for p in house.people.values()},
                         {"Sam Example": hh.OWNER, "Robin Example": hh.KID})
        self.assertEqual(hh.owner().called, ("Sam",))
        self.assertTrue(hh.line(hh.MAC).person is None)                    # the Mac stays nobody's
        self.assertTrue(hh.may(hh.MAC, "web_search"))                      # on from the start...
        self.assertTrue(web_search.strict(hh.MAC))                         # ...and filtered for a child
        self.assertEqual({f for f in hh.ITEMS if hh.may(hh.MAC, f)},     # nothing else came with it
                         {"reminders", "weather", "screen", "web_search"})
        boot = (self.notes / "CLAUDE.md").read_text()
        self.assertIn("You're Juniper", boot)
        self.assertIn("librarian", boot)
        self.assertTrue((self.notes / "Start here.md").exists())
        self.assertTrue((self.notes / ".claude" / "settings.json").exists())
        self.assertEqual(credentials.get("brave-search"), FAKE_KEY)
        self.assertEqual(credentials.get("safe-browsing"), "")
        self.assertTrue(private_logs.is_private(private_logs.HOME / "secrets" / "brave-search"))
        self.assertNotIn(FAKE_KEY, said)                                   # never shown
        for f in private_logs.HOME.rglob("*"):
            if f.is_file() and f.name != "brave-search":
                self.assertNotIn(FAKE_KEY, f.read_text(errors="replace"), f)
        self.assertEqual(config.load()["ptt_key"], "right_option")
        self.assertTrue(config.load()["picture_check"])
        self.assertTrue(hh.mac_answered())                                 # the Mac question was asked
        self.assertFalse(hh.load().mac_use["only_owner"])
        self.assertEqual(hh.raw()["quiet"], {"from": "21:30", "to": "07:00"})
        self.assertEqual(setup.progress()["done"], list(STEPS))
        program.install_agents.assert_called_once()
        self.assertIn("Every step is done.", setup.describe()[0])

    def test_one_person(self):
        typed = self.alone(["no", "read", "closed", *[""] * 8], household=["one", "Sam Example", "Sammy"], keys=["yes"],
                           start=["no"])
        code, said = self.run_it(typed, keys=["", "", ""])
        self.assertEqual(code, 0, said)
        self.assertEqual(hh.load().kind, "one")
        self.assertEqual(list(hh.load().people), ["sammy"])
        self.assertEqual(hh.mac_level("mail"), hh.READ)                    # the owner's own choice, asked
        self.assertFalse(config.load()["picture_check"])                   # they chose pictures with no key
        self.assertIn("Then start it yourself with ./run.sh", said)
        program.install_agents.assert_not_called()

    def test_stopping_halfway_keeps_what_is_done_and_picks_up_there(self):
        first, rest = self.up_to("quiet hours")
        code, said = self.run_it(first)
        self.assertEqual(code, 1)
        self.assertIn("What's finished is kept", said)
        self.assertEqual(setup.progress()["done"], STEPS[:STEPS.index("quiet hours")])
        self.assertEqual(hh.assistant_name(), "Juniper")
        code, said = self.run_it(rest, keys=["", "", ""])
        self.assertEqual(code, 0, said)
        self.assertIn("Picking up where setup stopped", said)
        self.assertNotIn("Its name:", said)
        self.assertIn("librarian", (self.notes / "CLAUDE.md").read_text())

    def test_again_keeps_every_answer_on_return(self):
        self.run_it(self.HOUSEHOLD, keys=["", "", ""])
        boot = (self.notes / "CLAUDE.md").read_text()
        before = hh.raw()
        # Return through everything; keep Robin; no one new; keep the personality; the Mac answered again.
        code, said = self.run_it(flat(["", "", ""], ["", "", "", "", ""], ["", "", "", "", "no"], ["", "", ""], ["yes", "", ""],
                                      [""] * len(choices.CHOICES), [""] * 12, ["no", "", ""]),
                                 keys=["", "", ""], argv=["again"])
        self.assertEqual(code, 0, said)
        self.assertEqual({**hh.raw(), "mac_use": 0}, {**before, "mac_use": 0})
        self.assertEqual((self.notes / "CLAUDE.md").read_text(), boot)
        self.assertNotIn("already has a CLAUDE.md", said)

    def test_again_with_return_all_the_way_keeps_what_was_opened(self):
        """Adding a key means every step again, and Return must change nothing on the way."""
        opened = self.alone(["no", "sending", "read", "writing", "on", *[""] * 6],
                            choices=["off", *[""] * (len(choices.CHOICES) - 1)], voice=["heart"],
                            quiet_hours=["other times", "10 pm", "6:30 am"])
        code, said = self.run_it(opened, keys=["", "", ""])
        self.assertEqual(code, 0, said)
        was, boot = hh.mac_state(), (self.notes / "CLAUDE.md").read_text()
        self.assertIn("mail:change calendar:read notes:change jobs:on documents:off", was)
        mac_use.alerts.owner.reset_mock()
        self.assertEqual((config.load()["voice"], hh.raw()["quiet"]), ("af_heart", {"from": "22:00", "to": "06:30"}))
        code, said = self.run_it([""] * 60, keys=[FAKE_KEY, "", ""], argv=["again"])
        self.assertEqual(code, 0, said)
        self.assertEqual(hh.mac_state(), was)
        self.assertTrue(hh.load().mac_use["only_owner"])
        self.assertEqual(credentials.get("brave-search"), FAKE_KEY)
        self.assertEqual((self.notes / "CLAUDE.md").read_text(), boot)
        self.assertEqual(config.load()["ptt_key"], "f13")
        self.assertEqual((config.load()["voice"], hh.raw()["quiet"]), ("af_heart", {"from": "22:00", "to": "06:30"}))
        self.assertEqual(choices.get("clean_language"), choices.OFF)
        self.assertEqual(self.agents, ["main", "watchdog"])
        mac_use.alerts.owner.assert_not_called()                           # nothing was opened further

    def test_a_home_key_they_picked_is_kept(self):
        self.run_it(self.but(talk_key=["home", "no"]), keys=["", "", ""])
        self.assertEqual(config.load()["ptt_key"], "home")
        undo("talk key")
        self.run_it(["", "", ""])
        self.assertEqual(config.load()["ptt_key"], "home")

    # ---- the styles ----

    def test_a_style_is_offered_by_name_and_kept(self):
        code, said = self.run_it(self.but(personality=["robot", "butler"]), keys=["", "", ""])
        self.assertEqual(code, 0, said)
        for name in boot_file.STYLES:
            self.assertIn(f"  {name} ", said)
        self.assertIn("Type one of:", said)
        self.assertIn(boot_file.STYLES["butler"], (self.notes / "CLAUDE.md").read_text())
        self.assertEqual(choices.get("clean_language"), choices.ON)        # whatever the style
        undo("personality")
        code, said = self.run_it([""])
        self.assertIn("[butler]", said)
        self.assertEqual(setup.progress()["answers"]["personality"], boot_file.STYLES["butler"])

    def test_their_own_words_are_shown_and_kept_on_return(self):
        self.run_it(self.HOUSEHOLD, keys=["", "", ""])
        undo("personality")
        code, said = self.run_it([""])
        self.assertIn("[yours]", said)
        self.assertIn("librarian", said)
        self.assertIn("librarian", setup.progress()["answers"]["personality"])

    # ---- starting with the Mac ----

    def test_the_last_words_fit_whether_its_running(self):
        code, said = self.run_it(self.HOUSEHOLD, keys=["", "", ""])        # started by setup
        self.assertIn("It's running already", said)
        self.assertNotIn("./run.sh", said)
        program.running_with_the_mac.side_effect = lambda: False           # set, but macOS didn't start it
        code, said = self.run_it([])
        self.assertIn("isn't running right now", said)
        self.assertNotIn("./run.sh", said)

    def test_the_orb_gets_its_name_at_the_end(self):
        app = self.notes.parent / "Assistant.app"
        built, opened = [], []

        def build(say):
            built.append((hh.load().assistant, len(self.agents)))          # before macOS is set to start it
            if len(built) == 1:
                raise orb_build.NotBuilt("The orb wasn't signed.")
            return True
        for p in (mock.patch.object(orb_build, "ORB_APP", app), mock.patch.object(orb_build, "behind", lambda: True),
                  mock.patch.object(orb_build, "build", build),
                  mock.patch.object(install_steps, "open_orb", lambda new: opened.append(new))):
            p.start()
            self.addCleanup(p.stop)
        code, said = self.run_it(self.HOUSEHOLD, keys=["", "", ""])        # no orb, so there's none to name
        self.assertEqual((code, built), (0, []), said)
        app.mkdir()
        for answer in ("yes", "no"):
            self.agents.clear()
            undo("start")
            code, said = self.run_it([answer])
            self.assertEqual(code, 0, said)
            if answer == "yes":
                self.assertIn("wasn't signed. It keeps the name it had", said)      # and setup goes on
                self.assertEqual(self.agents, ["main", "watchdog"])
        self.assertEqual((built, opened), ([("Juniper", 0)] * 2, [True]))

    def test_no_later_takes_out_an_earlier_start_and_stays_no(self):
        self.run_it(self.HOUSEHOLD, keys=["", "", ""])
        undo("start")
        code, said = self.run_it(["no"])
        self.assertIn("stopped and taken out", said)
        self.assertEqual(self.agents, [])
        self.assertIn("Next: ./run.sh", said)
        undo("start")
        code, said = self.run_it([""])                                     # Return keeps the no
        self.assertEqual(self.agents, [])
        program.install_agents.assert_called_once()
        program.remove_agents.assert_called_once()                         # nothing there to take out

    def test_return_keeps_the_yes_a_backup_brought_back(self):
        self.run_it(self.HOUSEHOLD, keys=["", "", ""])
        self.agents.clear()                                                # stopped first, as the guide says to
        undo("start")
        self.run_it([""])
        self.assertEqual(self.agents, ["main", "watchdog"])

    def test_changing_who_is_listed_asks_the_mac_question_again(self):
        typed = self.alone(["no", "read", "read", *[""] * 8], start=["no"])
        self.run_it(typed, keys=["", "", ""])
        self.assertEqual(hh.mac_level("mail"), hh.READ)
        undo("household")
        code, said = self.run_it(["household", "", "", "yes", "Alex Example", "Alex", "adult", "no",
                                  "no", "yes"], keys=[])
        self.assertEqual(hh.mac_level("mail"), hh.OFF)                     # closed until answered again
        self.assertNotIn("the Mac", setup.progress()["done"])

    def _with_lines(self):
        raw = hh.raw()
        raw["lines"].update({"sam-phone": {"person": "sam", "device": "Sam's phone"},
                             "robin-tablet": {"person": "robin", "device": "Robin's tablet"}})
        hh.save(raw)

    def test_someone_new_never_takes_over_an_old_line(self):
        self.run_it(self.HOUSEHOLD, keys=["", "", ""])
        self._with_lines()
        undo("household")
        # Robin taken off; a new adult also called Robin added.
        self.run_it(["household", "", "", "no", "yes", "Robin Other", "Robin", "adult", "no"])
        house = hh.load()
        new = next(p for p in house.people.values() if p.name == "Robin Other")
        self.assertNotEqual(new.id, "robin")
        self.assertNotIn("robin-tablet", house.lines)                      # the child's line went with the child
        self.assertIn("sam-phone", house.lines)

    def test_the_owner_correcting_their_name_keeps_their_lines(self):
        self.run_it(self.HOUSEHOLD, keys=["", "", ""])
        self._with_lines()
        undo("household")
        self.run_it(["household", "Samuel Example", "", "yes", "no"])
        house = hh.load()
        self.assertEqual(hh.owner().id, "sam")
        self.assertEqual(hh.owner().name, "Samuel Example")
        self.assertEqual(house.lines["sam-phone"].person.id, "sam")
        self.assertEqual(house.lines["robin-tablet"].person.tier, hh.KID)
        self.assertTrue(hh.mac_answered())                                 # the same people, so it still stands

    def test_a_letter_is_not_offered_as_the_talk_key(self):
        code, said = self.run_it(["j", "f13", "no"])
        self.assertIn("Type one of those names.", said)
        self.assertEqual(config.load()["ptt_key"], "f13")

    def test_a_new_name_offers_a_fresh_boot_file_and_keeps_the_old(self):
        self.run_it(self.HOUSEHOLD, keys=["", "", ""])
        undo("name")
        undo("memory")
        self.run_it(["Rowan", "", "yes"])
        self.assertIn("You're Rowan", (self.notes / "CLAUDE.md").read_text())
        self.assertIn("You're Juniper", (self.notes / "CLAUDE.md.old").read_text())

    def test_claude_not_signed_in_is_left_for_later(self):
        with mock.patch.object(signin_expiry, "read", return_value=("out", None, "Claude Code says it isn't signed in")):
            code, said = self.run_it(["no", *self.HOUSEHOLD], keys=["", "", ""])
        self.assertEqual(code, 1)
        self.assertIn("/login", said)
        self.assertIn("Left for later: claude", said)
        self.assertNotIn("claude", setup.progress()["done"])
        self.assertIn("the Mac", setup.progress()["done"])

    def test_a_key_that_is_not_one_is_asked_again(self):
        code, said = self.run_it(self.HOUSEHOLD, keys=["has spaces in it", FAKE_KEY, "", ""])
        self.assertIn("doesn't look like a key", said)
        self.assertEqual(credentials.get("brave-search"), FAKE_KEY)

    def test_never_outside_a_terminal_or_from_claude_code(self):
        for how in ({"tty": False}, {"claude": True}):
            code, said = self.run_it(self.HOUSEHOLD, **how)
            self.assertEqual(code, 1)
            self.assertIn("only runs in a Terminal window", said)
        self.assertFalse(hh.path().exists())
        self.assertEqual(setup.progress()["done"], [])

    def test_never_from_a_conversation_or_a_job(self):
        notes = str(self.notes)
        for cmd in ("./setup.sh", "cd ~/assistant && ./setup.sh again", ".venv/bin/python -m assistant.setup",
                    "python3 assistant/setup.py", "python -c 'import assistant.setup'", "./setup.sh open keys",
                    "python -c 'from assistant import setup_steps'", "python -m assistant.setup_engine",
                    "python3 -c 'from assistant.setup_steps import STEPS'", "python assistant/setup_steps.py",
                    "python -m assistant.setup_window", "python -m assistant.setup_phone", "python -m assistant.setup_home",
                    "python -c 'from assistant import setup_phone'", "python -c 'import assistant.setup_window'",
                    "python3 assistant/setup_window.py", "python3 assistant/setup_people.py",
                    "python -c 'from assistant import setup_people; setup_people.at_the_keyboard(\"alex\")'",
                    "python -c 'from assistant import system_check; system_check.setup_people.save(\"alex\", d, d, \"adult\")'",
                    "python - <<'E'\nimport assistant.phone_home as p\np.x.setup_people.save(1)\nE"):
            self.assertEqual(hooks.check("Bash", {"command": cmd}, notes), hooks.SETUP, cmd)
            self.assertEqual(hooks.check("Bash", {"command": cmd}, notes, job=True), hooks.SETUP, cmd)
            self.assertNotEqual(hooks.check("Bash", {"command": cmd}, notes, typed=True), hooks.SETUP, cmd)
        for fine in ("cat assistant/setup.py", "grep -n def assistant/setup_steps.py", "grep -rn setup_people assistant", "python -m assistant.setup_record"):
            self.assertNotEqual(hooks.check("Bash", {"command": fine}, notes), hooks.SETUP, fine)

    def test_nobody_clicks_or_types_for_the_owner(self):
        """Setup's window is answered by clicking, so no command drives another program's windows."""
        notes = str(self.notes)
        for cmd in ("osascript -e 'tell application \"System Events\" to click button 1 of window 1 of process \"Assistant\"'",
                    "osascript -e 'tell app \"system  events\" to keystroke \"yes\"'", "osascript x.scpt; cliclick c:200,300",
                    "osascript -l JavaScript -e 'Application(\"System Events\").keyCode(36)'", "python -c 'import pyautogui'",
                    "swift -e 'CGEventPost(.cghidEventTap, e)'", "python -c 'AXUIElementPerformAction(b, \"AXPress\")'",
                    "osascript -e 'tell application id \"com.apple.systemevents\" to click button 1 of window 1'",
                    "osascript -e 'tell process \"Assistant\" to click button \"Yes\" of window 1'",
                    "osascript -e 'tell app \"X\"\nclick at {200, 300}\nend tell'",
                    "osascript -e 'perform action \"AXPress\" of button 1'",
                    "osascript -l JavaScript -e 'w.buttons[0].click()'"):
            self.assertEqual(hooks.check("Bash", {"command": cmd}, notes), hooks.DRIVES, cmd)
            self.assertEqual(hooks.check("Bash", {"command": cmd}, notes, job=True), hooks.DRIVES, cmd)
            self.assertEqual(hooks.check("Bash", {"command": cmd}, notes, typed=True), "", cmd)
        for fine in ("grep -rn keystroke notes", "osascript -e 'set volume 3'", "python -c 'print(\"key\")'",
                     "osascript -e 'display notification \"Click to read\"'", "echo click the button"):
            self.assertNotEqual(hooks.check("Bash", {"command": fine}, notes), hooks.DRIVES, fine)

    def test_the_progress_file_is_private_and_damage_starts_over(self):
        self.run_it(["right_option", "no"])
        f = private_logs.HOME / "setup.json"
        self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)
        f.write_text("{")
        self.assertEqual(setup.progress(), {"done": [], "when": {}, "answers": {}})

    def test_the_scripts(self):
        repo = Path(setup.__file__).resolve().parent.parent
        script = repo / "setup.sh"
        self.assertTrue(os.access(script, os.X_OK))
        self.assertIn("-m assistant.setup", script.read_text())
        self.assertIn("./setup.sh", (repo / "install.sh").read_text())
        readme = (repo / "README.md").read_text()
        self.assertNotIn("nothing to install", readme.lower())
        for step in ("./start.sh", "./setup.sh", "./run.sh"):
            self.assertIn(step, readme)

    def test_the_notice_is_read_before_anything_is_installed_and_the_rest_is_written_down(self):
        repo = Path(setup.__file__).resolve().parent.parent
        readme = (repo / "README.md").read_text()
        flat = " ".join(readme.replace("**", "").replace("`", "").split())
        self.assertIn(setup_steps.NOTICE, flat)                                   # the very words setup shows
        self.assertLess(flat.index(setup_steps.NOTICE), flat.index("## Install"))
        guide = (repo / "RECOMMENDATIONS.md").read_text()
        for c in choices.CHOICES:
            self.assertIn(c.name.lower(), guide.lower(), c.name)
        for item in ("mail", "calendar", "notes", "background jobs", "documents", "briefing", "self-check",
                     "spending", "shell"):
            self.assertIn(item, guide.lower())
        self.assertEqual(len(mac_use.MENU), 9)                             # a new item gets its words above too
        self.assertIn("mac_use alerts", guide)
        self.assertIn("RECOMMENDATIONS.md", readme)


    def test_the_readme_matches_the_program(self):
        repo = Path(setup.__file__).resolve().parent.parent
        readme = (repo / "README.md").read_text()
        table = readme[readme.index("| Step |"):readme.index("**The first time it listens")]
        asked = [row.split("|")[1].strip().lower() for row in table.splitlines()[2:] if row.startswith("|")]
        self.assertEqual(asked, [s.lower() for s in STEPS])          # every step, in setup's order
        for name in set(re.findall(r"-m\s+assistant\.(\w+)", readme)):
            self.assertTrue((repo / "assistant" / f"{name}.py").exists(), name)
        # The oldest macOS every package has a build for. mlx-metal decides it, and requirements.txt lists its
        # builds by checksum only, so the one for the oldest macOS is named here. When its version moves, look
        # up the new one's oldest build (its files on pypi.org) and change all three, and the README if it moved.
        version, oldest = "0.33.0", 15
        build = "fa23fed91f314ab5582aafc3aef731d16b4f0ac311322363fa604817cdbaa193"
        pinned = re.search(r"^mlx-metal==(\S+).*\n((?: +--hash=.*\n)+)", (repo / "requirements.txt").read_text(), re.M)
        self.assertEqual(pinned.group(1), version)
        self.assertIn(build, pinned.group(2))
        self.assertIn(f"macOS {oldest} or later", readme)
        # A Mac takes "assistant" and "Assistant" for one folder: the program and the notes can't share it.
        program_folder = re.search(r"git clone <[^>]+> (\S+?)`", readme).group(1)
        notes_folder = Path(config.DEFAULTS["agent_dir"]).name
        self.assertNotEqual(program_folder.lower(), notes_folder.lower())

    # ---- the notice, and the choices ----

    def test_the_notice_comes_first_and_nothing_changes_until_its_understood(self):
        code, said = self.run_it(["yes", "ok", "Juniper"], notice=False)
        self.assertEqual(code, 1)
        self.assertIn("Use at your own risk.", said)
        self.assertIn("the LICENSE file governs", said)
        self.assertIn("sections 15 to", said)
        self.assertEqual(said.count("Setup only goes on once you type I understand."), 3)
        self.assertNotIn("Claude Code is signed in", said)
        self.assertFalse(hh.path().exists())
        self.assertEqual(setup.acknowledged(), "")
        self.assertEqual(setup.progress()["done"], [])

    def test_understood_is_kept_with_the_date_and_not_asked_again(self):
        code, said = self.run_it(["i understand."], notice=False)              # then stops at the next one
        self.assertEqual(setup.progress()["done"][:2], ["notice", "claude"])
        when = setup.acknowledged()
        self.assertRegex(when, r"\d{4}-\d\d-\d\d \d\d:\d\d")
        self.assertEqual(setup.progress()["answers"]["notice"]["wording"], setup_steps.NOTICE_DATE)
        code, said = self.run_it(self.HOUSEHOLD, keys=["", "", ""], argv=["again"], notice=False)
        self.assertEqual(code, 0, said)
        self.assertIn(f"said you understand on {when}", said)
        self.assertNotIn("Type \"I understand\"", said)

    def test_new_wording_is_asked_again(self):
        self.run_it([])
        self.assertTrue(setup.acknowledged())
        with mock.patch.object(setup_steps, "NOTICE_DATE", "2027-01-01"):
            self.assertEqual(setup.acknowledged(), "")
            code, said = self.run_it([], argv=["again"], notice=False)
        self.assertIn("Use at your own risk.", said)

    def test_the_choices_step_asks_with_our_recommendation(self):
        code, said = self.run_it(self.but(choices=["off", *[""] * (len(choices.CHOICES) - 1)]), keys=["", "", ""])
        self.assertEqual(code, 0, said)
        self.assertIn("We recommend: on", said)
        self.assertEqual(choices.get("clean_language"), choices.OFF)
        self.assertIn("choices", setup.progress()["done"])

    # ---- web search's two keys ----

    def test_web_search_says_it_needs_both_keys(self):
        needs_both = "won't show anything until both"
        self.assertIn(needs_both, self.run_it(self.HOUSEHOLD, keys=[FAKE_KEY, "", ""])[1])
        said = self.run_it(self.HOUSEHOLD, keys=["", FAKE_KEY, ""], argv=["again"])[1]
        self.assertNotIn(needs_both, said)                                 # the first one is still saved
        self.assertIn("with only one of them, it shows nothing", said)

    def test_with_one_key_nothing_is_shown(self):
        self.run_it(self.HOUSEHOLD, keys=[FAKE_KEY, "", ""])
        hit = {"web": {"results": [{"title": "A page", "url": "https://example.com/a", "description": "words"}]}}
        with mock.patch.object(web_search, "brave", return_value=hit):
            found = web_search.search("a page", hh.MAC)
        self.assertEqual((found.refused, found.results), ("", []))
        self.assertTrue(found.broken)

    # ---- mail and calendar ----

    def _open(self, mail="read", calendar="read"):
        """A household set up, then from the Mac question on again, with these opened."""
        self.run_it(self.HOUSEHOLD, keys=["", "", ""])
        for step in ("the Mac", "start"):
            undo(step)
        connections.check.reset_mock()
        return ["yes", "no", mail, calendar, *[""] * 8]

    def test_kept_closed_at_the_mac_never_asks_to_connect(self):
        code, said = self.run_it(self.HOUSEHOLD, keys=["", "", ""])
        self.assertLess(STEPS.index("the Mac"), STEPS.index("mail and calendar"))
        self.assertIn("there's nothing to connect", " ".join(said.split()))
        self.assertNotIn("Connectors", said)
        self.assertIn("mail and calendar", setup.progress()["done"])
        connections.check.assert_not_called()

    def test_opened_says_how_and_checks_and_signs_in_for_nobody(self):
        code, said = self.run_it([*self._open(), "no"])                    # opening them looks at the step again
        self.assertIn("You opened your mail and calendar", said)
        self.assertIn("claude.ai", said)
        self.assertIn("Connectors", said)
        self.assertIn("Your mail: connected.", said)
        connections.check.assert_called_once()
        self.assertIn("mail and calendar", setup.progress()["done"])

    def test_only_what_was_opened_has_to_be_connected(self):
        typed = self._open(calendar="closed")
        connections.check.return_value = {"mail": connections.CONNECTED, "calendar": connections.NOT_CONNECTED}
        code, said = self.run_it([*typed, "no"])
        self.assertIn("You opened your mail at the Mac", said)
        self.assertNotIn("Your calendar: not connected", said)
        self.assertIn("mail and calendar", setup.progress()["done"])

    def test_not_connected_later_leaves_the_step_undone(self):
        typed = self._open()
        connections.check.return_value = {"mail": connections.NOT_CONNECTED, "calendar": connections.CONNECTED}
        code, said = self.run_it([*typed, "later", "no"])
        self.assertIn("Your mail: not connected to your Claude account.", said)
        self.assertIn("Left for later: mail and calendar", said)
        self.assertNotIn("mail and calendar", setup.progress()["done"])
        self.assertIn("start", setup.progress()["done"])                   # the rest still goes on

    def test_checking_again_then_keeping_it_as_it_is(self):
        typed = self._open()
        connections.check.side_effect = [{"mail": connections.SIGN_IN, "calendar": connections.SLOW},
                                         {"mail": connections.CONNECTED, "calendar": connections.NOT_CONNECTED}]
        code, said = self.run_it([*typed, "again", "done", "no"])
        self.assertEqual(connections.check.call_count, 2)
        self.assertIn("sign in to it again", said)
        self.assertIn("mail and calendar", setup.progress()["done"])

    def test_waits_for_claude_code_to_be_signed_in(self):
        typed = self._open()
        with mock.patch.object(signin_expiry, "read", return_value=("out", None, "not signed in")):
            code, said = self.run_it([*typed, "no"])
        connections.check.assert_not_called()
        self.assertIn("This step waits for it.", " ".join(said.split()))
        self.assertNotIn("mail and calendar", setup.progress()["done"])


class Alone(Typed):
    """Set up already, to open one thing."""

    def setUp(self):
        super().setUp()
        self.restarted = mock.patch.object(install_steps, "bring_in", return_value=True).start()
        self.addCleanup(mock.patch.stopall)

    def set_up(self, typed=None):
        code, said = self.run_it(typed or self.HOUSEHOLD, keys=["", "", ""])
        self.assertEqual(code, 0, said)
        mac_use.alerts.owner.reset_mock()
        program.install_agents.reset_mock()

    @property
    def ALONE(self):
        return self.alone(["no", "read", "read", *[""] * 8])

    def open(self, which, typed=(), keys=()):
        code, said = self.run_it(typed, keys=keys, argv=["open", *which.split()])
        return code, said

    def everything(self):
        return (hh.path().read_text(), config.load(), choices.path().read_text(), (self.notes / "CLAUDE.md").read_text(),
                [credentials.get(k.secret) for k in setup_steps.KEYS])


class OneByItself(Alone):
    """./setup.sh open: one thing, asked alone, and nothing else moved."""

    def test_return_keeps_each_one_as_it_is(self):
        self.set_up(self.ALONE)
        was, done = self.everything(), setup.progress()["done"]
        for item in setup_steps.items():
            code, said = self.open(item.name, [""] * 30, keys=["", "", ""])
            self.assertEqual(code, 0, (item.name, said))
            now = self.everything()
            when = re.compile(r'"(?:answered|saved)": "[^"]*"')      # a minute may have gone by
            self.assertEqual([when.sub("", str(x)) for x in now], [when.sub("", str(x)) for x in was], item.name)
            self.assertEqual(setup.progress()["done"], done, item.name)
        self.restarted.assert_not_called()
        mac_use.alerts.owner.assert_not_called()

    def test_the_talk_key_asks_only_that_and_starts_again_to_take_hold(self):
        self.set_up()
        code, said = self.open("talk key", ["f13", "no"])
        self.assertEqual(code, 0, said)
        self.assertEqual(config.load()["ptt_key"], "f13")
        self.assertEqual(said.count("== "), 1)
        self.restarted.assert_called_once()
        program.install_agents.assert_not_called()
        self.restarted.return_value = False
        self.assertIn("couldn't be started again at a quiet moment", " ".join(self.open("talk key", ["home", "no"])[1].split()))
        self.agents.clear()                                                # not running: nothing to start again
        self.restarted.reset_mock()
        self.assertIn("takes hold the next time you start it", self.open("talk key", ["f13", "no"])[1])
        self.restarted.assert_not_called()

    def test_coming_back_takes_an_old_card_down(self):
        self.set_up()
        for what, stays in (("setup", False), ("install", True)):
            install_steps.Shown(what, "Setup stopped", ()).stopped("It couldn't be saved.")
            self.open("talk key", ["f13", "no"])
            self.assertEqual(bool(install_steps.record()), stays)

    def test_one_key(self):
        self.set_up()
        code, said = self.open("web search key", keys=[FAKE_KEY])
        self.assertEqual((code, credentials.get("brave-search")), (0, FAKE_KEY), said)
        self.assertNotIn(FAKE_KEY, said)
        self.assertNotIn("picture", said)
        self.assertIn("open keys", said)                                   # it needs the other one too
        kept = [e for e in setup_record.added() if e["kind"] == "key"]
        self.assertEqual([e["name"] for e in kept], ["web search key"])
        self.assertNotIn(FAKE_KEY, str(kept))

    def test_one_item_at_the_mac_leaves_the_others(self):
        self.set_up(self.ALONE)
        connections.check.reset_mock()
        code, said = self.open("calendar", ["closed"])
        self.assertEqual(code, 0, said)
        self.assertEqual((hh.mac_level("mail"), hh.mac_level("calendar")), (hh.READ, hh.OFF))
        self.assertNotIn("Your mail here:", said)
        mac_use.alerts.owner.assert_not_called()                           # closing isn't news
        connections.check.assert_called_once()                             # what's connected is looked at again
        self.open("notes", ["read"])
        self.assertEqual((hh.mac_level("mail"), hh.mac_level("notes")), (hh.READ, hh.READ))
        self.assertTrue(mac_use.alerts.owner.call_args.kwargs["security"])
        self.assertTrue(hh.load().mac_use["only_owner"])

    def test_one_item_asks_it_all_when_the_old_answer_no_longer_stands(self):
        self.set_up(self.ALONE)
        raw = hh.raw()
        raw["kind"], raw["people"]["alex"] = "household", {"name": "Alex Example", "tier": "adult"}
        hh.save(raw)
        self.assertFalse(hh.mac_answered())
        code, said = self.open("notes", ["yes", "yes", ""])
        self.assertIn("all of it is asked", " ".join(said.split()))
        self.assertTrue(hh.mac_answered())
        self.assertEqual({hh.mac_level(w) for w in hh.AT_THE_MAC}, {hh.OFF})

    def test_who_lives_here_asks_the_mac_right_after(self):
        self.set_up(self.ALONE)
        code, said = self.open("household", ["household", "", "", "yes", "Alex Example", "Alex", "adult", "no",
                                             "yes", "yes", "", "suggestions"])
        self.assertEqual(code, 0, said)
        self.assertLess(said.index("== Household =="), said.index("== The Mac =="))
        self.assertLess(said.index("== The Mac =="), said.index("== Each person =="))      # and then what Alex may have
        self.assertEqual(hh.load().people["alex"].answers.given_as, "adult")
        self.assertTrue(hh.mac_answered())
        self.assertFalse(hh.load().mac_use["only_owner"])
        self.assertEqual(setup.progress()["done"], STEPS)

    def test_stopping_before_the_mac_is_answered_leaves_it_closed_and_asked_next_time(self):
        self.set_up(self.ALONE)
        code, said = self.open("household", ["household", "", "", "yes", "Alex Example", "Alex", "adult", "no"])
        self.assertEqual(code, 1)
        self.assertIn("What's finished is kept", said)
        self.assertEqual(hh.mac_level("mail"), hh.OFF)
        self.assertNotIn("the Mac", setup.progress()["done"])
        self.assertIn("== The Mac ==", self.run_it([])[1])

    def test_a_new_name_reaches_the_notes_and_the_orb(self):
        self.set_up()
        with mock.patch.object(setup_steps, "name_the_orb", return_value=True) as orb:
            code, said = self.open("name", ["Rowan"])
        self.assertEqual((code, hh.assistant_name()), (0, "Rowan"), said)
        self.assertIn("You're Rowan", (self.notes / "CLAUDE.md").read_text())
        self.assertNotIn("Write a fresh one", said)                        # it was still word for word what setup wrote
        self.assertFalse((self.notes / "CLAUDE.md.old").exists())
        self.assertTrue(hh.mac_answered())                                 # the answer about the Mac still stands
        orb.assert_called_once()
        self.restarted.assert_called_once()

    def test_one_choice(self):
        self.set_up()
        code, said = self.open("plan usage at the mac", ["on"])
        self.assertEqual(code, 0, said)
        self.assertIs(config.load()["show_usage"], True)
        self.assertNotIn("Clean language", said)
        self.restarted.assert_called_once()                                # the screen reads it at the start

    def test_the_list_says_how_each_is_set_and_takes_a_number_or_a_name(self):
        self.set_up()
        code, said = self.run_it([""], argv=["open"])
        self.assertEqual(code, 0)
        for item in setup_steps.items():
            self.assertIn(item.name, said)
        self.assertRegex(said, r"talk key +right_option")
        self.assertRegex(said, r"web search key +not saved")
        self.assertRegex(said, r"calendar +closed")
        self.assertNotIn("notice", said)
        names = [i.name for i in setup_steps.items()]
        self.assertEqual(len(set(names)), len(names))
        code, said = self.run_it([str(names.index("talk key") + 1), "f13", "no"], argv=["open"])
        self.assertEqual(config.load()["ptt_key"], "f13")
        self.assertEqual(self.open("nothing like it")[0], 2)
        self.assertEqual(self.open("key")[0], 2)                           # several have that in their name
        self.assertEqual([setup_steps.find(w) for w in ("0", "99", "", "\u00b2")], [None] * 4)

    def test_not_before_setup_has_been_started(self):
        code, said = self.run_it(["f13"], argv=["open", "talk", "key"], notice=False)
        self.assertEqual(code, 1)
        self.assertIn("./setup.sh comes first", said)
        self.assertEqual(config.load()["ptt_key"], "home")
        for how in ({"tty": False}, {"claude": True}):
            self.assertIn("only runs in a Terminal window", self.run_it([], argv=["open"], notice=False, **how)[1])

    def test_stopping_changes_nothing(self):
        self.set_up()
        was = self.everything()
        code, said = self.open("talk key", [])
        self.assertEqual(code, 1)
        self.assertIn("Nothing changed", said)
        self.assertEqual(self.everything(), was)

    def test_two_windows_cant_answer_at_once_but_closing_the_mac_still_works(self):
        self.set_up(self.ALONE)
        with setup_engine.Session(setup_steps.STEPS, lambda _: None, only="the Mac", part="notes") as window:
            window.start()
            for argv in ([], ["again"], ["open", "notes"]):
                code, said = self.run_it([""] * 40, argv=argv, keys=["", "", ""])
                self.assertEqual(code, 1)
                self.assertIn("open in another window", said)
            with mock.patch("sys.stdout", io.StringIO()):
                self.assertEqual(mac_use.close(), 0)
            with self.assertRaises(hh.Problem):                            # the open window can't undo that
                window.answer("read")
        self.assertEqual({hh.mac_level(w) for w in hh.AT_THE_MAC}, {hh.OFF})

    def test_a_newer_record_is_left_alone(self):
        self.set_up()
        got = json_state.read(setup_engine.path(), {})
        json_state.write(setup_engine.path(), {**got, "version": 2})
        was = setup_engine.path().read_text()
        for argv in ([], ["again"], ["open", "talk", "key"], ["show"]):
            code, said = self.run_it(["f13"], argv=argv, notice=False)
            self.assertEqual(code, 1)
            self.assertIn("newer version", said)
        self.assertEqual(setup_engine.path().read_text(), was)
        self.assertTrue(install_steps.set_up())

    def test_stopping_at_the_last_question_of_a_new_name_changes_nothing(self):
        self.set_up()
        boot = self.notes / "CLAUDE.md"
        boot.write_text(boot.read_text() + "One line of theirs.\n")
        was, answers = self.everything(), setup.progress()["answers"]
        for which, typed in (("name", ["Rowan"]), ("personality", ["butler"])):
            code, said = self.open(which, typed)                           # stops at "Write a fresh one"
            self.assertIn("Write a fresh one", said)
            self.assertIn("Nothing changed", said)
            self.assertEqual((self.everything(), setup.progress()["answers"]), (was, answers))

    def test_a_new_notes_folder_is_used_only_once_its_ready(self):
        self.set_up()
        other = self.notes.parent / "Other"
        other.mkdir()
        (other / "CLAUDE.md").write_text("Theirs.")
        code, said = self.open("memory", [str(other)])                     # stops at "Write a fresh one"
        self.assertIn("Nothing changed", said)
        self.assertEqual(config.load()["agent_dir"], str(self.notes))
        with mock.patch.object(boot_file, "install", side_effect=PermissionError):
            code, said = self.open("memory", [str(other), "no"])
        self.assertEqual((code, config.load()["agent_dir"]), (1, str(self.notes)))
        code, said = self.open("memory", [str(other), "no"])
        self.assertEqual((code, config.load()["agent_dir"]), (0, str(other)), said)
        self.assertEqual((other / "CLAUDE.md").read_text(), "Theirs.")
        self.assertTrue((other / ".claude" / "settings.json").exists())
        self.assertIn("stays there", " ".join(said.split()))
        self.restarted.assert_called_once()

    def test_their_own_boot_file_is_never_written_over(self):
        self.set_up()
        boot = self.notes / "CLAUDE.md"
        boot.write_text("Theirs.")
        self.open("name", ["Rowan", "yes"])
        boot.write_text(boot.read_text() + "One line of theirs.\n")
        code, said = self.open("personality", ["butler", "yes"])
        self.assertIn("CLAUDE.md.old-2", said)
        self.assertEqual((self.notes / "CLAUDE.md.old").read_text(), "Theirs.")
        self.assertIn("You're Rowan", (self.notes / "CLAUDE.md.old-2").read_text())
        self.assertIn(boot_file.STYLES["butler"], boot.read_text())

    def test_one_item_of_a_step_not_asked_yet_doesnt_finish_it(self):
        self.run_it([])                                                    # the notice, then stops
        for which, typed in (("web search key", []), ("open mic", ["on"])):
            code, said = self.open(which, typed, keys=[FAKE_KEY])
            self.assertEqual(code, 0, said)
        self.assertEqual(setup.progress()["done"], ["notice", "claude"])
        self.assertTrue(choices.is_on("open_mic"))

    def test_one_choice_leaves_the_others_as_they_stand_when_its_saved(self):
        self.set_up()
        choices.save({"ask_first": choices.OFF, "fresh_words": choices.OFF})
        with setup_engine.Session(setup_steps.STEPS, lambda _: None, only="choices", part="clean_language") as window:
            window.start()
            config.change(permission_mode="ask")                           # tightened while it's open
            window.answer("")
        self.assertTrue(choices.is_on("ask_first"))
        self.assertFalse(choices.is_on("fresh_words"))

    def test_one_choice_asks_them_all_when_the_file_cant_be_used(self):
        self.set_up()
        choices.save({"outside_is_data": choices.OFF})
        os.chmod(choices.path(), 0o644)
        code, said = self.open("clean language", [""] * len(choices.CHOICES))
        self.assertEqual(code, 0, said)
        for c in choices.CHOICES:
            self.assertIn(f"{c.name}:", said)
            self.assertTrue(choices.answered(c.key), c.key)

    def test_showing_pictures_anyway_takes_hold(self):
        self.set_up()
        code, said = self.open("picture key", ["yes"], keys=[""])
        self.assertIs(config.load()["picture_check"], False)
        self.restarted.assert_called_once()

    def test_showing_pictures_unchecked_can_be_taken_back(self):
        self.set_up()
        self.open("picture key", ["yes"], keys=[""])
        self.open("picture key", [""], keys=[""])                          # Return leaves it as it is
        self.assertIs(config.load()["picture_check"], False)
        self.open("picture key", ["no"], keys=[""])
        self.assertIs(config.load()["picture_check"], True)
        self.open("picture key", ["yes"], keys=[""])
        code, said = self.open("picture key", keys=[FAKE_KEY])             # a key brings the check back by itself
        self.assertEqual((code, config.load()["picture_check"]), (0, True), said)
        self.assertIn("Google looks at every picture", said)

    def test_a_changed_notice_is_asked_again_before_anything_is_opened(self):
        self.set_up()
        with mock.patch.object(setup_steps, "NOTICE_DATE", "2027-01-01"):
            self.assertIn("./setup.sh comes first", self.run_it([], argv=["open", "name"], notice=False)[1])
            code, said = self.run_it(["I understand"], notice=False)
            self.assertEqual(code, 0, said)
            self.assertIn("Use at your own risk.", said)
            self.assertEqual(self.open("talk key", ["", "no"])[0], 0)

    def test_a_window_left_waiting_goes_by_what_another_one_changed(self):
        self.set_up()
        other = self.notes.parent / "Other"
        config.change(agent_dir=str(other))                                # this run's own copy still says the old one
        old = (self.notes / "CLAUDE.md").read_text()
        code, said = self.open("name", ["Rowan"])
        self.assertEqual(code, 0, said)
        self.assertIn("You're Rowan", (other / "CLAUDE.md").read_text())
        self.assertEqual((self.notes / "CLAUDE.md").read_text(), old)

    def test_what_each_step_keeps_is_what_stage_eight_draws(self):
        """Every question there is, as plain data the orb can draw, with nothing hidden in it."""
        self.set_up()
        credentials.put("brave-search", FAKE_KEY)
        seen = []
        with setup_engine.Session(setup_steps.STEPS, lambda _: None, again=True) as s:
            s.start()
            while s.question:
                shown = s.question.shown()
                self.assertEqual(json.loads(json.dumps(shown)), shown)
                self.assertNotIn(FAKE_KEY, str(shown))
                seen.append(shown["key"])
                s.watched() if shown["kind"] == "watch" else s.answer("yes" if shown["must"] and shown["kind"] == "yes or no" else "")
        self.assertEqual(s.left, [])
        self.assertIn("keys.brave-search", seen)
        self.assertEqual({s.name for s in setup_steps.STEPS if not s.owner_only}, {"name", "personality", "talk key", "voice", "looks"})


if __name__ == "__main__":
    unittest.main()
