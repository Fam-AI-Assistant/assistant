# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Hearing and speaking, with made-up sound: no microphone, no speaker."""
import contextlib
import http.client
import io
import json
import re
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)

import numpy as np
import sounddevice as sd

from assistant import (audio_guard, click_talk, config, credentials, ducking, ears, json_state, mouth, private_logs,
                       ptt, signals, spoken_text, text_chat)


def setUpModule():
    quiet = contextlib.redirect_stdout(io.StringIO())
    quiet.__enter__()
    unittest.addModuleCleanup(quiet.__exit__, None, None, None)


def until(true, seconds=3):
    end = time.monotonic() + seconds
    while not true():
        if time.monotonic() > end:
            raise AssertionError("it never happened")
        time.sleep(0.005)


class Stream:
    """A sound stream. `frames` is what a microphone hears, then silence."""

    def __init__(self, frames=(), fails=False, **opts):
        self.frames, self.opts, self.fails = list(frames), opts, fails
        self.active, self.closed, self.stuck, self.written = False, False, False, []

    def start(self):
        if self.fails:
            raise sd.PortAudioError("made up")
        self.active = True

    def abort(self, ignore_errors=False):
        self.active = False

    @property
    def read_available(self):
        return 0 if self.stuck else ears.FRAME_LEN

    @property
    def write_available(self):
        return 0 if self.stuck else 5000

    def close(self, ignore_errors=False):
        self.closed, self.active = True, False

    def read(self, n):
        assert self.active and not self.closed
        return (self.frames.pop(0) if self.frames else np.zeros((n, 1), np.int16)), False

    def write(self, pcm):
        assert self.active and not self.closed
        self.written.append(pcm.copy())
        time.sleep(0.001)


def frames(n, level=3000):
    return [np.full((ears.FRAME_LEN, 1), level, np.int16) for _ in range(n)]


class SoundSystem(unittest.TestCase):
    def test_no_restart_while_a_microphone_is_open(self):
        with mock.patch.object(sd, "_terminate") as off, mock.patch.object(sd, "_initialize") as on:
            with audio_guard.microphone(Stream) as s:
                with audio_guard.microphone(Stream):
                    self.assertFalse(audio_guard.restart())
                self.assertFalse(audio_guard.restart())
                off.assert_not_called()
            self.assertTrue(s.closed)
            self.assertTrue(audio_guard.restart())
            with self.assertRaises(sd.PortAudioError), audio_guard.microphone(lambda: Stream(fails=True)):
                pass
            with self.assertRaises(KeyError), audio_guard.microphone(Stream):
                raise KeyError
            self.assertTrue(audio_guard.restart())
            self.assertEqual((off.call_count, on.call_count), (2, 2))

    def test_never_in_the_middle_of_a_write(self):
        s, order = Stream(), []
        s.start()

        def slow(pcm):
            order.append("writing")
            time.sleep(0.05)
            order.append("written")
        s.write = slow
        with mock.patch.object(sd, "_terminate", side_effect=lambda: order.append("restart")), \
                mock.patch.object(sd, "_initialize"):
            t = threading.Thread(target=audio_guard.write, args=(s, np.zeros(10), audio_guard.starts))
            t.start()
            until(lambda: order)
            self.assertTrue(audio_guard.restart())
            t.join()
            self.assertEqual(order, ["writing", "written", "restart"])
            with self.assertRaises(audio_guard.Gone):         # that stream is from before
                audio_guard.write(s, np.zeros(10), audio_guard.starts - 1)
        self.assertEqual(len(order), 3)

    def test_a_listening_microphone_makes_way(self):
        def listen():
            with audio_guard.microphone(Stream):
                until(audio_guard.wanted)
        with mock.patch.object(sd, "_terminate"), mock.patch.object(sd, "_initialize"):
            t = threading.Thread(target=listen)
            t.start()
            until(lambda: audio_guard._mics)
            self.assertTrue(audio_guard.restart(wait_s=3))
            t.join()
            self.assertFalse(audio_guard.wanted())
            with audio_guard.microphone(Stream):
                self.assertFalse(audio_guard.restart(wait_s=0.03))
            self.assertFalse(audio_guard.wanted())

    def test_a_device_that_stops_answering(self):
        s = Stream()
        s.start()
        s.stuck = True
        with mock.patch.object(audio_guard, "GIVE_UP_S", 0.03):
            with self.assertRaises(audio_guard.Gone):
                audio_guard.read(s, ears.FRAME_LEN)
            with self.assertRaises(audio_guard.Gone):
                audio_guard.write(s, np.zeros(10), audio_guard.starts)


