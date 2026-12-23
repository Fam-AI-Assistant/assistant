# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Getting the assistant onto a Mac: the scripts, the checksums, the updates of
a downloaded release, and the record of what was added.

The scripts are run for real, from a copy in the temporary folder, with
stand-ins for everything they'd call: nothing is downloaded, installed or
started. What only a real Mac shows (the long half going on after its window
closes, the password being asked) is checked by hand on a clean one."""
import contextlib
import gzip
import hashlib
import http.client
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)

from assistant import brain, config, downloads, install_steps as steps, json_state, models, orb_build, private_logs, \
    release_update as ru, setup_record
from tools import make_release

REPO = Path(__file__).resolve().parent.parent
sha = lambda data: hashlib.sha256(data).hexdigest()  # noqa: E731


# ---- one download --------------------------------------------------------------------------------------

class Sends(io.BytesIO):
    def __init__(self, data, status=200, length=0):
        super().__init__(data)
        self.status, self.length = status, length


class Download(unittest.TestCase):
    def setUp(self):
        self.to = Path(tempfile.mkdtemp(dir=private_logs.owner_only(private_logs.HOME))) / "thing.bin"
        self.addCleanup(shutil.rmtree, self.to.parent)
        self.asked = []

    def fetch(self, *answers, want=b"the whole thing", most=100):
        left = list(answers)

        def urlopen(request, timeout):
            self.asked.append(request.get_header("Range"))
            got = left.pop(0)
            if isinstance(got, Exception):
                raise got
            return got
        with mock.patch.object(downloads.urllib.request, "urlopen", urlopen):
            return downloads.fetch("https://example.com/thing", sha(want), self.to, most, sleep=lambda s: None)

    def left(self):
        return sorted(p.name for p in self.to.parent.iterdir())

    def test_only_the_right_file_is_kept(self):
        self.fetch(Sends(b"the whole thing"))
        self.assertEqual((self.to.read_bytes(), self.left()), (b"the whole thing", ["thing.bin"]))
        with self.assertRaisesRegex(downloads.Failed, "isn't|as the file it should be"):
            self.fetch(Sends(b"something else"), want=b"another")
        with self.assertRaisesRegex(downloads.Failed, "far bigger"):
            self.fetch(Sends(b"x" * 101), want=b"another")
        self.assertEqual((self.to.read_bytes(), self.left()), (b"the whole thing", ["thing.bin"]))

    def test_a_cut_off_one_goes_on_from_where_it_stopped(self):
        self.fetch(Sends(b"the whole", length=6), Sends(b" thing", status=206))
        self.assertEqual((self.to.read_bytes(), self.asked), (b"the whole thing", [None, "bytes=9-"]))
        # So does a later try, and a server that sends all of it again is no trouble.
        self.to.unlink()
        with self.assertRaisesRegex(downloads.Failed, "Check the internet"):
            self.fetch(Sends(b"the wh", length=9), *[OSError()] * 3)
        self.asked.clear()
        self.fetch(Sends(b"the whole thing"))
        self.assertEqual((self.to.read_bytes(), self.asked), (b"the whole thing", ["bytes=6-"]))

    def test_two_at_once_bring_it_once(self):
        # The two stand-ins overlap, so the second would put the first back as if it were the real one.
        self.addCleanup(setattr, downloads.urllib.request, "urlopen", downloads.urllib.request.urlopen)
        started, go_on = threading.Event(), threading.Event()

        class Slow(Sends):
            def read(self, n):
                started.set()
                go_on.wait(10)
                return super().read(n)
        first = threading.Thread(target=self.fetch, args=(Slow(b"the whole thing"),))
        first.start()
        started.wait(10)
        second = threading.Thread(target=self.fetch, args=())   # with nothing to be sent, asking would fail
        second.start()
        time.sleep(0.1)
        self.assertTrue(second.is_alive())
        go_on.set()
        first.join(10)
        second.join(10)
        self.assertEqual((self.to.read_bytes(), self.asked), (b"the whole thing", [None]))

    def test_what_isnt_worth_trying_again(self):
        def error(code):
            return urllib.error.HTTPError("https://example.com", code, "x", {}, None)
        with self.assertRaisesRegex(downloads.Failed, "error 404"):
            self.fetch(error(404))
        self.assertEqual(len(self.asked), 1)
        self.fetch(error(503), http.client.IncompleteRead(b""), Sends(b"the whole thing"))
        self.assertTrue(self.to.exists())


class Models(unittest.TestCase):
    def setUp(self):
        self.addCleanup(shutil.rmtree, models.FOLDER, ignore_errors=True)
        self.got = []
        p = mock.patch.object(downloads, "fetch", self.fetch)
        p.start()
        self.addCleanup(p.stop)

    def fetch(self, url, checksum, to, most):
        self.got.append((url, checksum))
        private_logs.write(to, "made up")

    def test_every_one_has_its_version_and_checksum(self):
        for version, files in [*models.LISTENING.values(), (models.VOICE_VERSION, {**models.SPEAKING, **models.VOICES})]:
            self.assertRegex(version, r"^[0-9a-f]{40}$")
            for checksum in files.values():
                self.assertRegex(checksum, r"^[0-9a-f]{64}$")
        self.assertIn(config.DEFAULTS["stt_model"], models.LISTENING)
        self.assertIn(config.DEFAULTS["voice"], models.VOICES)
        self.assertEqual(config.DEFAULTS["voice"], models.DEFAULT_VOICE)
        for name in re.search(r"on this Mac: (.*?)\.\s", (REPO / "assistant/config.py").read_text()).group(1).split():
            if name != "or":
                self.assertIn(name.strip(","), models.LISTENING)

    def test_they_come_once_and_are_read_from_here(self):
        folder = models.listening("small.en", say=lambda s: None)
        self.assertTrue(folder.startswith(str(private_logs.HOME)))
        self.assertEqual(len(self.got), 2)
        for url, _ in self.got:
            self.assertIn(models.LISTENING["small.en"][0], url)         # one fixed version, never the latest
        models.listening("small.en", say=lambda s: None)
        self.assertEqual(len(self.got), 2)
        models.listening("small.en", check=True, say=lambda s: None)    # these aren't what they should be
        self.assertEqual(len(self.got), 4)

    def test_voices(self):
        both = models.voice("af_bella,bm_lewis", say=lambda s: None).split(",")
        self.assertEqual([Path(p).name for p in both], ["af_bella.pt", "bm_lewis.pt"])
        self.assertTrue(all(Path(p).is_absolute() for p in both))
        self.assertEqual(models.voice("ef_dora"), "ef_dora")            # not one we know: Kokoro's own way
        self.assertEqual(Path(models.voice("", say=lambda s: None)).name, "bm_lewis.pt")
        self.assertEqual(models.listening("large-v3"), "mlx-community/whisper-large-v3-mlx")

    def test_a_missing_one_is_said_and_old_ones_go(self):
        old = private_logs.owner_only(models.FOLDER / "whisper-small.en-000000000000")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(models.main([]), 0)
        self.assertFalse(old.exists())
        self.assertFalse(models.missing())
        shutil.rmtree(models.FOLDER)
        self.assertTrue(models.missing())
        out = io.StringIO()
        with (mock.patch.object(downloads, "fetch", side_effect=downloads.Failed("couldn't be downloaded")),
              contextlib.redirect_stdout(out)):
            self.assertEqual(models.main([]), 1)
        self.assertIn("couldn't be downloaded", out.getvalue())


# ---- what was added ---------------------------------------------------------------------------------------

class Record(unittest.TestCase):
    def setUp(self):
        self.clear()
        self.addCleanup(self.clear)

    def clear(self):
        for p in (private_logs.HOME / "added.json", private_logs.HOME / "keep" / "added.json"):
            shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)

    def test_each_thing_is_written_once_and_taken_out_again(self):
        setup_record.note("app", "Assistant.app", "the orb")
        setup_record.note("app", "Assistant.app", "the orb, moved")
        setup_record.note("service", "local.made-up", "the watch")
        setup_record.gone("service", "local.made-up")
        [entry] = setup_record.added()
        self.assertEqual((entry["name"], entry["what"], entry["before"]), ("Assistant.app", "the orb, moved", False))
        with self.assertRaises(ValueError):
            setup_record.note("secret", "x", "y")

    def test_what_was_here_before_is_only_looked_at_the_first_time(self):
        with mock.patch.object(setup_record.shutil, "which", lambda c: "/made-up/uv" if c == "uv" else None):
            setup_record._installed()
        with mock.patch.object(setup_record.shutil, "which", lambda c: f"/made-up/{c}"):
            setup_record._installed()
        self.assertEqual([e["name"] for e in setup_record.added() if e["before"]], ["uv"])
        said = "\n".join(setup_record.describe())
        self.assertIn("leave these: uv, at /made-up/uv", said)
        self.assertIn(str(REPO), said)

    def test_not_being_able_to_write_it_stops_nothing(self):
        out = io.StringIO()
        with (mock.patch.object(setup_record.json_state, "save_list", side_effect=OSError),
              contextlib.redirect_stdout(out)):
            self.assertFalse(setup_record.note("app", "x", "y"))
        self.assertIn("couldn't be written down", out.getvalue())


# ---- a release, and its updates ----------------------------------------------------------------------------------

FILES = {"assistant/a.py": (b"one\n", False), "run.sh": (b"#!/bin/bash\n", True), "old/gone.txt": (b"old\n", False)}
NEWER = {"assistant/a.py": (b"two\n", False), "run.sh": (b"#!/bin/bash\n", True), "new/here.txt": (b"new\n", False)}
WHERE = "example-org/assistant"


def rewrapped(archive: bytes, change) -> bytes:
    """The same archive with its list of (entry, data) changed."""
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        entries = [(m, tar.extractfile(m).read() if m.isreg() else b"") for m in tar]
    out = io.BytesIO()
    with gzip.GzipFile(fileobj=out, mode="wb") as z, tarfile.open(fileobj=z, mode="w") as tar:
        for m, data in change(entries):
            m.size = len(data)
            tar.addfile(m, io.BytesIO(data))
    return out.getvalue()


class Releases(unittest.TestCase):
    def setUp(self):
        self.repo = Path(tempfile.mkdtemp()).resolve() / "assistant-app"
        self.addCleanup(shutil.rmtree, self.repo.parent)
        p = mock.patch.object(ru, "REPO", self.repo)
        p.start()
        self.addCleanup(p.stop)
        self.said = []
        with tarfile.open(fileobj=io.BytesIO(make_release.pack(FILES, "0.9.0", WHERE))) as tar:
            tar.extractall(self.repo.parent, filter="data")

    def update(self, archive=None, version="0.10.0", digest=None, tag=None):
        archive = make_release.pack(NEWER, version, WHERE) if archive is None else archive
        about = {"tag_name": tag or f"v{version}", "assets": [
            {"name": f"{ru.ARCHIVE}.sha256", "id": 6, "digest": None},
            {"name": ru.ARCHIVE, "id": 7, "digest": f"sha256:{digest or sha(archive)}"}]}
        self.asked = []

        def ask(what, kind, most):
            self.asked.append(what)
            return json.dumps(about).encode() if what.endswith("/latest") else archive
        with mock.patch.object(ru, "ask", ask):
            return ru.update(self.said.append)

    def here(self):
        return {str(p.relative_to(self.repo)): p.read_bytes() for p in self.repo.rglob("*")
                if p.is_file() and ".tools" not in p.parts and p.name != ru.LIST}

    def test_a_newer_one_is_brought_in(self):
        (self.repo / "mine.txt").write_text("mine")
        self.assertTrue(self.update())
        self.assertEqual(self.here(), {**{n: d for n, (d, _) in NEWER.items()}, "mine.txt": b"mine"})
        self.assertTrue(os.access(self.repo / "run.sh", os.X_OK))
        self.assertFalse(os.access(self.repo / "new/here.txt", os.X_OK))
        self.assertFalse((self.repo / "old").exists())
        self.assertEqual((ru.installed()["version"], ru.changed(ru.installed())), ("0.10.0", []))
        self.assertEqual(self.asked, [f"repos/{WHERE}/releases/latest", f"repos/{WHERE}/releases/assets/7"])
        self.assertFalse(self.update())
        self.assertIn("latest release (0.10.0)", self.said[-1])

    def test_never_an_older_one(self):
        before = self.here()
        for version in ("0.9", "0.8.9", "0.1.0"):
            self.assertFalse(self.update(version=version))
        self.assertEqual(self.here(), before)

    def test_a_change_made_here_is_never_written_over(self):
        def edit():
            (self.repo / "assistant/a.py").write_text("mine\n")

        def take_away():
            (self.repo / "run.sh").unlink()

        def in_the_way():
            (self.repo / "new").mkdir()
            (self.repo / "new/here.txt").write_text("mine\n")

        def a_link():
            shutil.move(self.repo / "assistant", self.repo.parent / "elsewhere")
            (self.repo / "assistant").symlink_to(self.repo.parent / "elsewhere")
        for change, name in ((edit, "assistant/a.py"), (take_away, "run.sh"), (in_the_way, "new/here.txt"),
                             (a_link, "assistant/a.py")):
            with self.subTest(name):
                self.setUp()
                change()
                before = self.here()
                with self.assertRaisesRegex(ru.Stopped, f"have been changed.*{re.escape(name)}"):
                    self.update()
                self.assertEqual((self.here(), ru.installed()["version"]), (before, "0.9.0"))

    def test_one_thats_cut_off_is_finished_by_the_next(self):
        real, puts = os.replace, []

        def full(this, to):
            puts.append(to)
            if len(puts) == stop:
                raise OSError(28, "No space left on device")
            real(this, to)
        for stop in range(1, 10):             # each written out, the two marks, each put in place, the list
            for then in ("0.10.0", "0.11.0"):        # the same one again, or one that came out meanwhile
                with self.subTest(stop=stop, then=then):
                    self.setUp()
                    puts.clear()
                    with mock.patch.object(ru.os, "replace", full), self.assertRaises(OSError):
                        self.update()
                    # From the first file it changes, nothing starts on some of each.
                    self.assertEqual((self.repo / ".tools/unfinished").exists(), stop > 5)
                    self.assertTrue(self.update(version=then))
                    self.assertEqual(self.here(), {n: d for n, (d, _) in NEWER.items()})
                    self.assertFalse(ru._pending().exists())

    def test_two_cut_off_in_a_row(self):
        def cut_off(after):
            real, left = os.replace, [after]

            def replace(this, to):
                left[0] -= 1
                if left[0] < 0:
                    raise OSError
                real(this, to)
            return mock.patch.object(ru.os, "replace", replace)
        third = {**NEWER, "assistant/a.py": (b"three\n", False), "run.sh": (b"#!/bin/bash\n:\n", True)}
        with cut_off(6), self.assertRaises(OSError):
            self.update()                     # its first file is in place
        self.assertEqual(self.here()["assistant/a.py"], b"two\n")
        with cut_off(5), self.assertRaises(OSError):
            self.update(make_release.pack(third, "0.11.0", WHERE), "0.11.0")
        self.assertTrue(self.update(make_release.pack(third, "0.11.0", WHERE), "0.11.0"))
        self.assertEqual(self.here(), {n: d for n, (d, _) in third.items()})

    def test_a_name_that_only_changed_its_capitals(self):
        files = {**FILES, "Assistant/A.py": (b"two\n", False)}
        del files["assistant/a.py"]
        self.assertTrue(self.update(make_release.pack(files, "0.10.0", WHERE)))
        self.assertEqual((self.repo / "assistant/a.py").read_bytes(), b"two\n")
        self.assertIn("A.py", [p.name for p in (self.repo / "assistant").iterdir()])
        self.assertEqual(ru.changed(ru.installed()), [])

    def test_the_wrong_download_changes_nothing(self):
        before = self.here()
        good = make_release.pack(NEWER, "0.10.0", WHERE)

        def damaged(entries):
            return [(m, b"else\n" if m.name.endswith("a.py") else d) for m, d in entries]

        def extra(entries):
            return [*entries, (tarfile.TarInfo(f"{ru.FOLDER}/more.py"), b"x")]

        def outside(entries):
            return [*entries, (tarfile.TarInfo("../more.py"), b"x")]

        def link(entries):
            m = tarfile.TarInfo(f"{ru.FOLDER}/link")
            m.type, m.linkname = tarfile.SYMTYPE, "/etc/hosts"
            return [*entries, (m, b"")]
        for change in (damaged, extra, outside, link, lambda e: e[:-1]):
            with self.assertRaisesRegex(ru.Stopped, "can't be used"):
                self.update(rewrapped(good, change))
        for bad in (b"", b"not one", good[:-40]):
            with self.assertRaisesRegex(ru.Stopped, "can't be used"):
                self.update(bad)
        with self.assertRaisesRegex(ru.Stopped, "as the file it should be"):
            self.update(good, digest="0" * 64)
        with self.assertRaisesRegex(ru.Stopped, "isn't the version"):
            self.update(good, version="0.11.0")
        with self.assertRaisesRegex(ru.Stopped, "moved to someone/else"):
            self.update(make_release.pack(NEWER, "0.10.0", "someone/else"))
        with self.assertRaisesRegex(ru.Stopped, "isn't one this can check"):
            self.update(good, tag="nightly")
        self.assertEqual(self.here(), before)

    def test_where_a_release_may_put_a_file(self):
        for name in ("a", "a/b.py", ".gitignore", "x/.git"):
            self.assertTrue(ru.safe(name), name)
        for name in ("", "/a", "a//b", "../a", "a/../b", "./a", ".git/hooks/x", ".GIT/x", ".venv/x", ".tools/x",
                     "release.json", "Release.json", "a\\b", "a\nb", "caf\u00e9", 7, None):
            self.assertFalse(ru.safe(name), name)
        for files in ({"A": (b"", False), "a": (b"", False)}, {"../a": (b"", False)}, {}):
            with self.assertRaises(ValueError):
                make_release.pack(files, "1.0", WHERE)
        for version, where in (("1", WHERE), ("v1.0", WHERE), ("1.0", "nowhere"), ("1.0", "a/.."), ("1.0", "a/b/c")):
            with self.assertRaises(ValueError):
                make_release.pack(FILES, version, where)

    def test_the_same_files_make_the_same_archive(self):
        self.assertEqual(make_release.pack(FILES, "1.0", WHERE), make_release.pack(dict(reversed(FILES.items())), "1.0", WHERE))

    def test_a_copy_that_wasnt_a_release_says_so(self):
        (self.repo / ru.LIST).unlink()
        with self.assertRaisesRegex(ru.Stopped, "wasn't downloaded as a release"):
            self.update()
        (self.repo / ru.LIST).write_text("{")
        with self.assertRaisesRegex(ru.Stopped, "can't be used"):
            self.update()

    def test_asking_github(self):
        def answers(got):
            return mock.patch.object(ru.urllib.request, "urlopen", **got)
        missing = urllib.error.HTTPError("https://example.com", 404, "x", {}, None)
        with mock.patch.object(ru, "_gh", return_value=""):
            with answers({"return_value": io.BytesIO(b"yes")}) as asked:
                self.assertEqual(ru.ask("repos/x", "application/json", 10), b"yes")
                self.assertEqual(asked.call_args[0][0].full_url, "https://api.github.com/repos/x")
            for got, why in (({"side_effect": missing}, "gh auth login"), ({"side_effect": OSError()}, "Check the internet"),
                             ({"return_value": io.BytesIO(b"x" * 11)}, "couldn't be asked")):
                with answers(got), self.assertRaisesRegex(ru.Stopped, why):
                    ru.ask("repos/x", "application/json", 10)
        with (mock.patch.object(ru, "_gh", return_value="/made-up/gh"),
              mock.patch.object(ru.subprocess, "run") as run):
            run.return_value = subprocess.CompletedProcess([], 0, b"yes", b"")
            self.assertEqual(ru.ask("repos/x", "application/json", 10), b"yes")
            self.assertEqual(run.call_args[0][0][:2], ["/made-up/gh", "api"])
            run.return_value = subprocess.CompletedProcess([], 1, b"", b"gh: Not Found (HTTP 404)")
            with self.assertRaisesRegex(ru.Stopped, "gh auth login"):
                ru.ask("repos/x", "application/json", 10)


# ---- the scripts, run with stand-ins ----------------------------------------------------------------------------------

PYTHON = r'''#!/bin/bash
echo "python $*" >> "$SAID"
case "$*" in
  "- "*) exec "$REAL_PYTHON" "$@" ;;
  "-m assistant.orb_build check") [ -e "$WORLD/orb" ] ;;
  "-m assistant.orb_build") echo "what the orb said"; [ ! -e "$WORLD/no-password" ] && touch "$WORLD/orb" ;;
  "-m assistant.models") [ ! -e "$WORLD/offline" ] ;;
  "-m assistant.install_steps run") exec ./install.sh --with-orb ;;
  "-m assistant.install_steps set-up") [ -e "$WORLD/set-up" ] ;;
  "-m assistant.install_steps damaged") [ ! -e "$WORLD/damaged" ] || cat "$WORLD/damaged" ;;
  "-m assistant.line_quiet") [ ! -e "$WORLD/busy" ] ;;
  "-m assistant.release_update check") [ ! -e "$WORLD/odd" ] || { cat "$WORLD/odd"; exit 1; } ;;
  "-m assistant.release_update") if [ -e "$WORLD/newer" ]; then cp "$WORLD/newer" release.json; fi ;;
  *ASKS_TWICE*) echo "ASKS TWICE" ;;
  *ORB_APP*) echo "$WORLD/orb" ;;
  *config.label*) echo local.made-up ;;
esac
'''
STAND_INS = {
    "uname": 'case "$1" in -m) echo "${CHIP:-arm64}" ;; *) echo Darwin ;; esac',
    "sw_vers": 'echo "${MACOS:-26.1}"',
    "df": 'echo head; echo "disk 500 1 ${FREE:-100} 1%"',
    "claude": 'echo "claude $* key=${ANTHROPIC_API_KEY:-none}" >> "$SAID"; echo "{\\"loggedIn\\": ${SIGNED:-true}}"',
    "caffeinate": 'shift; exec "$@"',
    "xcode-select": '[ -e "$WORLD/apples-tools" ]',
    "install_name_tool": 'echo "APPLE ASKS" >> "$SAID"',
    "launchctl": '[ -e "$WORLD/started" ]',
    "curl": 'echo "curl $*" >> "$SAID"; [ ! -e "$WORLD/offline" ] || exit 6\n'
            'while [ $# -gt 0 ]; do if [ "$1" = -o ]; then cp "$WORLD/uv.tar.gz" "$2"; fi; shift; done',
    "git": 'echo "git $*" >> "$SAID"\n'
           'case "$*" in "rev-parse @{u}") cat "$WORLD/next" 2>/dev/null || cat "$WORLD/commit"; exit ;; esac\n'
           'case "$1" in status) cat "$WORLD/changed" 2>/dev/null || true ;; rev-parse) cat "$WORLD/commit" ;;\n'
           'merge) [ ! -e "$WORLD/own" ] || exit 1; if [ -e "$WORLD/next" ]; then cp "$WORLD/next" "$WORLD/commit"; fi ;; esac',
}
UV = r'''#!/bin/bash
echo "uv $*" >> "$SAID"
echo "uv keeps things in $UV_CACHE_DIR and $UV_PYTHON_INSTALL_DIR" >> "$SAID"
case "$1" in
  venv) mkdir -p .venv/bin; cp "$WORLD/python" .venv/bin/python; install_name_tool -id x y ;;
  pip) while [ -e "$WORLD/slow" ]; do sleep 0.05; done; [ ! -e "$WORLD/offline" ] ;;
esac
'''


class Scripts(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.world, self.app = self.home / "world", self.home / "assistant-app"
        stand_ins = self.world / "bin"
        stand_ins.mkdir(parents=True)
        self.app.mkdir()
        for name, does in STAND_INS.items():
            self.program(stand_ins / name, "#!/bin/bash\n" + does + "\n")
        self.program(self.world / "python", PYTHON)
        with tarfile.open(self.world / "uv.tar.gz", "w:gz") as tar:
            m = tarfile.TarInfo("uv-aarch64-apple-darwin/uv")
            m.mode, m.size = 0o755, len(UV)
            tar.addfile(m, io.BytesIO(UV.encode()))
        for name in ("start.sh", "install.sh", "update.sh", "run.sh", "setup.sh"):
            text = (REPO / name).read_text()
            if name == "install.sh":
                text = re.sub(r'UV_SHA256="\w+"', f'UV_SHA256="{sha((self.world / "uv.tar.gz").read_bytes())}"', text)
            self.program(self.app / name, text)
        (self.app / "requirements.txt").write_text("")
        (self.app / "release.json").write_text("one")
        (self.world / "said").write_text("")
        self.env = {"PATH": f"{stand_ins}:/usr/bin:/bin:/usr/sbin", "HOME": str(self.home), "WORLD": str(self.world),
                    "SAID": str(self.world / "said"), "REAL_PYTHON": sys.executable, "TMPDIR": str(self.home)}

    def program(self, path, text):
        path.write_text(text)
        path.chmod(0o755)

    def run_it(self, name, *args, **env):
        r = subprocess.run([str(self.app / name), *args], env={**self.env, **env}, stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=60)
        return r.returncode, r.stdout + r.stderr

    def ran(self):
        return (self.world / "said").read_text()

    def until(self, code):
        for _ in range(200):
            got, said = self.run_it("start.sh", "status")
            if got == code:
                return said
            time.sleep(0.05)
        self.fail(f"never got to {code}: {said}")

    def now(self, *names, gone=()):
        for name in names:
            (self.world / name).touch()
        for name in gone:
            (self.world / name).unlink(missing_ok=True)

    # ---- the start ----

    def test_it_brings_everything_and_asks_nothing(self):
        code, said = self.run_it("start.sh")                     # nothing to type on: a question would end it
        self.assertEqual(code, 0, said)
        self.assertIn("ASKS TWICE", said)
        self.assertIn("./setup.sh", self.until(0))
        self.now("set-up")
        self.assertNotIn("./setup.sh", self.until(0))
        ran = self.ran()
        order = [ran.index(x) for x in ("curl ", "uv venv", "setup_record installed", "-m assistant.orb_build\n",
                                        "uv pip sync", "-m assistant.models")]
        self.assertEqual(order, sorted(order))
        self.assertIn("--require-hashes --only-binary :all: --no-binary docopt --build-constraints requirements.txt", ran)
        self.assertIn(f"uv keeps things in {self.app}/.tools/cache and {self.app}/.tools/python", ran)
        self.assertNotRegex(ran, r"assistant\.(main|setup)\b")    # it starts nothing and sets nothing up
        self.assertEqual([p.name for p in self.home.iterdir() if p.name not in ("world", "assistant-app")], [])
        # Again changes nothing, and doesn't download uv twice.
        self.assertEqual(self.run_it("start.sh")[0], 0)
        self.until(0)
        self.assertEqual(self.ran().count("curl "), 1)

    def test_a_damaged_package_is_put_in_again(self):
        """uv alone takes one for whole as long as its own list is there, so ./start.sh never mended it."""
        self.assertEqual(self.run_it("install.sh")[0], 0)
        self.assertNotIn("--reinstall-package", self.ran())
        (self.world / "damaged").write_text("kokoro\ntorch\n")
        self.assertEqual(self.run_it("install.sh")[0], 0)
        self.assertRegex(self.ran(), r"uv pip sync .*--require-hashes .*--reinstall-package kokoro --reinstall-package torch requirements\.txt")
        (self.world / "damaged").unlink()
        (self.world / "damaged").mkdir()                                    # looking for them fails, so it isn't said to be all here
        code, said = self.run_it("install.sh")
        self.assertNotEqual(code, 0)
        self.assertNotIn("== Installed", said)

    def test_a_mac_without_apples_developer_tools_isnt_asked_for_them(self):
        self.assertEqual(self.run_it("install.sh", "--tools")[0], 0)
        self.assertNotIn("APPLE ASKS", self.ran())
        self.now("apples-tools")
        self.assertEqual(self.run_it("install.sh", "--tools")[0], 0)
        self.assertIn("APPLE ASKS", self.ran())

    def test_nothing_is_changed_on_a_mac_it_cant_live_on(self):
        for env, why in (({"CHIP": "x86_64"}, "Apple silicon"), ({"MACOS": "14.7"}, "macOS 15"),
                         ({"FREE": "4"}, "10 GB free"), ({"SIGNED": "false"}, "isn't signed in")):
            code, said = self.run_it("start.sh", **env)
            self.assertEqual(code, 1)
            self.assertIn(why, said)
        code, said = self.run_it("start.sh", MACOS="14.7", FREE="4", SIGNED="false")
        self.assertEqual(said.count("\n- "), 3)                  # all of it at once
        (self.world / "bin" / "claude").unlink()
        self.assertIn("Claude Code isn't on this Mac", self.run_it("start.sh")[1])
        self.assertFalse((self.app / ".tools").exists())

    def test_the_folders_macos_guards_are_refused(self):
        for folder, why in (("Downloads/assistant-app", "Move this whole folder"), ("documents/x", "Move this whole"),
                            ("ASSISTANT", "another name")):
            to = self.home / folder
            to.parent.mkdir(exist_ok=True)
            shutil.move(self.app, to)
            self.app = to
            code, said = self.run_it("start.sh")
            self.assertEqual((code, why in said), (1, True), said)

    def test_its_asked_about_the_plan_and_never_a_key(self):
        _, said = self.run_it("start.sh", ANTHROPIC_API_KEY="test-token")
        self.assertIn("never uses one", said)
        self.assertNotIn("test-token", said)
        self.assertIn("claude auth status --json key=none", self.ran())
        text = (REPO / "start.sh").read_text()
        for name in brain.NOT_THE_PLAN:
            self.assertIn(f"-u {name}", text)
        self.until(0)

    def test_how_far_it_is(self):
        self.assertEqual(self.run_it("start.sh", "status")[0], 1)
        self.now("slow")
        self.run_it("start.sh")
        (self.app / ".tools" / "version").write_text("one")      # as it is once an install has finished before
        for _ in range(200):
            code, said = self.run_it("start.sh", "status")
            if "Python package" in said:
                break
            time.sleep(0.05)
        self.assertEqual(code, 3)
        self.assertIn("Still going. It's on: every Python package", said)
        self.assertEqual(self.run_it("start.sh")[0], 0)          # again meanwhile only says so
        self.assertEqual(self.ran().count("uv venv"), 2)         # the short part's and the long part's
        for name in ("run.sh", "setup.sh"):
            code, said = self.run_it(name)
            self.assertEqual((code, "isn't all installed yet" in said), (1, True))
        code, said = self.run_it("install.sh")
        self.assertEqual((code, "already being installed" in said), (1, True))
        code, said = self.run_it("update.sh")
        self.assertEqual((code, "still being installed" in said), (1, True), said)
        self.assertNotIn("release_update", self.ran())
        self.now(gone=["slow"])
        self.until(0)

    def test_a_file_of_the_program_thats_gone_is_named(self):
        self.now("orb")
        self.run_it("start.sh")
        self.assertNotIn("Different from release", self.until(0))
        (self.world / "odd").write_text("Traceback\nDifferent from release 0.1.0: assistant/made_up.py\n")
        code, said = self.run_it("start.sh", "status")
        self.assertEqual(code, 0)                                # it may be the owner's own doing
        self.assertTrue(said.startswith("Different from release 0.1.0: assistant/made_up.py\n"), said)
        self.assertIn("TROUBLESHOOTING.md", said)
        self.now(gone=["orb"])                                   # and when that file is one the orb needs
        self.assertIn("Different from release 0.1.0", self.run_it("start.sh", "status")[1])
        self.now("orb")
        (self.app / "release.json").unlink()                     # a copy from git has no list
        self.assertNotIn("Different", self.run_it("start.sh", "status")[1])

    def test_it_goes_on_from_wherever_it_stopped(self):
        self.now("offline")
        code, said = self.run_it("start.sh")
        self.assertEqual(code, 1)
        self.assertIn("uv couldn't be downloaded", said)
        (self.app / ".tools" / "working").write_text("99999999\n")          # cut off, not ended
        self.now(gone=["offline"])
        self.now("slow")
        self.run_it("start.sh")
        self.now("offline", gone=["slow"])
        self.assertIn("It stopped at: every Python package", self.until(1))
        self.now(gone=["offline"])
        self.run_it("start.sh")
        self.until(0)

    def test_no_password_leaves_only_the_orb(self):
        self.now("no-password")
        self.run_it("start.sh")
        for _ in range(200):
            code, said = self.run_it("start.sh", "status")
            if "Everything else is here" in said:
                break
            time.sleep(0.05)
        self.assertEqual(code, 1)
        self.assertIn("Everything else is here", said)
        self.assertIn("The last time it was tried: what the orb said", said)
        self.assertEqual(self.run_it("install.sh", "--with-orb")[0], 4)
        self.now(gone=["no-password"])
        self.assertEqual(self.run_it("install.sh", "--with-orb")[0], 0)

    def test_the_wrong_uv_is_never_run(self):
        with open(self.world / "uv.tar.gz", "ab") as f:
            f.write(b"changed")
        code, said = self.run_it("install.sh")
        self.assertEqual(code, 1)
        self.assertIn("as the file it should be", said)
        self.assertNotIn("uv venv", self.ran())
        self.assertEqual(self.run_it("install.sh", "--nonsense")[0], 2)

    def test_the_owners_own_uv_settings_dont_count(self):
        text = UV.replace("#!/bin/bash\n", '#!/bin/bash\necho "from the owner: ${UV_PYTHON_DOWNLOADS_JSON_URL:-none}" >> "$SAID"\n')
        with tarfile.open(self.world / "uv.tar.gz", "w:gz") as tar:
            m = tarfile.TarInfo("uv-aarch64-apple-darwin/uv")
            m.mode, m.size = 0o755, len(text)
            tar.addfile(m, io.BytesIO(text.encode()))
        script = self.app / "install.sh"
        self.program(script, re.sub(r'UV_SHA256="\w+"', f'UV_SHA256="{sha((self.world / "uv.tar.gz").read_bytes())}"',
                                    script.read_text()))
        code, said = self.run_it("install.sh", UV_PYTHON_DOWNLOADS_JSON_URL="https://example.com")
        self.assertEqual(code, 0, said)
        self.assertIn("from the owner: none", self.ran())
        self.assertNotIn("example.com", self.ran())

    def test_githubs_own_zip_is_refused(self):
        (self.app / "release.json").unlink()
        code, said = self.run_it("start.sh")
        self.assertEqual((code, "Source code" in said), (1, True), said)

    # ---- updates ----

    def test_an_update_cut_off_partway_is_the_updaters_to_finish(self):
        self.installed("--with-orb")
        (self.app / ".tools" / "updating.json").write_text("[]")
        (self.app / ".tools" / "unfinished").write_text("bringing in an update\n")
        for args in ((), ("status",)):
            code, said = self.run_it("start.sh", *args)
            self.assertEqual((code, "./update.sh finishes it" in said), (1, True), said)
        for name in ("run.sh", "setup.sh"):
            self.assertEqual(self.run_it(name)[0], 1)
        self.assertEqual(self.ran(), "")

    def installed(self, *how):
        code, said = self.run_it("install.sh", *how)
        self.assertEqual(code, 0, said)
        (self.world / "said").write_text("")

    def test_a_downloaded_copy_updates(self):
        self.assertIn("isn't all installed", self.run_it("update.sh")[1])
        self.installed("--with-orb")
        code, said = self.run_it("update.sh")
        self.assertEqual((code, "Nothing to update" in said, "uv " in self.ran()), (0, True, False), said)
        (self.world / "newer").write_text("two")
        self.now("offline")
        code, said = self.run_it("update.sh")
        self.assertEqual((code, "Run ./update.sh again" in said), (1, True), said)
        self.now("started", gone=["offline"])
        code, said = self.run_it("update.sh")                    # nothing newer, but the last one isn't finished
        self.assertEqual(code, 0, said)
        self.assertIn("the assistant was restarted", said)
        self.assertIn("-m assistant.orb_build\n", self.ran())
        self.assertIn("-m assistant.main agents install", self.ran())
        self.assertIn("Nothing to update", self.run_it("update.sh")[1])

    def test_a_busy_one_isnt_cut_off_and_no_orb_isnt_built(self):
        self.installed()
        (self.world / "newer").write_text("two")
        self.now("started", "busy")
        code, said = self.run_it("update.sh")
        self.assertEqual(code, 0, said)
        self.assertIn("busy", said)
        self.assertNotIn("agents install", self.ran())
        self.assertNotIn("assistant.orb_build", self.ran())

    def test_a_copy_from_git_updates(self):
        (self.app / ".git").mkdir()
        (self.app / "release.json").unlink()
        (self.world / "commit").write_text("aaa\n")
        self.installed()
        self.assertIn("Nothing to update", self.run_it("update.sh")[1])
        (self.world / "changed").write_text(" M run.sh\n")
        code, said = self.run_it("update.sh")
        self.assertEqual((code, "have been changed" in said), (1, True))
        self.now("own", gone=["changed"])
        code, said = self.run_it("update.sh")
        self.assertEqual((code, "commits of its own" in said), (1, True))
        self.assertFalse((self.app / ".tools" / "unfinished").exists())
        self.assertIn("--no-overwrite-ignore", self.ran())
        self.now(gone=["own"])
        (self.world / "next").write_text("bbb\n")
        code, said = self.run_it("update.sh")
        self.assertEqual((code, "Updated. Start it again" in said), (0, True), said)
        self.assertNotIn("release_update", self.ran())


# ---- the long half, and what the orb is told of it ------------------------------------------------------------------

INSTALL = r"""#!/bin/bash
echo $$ > .tools/working
trap 'rm -f .tools/working' EXIT
step() { echo "-- $1"; echo "$1" > .tools/unfinished; touch "said-$2"; while [ -e "wait-$2" ]; do sleep 0.02; done; }
step "Python (about 25 MB)" python
step "the orb (about 120 MB). macOS asks for the Mac's login password twice" orb
if [ -e no-password ]; then echo "The orb wasn't signed." | tee .tools/orb-said; else echo "The orb is built: x"; : > orb-built; fi
step "every Python package (about 2 GB)" packages
[ ! -e offline ] || { echo "error: no internet"; exit 1; }
step "the speech models (about 800 MB)" models
rm -f .tools/unfinished
[ ! -e no-password ] || exit 4
echo "== Installed =="
"""


class Watched(unittest.TestCase):
    """install.sh run and watched, with a stand-in for it and for macOS."""

    def setUp(self):
        self.app = Path(tempfile.mkdtemp()).resolve() / "assistant-app"
        self.addCleanup(shutil.rmtree, self.app.parent, ignore_errors=True)
        (self.app / ".tools").mkdir(parents=True)
        self.script("install.sh", INSTALL)
        self.asked, self.spoken, self.told, self.yes = [], [], [], set()
        self.addCleanup(shutil.rmtree, private_logs.HOME, ignore_errors=True)
        for p in (mock.patch.object(steps, "REPO", self.app), mock.patch.object(steps, "LOOK_EVERY_S", 0.01),
                  mock.patch.object(orb_build, "ORB_APP", self.app / "orb-built"),
                  mock.patch.object(steps, "_ok", self.ok), mock.patch.object(steps, "_run", self.run_one),
                  mock.patch.object(steps, "_speak", lambda line, asked=False: self.spoken.append(line)),
                  mock.patch.object(steps, "_orb_stamp", self.stamp)):
            p.start()
            self.addCleanup(p.stop)

    def stamp(self):
        there = self.app / "orb-built"
        return 1 + there.stat().st_size if there.exists() else 0

    def script(self, name, text):
        (self.app / name).write_text(text)
        (self.app / name).chmod(0o755)

    def ok(self, args, wait_s=60):
        words = [str(a) for a in args]
        self.asked.append(" ".join(words[1:]))
        return any(y in self.asked[-1] for y in self.yes) or words[0] == steps.OPEN

    def run_one(self, args, wait_s=60):
        if args[0] == "/bin/ps":              # whether install.sh is there
            try:
                os.kill(int(args[-1]), 0)
                return subprocess.CompletedProcess(args, 0, "/bin/bash ./install.sh --with-orb", "")
            except OSError:
                return subprocess.CompletedProcess(args, 1, "", "")
        return subprocess.run(args, cwd=self.app, stdin=subprocess.DEVNULL, capture_output=True, text=True)

    def go(self):
        """Runs it, noting what the orb was told at each look."""
        def look(_s):
            self.told.append(steps.record())
            time.sleep(0.01)
        log = open(self.app / ".tools" / "install.log", "wb")
        self.addCleanup(log.close)
        real = subprocess.Popen

        def popen(args, **how):
            return real(args, **{**how, **({"stdout": log, "stderr": log} if str(args[0]).endswith("install.sh") else {})})
        with mock.patch.object(steps.subprocess, "Popen", popen):
            return steps.run(sleep=look)

    def marks(self, told=None):
        return [s["state"] for s in (told or steps.record())["steps"]]

    def hold(self, at):
        """Keeps it on that step until the orb's been told of it."""
        (self.app / f"wait-{at}").touch()

        def let_go():
            for _ in range(500):
                if (self.app / f"said-{at}").exists():
                    break
                time.sleep(0.01)
            time.sleep(0.2)
            (self.app / f"wait-{at}").unlink()
        t = threading.Thread(target=let_go)
        t.start()
        self.addCleanup(t.join)

    def test_the_orb_is_opened_and_told_all_the_way(self):
        self.hold("orb")
        self.hold("packages")
        self.assertEqual(self.go(), 0)
        for told in self.told:
            self.assertEqual(told["state"], "working")
        [asking, *_] = [t for t in self.told if t["ask"]]
        self.assertEqual((asking["ask"], self.marks(asking)), (orb_build.ASKS_TWICE, ["done", "now", "left", "left"]))
        coming = [t for t in self.told if t["amount"] is not None][-1]
        self.assertIn("GB so far", coming["words"])
        with mock.patch.object(steps, "_size", return_value=1 << 40):
            self.hold("models")
            self.go()
        self.assertIn("It's all down.", [t for t in self.told if t["amount"] is not None][-1]["words"])
        self.assertEqual(self.asked.count(f"-g {orb_build.ORB_APP}"), 2)
        end = steps.record()
        self.assertEqual((end["state"], self.marks(end)), ("done", ["done"] * 4))
        self.assertEqual(end["next"], "setup")
        self.assertEqual(len(self.spoken), 3)                    # hello once, and the end of each
        self.assertNotIn("-m assistant.main agents install", self.asked)      # nothing is running yet

    def test_once_its_set_up_a_repair_says_so_and_restarts_what_came_from_the_old_orb(self):
        json_state.write(private_logs.HOME / "setup.json", {"done": ["start"]})
        self.yes = {"print", "bootout", "bootstrap", "line_quiet", "agents install"}
        (self.app / "orb-built").write_text("the one before")
        self.assertEqual(self.go(), 0)
        self.assertEqual((steps.record()["next"], self.spoken), ("", []))
        ended = next(n for n, a in enumerate(self.asked) if a.startswith("bootout "))
        self.assertTrue(self.asked[ended + 1].startswith("bootstrap gui/"))         # not only started again (open_orb)
        self.assertEqual(self.asked[-1], "-m assistant.main agents install")
        self.asked.clear()
        self.assertEqual(self.go(), 0)        # and with the same orb, nothing is started again
        self.assertFalse([a for a in self.asked if "boot" in a or "agents" in a], self.asked)

    def test_no_internet(self):
        (self.app / "offline").touch()
        self.assertEqual(self.go(), 1)
        end = steps.record()
        self.assertEqual((end["state"], self.marks(end)), ("stopped", ["done", "done", "now", "left"]))
        self.assertIn("Check the internet", end["trouble"])
        self.assertIn("error: no internet", end["trouble"])
        self.assertIn("the install stopped at: every Python package", steps.problems()[0])
        self.script("install.sh", INSTALL.replace("error: no internet", "config.json didn't come. Check the internet."))
        self.go()                             # what says it all itself isn't said twice
        self.assertEqual(steps.record()["trouble"], f"config.json didn't come. Check the internet. {steps.GO_ON}")
        (self.app / "offline").unlink()
        self.assertEqual(self.go(), 0)
        self.assertEqual(steps.record()["state"], "done")

    def test_no_password(self):
        (self.app / "no-password").touch()
        self.assertEqual(self.go(), 4)
        end = steps.record()
        self.assertEqual((end["state"], self.marks(end)), ("stopped", ["done", "now", "done", "done"]))
        self.assertIn("The orb wasn't signed.\nEverything else is here", end["trouble"])
        self.assertFalse([a for a in self.asked if a.startswith("-g")])
        self.assertEqual(self.spoken, [])     # there's no card, so nothing says there is

    def test_the_password_and_the_greeting_are_only_for_a_new_orb(self):
        self.go()
        self.spoken.clear()
        self.told.clear()
        self.hold("orb")
        with mock.patch.object(orb_build, "behind", return_value=False):
            self.assertEqual(self.go(), 0)
        self.assertFalse([t for t in self.told if t["ask"]])
        self.assertEqual(len(self.spoken), 1, self.spoken)       # that it's done

    def test_a_restart_that_never_found_its_moment_is_said(self):
        json_state.write(private_logs.HOME / "setup.json", {"done": ["start"]})
        self.yes = {"print"}
        with mock.patch.object(steps, "bring_in", return_value=False):
            self.go()
        self.assertEqual(steps.record()["trouble"], steps.LATER)

    def test_it_never_looks_cut_off_while_something_takes_long(self):
        self.script("start.sh", "#!/bin/bash\nsleep 0.5\n")
        first = []
        real = self.run_one

        def run_one(args, wait_s=60):
            first.append(steps.record()["at"])
            return real(args, wait_s)
        with mock.patch.object(steps, "BEAT_S", 0.05), mock.patch.object(steps, "_run", run_one):
            steps.again()
        self.assertGreater(steps.record()["at"], first[-1] + 0.2)
        shown = steps.Shown("install", "x", steps.CARD)
        shown.tell(words="mine")
        with mock.patch.object(steps, "BEAT_S", 0.05), shown.kept_fresh():
            steps.Shown("install", "x", steps.CARD).tell(words="the next one's")
            time.sleep(0.2)
        self.assertEqual(steps.record()["words"], "the next one's")

    def test_a_rename_and_an_install_take_turns(self):
        with steps._alone("install"), contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual(steps.rename(), 1)
        self.assertIn("The install is at work", said.getvalue())
        self.assertEqual(steps.record(), {})
        over = []
        with steps._alone("rename"):
            t = threading.Thread(target=lambda: over.append(self.go()))
            t.start()
            time.sleep(0.2)
            self.assertFalse((self.app / ".tools" / "unfinished").exists())
        t.join(20)
        self.assertEqual(over, [0])

    def test_always_allow_is_passed_on(self):
        self.script("install.sh", INSTALL.replace("The orb is built: x", orb_build.ALWAYS_ALLOWED))
        self.go()
        self.assertIn(orb_build.ALWAYS_ALLOWED, steps.record()["trouble"])

    def test_one_that_nobody_was_watching_is_picked_up(self):
        (self.app / "wait-packages").touch()
        child = subprocess.Popen([str(self.app / "install.sh")], cwd=self.app, stdout=subprocess.DEVNULL)
        self.addCleanup(child.wait)
        for _ in range(500):
            if (self.app / "said-packages").exists():
                break
            time.sleep(0.01)
        threading.Timer(0.3, (self.app / "wait-packages").unlink).start()
        threading.Thread(target=child.wait).start()              # or it would stay in the list of programs
        with mock.patch.object(steps.subprocess, "Popen", side_effect=AssertionError("a second one")):
            self.assertEqual(steps.again(), 0)
        self.assertEqual(steps.record()["state"], "done")

    def test_only_one_watches(self):
        with steps._alone("install"), mock.patch.object(steps.subprocess, "Popen", side_effect=AssertionError):
            self.assertEqual(steps.run(), 0)

    def test_go_on_says_what_start_says(self):
        self.script("start.sh", "#!/bin/bash\necho \"It can't go on yet:\"; echo; echo '- It needs about 10 GB free.'; exit 1\n")
        self.assertEqual(steps.again(), 1)
        self.assertEqual((steps.record()["state"], steps.record()["trouble"]),
                         ("stopped", "It can't go on yet:\n- It needs about 10 GB free."))
        self.script("start.sh", "#!/bin/bash\n")
        self.assertEqual(steps.again(), 0)    # what it left going says the rest
        self.assertEqual(steps.record()["state"], "working")
        (self.app / "start.sh").unlink()
        with mock.patch.object(steps, "_run", return_value=None):
            self.assertEqual(steps.again(), 1)
        self.assertIn("./start.sh", steps.record()["trouble"])

    def test_an_install_finished_some_other_way_clears_an_old_card(self):
        for state, left in (("stopped", False), ("working", False), ("done", True)):
            shown = steps.Shown("install", "x", steps.CARD)
            shown.tell(state=state)
            with steps._alone("install"):
                steps.finished()              # whoever is watching says it better
            self.assertTrue(steps.record())
            steps.finished()
            self.assertEqual(bool(steps.record()), left, state)
        self.assertIn("-m assistant.install_steps finished", (REPO / "install.sh").read_text())

    def test_every_step_of_the_installer_is_on_the_card(self):
        said = re.findall(r'^\s*step "([^"]+)"', (REPO / "install.sh").read_text(), re.M)
        self.assertEqual(len(said), len(steps.STEPS))
        for at in said:
            (self.app / ".tools" / "unfinished").write_text(at + "\n")
            self.assertIn(steps.step_on(), steps.CARD, at)

    def test_a_disk_that_wont_take_it_stops_nothing(self):
        out = io.StringIO()
        with mock.patch.object(steps.json_state, "write", side_effect=OSError(28, "full")), contextlib.redirect_stdout(out):
            self.assertEqual(self.go(), 0)
        self.assertEqual(out.getvalue().count("couldn't be saved for the orb"), 1)

    def test_a_package_with_a_file_gone_or_cut_short_is_damaged(self):
        at = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, at)
        for name in ("whole", "gone", "short", "unlisted", "unnamed"):
            (at / f"{name}-1.0.dist-info").mkdir()
            (at / f"{name}-1.0.dist-info" / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: 1.0\n")
            (at / f"{name}-1.0.dist-info" / "RECORD").write_text(
                f"{name}.py,sha256=x,5\n__pycache__/{name}.cpython-312.pyc,,\n{name}-1.0.dist-info/RECORD,,\n")
            (at / f"{name}.py").write_text("x = 1")
        (at / "gone.py").unlink()
        (at / "short.py").write_text("x")
        (at / "unlisted-1.0.dist-info" / "RECORD").write_text("")           # a power cut can leave either one empty
        (at / "unnamed-1.0.dist-info" / "METADATA").write_text("")
        (at / "unnamed.py").unlink()
        with mock.patch.object(steps.sysconfig, "get_path", return_value=str(at)):
            self.assertEqual(steps.damaged(), ["gone", "short", "unlisted", "unnamed"])
            (self.app / "requirements.txt").write_text("")
            with mock.patch.object(models, "missing", return_value=False), mock.patch.object(orb_build, "ORB_APP", self.app / "no"):
                self.assertIn("4 of its Python packages are missing, damaged", steps.problems()[0])

    def test_whats_missing_is_said(self):
        with (mock.patch.object(models, "missing", return_value=False),
              mock.patch.object(orb_build, "ORB_APP", self.app), mock.patch.object(orb_build, "behind", return_value=False)):
            (self.app / "requirements.txt").write_text((REPO / "requirements.txt").read_text())
            self.assertEqual(steps.problems(), [])               # these are the ones it was tested with
            (self.app / "requirements.txt").write_text("numpy==0.0.1 ; x\nmade-up-thing==1.0 \\\n    --hash=x\n")
            self.assertIn("2 of its Python packages are", steps.problems()[0])
            (self.app / "requirements.txt").write_text("")
            with mock.patch.object(models, "missing", return_value=True):
                self.assertIn("voice files", steps.problems()[0])
            with mock.patch.object(orb_build, "behind", return_value=True):
                self.assertIn("install_steps rename", steps.problems()[0])
            (self.app / ".tools" / "updating.json").touch()
            self.assertIn("./update.sh", steps.problems()[0])


class NewName(unittest.TestCase):
    def setUp(self):
        self.asked, self.running, self.quiet = [], False, True
        self.addCleanup(shutil.rmtree, private_logs.HOME / "orb", ignore_errors=True)
        for p in (mock.patch.object(steps, "_ok", self.ok), mock.patch.object(orb_build, "build", self.build),
                  mock.patch.object(steps.household, "assistant_name", return_value="Robin")):
            p.start()
            self.addCleanup(p.stop)
        self.no, self.says, self.new = "", [], True

    def ok(self, args, wait_s=60):
        words = " ".join(str(a) for a in args[1:])
        self.asked.append(words)
        return self.quiet if "line_quiet" in words else self.running if "print" in words else True

    def build(self, say):
        for line in ("Putting the orb together...", "Signing it. " + orb_build.ASKS_TWICE, *self.says):
            say(line)
            self.seen = steps.record()
        if self.no:
            raise orb_build.NotBuilt(self.no)
        return self.new

    def rename(self):
        with contextlib.redirect_stdout(io.StringIO()):
            return steps.rename(sleep=lambda s: None)

    def test_it_asks_then_opens_the_new_one(self):
        self.assertEqual(self.rename(), 0)
        self.assertEqual((self.seen["title"], self.seen["ask"]), ("Giving the orb its name: Robin", orb_build.ASKS_TWICE))
        self.assertEqual(self.asked[-1], f"-g {orb_build.ORB_APP}")
        self.assertEqual((steps.record()["state"], steps.record()["trouble"]), ("done", ""))
        self.new = False                      # built already, but the old one may still be what's open
        self.asked.clear()
        self.rename()
        self.assertEqual(self.asked[-1], f"-g {orb_build.ORB_APP}")

    def test_the_assistant_starts_again_through_it_when_thats_no_trouble(self):
        self.running = True
        self.rename()
        self.assertEqual(self.asked[-1], "-m assistant.main agents install")
        self.quiet = False
        self.asked.clear()
        with mock.patch.object(steps, "QUIET_WAIT_S", 0), mock.patch.object(steps.bring_in, "__defaults__", (0, time.sleep)):
            self.rename()
        self.assertFalse([a for a in self.asked if "agents" in a])
        self.assertIn("the next time you log in", steps.record()["trouble"])

    def test_a_no_keeps_the_old_name(self):
        self.no = "The orb wasn't signed."
        self.assertEqual(self.rename(), 1)
        self.assertEqual((steps.record()["state"], self.asked), ("stopped", []))
        self.assertIn("It keeps the name it had", steps.record()["trouble"])

    def test_always_allow_is_passed_on(self):
        self.says = [orb_build.ALWAYS_ALLOWED + " Any program could."]
        self.rename()
        self.assertIn("Any program could", steps.record()["trouble"])


class BuiltInVoice(unittest.TestCase):
    def test_when_it_speaks(self):
        self.addCleanup(shutil.rmtree, private_logs.HOME / "orb", ignore_errors=True)
        with mock.patch.object(steps.subprocess, "Popen") as said, mock.patch.object(steps.time, "localtime") as at:
            for hour, asked, spoken in ((14, False, True), (23, False, False), (23, True, True), (7, False, False)):
                said.reset_mock()
                at.return_value.tm_hour = hour
                steps._speak("Hello.", asked)
                self.assertEqual(said.called, spoken, hour)
            json_state.write(private_logs.HOME / "orb" / "muted.json", {"muted": True})
            said.reset_mock()
            steps._speak("Hello.", True)
            said.assert_not_called()


class Kept(unittest.TestCase):
    """What the scripts promise, where only their words can show it."""

    def test_nothing_asks_and_nothing_is_piped_into_a_shell(self):
        for name in ("start.sh", "install.sh", "update.sh"):
            text = "\n".join(line for line in (REPO / name).read_text().splitlines() if not line.startswith("#"))
            self.assertNotRegex(text, r"\bread -|(?<!-)\bselect\b|\|\s*(ba|z)?sh\b", name)
        install = (REPO / "install.sh").read_text()
        self.assertRegex(install, r'UV_SHA256="[0-9a-f]{64}"')
        self.assertRegex(install, r"uv-aarch64-apple-darwin\.tar\.gz")

    def test_it_runs_before_any_package_is_here(self):
        """The orb is built, and updates are looked for, with Python alone."""
        for name in ("orb_build", "setup_record", "models", "release_update", "install_steps"):
            code = ("import sys; sys.path[:] = [p for p in sys.path if 'site-packages' not in p]; "
                    f"import assistant.{name}; print([m for m in ('numpy', 'httpx', 'claude_agent_sdk') if m in sys.modules])")
            r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=REPO)
            self.assertEqual((r.returncode, r.stdout.strip()), (0, "[]"), f"{name}: {r.stderr}")

    def test_the_password_is_explained_the_same_way_everywhere(self):
        readme = " ".join((REPO / "README.md").read_text().split())
        for said in (orb_build.ASKS_TWICE, readme):
            said = said.replace("*", "")
            for words in ("password twice", "not Always Allow", "only the next time the orb is built"):
                self.assertTrue(words in said, words)
        self.assertIn("orb_build import ASKS_TWICE", (REPO / "start.sh").read_text())

    def test_what_isnt_the_releases_is_left_out_of_git(self):
        self.assertIn(".tools/", (REPO / ".gitignore").read_text().split())


if __name__ == "__main__":
    unittest.main()
