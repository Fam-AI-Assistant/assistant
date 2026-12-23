# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The wake name: what counts as having heard it, what's said about a name
before it's settled on, and the making of what listens for it. LiveKit, its
tools and the training are stand-ins: nothing is brought, sent or trained here."""
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)

from assistant import backups, config, credentials, household as hh, install_steps, private_logs, setup_engine, setup_extras, setup_phone, setup_steps, wake_name as wn
from tools.wake_name import train

# What Apple's recognition really wrote down in the desk test, or what sounds the same. The phone's app is held to these too
# (WakeWordTests.swift).
IS_IT = {name: (it["yes"], it["no"]) for name, it in json.loads(
    (config.REPO / "ios/AssistantAppTests/wake-names.json").read_text(encoding="utf-8")).items()}


class HearingIt(unittest.TestCase):
    def test_the_same_sounds_and_not_nearly_the_same(self):
        for name, (yes, no) in IS_IT.items():
            for said in yes:
                self.assertTrue(wn.close(said, name), f"{said!r} is {name}")
            for said in no:
                self.assertFalse(wn.close(said, name), f"{said!r} isn't {name}")
        self.assertFalse(wn.close("anything", ""))
        self.assertTrue(wn.close("Hey Zoe", "Zo\u00eb"))
        self.assertTrue(wn.close("hey oneil", "O'Neil"))

    def test_both_together(self):
        for sure, heard, wakes in (
                (0.31, "Hey Myrtle", True), (0.29, "Hey Myrtle", False),               # heard: it needn't be very sure
                (0.61, "", True), (0.59, "", False), (0.61, "It is impossible", True),  # a TV over it: surer
                (0.61, "Hey Google", True),                                             # that's only a bad guess at it
                (0.99, "Hey Martha", False), (0.99, "Hey Merle", False), (0.99, "a marvel", False),    # another name like it
                (0.99, "Martha said so", True),                                         # no "hey" before it
                (0.79, None, False), (0.81, None, True)):                               # nobody to ask
            self.assertEqual(wn.wakes(sure, heard, "Myrtle"), wakes, (sure, heard))

    def test_a_name_that_was_heard_is_never_another(self):
        for name, (yes, _) in IS_IT.items():
            self.assertFalse(any(wn.another(said, name) for said in yes), name)
        self.assertFalse(wn.another("hey you", ""))


class AName(unittest.TestCase):
    def test_what_speaks_against_it(self):
        self.assertEqual(wn.advice("Juniper", ["Sam", "Robin", "Alexandra"]), [])
        for name, word in (("Siri", "answers to that"), ("Buddy", "all day"), ("Max", "short"), ("Jo", "short"), ("R2D2", "letters"), ("\u5c0f\u673a", "letters")):
            self.assertIn(word, " ".join(wn.advice(name)), name)
        for name, other in (("Myrtle", "Merle"), ("Rosalind", "Rosalyn"), ("Robin", "Robyn"), ("Winston", "Winston")):
            said = " ".join(wn.advice(name, [other]))
            self.assertIn("somebody at home", said, name)
            self.assertNotIn(other, said.replace(name, ""))                            # the assistant can read this

    def test_what_its_called_and_said(self):
        self.assertEqual((wn.phrase("Juniper"), wn.phrase("Mary Poppins")), ("hey juniper", "hey mary poppins"))
        for name, how in (("m\u02c8\u025c\u0279T\u1d4al", "M ER1 T AH0 L"), ("z\u02c8\u0254\u0279k", "Z AO1 R K"), ("\u02a4\u02c8un\u0259p\u0259\u0279", "JH UW1 N AH0 P ER0"),
                          ("j\u02c8\u0251\u0279\u0279\u0259", "Y AA1 R R AH0"), ("mi\u0259", "M IY1 AH0"), ("k\u01c3a", ""), ("", ""), ("st", "")):
            self.assertEqual(train.arpabet(name), how)


class Folder(unittest.TestCase):
    """With an assistant's folder of its own."""

    def setUp(self):
        self.home = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.name = "Juniper"
        self.patch(private_logs, "HOME", self.home / "own")
        self.patch(hh, "assistant_name", lambda: self.name)
        private_logs.owner_only(private_logs.HOME)

    def patch(self, where, name, value):
        p = mock.patch.object(where, name, value)
        p.start()
        self.addCleanup(p.stop)

    def model(self, words=b"a model"):
        at = self.home / "new.onnx"
        at.write_bytes(words)
        return at


