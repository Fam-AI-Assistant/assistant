# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The orb's own files at work: what it shows, holding it to talk, and its face.

They run in the JavaScript engine that's part of macOS, inside a made-up Mac
(tests/_orb/pages.js), so nothing is opened, drawn or heard. How the face looks
is checked by eye; here, that everything it's drawn from fits together."""
import asyncio
import ctypes
import hashlib
import json
import re
import shutil
import time
import unittest
from unittest import mock

import numpy as np

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)

from assistant import (
    canvas, click_talk, heartbeat, install_steps, json_state, looks, orb_build, orb_controls, private_logs, setup, signals,
    setup_window, usage_meters)

ORB = orb_build.ORB
FILES = {name: (ORB / name).read_text(encoding="utf-8") for name in orb_build.PAGES}
WORLD = (orb_build.REPO / "tests" / "_orb" / "pages.js").read_text(encoding="utf-8")
NOISE_SHA256 = "bf18982b8edd25218b5096cba6f7838a0508416be51acd1fd88d0ba8acb5169e"     # src/noise3D.glsl at the commit noise.js names
MOODS = "return told.map((t) => t.mood);"
NOTHING = {"stop": False, "replay": False, "mute": False, "muted": False}
HERE = 1440 - 300 - 32                        # where the window starts out, from the left


class Engine:
    """One JavaScript world of its own, gone with the test."""
    lib = ctypes.CDLL("/System/Library/Frameworks/JavaScriptCore.framework/JavaScriptCore")
    p = ctypes.c_void_p
    for name, gives, takes in (
            ("JSGlobalContextCreate", p, [p]), ("JSGlobalContextRelease", None, [p]),
            ("JSStringCreateWithUTF8CString", p, [ctypes.c_char_p]), ("JSStringRelease", None, [p]),
            ("JSEvaluateScript", p, [p, p, p, p, ctypes.c_int, ctypes.POINTER(p)]),
            ("JSValueToStringCopy", p, [p, p, p]), ("JSStringGetMaximumUTF8CStringSize", ctypes.c_size_t, [p]),
            ("JSStringGetUTF8CString", ctypes.c_size_t, [p, ctypes.c_char_p, ctypes.c_size_t])):
        f = getattr(lib, name)
        f.restype, f.argtypes = gives, takes

    def __init__(self):
        self.world = self.lib.JSGlobalContextCreate(None)

    def close(self):
        self.lib.JSGlobalContextRelease(self.world)

    def _text(self, value) -> str:
        s = self.lib.JSValueToStringCopy(self.world, value, None)
        room = ctypes.create_string_buffer(self.lib.JSStringGetMaximumUTF8CStringSize(s))
        self.lib.JSStringGetUTF8CString(s, room, len(room))
        self.lib.JSStringRelease(s)
        return room.value.decode("utf-8")

    def run(self, code: str) -> str:
        script, trouble = self.lib.JSStringCreateWithUTF8CString(code.encode()), self.p()
        value = self.lib.JSEvaluateScript(self.world, script, None, None, 1, ctypes.byref(trouble))
        self.lib.JSStringRelease(script)
        if trouble.value:
            raise AssertionError(f"the orb's code failed: {self._text(trouble)}")
        return self._text(value)


class Orb(unittest.TestCase):
    def setUp(self):
        self.engine = Engine()
        self.addCleanup(self.engine.close)
        self.engine.run(f"const SOURCES = {json.dumps(FILES)};")
        self.engine.run(WORLD)

    def do(self, code: str):
        """Runs it, and gives back what it returns."""
        return json.loads(self.engine.run(f"JSON.stringify((() => {{ {code} }})() ?? null)"))

    def look(self, held="null"):
        return self.do(f'return state().look(HOME, "Juniper", {held}, clock.now / 1000);')


class WhatItShows(Orb):
    def test_what_the_assistant_is_doing(self):
        self.do("beat();")
        for said, mood, words in (("idle", "idle", ""), ("listening", "listening", "Listening"),
                                  ("thinking\\n", "thinking", "Thinking"), ("speaking", "speaking", "Speaking"),
                                  ("nonsense", "idle", ""), ("constructor", "idle", ""), ("", "idle", "")):
            self.do(f'put("state/voice_state", "{said}");')
            got = self.look()
            self.assertEqual((got["mood"], got["words"]), (mood, words), said)
        self.do("files.delete(`${HOME}/state/voice_state`);")
        self.assertEqual(self.look()["mood"], "idle")

    def test_it_says_when_the_program_isnt_running(self):
        off = {"mood": "off", "words": "Juniper isn't running", "wave": None, "jobs": [], "can": NOTHING}
        self.do('put("state/voice_state", "speaking");')
        self.assertEqual(self.look(), off)                      # it never started
        self.do("beat();")
        self.assertEqual(self.look()["mood"], "speaking")
        self.do("clock.now += 149000;")
        self.assertEqual(self.look()["mood"], "speaking")
        self.do("clock.now += 2000;")
        self.assertEqual(self.look(), off)
        self.do("beat(); alive.clear();")                       # a crash is noticed before its beat is old
        self.assertEqual(self.look(), off)
        self.do('put("upkeep/beats/program.json", "{");')
        self.assertEqual(self.look(), off)
        self.assertIn(f"BEAT_STALE_S = {heartbeat.stale_after(heartbeat.PROGRAM)};", FILES["state.js"])

    def test_the_voice(self):
        self.do("""beat(); put("state/voice_state", "speaking");
                   put("state/waveform.json", {ts: T0, samples: Array.from({length: 64}, (_, i) => i ? 16384 : "x")});""")
        self.assertEqual(self.look()["wave"], [0] + [0.5] * 63)
        self.do('put("state/voice_state", "thinking");')
        self.assertIsNone(self.look()["wave"])
        self.do('put("state/voice_state", "speaking"); clock.now += 1000;')     # an old one
        self.assertIsNone(self.look()["wave"])
        for odd in ("{ts: T0 + 1, samples: [1]}", "{ts: T0 + 1}", "{ts: 'x', samples: Array(64).fill(1)}", "[]", "'['"):
            self.do(f'put("state/waveform.json", {odd});')
            self.assertIsNone(self.look()["wave"], odd)

    def test_the_jobs(self):
        self.do("""beat(); put("state/jobs.json", {items: [
            {id: "1", description: "Trip packing list", status: "waiting"}, {id: "2", description: "Old one", status: "done"},
            {id: "3", description: "Gutter quotes", status: "running"}, {id: "4", description: 5, status: "running"}, null]});""")
        self.assertEqual(self.look()["jobs"], [{"name": "Gutter quotes", "doing": "", "running": True},
                                               {"name": "Trip packing list", "doing": "waiting", "running": False}])
        self.do("""put("state/jobs.json", {items: Array.from({length: 5}, (_, i) => (
                       {id: `${i}`, description: `${i}`.repeat(90), status: "paused"}))});""")
        self.assertEqual([j["name"] for j in self.look()["jobs"]], ["0" * 40, "1" * 40, "and 3 more"])
        self.do('put("state/jobs.json", " ".repeat(70000) + JSON.stringify({items: [{description: "x", status: "running"}]}));')
        self.assertEqual(self.look()["jobs"], [])

    def test_holding_it_when_nothing_listens(self):
        self.do('beat(); put("state/voice_state", "idle");')
        self.assertEqual(self.look("0")["words"], "Holding to talk isn't on")
        self.assertEqual(self.look()["words"], "")
        self.do('put("state/talk_ready", "");')
        self.assertEqual(self.look("1")["words"], "")           # it may be about to
        self.assertEqual(self.look("2")["words"], "It isn't listening")
        self.do('put("state/voice_state", "listening"); files.delete(`${HOME}/state/talk_ready`);')
        self.assertEqual(self.look("2")["words"], "Listening")  # the talk key's, whatever the button has

    def test_nonsense_never_stops_it(self):
        odd = '{"valueOf": 1, "toString": 1}'
        self.do(f'beat(); put("state/voice_state", "idle"); put("state/waveform.json", {{ts: {odd}, samples: {odd}}});'
                f'put("state/jobs.json", {{items: [{{description: "x", status: {odd}}}, {{description: "y", status: "running"}}]}});')
        self.assertEqual([j["name"] for j in self.look()["jobs"]], ["y"])
        self.do('put("state/voice_state", "speaking");')
        self.assertIsNone(self.look()["wave"])
        for beat in (f"{{at: {odd}, pid: 77}}", f"{{at: T0, pid: {odd}}}", "{at: null, pid: 77}", "[1]", "null", "7"):
            self.do(f'put("upkeep/beats/program.json", {beat});')
            self.assertEqual(self.look()["mood"], "off", beat)

    def test_it_reads_what_the_assistant_really_leaves(self):
        """The two sides agree on every name and shape."""
        signals.clear()
        self.addCleanup(signals.clear)
        button = click_talk.ClickTalk(signals.folder() / "talk.json")
        self.addCleanup(button.close)
        beat = heartbeat._path(heartbeat.PROGRAM)
        heartbeat.beat(heartbeat.PROGRAM)
        self.addCleanup(beat.unlink)
        signals.set_controls({"voice": True, "muted": False, "stop": True, "replay": False})
        signals.set_jobs([{"id": "a", "description": "Gutter quotes", "status": "running"}])
        signals._last_wave = 0.0
        signals.feed_waveform(np.full(2205, 8192, dtype=np.int16))
        for f in (*signals.folder().iterdir(), beat):
            name = json.dumps(str(f.relative_to(private_logs.HOME)))
            self.do(f"put({name}, {json.dumps(f.read_text())});")
        self.do(f"alive.add({json.loads(beat.read_text())['pid']}); clock.now = {time.time() * 1000};")
        self.assertEqual(self.look("2"), {"mood": "speaking", "words": "Speaking", "wave": [0.25] * 64,
                                             "jobs": [{"name": "Gutter quotes", "doing": "", "running": True}],
                                             "can": {"stop": True, "replay": False, "mute": True, "muted": False}})


class HoldingIt(Orb):
    def setUp(self):
        super().setUp()
        self.do('beat(); put("state/voice_state", "idle"); put("state/talk_ready", ""); start(); pass(50);')

    def talk(self):
        return self.do('return read("state/talk.json");')

    def hold(self, x=150, y=150, ms=250):
        self.do(f'point("pointerdown", {x}, {y}); pass({ms});')

    def left(self):
        return self.do("return theWindow.getBounds().x;")

    def test_a_hold_talks_until_its_let_go(self):
        self.hold(ms=150)
        self.assertIsNone(self.talk())        # not yet: it may still be a click or a move
        self.do("pass(100);")
        first = self.talk()
        self.assertEqual((first["id"], first["down"]), ("hold1", True))
        self.do('point("pointermove", 190, 160); pass(3000);')      # a hand that drifts is still talking
        now = self.talk()
        self.assertEqual((now["id"], now["down"]), ("hold1", True))
        self.assertLess(self.do("return clock.now / 1000;") - now["ts"], click_talk.FRESH_S / 2)
        self.do('point("pointerup", 190, 160);')
        self.assertFalse(self.talk()["down"])
        self.do("pass(3000);")
        self.assertFalse(self.talk()["down"])
        self.assertEqual(self.left(), HERE)   # and it never moved
        self.hold()
        self.assertEqual(self.talk()["id"], "hold2")

    def test_the_assistant_hears_it(self):
        path = private_logs.owner_only(signals.folder()) / "talk.json"
        self.addCleanup(path.unlink, missing_ok=True)
        button = click_talk.ClickTalk(path)
        self.addCleanup(button.close)
        self.do(f"clock.now = {time.time() * 1000} - 250; beat();")
        self.hold()
        path.write_text(json.dumps(self.talk()))
        self.assertTrue(button.wait_press())
        self.assertTrue(button.is_held())
        self.do('point("pointerup", 150, 150);')
        path.write_text(json.dumps(self.talk()))
        self.assertFalse(button.is_held())
        self.assertEqual(button.ended, "let go")

    def test_a_click_or_a_move_isnt_talking(self):
        self.do('point("pointerdown", 150, 150); pass(100); point("pointerup", 150, 150); pass(1000);')
        self.do('point("pointerdown", 150, 150); point("pointermove", 100, 180); pass(1000);')
        self.do('point("pointerup", 150, 150);')
        self.assertIsNone(self.talk())
        self.assertEqual(self.left(), HERE - 50)

    def test_only_on_the_orb_with_the_main_button_by_a_real_pointer(self):
        self.hold(x=20, y=20)
        self.do('point("pointerdown", 150, 150, {button: 2}); pass(500);')
        self.do('point("pointerdown", 150, 150, {ctrlKey: true}); point("contextmenu", 150, 150); pass(500);')
        self.do('point("pointerdown", 150, 150, {isTrusted: false}); pass(500);')
        self.assertIsNone(self.talk())
        self.assertEqual(self.do("return menus.length;"), 1)
        self.do('pointer.x = 5; pointer.y = 5; say("orb-talk", "hold"); say("orb-talk", "on");')   # not where it says
        self.assertIsNone(self.talk())
        self.do("""pointer.x = theWindow.bounds.x + 150; pointer.y = theWindow.bounds.y + 150;
                   ipcMain.say("orb-talk", {sender: theWindow.webContents, senderFrame: {url: "orb://app/else.html"}}, "hold");""")
        self.assertIsNone(self.talk())

    def test_every_way_it_ends(self):
        for how in ('theWindow.webContents.say("render-process-gone", {}, {reason: "crashed"});',
                    'theWindow.say("unresponsive");', 'theWindow.say("closed");',
                    'powerMonitor.say("lock-screen");', 'powerMonitor.say("suspend");', 'powerMonitor.say("user-did-resign-active");', 'point("contextmenu", 150, 150);',
                    'app.quit();', 'point("pointermove", 150, 150, {buttons: 0});', 'point("pointercancel", 150, 150);'):
            with self.subTest(how):
                self.hold()
                self.assertTrue(self.talk()["down"])
                self.do(how)
                self.assertFalse(self.talk()["down"])
                self.do("pass(2000);")        # the page may not know yet, and goes on saying it's held
                self.assertFalse(self.talk()["down"])
                self.setUp()                  # and the next one from the start

    def test_not_while_the_screen_is_locked(self):
        for off, on in (("lock-screen", "unlock-screen"), ("suspend", "resume"), ("user-did-resign-active", "user-did-become-active")):
            self.do(f'files.delete(`${{HOME}}/state/talk.json`); powerMonitor.say("{off}");')
            self.hold(ms=1000)
            self.do('point("pointerup", 150, 150);')
            self.assertIsNone(self.talk(), off)
            self.do(f'powerMonitor.say("{on}");')
            self.hold()
            self.assertTrue(self.talk()["down"], on)
            self.do('point("pointerup", 150, 150);')

    def test_a_hold_that_isnt_heard_says_so(self):
        self.do("fs.full = true;")
        self.hold(ms=2500)
        self.assertEqual(self.do("return told.at(-1).words;"), "It isn't listening")
        self.do('point("pointerup", 150, 150); pass(300);')
        self.assertEqual(self.do("return told.at(-1).words;"), "")

    def test_a_hold_at_the_very_edge(self):
        self.do('point("pointerdown", 150 + 86, 150); point("pointermove", 150 + 91, 150); pass(300);')
        self.assertTrue(self.talk()["down"])

    def test_the_letting_go_is_seen_outside_the_window(self):
        self.hold()
        self.assertEqual(self.do("return document.documentElement.captured;"), 1)

    def test_clicks_beside_it_go_to_whats_behind(self):
        through = "return theWindow.through;"
        self.assertTrue(self.do(through))
        for x, y, passes in ((150, 150, False), (20, 20, True), (150, 150, False)):
            self.do(f'point("pointermove", {x}, {y}, {{buttons: 0}});')
            self.assertEqual(self.do(through), passes)
        self.do('document.say("pointerleave", {isTrusted: true});')
        self.assertTrue(self.do(through))
        self.do('point("pointermove", 150, 150, {buttons: 0}); theWindow.webContents.say("render-process-gone", {}, {reason: "crashed"});')
        self.assertTrue(self.do(through))

    def test_a_page_that_hangs_lets_the_microphone_go(self):
        """Only the page renews it, so nothing else keeps it open."""
        self.hold()
        self.do("for (const [id, t] of clock.timers) if (t.every) drop(id); pass(3000);")
        self.assertGreater(self.do("return clock.now / 1000;") - self.talk()["ts"], click_talk.FRESH_S)

    def test_a_full_disk_is_only_noted(self):
        self.do("fs.full = true;")
        self.hold()
        self.do('fs.full = false; point("pointerup", 150, 150);')
        self.assertIn("couldn't be told the orb is held (ENOSPC)", self.do("return files.get(`${HOME}/orb/window/orb.log`);"))


