# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setup's first questions: the talk key tried out with macOS's leave for it,
what's here already, how it talks and sounds, quiet hours, and Obsidian with a
folder the notes can live in. Nothing here makes a sound, listens, looks at the
network, or puts an app on this Mac."""
import contextlib
import io
import json
import os
import plistlib
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests.test_orb_gate import InIt
from tests.test_setup import Alone, Heard, Typed, undo

from assistant import (
    boot_file, config, downloads, household as hh, json_state, main as program, models, mouth, obsidian,
    orb_controls, permissions, private_logs, screen_text, setup, setup_engine as engine, setup_record, setup_steps,
    setup_window as sw, signals, voice_samples, what_they_have)

REAL = {"app": obsidian.app, "is_open": obsidian.is_open, "install": obsidian.install, "open_notes": obsidian.open_notes,
        "play": voice_samples.play, "mac": what_they_have.mac, "ha": what_they_have.home_assistant}


def trying(*states):
    """Trying the key, going through these. The last one stays."""
    left = list(states)

    class One(Heard):
        def now(self):
            return left.pop(0) if len(left) > 1 else left[0]
    return One


class Flow(Typed):
    """One step by itself, answered as data."""

    def setUp(self):
        super().setUp()
        self.said, self.open = [], None

    def session(self, step, **kept):
        if self.open:
            self.open.close()
        self.open = s = engine.Session(setup_steps.STEPS, self.said.append, only=step)
        self.addCleanup(s.close)
        s.answers.update(kept)
        s.start()
        return s

    def through(self, step, *answers):
        s = self.session(step)
        for a in answers:
            s.answer(a)
        self.assertIsNone(s.question, s.question and s.question.ask)
        s.close()
        return s


class TheTalkKey(Flow):
    ALLOWED = {"mic": "yes", "keys": "yes"}

    def look(self, state, **more):
        with mock.patch.object(permissions, "Trying", trying({"state": state, **more})), \
                mock.patch.object(permissions, "who", return_value="Juniper"):
            s = self.session("talk key")
            s.answer("f13")
            s.answer("yes")
            self.assertEqual(s.question.kind, engine.WATCH)
            lines, over = s.question.look()
            s.close()
        return " ".join(lines), over

    def test_it_says_what_macos_wants_in_the_apps_own_name(self):
        for state, more, words in (
                ("starting", {}, "Getting ready"),
                ("asking", {"mic": "not asked", "keys": "no"}, "whether Juniper may use the microphone"),
                ("asking", {"mic": "no", "keys": "no"}, "Privacy & Security, Microphone, and turn on Juniper"),
                ("asking", {"mic": "yes", "keys": "no"}, "Input Monitoring, and turn on Juniper"),
                ("ready", {}, "Hold down f13"), ("held", {}, "Let go"), ("working", {}, "Working out"),
                ("heard", {"words": ""}, "Nothing was heard"), ("trouble", {"why": "No microphone."}, "No microphone.")):
            got, over = self.look(state, **more)
            self.assertIn(words, got)
            self.assertFalse(over, state)
        self.assertEqual(self.look("heard", words="hello there"), ("", True))

    def test_whats_heard_is_shown_and_the_key_saved_last(self):
        s = self.session("talk key")
        s.answer("f13")
        s.answer("yes")
        with self.assertRaises(engine.DoesntFit):
            s.answer("done")                                               # typing it isn't doing it
        s.watched()
        self.assertIn("what's for dinner", s.question.about[0])
        self.assertIsInstance(s.question.about[0], engine.Now)              # so the assistant isn't told
        self.assertEqual(config.load()["ptt_key"], "home")
        s.answer("another key")
        for a in ("right_cmd", "yes", None, "try again", None, "yes"):
            s.watched() if a is None else s.answer(a)
        self.assertIsNone(s.question)
        self.assertEqual(config.load()["ptt_key"], "right_cmd")

    def test_the_page_it_opens_and_going_on_without(self):
        for mic, page in (("no", "mic"), ("yes", "keys")):
            with mock.patch.object(permissions, "Trying", trying({"state": "asking", "mic": mic, "keys": "no"})), \
                    mock.patch.object(permissions, "open_settings") as opened:
                self.through("talk key", "f13", "yes", "settings", "skip")
            opened.assert_called_once_with(page)
            self.assertEqual(config.load()["ptt_key"], "f13")

    def test_closing_it_partway_stops_the_listening(self):
        ended = []

        class One(Heard):
            def __exit__(self, *_):
                ended.append(1)
        with mock.patch.object(permissions, "Trying", One):
            s = self.session("talk key")
            s.answer("f13")
            s.answer("yes")
            s.close()
        self.assertEqual(ended, [1])
        self.assertEqual(config.load()["ptt_key"], "home")

    def test_no_home_key_on_a_laptop_unless_its_theirs(self):
        what_they_have.mac.return_value = what_they_have.Mac(True, True, 16)
        self.assertNotIn("home", [p.value for p in self.session("talk key").question.picks])
        config.apply(ptt_key="home")
        self.assertEqual(self.session("talk key").question.keep, "home")

    def test_typed_it_prints_each_change_and_takes_words(self):
        states = ({"state": "starting"}, {"state": "ready"}, {"state": "ready"}, {"state": "held"}, {"state": "heard", "words": "hi"})
        with mock.patch.object(permissions, "Trying", trying(*states)), mock.patch("select.select", return_value=([], [], [])):
            code, said = self.run_it(["f13", "", ""])
        self.assertLess(said.index("Getting ready"), said.index("Hold down f13"))
        self.assertEqual(said.count("Hold down f13"), 1)
        self.assertIn("talk key", setup.progress()["done"])
        undo("talk key")
        with mock.patch.object(permissions, "Trying", trying({"state": "ready"})), \
                mock.patch("select.select", return_value=([1], [], [])):
            with mock.patch.object(setup.sys, "stdin") as stdin:
                stdin.readline.side_effect = ["\n", "what\n", "skip\n"]
                with engine.Session(setup_steps.STEPS, print, only="talk key") as s, mock.patch("sys.stdout", io.StringIO()) as out:
                    s.start()
                    s.answer("f13")
                    s.answer("yes")
                    setup._ask(s)
                    self.assertIsNone(s.question)
        self.assertIn("Type one of", out.getvalue())


class MacOSNewYes(Alone):
    def test_a_new_yes_starts_the_assistant_again_once(self):
        """The key stays the same, but the assistant that's running was started before macOS allowed it."""
        self.set_up()
        with mock.patch.object(permissions, "asked_macos", True):
            self.assertEqual(self.open("talk key", ["", "no"])[0], 0)
            self.restarted.assert_called_once()
            self.open("talk key", ["", "no"])
            self.restarted.assert_called_once()


