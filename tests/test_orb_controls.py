# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the orb's buttons ask for, the alerts it shows and its panels, from the
assistant's side. The orb's own side is in test_orb_pages.py, which also checks
the two agree. Nothing is shown or said."""
import asyncio
import copy
import json
import os
import threading
import time
import unittest
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests.test_walls import Case

from assistant import canvas, cards, household as hh, json_state, messages, orb_controls as orb, private_logs, signals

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


class Panels(Case):
    """The document that's up, what's typed in a panel, and what's said about one."""
    DOC = {"title": "Packing list", "blocks": [{"type": "card", "panel": "weather"}, {"type": "paragraph", "text": "Take socks."}]}

    def setUp(self):
        super().setUp()
        self.weather = "Sunny"
        cards.register("weather", lambda _card, _line, now: {"text": self.weather, "as_of": 1_700_000_000})
        self.addCleanup(cards.unregister, "weather")
        patch = mock.patch.object(hh, "may", return_value=True)            # the owner lets the Mac have documents
        patch.start()
        self.addCleanup(patch.stop)
        self.now = time.time()
        self.paper = orb.Paper()

    def up(self):
        rec = canvas.save(hh.MAC, canvas.check(copy.deepcopy(self.DOC)))
        canvas.put_up(hh.MAC, rec["id"], rec["version"])
        return rec

    def file(self, name):
        return json_state.read(signals.folder() / name, None)

    def says(self, name, **what):
        json_state.write(signals.folder() / name, what)

    def orb_up(self, *panels, seen=True):
        folder = private_logs.HOME / "orb" / "window"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "beat.json").write_text(json.dumps(
            {"at": time.time(), "pid": os.getpid(), "seen": seen, "panels": list(panels)}))

    def test_what_is_up_is_laid_out_for_the_orb(self):
        self.paper.look(self.now)
        self.assertIsNone(self.file("document.json"))
        rec = self.up()
        self.paper.look(self.now)
        laid = self.file("document.json")
        self.assertRegex(laid["key"], rf"^{rec['id']}:1:[\d.]+$")
        self.assertEqual((laid["title"], laid["blocks"][0]["text"], laid["blocks"][1]["text"]), ("Packing list", "Sunny", "Take socks."))
        canvas.take_down(hh.MAC)
        self.paper.look(self.now)
        self.assertIsNone(self.file("document.json"))

    def test_its_figures_are_looked_at_again(self):
        self.up()
        self.paper.look(self.now)
        first, self.weather = self.file("document.json"), "Rain"
        self.paper.look(self.now + orb.CARDS_EVERY_S - 1)
        self.assertEqual(self.file("document.json"), first)
        self.paper.look(self.now + orb.CARDS_EVERY_S)
        later = self.file("document.json")
        self.assertEqual((later["key"], later["blocks"][0]["text"]), (first["key"], "Rain"))
        self.assertNotEqual(later["go"], first["go"])

    def test_drawn_only_when_the_orb_says_that_very_drawing_is(self):
        self.up()
        self.paper.look(self.now)
        laid = self.file("document.json")

        def drawn():
            return canvas.drawn(hh.MAC, canvas.on_screen(hh.MAC)[0]["id"])
        for wrong in ({"key": laid["key"], "go": "another"}, {"key": "another", "go": laid["go"]}):
            self.says("document_drawn.json", **wrong, at=self.now)
            self.paper.look(self.now)
            self.assertIsNone(drawn())
        self.says("document_drawn.json", key=laid["key"], go=laid["go"], at=self.now + 1)
        self.paper.look(self.now + 1)
        self.assertEqual((drawn()["version"], drawn()["cards"]), (1, [{"panel": "weather", "key": "", "text": "Sunny"}]))

    def test_closed_there_it_comes_down_and_another_stays(self):
        self.up()
        self.paper.look(self.now)
        old = self.file("document.json")["key"]
        self.says("document_closed.json", key=old)
        self.up()                             # went up just as the first was closed
        self.paper.look(self.now)
        self.assertIsNotNone(canvas.on_screen(hh.MAC))
        self.says("document_closed.json", key=self.file("document.json")["key"])
        self.paper.look(self.now)
        self.assertIsNone(canvas.on_screen(hh.MAC))
        self.assertIsNone(self.file("document.json"))

    def test_one_nobody_closes_leaves_after_a_day(self):
        self.up()
        self.paper.look(self.now + orb.DOCUMENT_KEPT_S - 60)
        self.assertIsNotNone(self.file("document.json"))
        self.paper.look(self.now + orb.DOCUMENT_KEPT_S + 60)
        self.assertIsNone(canvas.on_screen(hh.MAC))

    def test_changed_since_it_was_sent_the_drawing_stays_as_it_was(self):
        rec = self.up()
        self.paper.look(self.now)
        laid = self.file("document.json")
        canvas.save(hh.MAC, canvas.check({**copy.deepcopy(self.DOC), "title": "Changed"}), update=rec["id"])
        self.paper.look(self.now + 60)
        self.assertEqual(self.file("document.json"), laid)
        orb.Paper().look(self.now + 61)       # and after a restart
        self.assertEqual(self.file("document.json"), laid)
        (signals.folder() / "document.json").unlink()
        orb.Paper().look(self.now + 62)       # what was sent is gone: nothing, rather than what wasn't sent
        self.assertIsNone(self.file("document.json"))

    def test_a_line_without_documents_has_none_there(self):
        self.up()
        self.paper.look(self.now)
        with mock.patch.object(hh, "may", return_value=False):
            self.paper.look(self.now)
        self.assertIsNone(self.file("document.json"))

    def typed(self, name, **what):
        folder = signals.folder() / "typed"
        folder.mkdir(parents=True, exist_ok=True)
        json_state.write(folder / f"{name}.json", {"text": "hello", "about": "", "began": self.now - 1, "ts": self.now, **what})

    def test_what_is_typed_is_taken_once_in_order(self):
        self.typed("a2", text="second", about="document")
        self.typed("b1", text="first", ts=self.now - 1, began=self.now - 3)
        self.assertEqual([(d["text"], d["about"], d["began"]) for d in orb.take_typed(self.now)],
                         [("first", "", self.now - 3), ("second", "document", self.now - 1)])
        self.assertEqual(orb.take_typed(self.now), [])
        self.assertEqual(list((signals.folder() / "typed").glob("*.json")), [])

    def test_old_ones_and_nonsense_are_dropped(self):
        self.typed("a1", ts=self.now - orb.TYPED_KEPT_S - 1)
        self.typed("a2", text="  ")
        self.typed("a3", text=5)
        self.typed("a4", ts="now")
        (signals.folder() / "typed" / "a5.json").write_text("{")
        self.assertEqual(orb.take_typed(self.now), [])
        self.assertEqual(list((signals.folder() / "typed").glob("*.json")), [])
        self.typed("late", ts=self.now - orb.ASK_FRESH_S - 1)              # the Mac slept: the orb takes it back and says so
        self.assertEqual(orb.take_typed(self.now), [])
        (signals.folder() / "typed" / "late.json").unlink()
        self.typed("a6", began=self.now + 50, text="x" * 9000)             # begun after it was sent: when it was sent
        (one,) = orb.take_typed(self.now)
        self.assertEqual((one["began"], len(one["text"])), (self.now, orb.TYPED_MOST))

    def test_one_the_orb_took_back_first_isnt_acted_on(self):
        self.typed("a1")
        path = signals.folder() / "typed" / "a1.json"
        real = json_state.read

        def read(p, *rest):
            got = real(p, *rest)
            if p == path:
                path.unlink()                 # the orb's side, in between
            return got
        with mock.patch.object(json_state, "read", side_effect=read):
            self.assertEqual(orb.take_typed(self.now), [])

    def test_only_a_panel_thats_there_is_told_anything(self):
        self.assertFalse(orb.may_tell("show"))
        self.orb_up()
        self.assertEqual((orb.may_tell("show", "conversation"), orb.may_tell("close")), (True, False))
        self.orb_up("document", "nonsense")
        self.assertEqual(orb.panels_up(), ["document"])
        self.assertTrue(orb.may_tell("close") and orb.may_tell("bigger", "document"))
        self.assertFalse(orb.may_tell("close", "conversation"))
        self.orb_up("document", seen=False)
        self.assertFalse(orb.may_tell("close") or orb.may_tell("show"))
        self.assertTrue(orb.tell_panel("close", "document"))
        got = self.file("panel.json")
        self.assertEqual((got["do"], got["which"]), ("close", "document"))
        self.assertFalse(orb.tell_panel("explode") or orb.tell_panel("close", "the orb"))