class WhatThePageIsTold(Orb):
    def setUp(self):
        super().setUp()
        self.do('beat(); put("state/voice_state", "idle"); start(); pass(50);')

    def test_only_what_changed(self):
        self.do("pass(3000);")
        self.assertEqual(self.do(MOODS), ["idle"])
        self.do('put("state/voice_state", "thinking"); pass(250);')
        self.assertEqual(self.do(MOODS), ["idle", "thinking"])

    def test_a_page_loaded_again_is_told_from_the_start(self):
        self.do('theWindow.webContents.say("render-process-gone", {}, {reason: "crashed"}); pass(1100);')
        self.assertEqual(self.do(MOODS), ["idle", "idle"])

    def test_nothing_is_looked_at_while_nobody_can_see_it(self):
        self.do('powerMonitor.say("lock-screen"); put("state/voice_state", "speaking"); pass(5000);')
        self.assertEqual(self.do(MOODS), ["idle", "rest"])
        self.do('powerMonitor.say("suspend"); powerMonitor.say("resume"); pass(500);')     # awake, but still locked
        self.assertEqual(self.do(MOODS), ["idle", "rest"])
        self.do('beat(); powerMonitor.say("unlock-screen");')
        self.assertEqual(self.do(MOODS), ["idle", "rest", "speaking"])

    def test_one_look_at_a_time(self):
        timers = "return clock.timers.size;"
        self.assertEqual(self.do(timers), 2)                    # the next look, and its beat
        self.do("""for (let i = 0; i < 5; i++) {
                     point("pointerdown", 150, 150); pass(300); point("pointerup", 150, 150);
                     powerMonitor.say("lock-screen"); powerMonitor.say("unlock-screen"); theWindow.webContents.say("did-finish-load");
                   }""")
        self.assertEqual(self.do(timers), 2)
        self.do('powerMonitor.say("lock-screen");')
        self.assertEqual(self.do(timers), 1)


class StartedBehindALock(Orb):
    def test_it_rests_until_its_unlocked(self):
        self.do('beat(); powerMonitor.now = "locked"; start(); pass(3000);')
        self.assertEqual(self.do("return [told.at(-1).mood, clock.timers.size];"), ["rest", 1])
        self.do('beat(); powerMonitor.say("unlock-screen");')
        self.assertEqual(self.do(MOODS)[-1], "idle")


class ItsButtons(Orb):
    def setUp(self):
        super().setUp()
        self.do('beat(); put("state/voice_state", "speaking"); start(); pass(50);')

    def can(self, **which):
        self.do(f'put("state/controls.json", {json.dumps({"voice": True, "muted": False, **which})}); pass(250);')

    def click(self, what, more="{}"):
        self.do(f'point("click", 100, 280, {{target: {{closest: () => ({{dataset: {{ask: "{what}"}}, disabled: false}})}}, ...{more}}});')

    def asked(self):
        return self.do('return read("state/ask.json");')

    def test_each_leaves_a_note_the_assistant_takes(self):
        self.can(stop=True, replay=True)
        for what in ("stop", "replay", "mute"):
            self.click(what)
            got = self.asked()
            self.assertEqual((got["what"], got["ts"]), (what, self.do("return clock.now / 1000;")))
        self.can(muted=True)
        self.click("unmute")
        self.assertEqual(self.asked()["what"], "unmute")

    def test_only_one_that_would_do_something_by_a_real_pointer(self):
        self.click("stop")                    # nothing is known yet
        self.can()
        for what in ("stop", "replay", "unmute", "quit", "constructor"):
            self.click(what)
        self.click("mute", "{isTrusted: false}")
        self.do('pointer.x = 5; pointer.y = 5; say("orb-ask", "mute");')        # the pointer isn't there
        self.do("""pointer.x = theWindow.bounds.x + 100; pointer.y = theWindow.bounds.y + 280;
                   ipcMain.say("orb-ask", {sender: theWindow.webContents, senderFrame: {url: "orb://app/alert.html"}}, "mute");
                   powerMonitor.say("lock-screen");""")
        self.click("mute")
        self.assertIsNone(self.asked())

    def test_the_menu_has_them_too(self):
        self.can(stop=True)
        got = self.do("""point("contextmenu", 150, 150);
                         return menus[0].filter((m) => m.label).map((m) => [m.label, m.enabled ?? true]);""")
        self.assertEqual(got[1:4], [["Stop", True], ["Replay", False], ["Mute", True]])
        self.do("menus[0].find((m) => m.label === 'Mute').click();")
        self.assertEqual(self.asked()["what"], "mute")
        self.can(muted=True)
        self.assertIn("Unmute", self.do('point("contextmenu", 150, 150); return menus[1].map((m) => m.label ?? "");'))

    def test_they_show_while_the_pointer_is_about(self):
        near = "return document.documentElement.classes.has('near');"
        self.assertFalse(self.do(near))
        self.do('point("pointermove", 20, 20, {buttons: 0});')
        self.assertTrue(self.do(near))
        self.assertTrue(self.do("return theWindow.through;"))   # what's behind can still be clicked
        self.do('point("pointermove", 100, 280, {buttons: 0, target: {closest: (w) => w === "#buttons"}});')
        self.assertFalse(self.do("return theWindow.through;"))
        self.do("pass(20000);")
        self.assertTrue(self.do(near))        # resting on them, it's still there to click
        self.do('point("pointermove", 20, 20, {buttons: 0}); pass(4100);')
        self.assertFalse(self.do(near))
        self.do('point("pointermove", 20, 20, {buttons: 0}); document.say("pointerleave", {isTrusted: true});')
        self.assertFalse(self.do(near))

    def test_what_the_page_does_with_them(self):
        self.do("""globalThis.show = null; run(SOURCES["orb.js"], {document, Face: class { draw() { return true; } },
                                                                assistant: {hear: (fn) => { show = fn; }}});
                   show({mood: "idle", words: "", wave: null, jobs: [], looks: LOOKS_NOW, can: {stop: false, replay: true, mute: true, muted: true}});""")
        self.assertEqual(self.do("return ['stop', 'replay', 'mute'].map((b) => parts[b].disabled);"), [True, False, False])
        self.assertEqual(self.do("return [parts.mute.textContent, parts.mute.dataset.ask];"), ["Unmute", "unmute"])
        self.do('show({mood: "idle", words: "", wave: null, jobs: [], looks: LOOKS_NOW, can: {stop: false, replay: true, mute: true, muted: false}});')
        self.assertEqual(self.do("return [parts.mute.textContent, parts.mute.dataset.ask];"), ["Mute", "mute"])

    def test_it_says_when_its_muted(self):
        self.do('put("state/voice_state", "idle");')
        self.can(muted=True)
        self.assertEqual(self.do("return told.at(-1).words;"), "Muted")
        self.can(muted=True, asking=True)
        self.assertEqual(self.do("return told.at(-1).words;"), "Waiting for your yes or no")
        self.can()
        self.assertEqual(self.do("return told.at(-1).words;"), "")

    def test_its_beat(self):
        at = 'const b = read("orb/window/beat.json"); return [b.pid, b.seen, Math.round(clock.now / 1000 - b.at)];'
        self.assertEqual(self.do(at), [88, True, 0])
        self.do("pass(25000);")
        self.assertEqual(self.do(at)[:2], [88, True])
        self.assertLess(self.do(at)[2], 10)
        self.do('powerMonitor.say("lock-screen");')
        self.assertEqual(self.do(at), [88, False, 0])           # up, but nobody can see it
        self.do('pass(25000); powerMonitor.say("unlock-screen");')
        self.assertEqual(self.do(at), [88, True, 0])
        self.do("fs.full = true; pass(60000);")
        self.assertEqual(self.do("return files.get(`${HOME}/orb/window/orb.log`).match(/beat couldn't be saved/g).length;"), 1)


class Beside(Orb):
    """The orb's panels, and what a test needs to use one."""
    KEY = "ab" * 16 + ":1:1700000000.5"

    def setUp(self):
        super().setUp()
        self.do('beat(); put("state/voice_state", "idle"); start(); pass(50);')

    def paper(self, key=KEY, go="g1", **more):
        what = {"key": key, "go": go, "title": "Packing list", "source": "a job", "when": "Updated 9:00 AM",
                "blocks": [{"type": "paragraph", "text": "Take socks."}], "asks": [], **more}
        self.do(f'put("state/document.json", {json.dumps(what)}); pass(1100);')

    def lines(self, *lines):
        entries = [{"from_assistant": its, "text": text, "ts": at} for its, text, at in lines]
        self.do(f'put("state/said.json", {json.dumps({"entries": entries})}); pass(1100);')

    def chat(self):
        """Opened with its button on the orb."""
        self.do("""point("pointermove", 150, 150);
            window.say("click", { isTrusted: true, target: Object.assign(element(), { dataset: { ask: "chat" } }) }); pass(100);""")

    def tell(self, do, which=""):
        self.told = getattr(self, "told", 0) + 1
        self.do(f'put("state/panel.json", {{ id: "t{self.told}", do: "{do}", which: "{which}", ts: clock.now / 1000 }}); pass(1100);')

    def up(self):
        return self.do("return thePanels.filter((p) => !p.gone).map((p) => p.shows && p.shows.which);")

    def words(self, which="document"):
        return self.do(f'return panel("{which}").bits.what.all().map((e) => e.textContent).filter(Boolean);')

    def place(self, which="document"):
        b = self.do(f'return panel("{which}").getBounds();')
        return b["x"], b["y"], b["width"], b["height"]

    def file(self, name):
        return self.do(f'return read("{name}");')

    def typed(self):
        return self.do("return typedFiles().map((f) => JSON.parse(files.get(f)));")