class TryingIt(unittest.TestCase):
    """The two ends of it, with nothing really started, asked or heard."""

    def setUp(self):
        self.addCleanup(permissions.shutil.rmtree, permissions.FOLDER, ignore_errors=True)
        self.addCleanup(setattr, permissions, "asked_macos", False)
        p = mock.patch.object(permissions, "_until_nobody_wants_it")
        p.start()
        self.addCleanup(p.stop)

    def ask(self, want=permissions.KEY, key="f13"):
        private_logs.owner_only(permissions.FOLDER)
        got = {"id": "0123456789abcdef", "want": want, "key": key}
        json_state.write(permissions.ASK, got)
        return got

    def test_the_assistant_starts_as_the_listener_only_while_its_wanted(self):
        self.assertFalse(permissions.wanted())
        self.ask()
        self.assertTrue(permissions.testing() and permissions.wanted())
        with mock.patch.object(permissions, "serve", return_value=75) as serve, \
                mock.patch.object(program, "one_at_a_time", side_effect=AssertionError):
            self.assertEqual(program.main([]), 75)
        serve.assert_called_once()
        json_state.write(permissions.SAID, {"id": "0123456789abcdef", "pid": os.getpid(), "state": "ready"})
        self.assertFalse(permissions.wanted())                             # one is at it already
        json_state.write(permissions.SAID, {"id": "0123456789abcdef", "pid": 0, "state": "asking"})
        self.assertTrue(permissions.wanted())                              # macOS ended it to let it in, and this is it, back
        old = time.time() - 10
        os.utime(permissions.ASK, (old, old))
        self.assertFalse(permissions.testing() or permissions.wanted())    # setup is gone
        for odd in ("[]", "{", json.dumps({"id": "../../x", "want": "key"}), json.dumps({"id": "0123456789abcdef", "want": "all"})):
            permissions.ASK.write_text(odd)
            self.assertFalse(permissions.wanted(), odd)

    def test_the_running_assistant_leaves_the_key_to_it(self):
        self.ask()
        listening = program.Listening.__new__(program.Listening)
        listening.stopped = threading.Event()
        listening.line = mock.Mock()
        presses = iter([True, True, False])
        listening.hold_to_talk(mock.Mock(wait_press=lambda: next(presses)), mock.Mock(side_effect=AssertionError))
        listening.line.pressed.assert_not_called()

    def test_with_an_orb_macos_starts_its_helper_once(self):
        ran = []
        with mock.patch.object(permissions, "_helper", return_value="/x/Assistant"), \
                mock.patch.object(permissions, "_launchctl", side_effect=lambda *w: ran.append(w) or True), \
                mock.patch.object(subprocess, "Popen", side_effect=AssertionError):
            with permissions.Trying(permissions.KEY, "f13") as t:
                got = plistlib.loads((permissions.FOLDER / "start.plist").read_bytes())
                self.assertEqual(t.now(), {"state": "starting"})
            self.assertFalse(permissions.ASK.exists())
        self.assertEqual(got["ProgramArguments"], ["/x/Assistant"])        # so what macOS asks is asked in its name
        self.assertNotIn("KeepAlive", got)
        self.assertNotIn(got["Label"], [config.label(k) for k in program.AGENT_KINDS])
        self.assertEqual([w[0] for w in ran], ["bootout", "bootstrap", "bootout"])

    def trying(self):
        t = permissions.Trying(permissions.KEY, "f13")
        with mock.patch.object(t, "_start"):
            t.__enter__()
        self.addCleanup(t.close)
        return t

    def test_how_far_it_is_and_when_its_gone(self):
        t = self.trying()

        def say(state, pid=None, **more):
            json_state.write(permissions.SAID, {"id": t.id, "pid": pid or os.getpid(), "state": state, **more})
        say("asking", mic="yes", keys="no")
        self.assertEqual(t.now()["state"], "asking")
        self.assertTrue(permissions.asked_macos)                           # whichever try it's allowed in after that
        say("ready")
        self.assertEqual(t.now()["state"], "ready")
        say("ready", pid=2 ** 22 + 7)                                      # a number no program has
        self.assertEqual(t.now()["state"], "starting")                     # it ended, and macOS may bring it back
        t._began -= permissions.START_S + 1
        self.assertEqual(t.now()["state"], "trouble")
        say("heard", pid=2 ** 22 + 7, words="hello")
        self.assertEqual(t.now()["words"], "hello")                        # said before it ended
        json_state.write(permissions.SAID, {"id": "f" * 16, "pid": os.getpid(), "state": "heard", "words": "somebody else's"})
        self.assertNotIn("words", t.now())
        with mock.patch.object(t, "_child", mock.Mock(terminate=lambda: say("heard", words="said late"))):
            t.close()
        self.assertFalse(permissions.ASK.exists() or permissions.SAID.exists())      # nothing that was heard is left

    def test_nothing_heard_is_written_once_nobody_wants_it(self):
        ask = self.ask()
        permissions.ASK.unlink()
        with mock.patch.object(permissions.os, "_exit", side_effect=SystemExit) as ended, self.assertRaises(SystemExit):
            permissions._say(ask, "heard", words="hello")
        ended.assert_called_once()
        self.assertFalse(permissions.SAID.exists())

    def test_it_ends_with_whatever_started_it(self):
        self.doCleanups()
        ask, ended = self.ask(), threading.Event()
        parents = iter([10, 10, 1])

        def end(code):
            ended.set()
            raise SystemExit
        with mock.patch.object(permissions.os, "getppid", lambda: next(parents, 1)), mock.patch.object(permissions.os, "_exit", end), \
                mock.patch.object(permissions.time, "sleep"):
            permissions._until_nobody_wants_it(ask)
            self.assertTrue(ended.wait(5))

    def test_the_name_is_that_of_whats_really_started(self):
        with mock.patch.object(permissions, "_helper", return_value=""), mock.patch.dict(os.environ, {"TERM_PROGRAM": "iTerm.app"}):
            self.assertEqual(permissions.who(), "iTerm")                   # an orb that's damaged isn't what macOS asks about

    def test_an_open_microphone_leaves_the_sample_alone(self):
        self.assertFalse(permissions.not_for_the_assistant())
        permissions.playing()
        self.assertTrue(permissions.not_for_the_assistant())
        self.assertFalse(permissions.testing())
        old = time.time() - 5
        os.utime(permissions.PLAYING, (old, old))
        self.assertFalse(permissions.not_for_the_assistant())
        gates = []
        listening = program.Listening.__new__(program.Listening)
        listening.stopped, listening.line = threading.Event(), mock.Mock()
        listening.line.mouth.speaking = False

        def once(gate, abort):
            gates.append(gate())
            permissions.playing()
            gates.append(gate())
            listening.stopped.set()
        listening.open_mic(mock.Mock(listen_once=once))
        self.assertEqual(gates, [False, True])

    def test_it_waits_for_macos_then_listens_in_a_new_program(self):
        ask = self.ask()
        looks = [{"mic": "not asked", "keys": "no"}, {"mic": "yes", "keys": "no"}, {"mic": "yes", "keys": "yes"}]
        said, still = [], iter([True, True, False])
        from assistant import ptt
        with mock.patch.object(permissions, "_look_afresh", side_effect=looks), mock.patch.object(permissions.time, "sleep"), \
                mock.patch.object(permissions, "_microphone_asked_for", return_value=contextlib.nullcontext()) as mic, \
                mock.patch.object(ptt, "ask_macos") as keys, mock.patch.object(permissions, "_still", lambda _: next(still)), \
                mock.patch.object(permissions, "_say", side_effect=lambda a, state, **more: said.append((state, more))), \
                mock.patch.object(subprocess, "run") as ran:
            self.assertEqual(permissions.serve(), permissions.NOT_THE_PROGRAM)
        self.assertEqual(said[:3], [("starting", {}), ("asking", looks[0]), ("asking", looks[1])])
        self.assertEqual(said[-1][0], "trouble")                           # the new program said nothing before it ended
        mic.assert_called_once()
        keys.assert_called_once()
        self.assertEqual(ran.call_args.args[0][-1], "hear")
        self.assertEqual(ask["want"], permissions.KEY)

    def test_what_it_hears(self):
        from assistant import ears, ptt
        said = []
        held = iter([True, False])
        key = mock.Mock(is_held=lambda: next(held))

        def record(is_held):
            while is_held():
                pass
            return "what's for dinner"
        for want in (permissions.KEY, permissions.WORDS):
            self.ask(want)
            said.clear()
            with mock.patch.object(ears, "warm"), mock.patch.object(ears, "record_held", record), \
                    mock.patch.object(ears, "Ears", return_value=mock.Mock(listen_once=lambda timeout_s: "Lewis")), \
                    mock.patch.object(ptt, "PTTListener", return_value=key) as listener, \
                    mock.patch.object(permissions, "_say", side_effect=lambda a, state, **more: said.append((state, more))):
                self.assertEqual(permissions.hear(), 0)
            if want == permissions.KEY:
                listener.assert_called_once_with("f13")
                self.assertEqual([s for s, _ in said], ["starting", "ready", "held", "working", "heard"])
            else:
                self.assertEqual(said[-1], ("heard", {"words": "Lewis"}))
        self.ask()
        with mock.patch.object(ears, "warm", side_effect=OSError("no")), \
                mock.patch.object(permissions, "_say", side_effect=lambda a, state, **more: said.append((state, more))):
            self.assertEqual(permissions.hear(), 1)
        self.assertEqual(said[-1][0], "trouble")


