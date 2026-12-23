# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Backups to a drive and to GitHub, and the closing check with its restart.
macOS's disk image tool, git and GitHub's own tool are small stand-ins here
that keep everything in a temporary folder: no drive is touched, nothing is
sent and nothing is restarted."""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests.test_setup_questions import Flow

from assistant import (
    alerts, backups, closing_check, config, credentials, heartbeat, hooks, install_steps, json_state, main as program,
    orb_controls, private_logs, setup_record, setup_steps, system_check, upkeep)

DAY = 86400
NOW = datetime(2031, 3, 5, 10, 0).timestamp()          # a Wednesday morning
WORDS = "made up words for a test"                      # the drive's password
KEY = "test-token-brave-0123456789"                     # made up

HDIUTIL = """import json, os, shutil, sys
a = sys.argv[1:]
world = os.path.dirname(os.path.abspath(sys.argv[0]))
with open(os.path.join(world, "asked"), "a") as f:
    f.write(json.dumps(["hdiutil", *a]) + "\\n")
if a[0] == "create":
    words = sys.stdin.read()
    assert "-encryption" in a and "-stdinpass" in a
    to = a[-1]
    shutil.copytree(a[a.index("-srcfolder") + 1], to + ".in", symlinks=True)
    open(to, "w").write(json.dumps([to + ".in", words]))
elif a[0] == "attach":
    inside, words = json.load(open(a[1]))
    if words != sys.stdin.read() or os.path.exists(os.path.join(world, "broken")):
        sys.exit(1)
    shutil.copytree(inside, a[a.index("-mountpoint") + 1], symlinks=True, dirs_exist_ok=True)
    if os.path.exists(os.path.join(world, "altered")):
        open(os.path.join(a[a.index("-mountpoint") + 1], "Read me first.txt"), "a").write("x")
elif a[0] == "detach":
    shutil.rmtree(a[1])
"""
GIT = """import hashlib, os, shutil, sys
a = sys.argv[1:]
while a and a[0] in ("-c", "-C"):
    a = a[2:]
def every(at="."):
    return sorted(os.path.join(d, f) for d, _, fs in os.walk(at) for f in fs if ".git" not in d.split(os.sep))
def total():
    return hashlib.sha1(b"".join(f.encode() + open(f, "rb").read() for f in every())).hexdigest()
def head():
    return open(".git/head").read() if os.path.exists(".git/head") else ""
def there(at):
    return open(at + ".head").read() if os.path.exists(at + ".head") else ""
def base(now=None):
    if now is not None: open(".git/base", "w").write(now)
    return open(".git/base").read() if os.path.exists(".git/base") else ""
def put(at, to):
    if to != ".": shutil.rmtree(to, ignore_errors=True)
    shutil.copytree(at, to, ignore=shutil.ignore_patterns(".git"), dirs_exist_ok=True)
if a[0] == "init": os.mkdir(".git")
elif a[0] == "status": print("" if total() == head() else " M x")
elif a[0] == "commit": open(".git/head", "w").write(total())
elif a[0] == "rev-parse": print(head())
elif a[0] == "push":
    to = a[2]
    if os.path.exists(to + ".down"): sys.exit("! [remote rejected] HEAD -> main (Internal Server Error)")
    if there(to) != base(): sys.exit("! [rejected] HEAD -> main (fetch first)")
    put(".", to); open(to + ".head", "w").write(base(head()))
elif a[0] == "ls-remote": print(there(a[1]) + "\\trefs/heads/main" if there(a[1]) else "")
elif a[0] == "clone":
    if a[-1] != "." and os.path.exists(a[-2] + ".cut"): sys.exit("the connection dropped")
    put(a[-2], a[-1])
    if a[-1] == ".": os.mkdir(".git"); open(".git/head", "w").write(base(there(a[-2])))
"""
GH = """import json, os, sys
a, world = sys.argv[1:], os.path.dirname(os.path.abspath(sys.argv[0]))
with open(os.path.join(world, "asked"), "a") as f:
    f.write(json.dumps(["gh", *a]) + "\\n")
at = os.path.join(world, "github.json")
st = json.load(open(at)) if os.path.exists(at) else {"in": True, "repo": None}
if a[:2] == ["auth", "token"]: sys.exit(0 if st["in"] else 1)
p = a[3]
if p == "user": print(json.dumps({"login": "sam-example"}))
elif p == "user/repos":
    name = next(x for x in a if x.startswith("name="))[5:]
    st["repo"] = {"id": 7, "full_name": "sam-example/" + name, "private": "private=true" in a, "fork": False}
    json.dump(st, open(at, "w")); print(json.dumps(st["repo"]))