class Microphone(unittest.TestCase):
    devices = [{"name": "Speakers", "max_input_channels": 0}, {"name": "Desk Mic Pro", "max_input_channels": 1},
               {"name": "Desk Mic", "max_input_channels": 1}]

    def pick(self, want):
        with mock.patch.object(sd, "query_devices", return_value=self.devices), \
                mock.patch.dict(config.CFG, mic_device=want):
            return ears._mic_index()

    def test_by_name(self):
        self.assertEqual([self.pick(w) for w in ("", " ", "Desk Mic", "pro", "Speakers", "Other")],
                         [None, None, 2, 1, None, None])

    def test_one_that_wont_open(self):
        tried = []

        def opens(device, **_):
            tried.append(device)
            if len(tried) < 3:
                raise sd.PortAudioError("made up")
            return "the third try"
        with mock.patch.object(sd, "InputStream", side_effect=lambda device=None, **kw: opens(device, **kw)), \
                mock.patch.object(ears, "_mic_index", return_value=2), \
                mock.patch.object(audio_guard, "restart", return_value=True) as restart:
            self.assertEqual(ears._new_mic_stream(), "the third try")
        self.assertEqual(tried, [2, None, None])
        restart.assert_called_once()

    def test_no_microphone_is_said_in_words(self):
        with mock.patch.object(ears, "_no_mic_said", False), mock.patch.object(ears, "log") as log, \
                mock.patch.object(sd, "check_input_settings", side_effect=sd.PortAudioError("made up")):
            self.assertFalse(ears.check_microphone())
            self.assertTrue(ears.explain_audio_failure(sd.PortAudioError("x")))
            self.assertFalse(ears.explain_audio_failure(KeyError("x")))
        self.assertIn("NO WORKING MICROPHONE", log.call_args_list[0][0][0])
        self.assertIn("still", log.call_args_list[1][0][0])


class Recording(unittest.TestCase):
    def setUp(self):
        self.heard = []
        for p in (mock.patch.object(ears, "transcribe", side_effect=lambda pcm: self.heard.append(pcm) or "words"),
                  mock.patch.object(ears, "_new_mic_stream", side_effect=lambda: self.stream)):
            p.start()
            self.addCleanup(p.stop)

    def held(self, n, **kw):
        self.stream = Stream(frames(n))
        left = iter([True] * n)
        return ears.record_held(lambda: next(left, False), **kw)

    def test_holding(self):
        self.assertEqual(self.held(20), "words")
        self.assertEqual(len(self.heard[0]), 26 * ears.FRAME_LEN)
        self.assertTrue(self.stream.closed)
        self.assertIsNone(self.held(5))       # a tap
        self.assertEqual(self.held(100, max_s=1.2), "words")
        self.assertEqual(len(self.heard[1]), 46 * ears.FRAME_LEN)

    def open_mic(self, *runs, **kw):
        """(frames, is it speech) runs; speech is whatever is loud."""
        self.stream = Stream([f for n, talk in runs for f in frames(n, 3000 if talk else 0)])
        e = ears.Ears()
        e.vad = types.SimpleNamespace(is_speech=lambda b, rate: np.frombuffer(b, np.int16).max() > 0)
        return e.listen_once(timeout_s=6, **kw)

    def test_one_thing_said(self):
        self.assertEqual(self.open_mic((10, False), (20, True), (40, False)), "words")
        self.assertEqual(int((self.heard[0] > 0).sum()), 20 * ears.FRAME_LEN)      # its first syllable too

    def test_a_quick_yes(self):
        self.assertEqual(self.open_mic((10, False), (9, True), (40, False)), "words")

    def test_it_makes_way_for_new_speakers(self):
        with mock.patch.object(audio_guard, "_wanted", True):
            self.assertIsNone(self.open_mic((30, False), (20, True), (40, False)))
        self.assertEqual(self.heard, [])

    def test_a_slow_microphone_doesnt_lose_a_short_press(self):
        real = Stream.start
        with mock.patch.object(Stream, "start", lambda s: (time.sleep(0.26), real(s))[1]):
            self.assertEqual(self.held(3), "words")

    def test_a_knock_isnt_speech(self):
        self.assertIsNone(self.open_mic((5, True), (200, False)))
        self.assertEqual(self.heard, [])

    def test_its_own_voice_is_ignored(self):
        self.assertIsNone(self.open_mic((300, True), gate=lambda: True))
        self.assertIsNone(self.open_mic((300, True), abort=lambda: True))
        loud = iter([False] * 12 + [True] * 5 + [False] * 1000)        # it starts talking part way through
        self.assertEqual(self.open_mic((12, True), (5, True), (20, True), (40, False), gate=lambda: next(loud)),
                         "words")
        self.assertEqual(int((self.heard[0] > 0).sum()), 20 * ears.FRAME_LEN)


class Words(unittest.TestCase):
    def transcribe(self, *pieces, pcm=None):
        whisper = types.SimpleNamespace(transcribe=mock.Mock(return_value={
            "segments": [{"text": t, "no_speech_prob": p} for t, p in pieces]}))
        with mock.patch.dict(sys.modules, mlx_whisper=whisper), mock.patch.object(ears, "_model", "a model"):
            said = ears.transcribe(np.full(16000, 3000, np.int16) if pcm is None else pcm)
        self.whisper = whisper.transcribe
        return said

    def test_silence(self):
        self.assertEqual(self.transcribe(("You", 0.0), pcm=np.full(16000, 60, np.int16)), "")
        self.whisper.assert_not_called()
        self.assertEqual(self.transcribe((" Thank you.", 0.7)), "")
        self.assertEqual(self.transcribe((" Thank you.", 0.5)), "Thank you.")
        self.assertEqual(self.transcribe((" Yes.", 0.7)), "Yes.")
        self.assertEqual(self.transcribe((" Turn it off.", 0.85)), "")
        self.assertEqual(self.transcribe((" [BLANK_AUDIO]", 0.1), (" .", 0.1)), "")
        self.assertEqual(self.transcribe((" Turn it off.", 0.1), (" (coughs)", 0.1), (" You", 0.9)), "Turn it off.")
        self.assertEqual(self.transcribe(), "")
        for t in (" Thank you." * 10, " Thank you. Thank you.", " [BLANK_AUDIO] Thank you.", " (sighs) You"):
            self.assertEqual(self.transcribe((t, 0.7)), "", t)
        self.assertEqual(self.transcribe((" Call (555) 014-2000.", 0.1)), "Call (555) 014-2000.")

    def test_the_loudest_there_is_isnt_silence(self):
        self.assertFalse(ears.is_flat(np.array([-32768], np.int16)))

    def test_repeats(self):
        for said, heard in (("all right. " * 29, "all right."), ("no " * 7, "no " * 7), ("go " * 9, "go"),
                            ("really good " * 3, "really good " * 3), ("turn it off. " + "Turn it off, " * 5, "Turn it off,"),
                            ("a b a b a b a b c", "a b c"), ("", ""), ("- " * 20, "- " * 20)):
            self.assertEqual(ears.collapse_repeats(said)[0], heard.strip(), said[:40])
        long = " ".join(str(n % 50) for n in range(5000))
        start = time.perf_counter()
        ears.collapse_repeats(long)
        self.assertLess(time.perf_counter() - start, 1)


