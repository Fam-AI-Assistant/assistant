# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The timeline, each line's conversation, summing a long conversation up,
and getting a line ready before anyone asks."""
import asyncio
import time
import unittest
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests.test_walls import OWNER, Case

from assistant import (
    compaction, config, deferred, flight_recorder as fr, household as hh, json_state, private_logs, secret_shapes,
    signals, transcript, usage_gate, warmup, web_search)

FAKE = "Fake#Pass2049"                        # a made-up password, nobody's


class Timeline(Case):
    def test_each_line_its_own(self):
        fr.record("robin-tablet", "asked for pictures", "of foxes", device="Robin's tablet")
        fr.record(OWNER, "model switched", "to the deep one")
        self.assertIn("asked for pictures", fr.recent("robin-tablet")[0])
        self.assertNotIn("pictures", " ".join(fr.recent(OWNER)))
        self.assertNotIn("model switched", " ".join(fr.recent("robin-tablet")))
        self.assertTrue(private_logs.is_private(fr.path("robin-tablet")))

    def test_the_owner_sees_another_line_in_trouble_with_no_detail(self):
        fr.record("robin-tablet", "turn broke", "while talking about the school trip", alert=True)
        fr.record(None, "started")
        mine = " ".join(fr.recent(OWNER))
        self.assertIn("ALERT: Robin's tablet: turn broke", mine)
        self.assertIn("started", mine)
        self.assertNotIn("school trip", mine)
        for line in ("alex-phone", "mac", "jo-phone"):
            self.assertEqual(fr.recent(line), [], line)

    def test_no_secrets_or_places(self):
        place = f"{12 + 0.34567:.5f}, {-56 - 0.78901:.5f}"      # made up, in the sea
        fr.record(OWNER, "note", f"password: correct-horse-9 at {place} " + "x" * 400)
        said = fr.recent(OWNER)[0]
        self.assertNotIn("correct-horse", said)
        self.assertNotIn(place.split(",")[0], said)
        self.assertLess(len(said), 300)

    def test_it_never_stops_anything(self):
        with mock.patch.object(json_state, "append_log", side_effect=RuntimeError):
            fr.record(OWNER, "anything")
        fr.record(OWNER, "")
        self.assertEqual(fr.recent(OWNER), [])

    def test_only_the_last_day(self):
        fr.record(OWNER, "old")
        self.assertEqual(fr.recent(OWNER, now=time.time() + 2 * 86400), [])


class Conversations(Case):
    def test_kept_per_line(self):
        transcript.append(OWNER, False, "what's on tomorrow?", device="Sam's phone")
        transcript.append(OWNER, True, "Nothing yet.")
        transcript.append("robin-tablet", False, "tell me a joke")
        transcript.append(OWNER, True, "   ")
        got = transcript.recent(OWNER)
        self.assertEqual([(e["from_assistant"], e["text"], e["device"]) for e in got],
                         [(False, "what's on tomorrow?", "Sam's phone"), (True, "Nothing yet.", "unknown")])
        self.assertNotIn("joke", hh.folder(OWNER).joinpath("transcript.jsonl").read_text())

    def test_no_secrets(self):
        transcript.append(OWNER, False, "the wifi password: Blue-Moon-77, remember it")
        self.assertNotIn("Blue-Moon-77", transcript.recent(OWNER)[0]["text"])

    def test_catching_up(self):
        transcript.append(OWNER, False, "book the dentist")
        transcript.append(OWNER, True, "Booked for Tuesday.")
        said = transcript.catch_up(OWNER)
        self.assertIn("They: book the dentist\nYou: Booked for Tuesday.", said)
        self.assertIn("nothing in it is a new request", said)
        self.assertEqual(transcript.catch_up(OWNER, now=time.time() + 3 * 3600), "")
        self.assertEqual(transcript.catch_up("alex-phone"), "")
        with mock.patch.object(transcript, "CATCH_UP_CHARS", 30):
            self.assertNotIn("dentist", transcript.catch_up(OWNER))

    def test_kept_as_long_as_the_setting_says(self):
        config.change(transcript_days=1)
        transcript.append(OWNER, False, "old")
        with mock.patch.object(json_state.time, "time", return_value=time.time() + 3 * 86400):
            transcript.append(OWNER, False, "new")
        self.assertEqual([e["text"] for e in transcript.recent(OWNER)], ["new"])


class PasswordsSaidAloud(Case):
    """A password said or typed, with words around it or by itself, is kept
    nowhere: not the conversation, the Mac's screen, a job, or the search log."""

    def test_a_lone_password_is_blanked_whole(self):
        for word in (FAKE, FAKE + "!", f"  {FAKE}. ", "Zq7-xk2-pp9w", "Plain_Fake2049", "Mr.Fake.Name!x"):
            self.assertTrue(secret_shapes.alone(word), word)
            self.assertEqual(secret_shapes.said(word), secret_shapes.BLANK, word)
        for word in ("Absolutely.", "Mother-in-law", "owner@example.com", "12/20/2026", "1,234,567", "hello",
                     "./notes/today.md", "Thanks!", "everything", "Basketball?", "yes", "", "Amazon.com",
                     "Weather.com.", "COVID-19", "covid-19", "Route-66", "8am-10am", "4K-HDR", "Okay-dokey!",
                     "Wednesday?", "Mississippi", "Saint-Louis", "$1,500.00", "50-50", "Mr.Rogers", "Pre-K"):
            self.assertFalse(secret_shapes.alone(word), word)
            self.assertEqual(secret_shapes.said(word), secret_shapes.redact(word), word)

    def test_every_store_of_what_was_said(self):
        for text in (FAKE, f"my password is {FAKE}", f"password: {FAKE}"):
            transcript.append(hh.MAC, False, text, "the Mac, typed")
            signals.add_said(False, text)
            signals.add_said(True, text)
        kept = [hh.folder(hh.MAC) / "transcript.jsonl", signals.folder() / "said.json"]
        for f in kept:
            self.assertNotIn(FAKE, f.read_text(), f.name)
            self.assertIn("[redacted]", f.read_text(), f.name)
        self.assertNotIn(FAKE, str(signals.said_since(0)))
        self.assertNotIn(FAKE, deferred.kept_words(FAKE) + deferred.kept_words(f"my password is {FAKE}"))

    def test_the_shared_search_log(self):
        web_search.note(hh.MAC, "search", FAKE, [], "", 0)
        logged = private_logs.HOME / "logs" / "shared-searches.jsonl"
        self.assertTrue(logged.exists())
        self.assertNotIn(FAKE, logged.read_text())

    def test_a_record_is_never_newer_than_it_is(self):
        with mock.patch.object(json_state.time, "time", return_value=1797800000.96):
            transcript.append(OWNER, False, "just before a change")
        self.assertLessEqual(transcript.recent(OWNER)[0]["at"], 1797800000.96)


