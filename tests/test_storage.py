# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Owner-only files, and lists that mustn't be lost."""
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)

from assistant import json_state as js, private_logs as pl


def mode(p):
    return stat.S_IMODE(os.lstat(p).st_mode)


class Folder(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name) / "home"


class OwnerOnly(Folder):
    def test_every_folder_down_from_home_is_closed(self):
        old = os.umask(0)
        self.addCleanup(os.umask, old)
        with mock.patch.object(pl, "HOME", self.dir):
            pl.write(self.dir / "a" / "b" / "x", "hi")
            self.assertEqual([mode(p) for p in (self.dir, self.dir / "a", self.dir / "a" / "b")], [0o700] * 3)
            self.dir.chmod(0o755)
            pl.append(self.dir / "a" / "b" / "x", "hi")
            self.assertEqual(mode(self.dir), 0o700)
            self.dir.rename(self.dir.parent / "moved")
            self.dir.symlink_to(self.dir.parent / "moved")
            with self.assertRaises(PermissionError):
                pl.write(self.dir / "a" / "b" / "y", "hi")

    def test_files_and_folders_are_closed(self):
        old = os.umask(0)
        self.addCleanup(os.umask, old)
        pl.write(self.dir / "a" / "x", "hi")
        pl.append(self.dir / "a" / "log", "one")
        pl.append(self.dir / "a" / "log", "two\n")
        self.assertEqual((mode(self.dir / "a"), mode(self.dir / "a" / "x"), mode(self.dir / "a" / "log")),
                         (0o700, 0o600, 0o600))
        self.assertEqual((self.dir / "a" / "log").read_text(), "one\ntwo\n")

    def test_a_loosened_folder_is_closed_again(self):
        pl.write(self.dir / "x", "hi")
        self.dir.chmod(0o755)
        pl.write(self.dir / "x", "again")
        self.assertEqual(mode(self.dir), 0o700)

    def test_nothing_private_goes_through_a_link(self):
        real = self.dir.parent / "elsewhere"
        real.mkdir()
        self.dir.symlink_to(real)
        with self.assertRaises(PermissionError):
            pl.write(self.dir / "x", "hi")
        self.assertEqual(list(real.iterdir()), [])

    def test_a_failed_write_leaves_the_old_file_and_no_scraps(self):
        pl.write(self.dir / "x", "old")
        with mock.patch("os.replace", side_effect=OSError), self.assertRaises(OSError):
            pl.write(self.dir / "x", "new")
        self.assertEqual([(p.name, p.read_text()) for p in self.dir.iterdir()], [("x", "old")])

    def test_tighten(self):
        (self.dir / "in").mkdir(parents=True)
        (self.dir / "in" / "x").write_text("hi")
        (self.dir / "in" / "x").chmod(0o644)
        (self.dir / "in").chmod(0o755)
        outside = self.dir.parent / "outside"
        outside.write_text("hi")
        outside.chmod(0o644)
        (self.dir / "link").symlink_to(outside)
        self.assertFalse(pl.is_private(self.dir / "in" / "x"))
        self.assertEqual(pl.tighten(self.dir), 2)
        self.assertEqual(pl.open_entries(self.dir), [])
        self.assertTrue(pl.is_private(self.dir / "in" / "x"))
        self.assertEqual(mode(outside), 0o644)
        self.assertFalse(pl.is_private(self.dir / "link"))


class Lists(Folder):
    def setUp(self):
        super().setUp()
        self.f = self.dir / "reminders.json"

    def saved(self, *lists):
        for x in lists:
            js.save_list(self.f, x)
            self.assertEqual(js.load_list(self.f), x)

    def test_new_is_empty(self):
        self.assertEqual(js.load_list(self.f), [])
        self.assertIsNone(js.trouble(self.f))

    def test_a_damaged_list_comes_back(self):
        for broken in (b"", b"[{", b"\xff\xfe", b"{}", b"[1]", b"null"):
            with self.subTest(broken):
                self.saved([{"a": 1}, {"b": "\u00e9"}])
                self.f.write_bytes(broken)
                self.assertEqual(js.load_list(self.f), [{"a": 1}, {"b": "\u00e9"}])
                self.assertEqual(js.trouble(self.f)["state"], "restored")
        kept = sorted((self.dir / "keep" / "reminders.json").glob("damaged-*"))
        self.assertEqual([k.read_bytes() for k in kept], [b"{}", b"[1]", b"null"])

    def test_a_vanished_list_comes_back_as_it_was_last_saved(self):
        self.saved([{"a": 1}])
        js.save_list(self.f, [{"a": 2}])
        self.f.unlink()
        self.assertEqual(js.load_list(self.f), [{"a": 2}])
        self.f.write_bytes(b"[]")             # saved some other way: the copy catches up
        self.assertEqual(js.load_list(self.f), [])
        self.f.unlink()
        self.assertEqual(js.load_list(self.f), [])

    def test_damaged_from_the_start_then_gone_is_not_empty(self):
        private = js.private_logs.write_bytes
        private(self.f, b"[{")
        for _ in range(2):
            with self.assertRaises(js.Unreadable):
                js.load_list(self.f)
            self.f.unlink(missing_ok=True)

    def test_no_good_copy_is_never_empty(self):
        self.saved([{"a": 1}])
        (self.dir / "keep" / "reminders.json" / "last-good").write_bytes(b"[{")
        self.f.write_bytes(b"[{")
        with self.assertRaises(js.Unreadable):
            js.load_list(self.f)
        self.assertEqual(self.f.read_bytes(), b"[{")
        self.f.unlink()
        with self.assertRaises(js.Unreadable):
            js.load_list(self.f)

    def test_a_list_that_wont_open_is_never_empty(self):
        self.saved([{"a": 1}])
        with mock.patch.object(Path, "read_bytes", side_effect=PermissionError), \
                self.assertRaises(js.Unreadable):
            js.load_list(self.f)
        first = js.trouble(self.f)
        js.told(self.f)
        with mock.patch.object(Path, "read_bytes", side_effect=PermissionError), \
                self.assertRaises(js.Unreadable):
            js.load_list(self.f)
        self.assertEqual(js.trouble(self.f)["at"], first["at"])
        self.assertIn("told", js.trouble(self.f))
        self.assertEqual(js.load_list(self.f), [{"a": 1}])
        self.assertIsNone(js.trouble(self.f))

    def test_two_lists_side_by_side_keep_their_own_copies(self):
        other = self.dir / "reminders.old"
        js.save_list(other, [{"b": 2}])
        js.load_list(other)
        self.saved([{"a": 1}])
        other.write_bytes(b"")
        self.assertEqual(js.load_list(other), [{"b": 2}])

    def test_plain_files(self):
        js.write(self.dir / "s.json", {"a": 1})
        self.assertEqual(js.read(self.dir / "s.json", {}), {"a": 1})
        (self.dir / "s.json").write_text("[" * 200_000)
        self.assertEqual(js.read(self.dir / "s.json", {}), {})
        self.assertEqual(js.read(self.dir / "no.json", 7), 7)

    def test_odd_json_is_refused(self):
        for bad in ('{"a": 1, "a": 2}', '[{"a": 1, "a": 1}]', "NaN", "[Infinity]", "1e999", "{"):
            with self.assertRaises(ValueError):
                js.strict(bad)
        self.assertEqual(js.strict('{"a": [1.5, {"a": null}]}'), {"a": [1.5, {"a": None}]})