class Aloud(unittest.TestCase):
    def test_what_is_said(self):
        for text, said in {
                "See https://example.com/a/b?c=1.": "See the link.", "The link: https://example.com/a": "The link",
                "Read [the recipe](https://example.com/pie) tonight": "Read the recipe tonight",
                "https://example.com/a, https://example.com/b and https://example.com/c": "the links",
                "open your https://example.com/x now": "open your link now", "It's on example.com": "It's on example.com",
                "It's at example.com/pie today": "It's at the link today",
                "I changed /Users/example/app/my_file.py for you": "I changed my file.py for you",
                "look in ~/notes/lists/": "look in lists", "in assistant/ears.py.": "in ears.py.",
                "job 8f3a9c1d2e4b is done": "job is done", "I got a8f3c91d2e4b back": "I got the code back",
                "it's 123e4567-e89b-42d3-a456-426614174000 now": "it's the code now",
                "annasmith1985@example.com": "annasmith1985@example.com", "my iPhone15ProMax": "my iPhone15ProMax",
                "follow-up-2026 and claude-opus-5-5": "follow-up-2026 and claude-opus-5-5",
                "1/2 cup, and/or 3/4": "1/2 cup, and/or 3/4", "Call 555-0142, code 482913, $1,299.50": None,
                "It's 9:30. Done!": None, "": None}.items():
            self.assertEqual(spoken_text.for_speech(text), text if said is None else said)
        self.assertEqual(spoken_text.for_speech(None), "")

    def test_long_text_is_quick(self):
        for t in ("a.b." * 5000, "a/" * 10_000, "https://" * 5000, "a1" * 20_000, "[" * 20_000, "\1" * 9, "x-1-" * 9000):
            start = time.perf_counter()
            spoken_text.for_speech(t)
            self.assertLess(time.perf_counter() - start, 1, t[:20])


