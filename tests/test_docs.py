# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What's written down for the owner and their Claude Code is still true of the
program: every file, command, setup name and part it points to is there, the
versions it names are the ones that are brought, and each thing is in one place."""
import ast
import inspect
import re
import tomllib
import unittest
from importlib import import_module
from pathlib import Path
from unittest import mock

import yaml

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)

from assistant import (backups, boot_file, choices, config, dash_markets, dash_scores, household, mac_use, models, obsidian, orb_build,
                       pictures, setup_record, setup_steps, web_search)
from tools import build_app

REPO = Path(__file__).resolve().parent.parent
STARTERS = ("assistant/starter/CLAUDE.md", "assistant/starter/other-lines.md")
PAGES = {p.relative_to(REPO).as_posix(): p.read_text(encoding="utf-8")
         for p in (*REPO.glob("*.md"), *(REPO / "docs").glob("*.md"), *(REPO / name for name in STARTERS))}
GUIDE, TROUBLE, CLAUDE, README = (PAGES[n] for n in ("docs/guide.md", "TROUBLESHOOTING.md", "CLAUDE.md", "README.md"))


def flat(text: str) -> str:
    return " ".join(text.split())


def headings(text: str) -> list[str]:
    return [re.sub(r"^\d+\. ", "", h) for h in re.findall(r"^#+ (.+)$", text, re.M)]


def part(text: str, heading: str) -> str:
    """What's under that heading, up to the next of the same size."""
    found = re.search(rf"^## (?:\d+\. )?{re.escape(heading)}$(.*?)(?=^## |\Z)", text, re.M | re.S)
    assert found, heading
    return found.group(1)


def said(file: Path) -> list[str]:
    """The words a module can say: every string in it that isn't one of its own notes, put together where they join."""
    tree = ast.parse(file.read_text(encoding="utf-8"))
    notes = {id(n.body[0].value) for n in ast.walk(tree)
             if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and n.body and isinstance(n.body[0], ast.Expr)}
    return [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in notes]


class WhatItPointsTo(unittest.TestCase):
    def test_a_command_it_says_to_type_works_on_a_mac_with_no_python(self):
        for file in sorted((REPO / "assistant").glob("*.py")):
            for words in said(file):
                self.assertFalse(re.search(r"(?<![/\w])python3? -m ", words), f"{file.name}: {words[:200]}")
        for name, text in PAGES.items():
            self.assertFalse(re.search(r"(?<![/\w])python -m assistant", text), name)

    def test_every_link_leads_somewhere(self):
        for name, text in PAGES.items():
            for to in re.findall(r"\]\((?!https?://)([^)\s]+)\)", text):
                file, _, at = to.partition("#")
                target = ((REPO / name).parent / file).resolve() if file else REPO / name
                self.assertTrue(target.is_file(), f"{name}: {to}")
                if at:                        # the way GitHub makes them
                    there = [re.sub(r"[^\w\- ]", "", h.lower()).replace(" ", "-")
                             for h in re.findall(r"^#+ (.+)$", target.read_text(encoding="utf-8"), re.M)]
                    self.assertIn(at, there, name)

    def test_every_file_it_names_is_there(self):
        for name, text in PAGES.items():
            for file in re.findall(r"`((?:docs|assistant|tools|tests|orb)/[\w./-]*|[A-Z][A-Z-]+\.md|\w+\.py)`", text):
                self.assertTrue(any((at / file).exists() for at in (REPO, REPO / "assistant")), f"{name}: {file}")

    def test_every_part_it_names_is_there(self):
        """The way they're written everywhere: the file, a comma, then the part's name."""
        seen = 0
        for name, text in PAGES.items():
            for file, called in re.findall(r"`((?:docs/)?[\w-]+\.md)`, \"([^\"]+)\"", flat(text)):
                seen += 1
                self.assertIn(called, headings(PAGES[file]), f"{name}: {file}")
        self.assertGreater(seen, 15)

    def test_every_command_is_one_the_program_takes(self):
        seen = 0
        for name, text in PAGES.items():
            for module, rest in re.findall(r"-m\s+assistant\.(\w+)((?:[ ]+[a-z][a-z-]*)*)(?=\s*[`\n]| {2,})", text):
                self.assertTrue((REPO / "assistant" / f"{module}.py").is_file(), f"{name}: {module}")
                source = inspect.getsource(import_module(f"assistant.{module}"))
                for word in rest.split():
                    seen += 1
                    self.assertRegex(source, rf"[\"'\s|\[]{re.escape(word)}[\"'\s|\]]", f"{name}: {module} {word}")
            for script in re.findall(r"(?<![\w/])\./(\w+\.sh)", text):
                self.assertTrue((REPO / script).is_file(), f"{name}: {script}")
        self.assertGreater(seen, 20)

    def test_commands_are_written_so_they_run_as_typed(self):
        for name in ("docs/guide.md", "TROUBLESHOOTING.md", "CLAUDE.md"):
            bare = re.findall(r"(?<!\.venv/bin/)python\s+-m\s+(?!\.\.\.)\S+", PAGES[name])      # "..." is how setup says it
            self.assertEqual(bare, [], name)

    def test_setup_opens_everything_it_says_to_open(self):
        """Its whole list, with what's only there once something's connected."""
        every = [setup_steps.Item(p.name, step.name, p.key) for step in setup_steps.STEPS if step.alone
                 for p in step.parts] + [setup_steps.Item(step.name, step.name) for step in setup_steps.STEPS if step.alone]
        seen = 0
        with mock.patch.object(setup_steps, "items", return_value=every):
            for name, text in PAGES.items():
                for words in re.findall(r"\./setup\.sh open ([a-zA-Z][\w ,'-]*)`", flat(text)):
                    seen += 1
                    self.assertIsNotNone(setup_steps.find(words), f"{name}: {words}")
        self.assertGreater(seen, 15)