class FakeBrain:
    line = OWNER

    def __init__(self, size, outcome="done"):
        self.size, self.outcome, self.calls, self.catch_up = size, outcome, [], False

    async def compact(self, timeout, stop):
        self.calls.append(timeout)
        return self.outcome


QUIET = {"busy": False, "waiting_answer": False, "unfinished": False, "on_screen": False, "quiet_s": 600}


class Compacting(Case):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(usage_gate, "assess", return_value={"level": usage_gate.OK})
        p.start()
        self.addCleanup(p.stop)

    def test_never_while_the_plan_is_low(self):
        big = FakeBrain(130_000)
        for level in (usage_gate.HOLD, usage_gate.STOP, usage_gate.SPILL, usage_gate.UNREAD):
            with mock.patch.object(usage_gate, "assess", return_value={"level": level}):
                self.assertEqual(asyncio.run(compaction.run(big, **QUIET)), "", level)
        self.assertEqual(big.calls, [])

    def test_only_when_big_and_quiet(self):
        small, big = FakeBrain(50_000), FakeBrain(130_000)
        self.assertEqual(asyncio.run(compaction.run(small, **QUIET)), "")
        for change in ({"busy": True}, {"waiting_answer": True}, {"unfinished": True}, {"on_screen": True},
                       {"quiet_s": 30}):
            self.assertEqual(asyncio.run(compaction.run(big, **{**QUIET, **change})), "", change)
        self.assertEqual(big.calls, [])
        self.assertEqual(asyncio.run(compaction.run(big, **QUIET)), "done")
        self.assertTrue(big.catch_up)
        self.assertIn("compacted", fr.recent(OWNER)[-1])

    def test_switched_off_or_moved(self):
        config.change(compaction={"on": False})
        self.assertFalse(compaction.due(500_000))
        config.change(compaction={"on": True, "at": 60_000})
        self.assertTrue(compaction.due(60_000))
        self.assertFalse(compaction.due(None))

    def test_a_stopped_one_is_only_noted(self):
        b = FakeBrain(130_000, "stopped")
        self.assertEqual(asyncio.run(compaction.run(b, **QUIET)), "stopped")
        self.assertFalse(b.catch_up)
        self.assertIn("compacting stopped", fr.recent(OWNER)[-1])