class Speaking(unittest.TestCase):
    """A Mouth with a made-up voice and speaker."""

    def setUp(self):
        self.streams, self.events, self.hold = [], [], threading.Event()
        self.hold.set()

        def voice(text, stopped):
            if "broken" in text:
                raise RuntimeError("made up")
            yield 24000, np.full(24000, len(text), np.int16)
            self.hold.wait(5)
            yield 24000, np.full(12000, len(text), np.int16)

        def speaker(**opts):
            self.streams.append(Stream(**opts))
            return self.streams[-1]
        for p in (mock.patch.object(mouth, "synth_stream", voice), mock.patch.object(sd, "OutputStream", speaker),
                  mock.patch.object(audio_guard, "restart", side_effect=self.restart), mock.patch.object(ducking, "_osa"),
                  mock.patch.object(signals, "set_state", side_effect=self.events.append),
                  mock.patch.object(signals, "reply_done", side_effect=lambda: self.events.append("done")),
                  mock.patch.object(signals, "direction", side_effect=lambda d: d and self.events.append(d))):
            p.start()
            self.addCleanup(p.stop)
        self.m = mouth.Mouth()
        self.addCleanup(self.m.shut_up)

    def restart(self, wait_s=0.0):
        self.events.append("restart")
        audio_guard.starts += 1
        return True

    def heard(self):
        return [int(w[0]) for s in self.streams for w in s.written if w.any()]

    def test_a_reply(self):
        self.m.say("One. Three!")
        self.assertTrue(self.m.wait_done(5))
        self.assertEqual(list(dict.fromkeys(self.heard())), [4, 6])
        self.assertEqual(len(self.streams), 1)                # audio law #1
        until(lambda: self.events[-1] == "idle")
        self.assertEqual([e for e in self.events if e != "speaking"], ["restart", "done", "idle"])
        self.assertFalse(self.m.speaking)

    def test_a_gap_isnt_the_end(self):
        self.m.say_chunk("One.")
        self.assertTrue(self.m.wait_done(5))
        self.assertTrue(self.m.speaking)
        self.assertTrue(self.m.pause())
        self.m.say_chunk("Three!")
        time.sleep(0.05)
        self.assertNotIn(6, self.heard())
        self.m.resume()
        self.m.end_reply()
        self.assertTrue(self.m.wait_done(5))
        self.assertIn(6, self.heard())
        self.assertEqual(([e for e in self.events if e != "speaking"], len(self.streams)),
                         (["restart", "done", "idle"], 1))
        self.m.say_chunk("Cut in a gap.")
        self.assertTrue(self.m.wait_done(5))
        self.m.shut_up()
        until(lambda: not self.m.speaking)
        self.assertEqual(self.events.count("idle"), 1)        # whoever interrupted says what's next

    def test_it_cant_be_paused_once_its_cut(self):
        self.hold.clear()
        self.m.say("Hello there.")
        until(self.heard)
        self.m.shut_up()
        self.assertFalse(self.m.pause())
        self.m.say("Next!")
        self.hold.set()
        self.assertTrue(self.m.wait_done(5))
        self.assertIn(5, self.heard())

    def test_a_sentence_that_fails_doesnt_end_it(self):
        self.m.say("broken. Fine.")
        self.assertTrue(self.m.wait_done(5))
        self.assertEqual(set(self.heard()), {5})

    def test_interrupting(self):
        self.hold.clear()
        self.m.say("First one. Second one.")
        until(self.heard)
        self.m.shut_up()
        self.hold.set()
        self.assertTrue(self.m.wait_done(5))
        said = len(self.heard())
        self.assertNotIn(len("Second one."), self.heard())
        self.assertFalse(self.streams[0].written[-1].any())   # ends on silence, and stays open
        self.assertFalse(self.streams[0].closed)
        self.assertNotIn("idle", self.events)
        self.m.say("Next!")
        self.assertTrue(self.m.wait_done(5))
        self.assertEqual(set(self.heard()[said:]), {5})

    def test_interrupting_while_it_looks_for_speakers(self):
        def restart(wait_s):
            self.m.shut_up()
            return True
        with mock.patch.object(audio_guard, "restart", side_effect=restart):
            self.m.say("Never heard.")
            self.assertTrue(self.m.wait_done(5))
        self.assertEqual(self.heard(), [])

    def test_pausing(self):
        self.assertFalse(self.m.pause())
        self.hold.clear()
        self.m.say("Hello there.")
        until(self.heard)
        self.assertTrue(self.m.pause())
        self.hold.set()
        until(lambda: not self.streams[0].written[-1].any())
        before = len(self.heard())
        time.sleep(0.05)
        self.assertEqual(len(self.heard()), before)
        self.assertTrue(self.m.resume())
        self.assertTrue(self.m.wait_done(5))
        self.assertEqual(len(self.streams), 1)
        self.assertEqual(sum(len(w) for w in self.streams[0].written if w.any()), 36000)

    def test_paused_for_too_long(self):
        self.hold.clear()
        self.m.say("Hello there. More.")
        until(self.heard)
        with mock.patch.object(mouth, "PAUSE_MAX_S", 0.05):
            self.m.pause()
            self.hold.set()
            self.assertTrue(self.m.wait_done(5))
        self.assertNotIn(len("More."), self.heard())
        self.assertFalse(self.m.paused)

    def test_a_speaker_that_went_away(self):
        self.hold.clear()
        self.m.say("One. Two!! Three!")
        until(self.heard)
        self.streams[0].stuck = True          # unplugged in the middle of the first sentence
        with mock.patch.object(audio_guard, "GIVE_UP_S", 0.03):
            self.hold.set()
            self.assertTrue(self.m.wait_done(5))
        self.assertEqual((len(self.streams), self.events.count("restart")), (2, 2))
        self.assertEqual({int(w[0]) for w in self.streams[1].written if w.any()}, {5, 6})

    def test_a_restart_by_the_ears_in_the_middle(self):
        self.hold.clear()
        self.m.say("One. Two!!")
        until(self.heard)
        audio_guard.starts += 1
        self.streams[0].write = self.streams[0].close = mock.Mock(side_effect=AssertionError("touched a freed stream"))
        self.hold.set()
        self.assertTrue(self.m.wait_done(5))
        self.streams[0].close.assert_not_called()
        self.assertEqual({int(w[0]) for w in self.streams[1].written if w.any()}, {5})

    def test_the_log_never_quotes_the_reply(self):
        with mock.patch.object(mouth, "synth_stream", side_effect=RuntimeError("secret words")), \
                mock.patch.object(mouth, "log") as log:
            self.m.say("secret words")
            self.assertTrue(self.m.wait_done(5))
        self.assertNotIn("secret", str(log.call_args_list))

    def test_the_screen_hears_as_the_words_do(self):
        self.hold.clear()
        self.m.say_chunk("Look at this.", ["show the list"])
        until(lambda: ["show the list"] in self.events)
        self.hold.set()
        self.assertTrue(self.m.wait_done(5))


