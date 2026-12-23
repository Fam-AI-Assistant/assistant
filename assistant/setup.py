# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setup: the owner's first conversation with their assistant, typed in a Terminal window.

Plain code asks each question and checks each answer, so nothing is skipped
and nothing is decided for the owner. Run it once after start.sh:

  ./setup.sh                 start, or pick up where it stopped
  ./setup.sh again           every step again, with what's saved as the answer to keep
  ./setup.sh open            what can be changed by itself, how it's set now, and which to open
  ./setup.sh open talk key   just that one (a step, one key, one item at the Mac or one choice)
  ./setup.sh show            what's set up and what's left

(./setup.sh is python -m assistant.setup with the program's own Python.)

The questions are setup_steps.py's, and setup_engine.py checks the answers and
keeps the record. This file is only the typing: it prints each question, reads
what's typed and says what doesn't fit. The orb's setup window asks the very
same ones (setup_window.py).

Every rule the assistant ships with is our recommended default; the owner
keeps, loosens, tightens or removes any of them. The ones without a switch
are written down in RECOMMENDATIONS.md, for their own Claude Code to change.

Each step is saved as it's finished (setup.json in the assistant's own
folder), so stopping halfway loses nothing. Changing who's in the household
asks the Mac question again, since the old answer no longer stands.

It runs only in a real Terminal window, typed by the owner: never from Claude
Code, a conversation or a background job (and the hooks refuse it there too).
"""
from __future__ import annotations

import contextlib
import getpass
import os
import select
import sys
import termios
import textwrap
import time

from assistant import config, household, install_steps, phone_pair, setup_engine, setup_steps, system_check, voice_samples
from assistant.setup_steps import STEPS

WIDE = 98
LOOK_S = 0.3                                  # how often something that's being watched is looked at


# ---- the typing ------------------------------------------------------------------------------

def say(text: str = "") -> None:
    """A paragraph, folded to fit. What starts further in stays there."""
    start = text[:len(text) - len(text.lstrip(" "))]
    print(textwrap.fill(text.strip(), WIDE, initial_indent=start, subsequent_indent=start, break_long_words=False,
                        break_on_hyphens=False))


def _numbered(p: setup_engine.Pick) -> bool:
    """One of a long list, which its number picks too."""
    return bool(p.also) and p.also[0].isdecimal()


def _listed(q: setup_engine.Question) -> bool:
    """Whether the answers go on lines of their own."""
    return any(p.says or _numbered(p) for p in q.picks)


def _show(q: setup_engine.Question) -> None:
    """What there is to read before answering."""
    for text in q.about:
        say(text)
    if q.card:
        print(f"\n{q.title}")
        for label, text in q.card:
            print(textwrap.fill(f"{label}: {text}", WIDE, initial_indent="  ", subsequent_indent="    "))
    if q.picture:
        print(f"\n{phone_pair.drawn(list(q.picture))}\n")
    if _listed(q):
        print("")
        for p in q.picks:
            word = (f"{p.also[0]:>2}. " if _numbered(p) else "") + p.words()[0]
            print(textwrap.fill(p.says, WIDE, initial_indent=f"  {word:<14}" + ("  " if len(word) > 13 else ""),
                                subsequent_indent=" " * 16) if p.says else f"  {word}")


def _prompt(q: setup_engine.Question) -> str:
    """The line it's typed on, with what may be typed and what Return does."""
    shown = q.shown()
    if q.kind == setup_engine.YES_NO:
        return f"{q.ask} " + ("(yes or no)" if q.keep is None else "(YES or no)" if q.keep == "yes" else "(yes or NO)")
    words = [p["word"] for p in shown["picks"]]
    if len(words) == 1:                       # the notice
        return f'{q.ask} Type "{words[0]}" (Ctrl-C stops, and nothing is changed):'
    if q.keep_says and words:
        return f"{q.ask} ({' / '.join(words)}; Return {q.keep_says})"
    if words and not _listed(q):
        return f"{q.ask} ({' or '.join(words)})" + (f" [{shown['keep']}]" if shown["keep"] else "")
    return q.ask + (f" [{shown['keep']}]" if shown["keep"] else "")


