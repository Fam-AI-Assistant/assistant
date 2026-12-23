# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the orb's buttons ask for, the alerts it shows, and its panels.

The orb and the assistant are two programs that leave each other small files,
so either can stop without the other (signals.py has the rest of them).

  state/ask.json      {"id", "what", "ts"}: the orb was asked to stop, replay,
                      mute or unmute. The newest one is the one that counts.
  orb/muted.json      whether it's muted, kept through a restart: a voice
                      that comes back by itself at night is the wrong surprise
  state/document.json the document that's up on the Mac's screen, laid out for
                      the orb to draw: "key" is this showing of it, "go"
                      changes with anything in it (a card's figures, say)
  state/document_drawn.json {"key", "go", "at"}: the orb has it on the screen
  state/document_closed.json {"key"}: somebody closed it there
  state/typed/        what was typed in a panel, a file each: {"text",
                      "about", "began", "ts"}. Whoever removes one has it: the
                      assistant to act on it, or the orb to say it wasn't sent.
                      An old one is the orb's
  state/pictures.json the pictures that are up: {"key", "words", "at", "shown":
                      [{"id", "title", "site", "width", "height"}], "folder"}.
                      The folder is where they're kept, inside the
                      assistant's own; the orb shows only these from it
  state/pictures_drawn.json {"key", "drawn"}: how many of them the orb has on
                      the screen
  state/pictures_closed.json {"key"}: somebody closed them there. They can be
                      brought back until they're a day old
  state/panel.json    {"id", "do", "which", "ts"}: something about a panel said
                      out loud (console.py), for the orb to do
  orb/window/beat.json {"at", "pid", "seen", "panels"}: the orb is up, whether
                      anybody could see it (not behind a lock, say), and which
                      panels are open
  orb/alerts/         one file for each alert on the orb:
    <id>.json         what it says, left by whichever program had the alert
    <id>.shown        the orb has it on the screen (the "go" it was sent with)
    <id>.closed       somebody closed it there

A document counts as drawn once the orb says that very drawing is on the
screen, never because it was sent.

An alert only counts as shown once the orb says so. If the orb isn't up, or
nobody could see it, or it doesn't say so in a few seconds, alerts.py goes on
to macOS's own notification, and to email. Closing one at the orb marks it
read in the Mac's Messages, the same as opening it there. A security alert
stays on the list of ones the owner hasn't seen, whoever closes it.

The same asks can be typed at the Mac, for when the orb isn't there:

    python -m assistant.orb_controls stop | replay | mute | unmute
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
import re
import secrets
import sys
import time

from assistant import canvas, config, household, json_state, messages, private_logs, secret_shapes, signals
from assistant.vlog import log

ASKS = ("stop", "replay", "mute", "unmute")
ASK_FRESH_S = 5                               # one left while the program was starting isn't acted on later
LOOK_EVERY_S = 0.1
BEAT_FRESH_S = 30                             # it's every ten seconds (orb/main.js)
SHOWN_WAIT_S = 4                              # for the orb to say it's on the screen
SWEEP_EVERY_S = 2
KEPT_S = 24 * 3600                            # an alert nobody closed leaves the orb; it's still in Messages
MOST = 20
TITLE_MAX, TEXT_MAX = 100, 600
PANELS = ("document", "conversation", "pictures", "usage", "looks")      # usage: the plan's meters
PANEL_DOES = ("show", "close", "bigger", "smaller", "move", "back")
PANELS_EVERY_S = 0.5
CARDS_EVERY_S = 30                            # how often the figures on a document that's up are looked at again
DOCUMENT_KEPT_S = 24 * 3600                   # nobody closed it, and it leaves the screen; it's still saved
PICTURES_KEPT_S = 24 * 3600                   # the same for pictures (state.js has it too)
PICTURES_WAIT_S = 15                          # for the orb to say they're on the screen: its first panel can be slow to open
TYPED_MOST, ABOUT_MOST = 4000, 120
TYPED_KEPT_S = 24 * 3600                      # one no orb came back for
_TYPED = re.compile(r"[0-9a-z]{1,64}")
_ID = re.compile(r"[0-9a-f]{12}")
_said_trouble = False


def _orb():
    return private_logs.HOME / "orb"


# ---- muted or not ----------------------------------------------------------------------------

def was_muted() -> bool:
    got = json_state.read(_orb() / "muted.json", None)
    return isinstance(got, dict) and got.get("muted") is True


def keep_muted(on: bool) -> None:
    try:
        json_state.write(_orb() / "muted.json", {"muted": bool(on)})
    except (OSError, ValueError) as e:
        log(f"[orb] whether it's muted couldn't be saved ({type(e).__name__}); it holds until the next start")


# ---- the orb's buttons --------------------------------------------------------------------------

def _ask_file():
    return signals.folder() / "ask.json"


def ask(what: str) -> None:
    """Leaves the same note the orb's buttons do."""
    private_logs.owner_only(signals.folder())
    json_state.write(_ask_file(), {"id": secrets.token_hex(8), "what": what, "ts": time.time()})


class Asks:
    """The newest thing asked for, once each. One from before this start
    doesn't count."""

    def __init__(self):
        self._last = (self._look() or {}).get("id")

    @staticmethod
    def _look() -> dict | None:
        d = json_state.read(_ask_file(), None)
        if (isinstance(d, dict) and isinstance(d.get("id"), str) and d.get("what") in ASKS
                and isinstance(d.get("ts"), (int, float))):
            return d
        return None

    def next(self) -> str:
        d = self._look()
        if d is None or d["id"] == self._last:
            return ""
        self._last = d["id"]
        return d["what"] if abs(time.time() - d["ts"]) < ASK_FRESH_S else ""


async def serve(line, listening, stop: asyncio.Event, every_s: float = LOOK_EVERY_S) -> None:
    """Does what's asked, and keeps the orb told which of its buttons would do
    anything. `line` is main.MacLine; `listening()` is whether a microphone is
    open: what's said next is on its way then, so nothing is played over it."""
    asks, told, ways = Asks(), None, {"stop": line.stop_talking, "replay": line.replay,
                                      "mute": lambda: line.mute(True), "unmute": lambda: line.mute(False)}
    while not stop.is_set():
        try:
            what = asks.next()
            if what and not (what == "replay" and listening()):
                done = ways[what]()
                if asyncio.iscoroutine(done):
                    await done
            now = line.controls()
            if now != told and signals.set_controls(now):      # one that couldn't be left is tried again
                told = now
        except Exception as e:
            log(f"[orb] something asked for at the orb wasn't done ({type(e).__name__})")
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(stop.wait(), every_s)


# ---- is it up? -------------------------------------------------------------------------------------

def beat() -> dict | None:
    """The orb's last beat, if it makes sense."""
    d = json_state.read(_orb() / "window" / "beat.json", None)
    if (isinstance(d, dict) and isinstance(d.get("at"), (int, float)) and not isinstance(d["at"], bool)
            and type(d.get("pid")) is int and d["pid"] > 1):
        return d
    return None


def _there(pid: int) -> bool:
    try:
        os.kill(pid, 0)                       # 0 asks whether it's there; it sends nothing
        return True
    except PermissionError:
        return True
    except (OSError, OverflowError):
        return False


def up(now: float | None = None) -> bool:
    """The orb's program is running and going round."""
    d, now = beat(), time.time() if now is None else now
    return bool(d and abs(now - d["at"]) <= BEAT_FRESH_S and _there(d["pid"]))


def can_be_seen(now: float | None = None) -> bool:
    d = beat()
    return bool(d and d.get("seen") is True and up(now))


# ---- the panels ------------------------------------------------------------------------------------------

def panels_up() -> list[str]:
    """Which panels are open on a screen somebody could see."""
    d = beat()
    open_now = d.get("panels") if d else None
    return [p for p in PANELS if p in open_now] if isinstance(open_now, list) and can_be_seen() else []


def may_tell(do: str, which: str = "") -> bool:
    """Whether the orb would do this just now, and has something to show."""
    if do == "show":
        return can_be_seen() and (which != "pictures" or pictures_kept() is not None) and (
            which != "usage" or bool(config.CFG["show_usage"]) and (signals.folder() / "plan_use.json").exists())
    there = panels_up()
    return which in there if which else bool(there)


def tell_panel(do: str, which: str = "") -> bool:
    """Has the orb do something about a panel. `which` is "" for the last one used."""
    if do not in PANEL_DOES or which not in ("", *PANELS):
        return False
    try:
        private_logs.owner_only(signals.folder())
        json_state.write(signals.folder() / "panel.json",
                         {"id": secrets.token_hex(8), "do": do, "which": which, "ts": time.time()})
        return True
    except (OSError, ValueError) as e:
        log(f"[orb] the orb couldn't be told about a panel ({type(e).__name__})")
        return False


def take_typed(now: float | None = None) -> list[dict]:
    """What was typed in the panels since the last look, oldest first:
    [{"text", "about", "began"}]. Removing the file is what makes it ours; one
    the orb took back first was told to be not sent, so it isn't acted on."""
    now = time.time() if now is None else now
    try:
        there = [p for p in (signals.folder() / "typed").glob("*.json") if _TYPED.fullmatch(p.stem)]
    except OSError:
        return []
    got = []
    for path in there:
        d = json_state.read(path, None)
        if isinstance(d, dict) and ASK_FRESH_S < abs(now - _number(d.get("ts"))) < TYPED_KEPT_S:
            continue                          # too late (the Mac slept, say): the orb takes it back and says so
        try:
            path.unlink()
        except OSError:
            continue
        if not isinstance(d, dict) or not isinstance(d.get("text"), str) or not d["text"].strip():
            continue
        ts, began = _number(d.get("ts")), _number(d.get("began"))
        if abs(now - ts) > ASK_FRESH_S:
            continue
        got.append({"text": d["text"][:TYPED_MOST], "about": str(d.get("about") or "")[:ABOUT_MOST],
                    "began": began if 0 < began <= ts else ts, "ts": ts})
    return sorted(got, key=lambda d: d["ts"])


def _number(value) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


async def hear_typed(put, stop: asyncio.Event, every_s: float = LOOK_EVERY_S) -> None:
    """Hands on what's typed in a panel: `put(text, began, about)`."""
    while not stop.is_set():
        try:
            for d in await asyncio.to_thread(take_typed):
                put(d["text"], d["began"], d["about"])
        except Exception as e:
            log(f"[orb] what was typed at the orb wasn't taken ({type(e).__name__})")
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(stop.wait(), every_s)


class Paper:
    """The document that's up at the Mac, kept where the orb draws it from,
    and what the orb says about it kept in the line's records."""

    def __init__(self, line: str | None = household.MAC):
        self.line = line
        self._laid: dict | None = None        # what's in document.json: {"key", "go", ...}
        self._cards: list[dict] = []          # the figures in it
        self._filled_at = 0.0
        self._drawn = ""                      # the last drawing already in the records

    @staticmethod
    def _file(name: str):
        return signals.folder() / name

    def _clear(self) -> None:
        self._laid, self._cards = None, []
        self._file("document.json").unlink(missing_ok=True)

    def look(self, now: float | None = None) -> None:
        """Once round. Blocking."""
        now = time.time() if now is None else now
        up = canvas.on_screen(self.line) if household.may(self.line, "documents") else None
        if up is None:
            self._clear()
            return
        rec, sent = up
        key = f"{rec['id']}:{int(sent.get('version') or 0)}:{sent.get('at')}"
        closed = json_state.read(self._file("document_closed.json"), None)
        if isinstance(closed, dict) and closed.get("key") == key or now - _number(sent.get("at")) > DOCUMENT_KEPT_S:
            canvas.take_down(self.line, at=sent.get("at"))
            self._clear()
            return
        if int(sent.get("version") or 0) != int(rec["version"]):
            # It changed since it was sent, and what was sent isn't kept: the
            # drawing of it stays, if there is one, until it's put up again.
            if self._laid is None:
                was = json_state.read(self._file("document.json"), None)
                self._laid = was if isinstance(was, dict) and was.get("key") == key else None
            if self._laid is None or self._laid.get("key") != key:
                self._clear()
            return
        if self._laid is None or self._laid.get("key") != key or not 0 <= now - self._filled_at < CARDS_EVERY_S:
            page, figures = canvas.drawing(rec, self.line, now)
            go = hashlib.sha256(json.dumps(page, sort_keys=True).encode()).hexdigest()[:16]
            if self._laid is None or (self._laid.get("key"), self._laid.get("go")) != (key, go):
                private_logs.owner_only(signals.folder())
                laid = {"key": key, "go": go, **page}
                json_state.write(self._file("document.json"), laid)
                self._laid, self._cards = laid, figures
            self._filled_at = now
        self._note_drawn(rec, sent)

    def _note_drawn(self, rec: dict, sent: dict) -> None:
        told = json_state.read(self._file("document_drawn.json"), None)
        mark = json.dumps(told, sort_keys=True) if isinstance(told, dict) else ""
        if not mark or mark == self._drawn or (told.get("key"), told.get("go")) != (self._laid["key"], self._laid["go"]):
            return
        canvas.drew(self.line, rec["id"], rec["version"], self._cards,
                    now=max(_number(told.get("at")), _number(sent.get("at"))))
        self._drawn = mark


async def keep_paper(stop: asyncio.Event, every_s: float = PANELS_EVERY_S) -> None:
    """Keeps what the orb draws the same as what's up."""
    paper, trouble = Paper(), ""
    while not stop.is_set():
        try:
            await asyncio.to_thread(paper.look)
            trouble = ""
        except Exception as e:
            if type(e).__name__ != trouble:   # once, not twice a second
                trouble = type(e).__name__
                log(f"[orb] the document that's up couldn't be laid out for the orb ({trouble})")
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(stop.wait(), every_s)


# ---- pictures (pictures.py finds them) ----------------------------------------------------------------

def _pictures(name: str = "pictures") -> dict:
    got = json_state.read(signals.folder() / f"{name}.json", None)
    return got if isinstance(got, dict) else {}


def pictures_kept(now: float | None = None) -> dict | None:
    """The last pictures that were put up, closed since or not, for a day."""
    got, now = _pictures(), time.time() if now is None else now
    shown = got.get("shown")
    return got if isinstance(got.get("key"), str) and isinstance(shown, list) and shown \
        and -60 <= now - _number(got.get("at")) <= PICTURES_KEPT_S else None


def why_no_pictures() -> str:
    """Why nobody at the Mac could see pictures just now, or ""."""
    if can_be_seen():
        return ""
    return "the Mac's screen is locked or somebody else is using it" if up() else \
        "the orb isn't open on the Mac, and that's where they show"


_putting_up = asyncio.Lock()                  # two asked for in one breath go up one after the other


async def show_pictures(them: list[dict], words: str, line: str = household.MAC, wait_s: float = PICTURES_WAIT_S) -> str:
    """Puts these up beside the orb, in place of the last ones, and says where
    they are once the orb says it drew them, and which ones went if any were
    still up. Raises if it doesn't."""
    async with _putting_up:
        was = pictures_kept()
        there = was is not None and _pictures("pictures_drawn").get("key") == was["key"] != _pictures("pictures_closed").get("key")
        where = await _put_up(them, words, line, wait_s)
    return f"{where}, in place of the ones of \"{was.get('words')}\", which aren't on the screen any more" if there else where


async def _put_up(them: list[dict], words: str, line: str, wait_s: float) -> str:
    from assistant import pictures            # here: the watch for dead lines needs none of what it brings
    key = secrets.token_hex(8)
    file = private_logs.owner_only(signals.folder()) / "pictures.json"
    json_state.write(file, {"key": key, "words": words, "at": time.time(),
                            "folder": str(pictures.folder(line).relative_to(private_logs.HOME)),
                            "shown": [{k: p[k] for k in ("id", "title", "site", "width", "height")} for p in them]})
    end = time.monotonic() + wait_s
    while time.monotonic() < end:
        drawn = _pictures("pictures_drawn")
        n = drawn.get("drawn")
        if drawn.get("key") == key and type(n) is int and n > 0:
            return "up beside the orb" if n >= len(them) else f"found, but only {n} of them came up beside the orb"
        await asyncio.sleep(0.05)
    if _pictures().get("key") == key:         # not drawn late, after it's been said they aren't there
        file.unlink(missing_ok=True)
    raise TimeoutError("the orb didn't say they were drawn")


# ---- alerts on the orb --------------------------------------------------------------------------------

def _alerts():
    return _orb() / "alerts"


def _cut(text, most: int) -> str:
    s = str(text or "").strip()
    return s if len(s) <= most else s[:most - 3].rstrip() + "..."


def _all() -> dict[str, dict]:
    """What's on the orb now, by id."""
    try:
        names = [p.stem for p in _alerts().glob("*.json")]
    except OSError:
        return {}
    got = {n: json_state.read(_alerts() / f"{n}.json", None) for n in names if _ID.fullmatch(n)}
    return {n: d for n, d in got.items() if isinstance(d, dict)}


def _drop(entry: str) -> None:
    # The note that it was closed goes last: until then it's still to be marked read.
    for end in ("json", "shown", "closed"):
        with contextlib.suppress(OSError):
            (_alerts() / f"{entry}.{end}").unlink(missing_ok=True)


def leave_alert(title: str, text: str, *, entry: str | None = None, tag: str = "", security: bool = False,
                gentle: bool = False) -> tuple[str, str] | None:
    """Puts one where the orb looks. `entry` is its id in the Mac's Messages,
    so closing it can mark it read; `gentle` (a reminder) doesn't turn the orb
    red. Gives back its id and this showing's own mark, or None if it couldn't
    be left. One with the same tag takes the place of the last."""
    global _said_trouble
    entry = entry if entry and _ID.fullmatch(entry) else secrets.token_hex(6)
    go = secrets.token_hex(6)
    try:
        folder = private_logs.owner_only(_alerts())
        for old, d in _all().items():
            if tag and d.get("tag") == tag and old != entry and not d.get("security"):
                _drop(old)
        for end in ("shown", "closed"):
            (folder / f"{entry}.{end}").unlink(missing_ok=True)
        json_state.write(folder / f"{entry}.json", {
            "id": entry, "go": go, "at": time.time(), "title": _cut(secret_shapes.scrub(str(title or "")), TITLE_MAX),
            "text": _cut(secret_shapes.scrub(str(text or "")), TEXT_MAX),
            "tag": tag, "security": bool(security), "gentle": bool(gentle)})
        _said_trouble = False
        return entry, go
    except (OSError, ValueError, TypeError) as e:
        if not _said_trouble:
            _said_trouble = True
            log(f"[orb] an alert couldn't be left for the orb ({type(e).__name__})")
        return None


def show_alert(title: str, text: str, *, wait_s: float | None = None, **how) -> bool:
    """Shows it at the orb. True only once the orb says it's on the screen.
    Left there either way: an orb that opens later, or a screen that's
    unlocked later, still shows it."""
    wait_s = SHOWN_WAIT_S if wait_s is None else wait_s
    if _just_closed(how.get("entry")):        # a reminder's repeat, as somebody closed the last one
        return True
    could = can_be_seen()
    left = leave_alert(title, text, **how)
    if left is None or not could:
        return False
    entry, go = left
    end = time.monotonic() + wait_s
    while time.monotonic() < end:
        with contextlib.suppress(OSError, ValueError):
            if (_alerts() / f"{entry}.shown").read_text(encoding="utf-8").strip() == go:
                return True
        time.sleep(0.05)
    log("[orb] the orb didn't say an alert was on the screen")
    return False


def _just_closed(entry: str | None) -> bool:
    """Closed at the orb a moment ago, and not marked read yet: it is now."""
    if not entry or not _ID.fullmatch(entry) or not (_alerts() / f"{entry}.closed").exists():
        return False
    messages.set_read(household.MAC, [entry])
    if not messages.is_read(household.MAC, entry):
        return False
    _drop(entry)
    return True


def sweep(now: float | None = None) -> int:
    """Marks what was closed at the orb as read, and takes off it what was
    closed, read somewhere else, or has been there a day. How many went."""
    now, gone = time.time() if now is None else now, 0
    try:
        closed = {p.stem for p in _alerts().glob("*.closed") if _ID.fullmatch(p.stem)}
    except OSError:
        return 0
    there = _all()
    if not closed and not there:
        return 0
    try:
        messages.all_of(household.MAC, strict=True)
    except OSError:
        return 0                              # the list can't be read just now: all of it is tried again
    for entry in closed:
        messages.set_read(household.MAC, [entry])
        if messages.is_read(household.MAC, entry) is False:
            continue                          # the list couldn't be saved: it's tried again
        _drop(entry)
        gone += 1
    # Too many: the oldest go, and a security alert only after everything else.
    left = sorted((e for e in there if e not in closed),
                  key=lambda e: (there[e].get("security") is True, _at(there[e])), reverse=True)
    for n, entry in enumerate(left):
        if n >= MOST or not -60 <= now - _at(there[entry]) <= KEPT_S or messages.is_read(household.MAC, entry):
            _drop(entry)
            gone += 1
    return gone


def _at(d: dict) -> float:
    at = d.get("at")
    return float(at) if isinstance(at, (int, float)) else 0.0


async def keep_swept(stop: asyncio.Event, every_s: float = SWEEP_EVERY_S) -> None:
    while not stop.is_set():
        try:
            await asyncio.to_thread(sweep)
        except Exception as e:
            log(f"[orb] what was closed at the orb wasn't looked at ({type(e).__name__})")
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(stop.wait(), every_s)


# ---- at the Mac ----------------------------------------------------------------------------------------

def main(argv: list[str]) -> int:
    if len(argv) != 1 or argv[0] not in ASKS:
        print("usage: .venv/bin/python -m assistant.orb_controls " + " | ".join(ASKS))
        return 2
    if argv[0] in ("mute", "unmute"):         # so it holds even with the assistant stopped
        keep_muted(argv[0] == "mute")
    try:
        ask(argv[0])
    except (OSError, ValueError) as e:
        print(f"That couldn't be passed on ({type(e).__name__}).")
        return 1
    print("Asked.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