class TheListener(Folder):
    def test_it_goes_in_the_app_only_if_its_this_names_and_good_enough(self):
        self.assertIn("nothing has been made", wn.why_not())
        wn.keep(self.model(), "Juniper", 0.884, 0.99)
        self.assertEqual((wn.why_not(), wn.for_the_app()), ("", wn.listener()))
        self.assertEqual(wn.listener().stat().st_mode & 0o777, 0o600)
        self.assertIn("88 in 100", wn.how_it_did())
        self.name = "Robin"
        self.assertIn("listens for Juniper, and the name is Robin now", wn.why_not())
        self.assertIsNone(wn.for_the_app())
        self.name = "juniper"                 # only its capitals
        self.assertEqual(wn.why_not(), "")
        wn.listener().write_bytes(b"something else")
        self.assertIn("isn't the one that was made", wn.why_not())
        wn.keep(self.model(), "Juniper", 0.6, 0.1)
        self.assertIn("isn't heard surely enough", wn.why_not())
        self.assertEqual([wn.unsure(n) for n in ("Juniper", "Robin")], [True, False])

    def test_turned_off_the_app_gets_none(self):
        wn.keep(self.model(), "Juniper", 0.9, 0.5)
        wn.turn(False)
        self.assertEqual((wn.for_the_app(), wn.why_not()), (None, ""))
        wn.turn(True)
        self.assertEqual(wn.for_the_app(), wn.listener())

    def test_a_new_one_that_cant_be_saved_leaves_the_one_before(self):
        wn.keep(self.model(b"the old one"), "Juniper", 0.9, 0.5)
        with mock.patch.object(wn.json_state, "write", side_effect=OSError), self.assertRaises(OSError):
            wn.keep(self.model(b"the new one"), "Juniper", 0.95, 0.5)
        self.assertEqual((wn.why_not(), wn.listener().read_bytes()), ("", b"the old one"))
        wn.keep(self.model(b"the new one"), "Juniper", 0.95, 0.5)
        self.assertEqual([p.read_bytes() for p in wn.folder().glob("*.onnx")], [b"the new one"])

    def test_its_kept_in_a_backup_and_what_its_made_from_isnt(self):
        self.assertIn("wake-making", backups.NOT_KEPT)
        self.assertNotIn("wake", backups.NOT_KEPT)
        self.assertEqual(train._folder().relative_to(private_logs.HOME).parts[0], "wake-making")

    def test_the_command(self):
        def says(*argv):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                return wn.main(list(argv)), out.getvalue()
        self.assertEqual(says()[0], 1)
        self.assertIn("Nothing against it", says("Juniper")[1])
        self.assertEqual(says("--help")[0], 2)


TRIED = {"score": 0.84, "at_threshold": {"threshold": 0.5, "recall": 0.884, "fpph": 0.99}, "media": None}