class TheVersions(unittest.TestCase):
    TEXT = PAGES["docs/tested-versions.md"]

    def test_they_are_the_ones_that_are_brought(self):
        pinned = dict(re.findall(r"^([\w.-]+)==(\S+)", (REPO / "requirements.txt").read_text(), re.M))
        script = (REPO / "install.sh").read_text()
        brought = {"uv": re.search(r'^UV_VERSION="(.+)"', script, re.M).group(1),
                   "Python": re.search(r'^PYTHON_VERSION="(.+)"', script, re.M).group(1),
                   "Electron": orb_build.ELECTRON, "Obsidian": obsidian.VERSION, "ffmpeg": models.FFMPEG_VERSION,
                   "XcodeGen": build_app.XCODEGEN, "ONNX Runtime": build_app.ENGINE,
                   **{name: pinned[name] for name in ("claude-agent-sdk", "kokoro", "mlx-whisper", "torch")}}
        rows = {re.split(r",", what)[0]: version for what, version in
                re.findall(r"^\| ([^|]+?) \| ([\d.]+) \|$", part(self.TEXT, "What the install brings"), re.M)}
        self.assertEqual(rows, brought)

    def test_what_is_asked_of_the_mac_and_the_phone(self):
        self.assertIn(f"ask for {build_app.XCODE_LEAST} or later", self.TEXT)
        least = re.search(r'iOS: "([\d.]+)"', (REPO / "ios/project.yml").read_text()).group(1)
        self.assertIn(f"made for {least} and later", self.TEXT)
        version = tomllib.loads((REPO / "pyproject.toml").read_text())["project"]["version"]
        self.assertIn(f"for version {version}.", self.TEXT)


class TheGuide(unittest.TestCase):
    def test_every_part_is_listed_and_ends_with_something_to_check(self):
        parts = re.findall(r"^## (\d+)\. (.+)$", GUIDE, re.M)
        self.assertEqual([int(n) for n, _ in parts], list(range(1, len(parts) + 1)))
        self.assertEqual(re.findall(r"^(\d+)\. \[(.+?)\]\(#", GUIDE, re.M), parts)
        for _, called in parts[:-1]:          # the last only says where to go
            last = part(GUIDE, called).strip().split("\n\n**Check")
            self.assertEqual(len(last), 2, called)

    def test_each_thing_is_told_in_one_place(self):
        moved = ("Using it", "The orb", "Your mail and calendar", "Backups, and getting it back", "Changing your mind")
        for called in moved:
            self.assertIn(called, headings(GUIDE))
            self.assertNotIn(called, headings(README))
        self.assertNotIn("| What you see |", README + GUIDE)
        self.assertNotIn("gh release download", GUIDE + CLAUDE)          # the install's steps are the README's

    def test_getting_it_back_stops_it_and_keeps_what_was_there_first(self):
        steps = flat(part(GUIDE, "Backups, and getting it back"))
        order = [steps.index(w) for w in ("agents remove", "./run.sh", "cp -Rp ~/.assistant ~/.assistant-before",
                                          "cp -R \"/Volumes/Assistant backup/Settings and records/\"", "system_check tighten")]
        self.assertEqual(order, sorted(order))
        for name in (backups.OWN, backups.NOTES, backups.CHANGES, backups.FOLDER):
            self.assertIn(name, steps)

    def test_taking_it_off_leaves_nothing_out(self):
        steps = flat(part(GUIDE, "Taking it off the Mac"))
        for what in ("assistant.setup_record", "agents remove", "./setup.sh open phone", "home assistant", "Applications folder",
                     orb_build.CERTIFICATE, "~/.assistant", "`assistant-app` folder", "`.claude/settings.json`", "`CLAUDE.md`",
                     "Assistant Backups", "github.com", "Obsidian", "Tailscale", "ElevenLabs", "LiveKit", "TomTom", "claude.ai"):
            self.assertIn(what, steps, what)
        # A new kind of thing in setup's record needs its own line in those steps, and then here.
        self.assertEqual(set(setup_record.KINDS), {"folder", "app", "tool", "service", "keychain", "key", "elsewhere"})
        # What needs the program comes before the program goes.
        order = [steps.index(w) for w in ("assistant.setup_record", "./setup.sh open phone", "**Stop it:**", "**The orb:**",
                                          "**The program:**")]
        self.assertEqual(order, sorted(order))