class SayingItAgain(Speaking):
    """Replay and mute, with the same made-up voice and speaker."""

    def finished(self):
        self.assertTrue(self.m.wait_done(5))
        until(lambda: not self.m.speaking)

    def test_the_last_thing_said_is_kept_and_only_that(self):
        self.assertFalse(self.m.can_replay)
        self.assertFalse(self.m.replay())
        self.m.say("One.")
        self.finished()
        self.m.say_chunk("Three!", {"mood": "x"})
        self.m.say_chunk("Fifth.")
        self.m.end_reply()
        self.finished()
        before = len(self.heard())
        self.assertTrue(self.m.replay())
        self.finished()
        self.assertEqual(list(dict.fromkeys(self.heard()[before:])), [6])
        self.assertNotIn(4, self.heard()[before:])
        self.assertEqual(self.events.count({"mood": "x"}), 1)     # the screen isn't asked twice
        self.assertTrue(self.m.replay())      # and again
        self.finished()

    def test_something_said_aside_is_heard_but_never_kept(self):
        self.m.say("One.")
        self.finished()
        self.m.say_aside("Three!")
        self.finished()
        self.assertEqual(self.heard()[-1], 6)
        before = len(self.heard())
        self.assertTrue(self.m.replay())
        self.finished()
        self.assertEqual(list(dict.fromkeys(self.heard()[before:])), [4])

    def test_one_that_was_stopped_can_be_heard_from_its_start(self):
        self.hold.clear()
        self.m.say_chunk("One.")
        self.m.say_chunk("Three!")
        until(self.heard)
        self.m.shut_up()
        self.hold.set()
        self.finished()
        before = len(self.heard())
        self.assertTrue(self.m.replay())
        self.finished()
        self.assertEqual(list(dict.fromkeys(self.heard()[before:])), [4, 6])

    def test_muted_makes_no_sound_and_asks_nobody_for_any(self):
        self.m.mute(True)
        asked = []
        with mock.patch.object(mouth, "synth_stream", side_effect=lambda *a: asked.append(a)):
            self.m.say_chunk("One.", {"mood": "x"})
            self.m.end_reply()
            self.finished()
        self.assertEqual((asked, self.streams, self.heard()), ([], [], []))
        self.assertIn({"mood": "x"}, self.events)                 # the screen still does its part
        self.assertNotIn("speaking", self.events)
        self.assertEqual(self.events[-1], "idle")
        self.assertFalse(self.m.can_replay)
        self.assertFalse(self.m.replay())
        self.m.mute(False)
        self.assertTrue(self.m.replay())      # it was kept, to be heard now
        self.finished()
        self.assertIn(4, self.heard())

    def test_muted_partway(self):
        self.hold.clear()
        self.m.say("One. Three!")
        until(self.heard)
        self.m.mute(True)
        self.hold.set()
        self.finished()
        self.assertNotIn(6, self.heard())
        self.assertEqual(self.events[-1], "idle")

    def test_nothing_that_was_said_is_logged(self):
        with mock.patch.object(mouth, "log") as log:
            self.m.say("One. broken")
            self.finished()
            self.m.replay()
            self.finished()
        self.assertNotIn("broken", str(log.call_args_list))


class Voices(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(mouth, "_el_resting_until", 0.0)
        p.start()
        self.addCleanup(p.stop)

    def elevenlabs(self, program, stopped=lambda: False, chunks=(b"abcd", b"efg")):
        """Their voice with a stand-in ffmpeg and nothing sent anywhere."""
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "ffmpeg").write_text("#!/bin/sh\n" + program)
            (Path(d) / "ffmpeg").chmod(0o755)
            reply = mock.MagicMock()
            reply.__enter__.return_value.iter_bytes.return_value = iter(chunks)
            with mock.patch("httpx.stream", return_value=reply) as sent, mock.patch.object(mouth, "EL_WAIT_S", 0.3), \
                    mock.patch.object(mouth.models, "ffmpeg", return_value=Path(d) / "ffmpeg"):
                try:
                    return b"".join(p.tobytes() for p in mouth.stream_elevenlabs("hi", "made-up", stopped, "another"))
                finally:
                    self.assertEqual(sent.call_args[1]["headers"], {"xi-api-key": "made-up"})
                    self.assertIn("/another/stream", sent.call_args[0][1])

    def test_their_sound_through_ffmpeg(self):
        self.assertEqual(self.elevenlabs("exec cat"), b"abcdef")       # whole samples only
        with self.assertRaises(RuntimeError):
            self.elevenlabs("exit 0")
        start = time.monotonic()
        with self.assertRaises(TimeoutError):
            self.elevenlabs("exec sleep 20")
        self.assertEqual(self.elevenlabs("printf abcd; exec sleep 20"), b"abcd")
        self.assertEqual(self.elevenlabs("exec sleep 20", stopped=lambda: True), b"")
        self.assertLess(time.monotonic() - start, 5)

    def test_a_failure_rests_it(self):
        credentials.put("elevenlabs", "made-up")
        self.addCleanup(credentials.forget, "elevenlabs")

        def bad(*_):
            raise RuntimeError
            yield
        self.assertEqual([self.say(theirs=bad)[1], self.say(theirs=bad)[1]], [1, 0])

    def say(self, text="Hello.", on=True, theirs=None, ffmpeg=True):
        el = {**config.DEFAULTS["elevenlabs"], "enabled": on, "voice_id": "abc"}
        with mock.patch.dict(config.CFG, elevenlabs=el), mock.patch.object(mouth, "stream_kokoro") as here, \
                mock.patch.object(mouth, "stream_elevenlabs", side_effect=theirs) as there, \
                mock.patch.object(mouth.models, "ffmpeg", return_value=Path("/usr/bin/true" if ffmpeg else "/none")):
            here.side_effect = lambda t, phone=False: iter([np.ones(1, np.int16)])
            return [r for r, _ in mouth.synth_stream(text)], there.call_count

    def test_which_one_speaks(self):
        def good(*_):
            yield np.ones(1, np.int16)

        def bad(*_):
            raise RuntimeError
            yield
        self.assertEqual(self.say(theirs=good), ([24000], 0))          # no key saved
        credentials.put("elevenlabs", "made-up")
        self.addCleanup(credentials.forget, "elevenlabs")
        self.assertEqual(self.say(theirs=good), ([44100], 1))
        self.assertEqual(self.say(theirs=good, on=False), ([24000], 0))
        self.assertEqual(self.say(theirs=good, ffmpeg=False), ([24000], 0))
        self.assertEqual(self.say("...", theirs=good), ([], 0))
        private_logs.write_bytes(config.HOME / "secrets" / "elevenlabs", b"\xff\xfe")
        self.assertEqual(self.say(theirs=good), ([24000], 0))
        credentials.put("elevenlabs", "made-up")
        self.assertEqual(self.say(theirs=bad), ([24000], 1))
        mouth._el_resting_until = 0.0
        (config.HOME / "secrets" / "elevenlabs").chmod(0o644)
        self.assertEqual(self.say(theirs=good), ([24000], 0))

    def test_old_copies_of_the_library(self):
        with mock.patch.object(mouth.tempfile, "gettempdir", return_value=str(config.HOME / "temp")):
            root = config.HOME / "temp"
            for name, files in {"old": [mouth._ESPEAK], "mixed": [mouth._ESPEAK, "notes"], "empty": [],
                                "other": ["notes"]}.items():
                (root / name).mkdir(parents=True)
                for f in files:
                    (root / name / f).write_text("x")
            (root / "link").symlink_to(root / "mixed")
            mouth._sweep_old_copies()
            self.assertEqual({p.name for p in root.iterdir()}, {"mixed", "empty", "other", "link"})