class Making(Folder):
    """train.py, with a stand-in for each program it runs."""

    def setUp(self):
        super().setUp()
        self.ran, self.missing, self.guessed, self.fails, self.steps, self.said, self.did = [], [], [], {}, [], [], TRIED
        self.patch(train, "_uv", lambda: Path("uv"))
        self.patch(train, "_run", self.run_it)
        self.patch(train, "said_as", lambda w: "JH UW1 N")
        self.patch(train.shutil, "disk_usage", lambda _: mock.Mock(free=99e9))
        self.patch(train.os, "sysconf", lambda what: 2**14 if what == "SC_PAGE_SIZE" else 2**20)
        self.patch(hh, "load", lambda: mock.Mock(problem="", people={}))
        for name, value in zip(train.KEYS.values(), ("wss://made-up.livekit.cloud", "APItest", "test-token-test-token")):
            credentials.put(name, value)

    def run_it(self, args, log, keys=False, say=None):
        args = [str(a) for a in args]
        self.ran.append((args, keys))
        for word, why in self.fails.items():
            if word in args:
                raise train.NotMade(train.why(why, log, keys))
        if "venv" in args:
            Path(args[-1]).mkdir(parents=True)
        if "-c" in args:
            return json.dumps([self.guessed, self.missing])
        if "train" in args:
            (train._folder() / f"{wn.phrase(self.name).replace(' ', '_')}.onnx").write_bytes(b"a model")
        return "a note first\n" + json.dumps(self.did, indent=2) + "\nand one after" if "eval" in args else ""

    def make(self):
        return train.make(self.said.append, self.steps.append)

    def what(self):
        return [next(w for w in ("venv", "sync", "-c", "setup", "train", "eval") if w in args) for args, _ in self.ran]

    def test_all_of_it(self):
        kept = {".cache/livekit-wakeword/datasets/hey_juniper", ".cache/lkwb/tts/ab"}
        for there in (*kept, ".cache/huggingface/hub", ".cache/livekit-wakeword/pools", ".cache/livekit-wakeword/runs/hey_juniper",
                      ".cache/lkwb/sources/musan"):
            (train._folder() / there).mkdir(parents=True)
        got = self.make()
        self.assertEqual(self.what(), ["venv", "sync", "-c", "setup", "train", "eval"])
        self.assertEqual(self.steps, list(install_steps.WAKE_STEPS))
        self.assertEqual((got["name"], got["heard"], got["false_an_hour"], wn.why_not()), ("Juniper", 0.884, 0.99, ""))
        self.assertEqual([keys for _, keys in self.ran], [False, False, False, True, False, False])     # the key: only for the voices
        self.assertIn("--require-hashes", self.ran[1][0])
        there = {str(p.relative_to(train._folder())) for p in (train._folder() / ".cache").glob("**/") if not any(p.iterdir())}
        self.assertEqual(there, kept)                                                  # what cost some of the allowance
        self.assertFalse((train._folder() / ".venv").exists())
        settings = (train._folder() / "name.yaml").read_text()
        self.assertIn('wakeword: "hey juniper"\n', settings)
        self.assertNotIn("pronunciations", settings)

    def test_a_name_no_dictionary_has_is_said_the_assistants_way(self):
        self.name, self.missing = "Zyloh", ["zyloh"]
        self.make()
        self.assertTrue((train._folder() / "name.yaml").read_text().endswith('pronunciations:\n  "zyloh": "JH UW1 N"\n'))
        self.missing, self.guessed = [], ["zyloh"]      # and one its makers would only put together from other words
        self.make()
        self.assertIn('"zyloh": "JH UW1 N"', (train._folder() / "name.yaml").read_text())
        self.patch(train, "said_as", lambda w: "")
        self.make()                           # then their guess has to do
        self.assertNotIn("pronunciations", (train._folder() / "name.yaml").read_text())
        self.missing = ["zyloh"]
        with self.assertRaisesRegex(train.NotMade, "how that name is said"):
            self.make()

    def test_it_goes_on_from_where_it_stopped_and_the_old_one_stays_till_then(self):
        wn.keep(self.model(b"the old one"), "Juniper", 0.9, 0.1)
        self.fails = {"train": "RuntimeError: something odd"}
        with self.assertRaisesRegex(train.NotMade, "All of what was said is in"):
            self.make()
        self.assertEqual(wn.listener().read_bytes(), b"the old one")
        self.fails = {}
        self.ran.clear()
        self.make()
        self.assertNotIn("venv", self.what())                                          # the tools were here
        self.assertEqual(wn.listener().read_bytes(), b"a model")

    def test_with_the_allowance_gone_only_the_voices_stay(self):
        for there in (".cache/lkwb/tts/ab", ".cache/lkwb/sources/musan"):
            (train._folder() / there).mkdir(parents=True)
        self.fails = {"setup": "TTS failed: status_code=429, quota exceeded"}
        with self.assertRaisesRegex(train.NotMade, "used up"):
            self.make()
        self.assertEqual([(train._folder() / there).exists() for there in (".cache/lkwb/tts/ab", ".cache/lkwb/sources", ".venv")],
                         [True, False, False])

    def test_the_learning_isnt_done_twice(self):
        self.fails = {"eval": "odd"}
        with self.assertRaises(train.NotMade):
            self.make()
        self.fails = {}
        self.ran.clear()
        self.make()
        self.assertEqual(self.what(), ["-c", "setup", "eval"])
        self.ran.clear()
        self.make()                           # asked for again once it was made, it's learned again
        self.assertIn("train", self.what())

    def test_a_worse_one_never_takes_the_place_of_a_good_one(self):
        wn.keep(self.model(b"the old one"), "Juniper", 0.9, 0.1)
        self.did = {"at_threshold": {"recall": 0.7, "fpph": 0.5}}
        self.assertEqual((self.make(), wn.listener().read_bytes(), wn.why_not()), ({}, b"the old one", ""))
        self.name = "Robin"                   # there's none for this one yet, so how it did is worth knowing
        self.make()
        self.assertTrue(wn.unsure("Robin"))

    def test_a_new_name_meanwhile_is_never_given_the_old_ones(self):
        real = self.run_it

        def renamed(args, *more, **how):
            out = real(args, *more, **how)
            if "eval" in [str(a) for a in args]:
                self.name = "Robin"
            return out
        self.patch(train, "_run", renamed)
        with self.assertRaisesRegex(train.NotMade, "another name meanwhile"):
            self.make()
        self.assertEqual(wn.record(), {})

    def test_what_went_wrong_in_words(self):
        refused = ("LiveKit Inference TTS refused a test request (cartesia/sonic-3: %s). A 401 means LIVEKIT_API_KEY / LIVEKIT_API_SECRET "
                   "are wrong, expired or for another project; otherwise check your LiveKit plan's TTS quota and the network.")
        short = ("TTS failed (cartesia/sonic-3 'Hey Juniper', attempt 2): %s\n900/1000\n12 of 1000 clips failed TTS for 'hey juniper' (steered "
                 "train set), so it was not kept. Check LIVEKIT_URL, LIVEKIT_API_KEY and LIVEKIT_API_SECRET (`lk app env -w` writes them), your "
                 "LiveKit plan's TTS quota and the network")
        for theirs in (refused, short):
            for said, means in (("401 Unauthorized", "doesn't take that key"), ("status_code=429, quota exceeded", "used up"),
                                ("Cannot connect to host", "internet"), ("odd", "is in /x/log")):
                self.assertIn(means, train.why(theirs % said, Path("/x/log"), True), said)
        for said in ("step 401/5000 loss 0.2 RuntimeError: MPS out of memory", "429/5000\nRuntimeError: odd", 'File "neural_network.py"\nerror'):
            self.assertIn("is in /x/log", train.why(said, Path("/x/log"), True), said)
        for said, means in (("error: HTTP 401", "is in /x/log"), ("only 3 GB free in your home directory", "enough room"),
                            ("OSError: [Errno 28] No space left on device", "ran out of room"), ("error: Connection reset by peer", "internet"),
                            ("no pronunciation for 'zork'", "how that name is said"), ("odd", "is in /x/log")):
            self.assertIn(means, train.why(said, Path("/x/log")), said)

    def test_whats_missing_is_said_first(self):
        self.assertEqual(train.ready(), "Juniper")
        self.patch(train.shutil, "disk_usage", lambda _: mock.Mock(free=5e9))
        with self.assertRaisesRegex(train.NotMade, "has 5 free"):
            train.ready()
        credentials.forget("livekit-secret")
        with self.assertRaisesRegex(train.NotMade, "key isn't saved"):
            train.ready()
        self.patch(train.os, "sysconf", lambda what: 2**14 if what == "SC_PAGE_SIZE" else 2**19)
        with self.assertRaisesRegex(train.NotMade, "8 GB of memory"):
            train.ready()
        self.name = "R2D2"
        with self.assertRaisesRegex(train.NotMade, "letters"):
            train.ready()
        self.assertEqual(self.ran, [])

    def test_only_one_at_a_time(self):
        with train._alone(), self.assertRaisesRegex(train.NotMade, "already"):
            self.make()