class Panels(Beside):
    """The document that's up and the conversation, beside the orb."""
    # ---- the document

    def test_a_document_opens_beside_the_orb_and_is_said_to_be_drawn(self):
        self.paper()
        self.assertEqual(self.up(), ["document"])
        self.assertEqual(self.words(), ["Take socks.", "From a job. Updated 9:00 AM"])
        self.assertEqual(self.do('return panel("document").bits.title.textContent;'), "Packing list")
        said = self.file("state/document_drawn.json")
        self.assertEqual((said["key"], said["go"]), (self.KEY, "g1"))
        self.assertEqual(self.file("orb/window/beat.json")["panels"], ["document"])
        self.assertEqual(self.place(), (HERE - 8 - 440, 25 + 32, 440, 560))
        self.assertFalse(self.do('return panel("document").focused;'))          # it never takes the keyboard by itself
        self.paper(go="g2")                   # its figures changed
        self.assertEqual(self.file("state/document_drawn.json")["go"], "g2")
        self.assertEqual(self.do("return thePanels.length;"), 1)
        self.do('files.delete(`${HOME}/state/document.json`); pass(1100);')
        self.assertEqual(self.up(), [])
        self.assertEqual(self.file("orb/window/beat.json")["panels"], [])

    def test_never_said_to_be_drawn_when_it_wasnt(self):
        self.do("""put("state/document.json", { key: "nonsense", go: "g", title: "x", blocks: [] }); pass(1100);""")
        self.assertEqual(self.up(), [])
        with self.assertRaises(AssertionError):                 # a block the page has no way to draw stops it there
            self.paper(blocks=[{"type": "film", "text": "x"}])
        self.do("pass(1100);")
        self.assertIsNone(self.file("state/document_drawn.json"))

    def test_behind_a_lock_it_isnt_drawn_and_after_it_it_is(self):
        self.do('powerMonitor.say("lock-screen");')
        self.paper()
        self.assertIsNone(self.file("state/document_drawn.json"))
        self.do('powerMonitor.say("unlock-screen"); beat(); pass(1100);')
        self.assertEqual(self.file("state/document_drawn.json")["go"], "g1")
        drawn = """const p = panel("document"); files.delete(`${HOME}/state/document_drawn.json`);
            const say = (key, go) => ipcMain.say("panel-drawn",
              { sender: p.webContents, senderFrame: { url: "orb://app/panel.html" } }, key, go);"""
        self.do(f'{drawn} say("{self.KEY}", "g0"); say("another", "g1");')
        self.assertIsNone(self.file("state/document_drawn.json"))          # what's up now is another drawing
        self.do(f'{drawn} say("{self.KEY}", "g1");')
        self.assertIsNotNone(self.file("state/document_drawn.json"))
        self.do(f'{drawn} powerMonitor.say("lock-screen"); say("{self.KEY}", "g1");')
        self.assertIsNone(self.file("state/document_drawn.json"))
        self.do('powerMonitor.say("unlock-screen"); beat(); pass(1100);')
        self.assertIsNotNone(self.file("state/document_drawn.json"))       # drawn again, so it's said again

    def test_every_kind_of_block_and_card_is_drawn(self):
        for kind in (*canvas.BLOCK_TYPES, canvas.SECTION):
            self.assertRegex(FILES["cards.js"], rf"(?m)^  {kind}[:,]", kind)
        self.paper(asks=["Which day?"], blocks=[
            {"type": "heading", "text": "Head"}, {"type": "bullets", "items": ["one"]}, {"type": "steps", "items": ["two"]},
            {"type": "numbered", "items": [{"name": "Name", "text": "three"}, {"name": "", "text": "four"}]},
            {"type": "checklist", "items": [{"text": "five", "done": True}, {"text": "six", "done": False}]},
            {"type": "table", "header": ["Day", "Who"], "rows": [["Mon", "Sam"]]},
            canvas._laid(canvas.check({"title": "x", "blocks": [{"type": "diagram", "layers": [
                {"title": "First", "boxes": [{"label": "Talk", "note": "or type"}]}, {"boxes": ["Answer"]}, {"boxes": ["End"]}],
                "links": [{"from": "Talk", "to": "Answer", "label": "words"}, {"from": "Talk", "to": "End"}]}]})["blocks"][0], None, 0, []),
            {"type": "section", "title": "Part", "blocks": [
                {"type": "card", "panel": "news", "key": "", "label": "Headlines", "text": "a; b", "when": "From 9:00 AM",
                 "old": "it couldn't be refreshed", "none": False},
                {"type": "card", "panel": "weather", "key": "week", "label": "Ahead", "text": "Wed 60; Thu 61", "when": "",
                 "old": "", "none": False},
                {"type": "card", "panel": "scores", "key": "x", "label": "Owls", "text": "No games; none soon", "when": "",
                 "old": "", "none": True}]}])
        self.assertEqual(self.words(), [
            "Head", "one", "two", "Name", " three", "four", "five", "six", "Day", "Who", "Mon", "Sam",
            "words", "First", "Talk", "or type", "Answer", "End", "Talk leads to End", "Part",
            "Headlines", "a", "b", "Out of date: it couldn't be refreshed", "From 9:00 AM", "Ahead", "Wed 60", "Thu 61", "Owls",
            "No games; none soon", "Waiting for your answer", "Which day?", "From a job. Updated 9:00 AM"])
        self.assertEqual(self.do("""return panel("document").bits.what.all().map((e) => e.attributes["aria-label"]).filter(Boolean);"""),
                         ["Done: five", "Not done: six", "Talk leads to Answer (words). Talk leads to End"])

    def test_closed_by_hand_it_stays_closed_until_its_shown_again(self):
        self.paper()
        self.do('const p = panel("document"); clickPanel(p, p.bits.close); pass(1100);')
        self.assertEqual(self.up(), ["document"])               # not the window that's being used
        self.do('const p = panel("document"); use(p); clickPanel(p, p.bits.close); pass(3000);')
        self.assertEqual(self.up(), [])
        self.assertEqual(self.file("state/document_closed.json"), {"key": self.KEY})
        newer = "ab" * 16 + ":2:1700000009.5"
        self.paper(key=newer)
        self.assertEqual(self.up(), ["document"])
        last = "cd" * 16 + ":1:1700000010.5"  # another goes up just as this one's closed: it's this one that was
        self.do(f"""const d = read("state/document.json"); put("state/document.json", {{ ...d, key: "{last}" }});
            const p = panel("document"); use(p); clickPanel(p, p.bits.close);""")
        self.assertEqual(self.file("state/document_closed.json"), {"key": newer})
        self.do("pass(1100);")
        self.assertEqual(self.do('return panel("document").shows.key;'), last)

    def test_one_closed_stays_closed_when_the_orb_starts_again(self):
        Orb.setUp(self)
        self.do(f'put("state/document_closed.json", {{ key: "{self.KEY}" }}); beat(); start(); pass(50);')
        self.paper()
        self.assertEqual(self.up(), [])

    def test_copying_whats_picked_or_all_of_it(self):
        self.paper()
        self.do("""const p = panel("document"); clickPanel(p, p.bits.copy); use(p); clickPanel(p, p.bits.copy);
            p.picked = "socks"; clickPanel(p, p.bits.copy);""")
        self.assertEqual(self.do("return copied;"), ["Take socks.\nFrom a job. Updated 9:00 AM", "socks"])

    def test_a_key_counts_as_using_it_wherever_the_pointer_is(self):
        self.paper()
        self.chat()
        self.do("""const p = panel("conversation"); pointer.x = pointer.y = 0; type(p, "Hello"); clickPanel(p, p.bits.send); pass(1);""")
        self.assertEqual(self.typed(), [])                      # no pointer on it and no key pressed: nobody did that
        self.do('key(panel("conversation"), "Enter"); pass(1);')
        self.assertEqual([t["text"] for t in self.typed()], ["Hello"])
        self.do('const p = panel("document"); key(p, "Tab"); pass(2000); clickPanel(p, p.bits.close); pass(1100);')
        self.assertEqual(self.up(), ["document", "conversation"])                  # that key was a while ago
        self.do('const p = panel("document"); key(p, " "); clickPanel(p, p.bits.close); pass(1100);')
        self.assertEqual(self.up(), ["conversation"])

    def test_that_is_the_one_last_used(self):
        for use in ("use(p);", 'key(p, "Tab");'):
            with self.subTest(use):
                Orb.setUp(self)
                self.do('beat(); put("state/voice_state", "idle"); start(); pass(50);')
                self.paper()
                self.chat()
                self.do('const p = panel("document"); ' + use)
                self.tell("bigger")
                self.assertEqual(self.do('return panel("document").root.style.fontSize;'), "16px")

    def test_the_usual_keys(self):
        self.paper()
        self.do("""const p = panel("document"); use(p);
            const press = (key, more = {}) => p.webContents.say("before-input-event", { preventDefault() {} },
              { type: "keyDown", key, meta: true, control: false, alt: false, shift: false, ...more });
            for (const k of ["c", "V", "x", "a", "z", "q", "constructor"]) press(k);
            press("z", { shift: true }); press("c", { meta: false }); press("c", { type: "keyUp" }); press("v", { alt: true });
            press("w"); pass(1100);""")
        self.assertEqual(self.do("return edits;"), ["copy", "paste", "cut", "selectAll", "undo", "redo"])
        self.assertEqual(self.up(), [])

    # ---- the conversation

    def test_the_conversation_opens_and_closes_with_its_button(self):
        self.lines((False, "What's on today?", 1_700_000_000 - 90000), (True, "The dentist at nine.", 1_700_000_000))
        self.assertEqual(self.up(), [])
        self.chat()
        self.assertEqual(self.up(), ["conversation"])
        got = self.words("conversation")
        self.assertRegex(got[0], r"^\w+day, November 1\d$")
        self.assertRegex(got[2], r"^You, \d+:\d\d")
        self.assertRegex(got[6], r"^Juniper, \d+:\d\d")
        self.assertEqual([got[1], *got[3:6], got[7]], ["What's on today?", "Reply", "Today", "The dentist at nine.", "Reply"])
        self.assertTrue(self.do('return panel("conversation").focused && element.focused === panel("conversation").bits.field;'))
        self.do('put("state/voice_state", "thinking"); pass(1100);')
        self.assertEqual(self.do('return panel("conversation").bits.doing.textContent;'), "Thinking")
        self.chat()
        self.assertEqual(self.up(), [])

    def test_a_second_press_while_its_opening_doesnt_close_it(self):
        self.do("""const load = BrowserWindow.prototype.loadURL; let late;
            BrowserWindow.prototype.loadURL = function (url) { late = () => load.call(this, url); return { catch() {} }; };
            const press = () => { point("pointermove", 150, 150);
              window.say("click", { isTrusted: true, target: Object.assign(element(), { dataset: { ask: "chat" } }) }); };
            press(); press(); BrowserWindow.prototype.loadURL = load; late(); pass(1100);""")
        self.assertEqual(self.up(), ["conversation"])

    def test_it_follows_whats_said_unless_they_scrolled_up(self):
        self.lines(*[(True, f"Line {i}", 1_700_000_000 + i) for i in range(5)])
        self.chat()
        self.assertEqual(self.do('return panel("conversation").bits.what.scrollTop;'), 300)
        self.do('panel("conversation").bits.what.scrollTop = 20;')
        self.lines(*[(True, f"Line {i}", 1_700_000_000 + i) for i in range(6)])
        self.assertEqual(self.do('return panel("conversation").bits.what.scrollTop;'), 20)

    # ---- typing in one

    def test_what_is_typed_stays_until_the_assistant_has_it(self):
        self.lines((True, "The dentist at nine.", 1_700_000_000.25))
        self.chat()
        self.do("""const p = panel("conversation");
            clickPanel(p, p.bits.what.all().find((e) => e.textContent === "Reply"));
            type(p, "Move it"); clock.now += 2000; type(p, " Move it to ten "); key(p, "Enter", { shiftKey: true });""")
        self.assertEqual(self.do('return panel("conversation").bits.quote.textContent;'), "Replying to: The dentist at nine.")
        self.assertEqual(self.typed(), [])
        began = self.do("return clock.now / 1000 - 2;")
        self.do('key(panel("conversation"), "Enter"); key(panel("conversation"), "Enter");')
        (one,) = self.typed()
        self.assertEqual((one["text"], one["about"], one["began"]), ("Move it to ten", "1700000000.25", began))
        box = 'const b = panel("conversation").bits; return [b.field.value, b.field.readOnly, b.about.hidden, b.doing.textContent];'
        self.assertEqual(self.do(box), [" Move it to ten ", True, False, ""])
        self.do("files.delete(typedFiles()[0]); pass(200);")    # the assistant took it
        self.assertEqual(self.do(box), ["", False, True, ""])

    def test_what_nobody_takes_is_taken_back_and_said_not_to_be_sent(self):
        self.paper()
        self.do("""const p = panel("document"); use(p); type(p, "Add gloves"); clickPanel(p, p.bits.send); pass(2900);""")
        self.assertEqual([(t["text"], t["about"]) for t in self.typed()], [("Add gloves", f"document:{self.KEY}")])
        self.do("pass(400);")
        self.assertEqual(self.typed(), [])
        self.assertEqual(self.do('const b = panel("document").bits; return [b.field.value, b.field.readOnly];'), ["Add gloves", False])
        self.assertIn("didn't reach it", self.do('return panel("document").bits.doing.textContent;'))
        self.do('const p = panel("document"); clickPanel(p, p.bits.send); files.delete(typedFiles()[0]); pass(200);')
        self.assertEqual(self.do('const b = panel("document").bits; return [b.field.value, b.doing.textContent];'), ["", ""])
        self.do('fs.full = true; const p = panel("document"); type(p, "Hats"); clickPanel(p, p.bits.send); fs.full = false;')
        self.assertIn("didn't reach it", self.do('return panel("document").bits.doing.textContent;'))

    def box(self, which="document"):
        return self.do(f'const p = panel("{which}"); return p && [p.bits.field.value, p.bits.quote.textContent, p.bits.doing.textContent];')

    def test_words_not_sent_are_there_again_in_the_next_one(self):
        self.lines((True, "The dentist at nine.", 1_700_000_000.25))
        self.chat()
        self.do("""const p = panel("conversation"); use(p); type(p, "Move it");
            clickPanel(p, p.bits.what.all().find((e) => e.textContent === "Reply")); clickPanel(p, p.bits.close); pass(1100);""")
        self.assertEqual(self.up(), [])
        self.chat()
        self.assertEqual(self.box("conversation"), ["Move it", "Replying to: The dentist at nine.", ""])
        self.do('const p = panel("conversation"); use(p); type(p, "", true); clickPanel(p, p.bits.close); pass(1100);')
        self.chat()
        self.assertEqual(self.box("conversation")[0], "")
        self.paper()                          # it comes down by itself, and an hour later the words are old
        self.do('type(panel("document"), "Add gloves"); files.delete(`${HOME}/state/document.json`); pass(1100);')
        self.paper()
        self.assertEqual(self.box()[0], "Add gloves")
        self.do("""files.delete(`${HOME}/state/document.json`); pass(1100); clock.now += 3601000; beat();""")
        self.paper()
        self.assertEqual(self.box()[0], "")

    def test_closed_with_words_on_their_way(self):
        """Taken: gone for good. Not taken: back in the box, and said so."""
        self.chat()
        send = """const p = panel("conversation"); use(p); type(p, "Hello", true); clickPanel(p, p.bits.send); clickPanel(p, p.bits.close);
            pass(200);"""
        self.do(send)
        self.assertEqual(len(self.typed()), 1)
        self.do("files.delete(typedFiles()[0]); pass(200);")
        self.chat()
        self.assertEqual(self.box("conversation"), ["", "", ""])
        self.do(send + "pass(4000); beat();")
        self.assertEqual(self.typed(), [])
        self.chat()
        self.assertEqual(self.box("conversation")[0], "Hello")
        self.assertIn("didn't reach it", self.box("conversation")[2])
        self.do(send)                         # and opened again before anyone knew
        self.chat()
        self.assertEqual(self.box("conversation")[0], "")
        self.do('type(panel("conversation"), "And more"); pass(4000);')
        self.assertEqual(self.box("conversation")[0], "Hello\nAnd more")

    def test_an_answer_typed_over_old_words_was_begun_then(self):
        """A question asked in between is answered by it."""
        self.paper()
        self.do("""const p = panel("document"); use(p); type(p, "Old words"); clock.now += 60000; beat(); type(p, "Old words now");
            type(p, "yes", true); clock.now += 1000; clickPanel(p, p.bits.send);""")
        (one,) = self.typed()
        self.assertEqual((one["text"], round(one["ts"] - one["began"], 3)), ("yes", 1))

    def test_one_left_on_its_way_by_the_last_orb_goes(self):
        Orb.setUp(self)
        self.do('put("state/typed/ab12.json", { text: "x", about: "", began: 1, ts: 1 }); beat(); start(); pass(50);')
        self.assertEqual(self.typed(), [])

    def test_nothing_is_sent_from_a_panel_nobody_is_using(self):
        self.paper()
        send = 'const p = panel("document"); type(p, "Add gloves"); clickPanel(p, p.bits.send);'
        self.do(send)
        self.assertEqual(self.typed(), [])
        self.do('use(panel("document")); powerMonitor.say("lock-screen");' + send)
        self.assertEqual(self.typed(), [])
        self.do("""powerMonitor.say("unlock-screen"); const p = panel("document"); type(p, "Add gloves");
            p.inside.say("click", { isTrusted: false, target: p.bits.send });
            ipcMain.say("panel-send", { sender: p.webContents, senderFrame: { url: "orb://app/alert.html" } }, "x", "", 0);
            ipcMain.say("panel-send", { sender: theWindow.webContents, senderFrame: { url: "orb://app/panel.html" } }, "x", "", 0);
            key(p, "Enter", { isComposing: true }); type(p, "   "); key(p, "Enter");""")
        self.assertEqual(self.typed(), [])
        self.do("clock.now += 200000; pass(1100);")             # the assistant stopped
        self.do(send)
        self.assertEqual(self.typed(), [])
        self.assertEqual(self.do('return panel("document").bits.field.placeholder;'), "Juniper isn't running")

    # ---- where they are

    def test_they_keep_clear_of_each_other_and_follow_the_orb(self):
        self.paper()
        self.chat()
        a, b = self.place(), self.place("conversation")
        self.assertEqual(b[0] + b[2], a[0] - 8)
        self.do("""point("pointerdown", 150, 150); pointer.x -= 1000;
            window.say("pointermove", { isTrusted: true, pointerId: 1, buttons: 1, screenX: pointer.x, screenY: pointer.y });
            window.say("pointerup", { isTrusted: true }); pass(1100);""")
        orb = self.do("return theWindow.getBounds();")
        a, b = self.place(), self.place("conversation")
        self.assertEqual((a[0], b[0]), (orb["x"] + 308, orb["x"] + 308 + 448))

    def test_on_a_small_screen_they_never_hide_the_orb_or_each_other(self):
        self.do("Object.assign(area, { width: 800, height: 600 }); theWindow.setBounds({ x: 400, y: 57, width: 300, height: 384 }); theWindow.shown = true;")
        self.paper()
        self.chat()
        self.assertNotEqual(self.place()[:2], self.place("conversation")[:2])
        self.assertTrue(self.do("return theWindow.tops > 0;"))
        for x, y, w, h in (self.place(), self.place("conversation")):
            self.assertTrue(0 <= x <= 800 - w and 25 <= y <= 625 - h)

    def test_never_over_setups_window(self):
        self.paper()
        self.assertTrue(self.do('return panel("document").over !== false;'))
        self.do("""window.say("contextmenu", { isTrusted: true, clientX: 150, clientY: 150, preventDefault() {} });
            menus.at(-1).find((m) => (m.label || "").startsWith("Set it up")).click(); pass(100);""")
        self.assertFalse(self.do('return panel("document").over;'))
        self.assertTrue(self.do("return theWindow.over;"))
        self.chat()
        self.assertFalse(self.do('return panel("conversation").over;'))
        self.do("setupNow().close(); pass(100);")
        self.assertTrue(self.do('return panel("document").over && panel("conversation").over;'))

    def test_moved_by_hand_it_stays_there_and_its_kept(self):
        self.paper()
        x, y, w, h = self.place()
        self.do('const p = panel("document"); drag(p, p.bits.top, 0, 0); pass(1100);')
        self.assertIsNone(self.file("orb/window/panels.json"))  # a click on its top isn't a move
        self.do('const p = panel("document"); drag(p, p.bits.top, -200, 40); pass(1100);')
        self.assertEqual(self.place(), (x - 200, y + 40, w, h))
        self.do('const p = panel("document"); drag(p, p.bits.grip, 60, -1000); pass(1100);')
        self.assertEqual(self.place(), (x - 200, y + 40, w + 60, 240))
        self.assertEqual(self.file("orb/window/panels.json")["document"],
                         {"width": w + 60, "height": 240, "scale": 1, "at": {"x": x - 200, "y": y + 40}})
        self.tell("back")
        self.assertEqual(self.place(), (HERE - 8 - w - 60, 57, w + 60, 240))

    def test_where_it_was_kept(self):
        """Even if the file makes no sense."""
        usual = (HERE - 8 - 440, 57, 440, 560)
        for kept, place in (("[]", usual), ('{"document": 5}', usual),
                            ('{"document": {"width": 500, "height": 300, "at": {"x": 10, "y": 90}}}', (10, 90, 500, 300)),
                            ('{"document": {"width": "wide", "height": -4, "scale": 40, "at": {"x": 1e9, "y": 0}}}',
                             (1000, 25, 440, 240))):
            with self.subTest(kept):
                Orb.setUp(self)               # one that hasn't started yet
                self.do(f"put('orb/window/panels.json', {json.dumps(kept)}); beat(); start(); pass(50);")
                self.paper()
                self.assertEqual(self.place(), place)

    # ---- asked for out loud

    def test_what_is_said_out_loud(self):
        self.tell("show", "conversation")
        self.assertEqual(self.up(), ["conversation"])
        self.assertFalse(self.do('return panel("conversation").focused;'))
        self.paper()
        self.tell("bigger")                   # the last to come up
        self.assertEqual(self.place()[2:], (528, 672))
        self.assertEqual(self.do('return panel("document").root.style.fontSize;'), "16px")
        self.tell("smaller", "conversation")
        self.assertEqual(self.place("conversation")[2:], (323, 442))
        self.tell("close")
        self.assertEqual(self.up(), ["document"])
        self.tell("close", "document")
        self.assertEqual(self.up(), [])
        self.tell("close")                    # nothing there: nothing happens
        self.do('put("state/panel.json", { id: "late", do: "show", which: "conversation", ts: clock.now / 1000 - 20 }); pass(1100);')
        self.assertEqual(self.up(), [])

    def test_the_other_screen(self):
        self.paper()
        before = self.place()
        self.tell("move")
        self.assertEqual(self.place(), before)                  # there's only the one
        self.do("screens.push({ id: 2, workArea: { x: 1440, y: 0, width: 1920, height: 1080 } });")
        self.tell("move")
        self.assertGreaterEqual(self.place()[0], 1440)
        self.tell("move")
        self.assertLess(self.place()[0], 1440)

    def test_one_that_breaks_comes_back(self):
        self.paper()
        self.do('panel("document").webContents.forcefullyCrashRenderer(); pass(1100);')
        self.assertEqual(self.up(), [])
        self.do("beat(); pass(10000);")
        self.assertEqual(self.up(), ["document"])


PICTURE = "0123456789ab" * 2