class Music(unittest.TestCase):
    def test_it_dips_and_comes_back(self):
        volume = {"Spotify": 80, "Music": 20}

        def osa(script, timeout=2.0):
            app = re.search('"(\\w+)"', script).group(1)
            if "is running" in script:
                return "true"
            if " to set " in script:
                volume[app] = int(script.rsplit(" ", 1)[1])
            return str(volume[app])
        with mock.patch.object(ducking, "_osa", osa):
            d = ducking.Ducker()
            d.speech_start()
            d.speech_start()
            self.assertEqual(volume, {"Spotify": 48, "Music": 20})
            d.speech_end(debounce=0.01)
            until(lambda: volume["Spotify"] == 80)
            d.speech_start()
            d.restore_now()
            self.assertEqual(volume, {"Spotify": 80, "Music": 20})


class TalkKey(unittest.TestCase):
    def setUp(self):
        self.order = mock.Mock()
        with (mock.patch.object(ptt.keyboard, "Listener", self.order.listen),
              mock.patch.object(ptt, "ask_macos", self.order.ask)):
            self.k = ptt.PTTListener("a")
        self.key = ptt.resolve_key("a")

    def test_names(self):
        key = ptt.keyboard.Key
        self.assertEqual([ptt.resolve_key(n) for n in ("right_option", "F13", "", "nonsense")],
                         [key.alt_r, key.f13, key.home, key.home])

    def test_macos_is_asked_before_the_listener_starts(self):
        """The other way round, macOS refuses the key without asking anybody."""
        self.assertEqual([c[0] for c in self.order.mock_calls][:2], ["ask", "listen"])

    def test_not_allowed_yet_is_said_in_the_log(self):
        for allowed in (True, False):
            with (mock.patch.object(ptt.ctypes, "CDLL") as graphics, mock.patch.object(ptt, "log") as said):
                graphics.return_value.CGRequestListenEventAccess.return_value = allowed
                self.assertIs(ptt.ask_macos(), allowed)
                self.assertEqual(said.called, not allowed)
        with mock.patch.object(ptt.ctypes, "CDLL", side_effect=OSError), mock.patch.object(ptt, "log"):
            self.assertFalse(ptt.ask_macos())

    def test_a_keyboard_that_repeats_the_key_is_one_press(self):
        now = [100.0]
        with mock.patch.object(ptt, "time", types.SimpleNamespace(monotonic=lambda: now[0])):
            for _ in range(20):
                self.k._on_press(self.key)
                self.k._on_release(self.key)
                now[0] += 0.05
                self.assertTrue(self.k.is_held())
            self.k.wait_press()
            self.assertFalse(self.k._press_evt.is_set())
            now[0] += 0.1
            self.assertFalse(self.k.is_held())
        self.k._on_press(ptt.keyboard.Key.home)
        self.assertFalse(self.k.is_held())
        self.k._on_press(self.key)
        self.k.wait_press()
        self.assertTrue(self.k.is_held())