class ForReal(Folder):
    """The parts of it that start programs, with small ones that are really started."""

    def program(self, body):
        private_logs.owner_only(train._folder())
        at = self.home / "program"
        at.write_text(f"#!/bin/sh\n{body}\n")
        at.chmod(0o700)
        return [at], train._folder() / "log"

    def test_the_key_and_the_home_each_one_gets(self):
        for name in train.KEYS.values():
            credentials.put(name, "test-token")
        without, with_ = (dict(x.split("=", 1) for x in train._run(*self.program("/usr/bin/env"), keys=k).splitlines()) for k in (False, True))
        self.assertEqual(set(with_) - set(without), set(train.KEYS))
        self.assertEqual((without["HOME"], without["UV_PYTHON_DOWNLOADS"]), (str(train._folder()), "never"))
        self.assertEqual((without["ORT_DISABLE_TELEMETRY"], with_["HF_HUB_DISABLE_TELEMETRY"]), ("1", "1"))     # the tools' own makers aren't told

    def test_what_it_says_is_kept_and_a_failure_is_told(self):
        seen, (it, log) = [], self.program(r"printf '\033[1mone\033[0m\n\ntwo\n'")
        self.assertEqual(train._run(it, log, say=seen.append), "one\ntwo")
        self.assertEqual((seen, log.read_text(), log.stat().st_mode & 0o777), (["one", "two"], "one\ntwo\n", 0o600))
        with self.assertRaisesRegex(train.NotMade, "doesn't take that key"):
            train._run(*self.program("echo error: 401 Unauthorized; exit 1"), keys=True)
        with self.assertRaisesRegex(train.NotMade, "couldn't be run"):
            train._run([self.home / "gone"], log)

    def test_it_stops_at_the_first_clip_the_allowance_wont_cover(self):
        """In LiveKit's own words, December 2026. Its makers' program would go on for all the others."""
        it, log = self.program("echo \"WARNING TTS failed (rime/mistv3/karst 'hey', attempt 1): message='TTS credit quota exhausted. Wait for the "
                               "next billing cycle or upgrade your plan. (429 Too Many Requests)', status_code=429\"; exec sleep 30")
        began = time.monotonic()
        with self.assertRaisesRegex(train.NotMade, "used up"):
            train._run(it, log, keys=True, say=train._spent)
        self.assertLess(time.monotonic() - began, 15)
        train._spent("TTS failed (429 Too Many Requests: too many at once)")      # its makers' program tries that one again itself

    def test_how_it_did_is_read_or_said_to_be_unreadable(self):
        self.assertEqual(train.scored(json.dumps(TRIED)), (0.884, 0.99))
        for odd in ("", "{}", "no {json} here", '{"at_threshold": {"recall": "x"}}'):
            with self.assertRaises(train.NotMade):
                train.scored(odd)