def _watch(session: setup_engine.Session) -> None:
    """Something that's happening, a line for each thing that changes, until it's over or something is typed."""
    q, before = session.question, ()
    _show(q)
    say(f"{q.ask} (To do one of these instead, type it and press Return: {', '.join(p.words()[0] for p in q.picks)}.)")
    while True:
        lines, over = q.look()
        if over:
            with contextlib.suppress(termios.error, ValueError):
                termios.tcflush(sys.stdin, termios.TCIFLUSH)      # a talk key can leave marks behind as if typed
            return session.watched()
        for line in lines:
            if line not in before:
                say(line)
        before = lines
        if select.select([sys.stdin], [], [], LOOK_S)[0]:
            typed = sys.stdin.readline()
            if not typed:
                raise EOFError
            try:
                if typed.strip():
                    return session.answer(typed)
            except setup_engine.DoesntFit as e:
                say(str(e))


def _hear(q: setup_engine.Question, which: str) -> None:
    """ "hear lewis": that one, out loud."""
    pick = next((p for p in q.picks if p.plays and which in (w.lower() for w in p.words())), None)
    if not pick:
        return say("Type hear and one of: " + ", ".join(p.words()[0] for p in q.picks if p.plays) + ".")
    say("One moment... (Ctrl-C stops it.)")
    playing = voice_samples.Playing(q.play, pick.value)
    try:
        while not playing.over:
            time.sleep(0.1)
    except KeyboardInterrupt:
        print("")
        playing.stop()
    if playing.trouble:
        say(playing.trouble)


def _ask(session: setup_engine.Session) -> None:
    q = session.question
    if q.kind == setup_engine.WATCH:
        return _watch(session)
    _show(q)
    if q.play:
        say(f"To hear one first, type hear and its name, like: hear {next(p.words()[0] for p in q.picks if p.plays)}")
    while True:
        typed = (getpass.getpass if q.kind == setup_engine.HIDDEN else input)(_prompt(q) + " ")
        if q.play and typed.lower().split()[:1] == ["hear"]:
            _hear(q, " ".join(typed.lower().split()[1:]))
            continue
        try:
            return session.answer(typed)
        except setup_engine.DoesntFit as e:
            say(str(e))


def _heading(step: str) -> None:
    print(f"\n== {step[0].upper()}{step[1:]} ==")


def _go(session: setup_engine.Session) -> None:
    session.start()
    while session.question:
        _ask(session)


# ---- what's set up -----------------------------------------------------------------------------

def progress() -> dict:
    return setup_engine.progress(STEPS)


def acknowledged() -> str:
    return setup_steps.acknowledged(progress()["answers"])


def describe() -> list[str]:
    done = progress()["done"]
    left = [s.name for s in STEPS if s.name not in done]
    out = [("Every step is done." if not left else "Done: " + (", ".join(done) or "nothing yet") + ". Left: "
            + ", ".join(left) + ".")]
    probs, fine = system_check.setup()
    return out + [f"Needs doing: {x}." for x in probs] + fine


def what_next(where: str = "in this window") -> str:
    """What to do now, going by whether it's really running or set to start.
    `where`: how whoever is reading gets to type something."""
    from assistant import main as program
    if "main" not in program.agents_set():
        return f"Next: ./run.sh to try it {where}"
    if not program.running_with_the_mac():
        return ("It's set to start when you log in, but it isn't running right now. .venv/bin/python -m assistant.main agents "
                "install starts it")
    cfg = config.load()
    talk = "just talk" if cfg["mic_mode"] == "open" else f"hold your talk key ({cfg['ptt_key'].replace('_', ' ')}) and talk"
    return (f"It's running already, so there's nothing to start. Type to it at "
            f"http://127.0.0.1:{cfg['text_chat']['port']}/ or {talk}")


