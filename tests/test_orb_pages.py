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
import time
import unittest

import numpy as np

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)

from assistant import click_talk, heartbeat, orb_build, private_logs, signals

ORB = orb_build.ORB
FILES = {name: (ORB / name).read_text(encoding="utf-8") for name in orb_build.PAGES}
WORLD = (orb_build.REPO / "tests" / "_orb" / "pages.js").read_text(encoding="utf-8")
NOISE_SHA256 = "bf18982b8edd25218b5096cba6f7838a0508416be51acd1fd88d0ba8acb5169e"     # src/noise3D.glsl at the commit noise.js names
MOODS = "return told.map((t) => t.mood);"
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
        off = {"mood": "off", "words": "Juniper isn't running", "wave": None, "jobs": []}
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
        signals.set_jobs([{"id": "a", "description": "Gutter quotes", "status": "running"}])
        signals._last_wave = 0.0
        signals.feed_waveform(np.full(2205, 8192, dtype=np.int16))
        for f in (*signals.folder().iterdir(), beat):
            name = json.dumps(str(f.relative_to(private_logs.HOME)))
            self.do(f"put({name}, {json.dumps(f.read_text())});")
        self.do(f"alive.add({json.loads(beat.read_text())['pid']}); clock.now = {time.time() * 1000};")
        self.assertEqual(self.look("2"), {"mood": "speaking", "words": "Speaking", "wave": [0.25] * 64,
                                             "jobs": [{"name": "Gutter quotes", "doing": "", "running": True}]})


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
        self.assertEqual(self.do(timers), 1)
        self.do("""for (let i = 0; i < 5; i++) {
                     point("pointerdown", 150, 150); pass(300); point("pointerup", 150, 150);
                     powerMonitor.say("lock-screen"); powerMonitor.say("unlock-screen"); theWindow.webContents.say("did-finish-load");
                   }""")
        self.assertEqual(self.do(timers), 1)
        self.do('powerMonitor.say("lock-screen");')
        self.assertEqual(self.do(timers), 0)


class StartedBehindALock(Orb):
    def test_it_rests_until_its_unlocked(self):
        self.do('beat(); powerMonitor.now = "locked"; start(); pass(3000);')
        self.assertEqual(self.do("return [told.at(-1).mood, clock.timers.size];"), ["rest", 0])
        self.do('beat(); powerMonitor.say("unlock-screen");')
        self.assertEqual(self.do(MOODS)[-1], "idle")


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
                       {name: "<b>Gutter</b> quotes", doing: "", running: true}, {name: "Trip", doing: "waiting", running: false}]});""")
        got = self.do("""return {words: parts.words.textContent, hidden: [parts.words.hidden, parts.jobs.hidden],
                                 label: parts.orb.attributes["aria-label"], mood: document.documentElement.dataset.mood,
                                 jobs: parts.jobs.children.map((l) => [l.textContent, l.classes.has("running")])};""")
        self.assertEqual(got, {"words": "Thinking", "hidden": [False, False], "label": "Thinking", "mood": "thinking",
                               "jobs": [["<b>Gutter</b> quotes", True], ["Trip (waiting)", False]]})
        self.do('show({mood: "idle", words: "", wave: null, jobs: []});')
        self.assertEqual(self.do("return [parts.words.hidden, parts.jobs.hidden, parts.jobs.children.length];"), [True, True, 0])
        self.assertNotIn("innerHTML", FILES["orb.js"])

    def test_it_draws_less_when_nothing_is_going_on(self):
        slow = self.frames("open(); pass(2000)")
        self.assertTrue(12 <= slow <= 20, slow)
        self.assertGreater(self.frames('show({mood: "listening", words: "", wave: null, jobs: []}); pass(2000)'), 50)
        self.assertEqual(self.frames('show({mood: "rest", words: "", wave: null, jobs: []}); pass(2000)'), 0)
        self.assertGreater(self.frames('show({mood: "idle", words: "", wave: null, jobs: []}); pass(100)'), 0)
        self.do("document.hidden = true; pass(200);")
        self.assertEqual(self.frames("pass(2000)"), 0)
        self.assertGreater(self.frames('document.hidden = false; document.say("visibilitychange"); pass(100)'), 0)

    def test_one_drawing_at_a_time(self):
        self.do("""open(); for (const mood of ["thinking", "speaking", "rest", "idle", "listening", "idle"]) {
                     show({mood, words: "", wave: null, jobs: []}); document.say("visibilitychange"); pass(7); }""")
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