elif p.endswith("/branches"): print(json.dumps(st.get("branches", [])))
elif st["repo"] and p == "repos/" + st["repo"]["full_name"]: print(json.dumps(st["repo"]))
else: sys.exit("gh: Not Found (HTTP 404)")
"""


class World(Flow):
    """Notes, a drive and a GitHub account, all made up."""

    def setUp(self):
        super().setUp()
        self.world = Path(tempfile.mkdtemp(prefix="world-")).resolve()
        self.addCleanup(shutil.rmtree, self.world, ignore_errors=True)
        for name, code in (("hdiutil", HDIUTIL), ("git", GIT), ("gh", GH), ("xcode-select", "")):
            tool = self.world / name
            tool.write_text(f"#!{sys.executable}\n{code}")
            tool.chmod(0o755)
        self.stick, self.other = (backups.Drive(self.world / n, n, 5 * 10 ** 9) for n in ("Stick", "Other"))
        for d in (self.stick, self.other):
            d.path.mkdir()
        self.plugged, self.changes = [self.stick], []
        backups._stopping.clear()
        for what, to in (("HDIUTIL", self.world / "hdiutil"), ("GIT", self.world / "git"), ("ROOM", 0),
                         ("XCODE", self.world / "xcode-select"), ("SITE", f"{self.world}/remote-"),
                         ("_gh", lambda: str(self.world / "gh")), ("drives", lambda: list(self.plugged)),
                         ("program_changes", lambda: list(self.changes))):
            p = mock.patch.object(backups, what, to)
            p.start()
            self.addCleanup(p.stop)
        self.notes.mkdir(parents=True, exist_ok=True)
        self.put("CLAUDE.md", "You're Juniper.\n")
        self.put("Home/To do.md", "- bread\n")
        (self.notes / "photo.png").write_bytes(b"\x89PNG\xff\xfe")
        credentials.put("brave-search", KEY)

    def put(self, name, text):
        path = self.notes / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def asked(self, tool):
        at = self.world / "asked"
        return [a[1:] for a in map(json.loads, at.read_text().splitlines()) if a[0] == tool] if at.exists() else []

    def drive_on(self):
        credentials.put(backups.SECRET, WORDS)
        where = {"on": True, "id": backups.claim(self.stick), "name": "Stick"}
        config.apply(backups={"drive": where})
        return where

    def github_on(self):
        repo, number = backups.repository("sam-example", "assistant-backup")
        where = {"on": True, "repo": repo, "number": number}
        config.apply(backups={"github": where})
        return where

    def github(self, **what):
        at = self.world / "github.json"
        st = json.loads(at.read_text())
        st["repo"].update(what)
        at.write_text(json.dumps(st))

    def on_the_drive(self):
        return sorted(p.name for p in (self.stick.path / backups.FOLDER).glob("Backup *.dmg"))

    def sent(self):
        root = self.world / "remote-sam-example" / "assistant-backup.git"
        return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}

    def far(self, what, repo="assistant-backup"):
        return self.world / "remote-sam-example" / f"{repo}.git.{what}"

    def fails(self, kind, where, **how):
        with self.assertRaises(backups.Failed) as got:
            backups.make(kind, where, **how)
        return got.exception


class ToADrive(World):
    def test_everything_goes_in_but_the_saved_keys(self):
        private_logs.write(private_logs.HOME / "logs" / "assistant.log", "x\n")
        got = backups.make("drive", self.drive_on(), now=NOW)
        self.assertEqual(self.on_the_drive(), ["Backup 2031-03-05 1000.dmg"])
        inside = Path(json.loads((self.stick.path / backups.FOLDER / self.on_the_drive()[0]).read_text())[0])
        self.assertFalse(inside.is_relative_to(self.stick.path))            # the stand-in's own copy, gone with the work folder
        self.assertEqual((got["good_at"], got["compared_at"], got["why"]), (NOW, NOW, ""))
        self.assertEqual({p.name for p in backups._folder().iterdir()}, {"state.json", "lock"})       # nothing left behind

    def test_whats_gathered(self):
        private_logs.write(private_logs.HOME / "logs" / "assistant.log", "x\n")
        private_logs.write(private_logs.HOME / "phone" / "devices.json", "{}")          # a phone taken off never comes back with a backup
        for name in ("house.json", "people/sam.json", "kept/sam/spot.json", "places.json", "keep/places/last.json"):
            private_logs.write(private_logs.HOME / "location" / name, "{}")             # they were told it's in no backup
        os.symlink("CLAUDE.md", self.notes / "link.md")
        to = private_logs.owner_only(self.world / "to")
        got = backups._everything(to)
        self.assertEqual(got.sums["Notes/link.md"], "to CLAUDE.md")
        for name in ("Notes/CLAUDE.md", "Notes/Home/To do.md", "Notes/photo.png", "Settings and records/settings.json",
                     "Settings and records/logs/assistant.log", "Read me first.txt"):
            self.assertIn(name, got.sums)
        self.assertEqual([n for n in got.sums if "secrets" in n or "backups" in n or "/phone/" in n or "location" in n or n.endswith(".lock")],
                         [])
        for p in to.rglob("*"):
            if p.is_file():
                self.assertNotIn(KEY.encode(), p.read_bytes(), p)
        self.assertEqual(backups._sums(to), got.sums)

    def test_the_password_is_never_in_a_commands_words(self):
        backups.make("drive", self.drive_on())
        self.assertTrue(self.asked("hdiutil"))
        self.assertNotIn(WORDS, (self.world / "asked").read_text())

    def test_a_slow_tool_is_told_the_password_once(self):
        slow = self.world / "slow"
        slow.write_text(f"#!{sys.executable}\nimport sys, time\ntime.sleep(1.2)\nprint(sys.stdin.read())\n")
        slow.chmod(0o755)
        self.assertEqual(backups._run([slow], WORDS).stdout.strip(), WORDS)

    def test_one_that_doesnt_open_or_isnt_the_same_isnt_counted(self):
        where = self.drive_on()
        backups.make("drive", where, now=NOW - DAY)
        for how, said in (("broken", "didn't open again"), ("altered", "isn't the same")):
            (self.world / how).touch()
            e = self.fails("drive", where, now=NOW)
            (self.world / how).unlink()
            self.assertIn(said, str(e))
            self.assertTrue(e.urgent)
        self.assertEqual(self.on_the_drive(), ["Backup 2031-03-04 1000.dmg"])         # the good one from before stays
        self.assertFalse((self.stick.path / backups.FOLDER / ".making.dmg").exists())
        self.assertEqual(backups.known("drive")["good_at"], NOW - DAY)
        self.assertIn("isn't working", backups.trouble("drive", NOW))

    def test_the_drive_is_known_by_whats_on_it(self):
        where = self.drive_on()
        self.plugged = [backups.Drive(self.stick.path.rename(self.world / "Renamed"), "Renamed", 1)]
        self.assertEqual(backups.place(where["id"]), self.world / "Renamed" / backups.FOLDER)
        self.plugged = [self.other]
        self.assertIsNone(backups.place(where["id"]))
        self.assertIsNone(backups.place(""))
        self.assertIn("isn't plugged in", str(self.fails("drive", where)))
        self.assertEqual(list(self.other.path.iterdir()), [])               # and nothing is put on another one

    def test_somebody_elses_backups_on_the_drive_are_left_alone(self):
        first = backups.claim(self.stick)
        self.assertEqual(backups.claim(self.stick), first)                   # its own, from a try before
        (backups._folder() / "state.json").unlink()
        second = backups.claim(self.stick)
        self.assertNotEqual(first, second)
        self.assertEqual(backups.place(second).name, backups.FOLDER + " 2")
        self.assertEqual(backups.claim(self.stick, first), first)

    def test_this_macs_own_disk_is_never_a_drive(self):
        for real in (backups.drives,):
            self.assertEqual(real(), [self.stick])
        with mock.patch.object(backups, "VOLUMES", self.world):
            self.assertEqual(REAL_DRIVES(), [])                              # folders on the same disk as home

    def test_which_ones_are_kept(self):
        folder = self.world / "kept"
        folder.mkdir()
        start = datetime(2029, 1, 1, 4, 0).timestamp()
        for n in range(800):
            (folder / f"Backup {datetime.fromtimestamp(start + n * DAY):%Y-%m-%d %H%M}.dmg").touch()
        (folder / "Backup of my own.dmg").touch()
        backups._older(folder)
        left = sorted(p.name for p in folder.iterdir())
        self.assertIn("Backup of my own.dmg", left)                          # only its own are ever taken away
        self.assertEqual(len(left), 1 + 14 + 11)                             # two weeks, and the first of the 11 months before
        self.assertIn("Backup 2030-04-01", " ".join(left))

    def test_no_room_on_this_mac_and_a_folder_that_cant_be_read(self):
        with mock.patch.object(backups, "ROOM", 10 ** 18):
            self.assertIn("enough free space on this Mac", str(self.fails("drive", self.drive_on())))
        (self.notes / "Home").chmod(0)
        self.addCleanup((self.notes / "Home").chmod, 0o700)
        got = backups.make("drive", config.load()["backups"]["drive"])
        self.assertEqual((got["missed"], got["shut"]), (0, ["Notes/Home"]))
        self.assertIn("without 1 folder that can't be looked into", backups.problems()[0])

    def test_one_with_no_notes_in_it_is_never_a_good_one(self):
        where = self.drive_on()
        self.addCleanup(self.notes.chmod, 0o700)
        self.notes.chmod(0)
        self.assertIn("the notes folder can't be looked into", str(self.fails("drive", where)))
        self.notes.chmod(0o700)
        shutil.rmtree(self.notes)
        self.notes.mkdir()
        self.assertIn("nothing in the notes folder", str(self.fails("drive", where)))
        self.assertEqual(self.on_the_drive(), [])

    def test_whats_only_true_of_this_mac_or_left_by_a_drive_stays_out(self):
        self.put("Home/._To do.md", "x")                                     # hdiutil leaves these out by itself
        closing_check.heard_now("f13")
        closing_check.arm(NOW)
        got = backups._everything(private_logs.owner_only(self.world / "to"))
        self.assertEqual([n for n in got.sums if "._" in n or "upkeep" in n], [])

    def test_macos_not_letting_it_use_the_drive(self):
        where = self.drive_on()
        with mock.patch.object(os, "listdir", side_effect=PermissionError):
            self.assertIn("Removable Volumes", str(self.fails("drive", where)))
        self.plugged = [self.other]                                          # a Time Machine drive, say, with theirs taken out
        with mock.patch.object(os, "listdir", side_effect=PermissionError):
            self.assertIn("Stick isn't plugged in", str(self.fails("drive", where)))


REAL_DRIVES = backups.drives


class ToGitHub(World):
    def test_text_goes_and_the_rest_stays_home(self):
        private_logs.write(private_logs.HOME / "logs" / "assistant.log", "x\n")
        self.put(".obsidian/app.json", "{}")
        got = backups.make("github", self.github_on(), by="setup")
        self.assertEqual(set(self.sent()), {"README.md", "Notes/CLAUDE.md", "Notes/Home/To do.md",
                                            "Settings and records/settings.json"})
        self.assertEqual((got["missed"], got["held"]), (1, []))              # the photo
        self.assertTrue(got["compared_at"])
        made = next(a for a in self.asked("gh") if "user/repos" in a)
        self.assertIn("private=true", made)

    def test_a_file_with_a_password_in_it_stays_as_it_last_was(self):
        self.put("Wifi.md", "ask Sam\n")
        where = self.github_on()
        backups.make("github", where)
        self.put("Wifi.md", "password: Sunny-Example-9931-xkq\n")
        self.put("Keys.md", f"it's {KEY}, I think\n")
        got = backups.make("github", where)
        self.assertEqual(sorted(got["held"]), ["Notes/Keys.md", "Notes/Wifi.md"])
        self.assertEqual(self.sent()["Notes/Wifi.md"], b"ask Sam\n")
        self.assertNotIn("Notes/Keys.md", self.sent())
        self.assertNotIn(KEY.encode(), b"".join(self.sent().values()))
        said = " ".join(backups.describe())
        self.assertIn("2 seem to have a password", said)
        self.assertNotIn("Wifi", said)                                       # which ones is only said at the Mac

    def test_what_went_here_goes_there(self):
        where = self.github_on()
        backups.make("github", where)
        (self.notes / "Home" / "To do.md").unlink()
        (self.notes / "CLAUDE.md").rename(self.notes / "x.md")
        (self.notes / "x.md").rename(self.notes / "claude.md")               # another capital letter, one file on a Mac
        backups.make("github", where, by="setup")
        self.assertEqual({n for n in self.sent() if n.startswith("Notes")}, {"Notes/claude.md"})

    def test_nothing_goes_unless_its_the_same_one_and_private(self):
        where = self.github_on()
        backups.make("github", where)
        was = self.sent()
        self.put("New.md", "x\n")
        for change, said in (({"private": False}, "isn't private any more"), ({"id": 9, "private": True}, "isn't the one setup made")):
            self.github(**change)
            e = self.fails("github", where)
            self.assertIn(said, str(e))
            self.assertTrue(e.urgent)
            self.assertEqual(self.sent(), was)
        (self.world / "github.json").unlink()
        self.assertIn("isn't there", str(self.fails("github", where)))

    def test_nothing_is_written_over(self):
        where = self.github_on()
        backups.make("github", where)
        self.far("head").write_text("somebody else's")
        self.put("New.md", "x\n")
        self.assertIn("didn't come from here", str(self.fails("github", where)))
        for a in self.asked("git"):
            self.assertNotIn("--force", a)

    def test_github_having_trouble_isnt_somebody_elses_work(self):
        where = self.github_on()
        backups.make("github", where)
        self.far("down").touch()
        self.put("New.md", "x\n")
        e = self.fails("github", where)
        self.assertEqual((str(e), e.urgent), ("GitHub turned it down", False))
        self.far("down").unlink()
        backups.make("github", where)
        self.assertIn("Notes/New.md", self.sent())

    def test_it_goes_on_from_whats_there_when_its_own_folder_is_gone(self):
        self.put("Wifi.md", "ask Sam\n")
        where = self.github_on()
        backups.make("github", where)
        shutil.rmtree(backups._folder())                                     # as on a new Mac
        self.put("Wifi.md", "password: Sunny-Example-9931-xkq\n")
        self.put("New.md", "x\n")
        got = backups.make("github", where)
        self.assertEqual(got["held"], ["Notes/Wifi.md"])
        self.assertEqual((self.sent()["Notes/New.md"], self.sent()["Notes/Wifi.md"]), (b"x\n", b"ask Sam\n"))

    def test_one_that_was_cut_off_doesnt_stop_the_next(self):
        where = self.github_on()
        backups.make("github", where)
        git = backups._folder() / "github" / ".git"
        (git / "refs" / "heads").mkdir(parents=True)
        for name in ("index.lock", "HEAD.lock", "refs/heads/main.lock"):
            (git / name).touch()
        backups.make("github", where)
        self.assertEqual(list(git.rglob("*.lock")), [])

    def test_a_file_thats_a_folder_now_and_the_other_way_round(self):
        self.put("Ideas", "one\n")
        where = self.github_on()
        backups.make("github", where)
        (self.notes / "Ideas").unlink()
        self.put("Ideas/one.md", "one\n")
        shutil.rmtree(self.notes / "Home")
        self.put("Home", "now a file\n")
        backups.make("github", where)
        self.assertEqual({n for n in self.sent() if n.startswith("Notes")}, {"Notes/CLAUDE.md", "Notes/Ideas/one.md", "Notes/Home"})

    def test_what_cant_be_read_just_now_stays_there(self):
        self.put("Other.md", "x\n")
        where = self.github_on()
        backups.make("github", where)
        for name in ("Home", "Other.md"):
            self.addCleanup((self.notes / name).chmod, 0o700)
            (self.notes / name).chmod(0)
        got = backups.make("github", where)
        self.assertEqual((got["shut"], got["missed"]), (["Notes/Home"], 2))  # the photo and the file
        self.assertLessEqual({"Notes/Home/To do.md", "Notes/Other.md"}, set(self.sent()))

    def test_a_name_thats_taken(self):
        self.github_on()
        (backups._folder() / "state.json").unlink()
        self.assertEqual(backups.repository("sam-example", "assistant-backup"), ("sam-example/assistant-backup", 7))     # empty
        (backups._folder() / "state.json").unlink()
        at = self.world / "github.json"
        at.write_text(json.dumps({**json.loads(at.read_text()), "branches": [{"name": "main"}]}))
        with self.assertRaises(backups.Failed):
            backups.repository("sam-example", "assistant-backup")
        self.assertEqual(backups.repository("sam-example", "assistant-backup", 7)[1], 7)       # unless it's this one's
        self.github(private=False)
        at.write_text(json.dumps({**json.loads(at.read_text()), "branches": []}))
        with self.assertRaises(backups.Failed):
            backups.repository("sam-example", "assistant-backup")

    def test_whats_missing_before_it_can(self):
        self.assertEqual(backups.account(), ("sam-example", ""))
        (self.world / "github.json").write_text(json.dumps({"in": False, "repo": None}))
        self.assertEqual(backups.account(), ("", backups.NOT_IN))
        with mock.patch.object(backups, "_gh", return_value=""):
            self.assertEqual(backups.account(), ("", backups.NO_GH))
        (self.world / "xcode-select").write_text(f"#!{sys.executable}\nraise SystemExit(2)\n")
        self.assertEqual(backups.account(), ("", backups.NO_GIT))


class EachDay(World):
    def test_once_a_day_from_three_on(self):
        where = self.drive_on()
        three = datetime(2031, 3, 5, 3, 0).timestamp()
        backups.make("drive", where, now=three - 10 * 3600)
        self.assertFalse(backups.due("drive", three - 60))
        self.assertTrue(backups.due("drive", three))
        self.assertEqual(backups.run_due(three), {"drive": ""})
        self.assertEqual(backups.run_due(three + 3600), {})
        self.assertTrue(backups.due("drive", three + DAY))

    def test_the_program_makes_one_right_after_setup_did(self):
        backups.make("drive", self.drive_on(), by="setup", now=NOW)
        self.assertEqual(backups.run_due(NOW + 60), {"drive": ""})
        self.assertEqual(backups.run_due(NOW + 120), {})

    def test_one_thats_out_is_made_when_its_back(self):
        backups.make("drive", self.drive_on(), now=NOW)
        self.plugged = []
        late = NOW + 2 * DAY
        self.assertEqual(backups.run_due(late), {})
        self.assertEqual(backups.problems(late), [])                         # a day or two isn't trouble
        self.plugged = [self.stick]
        self.assertEqual(backups.run_due(late + 60), {"drive": ""})
        self.plugged = []
        backups.run_due(late + 4 * DAY)
        self.assertIn("isn't plugged in", backups.problems(late + 4 * DAY)[0])

    def test_one_that_failed_waits_an_hour_and_never_stops_the_other(self):
        self.drive_on()
        self.github_on()
        (self.world / "broken").touch()
        did = backups.run_due(NOW)
        self.assertIn("didn't open again", did["drive"])
        self.assertEqual(did["github"], "")
        self.assertEqual(backups.run_due(NOW + 60), {})
        (self.world / "broken").unlink()
        self.assertEqual(backups.run_due(NOW + 3700), {"drive": ""})
        self.assertEqual(backups.problems(NOW + 3700), [])

    def test_something_urgent_stays_said_until_one_works(self):
        backups.make("drive", self.drive_on(), now=NOW)
        (self.world / "broken").touch()
        backups.run_due(NOW + DAY)
        (self.world / "broken").unlink()
        self.plugged = []                                                    # out, which alone would be no trouble yet
        backups.run_due(NOW + DAY + 3700)
        self.assertIn("didn't open again", backups.problems(NOW + DAY + 3700)[0])
        self.plugged = [self.stick]
        backups.run_due(NOW + DAY + 3800)
        self.assertEqual(backups.problems(NOW + DAY + 3800), [])

    def test_stopping_leaves_it_off_cleanly(self):
        where = self.drive_on()
        backups._stopping.set()
        self.addCleanup(backups._stopping.clear)
        with self.assertRaises(backups.Interrupted):
            backups.make("drive", where)
        self.assertEqual(self.on_the_drive(), [])
        self.assertEqual(backups.known("drive"), {})                         # not a failure to tell anyone about

    def test_no_conversation_reaches_the_password(self):
        self.drive_on()
        at = str(private_logs.HOME / "secrets" / backups.SECRET)
        self.assertNotEqual(hooks.check("Bash", {"command": f"cat {at}"}, str(self.notes)), "")
        self.assertNotIn(WORDS, "".join(f.read_text(errors="replace") for f in private_logs.HOME.rglob("*")
                                        if f.is_file() and f.name != backups.SECRET))


class TheOwnerHears(World):
    def setUp(self):
        super().setUp()
        self.told = alerts.owner
        self.told.return_value = {"mac": True}
        self.told.reset_mock()

    def test_once_then_after_a_week_and_when_its_back(self):
        backups.make("drive", self.drive_on(), now=NOW)
        st = {}
        self.assertEqual(upkeep.check_backups(NOW + DAY, st), {})
        self.assertEqual(upkeep.check_backups(NOW + 4 * DAY, st), {"drive": "told"})
        self.assertIn("The last backup to your drive is from Wednesday, March 5", self.told.call_args.args[1])
        self.assertEqual(upkeep.check_backups(NOW + 5 * DAY, st), {})
        self.assertEqual(upkeep.check_backups(NOW + 12 * DAY, st), {"drive": "told"})
        backups.make("drive", config.load()["backups"]["drive"], now=NOW + 12 * DAY)
        with mock.patch.object(upkeep, "_quiet") as quiet:
            self.assertEqual(upkeep.check_backups(NOW + 12 * DAY + 60, st), {"drive": "back"})
        quiet.assert_called_once()
        self.assertEqual(self.told.call_count, 2)

    def test_something_new_and_urgent_is_told_at_once(self):
        where = self.github_on()
        backups.make("github", where, now=NOW)
        st = {}
        self.assertEqual(upkeep.check_backups(NOW + 4 * DAY, st), {"github": "told"})
        self.github(private=False)
        self.fails("github", where, now=NOW + 4 * DAY)
        self.assertEqual(upkeep.check_backups(NOW + 4 * DAY + 60, st), {"github": "told"})
        self.assertIn("isn't private any more", self.told.call_args.args[1])
        self.assertEqual(upkeep.check_backups(NOW + 4 * DAY + 120, st), {})

    def test_one_that_couldnt_be_told_is_tried_again_and_off_is_quiet(self):
        backups.make("drive", self.drive_on(), now=NOW)
        self.told.return_value = {"mac": False}
        st = {}
        upkeep.check_backups(NOW + 4 * DAY, st)
        upkeep.check_backups(NOW + 4 * DAY + 3600, st)
        self.assertEqual(self.told.call_count, 2)
        config.apply(backups={"drive": {"on": False, "id": "", "name": ""}})
        self.assertEqual(upkeep.check_backups(NOW + 9 * DAY, st), {})
        self.assertEqual(self.told.call_count, 2)

    def test_the_self_check_says_how_they_are(self):
        self.assertIn("Backups are off", system_check.run("backups"))
        now = time.time()
        backups.make("drive", self.drive_on(), now=now)
        said = system_check.run("backups")
        self.assertIn("opened again and compared", said)
        self.assertNotIn("Needs doing", said)
        self.assertIn("backup to your drive", system_check.run("backups", now + 5 * DAY))
        self.assertTrue(any("backup" in p for p in system_check.recap_problems(now + 5 * DAY)))


class InSetup(World):
    """The step's own questions."""

    def test_a_drive_is_tried_before_its_switched_on(self):
        s = self.session("backups")
        s.answer("yes")
        self.assertEqual([p.word or p.value for p in s.question.picks], ["Stick", "look again", "later"])
        self.assertEqual(s.question.keep, "later")
        s.answer("1")
        with self.assertRaises(Exception):
            s.answer("too short")
        s.answer(WORDS)
        s.answer("something else")                                           # not the same twice
        s.answer(WORDS)
        s.answer(WORDS)
        self.assertEqual(s.question.key, "backups.github")
        now = config.load()["backups"]["drive"]
        self.assertEqual((now["on"], now["name"]), (True, "Stick"))
        self.assertEqual(credentials.get(backups.SECRET), WORDS)
        self.assertEqual(len(self.on_the_drive()), 1)
        s.answer("no")
        self.assertIn("backups", s.done)
        self.assertNotIn(WORDS, " ".join(self.said) + json.dumps(setup_record.added()))
        self.assertEqual({e["kind"] for e in setup_record.added()} & {"key", "elsewhere"}, {"key", "elsewhere"})
        self.assertEqual(setup_steps.set_to(setup_steps.find("backup drive"), {"done": ["backups"], "answers": {}, "when": {}}), "Stick")

    def test_nothing_is_saved_from_one_that_didnt_work(self):
        (self.world / "broken").touch()
        s = self.session("backups")
        for a in ("yes", "Stick", WORDS, WORDS):
            s.answer(a)
        self.assertEqual(s.question.key, "backups.which")
        self.assertIn("didn't open again", s.question.about[0])
        s.answer("")
        self.assertFalse(config.load()["backups"]["drive"]["on"])
        self.assertEqual(credentials.get(backups.SECRET), "")

    def test_a_try_that_fails_takes_nothing_from_what_was_on(self):
        self.through("backups", "yes", "Stick", WORDS, WORDS, "yes", "")
        was, knew = config.load()["backups"], {k: backups.known(k) for k in ("drive", "github")}
        self.plugged.append(self.other)
        (self.world / "broken").touch()
        self.far("cut", "another").touch()
        self.through("backups", "yes", "Other", WORDS, WORDS, "later", "yes", "another", "none")
        (self.world / "broken").unlink()
        self.assertEqual(config.load()["backups"], was)
        self.assertEqual({k: backups.known(k) for k in ("drive", "github")}, knew)
        self.assertEqual(backups.problems(), [])
        self.github(full_name="sam-example/assistant-backup", id=7)
        self.put("New.md", "x\n")
        self.assertEqual(backups.run_due(), {"drive": "", "github": ""})      # and both go on
        self.assertIn("Notes/New.md", self.sent())

    def test_trying_again_in_the_same_place(self):
        self.far("x").parent.mkdir()
        self.far("cut").touch()
        (self.world / "broken").touch()
        s = self.session("backups")
        for a in ("yes", "Stick", WORDS, WORDS):
            s.answer(a)
        (self.world / "broken").unlink()
        for a in ("Stick", WORDS, WORDS, "yes", ""):
            s.answer(a)
        self.assertIn("didn't come down again", s.question.about[0])
        self.far("cut").unlink()
        at = self.world / "github.json"
        at.write_text(json.dumps({**json.loads(at.read_text()), "branches": [{"name": "main"}]}))
        s.answer("")
        self.assertIn("backups", s.done)
        self.assertEqual([p.name for p in self.stick.path.iterdir()], [backups.FOLDER])

    def test_off_and_on_again_goes_on_in_the_same_folder(self):
        self.through("backups", "yes", "Stick", WORDS, WORDS, "no")
        self.through("backups", "no", "no")
        self.through("backups", "yes", "Stick", WORDS + "!", WORDS + "!", "no")
        self.assertEqual([p.name for p in self.stick.path.iterdir()], [backups.FOLDER])
        self.assertIn("The older ones there still open with the password they were made with", " ".join(self.said))

    def test_return_keeps_the_drive_and_the_password(self):
        self.through("backups", "yes", "Stick", WORDS, WORDS, "no")
        was = config.load()["backups"]["drive"]
        self.through("backups", "", "", "", "")                              # yes, that one, the saved password, no GitHub
        self.assertEqual(config.load()["backups"]["drive"], was)
        self.assertEqual(credentials.get(backups.SECRET), WORDS)
        there = self.on_the_drive()                                          # one, or two if the minute turned: they're named by it
        self.assertTrue(there)
        self.through("backups", "no", "")
        self.assertFalse(config.load()["backups"]["drive"]["on"])
        self.assertEqual(credentials.get(backups.SECRET), "")
        self.assertEqual(self.on_the_drive(), there)                         # what's on the drive stays

    def test_moving_to_another_drive_asks_for_a_password_again(self):
        self.through("backups", "yes", "Stick", WORDS, WORDS, "no")
        self.plugged.append(self.other)
        s = self.session("backups")
        s.answer("")
        s.answer("Other")
        s.answer("")                                                         # Return here leaves it for later
        self.assertEqual(s.question.key, "backups.github")
        self.assertEqual(config.load()["backups"]["drive"]["name"], "Stick")

    def test_what_a_backup_brought_back_needs_its_password_again(self):
        self.through("backups", "yes", "Stick", WORDS, WORDS, "no")
        credentials.forget(backups.SECRET)
        self.through("backups", "", "", "", "")
        self.assertIn("No backup is made until it has its password", " ".join(self.said))

    def test_github(self):
        s = self.through("backups", "no", "yes", "")
        now = config.load()["backups"]["github"]
        self.assertEqual(now, {"on": True, "repo": "sam-example/assistant-backup", "number": 7})
        self.assertIn("backups", s.done)
        self.assertIn("Notes/CLAUDE.md", self.sent())
        self.through("backups", "no", "", "")                                # Return all the way keeps it
        self.assertEqual(config.load()["backups"]["github"], now)
        self.through("backups", "no", "no")
        self.assertFalse(config.load()["backups"]["github"]["on"])

    def test_github_with_something_missing(self):
        (self.world / "xcode-select").write_text(f"#!{sys.executable}\nimport pathlib, sys\nat = pathlib.Path(__file__).parent / 'tools'\n"
                                                 "if '--install' in sys.argv: at.touch()\nsys.exit(0 if at.exists() else 2)\n")
        (self.world / "github.json").write_text(json.dumps({"in": False, "repo": None}))
        s = self.session("backups")
        s.answer("no")
        s.answer("yes")
        self.assertEqual(s.question.key, "backups.git")
        self.assertFalse(s.question.look()[1])
        s.answer("get them")
        self.assertIn("gh auth login", s.question.about[0])
        s.answer("no")
        self.assertIn("backups", s.left)
        self.assertFalse(config.load()["backups"]["github"]["on"])