class ThisMac(Flow):
    def test_a_mac_that_stays_awake_is_asked_only_about_home_assistant(self):
        self.through("this Mac", "yes")
        self.assertEqual(setup.progress()["answers"]["has"], {"laptop": False, "home assistant": True})
        self.assertEqual(self.session("this Mac").question.keep, "yes")

    def test_a_laptop_and_one_that_sleeps(self):
        what_they_have.mac.side_effect = [what_they_have.Mac(True, False, 8), what_they_have.Mac(True, True, 8)]
        s = self.session("this Mac")
        self.assertIn("8 GB", self.said[0])
        s.answer("yes")
        self.assertIn("The other one is the better home", s.question.about[0])
        s.answer("go on here")
        self.assertIn("Prevent automatic sleeping", " ".join(s.question.about))
        s.answer("check again")
        self.assertEqual(s.question.key, "this Mac.home assistant")
        s.answer("")
        self.assertIs(setup.progress()["answers"]["has"]["laptop"], True)

    def test_looking_happens_only_on_a_yes(self):
        for found, there in (("Home", True), ("", False)):
            with mock.patch.object(what_they_have, "home_assistant", return_value=found) as look:
                s = self.session("this Mac")
                look.assert_not_called()
                s.answer("look")
                look.assert_called_once()
                if not found:                                              # it may have been waiting for macOS's own question
                    self.assertIn("look once more", s.question.about[0])
                    s.answer("no")
            self.assertIs(setup.progress()["answers"]["has"]["home assistant"], there)

    def test_what_macos_says(self):
        custom = "Battery Power:\n sleep                1\nAC Power:\n displaysleep         10\n sleep                {}\n"
        for batt, sleep, memory, want in (("-InternalBattery-0 87%", 0, str(16 << 30), (True, True, 16)),
                                          ("Now drawing from 'AC Power'", 10, str(8 << 30), (False, False, 8)),
                                          ("", None, "", (False, None, 0))):
            said = {"batt": batt, "custom": custom.format(sleep) if sleep is not None else "", "hw.memsize": memory}
            with mock.patch.object(what_they_have, "_said", lambda args: said[args[-1]]):
                got = REAL["mac"]()
            self.assertEqual((got.laptop, got.stays_awake, got.memory_gb), want)

    def test_hearing_a_home_assistant(self):
        line = "Browsing for _home-assistant._tcp.local.\n 8:01:02.1  Add  3  14 local.  _home-assistant._tcp.  My \x1b[1mHome\n"
        for out, name in ((line, "My [1mHome"), ("Browsing\n", ""), (None, "")):
            stopped = subprocess.TimeoutExpired("x", 1, output=out.encode() if out else None)
            with mock.patch.object(subprocess, "run", side_effect=stopped):
                self.assertEqual(REAL["ha"](), name)
        with mock.patch.object(subprocess, "run", side_effect=OSError):
            self.assertEqual(REAL["ha"](), "")