class OnTheCard(Folder):
    """install_steps.wake, watching a stand-in for train.py."""

    def setUp(self):
        super().setUp()
        self.repo = self.home / "repo"
        (self.repo / "tools/wake_name").mkdir(parents=True)
        self.patch(install_steps, "REPO", self.repo)

    def stand_in(self, body):
        (self.repo / "tools/wake_name/train.py").write_text(f"import sys, time\ndef p(x): print(x, flush=True)\n{body}\n")

    def test_the_steps_the_end_and_a_day_to_read_it(self):
        self.stand_in("p('== Its tools'); p('Bringing the tools'); p('== Learning the name'); p('Learning it'); p(\"It's made. 88 in 100.\")")
        seen, real = [], install_steps.Shown.tell

        def tell(shown, *a, **k):
            real(shown, *a, **k)
            seen.append(([s["state"] for s in shown.now["steps"]], shown.now["words"]))
        with mock.patch.object(install_steps.Shown, "tell", tell):
            self.assertEqual(install_steps.main(["wake"]), 0)
        self.assertIn((["done", "done", "now", "left"], "Learning it"), seen)
        got = install_steps.record()
        self.assertEqual((got["what"], got["state"], got["words"], got["next"]), ("wake", "done", "It's made. 88 in 100.", "read"))
        self.assertIn("Hey Juniper", got["title"])

    def test_what_stopped_it_is_on_the_card(self):
        self.stand_in("p('== Its tools'); p('The free allowance is used up.'); sys.exit(1)")
        self.assertEqual(install_steps.wake(), 1)
        self.assertEqual((install_steps.record()["state"], install_steps.record()["trouble"]), ("stopped", "The free allowance is used up."))

    def test_it_leaves_the_card_to_something_else_until_thats_over_and_read(self):
        other, waited = install_steps.Shown("rename", "Giving the orb its name", install_steps.RENAMING), []
        other.tell(install_steps.RENAMING[1])
        self.stand_in("p('== Its tools'); p('go'); p('== Trying it out'); p(\"It's made.\")")

        def sleep(_):
            waited.append(install_steps.record()["what"])
            self.assertFalse(install_steps.waking())                                   # only its last words wait
            if len(waited) == 3:
                other.done("Done")
            if len(waited) == 6:              # and those were read
                install_steps.json_state.write(install_steps._path(), {**install_steps.record(), "at": time.time() - install_steps.READ_S - 1})
        self.assertEqual(install_steps.wake(sleep), 0)
        self.assertEqual(waited, ["rename"] * 6)
        self.assertEqual((install_steps.record()["what"], install_steps.record()["words"]), ("wake", "It's made."))

    def test_its_card_comes_back_by_itself(self):
        mine = install_steps.Aside("wake", "Making it", install_steps.WAKE_STEPS)
        mine.tell(install_steps.WAKE_STEPS[2])
        install_steps.Shown("setup", "Another", ()).done("Done")
        with mock.patch.object(install_steps, "BEAT_S", 0.01):
            with mine.kept_fresh():
                time.sleep(0.1)
                self.assertEqual(install_steps.record()["what"], "setup")
                install_steps.json_state.write(install_steps._path(), {**install_steps.record(), "at": 1})
                end = time.monotonic() + 5
                while install_steps.record()["what"] != "wake" and time.monotonic() < end:
                    time.sleep(0.01)
        self.assertEqual(install_steps.record()["what"], "wake")

    def test_somebody_only_asking_doesnt_keep_it_from_starting(self):
        self.stand_in("p('done')")
        real, turns = install_steps._alone, []

        @contextlib.contextmanager
        def busy(what, wait=False):
            turns.append(what)
            if len(turns) < 3:
                yield False
            else:
                with real(what, wait) as mine:
                    yield mine
        with mock.patch.object(install_steps, "_alone", busy):
            install_steps.wake(lambda s: None)
        self.assertEqual(install_steps.record()["state"], "done")

    def test_stopping_it_ends_what_it_runs(self):
        """Really started, in a group of its own, as setup and the orb start it."""
        self.stand_in(f"open({str(self.home / 'child')!r}, 'w').write(str(__import__('os').getpid())); p('== Its tools'); time.sleep(60)")
        go = ("import sys; from pathlib import Path; from assistant import private_logs, install_steps as i, household as h; "
              "private_logs.HOME = Path(sys.argv[1]); i.REPO = Path(sys.argv[2]); h.assistant_name = lambda: 'Juniper'; sys.exit(i.wake())")
        self.assertFalse(install_steps.waking())
        it = subprocess.Popen([sys.executable, "-c", go, str(private_logs.HOME), str(self.repo)], cwd=config.REPO, start_new_session=True,
                              stdout=subprocess.DEVNULL)
        self.addCleanup(it.wait)
        self.addCleanup(it.kill)
        end = time.monotonic() + 20
        while not (self.home / "child").exists() and time.monotonic() < end:
            time.sleep(0.05)
        self.assertTrue(install_steps.waking())
        with mock.patch.object(install_steps.subprocess, "Popen", side_effect=AssertionError):
            self.assertEqual(install_steps.wake(lambda s: None), 0)                                  # one at a time
        self.assertTrue(install_steps.stop_wake(sleep=lambda s: (it.poll(), time.sleep(0.05))))
        self.assertEqual(it.wait(10), 1)
        with self.assertRaises(ProcessLookupError):
            os.kill(int((self.home / "child").read_text()), 0)
        self.assertEqual(install_steps.record()["trouble"], install_steps.WAKE_STOPPED)


