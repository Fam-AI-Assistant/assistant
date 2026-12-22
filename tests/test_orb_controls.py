# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the orb's buttons ask for, and the alerts it shows, from the
assistant's side. The orb's own side is in test_orb_pages.py, which also checks
the two agree. Nothing is shown or said."""
import asyncio
import json
import os
import threading
import time
import unittest
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests.test_walls import Case

from assistant import household as hh, json_state, messages, orb_controls as orb, private_logs, signals

A, B = "a" * 12, "b" * 12


def wait_for(true, seconds=3):
    end = time.monotonic() + seconds
    while not true():
        if time.monotonic() > end:
            raise AssertionError("it never happened")
        time.sleep(0.005)


class Line:
    """Stands in for the Mac's line: what it was asked to do."""

    def __init__(self):
        self.did, self.muted, self.breaks = [], False, False

    async def stop_talking(self):
        self.did.append("stop")

    def replay(self):
        if self.breaks:
            raise RuntimeError("boom")
        self.did.append("replay")

    def mute(self, on):
        self.did.append("mute" if on else "unmute")
        self.muted = on

    def controls(self):
        return {"voice": True, "muted": self.muted, "stop": False, "replay": True, "asking": False}


class Asked(Case, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        self.line, self.mic = Line(), False

    async def serving(self):
        stop = asyncio.Event()
        task = asyncio.ensure_future(orb.serve(self.line, lambda: self.mic, stop, every_s=0.005))

        async def over():
            stop.set()
            await asyncio.wait_for(task, 5)
        self.addAsyncCleanup(over)
        await asyncio.sleep(0.03)

    async def ask(self, what):
        orb.ask(what)
        await asyncio.sleep(0.05)

    async def test_each_is_done_once(self):
        await self.serving()
        for what in orb.ASKS:
            await self.ask(what)
        self.assertEqual(self.line.did, list(orb.ASKS))

    async def test_the_orb_is_told_what_its_buttons_would_do(self):
        await self.serving()
        now = lambda: json.loads((signals.folder() / "controls.json").read_text())       # noqa: E731
        self.assertEqual((now()["voice"], now()["muted"]), (True, False))
        await self.ask("mute")
        self.assertTrue(now()["muted"])

    async def test_one_from_before_the_start_or_an_old_one_isnt_done(self):
        orb.ask("mute")
        await self.serving()
        self.assertEqual(self.line.did, [])
        json_state.write(signals.folder() / "ask.json", {"id": "x", "what": "mute", "ts": time.time() - 60})
        await asyncio.sleep(0.05)
        self.assertEqual(self.line.did, [])

    async def test_nothing_is_said_again_over_an_open_microphone(self):
        await self.serving()
        self.mic = True
        await self.ask("replay")
        self.mic = False
        await asyncio.sleep(0.05)
        self.assertEqual(self.line.did, [])   # nor once it shuts
        self.mic = True
        await self.ask("stop")
        self.assertEqual(self.line.did, ["stop"])

    async def test_nonsense_and_trouble_never_end_it(self):
        await self.serving()
        for odd in ("{", "[]", '{"id": 7, "what": "mute", "ts": 1}', '{"id": "q", "what": "quit", "ts": %f}' % time.time(),
                    '{"id": "z", "what": "mute", "ts": "now"}'):
            (signals.folder() / "ask.json").write_text(odd)
            await asyncio.sleep(0.02)
        self.line.breaks = True
        await self.ask("replay")
        await self.ask("stop")
        self.assertEqual(self.line.did, ["stop"])

    def test_typed_at_the_mac(self):
        with mock.patch("builtins.print"):
            self.assertEqual(orb.main(["mute"]), 0)
            self.assertTrue(orb.was_muted())  # it holds even with the assistant stopped
            self.assertEqual(json_state.read(signals.folder() / "ask.json", {})["what"], "mute")
            self.assertEqual(orb.main(["unmute"]), 0)
            self.assertFalse(orb.was_muted())
            for wrong in ([], ["quit"], ["mute", "now"]):
                self.assertEqual(orb.main(wrong), 2)

    def test_a_damaged_note_of_being_muted_isnt_muted(self):
        orb.keep_muted(True)
        for odd in ("{", "[]", '{"muted": "yes"}'):
            private_logs.write(private_logs.HOME / "orb" / "muted.json", odd)
            self.assertFalse(orb.was_muted(), odd)


class Alerts(Case):
    def beat(self, seen=True, at=None, pid=None):
        private_logs.owner_only(private_logs.HOME / "orb" / "window")
        json_state.write(private_logs.HOME / "orb" / "window" / "beat.json",
                         {"at": time.time() if at is None else at, "pid": os.getpid() if pid is None else pid, "seen": seen})

    def file(self, entry, end="json"):
        return private_logs.HOME / "orb" / "alerts" / f"{entry}.{end}"

    def orb_shows(self, after=0.05):
        """The orb, saying it has whatever was left on the screen."""
        def look():
            wait_for(lambda: self.file(A).exists())
            time.sleep(after)
            self.file(A, "shown").write_text(json.loads(self.file(A).read_text())["go"])
        t = threading.Thread(target=look)
        t.start()
        self.addCleanup(t.join)

    def test_only_shown_when_the_orb_says_so(self):
        self.beat()
        self.orb_shows()
        self.assertTrue(orb.show_alert("Hi", "there", entry=A))
        self.assertFalse(orb.show_alert("Hi", "there", entry=A, wait_s=0.1))      # the last time's word doesn't count
        self.assertTrue(self.file(A).exists())                  # left for it all the same

    def test_an_orb_that_isnt_there_isnt_waited_for(self):
        for why, how in (("never up", None), ("quit", {"pid": 999_999_99}), ("hung", {"at": time.time() - 60}),
                         ("locked", {"seen": False}), ("nonsense", {"at": "now"}), ("odd", {"pid": True})):
            if how:
                self.beat(**how)
            began = time.monotonic()
            self.assertFalse(orb.show_alert("Hi", "there", entry=A), why)
            self.assertLess(time.monotonic() - began, 1, why)
            self.assertTrue(self.file(A).exists(), why)         # it's there when the orb is back

    def test_what_is_left_is_short_plain_and_blanked(self):
        orb.leave_alert("t" * 500, "the wifi password: Fake#Pass2049\n" + "so on " * 900, entry="../../../oops")
        [d] = orb._all().values()
        self.assertEqual(len(d["title"]), orb.TITLE_MAX)
        self.assertTrue(orb.TEXT_MAX - 20 < len(d["text"]) <= orb.TEXT_MAX)
        self.assertNotIn("Fake#Pass2049", d["text"])
        self.assertRegex(d["id"], r"^[0-9a-f]{12}$")

    def test_a_newer_one_takes_the_last_ones_place(self):
        orb.leave_alert("Down", "x", entry=A, tag="watchdog")
        orb.leave_alert("Back", "x", entry=B, tag="watchdog")
        self.assertEqual([d["title"] for d in orb._all().values()], ["Back"])
        orb.leave_alert("Someone tried a key", "x", entry=A, tag="keys", security=True)
        orb.leave_alert("Another", "x", entry="c" * 12, tag="keys", security=True)
        self.assertEqual(len(orb._all()), 3)                    # but never a security alert's

    def test_closing_one_opens_it_in_messages(self):
        entry = messages.record(hh.MAC, "Something stopped", "x")
        other = messages.record(hh.MAC, "Something else", "x")
        for e in (entry, other):
            orb.leave_alert("t", "x", entry=e)
        self.file(entry, "closed").write_text("")
        self.assertEqual(orb.sweep(), 1)
        self.assertEqual((messages.is_read(hh.MAC, entry), messages.is_read(hh.MAC, other)), (True, False))
        self.assertEqual(list(orb._all()), [other])
        self.assertFalse(self.file(entry, "closed").exists())
        messages.set_read(hh.MAC, [other])    # opened somewhere else
        orb.sweep()
        self.assertEqual(orb._all(), {})

    def test_a_security_alert_closed_there_is_still_the_owners_to_see(self):
        entry = messages.record(hh.MAC, "Someone tried a key", "x", security=True)
        orb.leave_alert("t", "x", entry=entry, security=True)
        self.file(entry, "closed").write_text("")
        orb.sweep()
        self.assertEqual([m["id"] for m in messages.waiting_for_owner()], [entry])

    def test_one_closed_that_couldnt_be_marked_is_tried_again(self):
        entry = messages.record(hh.MAC, "Something stopped", "x")
        orb.leave_alert("t", "x", entry=entry)
        self.file(entry, "closed").write_text("")
        with mock.patch.object(messages, "set_read"):           # it didn't take
            orb.sweep()
        self.assertTrue(self.file(entry, "closed").exists())
        orb.sweep()
        self.assertTrue(messages.is_read(hh.MAC, entry))

    def test_a_close_waits_for_a_list_that_cant_be_read(self):
        entry = messages.record(hh.MAC, "Something stopped", "x")
        orb.leave_alert("t", "x", entry=entry)
        self.file(entry, "closed").write_text("")
        with mock.patch.object(messages.json_state, "load_list", side_effect=json_state.Unreadable("damaged")):
            self.assertEqual(orb.sweep(), 0)
        self.assertTrue(self.file(entry, "closed").exists())
        orb.sweep()
        self.assertTrue(messages.is_read(hh.MAC, entry))

    def test_one_closed_just_before_it_repeats_stays_closed(self):
        entry = messages.record(hh.MAC, "Bins", "x")
        orb.leave_alert("Bins", "x", entry=entry)
        self.file(entry, "closed").write_text("")
        self.assertTrue(orb.show_alert("Bins", "x", entry=entry))         # so macOS doesn't show it either
        self.assertTrue(messages.is_read(hh.MAC, entry))
        self.assertEqual(orb._all(), {})

    def test_too_many_never_push_out_a_security_alert(self):
        orb.leave_alert("Someone tried a key", "x", entry=A, security=True)
        for n in range(orb.MOST):
            orb.leave_alert(str(n), "x")
        self.assertEqual(orb.sweep(), 1)
        self.assertIn(A, orb._all())

    def test_old_ones_and_too_many_leave(self):
        for n in range(orb.MOST + 3):
            orb.leave_alert(str(n), "x")
        self.assertEqual(orb.sweep(), 3)
        self.assertEqual(orb.sweep(time.time() + orb.KEPT_S - 60), 0)
        self.assertEqual(orb.sweep(time.time() + orb.KEPT_S + 120), orb.MOST)

    def test_a_folder_it_cant_use_is_only_noted(self):
        with mock.patch.object(orb.json_state, "write", side_effect=OSError("full")), mock.patch.object(orb, "log") as log:
            self.assertIsNone(orb.leave_alert("secret plans", "x"))
            self.assertFalse(orb.show_alert("secret plans", "x"))
        self.assertEqual(log.call_count, 1)
        self.assertNotIn("secret plans", str(log.call_args_list))


if __name__ == "__main__":
    unittest.main()