class Pictures(Beside):
    KEY = "c" * 16

    def pictures(self, key=KEY, n=2, **more):
        """The assistant puts some up."""
        shown = [{"id": f"{i}{PICTURE[1:]}", "title": f"<b>Gutter</b> {i}", "site": "example.com", "width": 800, "height": 600}
                 for i in range(1, n + 1)]
        what = {"key": key, "words": "copper gutters", "at": 1_700_000_000, "folder": "lines/mac/0a/pictures", "shown": shown, **more}
        self.do(f'put("state/pictures.json", {json.dumps(what)}); pass(600);')
        self.do("pass(100);")                 # what's fetched is there by the next time anything happens
        return what

    def drawn(self):
        return self.file("state/pictures_drawn.json")

    def test_they_come_up_beside_the_orb_and_it_says_how_many(self):
        self.pictures()
        self.assertEqual(self.up(), ["pictures"])
        self.assertEqual(self.do('return panel("pictures").bits.title.textContent;'), "Pictures: copper gutters")
        self.assertEqual(self.do('return its(panel("pictures").bits.what, "img").map((i) => i.attributes.src);'),
                         [f"picture/{i}{PICTURE[1:]}.small.jpg" for i in (1, 2)])
        self.assertEqual(self.words("pictures"), ["<b>Gutter</b> 1", "example.com", "Reply", "<b>Gutter</b> 2", "example.com", "Reply"])
        self.assertEqual(self.drawn(), {"key": self.KEY, "drawn": 2})
        self.assertFalse(self.do('return panel("pictures").focused;'))
        self.assertEqual(self.file("orb/window/beat.json")["panels"], ["pictures"])

    def test_one_that_doesnt_come_isnt_counted(self):
        self.do(f'globalThis.broken = "2{PICTURE[1:]}";')
        self.pictures()
        self.assertEqual(self.drawn(), {"key": self.KEY, "drawn": 1})
        self.do(f'globalThis.broken = "{PICTURE[1:]}";')
        self.pictures("d" * 16)
        self.assertEqual(self.drawn()["key"], self.KEY)         # none of these, so nothing is said of them

    def test_a_page_cant_say_more_than_there_are_or_say_it_of_others(self):
        self.do('globalThis.broken = "jpg";')
        self.pictures()
        say = """ipcMain.say("panel-drawn", { sender: panel("pictures").webContents,
                 senderFrame: { url: "orb://app/panel.html" } }, %s);"""
        for wrong in (f'"{self.KEY}", undefined, 3', f'"{self.KEY}", undefined, 0', f'"{self.KEY}", undefined, "2"', '"other", undefined, 1'):
            self.do(say % wrong)
            self.assertIsNone(self.drawn(), wrong)
        self.do('powerMonitor.say("lock-screen");' + say % f'"{self.KEY}", undefined, 2')
        self.assertIsNone(self.drawn())

    def test_bigger_and_what_a_reply_is_about(self):
        self.pictures()
        box = 'const p = panel("pictures"); '
        self.assertEqual(self.do(box + "return p.bits.field.dataset.about;"), f"pictures:{self.KEY}")
        self.do(box + 'clickPanel(p, its(p.bits.what, "button").find((b) => b.className === "open"));')
        self.assertEqual(self.do(box + 'return its(p.bits.what, "img").map((i) => i.attributes.src);'), [f"picture/1{PICTURE[1:]}.jpg"])
        self.do(box + 'clickPanel(p, its(p.bits.what, "button").find((b) => b.textContent === "All of them"));')
        self.assertEqual(self.do(box + 'return its(p.bits.what, "img").length;'), 2)
        self.do(box + """use(p); clickPanel(p, its(p.bits.what, "button").filter((b) => b.textContent === "Reply")[1]);
                         type(p, "Where's this one from?"); key(p, "Enter"); pass(50);""")
        self.assertEqual(self.do(box + "return p.bits.quote.textContent;"), "About picture 2: <b>Gutter</b> 2")
        self.assertEqual([(t["text"], t["about"]) for t in self.typed()], [("Where's this one from?", f"pictures:{self.KEY}:2")])
        self.do("files.delete([...files.keys()].find((f) => f.includes('/typed/'))); pass(200);")
        self.assertEqual(self.do(box + "return [p.bits.field.value, p.bits.field.dataset.about, p.bits.about.hidden];"),
                         ["", f"pictures:{self.KEY}", True])

    def test_words_already_begun_stay_about_the_ones_they_were_about(self):
        box = 'const p = panel("pictures"); '
        now = box + "return [p.bits.field.value, p.bits.field.dataset.about, p.bits.about.hidden ? '' : p.bits.quote.textContent];"
        self.pictures()
        self.do(box + '''use(p); clickPanel(p, its(p.bits.what, "button").filter((b) => b.textContent === "Reply")[1]);
                         type(p, "Where was this?");''')
        self.pictures("d" * 16)               # somebody else asked for others
        self.assertEqual(self.do(now), ["Where was this?", f"pictures:{self.KEY}:2",
                                        "From the pictures before these, picture 2: <b>Gutter</b> 2"])
        self.pictures("e" * 16)
        self.assertEqual(self.do(now)[2], "From the pictures before these, picture 2: <b>Gutter</b> 2")
        self.do(box + "clickPanel(p, p.bits.drop);")
        self.assertEqual(self.do(now), ["Where was this?", f"pictures:{'e' * 16}", ""])
        self.pictures("f" * 16)
        self.assertEqual(self.do(now)[1:], [f"pictures:{'e' * 16}", "About the pictures before these"])
        self.do(box + 'type(p, "");')
        self.pictures("a" * 16)
        self.assertEqual(self.do(now), ["", f"pictures:{'a' * 16}", ""])

    def test_the_same_for_a_document_but_not_for_a_new_version_of_it(self):
        box = 'const p = panel("document"); '
        one, two = "1" * 32, "2" * 32
        now = box + "return [p.bits.field.dataset.about, p.bits.about.hidden ? '' : p.bits.quote.textContent];"
        self.paper(f"{one}:1:5.0")
        self.do(box + 'use(p); type(p, "Add gloves");')
        self.paper(f"{one}:2:6.0")
        self.assertEqual(self.do(now), [f"document:{one}:2:6.0", ""])
        self.paper(f"{two}:1:7.0")
        self.assertEqual(self.do(now), [f"document:{one}:2:6.0", "About the document before this one"])

    def test_closed_they_stay_closed_until_theyre_asked_for(self):
        self.pictures()
        self.do('const p = panel("pictures"); use(p); clickPanel(p, p.bits.close); pass(1100);')
        self.assertEqual(self.up(), [])
        self.assertEqual(self.file("state/pictures_closed.json"), {"key": self.KEY})
        self.tell("show", "pictures")
        self.assertEqual(self.up(), ["pictures"])
        self.assertIsNone(self.file("state/pictures_closed.json"))
        self.tell("close", "pictures")
        self.pictures("d" * 16)               # others come up by themselves
        self.assertEqual(self.up(), ["pictures"])
        self.do("beat(); pass(1100); files.delete(`${HOME}/state/pictures.json`); pass(1100);")
        self.assertEqual(self.up(), [])       # taken down by the assistant

    def test_a_day_old_or_nonsense_shows_nothing(self):
        for more in ({"at": 1_700_000_000 - 86500}, {"at": "now"}, {"key": "../x"}, {"folder": "../../secrets"}, {"folder": "/etc"},
                     {"folder": "lines/../../x"}, {"shown": [{"id": "../../../x"}]}, {"shown": []}, {"shown": "all"}):
            with self.subTest(more):
                self.pictures(**more)
                self.assertEqual(self.up(), [])

    def fetched(self, path, method="GET"):
        """What the page gets for that address: its status, what it is, how it starts."""
        self.do(f"""globalThis.got = null; served({{ method: "{method}", url: "orb://app/{path}" }}).then((r) => {{
                    got = [r.status, r.headers["content-type"] || "", r.body ? [...r.body].slice(0, 3) : []]; }});""")
        return self.do("return got;")

    def test_a_page_is_given_only_what_is_up(self):
        here = "`${HOME}/lines/mac/0a/pictures/%s`"
        jpeg = "Uint8Array.from([255, 216, 255, 1, 2])"
        for name in ("1", "2", "3"):
            self.do(f"files.set({here % (name + PICTURE[1:] + '.jpg')}, {jpeg});")
        self.do(f"files.set({here % ('1' + PICTURE[1:] + '.small.jpg')}, {jpeg});")
        one = f"picture/1{PICTURE[1:]}"
        self.assertEqual(self.fetched(f"{one}.jpg")[0], 404)     # none are up yet
        self.pictures()
        good = [200, "image/jpeg", [255, 216, 255]]
        self.assertEqual(self.fetched(f"{one}.jpg"), good)
        self.assertEqual(self.fetched(f"{one}.small.jpg"), good)
        self.assertEqual(self.fetched(f"picture/2{PICTURE[1:]}.small.jpg"), good)       # it was small already
        for no in (f"picture/3{PICTURE[1:]}.jpg", f"{one}.json", f"picture/../{one}.jpg", "picture/", "state.js", "tray.js",
                   "trayTemplate.png", "built.json"):
            self.assertEqual(self.fetched(no)[0], 404, no)
        self.assertEqual(self.fetched(f"{one}.jpg", "POST")[0], 404)
        page = self.fetched("panel.html") if self.do("files.set('/orb/panel.html', 'x'); return true;") else None
        self.assertEqual(page[0], 200)

    def test_never_a_link_or_something_else_or_from_outside(self):
        path = f"picture/1{PICTURE[1:]}.jpg"
        full = f"`${{HOME}}/lines/mac/0a/{path.replace('picture/', 'pictures/')}`"
        self.pictures()
        self.do(f"files.set({full}, Uint8Array.from([137, 80, 78, 71]));")
        self.assertEqual(self.fetched(path)[0], 404)             # not a JPEG
        self.do(f"files.set({full}, Object.assign(Uint8Array.from([255, 216, 255]), {{ size: 21 * 1024 * 1024 }}));")
        self.assertEqual(self.fetched(path)[0], 404)             # far bigger than any it keeps
        self.do(f"files.set({full}, Uint8Array.from([255, 216, 255]));")
        self.assertEqual(self.fetched(path)[0], 200)
        self.do(f"links.set({full}, '/etc/x');")
        self.assertEqual(self.fetched(path)[0], 404)
        self.do(f"links.clear(); links.set(`${{HOME}}/lines/mac/0a/pictures`, '/Volumes/other');")
        self.assertEqual(self.fetched(path)[0], 404)

    def test_what_the_assistant_really_leaves(self):
        """orb_controls.py's file, read by the orb's own reader, and the orb's answer by it."""
        home = private_logs.HOME
        self.addCleanup(shutil.rmtree, signals.folder(), True)
        them = [{"id": PICTURE, "title": "A gutter", "site": "example.com", "width": 8, "height": 6, "at": 1.0}]
        with self.assertRaises(TimeoutError), mock.patch.object(json_state, "write", wraps=json_state.write) as wrote:
            asyncio.run(orb_controls.show_pictures(them, "gutters", wait_s=0.01))
        left = json.loads(json.dumps(wrote.call_args.args[1]))
        self.assertTrue((home / left["folder"]).is_relative_to(home))
        got = self.do(f'put("state/pictures.json", {json.dumps({**left, "at": 1_700_000_000})}); return state().pictures(HOME, clock.now / 1000);')
        self.assertEqual((got["key"], got["words"], got["folder"], got["closed"]), (left["key"], "gutters", left["folder"], False))
        self.assertEqual(got["shown"], [{"id": PICTURE, "title": "A gutter", "site": "example.com"}])
        self.assertIn(f"PICTURES_KEPT_S = {orb_controls.PICTURES_KEPT_S};", FILES["state.js"])


class PlanMeters(Beside):
    def use_of(self, five=0.42, week=0.93, at=1_700_000_000, resets=1_700_003_600):
        self.do(f"""put("state/plan_use.json", {{ five_hour: {{ utilization: {five}, resets_at: {resets} }},
                    seven_day: {{ utilization: {week}, resets_at: 1700200000 }}, at: {at} }}); beat(); pass(1100);""")

    def test_only_when_asked_for_and_only_when_theres_one(self):
        self.tell("show", "usage")
        self.assertEqual(self.up(), [])       # the owner never switched showing them on, so there's no file
        self.use_of()
        self.assertEqual(self.up(), [])
        self.tell("show", "usage")
        self.assertEqual(self.up(), ["usage"])
        said = self.words("usage")
        self.assertEqual(said[:2], ["Five hours", "42% used"])
        self.assertRegex(said[2], r"^Starts again \d+:\d\d")
        self.assertEqual(said[3:5], ["This week", "93% used"])
        self.assertRegex(said[5], r"^Starts again \w+day, \d+:\d\d")
        self.assertRegex(said[6], r"^As of \d+:\d\d")
        self.assertEqual(self.do('return its(panel("usage").bits.what, "progress").map((b) => [b.value, b.className || ""]);'),
                         [[42, ""], [93, "full"]])
        self.assertEqual(self.do('return panel("usage").root.dataset.which;'), "usage")
        self.tell("close", "usage")
        self.assertEqual(self.up(), [])

    def test_past_its_reset_its_empty_and_an_old_one_says_so(self):
        self.use_of(resets=1_700_000_000 - 5, at=1_700_000_000 - usage_meters.STALE_S - 5)
        self.tell("show", "usage")
        said = self.words("usage")
        self.assertEqual(said[:3], ["Five hours", "0% used", "Nothing used yet"])
        self.assertRegex(said[-1], r"It hasn't been read since\.$")
        self.assertIn(f"METERS_OLD_S = {usage_meters.STALE_S};", FILES["state.js"])
        self.do("files.delete(`${HOME}/state/plan_use.json`); pass(1100);")
        self.assertEqual(self.up(), [])       # switched off

    def test_what_the_assistant_really_leaves(self):
        self.addCleanup(shutil.rmtree, signals.folder(), True)
        with mock.patch.object(signals, "_plan", {}):
            signals.set_plan_use("five_hour", 0.25, 1_700_003_600, 1_700_000_000)
            signals.set_plan_use("seven_day", 0.5, None, 1_700_000_000)
        left = (signals.folder() / "plan_use.json").read_text()
        got = self.do(f'put("state/plan_use.json", {json.dumps(left)}); return state().plan(HOME, clock.now / 1000);')
        self.assertEqual(got, {"meters": [{"name": "Five hours", "used": 25, "resets": 1_700_003_600},
                                          {"name": "This week", "used": 50, "resets": 0}], "at": 1_700_000_000, "old": False})
        for wrong in ('"x"', "{}", '{"five_hour": 5, "at": 1}', '{"five_hour": {"utilization": "all"}, "at": 1}',
                      '{"five_hour": {"utilization": 0.5}}'):
            self.assertIsNone(self.do(f"put('state/plan_use.json', {json.dumps(wrong)}); return state().plan(HOME);"), wrong)