class TheLastCheck(World):
    def setUp(self):
        super().setUp()
        self.agents[:] = ["main", "watchdog"]

    def test_only_whats_been_seen_to_work_is_called_tested(self):
        tested, not_yet, _ = closing_check.summary()
        said = " ".join(tested)
        self.assertIn("Claude: signed in", said)
        for word in ("talk key", "email", "backup", "restart"):
            self.assertNotIn(word, said.lower())
            self.assertIn(word, " ".join(not_yet).lower())
        backups.make("drive", self.drive_on())
        closing_check.heard_now(config.load()["ptt_key"])
        with mock.patch.object(alerts, "email_ready", return_value=True):
            tested, not_yet, _ = closing_check.summary()
        said = " ".join(tested)
        for part in ("heard in setup on", "a test one arrived", "opened again and compared"):
            self.assertIn(part, said)
        self.assertIn("the backup to GitHub: it's off", not_yet)
        config.apply(ptt_key="f19")                                          # another key since then
        self.assertNotIn("heard in setup", " ".join(closing_check.summary()[0]))

    def test_it_ends_with_a_restart_of_their_own(self):
        s = self.through("last check", "restart")
        self.assertIn("last check", s.done)
        self.assertTrue(closing_check.armed())
        self.assertIn("choose Restart in the Apple menu", " ".join(self.said))
        s = self.session("last check")
        self.assertEqual(s.question.keep, "done")

    def test_not_now_leaves_it_and_no_start_has_no_restart(self):
        self.assertIn("last check", self.through("last check", "later").left)
        self.agents.clear()
        s = self.session("last check")
        self.assertEqual([p.value for p in s.question.picks], ["again", "done"])
        s.answer("")
        self.assertIn("last check", s.done)

    def test_it_waits_for_what_was_only_just_started(self):
        with mock.patch.object(closing_check, "missing", return_value=["the orb"]):
            s = self.session("last check")
            self.assertEqual(s.question.kind, "watch")
            self.assertEqual(s.question.look(), (("Starting: the orb",), False))
            closing_check.missing.return_value = []
            self.assertTrue(s.question.look()[1])
            s.watched()
        self.assertEqual(s.question.key, "last check")