class HowItTalks(Flow):
    def test_every_style_has_an_example_to_hear(self):
        self.assertEqual(set(boot_file.EXAMPLES), set(boot_file.STYLES))
        config.apply(voice="af_heart")
        q = self.session("personality").question
        for p in q.picks:
            self.assertEqual(p.plays, p.value in boot_file.STYLES)
            if p.plays:
                self.assertIn(boot_file.EXAMPLES[p.value], p.says)
        with mock.patch.object(voice_samples, "play") as play:
            q.play("butler", lambda: False)
        self.assertEqual(play.call_args.args[:2], ("af_heart", boot_file.EXAMPLES["butler"]))

    def test_the_voices_are_the_ones_the_install_brings(self):
        self.assertEqual(tuple(v.id for v in voice_samples.VOICES), models.SAMPLES)
        self.assertIn(config.DEFAULTS["voice"], models.SAMPLES)
        s = self.session("voice", name="Juniper")
        with mock.patch.object(voice_samples, "play") as play:
            s.question.play("am_michael", lambda: False)
        self.assertEqual(play.call_args.args[0], "am_michael")
        self.assertIn("I'm Juniper", play.call_args.args[1])
        s.answer("michael")
        self.assertEqual(config.load()["voice"], "am_michael")

    def test_a_voice_of_their_own_is_kept_on_return(self):
        config.apply(voice="bf_emma", elevenlabs={**config.load()["elevenlabs"], "enabled": True})
        s = self.session("voice")
        self.assertEqual(s.question.shown()["keep"], "yours")
        s.answer("")
        self.assertEqual(config.load()["voice"], "bf_emma")
        self.assertIn("ElevenLabs voice is on", self.said[-1])

    def test_said_out_loud(self):
        name = self.session("name").question
        for said, got in (("Call it Juniper.", "Juniper"), ("Juniper", "Juniper"), ("Its name is Juniper!", "Juniper")):
            self.assertEqual(name.heard(said), got)
        with self.assertRaises(engine.DoesntFit):
            name.heard("x" * 40)
        styles = self.session("personality").question
        self.assertEqual(styles.heard("I'd like the butler one, please"), "butler")
        for vague in ("something nice", "warm or calm"):
            with self.assertRaises(engine.DoesntFit) as no:
                styles.heard(vague)
            self.assertIn(vague, str(no.exception))

    def test_only_these_can_be_said(self):
        """What opens anything of the owner's is clicked or typed, never said by whoever is in the room."""
        seen = {}
        with engine.Session(setup_steps.STEPS, lambda _: None) as s:
            s.start()
            answers = iter(["I understand", *self.HOUSEHOLD])
            while s.question:
                q = s.question
                seen.setdefault(s.step.name, set()).add(q.say_it)
                s.answer("" if q.kind == engine.HIDDEN else next(answers))
        self.assertEqual({step for step, said in seen.items() if True in said}, {"name", "personality", "voice", "looks"})