class TalkButton(unittest.TestCase):
    def setUp(self):
        self.f = config.HOME / "state" / "talk.json"
        self.addCleanup(self.f.unlink, missing_ok=True)
        button = mock.patch.object(click_talk, "button_down", return_value=False)    # never this Mac's own mouse
        self.button = button.start()
        self.addCleanup(button.stop)

    def put(self, press="a", down=True, ago=0.0):
        json_state.write(self.f, {"id": press, "down": down, "ts": time.time() - ago})

    def test_a_press(self):
        c = click_talk.ClickTalk(self.f)
        self.put()
        self.assertTrue(c.wait_press())
        self.assertTrue(c.is_held())
        self.put(down=False)
        self.assertFalse(c.is_held())
        self.assertEqual(c.ended, "let go")
        self.put()
        self.assertFalse(c.is_held())         # the same press doesn't start again

    def test_every_way_it_stops(self):
        for how, why in ((lambda: self.put(ago=2), "the screen went quiet"), (lambda: self.put("b"), "the press vanished"),
                         (self.f.unlink, "the press vanished"), (lambda: self.f.write_text("{"), "the press vanished")):
            self.put("z", down=False)
            c = click_talk.ClickTalk(self.f)
            self.put()
            self.assertTrue(c.wait_press())
            how()
            self.assertFalse(c.is_held())
            self.assertEqual(c.ended, why)
        self.put("y", down=False)
        c = click_talk.ClickTalk(self.f)
        self.put()
        c.wait_press()
        with mock.patch.object(click_talk, "LONGEST_S", -1):
            self.assertFalse(c.is_held())

    def test_macos_saying_the_button_is_up_ends_it(self):
        """A letting go the screen never saw, while it goes on saying it's held."""
        c = click_talk.ClickTalk(self.f)
        self.put()
        c.wait_press()
        self.assertTrue(c.is_held())          # macOS hasn't said it's down, so its no counts for nothing
        self.button.return_value = True
        self.assertTrue(c.is_held())
        self.button.return_value = False
        self.assertFalse(c.is_held())
        self.assertEqual(c.ended, "the button came up")
        self.put("b")
        c.wait_press()
        self.assertTrue(c.is_held())          # each press starts over

    def test_asking_macos_about_the_button(self):
        with mock.patch.object(click_talk.ctypes, "CDLL") as graphics:
            self.assertIs(click_talk._macos(), graphics.return_value.CGEventSourceButtonState)
        with mock.patch.object(click_talk.ctypes, "CDLL", side_effect=OSError):
            self.assertIsNone(click_talk._macos())

    def test_the_screen_can_tell_its_listened_for(self):
        ready = self.f.with_name("talk_ready")
        c = click_talk.ClickTalk(self.f)
        self.assertEqual(ready.stat().st_mode & 0o777, 0o600)
        c.close()
        self.assertFalse(ready.exists())
        c.close()
        click_talk.ClickTalk(self.f)          # one that crashed leaves it; the next start clears it
        self.put()
        signals.clear()
        self.assertFalse(ready.exists() or self.f.exists())

    def test_one_from_before_the_start_doesnt_count(self):
        self.put()
        c = click_talk.ClickTalk(self.f)
        t = threading.Thread(target=c.wait_press)
        t.start()
        time.sleep(0.12)
        self.assertTrue(t.is_alive())
        c.close()
        t.join(2)
        self.assertFalse(t.is_alive())


class Screen(unittest.TestCase):
    def read(self, name):
        return json_state.read(signals.folder() / name, None)

    def test_what_it_leaves(self):
        signals._last_wave = 0                # a voice in another test may only just have stopped
        signals.feed_waveform(np.arange(2205, dtype=np.int16))
        self.assertEqual(len(self.read("waveform.json")["samples"]), 64)
        self.assertEqual((signals.folder() / "voice_state").read_text(), "speaking")
        signals.set_jobs([{"id": 1, "description": "a", "status": "running", "result": "private"}])
        self.assertEqual(self.read("jobs.json")["items"], [{"id": 1, "description": "a", "status": "running"}])
        for n in range(40):
            signals.add_said(n % 2 == 0, f"line {n}")
        signals.add_said(True, "  ")
        self.assertEqual(len(self.read("said.json")["entries"]), signals.SAID_KEPT)
        self.assertEqual([e["text"] for e in signals.recent_said(2)], ["line 38", "line 39"])
        signals.direction(None)
        self.assertIsNone(self.read("direction.json"))
        signals.clear()
        self.assertEqual([p.name for p in signals.folder().iterdir()], ["voice_state"])
        self.assertEqual((signals.recent_said(), (signals.folder() / "voice_state").read_text()), ([], "idle"))

    def test_the_orbs_buttons(self):
        self.assertTrue(signals.set_controls({"voice": True, "muted": 0, "stop": 1, "other": "x"}))
        self.assertEqual(json.loads((signals.folder() / "controls.json").read_text()),
                         {"voice": True, "muted": False, "stop": True, "replay": False, "asking": False})
        (signals.folder() / "ask.json").write_text("{}")
        signals.clear()                       # neither outlives the program
        self.assertEqual([f for f in ("controls.json", "ask.json") if (signals.folder() / f).exists()], [])

    def test_it_never_raises(self):
        with mock.patch("os.replace", side_effect=OSError), mock.patch("os.open", side_effect=OSError):
            signals.set_state("idle")
            signals.add_said(True, "x")
            signals.direction([object()])
            signals.static_stop()

    def test_a_full_disk_leaves_no_scraps_and_is_said_once(self):
        signals.clear()
        with mock.patch("os.replace", side_effect=OSError), mock.patch.object(signals, "log") as log:
            for _ in range(5):
                signals.set_state("thinking")
        log.assert_called_once()
        self.assertEqual([p.name for p in signals.folder().iterdir()], ["voice_state"])
        signals.add_said(False, "odd \ud800 letter")
        self.assertEqual(len(signals.recent_said()), 1)

    def test_the_thinking_sound(self):
        playing = mock.Mock(pid=7)
        with mock.patch.dict(config.CFG, thinking_sound=__file__), \
                mock.patch.object(signals.subprocess, "Popen", return_value=playing):
            signals.static_start()
            self.assertEqual((signals.folder() / "thinking_pid").read_text(), "7")
            signals.static_stop()
        playing.terminate.assert_called_once()
        self.assertFalse((signals.folder() / "thinking_pid").exists())