class InSetup(Folder):
    def setUp(self):
        super().setUp()
        self.here, self.at_work, self.started, self.said, self.asked = True, False, [], [], []
        self.answers = {"phone": setup_phone.ON}
        self.people = {}
        for where, name, value in (
                (wn, "app_here", lambda: self.here), (install_steps, "waking", lambda: self.at_work),
                (install_steps, "start_wake", lambda: self.started.append("start")),
                (install_steps, "stop_wake", lambda: self.started.append("stop") or True),
                (hh, "load", lambda: mock.Mock(problem="", people=self.people))):
            self.patch(where, name, value)

    GIVEN = {"wake name": "yes", "wake name.livekit-url": "wss://made-up.livekit.cloud", "wake name.livekit-key": "APItest0000",
             "wake name.livekit-secret": "test-token-test-token"}

    def go(self, **answers):
        given = {**self.GIVEN, **{k.replace("__", ".").replace("_", " "): v for k, v in answers.items()}}
        s = mock.Mock(answers=self.answers, kept=0, say=self.said.append)
        step, q = setup_steps._wake_name(s, ""), None
        self.asked.clear()
        try:
            q = next(step)
            while True:
                self.asked.append(q)
                q = step.send(q.read(given[q.key]))
        except StopIteration as e:
            return e.value

    def keys(self):
        return [q.key for q in self.asked]

    def stands(self):
        return setup_steps._wake_stands(self.answers)

    def test_nothing_is_asked_until_the_app_can_listen(self):
        self.here = False
        self.assertTrue(self.go())
        self.assertEqual((self.keys(), self.started, self.stands(), setup_steps._wake_now({})), ([], [], True, "not in this version yet"))
        self.here = True
        self.assertFalse(self.stands())       # so setup asks then

    def test_the_app_in_this_folder_can(self):
        self.assertTrue((config.REPO / wn.APP_PART).is_file())

    def test_nor_without_a_phone(self):
        self.answers["phone"] = setup_phone.NO
        self.assertTrue(self.go())
        self.assertEqual((self.keys(), self.stands()), ([], True))
        self.answers["phone"] = setup_phone.ON
        self.assertFalse(self.stands())

    def test_yes_asks_for_the_key_and_begins(self):
        self.assertTrue(self.go())
        self.assertEqual(self.keys(), list(self.GIVEN))
        self.assertEqual((self.started, self.answers["wake name"]), (["start"], "on"))
        self.assertEqual(credentials.get("livekit-secret"), "test-token-test-token")
        self.assertTrue(all(q.kind == setup_engine.HIDDEN for q in self.asked[1:]))
        self.assertNotIn("test-token", " ".join(self.said))
        self.assertTrue(self.go(**{"wake name.same key": "yes"}))                      # saved: it isn't asked again
        self.assertEqual(self.keys(), ["wake name", "wake name.same key"])

    def test_no_and_half_a_key_begin_nothing(self):
        self.assertTrue(self.go(**{"wake name": "no"}))
        self.assertFalse(self.go(**{"wake name.livekit-secret": ""}))
        self.assertEqual((self.started, credentials.get("livekit-url")), ([], ""))
        with self.assertRaises(setup_engine.DoesntFit):
            self.go(**{"wake name.livekit-key": "not a key"})

    def test_a_poor_name_is_told_and_may_be_kept(self):
        self.name, self.people = "Myrtle", {"a": mock.Mock(called=["Merle"])}
        self.people["a"].name = "Merle Example"
        self.assertFalse(self.go(**{"wake name.name": ""}))
        self.assertIn("somebody at home", " ".join(self.asked[-1].about))
        self.assertNotIn("Merle", " ".join(self.asked[-1].about))
        self.assertTrue(self.go(**{"wake name.name": "go on with it"}))
        self.name = "R2D2"                    # nothing can be made for that one
        self.assertFalse(self.go())
        self.assertEqual(self.started, ["start"])

    def test_one_thats_at_work_or_made(self):
        self.at_work = True
        self.assertEqual(setup_steps._wake_now({}), "being made")
        self.assertTrue(self.go(**{"wake name.working": ""}))
        self.assertEqual(self.started, [])
        self.go(**{"wake name.working": "stop it"})
        self.assertEqual(self.started, ["stop"])
        self.at_work = False
        wn.keep(self.model(), "Juniper", 0.9, 0.5)
        self.assertEqual(setup_steps._wake_now({}), "made for Juniper")
        self.assertTrue(self.go(**{"wake name.made": ""}))
        self.assertEqual((self.keys(), self.answers["wake name"], wn.on()), (["wake name.made"], "on", True))
        self.go(**{"wake name.made": "turn it off"})
        self.assertEqual((self.answers["wake name"], wn.for_the_app(), setup_steps._wake_now({})), ("no", None, "made, and turned off"))
        self.go(**{"wake name.made": ""})     # Return leaves it as it is
        self.assertFalse(wn.on())
        self.assertEqual(self.started, ["stop"])
        self.go(**{"wake name.made": "make it again"})
        self.assertEqual(self.started, ["stop", "start"])
        self.name = "Robin"
        self.assertEqual(setup_steps._wake_now({}), "needs making again")

    def test_one_that_did_poorly_says_so_before_it_costs_another_hour(self):
        wn.keep(self.model(), "Juniper", 0.75, 0.5)
        self.assertEqual(setup_steps._wake_now({}), "made, but not heard surely enough")
        self.assertFalse(self.go(**{"wake name.name": ""}))
        self.assertIn("caught 75 in 100", " ".join(self.asked[-1].about))

    def test_the_last_check_wont_send_them_off_to_restart_meanwhile(self):
        for self.at_work in (True, False):
            with mock.patch.object(setup_extras.closing_check, "summary", lambda: ([], [], [])), \
                    mock.patch("assistant.main.agents_set", lambda: ["main"]), mock.patch.object(setup_extras, "_all_running", lambda s: iter(())):
                q = next(setup_extras.last_check(mock.Mock(say=self.said.append), ""))
            self.assertEqual("still being made" in " ".join(str(x) for x in q.about), self.at_work)