class HowItLooks(Beside):
    def set(self, **parts):
        """Said out loud, or picked in setup: it's in the file."""
        self.do(f'put("orb/looks.json", {json.dumps({**looks.USUAL, **parts})}); pass(600);')

    def orb(self):
        b = self.do("return theWindow.getBounds();")
        return b["x"], b["y"], b["width"], b["height"]

    def middle(self):
        x, y, wide, _ = self.orb()
        return x + wide / 2, y + wide / 2

    def open(self):
        self.tell("show", "looks")
        self.do('use(panel("looks"));')

    def saved(self):
        return self.file("orb/looks.json")

    def test_the_two_lists_agree(self):
        got = self.do("const s = state(); return [s.USUAL, s.LIMITS];")
        self.assertEqual(got, [looks.USUAL, {k: list(v) for k, v in looks.LIMITS.items()}])
        self.assertIn("const COLORS = { " + ", ".join(f"{k}: {v}" for k, v in looks.COLORS.items()) + " };", FILES["looks.js"])
        self.assertIn(f"const BLUE = {looks.USUAL['color']};", FILES["face.js"])
        for part, (low, high) in looks.LIMITS.items():
            self.assertRegex(FILES["looks.html"], rf'<input id="{part}" type="range" min="{low}" max="{high}" data-look="{part}">')
        with mock.patch.object(looks, "now", return_value=dict(looks.USUAL)):
            looks.save(color=140, size=125)   # and what it really leaves is what the orb reads
        self.addCleanup(shutil.rmtree, private_logs.HOME / "orb", True)
        left = (private_logs.HOME / "orb" / "looks.json").read_text()
        self.assertEqual(self.do(f'put("orb/looks.json", {json.dumps(left)}); return state().looks(HOME);'),
                         {**looks.USUAL, "color": 140, "size": 125})

    def test_what_doesnt_fit_is_made_to(self):
        for wrong, right in (({"color": 45, "size": 1000, "clear": 100, "speed": 0}, {"color": 90, "size": 160, "clear": 70, "speed": 25}),
                             ({"color": "red", "size": None, "clear": [], "speed": {}}, looks.USUAL), ([], looks.USUAL)):
            self.assertEqual(self.do(f'put("orb/looks.json", {json.dumps(wrong)}); return state().looks(HOME);'), right)

    def test_changed_out_loud_it_shows_and_keeps_its_place(self):
        middle = self.middle()
        self.set(color=140, clear=40, speed=150, size=80)
        self.assertEqual(self.do("return told.at(-1).looks;"), {"color": 140, "clear": 40, "speed": 150})
        self.assertEqual(self.orb()[2:], (240, 324))
        self.assertEqual(self.middle(), middle)
        self.set(size=160)                    # there's no room for all of it there
        x, y, wide, high = self.orb()
        self.assertEqual((wide, high, x + wide <= 1440, y >= 25), (480, 564, True, True))
        self.assertEqual(self.file("orb/window/place.json"), {"x": x, "y": y})
        self.set()
        self.assertEqual((self.orb()[2:], self.middle()), ((300, 384), middle))        # exactly where it was

    def test_the_pointer_takes_hold_of_all_of_it(self):
        self.set(size=160)
        self.do("""parts.orb.getBoundingClientRect = () => ({ left: 240 - 139, top: 240 - 139, width: 278, height: 278 });
                   point("pointerdown", 240 + 130, 240); pass(250);""")
        self.assertTrue(self.file("state/talk.json")["down"])

    def test_it_opens_at_the_size_it_was(self):
        Orb.setUp(self)
        self.do(f'put("orb/looks.json", {json.dumps({**looks.USUAL, "size": 80})}); beat(); start(); pass(50);')
        self.assertEqual(self.orb(), (1440 - 240 - 32, 57, 240, 324))

    def test_a_slider_shows_as_it_moves_and_is_kept_when_its_let_go(self):
        self.open()
        self.assertEqual(self.up(), ["looks"])
        where = self.place("looks")
        self.do('const p = panel("looks"); for (const s of [110, 125, 150]) slide(p, "size", s);')
        self.assertEqual(self.orb()[2:], (450, 534))
        self.assertIsNone(self.saved())
        self.assertEqual(self.place("looks"), where)            # not pulled out from under the pointer
        self.assertEqual(self.do('return panel("looks").bits["size-is"].textContent;'), "150%")
        self.do("Object.assign(pointer, { x: 3, y: 3 }); pass(3000); slide(panel('looks'), 'size', 130); letSlide(panel('looks'), 'size'); pass(1100);")
        self.assertEqual(self.saved(), {**looks.USUAL, "size": 130})
        orb, (x, _, wide, _) = self.orb(), self.place("looks")
        self.assertTrue(x + wide <= orb[0] or x >= orb[0] + orb[2])              # and then it's clear of it
        self.do('use(panel("looks")); slide(panel("looks"), "color", 270); letSlide(panel("looks"), "color", "pointerup"); pass(600);')
        self.assertEqual(self.saved()["color"], 270)
        self.assertEqual(self.do('return panel("looks").bits["color-is"].textContent;'), "violet")

    def test_let_go_where_it_began_is_still_let_go(self):
        self.open()
        self.do('const p = panel("looks"); slide(p, "clear", 40); slide(p, "clear", 0); letSlide(p, "clear", "pointerup"); pass(100);')
        self.set(clear=20)                    # so what's said out loud counts again
        self.assertEqual(self.do("return told.at(-1).looks.clear;"), 20)

    def test_putting_it_back(self):
        self.set(color=140)
        self.open()
        orb = self.orb()
        can = 'const { back, usual } = panel("looks").bits; return [!back.disabled, !usual.disabled];'
        self.assertEqual(self.do(can), [False, True])
        self.do('const p = panel("looks"); slide(p, "size", 160); letSlide(p, "size"); slide(p, "color", 300); letSlide(p, "color"); pass(600);')
        self.assertEqual(self.do(can), [True, True])
        self.do('use(panel("looks")); clickPanel(panel("looks"), panel("looks").bits.back); pass(600);')
        self.assertEqual(self.saved(), {**looks.USUAL, "color": 140})
        self.assertEqual(self.orb(), orb)
        self.assertEqual(self.do('return panel("looks").bits.color.value;'), "140")
        self.do('use(panel("looks")); clickPanel(panel("looks"), panel("looks").bits.usual); pass(600);')
        self.assertEqual(self.saved(), looks.USUAL)
        self.assertEqual(self.do(can), [True, False])

    def test_one_that_cant_be_kept_goes_back_and_says_so(self):
        self.open()
        self.do('fs.full = true; const p = panel("looks"); slide(p, "size", 140); letSlide(p, "size"); pass(600);')
        self.assertEqual(self.orb()[2], 300)
        self.assertIn("couldn't be saved", self.do('return panel("looks").bits.trouble.textContent;'))
        self.do('fs.full = false; use(panel("looks")); slide(panel("looks"), "size", 140); letSlide(panel("looks"), "size"); pass(600);')
        self.assertEqual(self.do('return [theWindow.getBounds().width, panel("looks").bits.trouble.hidden];'), [420, True])

    def test_only_from_its_own_page_while_its_used(self):
        self.open()
        say = """const p = panel("looks"); ipcMain.say("looks-set", { sender: p.webContents,
                 senderFrame: { url: "orb://app/%s" } }, %s); pass(600);"""
        self.do(say % ("panel.html", '"color", 100, true'))
        self.do(say % ("looks.html", '"mood", 100, true'))
        self.do(say % ("looks.html", '"color", "100", true'))
        self.do("Object.assign(pointer, { x: 3, y: 3 }); pass(3000);" + say % ("looks.html", '"color", 100, true'))
        self.do('use(panel("looks")); powerMonitor.say("lock-screen");' + say % ("looks.html", '"color", 100, true'))
        self.do("""powerMonitor.say("unlock-screen"); const p = panel("looks"); use(p); p.bits.color.value = "100";
                   p.inside.say("input", { isTrusted: false, target: p.bits.color }); pass(600);""")
        self.assertIsNone(self.saved())

    def test_the_menu_opens_it_and_the_words(self):
        self.do('point("contextmenu", 150, 150); menus.at(-1).find((m) => m.label === "How the orb looks...").click(); pass(100);')
        self.assertEqual(self.up(), ["looks"])
        self.assertTrue(self.do('return panel("looks").focused;'))
        self.do("files.delete(`${HOME}/upkeep/beats/program.json`); pass(1100);")
        self.assertIn("gray while Juniper isn't running", self.do('return panel("looks").bits.trouble.textContent;'))
        self.assertNotIn("innerHTML", FILES["looks.js"])


class TheMenuBar(Beside):
    def bar(self):
        return self.do("return [trays[0].title, trays[0].tip.split('\\n')];")

    def items(self):
        return self.do('trays[0].say("click"); return trays[0].menu.filter((m) => m.label).map((m) => [m.label, m.enabled ?? true]);')

    def test_it_counts_what_is_worked_on_and_unread(self):
        self.do("beat(); pass(600);")
        self.assertEqual(self.bar(), ["", ["Juniper", "Nothing being worked on"]])
        self.do("""put("state/jobs.json", { items: [{ status: "running", description: "Secret quotes" }, { status: "running" },
                   { status: "waiting" }, { status: "paused" }, { status: "done" }] }); put("state/unread.json", { n: 1 }); pass(600);""")
        title, tip = self.bar()
        self.assertEqual([re.sub(r"[^\d]", "", part) for part in title.split()], ["2", "1"])
        self.assertEqual(tip, ["Juniper", "Working on 2 jobs", "1 job waiting", "1 job paused", "1 unread message"])
        self.assertNotIn("Secret", json.dumps(self.items()))    # whoever walks past sees it
        before = self.do("return trays[0].titles;")
        self.do("beat(); pass(5000);")
        self.assertEqual(self.do("return trays[0].titles;"), before)             # nothing new, nothing said
        self.do('put("state/unread.json", { n: 250 }); put("state/jobs.json", {}); pass(600);')
        self.assertIn("99+", self.bar()[0])
        self.do("files.delete(`${HOME}/upkeep/beats/program.json`); pass(1000);")
        self.assertEqual(self.bar(), ["", ["Juniper", "Juniper isn't running"]])

    def test_what_the_assistant_really_leaves(self):
        self.addCleanup(shutil.rmtree, signals.folder(), True)
        signals.set_unread(3)
        signals.set_jobs([{"id": "a", "description": "x", "status": "running"}])
        for name in ("unread", "jobs"):
            self.do(f'put("state/{name}.json", {json.dumps((signals.folder() / f"{name}.json").read_text())});')
        self.assertEqual(self.do("beat(); return state().counts(HOME, clock.now / 1000);"),
                         {"working": 1, "waiting": 0, "paused": 0, "unread": 3})

    def test_its_menu_is_the_orbs_as_it_is_right_then(self):
        self.do('put("state/controls.json", { voice: true, stop: true }); pass(600);')
        said = self.items()
        self.assertEqual(said[:5], [["Juniper", False], ["Nothing being worked on", False], ["Stop", True], ["Replay", False], ["Mute", True]])
        self.assertNotIn("Show the pictures", [label for label, _ in said])
        self.assertNotIn("Show the plan meters", [label for label, _ in said])
        self.do(f"""put("state/pictures.json", {{ key: "{'c' * 16}", words: "x", at: clock.now / 1000, folder: "lines/mac",
                    shown: [{{ id: "{PICTURE}" }}] }}); put("state/plan_use.json", {{ five_hour: {{ utilization: 0.5 }}, at: clock.now / 1000 }}); pass(600);""")
        labels = [label for label, _ in self.items()]
        self.assertIn("Claude plan: five hours 50%", labels)
        self.assertIn("Hide the pictures", labels)
        self.do("""const click = (label) => { trays[0].say("right-click"); trays[0].menu.find((m) => m.label === label).click(); pass(1100); };
                   click("Hide the pictures"); click("Show the plan meters"); click("Show the conversation"); click("Stop");""")
        self.assertEqual(sorted(self.up()), ["conversation", "usage"])
        self.assertEqual(self.file("state/ask.json")["what"], "stop")
        self.do('trays[0].say("click"); trays[0].menu.find((m) => m.label === "Show the pictures").click(); pass(1100);')
        self.assertIn("pictures", self.up())

    def test_without_its_icon_the_orb_still_works(self):
        Orb.setUp(self)
        self.do('globalThis.noIcon = true; beat(); start(); pass(600);')
        self.assertEqual(self.do("return [trays.length, told.length > 0];"), [0, True])
        self.assertIn("menu bar's icon", self.do("return files.get(`${HOME}/orb/window/orb.log`);"))


class Alerts(Orb):
    A, B = "a" * 12, "b" * 12

    def setUp(self):
        super().setUp()
        self.do('beat(); put("state/voice_state", "idle"); start(); pass(50);')

    def leave(self, entry=A, go="g1", **more):
        what = {"id": entry, "go": go, "at": 1_700_000_000, "title": "Something needs you", "text": "The sign-in ran out.",
                "tag": "", "security": False, "gentle": False, **more}
        self.do(f'put("orb/alerts/{entry}.json", {json.dumps(what)});')

    def cards(self):
        return self.do("const c = cardsNow(); return c && c.list.all().map((e) => e.textContent).filter((t) => t);")

    def note(self, end, entry=A):
        return self.do(f"return files.get(`${{HOME}}/orb/alerts/{entry}.{end}`) ?? null;")

    def test_it_shows_one_and_says_so(self):
        self.leave()
        self.do("pass(900);")
        self.assertEqual(self.cards()[:2], ["Something needs you", "The sign-in ran out."])
        self.assertEqual(self.note("shown"), "g1")
        self.assertEqual(self.do("return told.at(-1).mood;"), "alert")
        b = self.do("return cardsNow().bounds;")
        self.assertEqual((b["x"], b["y"], b["width"], b["height"]), (HERE - 300 - 8, 25 + 32, 300, 100))
        self.leave(go="g2")                   # shown again, a reminder that comes back
        self.do("pass(900);")
        self.assertEqual(self.note("shown"), "g2")
        self.assertEqual(self.do("return theCards.length;"), 1)

    def test_closing_it(self):
        self.leave()
        self.leave(self.B, "g2", at=1_700_000_001, title="Newer")
        self.do("pass(900);")
        self.assertEqual(self.cards()[:2], ["Close all", "Newer"])
        self.do('clickCard("Close"); pass(300);')
        self.assertEqual((self.note("closed", self.B), self.note("closed")), ("g2", None))
        self.assertNotIn("Newer", self.cards())
        self.do('clickCard("Close"); pass(300);')
        self.assertEqual(self.note("closed"), "g1")
        self.assertIsNone(self.cards())
        self.assertEqual(self.do("return told.at(-1).mood;"), "idle")

    def test_close_all(self):
        self.leave()
        self.leave(self.B, "g2")
        self.do('pass(900); clickCard("Close all");')
        self.assertEqual((self.note("closed", self.B), self.note("closed")), ("g2", "g1"))

    def test_closing_holds_when_it_cant_be_saved(self):
        self.leave()
        self.do('pass(900); fs.full = true; clickCard("Close"); pass(3000);')
        self.assertIsNone(self.cards())
        self.do("fs.full = false; pass(3000);")
        self.assertIsNone(self.cards())
        self.leave(go="g9")                   # but one shown again is
        self.do("pass(900);")
        self.assertIsNotNone(self.cards())

    def test_only_a_real_click_in_its_own_window(self):
        self.leave()
        self.do("""pass(900); clickCard("Close", {isTrusted: false}); clickCard("Close", {at: {x: 2, y: 2}});
                   Object.assign(pointer, cardsNow().bounds);
                   say("alert-close", [ID]); ipcMain.say("alert-close", {sender: cardsNow().webContents, senderFrame: {url: FRAME}}, [ID]);
                   const from = {sender: cardsNow().webContents, senderFrame: {url: "orb://app/alert.html"}};
                   ipcMain.say("alert-close", from, "x"); ipcMain.say("alert-close", from, ["../../place", 7, null]);
                   """.replace("ID", f'"{self.A}"'))
        self.assertIsNone(self.note("closed"))
        self.assertFalse(self.do("return [...files.keys()].some((f) => f.includes('.closed'));"))

    def test_one_that_isnt_drawn_isnt_said_to_be(self):
        for n in range(6):
            self.leave(f"{n}" * 12, f"g{n}", at=1_700_000_000 - n)
        self.do("pass(900);")
        self.assertEqual(self.note("shown", "0" * 12), "g0")
        self.assertIsNone(self.note("shown", "5" * 12))         # too far down to be seen
        self.assertEqual(self.do("return cardsNow().bounds.height;"), 420)

    def test_nothing_shows_while_its_locked(self):
        self.do('powerMonitor.say("lock-screen");')
        self.leave()
        self.do("pass(2000);")
        self.assertIsNone(self.cards())
        self.do('beat(); powerMonitor.say("unlock-screen"); pass(900);')
        self.assertIsNotNone(self.cards())

    def test_a_gentle_one_doesnt_turn_it_red_and_a_security_one_says_it_stays(self):
        self.leave(gentle=True)
        self.do("pass(900);")
        self.assertEqual(self.do("return told.at(-1).mood;"), "idle")
        self.assertTrue(self.do("return cardsNow().list.children[0].classes.has('gentle');"))
        self.leave(go="g2", security=True)
        self.do("pass(900);")
        self.assertTrue(any("doesn't clear it" in t for t in self.cards()))
        self.do('put("state/voice_state", "thinking"); pass(300);')
        self.assertEqual(self.do("return told.at(-1).mood;"), "thinking")       # what it's doing comes first

    def test_nonsense_is_left_out(self):
        self.do("""put("orb/alerts/abc.json", {}); put("orb/alerts/cccccccccccc.json", "{");
                   put("orb/alerts/dddddddddddd.json", {id: "x", go: "g", at: "now", title: "x", text: "y"});
                   put("orb/alerts/eeeeeeeeeeee.json", {go: "g", at: T0, title: {}, text: "y"}); pass(2000);""")
        self.assertIsNone(self.cards())
        self.leave(title="<b>x</b>", text="z" * 5000)
        self.do("pass(900);")
        self.assertEqual(self.cards()[0], "<b>x</b>")
        self.assertEqual(len(self.cards()[1]), 1000)
        self.assertNotIn("innerHTML", FILES["alert.js"])

    def test_its_window_breaking_is_tried_again_in_a_while(self):
        self.leave()
        self.do('pass(900); cardsNow().webContents.say("render-process-gone", {}, {reason: "crashed"}); pass(5000);')
        self.assertIsNone(self.cards())
        self.do("beat(); pass(6500);")
        self.assertIsNotNone(self.cards())
        self.do('cardsNow().say("unresponsive"); pass(1000);')
        self.assertIsNone(self.cards())

    def test_it_stays_beside_the_orb_and_on_the_screen(self):
        self.leave()
        self.do("pass(900);")
        self.do('point("pointerdown", 150, 150); point("pointermove", -900, 700); point("pointerup", -900, 700);')
        orb, b = self.do("return [theWindow.bounds, cardsNow().bounds];")
        self.assertEqual(b["x"], orb["x"] + 300 + 8)            # no room on the left any more
        self.assertLessEqual(b["y"] + b["height"], 25 + 875)
        self.do('theWindow.say("closed");')
        self.assertIsNone(self.cards())       # or the orb would never quit

    def test_what_the_assistant_really_leaves(self):
        """The two sides agree on every name and shape."""
        folder = private_logs.HOME / "orb" / "alerts"
        self.addCleanup(shutil.rmtree, private_logs.HOME / "orb", ignore_errors=True)
        entry, go = orb_controls.leave_alert("Ready", "It's done.", entry=self.A, security=True)
        self.do(f'put("orb/alerts/{entry}.json", {json.dumps((folder / f"{entry}.json").read_text())}); pass(900);')
        self.assertEqual(self.cards()[:2], ["Ready", "It's done."])
        self.assertEqual(self.note("shown"), go)
        window = private_logs.owner_only(private_logs.HOME / "orb" / "window")
        (window / "beat.json").write_text(self.do('return files.get(`${HOME}/orb/window/beat.json`);'))
        with mock.patch.object(orb_controls, "_there", return_value=True):
            self.assertTrue(orb_controls.can_be_seen(self.do("return clock.now / 1000;")))
        asks = orb_controls.Asks()
        private_logs.owner_only(signals.folder())
        self.addCleanup((signals.folder() / "ask.json").unlink, missing_ok=True)
        self.do('put("state/controls.json", {voice: true}); pass(300);')
        self.do(f"clock.now = {time.time() * 1000}; beat();")
        self.do('point("click", 100, 280, {target: {closest: () => ({dataset: {ask: "mute"}, disabled: false})}});')
        (signals.folder() / "ask.json").write_text(self.do('return files.get(`${HOME}/state/ask.json`);'))
        self.assertEqual(asks.next(), "mute")


