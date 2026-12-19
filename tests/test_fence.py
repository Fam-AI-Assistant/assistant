# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The rules that keep tests off anything real. If these fail, trust nothing else."""
import contextlib
import io
import os
import socket
import subprocess
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from tests import fence

REPO = Path(__file__).resolve().parent.parent
HOME = Path.home()


class Fence(unittest.TestCase):
    def refuses(self, what, *args, **kw):
        with self.assertRaises(OSError):
            what(*args, **kw)
        self.assertTrue(fence.take(), "it failed for some other reason")

    def test_files(self):
        for target in (REPO / "x.txt", HOME / "x.txt", "/Volumes/x.txt"):
            self.refuses(Path(target).write_text, "x")
            self.refuses(os.open, target, os.O_CREAT | os.O_WRONLY)
        self.refuses(os.remove, REPO / "README.md")
        self.refuses(os.rename, REPO / "README.md", Path(tempfile.gettempdir()) / "moved")
        self.refuses(os.mkdir, REPO / "new")
        self.refuses(os.chmod, REPO / "README.md", 0o777)
        repo, readme = os.open(REPO, os.O_RDONLY), os.open(REPO / "README.md", os.O_RDONLY)
        self.addCleanup(os.close, repo)
        self.addCleanup(os.close, readme)
        self.refuses(os.remove, "README.md", dir_fd=repo)
        self.refuses(os.fchmod, readme, 0o777)
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "way-out").symlink_to(HOME)
            self.refuses((Path(d) / "way-out" / "x.txt").write_text, "x")
            self.refuses(os.chmod, Path(d) / "way-out", 0o777)
            (Path(d) / "fine.txt").write_text("x")

    def test_programs(self):
        for words in (["/usr/bin/security", "list-keychains"], ["security", "find-generic-password"],
                      ["claude", "-p", "hi"], ["launchctl", "list"], ["osascript", "-e", "1"],
                      ["/bin/sh", "-c", "true"], ["curl", "https://example.com"], ["rm", "x"], ["git", "push"]):
            self.refuses(subprocess.run, words)
        self.refuses(subprocess.run, [sys.executable, "-c", "1"], executable="/usr/bin/true")
        self.refuses(os.posix_spawn, "/usr/bin/true", [sys.executable], dict(os.environ))
        self.refuses(subprocess.run, "echo hi", shell=True)
        self.refuses(os.system, "true")
        with tempfile.TemporaryDirectory() as d:
            fake = Path(d) / "security"
            fake.write_text("#!/bin/sh\necho stand-in\n")
            fake.chmod(0o755)
            self.assertEqual(subprocess.run([fake], capture_output=True, text=True).stdout, "stand-in\n")
            (Path(d) / "link").symlink_to("/usr/bin/security")
            self.refuses(subprocess.run, [Path(d) / "link"])

    def test_the_network(self):
        self.refuses(urllib.request.urlopen, "http://example.com", timeout=2)
        for kind in (socket.SOCK_STREAM, socket.SOCK_DGRAM):
            with socket.socket(socket.AF_INET, kind) as s:
                for there in (("192.0.2.10", 80), ("127.0.0.1", 8795)):
                    self.refuses(s.connect, there)
                    self.refuses(s.sendto, b"x", there)
        with socket.create_server(("127.0.0.1", 0)) as own:
            socket.create_connection(own.getsockname(), timeout=2).close()

    def test_a_python_the_test_starts(self):
        def child(code, *flags, **kw):
            return subprocess.run([sys.executable, *flags, "-c", code], capture_output=True, text=True, **kw)
        self.assertEqual(child("print(1)").stdout, "1\n")
        self.assertNotEqual(child(f"open({str(REPO / 'x.txt')!r}, 'w')").returncode, 0)
        self.assertTrue(any("x.txt" in h for h in fence.take()))
        self.assertFalse((REPO / "x.txt").exists())
        self.refuses(child, "1", "-I")
        self.refuses(child, "1", "-sE")
        self.refuses(child, "1", "-X", "dev", "-I")
        self.refuses(child, "1", "-Wignore", "-S")
        self.refuses(child, "1", env={"PATH": "/usr/bin:/bin"})

    def test_a_swallowed_refusal_still_fails_the_test(self):
        class Quiet(unittest.TestCase):
            def runTest(self):
                try:
                    (REPO / "x\ny.txt").write_text("x")
                except OSError:
                    pass
        result = unittest.TestResult()
        Quiet().run(result)
        self.assertEqual(len(result.failures), 1)

    def test_a_refusal_after_the_last_test_fails_the_run(self):
        with mock.patch("os._exit") as leave, contextlib.redirect_stderr(io.StringIO()) as said:
            fence._at_the_end()
            leave.assert_not_called()
            with self.assertRaises(OSError):
                open("/Volumes/x.txt", "w")
            fence._at_the_end()
            leave.assert_called_once_with(1)
        self.assertIn("/Volumes/x.txt", said.getvalue())

    def test_the_fence_comes_first_however_the_tests_are_run(self):
        late = subprocess.run([sys.executable, "-c", "from assistant import config; from tests import fence"],
                              cwd=REPO, capture_output=True, text=True)
        self.assertIn("loaded before the fence", late.stderr)
        for f in Path(__file__).parent.glob("test_*.py"):
            imports = [x for x in f.read_text().splitlines() if x.startswith(("from assistant", "from tests"))]
            self.assertTrue(imports[0].startswith("from tests import fence"), f.name)

    def test_the_assistants_own_folder_is_temporary(self):
        from assistant import config
        self.assertTrue(str(config.HOME.resolve()).startswith(fence.TEMP))