class TypingPage(unittest.TestCase):
    def setUp(self):
        self.typed = []
        self.server = text_chat.start(self.typed.append, "<b>Juniper</b>", 0)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.port = self.server.server_port

    def ask(self, method, path="/", body=None, **headers):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(c.close)
        c.request(method, path, body, {k.replace("_", "-"): v for k, v in headers.items()})
        r = c.getresponse()
        return r.status, r.read().decode()

    def send(self, body='{"text": " hi "}', **over):
        good = {"Origin": f"http://127.0.0.1:{self.port}", "X_Page_Code": self.server.code}
        return self.ask("POST", "/send", body, **{k: v for k, v in {**good, **over}.items() if v is not None})[0]

    def test_a_message(self):
        status, page = self.ask("GET")
        self.assertEqual(status, 200)
        self.assertIn(self.server.code, page)
        self.assertNotIn("<b>", page)
        self.assertEqual(self.send(), 200)
        self.assertEqual(self.typed, ["hi"])

    def test_another_page_gets_nowhere(self):
        for over in ({"Origin": None}, {"Origin": "http://example.com"}, {"Origin": f"http://example.com:{self.port}"},
                     {"Origin": "null"}, {"X_Page_Code": None}, {"X_Page_Code": "x"}, {"X_Page_Code": "\u00e9"},
                     {"Host": "example.com"}, {"Host": f"example.com:{self.port}"}, {"Host": "127.0.0.1"}):
            self.assertEqual(self.send(**over), 403, over)
        status, page = self.ask("GET", Host=f"example.com:{self.port}")
        self.assertEqual(status, 403)
        self.assertNotIn(self.server.code, page)
        self.assertEqual(self.typed, [])

    def test_nonsense(self):
        for body in ("", "{", "[]", '{"text": 5}', '{"text": "  "}', "[" * 9000):
            self.assertEqual(self.send(body), 400, body[:20])
        self.assertEqual(self.send("x", Content_Length="99999999"), 413)
        self.assertEqual(self.send("x", Content_Length="-5"), 413)
        self.assertEqual(self.ask("GET", "/else")[0], 404)
        self.assertEqual(self.typed, [])

    def test_the_answer_shows_on_the_page(self):
        lines = [{"from_assistant": False, "text": "what's the weather", "ts": 10.0},
                 {"from_assistant": True, "text": "Sunny and mild.", "ts": 11.0}]
        server = text_chat.start(print, "Juniper", 0, voice=False,
                                 said=lambda after: {"now": 12.0, "state": "idle",
                                                     "entries": [e for e in lines if e["ts"] > float(after)]})
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.server, self.port = server, server.server_port
        status, page = self.ask("GET")
        self.assertIn("nothing is spoken", page)
        self.assertIn("/said?after=", page)
        status, body = self.ask("GET", "/said?after=10.5", X_Page_Code=server.code)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["entries"], lines[1:])
        for over in ({}, {"X_Page_Code": "x"}, {"X_Page_Code": server.code, "Host": f"example.com:{self.port}"},
                     {"X_Page_Code": server.code, "Origin": "http://example.com"}):
            status, body = self.ask("GET", "/said?after=0", **over)
            self.assertEqual(status, 403, over)
            self.assertNotIn("Sunny", body)

    def test_with_the_voice_on_it_says_so(self):
        self.assertIn("spoken too", self.ask("GET")[1])
        status, body = self.ask("GET", "/said?after=nonsense", X_Page_Code=self.server.code)
        self.assertEqual((status, json.loads(body)["entries"]), (200, []))

    def test_what_the_page_is_given(self):
        signals.clear()
        signals.add_said(False, "first")
        mark = time.time()
        time.sleep(0.01)
        signals.add_said(False, "Fake#Pass2049")
        signals.set_state("thinking")
        got = signals.said_since(mark)
        self.assertEqual([e["text"] for e in got["entries"]], ["[redacted]"])
        self.assertEqual(got["state"], "thinking")
        self.assertEqual(signals.said_since("x")["entries"][0]["text"], "first")

    def test_a_taken_port_is_no_trouble(self):
        self.assertIsNone(text_chat.start(print, "x", self.port))


class Packages(unittest.TestCase):
    def test_each_piece_loads_by_itself(self):
        """None of them leans on another having been loaded first."""
        for f in sorted((Path(__file__).parent.parent / "assistant").glob("[a-z]*.py")):
            r = subprocess.run([sys.executable, "-c", f"import assistant.{f.stem}"], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_every_package_is_pinned_with_its_checksum(self):
        repo = Path(__file__).parent.parent
        entries = re.sub(r"(?m)^#.*\n", "", (repo / "requirements.txt").read_text()).replace("\\\n", "").splitlines()
        for e in entries:
            self.assertRegex(e, r"^[\w.-]+(?:\[[\w,]+\])?(?:==| @ https://)\S+.*--hash=sha256:", e[:60])
        pinned = " ".join(e.split()[0] for e in entries)
        for exact in re.findall(r'"([\w-]+==[\d.]+)"', (repo / "pyproject.toml").read_text()):
            self.assertIn(exact, pinned)
