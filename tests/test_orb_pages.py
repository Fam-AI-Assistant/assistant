# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The orb's own files at work: what it shows, holding it to talk, and its face.

They run in the JavaScript engine that's part of macOS, inside a made-up Mac
(tests/_orb/pages.js), so nothing is opened, drawn or heard. How the face looks
is checked by eye; here, that everything it's drawn from fits together."""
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
    click_talk, heartbeat, install_steps, json_state, orb_build, orb_controls, private_logs, setup, signals, setup_window)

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
                   show({mood: "idle", words: "", wave: null, jobs: [], can: {stop: false, replay: true, mute: true, muted: true}});""")
        self.assertEqual(self.do("return ['stop', 'replay', 'mute'].map((b) => parts[b].disabled);"), [True, False, False])
        self.assertEqual(self.do("return [parts.mute.textContent, parts.mute.dataset.ask];"), ["Unmute", "unmute"])
        self.do('show({mood: "idle", words: "", wave: null, jobs: [], can: {stop: false, replay: true, mute: true, muted: false}});')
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
        for word in ("again", "rename"):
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
                       {name: "<b>Gutter</b> quotes", doing: "", running: true}, {name: "Trip", doing: "waiting", running: false}], can: {}});""")
        got = self.do("""return {words: parts.words.textContent, hidden: [parts.words.hidden, parts.jobs.hidden],
                                 label: parts.orb.attributes["aria-label"], mood: document.documentElement.dataset.mood,
                                 jobs: parts.jobs.children.map((l) => [l.textContent, l.classes.has("running")])};""")
        self.assertEqual(got, {"words": "Thinking", "hidden": [False, False], "label": "Thinking", "mood": "thinking",
                               "jobs": [["<b>Gutter</b> quotes", True], ["Trip (waiting)", False]]})
        self.do('show({mood: "idle", words: "", wave: null, jobs: [], can: {}});')
        self.assertEqual(self.do("return [parts.words.hidden, parts.jobs.hidden, parts.jobs.children.length];"), [True, True, 0])
        self.assertNotIn("innerHTML", FILES["orb.js"])

    def test_it_draws_less_when_nothing_is_going_on(self):
        slow = self.frames("open(); pass(2000)")
        self.assertTrue(12 <= slow <= 20, slow)
        self.assertGreater(self.frames('show({mood: "listening", words: "", wave: null, jobs: [], can: {}}); pass(2000)'), 50)
        self.assertEqual(self.frames('show({mood: "rest", words: "", wave: null, jobs: [], can: {}}); pass(2000)'), 0)
        self.assertGreater(self.frames('show({mood: "idle", words: "", wave: null, jobs: [], can: {}}); pass(100)'), 0)
        self.do("document.hidden = true; pass(200);")
        self.assertEqual(self.frames("pass(2000)"), 0)
        self.assertGreater(self.frames('document.hidden = false; document.say("visibilitychange"); pass(100)'), 0)

    def test_one_drawing_at_a_time(self):
        self.do("""open(); for (const mood of ["thinking", "speaking", "rest", "idle", "listening", "idle"]) {
                     show({mood, words: "", wave: null, jobs: [], can: {}}); document.say("visibilitychange"); pass(7); }""")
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
        self.assertIn(f"const HOLD = {wide / 200} * WIDTH;", FILES["main.js"])
        glass = float(re.search(r"const GLASS = ([\d.]+);", FILES["face.js"])[1])
        self.assertTrue(0 < wide / 100 - glass <= 0.03)