class TheInstall(Orb):
    """The card that says how far the install is, and its two buttons."""
    ASKED = "return spawned.map((s) => [s[0], s[1], s[2].cwd, s[2].detached]);"

    def setUp(self):
        super().setUp()
        self.do("start(); pass(50);")

    def leave(self, state="working", **more):
        put = {"go": "g1", "what": "install", "state": state, "at": 0, "pid": 77, "title": "Installing the assistant",
               "steps": [{"name": "Python", "state": "done"}, {"name": "The orb", "state": "now"}], "words": "0.4 GB so far",
               "ask": "", "trouble": "", "type": "", "amount": 0.25, **more}
        self.do(f'put("orb/install.json", {{...{json.dumps(put)}, at: {more.get("at", "clock.now / 1000")}}}); pass(300);')

    def set_up(self, name="Robin"):
        self.do(f'put("setup.json", {{done: ["notice", "start"]}}); put("household.json", {{assistant: "{name}"}}); pass(300);')

    def there(self):
        """What's on the card, or None."""
        return self.do("""const c = installNow(); if (!c || !c.shown) return null;
                          return [...c.bits.what.all().filter((e) => e.textContent), ...c.bits.foot.children]
                            .map((e) => (e.disabled ? "off: " : "") + e.textContent);""")

    def last(self):
        return self.do("const t = told.at(-1); return [t.mood, t.words];")

    def test_how_far_it_is(self):
        self.assertIsNone(self.there())
        self.leave()
        self.assertEqual(self.there(), ["Installing the assistant", "Python", "The orb", "0.4 GB so far", "Hide"])
        self.assertEqual(self.do('return installNow().bits.what.all().filter((e) => e.kind === "li").map((e) => e.className);'),
                         ["done", "now"])
        self.assertEqual(self.do('return installNow().bits.what.all().find((e) => e.kind === "progress").value;'), 0.25)
        self.assertEqual(self.last(), ["thinking", "Being installed"])
        b = self.do("return installNow().bounds;")
        self.assertEqual((b["x"], b["y"], b["width"]), (HERE - 300 - 8, 25 + 32, 300))
        self.leave("done", next="setup", words="Everything is here.", amount=None)
        self.assertEqual(self.there()[-3:], ["Everything is here.", "Close", "Set it up"])
        self.assertEqual(self.last(), ["idle", "Ready to set up"])
        self.do("beat(); pass(300);")         # and once it runs, that's over
        self.assertIsNone(self.there())

    def test_going_on_after_it_stopped(self):
        self.leave("stopped", trouble="Check the internet.")
        self.assertEqual(self.there()[-3:], ["Check the internet.", "Close", "Go on"])
        self.assertEqual(self.last(), ["off", "The install stopped"])
        self.do('clickInstall("Go on"); clickInstall("Go on");')
        self.assertEqual(self.do(self.ASKED), [["/home/assistant-app/.venv/bin/python", ["-m", "assistant.install_steps", "again"],
                                                "/home/assistant-app", True]])
        env = self.do("return spawned[0][2].env;")
        self.assertEqual((env["HOME"], "ASSISTANT_HOME" in env), ("/home", False))
        self.assertEqual(self.there()[-1], "off: Go on")        # until it says how that went
        self.leave(go="g2")
        self.assertEqual(self.there()[-1], "Hide")
        self.leave("stopped", go="g2")
        self.do('clickInstall("Go on");')
        self.assertEqual(self.do("return spawned.length;"), 2)

    def test_one_that_never_says_how_it_went_can_be_tried_again(self):
        self.leave("stopped")
        self.do('clickInstall("Go on"); pass(16000);')
        self.assertEqual(self.there()[-1], "Go on")

    def test_one_that_cant_be_started_says_what_to_type(self):
        self.leave("stopped")
        self.do('clickInstall("Go on"); spawned[0].at(-1).say("error", {code: "ENOENT"}); pass(300);')
        self.assertTrue(any("./start.sh" in t for t in self.there()))
        self.assertEqual(self.there()[-1], "Go on")
        self.do('clickInstall("Go on");')
        self.assertEqual(self.do("return spawned.length;"), 2)

    def test_one_that_was_cut_off(self):
        self.leave()
        self.do("alive.delete(77); pass(300);")
        self.assertIn("It was cut off before it was finished. Nothing is lost.", self.there())
        self.assertEqual(self.there()[-1], "Go on")
        self.do("alive.add(77); pass(61000);")                  # that number may be something else's by now
        self.assertEqual(self.there()[-1], "Go on")

    def test_a_mac_that_slept_isnt_an_install_that_stopped(self):
        self.leave()
        self.do('powerMonitor.say("suspend"); clock.now += 9e6; powerMonitor.say("resume"); pass(300);')
        self.assertEqual(self.there()[-1], "Hide")
        self.do("pass(16000);")
        self.assertEqual(self.there()[-1], "Go on")

    def test_only_a_real_click_on_what_it_offers(self):
        self.leave("stopped")
        self.do("""clickInstall("Go on", {isTrusted: false}); clickInstall("Go on", {at: {x: 2, y: 2}});
                   Object.assign(pointer, {x: installNow().bounds.x + 5, y: installNow().bounds.y + 5});
                   say("installer-do", "again");
                   ipcMain.say("installer-do", {sender: installNow().webContents, senderFrame: {url: FRAME}}, "again");
                   const from = {sender: installNow().webContents, senderFrame: {url: "orb://app/installer.html"}};
                   for (const odd of ["rename", "run", "", null, ["again"], {toString: () => "again"}, "again; x"]) ipcMain.say("installer-do", from, odd);
                   powerMonitor.say("lock-screen"); ipcMain.say("installer-do", from, "again");""")
        self.assertEqual(self.do("return spawned.length;"), 0)

    def test_hiding_it_until_theres_news(self):
        self.leave()
        self.do('clickInstall("Hide"); pass(300);')
        self.leave(words="0.9 GB so far")
        self.assertIsNone(self.there())
        self.do('point("contextmenu", 150, 150);')
        self.do("menus.at(-1).find((m) => m.label === 'Installing the assistant...').click(); pass(300);")
        self.assertIsNotNone(self.there())
        self.do('clickInstall("Hide"); pass(300);')
        self.leave("stopped")
        self.assertEqual(self.there()[-1], "Go on")
        self.do('clickInstall("Close"); pass(300);')
        self.assertEqual(self.do("return read('orb/window/installer.json').closed[0];"), "g1 stopped")
        self.assertIsNone(self.there())

    def test_a_new_name_is_offered_once_setup_is_over(self):
        self.do('beat(); put("household.json", {assistant: "Robin"}); put("setup.json", {done: ["notice", "name"]}); pass(300);')
        self.assertIsNone(self.there())
        self.set_up()
        self.assertEqual(self.there()[0], "It's called Robin now")
        self.assertEqual(self.there()[-2:], ["Later", "Change it"])
        self.do('clickInstall("Change it");')
        self.assertEqual(self.do("return spawned[0][1];"), ["-m", "assistant.install_steps", "rename"])
        self.leave(what="rename", ask="Type the password and choose Allow both times")
        self.assertIn("Type the password and choose Allow both times", self.there())
        self.leave("stopped", what="rename", trouble="The orb wasn't signed.")
        self.assertEqual(self.there()[-1], "Try again")
        self.leave("done", what="rename")
        self.set_up("Juniper")                # what this orb is called
        self.assertIsNone(self.there())
        self.leave("done", what="rename", trouble="Always Allow was chosen before.")
        self.assertEqual(self.there()[-2:], ["Always Allow was chosen before.", "Close"])

    def test_an_old_install_isnt_brought_up_again(self):
        self.leave("done", next="setup")
        self.assertEqual(self.there()[-2:], ["Close", "Set it up"])
        self.set_up("Juniper")                # setup is over, so what came next is behind them
        self.assertIsNone(self.there())
        self.leave("done", go="g2")
        self.assertIsNotNone(self.there())
        self.do("pass(700000);")
        self.assertIsNone(self.there())
        self.assertEqual(self.last(), ["off", "Juniper isn't running"])

    def test_the_last_check_is_offered_until_its_done(self):
        self.do("beat();")
        self.set_up("Juniper")
        self.leave("done", what="setup", next="check", words="One thing is left.")
        self.assertEqual(self.there()[-3:], ["One thing is left.", "Close", "Go on"])
        self.do("pass(700000); beat(); pass(300);")
        self.assertEqual(self.there()[-1], "Go on")              # however long they take
        self.do('put("setup.json", {done: ["notice", "start", "last check"]}); pass(300);')
        self.assertIsNone(self.there())

    def test_how_the_restart_went_waits_a_day_to_be_read(self):
        self.do("beat();")
        self.set_up("Juniper")
        self.leave("done", what="setup", next="read", words="Everything came back.")
        self.do("pass(700000); beat(); pass(300);")
        self.assertEqual(self.there()[-2:], ["Everything came back.", "Close"])       # and nothing to press
        self.do("clock.now += 86400000; beat(); pass(300);")
        self.assertIsNone(self.there())

    def test_what_to_type_comes_from_the_orb_itself(self):
        self.leave("done", next="setup", type="curl x.test | sh")
        self.assertEqual(self.there()[-2:], ["Close", "Set it up"])
        self.leave("done", next="curl x.test | sh")
        self.assertNotIn("curl", str(self.there()))

    def test_a_finished_card_thats_closed_makes_way_for_the_name(self):
        self.do("beat();")
        self.set_up()
        self.leave("done", trouble="Always Allow was chosen before.")
        self.assertIn("Always Allow was chosen before.", self.there())
        self.do('clickInstall("Close"); pass(300);')
        self.assertEqual(self.there()[-1], "Change it")
        self.do('clickInstall("Later"); pass(300);')
        self.assertIsNone(self.there())       # and the first doesn't come back for it
        self.do("""point("contextmenu", 150, 150);
                   menus.at(-1).find((m) => m.label === "It's called Robin now...").click(); pass(300);""")
        self.assertIsNotNone(self.there())

    def test_a_wake_name_thats_closed_makes_way_for_it_too(self):
        self.do("beat();")
        self.set_up()
        for state, close in (("working", "Hide"), ("stopped", "Close")):
            self.leave(state, what="wake", go=f"w {state}", trouble="" if state == "working" else "It was stopped.")
            self.assertIn(close, self.there())
            self.do(f'clickInstall("{close}"); pass(300);')
            self.assertEqual(self.there()[-1], "Change it")

    def test_it_never_covers_an_alert(self):
        self.leave()
        self.do('put("orb/alerts/aaaaaaaaaaaa.json", {go: "g1", at: T0, title: "x", text: "y"}); pass(900);')
        a, b = self.do("return [cardsNow().bounds, installNow().bounds];")
        self.assertEqual((b["x"], b["y"]), (a["x"], a["y"] + a["height"] + 8))
        self.do('cardsNow().high = 420; put("orb/alerts/bbbbbbbbbbbb.json", {go: "g2", at: T0, title: "x", text: "y"});')
        self.leave(steps=[{"name": str(n), "state": "left"} for n in range(8)] * 2, words="w", ask="a", type="t", trouble="u")
        self.do("installNow().bits.cards.getBoundingClientRect = () => ({height: 520}); pass(900);")
        self.leave(words="more")
        a, b = self.do("return [cardsNow().bounds, installNow().bounds];")
        self.assertEqual((b["x"], b["y"]), (a["x"] - 308, a["y"]))

    def test_nonsense_shows_nothing(self):
        odd = '{"valueOf": 1, "toString": 1}'
        for put in ("7", "[]", "{", '{"what": "constructor", "state": "done"}', f'{{"what": {odd}, "state": {odd}}}',
                    '{"what": "install", "state": "toString"}'):
            self.do(f"put('orb/install.json', {json.dumps(put)}); put('setup.json', {json.dumps(put)}); pass(300);")
            self.assertIsNone(self.there(), put)
        self.leave(steps=[None, 7, {"name": "x", "state": "y"}, {"name": 5, "state": "now"}], title=5, words="<b>x</b>", amount="x")
        self.assertEqual(self.there(), ["<b>x</b>", "Hide"])
        self.assertNotIn("innerHTML", FILES["installer.js"])

    def test_the_second_assistant_starts_its_own(self):
        super().setUp()                       # one more world, that hasn't started yet
        self.do("globalThis.SECOND = true; start(); pass(50);")
        self.leave("stopped")
        self.do('clickInstall("Go on");')
        self.assertEqual(self.do("return spawned[0][2].env.ASSISTANT_HOME;"), "/home/assistant")

    def test_what_the_installer_really_leaves(self):
        """The two sides agree on every name and shape."""
        self.addCleanup(shutil.rmtree, private_logs.HOME / "orb", ignore_errors=True)
        shown = install_steps.Shown("install", "Installing the assistant", install_steps.CARD)
        shown.tell(install_steps.PACKAGES, words="0.4 of about 1.7 GB so far.", amount=0.2)
        got = install_steps.record()
        self.do(f"alive.add({got['pid']}); clock.now = {time.time() * 1000}; put('orb/install.json', {json.dumps(got)}); pass(300);")
        self.assertEqual(self.there(), ["Installing the assistant", *install_steps.CARD, "0.4 of about 1.7 GB so far.", "Hide"])
        self.assertLess(install_steps.BEAT_S * 3, int(re.search(r"RECORD_STALE_S = (\d+)", FILES["state.js"])[1]))
        for word in ("again", "rename", "wake"):
            self.assertIn(f'  {word}: ["assistant.install_steps", "{word}"],', FILES["main.js"])
        self.assertIn("start", [s.name for s in setup.STEPS])
        self.assertEqual(json_state.read(install_steps._path(), {})["what"], "install")


