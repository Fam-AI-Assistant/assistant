# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setup answered in the orb's own window: only the orb the owner clicked gets in,
only what's clicked on the screen that's up counts, what's typed stays between
the window and setup, and what's begun is finished when the orb goes. The
window itself is in test_orb_pages.py. Nothing is opened, and no orb is asked."""
import hashlib
import io
import json
import os
import subprocess
import sys
import time
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests.test_setup import FAKE_KEY, Typed

from assistant import (
    config, credentials, household as hh, install_steps, json_state, main as program, orb_build, private_logs, setup,
    setup_engine, setup_steps, setup_window as sw, signals)

KEY = "test-token"
ORB = str(orb_build.ORB_APP / "Contents/MacOS/Assistant")


def leave_key(key=KEY, at=None, **more):
    json_state.write(sw.KEY, {"sha256": hashlib.sha256(key.encode()).hexdigest(), "at": time.time() if at is None else at, **more})


class WhoGetsIn(Typed):
    def orb(self, program_=ORB, by=1, wrong=(), env=None):
        clean = {k: v for k, v in os.environ.items() if k not in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")}
        with mock.patch.dict(os.environ, {**clean, **(env or {})}, clear=True), \
                mock.patch.object(sw, "_process", return_value=(by, program_)), \
                mock.patch.object(orb_build, "problems", side_effect=wrong if isinstance(wrong, Exception) else None,
                                  return_value=list(wrong) if not isinstance(wrong, Exception) else []):
            return sw.not_the_orb()

    def test_only_the_orb_itself_started_by_macos(self):
        self.assertEqual(self.orb(), "")
        for why in ({"env": {"CLAUDECODE": "1"}}, {"env": {"CLAUDE_CODE_ENTRYPOINT": "cli"}}, {"program_": "/bin/zsh"},
                    {"program_": ""}, {"program_": ORB + "2"}, {"by": 501}, {"by": 0}, {"wrong": ["its pages were changed"]},
                    {"wrong": orb_build.NotBuilt("it isn't there")}):
            self.assertTrue(self.orb(**why), why)

    def test_which_program_started_it_comes_from_macos(self):
        with mock.patch.object(subprocess, "run", return_value=mock.Mock(stdout="    1 /Applications/My Apps/A.app/x\n")) as ran:
            self.assertEqual(sw._process(40), (1, "/Applications/My Apps/A.app/x"))
        self.assertEqual(ran.call_args.args[0][0], "/bin/ps")
        for odd in ("", "x", "1"):
            with mock.patch.object(subprocess, "run", return_value=mock.Mock(stdout=odd)):
                self.assertEqual(sw._process(40), (0, ""))

    def test_the_key_works_once_and_not_for_long(self):
        leave_key()
        self.assertTrue(sw.right_key(KEY))
        self.assertFalse(sw.right_key(KEY))
        for wrong in ("other", "", None, 7, [KEY], hashlib.sha256(KEY.encode()).hexdigest()):
            leave_key()
            self.assertFalse(sw.right_key(wrong), wrong)
            self.assertTrue(sw.right_key(KEY))                             # it was for one started after that
        for at in (time.time() - 31, time.time() + 31, "now", None):
            json_state.write(sw.KEY, {"sha256": hashlib.sha256(KEY.encode()).hexdigest(), "at": at})
            self.assertFalse(sw.right_key(KEY), at)
        for odd in ([], {"at": time.time()}, {"at": time.time(), "sha256": 5}):
            json_state.write(sw.KEY, odd)
            self.assertFalse(sw.right_key(KEY), odd)

    def start(self, first, why="", argv=()):
        """main(), told this first line. Gives what it ended with, and whether setup went on."""
        r, w = os.pipe()
        os.write(w, first.encode())
        os.close(w)
        said = io.StringIO()
        with os.fdopen(r) as stdin, mock.patch.object(sys, "stdin", stdin), mock.patch.object(sys, "stdout", io.StringIO()), \
                mock.patch.object(sys, "stderr", said), mock.patch.object(sw, "not_the_orb", return_value=why), \
                mock.patch.dict(os.environ), mock.patch.object(sw.Window, "run") as run:
            return sw.main(list(argv)), [c.args[0] for c in run.call_args_list], said.getvalue()

    def test_it_goes_on_only_with_both(self):
        leave_key()
        self.assertEqual(self.start(json.dumps({"key": KEY, "want": "list"}) + "\n")[:2], (0, ["list"]))
        leave_key()
        self.assertEqual(self.start(json.dumps({"key": KEY, "want": "anything"}) + "\n")[:2], (0, ["go"]))
        leave_key()
        code, ran, said = self.start(json.dumps({"key": KEY}) + "\n", why="the orb didn't start it")
        self.assertEqual((code, ran), (1, []))
        self.assertIn("./setup.sh", said)
        self.assertTrue(sw.KEY.exists())      # it never got that far, so the real one still can
        self.assertEqual(self.start(json.dumps({"key": KEY}) + "\n", argv=["go"])[:2], (1, []))
        for first in ("", "\n", "7\n", "nope\n", '{"key": "other"}\n', '{"want": "go"}\n'):
            leave_key()
            self.assertEqual(self.start(first)[:2], (1, []), first)

    def test_typed_by_hand_it_says_where_setup_is(self):
        got = subprocess.run([sys.executable, "-m", "assistant.setup_window"], cwd=config.REPO, capture_output=True, text=True,
                             stdin=subprocess.DEVNULL, timeout=60)
        self.assertEqual((got.returncode, got.stdout), (1, ""))
        self.assertIn("opened from the orb", got.stderr)


class InIt(Typed):
    """The whole of setup, with a made-up orb on the other end: `do` is given each
    screen that waits for a click and says what's clicked."""

    def setUp(self):
        super().setUp()
        self.shown, self.records = [], []
        real = signals.set_setup
        for p in (mock.patch.object(signals, "set_setup", side_effect=lambda now: (self.records.append(now), real(now))),
                  mock.patch.object(install_steps, "open_orb"), mock.patch.object(install_steps, "bring_in", return_value=True)):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(real, None)

    def run_it(self, do, want="go", gone=lambda now: False):
        lost = []

        def give(line):
            now = json.loads(line)
            if lost or gone(now):
                lost.append(now)
                raise BrokenPipeError
            self.shown.append(now)

        def take():
            got = do(self.shown[-1])
            return got if isinstance(got, str) else json.dumps({"n": self.shown[-1]["n"], **got}) + "\n"
        sw.Window(take, give).run(want)
        self.assertIsNone(signals.setup_now())                             # it's closed, whatever happened
        return self.shown[-1]

    def answering(self, typed, keys=()):
        """Answers in the order Typed.run_it's are, the hidden ones apart, and closes it at the end."""
        typed, keys = iter(["I understand", *typed]), iter(keys)

        def do(now):
            if now["view"] != "asking":
                return ""
            hidden = now["question"]["kind"] == setup_engine.HIDDEN
            return {"do": "answer", "words": next(keys if hidden else typed)}
        return do

    def all_set(self):
        self.run_it(self.answering(self.HOUSEHOLD, ["", "", ""]))
        self.shown.clear()


