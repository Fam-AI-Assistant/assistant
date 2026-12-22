# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The plan's meters, the gate that holds background work, sizing a crowd of
helpers, and the record of what each turn used."""
import asyncio
import copy
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests.test_brain import SID, Claude, Conversation, done, words
from tests.test_walls import OWNER, Case

from claude_agent_sdk import AssistantMessage, ResultMessage, TextBlock

from assistant import (
    brain, config, fanout_guard, household as hh, private_logs, signals, usage_gate as gate, usage_log, usage_meters as
    meters)

NOW = 1_900_000_000.0
RAW = {"subscription_type": "max", "rate_limits": {
    "five_hour": {"utilization": 41, "utilization_precise": 41.5, "resets_at": "2030-03-17T19:00:00+00:00"},
    "seven_day": {"utilization": 20, "resets_at": "2030-03-21T17:00:00+00:00"},
    "limits": [{"kind": "session", "percent": 41}, {"kind": "weekly_scoped", "percent": 12, "scope_key": "fable",
                                                    "resets_at": "2030-03-21T17:00:00+00:00"}],
    "extra_usage": {"is_enabled": True, "monthly_limit": 5000, "used_credits": 1234, "currency": "USD",
                    "decimal_places": 2}}}


def reading(five=40.0, week=20.0, at=NOW, extra=None, extra_on=False, resets=NOW + 3600, **more):
    r = {"at": at, "five_hour": {"pct": five, "resets": resets}, "week": {"pct": week, "resets": NOW + 86400 * 3},
         "extra_on": extra_on, **more}
    if extra:
        r.update(extra=extra, extra_on=True)
    return r


class Meters(Case):
    def test_reading_an_answer(self):
        got = meters.parse(RAW, NOW)
        self.assertEqual((got["plan"], got["five_hour"]["pct"], got["week"]["pct"]), ("max", 41.5, 20.0))
        self.assertEqual(got["models"], [{"model": "fable", "pct": 12.0, "resets": got["week"]["resets"]}])
        self.assertEqual(got["extra"], {"used": 12.34, "cap": 50.0, "currency": "USD"})
        self.assertTrue(got["extra_on"])
        self.assertIsNone(meters.parse({"rate_limits": {}}, NOW))
        self.assertIsNone(meters.parse("nonsense", NOW))
        odd = copy.deepcopy(RAW)
        odd["rate_limits"]["five_hour"] = {"utilization": 250}
        odd["rate_limits"]["extra_usage"] = {"is_enabled": False}
        got = meters.parse(odd, NOW)
        self.assertEqual((got["five_hour"]["pct"], got["extra_on"], "extra" in got), (100.0, False, False))

    def test_a_fresh_reading_is_kept_and_reused(self):
        asks = []

        async def ask():
            asks.append(1)
            return RAW
        with mock.patch.object(meters, "_ask", ask):
            got = meters.fresh()
            self.assertEqual(got["five_hour"]["pct"], 41.5)
            meters.fresh()
            self.assertEqual(len(asks), 1)
        self.assertEqual(len(meters.history()), 1)
        self.assertTrue(private_logs.is_private(meters.folder() / "meters.json"))

    def test_when_it_cant_be_read(self):
        async def broken():
            raise ConnectionError
        with mock.patch.object(meters, "_ask", broken):
            self.assertIsNone(meters.fresh())
            since = meters.trouble()["since"]
            self.assertIsNone(meters.fresh())             # too soon to try again
            self.assertEqual(meters.trouble()["since"], since)
        with mock.patch.object(meters, "_ask", mock.AsyncMock(return_value=RAW)):
            with mock.patch.object(meters.time, "time", return_value=time.time() + 120):
                self.assertIsNotNone(meters.fresh())
        self.assertEqual(meters.trouble(), {})

    def test_on_the_macs_screen_only_when_switched_on(self):
        with mock.patch.object(signals, "set_plan_use") as shown:
            meters.show(meters.parse(RAW, NOW))
            shown.assert_not_called()
            with mock.patch.dict(config.CFG, {"show_usage": True}):
                meters.show(meters.parse(RAW, NOW))
            self.assertEqual(shown.call_args_list[0].args[:2], ("five_hour", 0.415))
            self.assertEqual(shown.call_args_list[0].args[3], NOW)          # and when it was read

    def test_kept_current_for_the_screen(self):
        asked, now = [], time.time()

        async def ask():
            asked.append(1)
            return RAW
        with mock.patch.object(meters, "_ask", ask), mock.patch.object(meters, "show") as shown:
            at = meters.keep_shown(180, None, now)
            self.assertEqual(len(asked), 1)
            shown.assert_called()
            shown.reset_mock()
            self.assertEqual(meters.keep_shown(180, at, now + 60), at)       # new enough, and already there
            shown.assert_not_called()
            self.assertEqual(meters.keep_shown(180, None, now + 60), at)     # the program started again: shown, not read
            self.assertEqual((len(asked), shown.call_count), (1, 1))
            with mock.patch.object(meters.time, "time", return_value=now + 400):
                meters.keep_shown(180, at)
            self.assertEqual(len(asked), 2)

    def test_one_that_cant_be_read_isnt_asked_for_every_half_minute(self):
        asked, now = [], time.time()

        async def broken():
            asked.append(1)
            raise ConnectionError
        with mock.patch.object(meters, "_ask", broken), mock.patch.object(meters, "show") as shown:
            for s in range(0, 300, 30):
                self.assertIsNone(meters.keep_shown(180, None, now + s))
        self.assertEqual(len(asked), 1)
        shown.assert_not_called()


class Gate(Case):
    def level(self, r, **kw):
        return gate.assess(NOW, r, **kw)["level"]

    def test_the_levels(self):
        self.assertEqual(self.level(reading()), gate.OK)
        held = gate.assess(NOW, reading(five=80))
        self.assertEqual((held["level"], held["until"]), (gate.HOLD, NOW + 3600))
        self.assertEqual(self.level(reading(week=92)), gate.STOP)
        self.assertEqual(self.level(reading(five=100)), gate.STOP)                # nothing would be billed
        self.assertEqual(self.level(reading(five=100, extra={"used": 3, "cap": 50})), gate.SPILL)
        self.assertEqual(self.level(reading(five=100, extra={"used": 50, "cap": 50})), gate.STOP)
        self.assertEqual(self.level(reading(five=100, extra={"used": 999, "cap": None})), gate.SPILL)
        self.assertEqual(self.level(reading(five=95, resets=NOW - 1)), gate.OK)   # that window has started again

    def test_no_current_reading(self):
        old = reading(at=NOW - 3600, extra_on=None)
        got = gate.assess(NOW, old)
        self.assertEqual((got["level"], got["five_hour"], got["last_seen"]["five_hour"]), (gate.UNREAD, None, 40.0))
        self.assertEqual(self.level(reading(at=NOW - 3600, extra_on=False)), gate.UNKNOWN)
        with mock.patch.object(meters, "fresh", return_value=None):
            self.assertEqual(gate.assess(NOW)["level"], gate.UNREAD)

    def test_switched_off_and_settings_that_dont_fit(self):
        config.change(usage_gate={"on": False})
        self.assertEqual(self.level(reading(week=99)), gate.OFF)
        config.change(usage_gate={"on": True, "hold_at": 50, "stop_at": 40})
        self.assertEqual(gate.settings()["stop_at"], 50)
        self.assertEqual(self.level(reading(five=55)), gate.STOP)
        with self.assertRaises(ValueError):
            config.change(usage_gate={"hold_at": 500})

    def test_who_may_start(self):
        ok, held, stop, spill = (gate.assess(NOW, r) for r in (
            reading(), reading(five=80), reading(week=95), reading(five=100, extra={"used": 1, "cap": None})))
        self.assertTrue(gate.may_start(ok))
        self.assertFalse(gate.may_start(held, now=NOW))
        self.assertTrue(gate.may_start(held, now=NOW + 3601))
        self.assertTrue(gate.may_start(held, said_now_at=NOW, now=NOW))
        self.assertTrue(gate.may_start(stop, said_now_at=NOW))
        self.assertFalse(gate.may_start(spill, said_now_at=NOW))
        unread = gate.assess(NOW, reading(at=NOW - 3600, extra_on=None))
        self.assertFalse(gate.may_start(unread))
        self.assertFalse(gate.may_start(unread, said_now_at=unread["since"] - 10))   # said before it went quiet
        self.assertTrue(gate.may_start(unread, said_now_at=unread["since"] + 10))
        billing = gate.assess(NOW, reading(at=NOW - 3600, five=100, extra={"used": 1, "cap": None}))
        self.assertFalse(gate.may_start(billing, said_now_at=NOW))

    def test_numbers_only_for_the_owner(self):
        held = gate.assess(NOW, reading(five=80))
        self.assertIn("80%", gate.why(held, True))
        self.assertNotRegex(gate.why(held, False), r"\d+%")
        self.assertEqual(gate.why(gate.assess(NOW, reading()), True), "")
        with mock.patch.object(meters, "fresh", return_value=reading(at=time.time(), five=12)):
            self.assertIn("12%", gate.plan_words(OWNER))
            for line in ("mac", "alex-phone", "robin-tablet", "nobody", None):
                self.assertEqual(gate.plan_words(line), "How much of the plan is used is for the owner to see.")

    def test_said_once(self):
        spill = gate.assess(NOW, reading(five=100, extra={"used": 1, "cap": None}))
        self.assertIn("billed", gate.to_tell(spill, NOW))
        self.assertEqual(gate.to_tell(spill, NOW + 60), "")
        unread = gate.assess(NOW, reading(at=NOW - 1000, extra_on=None))
        self.assertEqual(gate.to_tell(unread, NOW), "")
        self.assertIn("can't read", gate.to_tell(unread, NOW + 3600))
        self.assertEqual(gate.to_tell(unread, NOW + 7200), "")
        self.assertEqual(gate.to_tell(gate.assess(NOW, reading()), NOW), "")

    def test_a_models_own_meter(self):
        r = reading(models=[{"model": "fable", "pct": 93.0, "resets": time.time() + 3600}])
        self.assertIn("Fable", gate.model_waits("claude-fable-5-2", gate.assess(NOW, r)))
        self.assertEqual(gate.model_waits("claude-opus-5-5", gate.assess(NOW, r)), "")


class Sizing(Case):
    def test_learned_from_this_households_own_windows(self):
        readings, records = [], []
        for i in range(4):
            end = NOW - (i + 1) * 6 * 3600
            readings.append({"at": end - 600, "five_hour": {"pct": 40.0, "resets": end}})
            records.append({"at": end - 3600, "dollars": 10.0, "line": OWNER})
        got = gate.calibrate(NOW, readings, records)
        self.assertEqual((got["k"], got["windows"]), (4.0, 3))     # the oldest began before the records did
        self.assertEqual(gate.calibrate(NOW, readings[:2], records)["windows"], 0)

    def test_before_anything_is_learned(self):
        with mock.patch.object(meters, "latest", return_value={"plan": "pro"}):
            self.assertEqual(gate.calibrate(NOW, [], [])["k"], gate.PER_DOLLAR["pro"])
        with mock.patch.object(meters, "latest", return_value=None):
            self.assertEqual(gate.calibrate(NOW, [], [])["k"], gate.PER_DOLLAR_UNKNOWN)

    def test_what_a_crowd_costs(self):
        big = gate.size(8, "claude-opus-5-5", "high", 85_000, k=1.0)
        self.assertEqual((big["helpers"], big["model"], big["pct"]), (8, "opus", round((8 + 25.5) * 1.2, 1)))
        self.assertLess(gate.size(8, "sonnet", "medium", 85_000, k=1.0)["pct"], big["pct"])

    def test_go_or_hold(self):
        ok = gate.assess(NOW, reading(five=50))
        with mock.patch.object(gate, "calibrate", return_value={"k": 1.0, "windows": 9}):
            self.assertTrue(gate.fanout(2, "sonnet", "medium", 1000, standing=ok)[0])
            go, why, got = gate.fanout(8, "opus", "high", 85_000, standing=ok)
            self.assertFalse(go)
            self.assertIn("would reach", why)
            self.assertTrue(gate.fanout(8, "opus", "high", 85_000, said_now_at=NOW, standing=ok)[0])
            self.assertFalse(gate.fanout(30, "fable", "max", 900_000, said_now_at=NOW, standing=ok)[0])
            self.assertFalse(gate.fanout(2, "haiku", "low", 10, standing=gate.assess(NOW, reading(five=80)))[0])

    def test_counting_what_theyll_read(self):
        d = Path(tempfile.mkdtemp(prefix="reading-"))
        (d / "a.py").write_text("x\n" * 10)
        (d / "b.bin").write_bytes(b"\0" * 100)
        (d / ".git").mkdir()
        (d / ".git" / "c").write_text("x\n" * 99)
        (d / "long.md").write_text("y" * 4500)
        private_logs.write(private_logs.HOME / "secrets" / "k", "z\n" * 50)
        self.assertEqual(gate.count_lines([d, private_logs.HOME]), 10 + 100)


class Guard(Case):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(gate, "assess", return_value={"level": gate.OK, "five_hour": 10.0})
        p.start()
        self.addCleanup(p.stop)
        k = mock.patch.object(gate, "calibrate", return_value={"k": 1.0, "windows": 9})
        k.start()
        self.addCleanup(k.stop)
        self.g = fanout_guard.FanoutGuard(OWNER, "claude-opus-5-5", "high")

    def test_one_helper_is_just_part_of_the_job(self):
        self.assertEqual(self.g.check("Agent", {}), "")
        self.assertEqual(self.g.check("Agent", {}), fanout_guard.ASK)
        self.assertEqual(self.g.helpers, 1)                  # a refused one doesn't count

    def test_sized_then_held_to_it(self):
        said = self.g.size({"helpers": 3, "model": "sonnet", "effort": "medium", "lines": 2000,
                            "question": "where is the reading list kept"})
        self.assertTrue(said.startswith("go"))
        self.assertEqual(self.g.check("Agent", {"model": "sonnet"}), "")
        self.assertIn("sized for sonnet", self.g.check("Agent", {"effort": "medium"}))   # the job's own model is dearer
        self.assertIn("medium effort", self.g.check("Agent", {"model": "haiku", "effort": "high"}))
        for _ in range(3):
            self.assertEqual(self.g.check("Task", {"model": "haiku", "effort": "low"}), "")
        self.assertIn("number 5", self.g.check("Agent", {"model": "haiku", "effort": "low"}))

    def test_a_hold_stays_a_hold(self):
        said = self.g.size({"helpers": 40, "model": "fable", "effort": "max", "lines": 900_000,
                            "question": "all of it"})
        self.assertIn("Don't start them", said)
        self.g.check("Agent", {})
        self.assertIn("said hold", self.g.check("Agent", {}))
        self.assertIn("said hold", self.g.check("Workflow", {}))
        self.g.said_now_at = time.time()
        stop = {"level": gate.STOP, "pct": 91.0, "five_hour": 91.0}
        with mock.patch.object(gate, "assess", return_value=stop):
            self.assertIn("said hold", self.g.check("Agent", {}))      # a yes doesn't skip the size check
            self.assertTrue(self.g.size({"helpers": 2, "model": "haiku", "effort": "low", "lines": 10,
                                         "question": "q"}).startswith("go on the owner's run it now"))
            self.assertEqual(self.g.check("Agent", {"model": "haiku", "effort": "low"}), "")
            self.g.said_now_at = None
            self.assertIn("running low", self.g.check("Agent", {"model": "haiku", "effort": "low"}))
        spill = {"level": gate.SPILL, "pct": 100.0, "five_hour": 100.0}
        self.g.said_now_at = time.time()
        with mock.patch.object(gate, "assess", return_value=spill):
            self.g.helpers = 0
            self.assertIn("billed", self.g.check("Agent", {"model": "haiku", "effort": "low"}))   # not even one

    def test_a_size_check_with_nothing_in_it(self):
        for given in ({}, {"helpers": "lots", "model": "opus", "question": "x"}, {"helpers": 2, "model": "gpt",
                                                                                   "question": "x"},
                      {"helpers": 2, "model": "opus"}):
            self.assertIn("Give" if "helpers" in given and given["helpers"] != "lots" else "Say", self.g.size(given))
        self.assertIsNone(self.g.sized)

    def test_unread_meters(self):
        self.g.check("Agent", {})
        self.g.size({"helpers": 3, "model": "haiku", "lines": 10, "question": "q"})
        with mock.patch.object(gate, "assess", return_value={"level": gate.UNREAD, "since": time.time()}):
            self.assertEqual(self.g.check("Agent", {"model": "haiku"}), "")
            self.assertIn("can't be read", self.g.check("Agent", {"model": "haiku"}))
        last = {"level": gate.UNREAD, "since": time.time(), "last_seen": {"spilling": True}}
        with mock.patch.object(gate, "assess", return_value=last):
            self.g.helpers = 0
            self.assertIn("billed", self.g.check("Agent", {"model": "haiku"}))

    def test_helpers_asked_for_together(self):
        import threading
        self.g.check("Agent", {})
        self.g.size({"helpers": 2, "model": "haiku", "effort": "low", "lines": 10, "question": "q"})
        slow = lambda **_: (time.sleep(0.02), {"level": gate.OK, "five_hour": 10.0})[1]  # noqa: E731
        got = []
        with mock.patch.object(gate, "assess", side_effect=slow):
            threads = [threading.Thread(target=lambda: got.append(self.g.check("Agent", {"model": "haiku",
                                                                                           "effort": "low"})))
                       for _ in range(10)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(got.count(""), 3)                    # the 2 sized, plus one
        self.assertEqual(self.g.helpers, 3)

    def test_a_second_batch_can_be_sized(self):
        self.g.size({"helpers": 1, "model": "haiku", "effort": "low", "lines": 10, "question": "q"})
        for _ in range(2):
            self.assertEqual(self.g.check("Agent", {"model": "haiku", "effort": "low"}), "")
        self.assertIn("Size them again", self.g.check("Agent", {"model": "haiku", "effort": "low"}))
        self.g.size({"helpers": 2, "model": "haiku", "effort": "low", "lines": 10, "question": "q2"})
        self.assertEqual(self.g.check("Agent", {"model": "haiku", "effort": "low"}), "")

    def test_no_numbers_off_the_owners_line(self):
        g = fanout_guard.FanoutGuard("robin-tablet", "claude-opus-5-5", "high")
        said = g.size({"helpers": 2, "model": "haiku", "lines": 10, "question": "q"})
        self.assertEqual(said, "go.")
        self.assertRegex(self.g.size({"helpers": 2, "model": "haiku", "lines": 10, "question": "q"}), r"\d+%")

    def test_a_models_own_meter_counts(self):
        used = {"level": gate.OK, "five_hour": 10.0, "bills": True,
                "models": [{"model": "fable", "pct": 100.0, "resets": time.time() + 3600}]}
        with mock.patch.object(gate, "assess", return_value=used):
            self.assertIn("billed", self.g.check("Agent", {"model": "claude-fable-5-2"}))
            self.assertFalse(gate.may_start(used, model="claude-fable-5-2"))
            self.assertTrue(gate.may_start(used, model="claude-sonnet-5-5"))
            self.assertFalse(gate.fanout(2, "fable", "low", 10, said_now_at=time.time(), standing=used)[0])

    def test_helpers_only_look(self):
        for tool, given in (("Edit", {"file_path": "x"}), ("Write", {}), ("Bash", {"command": "rm -rf build"}),
                            ("Bash", {"command": "echo hi > note.md"})):
            self.assertEqual(self.g.check(tool, given, agent_id="helper-1"), fanout_guard.LOOK_ONLY, (tool, given))
        self.assertEqual(self.g.check("Bash", {"command": "grep -n x notes.md"}, agent_id="helper-1"), "")
        self.assertEqual(self.g.check("Edit", {"file_path": "x"}), "")          # the job itself may
        self.assertEqual(self.g.check("Skill", {"skill": "pdf"}), "")
        self.assertEqual(self.g.check("Skill", {"skill": "code-review"}), fanout_guard.ASK)


class Record(Case):
    def result(self, running, **usage):
        return ResultMessage("success", 1, 1, False, 1, SID, total_cost_usd=running,
                             usage={"input_tokens": 10, "output_tokens": 5, **usage})

    def call(self, **usage):
        return AssistantMessage([TextBlock("x")], "claude-opus-5-5", usage={"input_tokens": 100, **usage})

    def test_each_turns_own_cost(self):
        m = usage_log.Meter(OWNER)
        m.opened("fresh")
        m.saw(self.call(cache_read_input_tokens=900, output_tokens=50))
        self.assertEqual(m.size, 1050)
        m.saw(self.result(0.30))
        m.saw(self.result(0.45))
        m.opened("resumed")
        m.saw(self.result(9.99))                                   # where the total starts isn't known
        m.saw(self.result(10.04))
        got = [r["dollars"] for r in usage_log.rows([OWNER])]
        self.assertEqual(got, [0.3, 0.15, None, 0.05])
        m.saw(AssistantMessage([], "x", parent_tool_use_id="h", usage={"input_tokens": 5}))
        self.assertEqual(m.size, 1050)                             # a helper's call isn't this conversation

    def test_only_numbers_and_only_its_own_line(self):
        usage_log.record("mac", "ask", dollars=0.2, tokens_in=5)
        usage_log.record(OWNER, "job", dollars=1.0)
        usage_log.record(OWNER, "ask", dollars=None)
        text = hh.folder("mac").joinpath("usage.jsonl").read_text()
        self.assertNotIn("sam", text)
        per = usage_log.summary(7)
        self.assertEqual((per["mac"]["asks"], per[OWNER]["jobs"], per[OWNER]["unknown"]), (1, 1, 1))

    def test_the_report(self):
        usage_log.record("mac", "ask", dollars=0.25)
        usage_log.record(OWNER, "ask", dollars=4.1)
        said = usage_log.report(OWNER)
        for want in ("the Mac: 1 ask, about 25 cents", "Sam's phone: 1 ask, about 4 dollars and 10 cents",
                     "not a bill"):
            self.assertIn(want, said)
        for line in ("mac", "alex-phone", "robin-tablet", "jo-phone", "nobody", None):
            self.assertEqual(usage_log.report(line), "How much the plan is used is for the owner to see.")


class Wired(Conversation):
    async def test_a_jobs_size_check_is_its_own(self):
        job = await self.brain(job=True)
        self.assertIn("helpers", job._options().mcp_servers)
        self.assertNotIn("helpers", (await self.brain())._options().mcp_servers)
        robin_job = brain.Brain("robin-tablet", job=True)
        self.assertNotIn("helpers", robin_job._options().mcp_servers)
        self.assertEqual(list(brain.Brain(OWNER, servers={"usage": gate.server(OWNER)})._options().mcp_servers),
                         ["usage"])
        self.assertEqual(list(brain.Brain("mac", servers={"usage": gate.server("mac")})._options().mcp_servers), [])

    async def test_a_helper_in_a_job_only_looks(self):
        job = await self.brain(job=True)
        with mock.patch.object(brain.lockdown, "refused", return_value=""):       # as for a job at the Mac with files opened
            out = await job._before({"tool_name": "Edit", "tool_input": {"file_path": "a.md"}, "agent_id": "h1",
                                     "cwd": str(self.notes)}, "id", None)
        self.assertEqual(out["hookSpecificOutput"]["permissionDecisionReason"], fanout_guard.LOOK_ONLY)

    async def test_every_turn_is_counted(self):
        b = await self.brain()
        await self.say(b, "hi", [AssistantMessage([TextBlock("Hi.")], "m", usage={"input_tokens": 3000}),
                                 words("Hi."), done(total_cost_usd=0.02)])
        await self.say(b, "and?", [done(total_cost_usd=0.05)])
        rows = usage_log.rows([OWNER])
        self.assertEqual([(r["kind"], r["dollars"], r["size"]) for r in rows],
                         [("ask", 0.02, 3000), ("ask", 0.03, 3000)])
        self.assertEqual(b.size, 3000)

    async def test_compacting(self):
        b = await self.brain()
        await self.say(b, "hi", [AssistantMessage([], "m", usage={"input_tokens": 130_000}), done()])
        Claude.script = [["hang"]]
        self.assertEqual(await b.compact(timeout=0.1), "timeout")
        self.assertEqual((b.size, b.session), (130_000, SID))
        Claude.script = [[AssistantMessage([TextBlock("Compacted.")], "m"), done(total_cost_usd=0.4)]]
        self.assertEqual(await b.compact(), "done")
        self.assertIsNone(b.size)
        self.assertEqual(usage_log.rows([OWNER])[-1]["kind"], "compact")

    async def test_a_hidden_turn(self):
        b = await self.brain()
        seen = []
        b.on_progress = lambda *a: seen.append(a)
        Claude.script = [[AssistantMessage([TextBlock("ok")], "m"), done()]]
        self.assertEqual(await b.quiet_turn("keep warm"), "done")
        sent = Claude.made[-1].said[-1]
        self.assertTrue(sent["client_composed"])
        self.assertEqual(seen, [])
        self.assertEqual(usage_log.rows([OWNER])[-1]["kind"], "warm")
        b._hidden = True
        self.assertEqual(await self.call(b, "TodoWrite"), brain.HIDDEN)
        b._hidden = False
        Claude.script = [["hang"]]
        self.assertEqual(await b.quiet_turn("keep warm", timeout=0.1), "timeout")
        self.assertFalse(b._hidden)
        self.assertEqual(await self.call(b, "TodoWrite"), "")

    async def test_nothing_hidden_on_top_of_a_turn(self):
        b = await self.brain()
        Claude.script = [[words("Hm. "), "hang"]]
        turn = b.ask("one")
        await turn.__anext__()
        self.assertEqual((await b.compact(), await b.quiet_turn("warm")), ("busy", "busy"))
        await turn.aclose()
        self.assertEqual(await b.compact(), "busy")           # something is left over from that turn
        await self.say(b, "two", [done()])
        self.assertEqual(await b.compact(), "done")

    async def test_a_question_waits_for_a_hidden_turn_and_stops_it(self):
        b = await self.brain()
        Claude.script = [["hang"]]
        hidden = asyncio.ensure_future(b.quiet_turn("warm", timeout=30, stop=lambda: b.wanted))
        await asyncio.sleep(0.1)
        said = await self.say(b, "hello", [words("Hi."), done()])
        self.assertEqual((said, await hidden), (["Hi."], "stopped"))
        self.assertFalse(b._hidden)
        cut = Claude.made[-1].options
        self.assertEqual((cut.resume_session_at, bool(cut.resume_drops_turn)), (None, False))   # nothing saved to cut at

    async def test_a_stopped_hidden_turn_is_cut_out(self):
        b = await self.brain()
        await self.say(b, "hi", [done()])
        f = Path(self.claude_home) / "projects" / "x" / f"{SID}.jsonl"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"uuid": "before"}) + "\n" + json.dumps({"uuid": "hidden-1", "parentUuid": "before"}))
        Claude.script = [["hang"]]
        with mock.patch.object(brain.uuid, "uuid4", return_value="hidden-1"):
            self.assertEqual(await b.quiet_turn("warm", timeout=0.1), "timeout")
        o = Claude.made[-1].options
        self.assertEqual((o.resume, o.resume_session_at, o.resume_drops_turn), (SID, "before", "hidden-1"))

    async def test_a_new_conversation_hears_what_was_said(self):
        from assistant import transcript
        transcript.append(OWNER, False, "pick up the parcel")
        transcript.append(OWNER, True, "I'll remind you at five.")
        b = await self.brain()
        await self.say(b, "and the other thing?", [done()])
        first = Claude.made[-1].said[-1]["message"]["content"]
        self.assertIn("pick up the parcel", first)
        self.assertTrue(first.endswith("and the other thing?"))
        self.assertTrue(await self.call(b, "mcp__claude_ai_Gmail__send_message"))     # what was said can't ask
        await self.say(b, "thanks", [done()])
        self.assertEqual(Claude.made[-1].said[-1]["message"]["content"], "thanks")
        alex = await self.brain("alex-phone")
        await self.say(alex, "hi", [done()])
        self.assertEqual(Claude.made[-1].said[-1]["message"]["content"], "hi")      # never another line's words
        job = await self.brain(job=True)
        await self.say(job, "do the job", [done()])
        self.assertEqual(Claude.made[-1].said[-1]["message"]["content"], "do the job")

    async def test_the_timeline_hears_of_it(self):
        from assistant import flight_recorder
        b = await self.brain()
        await self.say(b, "hi", [done("Please run /login", True)])
        said = " ".join(flight_recorder.recent(OWNER))
        self.assertIn("conversation started", said)
        self.assertIn("ALERT: couldn't sign in", said)


if __name__ == "__main__":
    unittest.main()