class HearsWhatIsTyped(Case, unittest.IsolatedAsyncioTestCase):
    async def test_and_goes_on_after_trouble(self):
        got, stop = [], asyncio.Event()
        rounds = [OSError("boom"), [{"text": "hello", "began": 5.0, "about": "document"}]]

        def take():
            r = rounds.pop(0) if rounds else []
            if isinstance(r, Exception):
                raise r
            return r
        with mock.patch.object(orb, "take_typed", side_effect=take):
            task = asyncio.ensure_future(orb.hear_typed(lambda *a: got.append(a), stop, every_s=0.005))
            await asyncio.sleep(0.05)
            stop.set()
            await asyncio.wait_for(task, 5)
        self.assertEqual(got, [("hello", 5.0, "document")])

    async def test_a_document_that_wont_lay_out_is_noted_once(self):
        stop = asyncio.Event()
        with mock.patch.object(orb.Paper, "look", side_effect=OSError("boom")) as look, mock.patch.object(orb, "log") as log:
            task = asyncio.ensure_future(orb.keep_paper(stop, every_s=0.005))
            await asyncio.sleep(0.05)
            stop.set()
            await asyncio.wait_for(task, 5)
        self.assertGreater(look.call_count, 1)
        self.assertEqual(log.call_count, 1)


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