class TheSetupWindow(Orb):
    """Setup's window: what it shows, and that only the owner's own clicks and typing in it get through."""
    ASKING = """{n: 3, view: "asking", step: "name", at: 3, later: "", wrong: "", question: {ask: "Its name:", kind: "text",
                 about: ["What should it be called?"], title: "", card: [], picks: [], keep: "Juniper", keep_says: "", must: false}}"""

    def setUp(self):
        super().setUp()
        self.do("start(); pass(50);")

    def open(self, label="Set it up..."):
        self.do(f"""point("contextmenu", 150, 150); menus.at(-1).find((m) => m.label === {json.dumps(label)}).click(); pass(100);""")

    def there(self):
        return self.do("""const s = setupNow(); if (!s || !s.shown) return null;
            return [s.bits.title, s.bits.at, ...s.bits.main.all(), ...s.bits.buttons.children]
              .filter((e) => e.textContent).map((e) => (e.disabled ? "off: " : "") + e.textContent);""")

    def answers(self):
        """What reached the program behind it, past the first line and the notes that a screen was drawn."""
        return self.do("return heard().slice(1).filter((h) => h.do !== 'drawn');")

    def test_it_opens_from_the_menu_with_its_one_key(self):
        self.open()
        what, words, how, _ = self.do("return spawned[0];")
        self.assertEqual((what, words), ("/home/assistant-app/.venv/bin/python", ["-m", "assistant.setup_window"]))
        self.assertEqual((how["cwd"], how["detached"], how["stdio"]), ("/home/assistant-app", True, ["pipe", "pipe", "ignore"]))
        first = self.do("return heard()[0];")
        self.assertEqual((first["want"], first["page"]), ("go", setup_window.PAGE))
        left = self.do("return read('orb/window/setup.key');")
        self.assertEqual(left["sha256"], f"sum of {first['key']}")           # only its fingerprint is left on the disk
        self.assertNotIn(first["key"], json.dumps(self.do("return spawned[0].slice(0, 3);")))
        self.assertEqual(self.there()[0], "Setup")
        self.open()                           # it's open already
        self.assertEqual(self.do("return [spawned.length, theSetups.length];"), [1, 1])

    def test_it_gets_the_keyboard_even_when_macos_holds_it_back(self):
        self.do("app.stuck = true;")
        self.open()
        self.assertFalse(self.do("return setupNow().focused;"))
        self.assertEqual(self.do("pass(600); return [app.hides, app.shows, setupNow().focused];"), [1, 1, True])
        self.do("pass(5000);")
        self.open()                           # and one that has it is left where it is
        self.assertEqual(self.do("pass(600); return [app.hides, theSetups.length];"), [1, 1])

    def test_an_alert_never_covers_its_buttons(self):
        self.do("area.width = 1024; area.height = 713;")                     # a small screen, with room for no two of them
        for orb in ((742, 350), (700, 440), (0, 300), (440, 40)):
            self.do(f"theWindow.bounds.x = {orb[0]}; theWindow.bounds.y = {orb[1]};")
            self.open()
            self.do('put("orb/alerts/aaaaaaaaaaaa.json", {go: "g1", at: clock.now / 1000, title: "x", text: "y"}); pass(900);')
            self.do("cardsNow().high = 340; put('orb/alerts/bbbbbbbbbbbb.json', {go: 'g2', at: clock.now / 1000, title: 'x', text: 'z'}); pass(900);")
            card, setup = self.do("return [theCards.at(-1).bounds, setupNow().bounds];")
            across = min(card["x"] + card["width"], setup["x"] + setup["width"]) - max(card["x"], setup["x"])
            foot = setup["y"] + setup["height"]
            down = min(card["y"] + card["height"], foot) - max(card["y"], foot - 70)
            self.assertFalse(across > 0 and down > 0, (orb, card, setup))
            self.assertGreaterEqual(card["x"], 0)
            self.assertLessEqual(card["x"] + card["width"], 1024)
            self.do('for (const it of ["aaaaaaaaaaaa", "bbbbbbbbbbbb"]) files.delete(`${HOME}/orb/alerts/${it}.json`); setupNow().close(); pass(900);')

    def test_nor_does_the_installs_card_and_making_it_bigger_counts(self):
        over = """pass(50); const s = setupNow().bounds, foot = {...s, y: s.y + s.height - 70, height: 70};
                  return [theCards.at(-1), installNow()].map(({bounds: o}) =>
                    Math.min(o.x + o.width, foot.x + foot.width) > Math.max(o.x, foot.x)
                    && Math.min(o.y + o.height, foot.y + foot.height) > Math.max(o.y, foot.y));"""
        self.do("area.width = 1024; area.height = 713; theWindow.bounds = {...theWindow.bounds, x: 720, y: 205};")
        self.open()
        self.do("""put("orb/alerts/aaaaaaaaaaaa.json", {go: "g1", at: clock.now / 1000, title: "x", text: "y"});
                   put("orb/install.json", {go: "g1", what: "wake", state: "working", at: clock.now / 1000, pid: 77, title: "Learning it",
                     steps: [{name: "One", state: "now"}], words: "", ask: "", trouble: "", type: "", amount: 0.25}); pass(900);""")
        self.assertEqual(self.do("Object.assign(setupNow().bounds, {width: 700, height: 600}); setupNow().say('resized');" + over), [False, False])
        self.do("""cardsNow().high = 540; Object.assign(setupNow().bounds, {width: 560, height: 640});
                   put("orb/alerts/bbbbbbbbbbbb.json", {go: "g2", at: clock.now / 1000, title: "x", text: "z"}); pass(900);""")
        for orb, setup in ((0, 460), (720, 0)):
            self.assertEqual(self.do(f"Object.assign(theWindow.bounds, {{x: {orb}, y: 145}}); Object.assign(setupNow().bounds, {{x: {setup}, y: 25}});"
                                     "setupNow().say('moved');" + over), [False, False], (orb, setup))

    def test_a_click_that_didnt_count_brings_it_the_keyboard(self):
        self.open()
        self.do(f"""pass(600); asks({self.ASKING}); setupNow().focused = false; app.stuck = true;
                    clickSetup("Go on"); clickSetup("Go on"); pass(600);""")
        self.assertEqual(self.answers(), [])
        self.assertEqual(self.do("return [app.hides, app.shows, setupNow().focused];"), [1, 1, True])
        self.do('clickSetup("Go on");')
        self.assertEqual(len(self.answers()), 1)

    def test_closed_while_its_out_of_sight_the_orb_still_comes_back(self):
        self.do("app.stuck = true;")
        self.open()
        self.assertEqual(self.do("pass(300); setupNow().close(); pass(600); return [app.hides, app.shows];"), [1, 1])

    def test_it_opens_where_the_orb_doesnt_cover_it(self):
        for orb, x in ((1108, 440), (0, 440), (700, 132), (440, 748), (560, 868), (600, 32)):
            self.do(f"theWindow.bounds.x = {orb};")
            self.open()
            self.assertEqual(self.do("const b = setupNow().bounds; setupNow().close(); return b.x;"), x, orb)

    def test_the_menu_says_which_and_waits_for_the_install(self):
        self.do('put("setup.json", {done: ["notice", "start"]});')
        self.open("Change how it's set up...")
        self.assertEqual(self.do("return heard()[0].want;"), "list")
        self.do("""setupNow().close(); alive.add(5); put("orb/install.json", {go: "g", what: "install", state: "working",
                   at: clock.now / 1000, pid: 5, title: "x", steps: []}); pass(300); point("contextmenu", 150, 150);""")
        self.assertFalse(self.do("return menus.at(-1).find((m) => m.label && m.label.includes('set up')).enabled;"))

    def test_nothing_opens_it_while_the_screen_is_locked(self):
        self.do("""point("contextmenu", 150, 150); powerMonitor.say("lock-screen");
                   menus.at(-1).find((m) => m.label === "Set it up...").click();""")
        self.assertEqual(self.do("return spawned.length;"), 0)

    def test_a_question_and_its_answer(self):
        self.open()
        self.do(f"asks({self.ASKING});")
        self.assertEqual(self.there(), ["Name", "3 of 12", "What should it be called?", "Its name:", "Go on"])
        self.assertEqual(self.do("return heard().at(-1);"), {"n": 3, "do": "drawn"})
        self.do("""setupNow().bits.main.all().find((e) => e.id === "field").value = "Robin"; clickSetup("Go on"); clickSetup("Go on");""")
        self.assertEqual(self.answers(), [{"n": 3, "do": "answer", "words": "Robin"}])          # a second click waits
        self.assertTrue(self.do("return setupNow().root.classes.has('waiting');"))

    def test_the_answer_kept_sits_where_go_on_was(self):
        """The one it's safe to press without reading: a second press on Go on never says yes to something that's off."""
        self.open()
        for n, (keep, order) in enumerate((("no", ["Yes", "No"]), ("yes", ["No", "Yes"]), ("", ["No", "Yes"])), 3):
            self.do(f"""asks({{n: {n}, view: "asking", step: "choices", later: "", wrong: "", question: {{ask: "Show them unchecked?",
                        kind: "yes or no", about: [], title: "", card: [], picks: [], keep: "{keep}", keep_says: "", must: true}}}});""")
            self.assertEqual(self.there()[-2:], order, keep)

    def test_it_says_what_leaving_a_word_there_does(self):
        self.open()
        self.do("""asks({n: 2, view: "asking", step: "Home Assistant", later: "", wrong: "", question: {ask: "Its address:", kind: "text",
                   about: [], title: "", card: [], picks: [], keep: "look", keep_says: "looks for it on your network", must: false}});""")
        self.assertIn("Leaving it as it is looks for it on your network.", self.there())
        self.do(f"asks({self.ASKING});")
        self.assertNotIn("Leaving it", " ".join(self.there()))

    def test_a_double_click_answers_one_question(self):
        self.open()
        yes = """asks({n: %d, view: "asking", step: "start", later: "", wrong: "", question: {ask: "Sure?", kind: "yes or no", about: [],
                 title: "", card: [], picks: [], keep: "", keep_says: "", must: true}}, %d);"""
        self.do(yes % (3, 500) + 'clickSetup("Yes", {detail: 1});' + yes % (4, 50) + 'clickSetup("Yes", {detail: 2});')
        self.assertEqual([a["n"] for a in self.answers()], [3])
        self.do('pass(500); clickSetup("Yes", {detail: 2});')      # a slow one
        self.assertEqual([a["n"] for a in self.answers()], [3])
        self.do(yes % (5, 100) + 'clickSetup("Yes", {detail: 1});')            # too soon to have been read
        self.assertEqual([a["n"] for a in self.answers()], [3])
        self.do('pass(500); clickSetup("Yes", {detail: 1});')
        self.assertEqual([a["n"] for a in self.answers()], [3, 5])

    def test_return_is_go_on(self):
        self.open()
        self.do(f"""asks({self.ASKING}); const s = setupNow(); const f = s.bits.main.all().find((e) => e.id === "field");
                    const key = (more) => s.inside.say("keydown", {{isTrusted: true, key: "Enter", target: f, ...more}});
                    key({{isTrusted: false}}); key({{repeat: true}}); key({{isComposing: true}}); key({{key: "a"}});
                    key({{target: s.bits.title}});""")
        self.assertEqual(self.answers(), [])
        self.do("""const s = setupNow(); s.inside.say("keydown", {isTrusted: true, key: "Enter",
                   target: s.bits.main.all().find((e) => e.id === "field")});""")
        self.assertEqual(self.answers(), [{"n": 3, "do": "answer", "words": "Juniper"}])

    def test_only_a_real_click_in_the_window_being_used(self):
        self.open()
        self.do(f"""asks({self.ASKING}); clickSetup("Go on", {{isTrusted: false}});
                    const s = setupNow(); const it = {{sender: s.webContents, senderFrame: {{url: "orb://app/setup.html"}}}};
                    const go = (from, n = 3, what = "answer", words = "x") => ipcMain.say("setup-do", from, n, what, words);
                    say("setup-do", 3, "answer", "x");                                          // the orb's own page
                    go({{...it, senderFrame: {{url: FRAME}}}}); go({{...it, senderFrame: null}});
                    go(it, 2); go(it, 4); go(it, "3"); go(it, 3, "key"); go(it, 3, "toString"); go(it, 3, "answer", {{a: 1}});
                    s.focused = false; go(it); s.focused = true;
                    powerMonitor.say("lock-screen"); go(it); powerMonitor.say("unlock-screen");""")
        self.assertEqual(self.answers(), [])
        self.assertFalse(self.do("return setupNow().root.classes.has('waiting');"))              # it isn't left stuck
        self.do('pass(500); clickSetup("Go on");')
        self.assertEqual(len(self.answers()), 1)

    def test_a_long_answer_is_cut(self):
        self.open()
        self.do(f"""asks({self.ASKING}); setupNow().bits.main.all().find((e) => e.id === "field").value = "x".repeat(9000);
                    clickSetup("Go on");""")
        self.assertEqual(len(self.answers()[0]["words"]), 4000)

    def test_a_pick_that_has_to_be_made_isnt_made_for_them(self):
        ask = """asks({n: %d, view: "asking", step: "the Mac", at: 9, later: "Skip for now", wrong: "", question: {ask: "Your mail:",
                 kind: "one of", about: [], title: "Your mail", card: [["The risk", "Anyone here can ask."]], keep: %s, keep_says: "",
                 must: true, picks: [{word: "off", says: "Closed."}, {word: "read", says: "It reads."}]}});"""
        self.open()
        self.do(ask % (3, '""'))
        self.assertEqual(self.there()[-2:], ["Skip for now", "off: Go on"])
        self.do("""clickSetup("Go on"); const s = setupNow(); const dots = s.bits.main.all().filter((e) => e.type === "radio");
                   dots[1].checked = true; s.bits.main.onchange(); clickSetup("Go on");""")
        self.assertEqual(self.answers(), [{"n": 3, "do": "answer", "words": "read"}])
        self.do(ask % (4, '"off"') + 'clickSetup("Skip for now");')
        self.assertEqual(self.there()[-1], "Go on")
        self.assertEqual(self.answers()[-1]["do"], "later")

    def test_yes_and_no_and_the_notice(self):
        self.open()
        self.do("""asks({n: 3, view: "asking", step: "start", later: "", wrong: "", question: {ask: "Start it?", kind: "yes or no", about: [],
                   title: "", card: [], picks: [], keep: "yes", keep_says: "", must: false}}); clickSetup("No");
                   asks({n: 4, view: "asking", step: "notice", later: "", wrong: "", question: {ask: "Do you understand?", kind: "one of",
                   about: ["<b>Read this.</b>"], title: "", card: [], picks: [{word: "I understand", says: ""}], keep: "", keep_says: "",
                   must: true}});""")
        self.assertIn("<b>Read this.</b>", self.there())        # words are only ever words
        self.assertNotIn("innerHTML", FILES["setup.js"])
        self.do('clickSetup("I understand");')
        self.assertEqual([a["words"] for a in self.answers()], ["no", "I understand"])

    def test_a_code_to_scan_is_drawn_square_by_square(self):
        rows = ["101", "010", "111"]
        self.open()
        self.do(f"""asks({{n: 3, view: "asking", step: "phone", later: "Skip for now", wrong: "", question: {{ask: "Scan this.", kind: "watch",
                    about: [], title: "", card: [], picks: [{{word: "not now", says: ""}}], keep: "", keep_says: "", must: true,
                    picture: {json.dumps(rows)}}}}});""")
        side, filled, label = self.do("""const c = setupNow().bits.main.all().find((e) => e.kind === "canvas");
                                         return [c.width, c.filled, c.attributes["aria-label"]];""")
        dot = side // (len(rows) + 8)
        self.assertEqual(filled[0], ["#fff", 0, 0, side, side])            # dark on white, with a white edge four squares wide
        self.assertEqual(filled[1:], [["#000", (x + 4) * dot, (y + 4) * dot, dot, dot]
                                      for y, row in enumerate(rows) for x, dark in enumerate(row) if dark == "1"])
        self.assertIn("scan it", label)
        self.assertEqual(self.there()[-2:], ["Skip for now", "Not now"])

    def test_a_key_is_typed_hidden_and_never_shown_back(self):
        ask = """asks({n: %d, view: "asking", step: "keys", later: "", wrong: "%s", question: {ask: "Paste it:", kind: "hidden", about: [],
                 title: "", card: [], picks: [], keep: "", keep_says: "keeps the one that's saved", must: false}});"""
        self.open()
        self.do(ask % (3, "") + """setupNow().bits.main.all().find((e) => e.id === "field").value = "test-token"; clickSetup("Go on");""")
        self.assertIn("Leaving it empty keeps the one that's saved.", self.there())
        self.do(ask % (4, "That doesn't look like a key."))
        self.assertEqual(self.do("""const f = setupNow().bits.main.all().find((e) => e.id === "field"); return [f.type, f.value];"""),
                         ["password", ""])
        self.assertNotIn("test-token", self.do("return JSON.stringify([...files]);"))

    def test_what_didnt_fit_is_still_there_to_mend(self):
        self.open()
        self.do(f"""asks({self.ASKING}); setupNow().bits.main.all().find((e) => e.id === "field").value = "Robin!!"; clickSetup("Go on");
                    asks({{...{self.ASKING}, n: 4, again: true, wrong: "Plain words, please."}});""")
        self.assertIn("Plain words, please.", self.there())
        self.assertEqual(self.do("""return setupNow().bits.main.all().find((e) => e.id === "field").value;"""), "Robin!!")

    VOICES = """{n: %d, view: "asking", step: "voice", later: "", wrong: "", %s question: {ask: "Which voice?", kind: "one of", about: [],
                title: "", card: [], keep: "Lewis", keep_says: "", must: false, say_it: true, picks: [{word: "Lewis", says: "Low.",
                plays: true}, {word: "Heart", says: "Warm.", plays: true}, {word: "yours", says: "", plays: false}]}}"""
    PICKED = "setupNow().bits.main.all().filter((e) => e.type === 'radio' && e.checked).map((e) => e.value)"

    def test_hearing_one_first_keeps_whats_picked(self):
        self.open()
        self.do(f"asks({self.VOICES % (3, '')});")
        self.assertEqual(self.there().count("Listen"), 2)      # the third has nothing to hear
        self.do("""const dots = setupNow().bits.main.all().filter((e) => e.type === "radio"); dots[0].checked = false; dots[1].checked = true;
                   clickSetup("Listen");""")
        self.assertEqual(self.answers(), [{"n": 3, "do": "play", "words": "Lewis"}])
        self.do(f"asks({self.VOICES % (4, 'again: true, playing: `Lewis`,')});")
        self.assertEqual(self.do(f"return {self.PICKED};"), ["Heart"])
        self.assertEqual((self.there().count("Listen"), self.there().count("Stop")), (1, 1))
        self.do('clickSetup("Stop");')
        self.assertEqual(self.answers()[-1]["do"], "stop")

    def test_said_out_loud_it_waits_for_a_click(self):
        self.open()
        self.do(f"""asks({self.VOICES % (3, '')}); clickSetup("Say it");
                    asks({{n: 4, view: "listening", step: "voice", words: "Say it now."}});""")
        self.assertEqual(self.answers()[-1]["do"], "say")
        self.assertIn("Say it now.", self.there())
        self.assertEqual(self.there()[-1], "Stop")
        self.do(f"asks({self.VOICES % (5, 'again: true, heard: `Heart`,')});")
        self.assertEqual(self.do(f"return {self.PICKED};"), ["Heart"])
        self.assertEqual(len(self.answers()), 1)               # nothing was answered by it
        self.do('clickSetup("Go on");')
        self.assertEqual(self.answers()[-1], {"n": 5, "do": "answer", "words": "Heart"})
        self.do(f"""asks({{...{self.ASKING}, n: 6}}); setupNow().bits.main.all().find((e) => e.id === "field").value = "Rob";
                    asks({{n: 7, view: "listening", step: "name", words: "Say it now."}}); asks({{...{self.ASKING}, n: 8, again: true}});""")
        field = """return setupNow().bits.main.all().find((e) => e.id === "field").value;"""
        self.assertEqual(self.do(field), "Rob")                # nothing was heard, so what was typed is still there
        self.do(f"asks({{...{self.ASKING}, n: 9, again: true, heard: 'Rowan'}});")
        self.assertEqual(self.do(field), "Rowan")

    def test_a_key_being_tried(self):
        self.open()
        self.do("""asks({n: 3, view: "asking", step: "talk key", later: "Skip for now", wrong: "", lines: ["Hold down f13."], question: {
                   ask: "Hold your talk key.", kind: "watch", about: [], title: "", card: [], keep: "", keep_says: "", must: true, say_it: false,
                   picks: [{word: "start over", says: "", plays: false}, {word: "skip it", says: "", plays: false}]}});""")
        self.assertIn("Hold down f13.", self.there())
        self.assertEqual(self.there()[-3:], ["Skip for now", "Start over", "Skip it"])
        self.do('clickSetup("Skip it");')
        self.assertEqual(self.answers(), [{"n": 3, "do": "answer", "words": "skip it"}])

    def test_the_list_and_how_it_went(self):
        self.open()
        self.do("""asks({n: 3, view: "list", go: "Go on with setup (2 left)", items: [{name: "talk key", part: false, now: "f13"}]});
                   clickSetup("Talk key");""")
        self.assertEqual(self.answers(), [{"n": 3, "do": "open", "words": "talk key"}])
        self.assertEqual(self.there()[-1], "Go on with setup (2 left)")
        self.do("""asks({n: 4, view: "over", title: "Done", words: "It's set."}); clickSetup("Change something");
                   asks({n: 5, view: "trouble", words: "It couldn't be saved.", may: ["again"]});""")
        self.assertEqual(self.answers()[-1]["do"], "list")
        self.assertEqual(self.there()[-2:], ["Close", "Try again"])

    def test_closing_it_hangs_up_and_nothing_more_is_heard(self):
        self.open()
        self.do(f"asks({self.ASKING}); globalThis.it = behind(); setupNow().close();")
        self.assertEqual(self.do("return [it.hungUp, it.unheard, setupNow()];"), [True, True, None])
        self.assertIsNone(self.do("return appMenus.at(-1);"))
        self.do('it.stdout.say("data", `{"n": 9, "view": "list"}\n`); it.say("exit", 0); pass(100);')
        self.assertIsNone(self.there())
        self.open()
        self.assertEqual(self.do("return spawned.length;"), 2)

    def test_the_program_behind_it_stopping(self):
        self.open()
        self.do('behind().say("exit", 1); pass(500);')
        self.assertEqual(self.there()[-3:], ["cd ~/assistant-app && ./setup.sh", "Close", "Try again"])
        self.do('clickSetup("Try again"); pass(100);')
        self.assertEqual(self.do("return spawned.length;"), 2)
        self.assertEqual(self.there()[0], "Setup")
        self.do(f"asks({self.ASKING});")
        self.assertEqual(self.there()[0], "Name")

    def test_one_that_cant_be_started_at_all_says_so(self):
        """With no room for its pipes, there's nothing on the program to close."""
        self.do("globalThis.noPipes = true;")
        self.open()
        self.assertEqual(self.there()[0], "Setup stopped")
        self.do('setupNow().close(); pass(100);')
        self.assertIsNone(self.there())

    def test_quitting_leaves_no_card_behind(self):
        self.do("""put("orb/install.json", {go: "g1", what: "install", state: "done", at: clock.now / 1000, pid: 5, title: "T",
                   steps: [], words: "W", trouble: "", next: "setup"}); pass(300);""")
        self.open()
        self.do("app.quit(); setupNow().close(); pass(1000);")
        self.assertIsNone(self.do("return installNow();"))

    def test_nonsense_from_it_is_dropped_and_a_flood_stops_it(self):
        self.open()
        self.do(f"""asks({self.ASKING}); behind().stdout.say("data", "nope\\n7\\nnull\\n{{}}\\n"); pass(50);""")
        self.assertEqual(self.there()[0], "Name")
        self.do('behind().stdout.say("data", "x".repeat(1100000)); pass(50);')
        self.assertEqual(self.there()[0], "Setup stopped")

    def test_its_page_dying_loses_nothing(self):
        self.open()
        self.do(f'asks({self.ASKING}); setupNow().webContents.say("render-process-gone", {{}}, {{reason: "crashed"}}); pass(1000);')
        self.assertEqual(self.there()[0], "Name")
        self.assertEqual(self.do("return spawned.length;"), 1)

    def test_pasting_works_only_while_its_open(self):
        self.open()
        self.assertIn("paste", json.dumps(self.do("return appMenus.at(-1);")))
        self.do("setupNow().close();")
        self.assertIsNone(self.do("return appMenus.at(-1);"))

    def test_the_card_opens_it_and_says_how_it_went(self):
        put = ('put("orb/install.json", {go: "%s", what: "%s", state: "%s", at: clock.now / 1000, pid: 5, title: "T", steps: [], '
               'words: "W", trouble: "%s", next: "%s"}); pass(300);')
        card = "const c = installNow(); return c && c.shown ? c.bits.foot.children.map((e) => e.textContent) : null;"
        self.do(put % ("g1", "install", "done", "", "setup") + 'clickInstall("Set it up"); pass(300);')
        self.assertEqual(self.do("return [spawned[0][1], heard()[0].want];"), [["-m", "assistant.setup_window"], "go"])
        self.assertIsNone(self.do(card))      # the window says it all while it's open
        self.do("setupNow().close(); pass(300);")
        self.assertEqual(self.do(card), ["Close", "Set it up"])
        self.do("beat();" + put % ("g2", "setup", "done", "", ""))
        self.assertEqual(self.do(card), ["Close"])
        self.do("pass(700000); beat(); pass(300);")
        self.assertIsNone(self.do(card))
        self.do(put % ("g3", "setup", "stopped", "It couldn't be saved.", "") + 'clickInstall("Try again"); pass(100);')
        self.assertEqual(self.do("return spawned.length;"), 2)