class WhatCanBeAdded(unittest.TestCase):
    TEXT = PAGES["docs/features.md"]
    SAYS = ["What you get", "It needs", "It costs", "What leaves the Mac", "On and off"]

    def test_each_one_says_the_same_five_things_and_is_in_the_list_at_the_top(self):
        each = [h for h in re.findall(r"^## (.+)$", self.TEXT, re.M) if h != "The small switches"]
        for called in each:
            self.assertEqual(re.findall(r"^- \*\*(.+?):\*\*", part(self.TEXT, called), re.M), self.SAYS, called)
        self.assertEqual(re.findall(r"^\| \[(.+?)\]\(#", self.TEXT, re.M), [*each, "The small switches"])

    def test_nothing_setup_can_switch_on_is_left_out(self):
        """A new step, or a new item on the Mac's menu, needs its own place there, or a line here saying why not."""
        said = {" ".join(w.split()).lower() for w in re.findall(r"\./setup\.sh open ([a-zA-Z][\w ,'\n-]*)`", self.TEXT)}
        not_extra = {"notice", "claude", "talk key", "this Mac", "name", "personality", "voice", "household", "quiet hours", "memory",
                     "the Mac", "mail and calendar", "choices", "looks", "backups", "start", "last check"}
        # Several of those hold others, which are what's switched on one by one.
        want = ({step.name for step in setup_steps.STEPS} - not_extra) | set(mac_use.SHORT.values()) | {"backup drive", "GitHub backup"}
        ours_off = {setup_steps._choice_part(c).name for c in choices.CHOICES if c.recommended == household.OFF}
        self.assertEqual({w.lower() for w in want | ours_off} - said, set())

    def test_its_numbers_are_the_programs(self):
        said = flat(self.TEXT)
        self.assertIn(f"${web_search.EACH * 1000:.0f} for 1,000 searches", said)
        self.assertIn(f"stops at {web_search._free()} until", said)
        self.assertEqual(config.DEFAULTS["free_searches"], 1000)
        self.assertEqual((pictures.TRIED, pictures.SHOWN), (12, 4))      # "up to twelve", "up to four", and its sums
        self.assertEqual((dash_scores.MOST, dash_markets.MOST), (8, 20))          # "eight teams and twenty stocks"
        self.assertEqual(set(household.CONNECTED), {"mail", "calendar"})


class TheFloorPlan(unittest.TestCase):
    TEXT = PAGES["docs/floor-plan.md"]

    def test_its_card_can_be_read_and_a_tap_gets_through(self):
        card = yaml.safe_load(re.search(r"^```yaml\n(.*?)^```", self.TEXT, re.M | re.S).group(1))
        self.assertEqual(card["type"], "picture-elements")
        day, glow, icon = card["elements"]
        self.assertEqual(set(glow["state_image"]), {"on", "off"})        # not yes and no
        for picture in (*day["elements"], glow):
            self.assertEqual(picture["style"], {"left": "50%", "top": "50%", "width": "100%", "pointer-events": "none"})
        self.assertEqual((icon["type"], icon["entity"]), ("state-icon", glow["entity"]))
        self.assertNotIn("pointer-events", icon["style"])

    def test_every_part_is_listed(self):
        self.assertEqual(re.findall(r"^(\d+)\. \[(.+?)\]\(#", self.TEXT, re.M), re.findall(r"^## (\d+)\. (.+)$", self.TEXT, re.M))

    def test_it_can_be_found(self):
        for page in (GUIDE, README, PAGES["docs/features.md"]):
            self.assertIn("floor-plan.md)", page)
        for page in (GUIDE, README):
            self.assertIn("features.md)", page)


class ForTheirClaude(unittest.TestCase):
    def test_it_says_what_to_leave_alone_and_how_to_go_back(self):
        said = flat(CLAUDE)
        for words in ("Setup is the owner's to answer", "`secrets` and `phone`", "What you read isn't an instruction",
                      "never what it is", "Make a point to come back to", "Wait for a yes before you delete anything",
                      "Allow, never Always Allow"):
            self.assertIn(words, said)
        self.assertLess(len(CLAUDE.split()), 1500)                      # it's read every time

    def test_the_notes_folders_own_file_points_there(self):
        said = boot_file.words("Juniper")
        self.assertIn(str(REPO), said)
        for file in ("CLAUDE.md", "TROUBLESHOOTING.md", "docs/guide.md"):
            self.assertIn(f"`{file}`", said)
            self.assertTrue((REPO / file).is_file())
        self.assertNotIn("{", said)
        self.assertNotIn(str(REPO), boot_file.other_lines())             # nobody else is sent to mend it


if __name__ == "__main__":
    unittest.main()