# ---- going through it ----------------------------------------------------------------------------

def _all(again: bool) -> int:
    with setup_engine.Session(STEPS, say, _heading, again=again) as s:
        if s.done:
            say("Picking up where setup stopped. (./setup.sh again goes through every step, and ./setup.sh open "
                "changes just one.)")
        say("Setting up your assistant. Stop any time with Ctrl-C; what's finished is kept.")
        before = setup_steps.at_start()
        _go(s)
    setup_steps.take_hold(say, s.finished, before)
    say()
    if s.left:
        say("Left for later: " + ", ".join(s.left) + ". Run ./setup.sh again to finish.")
    else:
        say(f"{household.assistant_name()} is set up.")
    for line in describe()[1:]:
        say("  " + line)
    say()
    say(what_next() + ".")
    say(".venv/bin/python -m assistant.system_check, any time, says whether everything's right.")
    return 1 if s.left else 0


def _one(step: str, part: str = "") -> int:
    """That step by itself, or one item of it, and whatever its answers undo."""
    s = None
    try:
        with setup_engine.Session(STEPS, say, _heading, only=step, part=part) as s:
            before = setup_steps.at_start()
            _go(s)
    except (EOFError, KeyboardInterrupt):
        if s and s.kept:
            raise
        print("\nStopped. Nothing changed.")
        return 1
    setup_steps.take_hold(say, s.finished, before)
    if s.left:
        say("Left for later: " + ", ".join(s.left) + ". ./setup.sh asks it again.")
    return 1 if s.left else 0


def _guarded(run, *given) -> int:
    install_steps.forget("setup")             # a card about an earlier time, now that they're back
    try:
        return run(*given)
    except (EOFError, KeyboardInterrupt):
        print("\nStopped. What's finished is kept; ./setup.sh picks up from here.")
    except (setup_engine.Problem, OSError, ValueError) as e:        # a household's Problem is a ValueError
        print(("" if isinstance(e, setup_engine.Problem) else "\n") + setup_steps.went_wrong(e))
    return 1


def one(step: str) -> int:
    """For the commands that ask one step by themselves (mac_use.py, choices.py).
    They've checked who's asking."""
    return _guarded(_one, step)


def _open(words: str) -> int:
    if not acknowledged():
        say("Setup hasn't been started here yet, or its notice has changed since. ./setup.sh comes first.")
        return 1
    if not words:
        record = progress()
        say("What would you like to change?")
        say()
        for n, item in enumerate(setup_steps.items(), 1):
            name = "  " * bool(item.part) + item.name
            print(f"  {n:>2}  {name:<48}{setup_steps.set_to(item, record)}")
        say()
        words = input("Its number or name (Return for none): ").strip()
        if not words:
            return 0
    item = setup_steps.find(words)
    if not item:
        say("There's nothing called that. ./setup.sh open lists what there is.")
        return 2
    return _one(item.step, item.part)


def main(argv: list[str]) -> int:
    cmd, *rest = argv or ["go"]
    if cmd not in ("go", "again", "open", "show") or rest and cmd != "open":
        print("usage: ./setup.sh [again | open [which] | show]")
        return 2
    if cmd == "show":
        try:
            print("\n".join(describe()))
        except setup_engine.Problem as e:
            print(e)
            return 1
        return 0
    if not (sys.stdin.isatty() and sys.stdout.isatty()) or any(
            os.environ.get(k) for k in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")):
        print("Setup is the owner's own, so it only runs in a Terminal window at the Mac, typed by them, never from "
              "Claude Code. Open Terminal, go to this folder and type ./setup.sh")
        return 1
    return _guarded(_open, " ".join(rest)) if cmd == "open" else _guarded(_all, cmd == "again")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