class Clicked(InIt):
    def test_a_household_from_start_to_finish(self):
        end = self.run_it(self.answering(self.HOUSEHOLD, [FAKE_KEY, "", ""]))
        self.assertEqual((end["view"], end["title"]), ("over", "Juniper is set up"))
        self.assertNotIn("in this window", end["words"])
        self.assertEqual(setup.progress()["done"], [s.name for s in setup_steps.STEPS])
        self.assertEqual({p.name: p.tier for p in hh.load().people.values()},
                         {"Sam Example": hh.OWNER, "Robin Example": hh.KID})
        self.assertEqual(credentials.get("brave-search"), FAKE_KEY)
        self.assertEqual([s["n"] for s in self.shown], list(range(1, len(self.shown) + 1)))
        first = self.shown[1]
        self.assertEqual((first["step"], first["at"], first["of"], first["later"]), ("notice", 1, len(setup_steps.STEPS), ""))
        self.assertIn(setup_steps.NOTICE, first["question"]["about"])

    def test_whats_typed_goes_no_further(self):
        self.run_it(self.answering(self.HOUSEHOLD, [FAKE_KEY, "", ""]))
        self.assertNotIn(FAKE_KEY, json.dumps([self.shown, self.records]))
        for f in private_logs.HOME.rglob("*"):
            if f.is_file() and f.name != "brave-search":
                self.assertNotIn(FAKE_KEY, f.read_text(errors="replace"), f)

    def test_the_assistant_is_told_the_question_and_nothing_else(self):
        self.run_it(self.answering(self.HOUSEHOLD, [FAKE_KEY, "", ""]))
        self.records.clear()
        self.run_it(lambda now: {"do": "open", "words": "name"} if now["view"] == "list" and len(self.records) < 3 else "")
        name = next(r for r in self.records if r and r.get("ask") == "Its name:")
        self.assertNotIn("Juniper", json.dumps(self.records))              # not what it's set to
        self.assertEqual(set(name), {"view", "step", "drawn", "ask", "about", "title", "card", "picks"})
        self.records.clear()
        self.run_it(lambda now: {"do": "open", "words": "picture key"} if now["view"] == "list" and len(self.records) < 3 else "")
        hidden = next(r for r in self.records if r and r["view"] == "asking")
        self.assertEqual(set(hidden), {"view", "step", "drawn", "ask"})
        self.assertNotRegex(json.dumps(self.records), "(?i)vision|picture key|saved")

    def test_nor_how_anything_is_now(self):
        """Every one that can be opened, with all of it answered already: who's listed, how it talks, what's open."""
        self.run_it(self.answering(self.but(the_mac=["yes", "no", *["read"] * 3, *[""] * 7], quiet_hours=["other", "10 pm", "6 am"]),
                                   ["", "", ""]))
        self.assertEqual(hh.mac_level("mail"), hh.READ)
        config.apply(ptt_key="f19", voice="bf_emma")
        self.records.clear()
        self.shown.clear()
        asked = []
        for item in setup_steps.items():
            opened = iter([{"do": "open", "words": item.name}])

            def do(now):
                if now["view"] == "asking":
                    asked.append(now["question"])
                    return {"do": "answer", "words": now["question"]["keep"]} if len(asked) < 400 else ""
                return next(opened, "")
            self.run_it(do, want="list")
        told, there = json.dumps([r for r in self.records if r]), json.dumps(asked)
        for now in ("Robin Example", "Sam Example", "librarian", "Open here now", "Already listed", "you have now", "It does that now",
                    "10:00 PM", "what's for dinner"):
            self.assertNotIn(now, told)
            self.assertIn(now, there)         # it was on the screen

    def test_its_only_said_to_be_drawn_once_it_is(self):
        def do(now):
            drawn = [r["drawn"] for r in self.records if r][-1]
            return "" if drawn else {"do": "drawn"}
        self.run_it(do)
        self.assertEqual([r and r["drawn"] for r in self.records][-3:], [False, True, None])

    def test_only_what_the_screen_offers_counts(self):
        tries = iter([{"n": 1, "do": "answer", "words": "I understand"}, {"n": 3, "do": "answer", "words": "I understand"},
                      {"n": "2", "do": "answer", "words": "I understand"}, {"do": "later"}, {"do": "open", "words": "keys"},
                      {"do": "go"}, {"do": ["answer"]}, {"words": "I understand"}, "7\n", "nope\n", "[]\n", ""])

        def do(now):
            self.assertEqual((now["n"], now["step"]), (2, "notice"))
            got = next(tries)
            if isinstance(got, dict) and isinstance(got.get("do"), list):
                return json.dumps({"n": 2, **got}) + "\n"
            return got
        self.run_it(do)
        self.assertEqual(next(tries, None), None)
        self.assertEqual(setup.acknowledged(), "")

    def test_what_doesnt_fit_says_so_and_moves_nothing(self):
        wrong = []

        def do(now):
            if now["step"] == "notice":
                return {"do": "answer", "words": "I understand"}
            if now["step"] == "name" and now["wrong"]:
                wrong.append((now["wrong"], now["question"]["key"]))
                return ""
            return {"do": "answer", "words": "x" * 5000} if now["step"] == "name" else {"do": "later"}
        self.run_it(do)
        self.assertEqual(len(wrong), 1)
        self.assertIn("30 letters", wrong[0][0])

    def test_leaving_a_step_for_later(self):
        answers = self.answering(self.but(keys=[]), [])

        def do(now):
            return {"do": "later"} if now["step"] == "keys" else answers(now)
        end = self.run_it(do)
        asked = {s["step"]: s["later"] for s in self.shown if s["view"] == "asking"}
        self.assertEqual({s for s, later in asked.items() if not later}, {"notice", "name", "household", "memory"})
        self.assertEqual(end["title"], "Juniper isn't all set up yet", end)
        self.assertIn("Left for later: keys", end["words"])
        self.assertNotIn("keys", setup.progress()["done"])
        self.shown.clear()
        self.run_it(lambda now: "")           # and that's where it goes on from
        self.assertEqual(self.shown[-1]["step"], "keys")

    def test_one_thing_changed_from_the_list(self):
        self.all_set()
        do = iter([{"do": "open", "words": "talk key"}, {"do": "later"}, {"do": "open", "words": "nothing like it"},
                   {"do": "open", "words": "talk key"}, {"do": "answer", "words": "f13"}, {"do": "answer", "words": "no"},
                   {"do": "list"}, ""])
        self.run_it(lambda now: next(do), want="list")
        self.assertEqual([s["view"] for s in self.shown if s["view"] != "working"],
                         ["list", "asking", "list", "list", "asking", "asking", "over", "list"])
        self.assertEqual(next(s for s in self.shown if s["view"] == "asking")["later"], "Back")
        self.assertEqual(config.load()["ptt_key"], "f13")
        first = self.shown[0]
        self.assertEqual(first["go"], "")
        self.assertIn({"name": "talk key", "part": False, "now": "right_option"}, first["items"])
        over = next(s for s in self.shown if s["view"] == "over")
        self.assertEqual(over["title"], "Done")
        self.assertNotIn("Every step", over["words"])

    def test_the_list_waits_for_the_notice(self):
        self.run_it(lambda now: "", want="list")
        self.assertEqual(self.shown[-1]["step"], "notice")

    def test_the_orb_ending_partway_loses_nothing(self):
        """Setting it to start with the Mac starts the orb again, and this one is gone."""
        over = []
        self.run_it(self.answering(self.HOUSEHOLD, ["", "", ""]), gone=lambda now: over.append(1) if now["step"] == "start" and
                    now["view"] == "working" else bool(over))
        self.assertIn("start", setup.progress()["done"])
        program.install_agents.assert_called_once()
        card = install_steps.record()
        self.assertEqual((card["what"], card["state"], card["title"], card["next"]), ("setup", "done", "Juniper is set up", "check"))
        self.assertIn("Two things are left: your phone, and a last check", card["words"])
        install_steps.open_orb.assert_called_once_with()
        self.shown.clear()                    # its button opens setup at what's left, and the card is done with
        self.run_it(lambda now: {"do": "answer", "words": {"phone": "no"}.get(now["step"], "restart")} if now["view"] == "asking" else "")
        self.assertEqual({s["step"] for s in self.shown if s["view"] == "asking"}, {"phone", "last check"})
        self.assertEqual((setup.progress()["done"][-1], install_steps.record()), ("last check", {}))

    def test_the_card_never_says_its_running_when_it_isnt(self):
        self.run_it(self.answering(self.but(start=["no"], last_check=[]), ["", "", ""]),
                    gone=lambda now: now["step"] == "last check" and now["view"] == "asking")
        card = install_steps.record()
        self.assertEqual(card["next"], "check")
        self.assertNotRegex(card["words"], "running|restart")

    def test_closing_it_partway_keeps_whats_done_and_lets_go(self):
        do = iter([{"do": "answer", "words": w} for w in ("I understand", "f13", "no")] + [""])
        self.run_it(lambda now: next(do))
        self.assertEqual(setup.progress()["done"], ["notice", "claude", "talk key"])
        self.assertEqual(install_steps.record(), {})                       # nobody needs a card about that
        with setup_engine.Session(setup_steps.STEPS, print):
            pass

    def test_what_couldnt_be_saved_is_said_and_can_be_tried_again(self):
        self.all_set()
        f13 = [{"do": "answer", "words": "f13"}, {"do": "answer", "words": "no"}]
        do = iter([{"do": "open", "words": "talk key"}, *f13, {"do": "again"}, *f13, ""])
        real, fail = config.apply, [OSError("full")]

        def apply(**what):
            if fail:
                raise fail.pop()
            real(**what)
        with mock.patch.object(config, "apply", side_effect=apply):
            self.run_it(lambda now: next(do), want="list")
        trouble = next(s for s in self.shown if s["view"] == "trouble")
        self.assertIn("couldn't be saved", trouble["words"])
        self.assertIn("list", trouble["may"])
        self.assertEqual(config.load()["ptt_key"], "f13")

    def test_anything_going_wrong_with_nobody_there_goes_on_a_card(self):
        self.all_set()
        do = iter([{"do": "open", "words": "talk key"}, {"do": "answer", "words": "f13"}, {"do": "answer", "words": "no"}])
        with mock.patch.object(config, "apply", side_effect=KeyError("x")):
            self.run_it(lambda now: next(do), want="list", gone=lambda now: now["view"] == "trouble")
        card = install_steps.record()
        self.assertEqual((card["what"], card["state"]), ("setup", "stopped"))
        self.assertIn("What's finished is kept", card["trouble"])

    def test_a_card_says_whats_next_however_much_there_is(self):
        lines = ["x" * 80 for _ in range(12)] + ["Needs doing: this.", "Next: ./run.sh."]
        self.assertEqual(sw._for_a_card(["a", "b"]), "a\nb")
        self.assertEqual(sw._for_a_card(["y" * 900]), "y" * 900)           # it's cut there
        got = sw._for_a_card(lines)
        self.assertLessEqual(len(got), install_steps.TEXT_MAX)
        self.assertTrue(got.endswith("Needs doing: this.\nNext: ./run.sh."))
        self.assertTrue(got.startswith("x" * 80 + "\n"))
        with mock.patch.object(setup, "describe", return_value=["Every step is done.", "Needs doing: this.", *["x" * 80] * 12]):
            self.run_it(self.answering(self.HOUSEHOLD, ["", "", ""]), gone=lambda now: now["view"] == "over")
        self.assertRegex(install_steps.record()["words"], r"Needs doing: this\.\n[^\n]*(?:run\.sh|running)[^\n]*$")

    def test_an_old_card_is_gone_once_its_open_again(self):
        install_steps.Shown("setup", "Setup stopped", ()).stopped("It couldn't be saved.")
        self.run_it(lambda now: "")
        self.assertEqual(install_steps.record(), {})

    def test_going_back_after_saving_a_key_says_its_saved(self):
        self.all_set()
        do = iter([{"do": "open", "words": "keys"}, {"do": "answer", "words": FAKE_KEY}, {"do": "later"}, {"do": "list"},
                   {"do": "open", "words": "keys"}, {"do": "later"}, ""])
        self.run_it(lambda now: next(do), want="list")
        over = [s for s in self.shown if s["view"] == "over"]
        self.assertEqual([s["title"] for s in over], ["Stopped partway"])  # and nothing to say the second time
        self.assertIn("saved in keys stays saved", over[0]["words"])
        self.assertEqual(credentials.get("brave-search"), FAKE_KEY)

    def closing_after_the_name(self, held=True):
        """One thing changed that asks another after it, and the window closed at that."""
        self.all_set()
        with mock.patch.object(setup_steps, "take_hold", return_value=held) as hold:
            real = setup_engine.Session.start

            def start(s):
                real(s)
                s.finished += ["name", "talk key"]
            with mock.patch.object(setup_engine.Session, "start", start):
                do = iter([{"do": "open", "words": "talk key"}, ""])
                self.run_it(lambda now: next(do), want="list")
        return hold

    def test_whats_finished_takes_hold_though_its_closed_after(self):
        hold = self.closing_after_the_name()
        self.assertEqual(hold.call_args.args[1], ["talk key"])             # and no password is asked for by surprise
        self.assertEqual(install_steps.record(), {})

    def test_and_a_card_says_so_if_it_didnt(self):
        self.closing_after_the_name(held=False)
        card = install_steps.record()
        self.assertEqual((card["what"], card["state"], card["title"]), ("setup", "done", "That hasn't taken hold yet"))

    def test_an_install_at_work_keeps_its_card(self):
        with mock.patch.object(install_steps, "installing", return_value=True):
            self.run_it(self.answering(self.HOUSEHOLD, ["", "", ""]), gone=lambda now: now["view"] == "over")
        self.assertEqual(install_steps.record(), {})

    def test_two_at_once_dont_undo_each_other(self):
        with setup_engine.Session(setup_steps.STEPS, print):
            end = self.run_it(lambda now: "")
        self.assertEqual(end["view"], "trouble")
        self.assertIn("another window", end["words"])

    def test_the_orb_knows_every_screen_and_every_click(self):
        """The two sides agree on every word that goes between them."""
        page, main = ((orb_build.ORB / name).read_text() for name in ("setup.js", "main.js"))
        self.all_set()
        for view in ("asking", "listening", "working", "list", "over", "trouble"):
            self.assertRegex(page, rf"(?m)^  {view}: {{")
        for word in ("answer", "later", "open", "go", "list", "again", "say", "play", "stop"):
            self.assertIn(f'"{word}"', main[main.index("SETUP_SAYS"):].split("\n")[0])
        for kind in (setup_engine.HIDDEN, setup_engine.YES_NO, setup_engine.WATCH):
            self.assertIn(f'"{kind}"', page)
        self.assertIn(f"const MOST_TYPED = {sw.MOST};", main)
        self.assertEqual(sw.KEY, private_logs.HOME / "orb" / "window" / "setup.key")
        self.assertIn('leaveFile(FOLDER, "setup.key"', main)