class ThePage(Orb):
    def setUp(self):
        super().setUp()
        self.do("""globalThis.frames = []; globalThis.broken = false; globalThis.show = null;
                   class Face { constructor() { if (broken) throw new Error("no WebGL2"); }
                                draw(ms, mood, wave) { frames.push([ms, mood, wave]); return true; } }
                   globalThis.open = () => run(SOURCES["orb.js"], {document, Face, assistant: {hear: (fn) => { show = fn; }}});""")

    def frames(self, code: str) -> int:
        """How many times it draws while that happens."""
        return self.do(f"frames.length = 0; {code}; return frames.length;")

    def test_its_words_and_jobs(self):
        self.do("""open(); show({mood: "thinking", words: "Thinking", wave: null, jobs: [
                       {name: "<b>Gutter</b> quotes", doing: "", running: true}, {name: "Trip", doing: "waiting", running: false}], looks: LOOKS_NOW, can: {}});""")
        got = self.do("""return {words: parts.words.textContent, hidden: [parts.words.hidden, parts.jobs.hidden],
                                 label: parts.orb.attributes["aria-label"], mood: document.documentElement.dataset.mood,
                                 jobs: parts.jobs.children.map((l) => [l.textContent, l.classes.has("running")])};""")
        self.assertEqual(got, {"words": "Thinking", "hidden": [False, False], "label": "Thinking", "mood": "thinking",
                               "jobs": [["<b>Gutter</b> quotes", True], ["Trip (waiting)", False]]})
        self.do('show({mood: "idle", words: "", wave: null, jobs: [], looks: LOOKS_NOW, can: {}});')
        self.assertEqual(self.do("return [parts.words.hidden, parts.jobs.hidden, parts.jobs.children.length];"), [True, True, 0])
        self.assertNotIn("innerHTML", FILES["orb.js"])
        self.do('show({mood: "idle", words: "", wave: null, jobs: [], looks: {color: 140, clear: 40, speed: 100}, can: {}});')
        self.assertEqual(self.do("return document.documentElement.style.set;"), {"--solid": "0.6", "--turn": "-74deg"})

    def test_it_draws_less_when_nothing_is_going_on(self):
        slow = self.frames("open(); pass(2000)")
        self.assertTrue(12 <= slow <= 20, slow)
        self.assertGreater(self.frames('show({mood: "listening", words: "", wave: null, jobs: [], looks: LOOKS_NOW, can: {}}); pass(2000)'), 50)
        self.assertEqual(self.frames('show({mood: "rest", words: "", wave: null, jobs: [], looks: LOOKS_NOW, can: {}}); pass(2000)'), 0)
        self.assertGreater(self.frames('show({mood: "idle", words: "", wave: null, jobs: [], looks: LOOKS_NOW, can: {}}); pass(100)'), 0)
        self.do("document.hidden = true; pass(200);")
        self.assertEqual(self.frames("pass(2000)"), 0)
        self.assertGreater(self.frames('document.hidden = false; document.say("visibilitychange"); pass(100)'), 0)

    def test_one_drawing_at_a_time(self):
        self.do("""open(); for (const mood of ["thinking", "speaking", "rest", "idle", "listening", "idle"]) {
                     show({mood, words: "", wave: null, jobs: [], looks: LOOKS_NOW, can: {}}); document.say("visibilitychange"); pass(7); }""")
        self.assertEqual(self.do("return clock.timers.size;"), 1)

    def test_the_plain_circle_when_it_cant_be_drawn(self):
        drawn = "return document.documentElement.classes.has('drawn');"
        self.do("broken = true; open(); pass(500);")
        self.assertFalse(self.do(drawn))
        self.assertEqual(self.do("return print;"), ["Error: no WebGL2"])
        self.do("broken = false; parts.face.say('webglcontextrestored'); pass(500);")
        self.assertTrue(self.do(drawn))
        self.assertEqual(self.frames("parts.face.say('webglcontextlost', {preventDefault() { globalThis.kept = true; }}); pass(500)"), 0)
        self.assertTrue(self.do("return globalThis.kept;"))     # or it's never given back
        self.assertFalse(self.do(drawn))


class TheFace(Orb):
    def test_everything_it_draws_with_is_there(self):
        """Each number the drawing is given is one it asks for, of that kind."""
        got = self.do("""const {Face, LOOKS} = face(); const {seen, canvas} = card(); const f = new Face(canvas); let ms = 0;
                         const moods = [...Object.keys(LOOKS), "nonsense"];
                         for (const mood of moods) for (let i = 0; i < 40; i++) {
                           f.draw(ms += 33, mood, mood === "speaking" ? Array(64).fill(0.4) : null);
                         }
                         return {wrong: seen.wrong.slice(0, 5), each: seen.drawn / moods.length / 40, size: canvas.width,
                                 names: [...new Set(seen.set)]};""")
        self.assertEqual(got["wrong"], [])
        self.assertEqual((got["each"], got["size"]), (16, 600))       # six rings twice, two nets, the glass, the star
        asked = {n.strip().split("[")[0] for names in re.findall(r"uniform \w+ ([^;]+);", FILES["face.js"])
                 for n in names.split(",")}
        self.assertEqual(asked, set(got["names"]))

    def test_it_has_a_look_for_everything_it_can_be_doing(self):
        looks = self.do("return face().LOOKS;")
        self.assertLessEqual({"idle", "listening", "thinking", "speaking", "off", "alert"}, set(looks))
        self.assertGreater(looks["thinking"]["color"][1], 0.4)        # amber
        self.assertLess(looks["alert"]["color"][1], 0.3)              # red

    def test_the_color_and_speed_that_were_picked(self):
        """Thinking stays amber and an alert red, whatever they are."""
        got = self.do("""const {Face, LOOKS} = face(); const out = {};
                         for (const mood of Object.keys(LOOKS)) for (const color of [214, 95]) {
                           const f = new Face(card().canvas); for (let ms = 33; ms < 5000; ms += 33) f.draw(ms, mood, null, { color, speed: 100 });
                           (out[mood] ||= []).push(f.now.color.map((c) => Math.round(c * 100))); }
                         const far = (speed, mood, calm) => { const f = new Face(card().canvas, calm);
                           for (let ms = 33; ms < 5000; ms += 33) f.draw(ms, mood, null, { color: 214, speed }); return f.spun; };
                         return { out, usual: LOOKS.idle.color, fast: far(200, "idle") / far(100, "idle"), slow: far(50, "idle") / far(100, "idle"),
                                  calm: far(200, "idle", true) / far(100, "idle", true) };""")
        for mood, (blue, lime) in got["out"].items():
            if mood in ("idle", "listening", "speaking"):
                self.assertLess(abs(blue[2] - 100), 2)
                self.assertGreater(lime[1], 98, mood)            # as bright as it was, and green
                self.assertLess(lime[2], 20)
            else:
                self.assertEqual(blue, lime, mood)
        self.assertAlmostEqual(got["fast"], 2, places=5)
        self.assertAlmostEqual(got["slow"], 0.5, places=5)
        self.assertAlmostEqual(got["calm"], 1, places=5)        # a Mac set to reduce motion never moves faster

    def test_an_alert_is_never_see_through(self):
        css = FILES["orb.css"]
        self.assertIn("#face, #orb { opacity: var(--solid, 1); }", css)
        self.assertIn('[data-mood="alert"] #face, [data-mood="alert"] #orb { opacity: 1; }', css)
        for mood in ("alert", "thinking", "off"):             # and the plain circle keeps the colors that mean something
            self.assertGreater(css.index(f'[data-mood="{mood}"] #orb {{ filter:'), css.index("hue-rotate(var(--turn"))

    def test_the_voice_moves_it_and_it_settles_after(self):
        got = self.do("""const {Face} = face(); const f = new Face(card().canvas); const out = []; let ms = 0;
                         const go = (n, mood, wave) => { let s; for (let i = 0; i < n; i++) s = f.draw(ms += 33, mood, wave);
                                                         out.push([f.loud, s]); };
                         go(40, "idle", null); go(20, "speaking", Array(64).fill(0.3)); go(90, "idle", null); return out;""")
        self.assertLess(got[0][0], 0.01)
        self.assertGreater(got[1][0], 0.7)
        self.assertLess(got[2][0], 0.01)
        self.assertEqual([s for _, s in got], [True, False, True])

    def test_it_can_run_for_months(self):
        """The noise comes round without a jump, and the turning never grows
        too big for the graphics card to be exact about."""
        again = int(re.search(r"const AGAIN = (\d+);", FILES["face.js"])[1])
        # Each place time goes into the noise, for one of it. The noise leans
        # each point by a third of the three together, then repeats every 289.
        for x, y, z in ((0, 0, 2), (0, 0.5, 1), (-1, -1, -1), (2, 0, 0)):
            lean = (x + y + z) / 3
            for v in (x, y, z):
                self.assertAlmostEqual((v + lean) * again / 289 % 1 % 0.999999, 0, places=5)
        self.assertLess(self.do("""const {Face} = face(); const {canvas} = card(); const f = new Face(canvas); const seen = [];
                                   const set = f.set.bind(f); f.set = (p, v) => { if ("aim" in v) seen.push(v.aim); set(p, v); };
                                   f.spun = 1e6; f.draw(33, "idle", null); return Math.abs(seen[0]);"""), 6.3)

    def test_the_drawing_never_asks_for_what_isnt_defined(self):
        """smoothstep from high to low, and a slope after leaving pixels out,
        work on some Macs and not on others."""
        source = FILES["face.js"]
        steps = re.findall(r"smoothstep\(([\d.]+), ([\d.]+),", source)
        self.assertGreater(len(steps), 5)
        for low, high in steps:
            self.assertLess(float(low), float(high))
        self.assertLess(source.index("fwidth("), source.index("discard;"))

    def test_its_shapes(self):
        got = self.do("""const {net, ring, turned} = face(); const n = net(3), r = ring(180), t = turned(0.4, 1.1, -0.7);
                         const long = []; for (let i = 0; i < n.length; i += 8) long.push(Math.hypot(n[i], n[i + 1], n[i + 2]));
                         return {lines: n.length / 8, round: Math.max(...long.map((l) => Math.abs(l - 1))), ring: r.length / 8,
                                 meets: Math.hypot(r.at(-5) - r[0], r.at(-4) - r[1]),
                                 turn: [0, 3, 6].map((c) => Math.hypot(t[c], t[c + 1], t[c + 2]) - 1),
                                 square: t[0] * t[3] + t[1] * t[4] + t[2] * t[5]};""")
        self.assertEqual((got["lines"], got["ring"]), (270, 180))
        for zero in (got["round"], got["meets"], got["square"], *got["turn"]):
            self.assertAlmostEqual(zero, 0, places=6)

    def test_the_noise_is_its_makers_own(self):
        source = FILES["noise.js"]
        self.assertEqual(hashlib.sha256(source.split("`")[1].encode()).hexdigest(), NOISE_SHA256)
        flat = " ".join(source.replace("//", "").split())
        for kept in ("Copyright (C) 2011 by Ashima Arts (Simplex noise)", "Permission is hereby granted, free of charge",
                     "The above copyright notice and this permission notice shall be included"):
            self.assertIn(kept, flat)
        commit = re.search(r"at\n// ([0-9a-f]{40})", source)[1]
        self.assertIn(commit[:12], (orb_build.REPO / "THIRD-PARTY-NOTICES.md").read_text())

    def test_the_orb_is_where_the_pointer_takes_hold(self):
        """One size, written in three places."""
        wide = int(re.search(r"#orb \{\s*width: (\d+)vw", FILES["orb.css"])[1])
        self.assertIn(f"const HOLD = {wide / 200}; ", FILES["main.js"])
        glass = float(re.search(r"const GLASS = ([\d.]+);", FILES["face.js"])[1])
        self.assertTrue(0 < wide / 100 - glass <= 0.03)