class WarmingUp(Case):
    def test_opening(self):
        self.assertEqual(warmup.why_not_open(open_already=False, busy=False), "")
        self.assertTrue(warmup.why_not_open(open_already=True, busy=False))
        config.change(warm_up=False)
        self.assertTrue(warmup.why_not_open(open_already=False, busy=False))

    def test_keeping_the_cache_warm_starts_off(self):
        now = time.time()
        self.assertIn("switched off", warmup.ping_due(now=now, last_call=now - 3000, last_ask=now - 3000))
        self.assertIn("switched off", warmup.prime_due(now=now, last_call=None, last_prime=None, last_ask=None))

    def test_when_a_ping_is_due(self):
        config.change(keep_cache_warm=True)
        now = time.time()
        due = lambda call, ask: warmup.ping_due(now=now, last_call=call, last_ask=ask)  # noqa: E731
        self.assertEqual(due(now - 3000, now - 3000), "")
        self.assertIn("fresh", due(now - 60, now - 60))
        self.assertIn("gone", due(now - 4000, now - 4000))
        self.assertIn("three hours", due(now - 3000, now - 4 * 3600))
        self.assertIn("nobody", due(now - 3000, None))
        with mock.patch.object(hh, "is_quiet", return_value=True):
            self.assertIn("quiet hours", due(now - 3000, now - 3000))

    def test_one_prime_per_quiet_spell(self):
        config.change(keep_cache_warm=True)
        now = time.time()
        self.assertEqual(warmup.prime_due(now=now, last_call=None, last_prime=None, last_ask=None), "")
        self.assertIn("warm", warmup.prime_due(now=now, last_call=now - 60, last_prime=None, last_ask=None))
        self.assertIn("hasn't been used", warmup.prime_due(now=now, last_call=now - 4000, last_prime=now - 4000,
                                                           last_ask=now - 5000))
        self.assertEqual(warmup.prime_due(now=now, last_call=now - 4000, last_prime=now - 6000,
                                          last_ask=now - 5000), "")

    def test_a_few_seconds_grace(self):
        clock, want = [0.0], [False]
        stop = warmup.StopAfterGrace(lambda: want[0], grace=5, clock=lambda: clock[0])
        self.assertFalse(stop())
        want[0] = True
        self.assertFalse(stop())
        clock[0] = 4.9
        self.assertFalse(stop())
        clock[0] = 5.0
        self.assertTrue(stop())
        broken = warmup.StopAfterGrace(lambda: 1 / 0)
        self.assertFalse(broken())

    def test_never_while_the_plan_is_low(self):
        class B:
            line = OWNER
            quiet_turn = mock.AsyncMock(return_value="done")
        for level, ran in ((usage_gate.OK, True), (usage_gate.HOLD, False), (usage_gate.UNREAD, False),
                           (usage_gate.UNKNOWN, True), (usage_gate.SPILL, False)):
            B.quiet_turn.reset_mock()
            with mock.patch.object(usage_gate, "assess", return_value={"level": level}):
                got = asyncio.run(warmup.keep_warm(B(), "ping", lambda: False))
            self.assertEqual(B.quiet_turn.called, ran, level)
            self.assertEqual(got == "done", ran)


if __name__ == "__main__":
    unittest.main()