class WhatItsMadeFrom(unittest.TestCase):
    HERE = config.REPO / "tools" / "wake_name"

    def test_every_package_has_its_version_and_checksum(self):
        text = (self.HERE / "requirements.txt").read_text()
        packages = re.findall(r"^([A-Za-z0-9._-]+)==(\S+) \\\n    --hash=sha256:[0-9a-f]{64}", text, re.M)
        lines = [x for x in text.splitlines() if x and x[0] not in " #"]
        self.assertEqual(len(packages), len(lines))
        got = dict(packages)
        notices = (config.REPO / "THIRD-PARTY-NOTICES.md").read_text()
        for name, called in (("livekit-wakeword", "LiveKit WakeWord"), ("livekit-wakeword-bench", "livekit-wakeword-bench")):
            self.assertIn(f"{called} {got[name]}", notices)

    def test_the_settings_and_the_readme_say_what_the_code_does(self):
        settings = (self.HERE / "config.yaml").read_text()
        self.assertEqual(settings.count('wakeword: ""\n'), 1)
        self.assertIn("plan: build\n", settings)                                       # all a free account may
        readme = (self.HERE / "README.md").read_text()
        self.assertIn(f"The listener alone, at {wn.LOOSE} ", readme)
        self.assertIn(f"The listener alone, at {wn.SURE} ", readme)


if __name__ == "__main__":
    unittest.main()