REAL_MISSING = closing_check.missing


class TheRestart(World):
    def setUp(self):
        super().setUp()
        self.agents[:] = ["main", "watchdog"]
        self.missing = closing_check.missing                                 # Typed.setUp's stand-in
        p = mock.patch.object(alerts, "notify")
        self.notified = p.start()
        self.addCleanup(p.stop)
        closing_check.arm(NOW)

    def test_nothing_until_the_mac_was_started_again(self):
        self.assertIsNone(closing_check.look(NOW + 60))
        closing_check.boot.return_value = ""                                 # it couldn't be told
        self.assertIsNone(closing_check.look(NOW + 60))
        self.notified.assert_not_called()

    def test_it_all_came_back(self):
        closing_check.boot.return_value = "the next start"
        self.missing.return_value = ["the orb"]
        self.assertEqual(closing_check.look(NOW + 60), "waiting")
        self.missing.return_value = []
        self.assertEqual(closing_check.look(NOW + 120), "back")
        self.assertEqual(self.notified.call_args.args[0], closing_check.TITLE_BACK)
        self.assertIsNone(closing_check.look(NOW + 180))                     # said once
        self.assertEqual(closing_check.came_back(), NOW + 120)
        self.assertIn("came back after a restart", closing_check.now_words())

    def test_something_didnt(self):
        closing_check.boot.return_value = "the next start"
        self.missing.return_value = ["the orb"]
        closing_check.look(NOW + 60, 50)
        self.assertEqual(closing_check.look(NOW + 9999, 60), "waiting")      # it was asleep
        self.assertEqual(closing_check.look(NOW + 9999, 50 + closing_check.GIVE_S), "missing")
        self.assertIn("the orb", self.notified.call_args.args[1])
        self.assertEqual((closing_check.came_back(), closing_check.not_back()), (0.0, ["the orb"]))
        step = setup_steps.STEPS[-1]
        self.assertFalse(step.stands({}))                                    # so setup asks it again
        closing_check.arm(NOW + 999)
        self.assertTrue(step.stands({}))

    def test_restarted_once_more_before_it_was_over(self):
        self.missing.return_value = ["the orb"]
        closing_check.boot.return_value = "the next start"
        closing_check.look(NOW + 60, 50)
        closing_check.boot.return_value = "the one after"
        self.assertEqual(closing_check.look(NOW + 900, 400), "waiting")
        self.missing.return_value = []
        self.assertEqual(closing_check.look(NOW + 960, 460), "back")

    def test_it_goes_on_the_orbs_card(self):
        self.agents.append("orb")
        app = self.world / "Juniper.app"
        app.mkdir()
        closing_check.boot.return_value = "the next start"
        with mock.patch.object(config, "ORB_APP", app), mock.patch.object(orb_controls, "up", return_value=True), \
                mock.patch.object(install_steps, "installing", return_value=False):
            closing_check.look(NOW + 60)
        card = install_steps.record()
        self.assertEqual((card["what"], card["state"], card["title"], card["next"]),
                         ("setup", "done", closing_check.TITLE_BACK, "read"))
        self.notified.assert_not_called()

    def test_whats_missing(self):
        def beat(but=(), at=NOW):
            for name in heartbeat.RUNNERS:
                if name not in but:
                    heartbeat.beat(name, at)
        beat()
        self.assertEqual(REAL_MISSING(NOW - 60, NOW), [])
        self.assertEqual(REAL_MISSING(NOW + 1, NOW), ["the assistant itself"])         # beats from before the restart
        heartbeat.forget("backups")
        self.assertEqual(REAL_MISSING(0, NOW), ["the backup runner"])
        beat()
        heartbeat.forget(heartbeat.PHONE)                                    # its door is switched off
        self.assertEqual(REAL_MISSING(0, NOW), [])
        self.agents.append("orb")
        with mock.patch.object(orb_controls, "up", return_value=False):
            self.assertEqual(REAL_MISSING(0, NOW), ["the orb"])
        program.running_with_the_mac.side_effect = lambda: False             # started by hand proves nothing
        self.assertEqual(REAL_MISSING(0, NOW), ["the assistant itself"])


if __name__ == "__main__":
    unittest.main()