class ASample(unittest.TestCase):
    def test_nothing_plays_while_its_muted(self):
        with mock.patch.object(orb_controls, "was_muted", return_value=True), \
                mock.patch.object(mouth, "stream_kokoro", side_effect=AssertionError):
            with self.assertRaises(engine.Problem):
                voice_samples.play("bm_lewis", "Hello.")

    def test_it_plays_that_voice_until_its_stopped(self):
        import numpy as np
        wrote = []
        with mock.patch.object(orb_controls, "was_muted", return_value=False), \
                mock.patch.object(mouth, "stream_kokoro", return_value=[np.ones(mouth.KOKORO_RATE // 10 * 5, np.int16)]) as made, \
                mock.patch.object(voice_samples.sd, "OutputStream"), mock.patch.object(voice_samples.audio_guard, "restart"), \
                mock.patch.object(voice_samples.audio_guard, "write", side_effect=lambda out, pcm, start: wrote.append(len(pcm))):
            voice_samples.play("af_heart", "Hello.")
            self.assertEqual(made.call_args.args, ("Hello.", "af_heart"))
            self.assertEqual(len(wrote), 6)
            wrote.clear()
            voice_samples.play("af_heart", "Hello.", lambda: len(wrote) == 2)
            self.assertEqual(len(wrote), 2)

    def test_what_went_wrong_is_in_words(self):
        def cant(which, stopped):
            raise engine.Problem(f"{which}: no speaker")
        p = voice_samples.Playing(cant, "one")
        p.stop()
        self.assertEqual((p.over, p.trouble), (True, "one: no speaker"))
        p = voice_samples.Playing(lambda which, stopped: 1 / 0, "one")
        p.stop()
        self.assertIn("couldn't be played", p.trouble)
        with mock.patch.object(orb_controls, "was_muted", return_value=False), \
                mock.patch.object(mouth, "stream_kokoro", side_effect=downloads.Failed("couldn't be downloaded")):
            with self.assertRaises(engine.Problem):
                voice_samples.play("af_heart", "Hello.")


class QuietHours(Flow):
    def setUp(self):
        super().setUp()
        self.run_it(self.up_to("quiet hours")[0])

    def test_the_times_people_type(self):
        for typed, got in (("9:30 pm", "21:30"), ("9PM", "21:00"), ("21:30", "21:30"), ("12 am", "00:00"), ("12:05 p.m.", "12:05"),
                           ("7", None), ("9:30", None), ("12:30", None), ("07:00", "07:00"), ("0:30", "00:30"), ("13 pm", None), ("24:00", None), ("9:75 pm", None), ("late", None)):
            self.assertEqual(setup_steps._a_time(typed), got, typed)
        for at in ("00:00", "07:00", "12:30", "21:30"):
            self.assertEqual(setup_steps._a_time(setup_steps._clock_words(at)), at)

    def test_the_usual_their_own_and_none(self):
        was = hh.raw()
        self.through("quiet hours", "")
        self.assertEqual(hh.raw(), {**was, "quiet": {"from": "21:30", "to": "07:00"}})
        s = self.session("quiet hours")
        for a in ("other", "10 pm", "10 pm"):
            s.answer(a)
        self.assertIn("the same time", s.question.about[0])
        s.answer("10 pm")
        s.answer("6 am")
        self.assertEqual(hh.raw()["quiet"], {"from": "22:00", "to": "06:00"})
        s = self.session("quiet hours")
        self.assertEqual(s.question.keep, "yours")
        s.answer("none")
        self.assertEqual(hh.raw(), was)
        self.assertEqual(self.session("quiet hours").question.keep, "none")

    def test_it_waits_for_the_household(self):
        hh.path().unlink()
        s = self.session("quiet hours")
        self.assertIsNone(s.question)
        self.assertEqual(s.left, ["quiet hours"])


class TheNotesFolder(Flow):
    def test_folders_it_cant_be(self):
        home, repo = self.notes.parent, self.notes.parent / "assistant"
        (repo / "sub").mkdir(parents=True)
        (home / "a file").write_text("x")
        with mock.patch.object(config, "REPO", repo), mock.patch.object(private_logs, "HOME", home / ".assistant"):
            for bad in ("Assistant", "ASSISTANT/notes", "", ".assistant", ".assistant/x", ".hidden", "Documents/x", "desktop", "Library/x",
                        "a file", "a:b", "x.app/y", "../elsewhere"):
                self.assertTrue(obsidian.why_not(Path(os.path.abspath(home / bad))), bad)
            for fine in ("Assistant Notes", "Notes/Mine", "Assistant2"):
                self.assertEqual(obsidian.why_not(home / fine), "", fine)
            self.assertEqual(obsidian.pick_one(), "~/Assistant Notes")     # the usual one is the program's own
            config.apply(agent_dir="~/Assistant")
            self.assertEqual(self.session("memory").question.keep, "~/Assistant Notes")
        self.assertEqual(obsidian.why_not(home / "Assistant"), "")
        (home / "Linked").symlink_to(repo)
        with mock.patch.object(config, "REPO", repo):
            self.assertTrue(obsidian.why_not(home / "Linked"))

    def test_just_a_name_is_a_folder_in_their_home(self):
        for typed in ("Notes", "~/Notes", str(Path.home() / "Notes")):
            self.assertEqual(setup_steps._folder(typed), Path.home() / "Notes")

    def test_a_bad_one_says_why_and_moves_nothing(self):
        s = self.session("memory")
        with self.assertRaises(engine.DoesntFit) as no:
            s.answer("~/Documents/Notes")
        self.assertIn("macOS keeps programs out", str(no.exception))
        self.assertEqual(config.load()["agent_dir"], str(self.notes))

    def test_one_thats_in_use_may_stay(self):
        old = self.notes.parent / "Documents" / "Notes"
        old.mkdir(parents=True)
        (old / "CLAUDE.md").write_text("Theirs.")
        config.apply(agent_dir=str(old))
        self.through("memory", "", "no")
        self.assertEqual(config.load()["agent_dir"], str(old))


class Obsidian(Flow):
    def setUp(self):
        super().setUp()
        self.here = self.notes.parent / "Applications" / "Obsidian.app"
        self.list = self.notes.parent / "Library" / "obsidian.json"
        for p in (mock.patch.multiple(obsidian, APPS=(self.here,), LIST=self.list, app=REAL["app"], is_open=REAL["is_open"],
                                      install=REAL["install"], open_notes=REAL["open_notes"], running=lambda: False),
                  mock.patch.object(obsidian, "_run", side_effect=self._run)):
            p.start()
            self.addCleanup(p.stop)
        self.here.parent.mkdir()
        self.ran, self.refuses, self.opens = [], (), True
        self.fetched = mock.patch.object(downloads, "fetch", side_effect=lambda url, checksum, to, most: to.write_text("disk")).start()
        self.addCleanup(mock.patch.stopall)

    def _run(self, args, wait_s=0):
        """macOS's own tools, made up."""
        tool = Path(args[0]).name
        self.ran.append([str(a) for a in args])
        if tool in self.refuses:
            return mock.Mock(returncode=1)
        if tool == "ditto":
            Path(args[2]).mkdir()
        if tool == "open" and str(args[-1]).startswith("obsidian:") and self.opens:
            (self.notes / ".obsidian").mkdir(exist_ok=True)
        return mock.Mock(returncode=0, stdout="")

    def test_brought_checked_and_opened_on_a_yes(self):
        s = self.session("memory")
        s.answer("")
        self.assertIn("obsidian.md/terms", " ".join(s.question.about))
        self.fetched.assert_not_called()
        self.assertFalse(self.notes.exists())                              # it's all asked before any of it is done
        s.answer("yes")
        self.assertIsNone(s.question)
        self.assertEqual(self.fetched.call_args.args[:2], (obsidian.URL, obsidian.SHA256))
        self.assertTrue(self.here.is_dir())
        self.assertEqual([p.name for p in self.here.parent.iterdir()], ["Obsidian.app"])
        self.assertFalse((private_logs.HOME / "obsidian").exists())
        checked = " ".join(next(a for a in self.ran if a[0] == obsidian.CODESIGN))
        self.assertIn(obsidian.MAKERS, checked)
        self.assertIn("and notarized", checked)
        self.assertIn("detach", [a[1] for a in self.ran if a[0] == obsidian.HDIUTIL])
        self.assertEqual([v["path"] for v in json.loads(self.list.read_text())["vaults"].values()], [str(self.notes)])
        self.assertIn("Obsidian", [e["name"] for e in setup_record.added()])
        self.assertIn("memory", setup.progress()["done"])

    def test_one_that_isnt_theirs_is_never_used(self):
        for refuses in (("codesign",), ("ditto",), ("hdiutil",)):
            self.refuses = refuses
            with self.assertRaises(obsidian.NotInstalled) as no:
                obsidian.install(self.said.append)
            self.assertIn("obsidian.md", str(no.exception))
            self.assertEqual(list(self.here.parent.iterdir()), [], refuses)
            self.assertFalse((private_logs.HOME / "obsidian").exists())    # nor the 230 MB it came in
        self.fetched.side_effect = downloads.Failed("couldn't be downloaded")
        self.refuses = ()
        with self.assertRaises(obsidian.NotInstalled):
            obsidian.install(self.said.append)

    def test_a_no_keeps_the_notes_and_leaves_the_step_open(self):
        s = self.through("memory", "", "no")
        self.assertTrue((self.notes / "CLAUDE.md").exists())
        self.assertEqual(s.left, ["memory"])
        self.assertIn("until Obsidian is here", self.said[-1])
        self.fetched.assert_not_called()
        self.run_it(self.up_to("quiet hours")[0])
        self.through("name", "Rowan", "yes")                               # and the notes still hear of a new name
        self.assertIn("You're Rowan", (self.notes / "CLAUDE.md").read_text())

    def test_couldnt_be_brought_leaves_it_open_too(self):
        self.fetched.side_effect = downloads.Failed("couldn't be downloaded")
        s = self.through("memory", "", "yes")
        self.assertEqual(s.left, ["memory"])
        self.assertIn("couldn't be downloaded", " ".join(self.said))

    def test_a_list_of_theirs_is_never_touched(self):
        self.here.mkdir()
        self.list.parent.mkdir()
        theirs = json.dumps({"vaults": {"a1": {"path": "/somewhere/else", "ts": 1}}, "other": True})
        self.list.write_text(theirs)
        s = self.session("memory")
        s.answer("")
        self.assertEqual(s.question.kind, engine.WATCH)
        self.assertFalse(s.question.look()[1])
        self.assertNotIn(str(self.notes), " ".join(s.question.about))      # the assistant isn't told where
        s.answer("open")
        self.assertEqual(self.list.read_text(), theirs)
        self.list.write_text(json.dumps({"vaults": {"a1": {"path": str(self.notes)}}}))      # they opened it by hand
        (self.notes / ".obsidian").mkdir()
        self.assertTrue(s.question.look()[1])
        s.watched()
        self.assertIsNone(s.question)
        self.assertIn("open in Obsidian", self.said[-1])

    def test_notes_inside_a_folder_of_theirs_count_as_open(self):
        self.here.mkdir()
        self.list.parent.mkdir()
        (self.notes.parent / ".obsidian").mkdir()
        self.list.write_text(json.dumps({"vaults": {"a1": {"path": str(self.notes.parent)}, "odd": 7, "b": {"path": None}}}))
        self.through("memory", "")
        self.assertFalse(any(a[0] == obsidian.OPEN for a in self.ran))

    def test_doing_that_later_finishes_the_step(self):
        self.here.mkdir()
        self.opens = False
        with mock.patch.object(obsidian.time, "monotonic", side_effect=iter(range(0, 10 ** 6, 20)).__next__):
            s = self.through("memory", "", "later")
        self.assertEqual(s.finished, ["memory"])
        self.assertIn("Open folder as vault", self.said[-1])

    def test_kept_somewhere_else_its_still_found(self):
        other = self.notes.parent / "Apps" / "Obsidian.app"
        other.mkdir(parents=True)
        out = f"/Volumes/Obsidian/Obsidian.app\n{self.notes.parent}/.Trash/Obsidian.app\n{other}\n"
        with mock.patch.object(obsidian, "_run", return_value=mock.Mock(stdout=out, returncode=0)):
            self.assertEqual(obsidian.app(), other)


class InTheWindow(InIt):
    """The things that are live there: what's watched, a sample playing, and an answer said out loud."""

    def test_the_key_being_tried_is_drawn_as_it_goes(self):
        self.all_set()
        states = ({"state": "starting"}, {"state": "ready"}, {"state": "held"}, {"state": "heard", "words": "hi there"})

        def drawn():
            return [" ".join(s["lines"]) for s in list(self.shown) if s["view"] == "asking" and s["question"]["kind"] == "watch"]

        class One(Heard):                     # each stays until it has been drawn
            def now(self):
                return states[min(len(drawn()), len(states) - 1)]
        do = iter([{"do": "open", "words": "talk key"}, {"do": "answer", "words": "f13"}, {"do": "answer", "words": "yes"}])
        waiting = threading.Event()

        def clicks(now):
            got = next(do, None)
            if got:
                return got
            last = self.shown[-1]
            while self.shown[-1] is last and last["question"] and last["question"]["key"] != "talk key.heard":
                time.sleep(0.01)              # nobody clicks: it goes on by itself
            waiting.set()
            return {"do": "answer", "words": "yes"} if self.shown[-1]["question"] else ""
        with mock.patch.object(permissions, "Trying", One), mock.patch("assistant.setup_window.LOOK_S", 0.01):
            self.run_it(clicks, want="list")
        seen = drawn()
        self.assertGreaterEqual(len(seen), 3)
        self.assertIn("Hold down f13", " ".join(seen))
        self.assertTrue(waiting.is_set())
        self.assertIn("hi there", json.dumps(self.shown))
        self.assertNotIn("hi there", json.dumps(self.records))             # the assistant is never told what was said

    def test_an_older_orb_shows_them_where_it_can(self):
        shown = []
        window = sw.Window(lambda: "", lambda line: shown.append(json.loads(line)), page=1)
        window.show("asking", q=engine.Question("k", "Hold it.", engine.WATCH, about=("Read this.",)), lines=["Click Allow."])
        self.assertEqual(shown[0]["question"]["about"], ["Read this.", "Click Allow."])
        signals.set_setup(None)

    def saying(self, *states):
        """The name, said out loud; then what was shown."""
        self.all_set()
        do = iter([{"do": "open", "words": "name"}, {"do": "say"}, {"do": "later"}, ""])

        def clicks(now):
            if now["view"] == "listening":
                time.sleep(0.3)
                return json.dumps({"n": 0}) + "\n"
            return next(do)
        with mock.patch.object(permissions, "Trying", trying(*states)), mock.patch.object(permissions, "who", return_value="Juniper"), \
                mock.patch("assistant.setup_window.LOOK_S", 0.01):
            self.run_it(clicks, want="list")
        self.assertEqual(hh.assistant_name(), "Juniper")                   # whatever was said, nothing is answered
        return [s for s in self.shown if s["view"] == "asking"][-1]

    def test_said_out_loud_it_only_fills_in(self):
        got = self.saying({"state": "starting"}, {"state": "ready"}, {"state": "heard", "words": "Call it Rowan."})
        self.assertEqual((got["heard"], got["again"], got["wrong"]), ("Rowan", True, ""))
        self.assertIn("listening", [s["view"] for s in self.shown])
        self.assertNotIn("Rowan", json.dumps(self.records))

    def test_what_couldnt_be_heard_says_so(self):
        for state, words in (({"state": "heard", "words": ""}, "Nothing was heard"),
                             ({"state": "asking", "mic": "no", "keys": "no"}, "microphone is off for Juniper"),
                             ({"state": "trouble", "why": "No microphone could be opened."}, "No microphone could be opened.")):
            self.shown.clear()
            got = self.saying(state)
            self.assertIn(words, got["wrong"])
            self.assertEqual(got["heard"], "")
            self.doCleanups()
            self.setUp()

    def test_a_sample_plays_until_its_stopped_or_answered(self):
        self.all_set()
        played = []

        def play(voice, text, stopped):
            played.append([voice, "playing"])
            while not stopped():
                time.sleep(0.01)
            played[-1][1] = "stopped"
        do = iter([{"do": "open", "words": "voice"}, {"do": "play", "words": "Heart"}, {"do": "play", "words": "Michael"},
                   {"do": "stop"}, {"do": "play", "words": "nobody"}, {"do": "play", "words": "Lewis"},
                   {"do": "answer", "words": "Heart"}, ""])
        with mock.patch.object(voice_samples, "play", side_effect=play):
            self.run_it(lambda now: next(do), want="list")
        self.assertEqual(played, [["af_heart", "stopped"], ["am_michael", "stopped"], ["bm_lewis", "stopped"]])
        self.assertEqual([s["playing"] for s in self.shown if s["view"] == "asking"], ["", "Heart", "Michael", "", "", "Lewis"])
        self.assertEqual(config.load()["voice"], "af_heart")

    def test_a_sample_that_ends_or_cant_play_draws_it_again(self):
        self.all_set()
        do = iter([{"do": "open", "words": "voice"}, {"do": "play", "words": "Heart"}])

        def clicks(now):
            got = next(do, None)
            if got is None:
                time.sleep(0.4)
            return got or ""
        with mock.patch.object(voice_samples, "play", side_effect=engine.Problem(voice_samples.MUTED)), \
                mock.patch("assistant.setup_window.LOOK_S", 0.01):
            self.run_it(clicks, want="list")
        last = self.shown[-1]
        self.assertEqual((last["playing"], last["wrong"]), ("", voice_samples.MUTED))

    def test_the_assistant_knows_its_listening(self):
        signals.set_setup({"view": "listening", "step": "name", "drawn": True})
        self.addCleanup(signals.set_setup, None)
        self.assertIn("listening for an answer", screen_text.setup(hh.MAC))
