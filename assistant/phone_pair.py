# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pairing the owner's phone, at the Mac.

  1 The owner opens "Add a phone" in setup's window, or types the command below.
  2 The Mac shows a square code to scan: the Mac's name on the owner's own
    Tailscale network, the port, and a one-time code. Never a key. It's good
    for ten minutes and one phone.
  3 The phone makes its key and sends the public half, with the code, signed
    with that key (phone_door.py's /pair).
  4 Both screens show the same four digits, worked out from that key and the
    code. The owner says yes at the Mac, beside the phone's name.
  5 The Mac saves the public half (devices.py). If the answer is lost on the
    way, the phone asks again whether it's in.

A conversation or a job can never do any of this: the hooks refuse these
commands and close this folder everywhere, the owner's own Claude Code
included (hooks.py), and this refuses to run under Claude Code. The assistant
is never told the code, the digits or the phone's name: they aren't logged,
and no alert has them.

Setup's window and the assistant are separate programs, so what they tell each
other goes through pairing.json, in the phone's owner-only folder. While a
window is open it holds window.lock, and macOS lets go of that however the
window ends: with nobody holding it there's no /pair at all. Five wrong codes
close it too.

Until a household has walls for more people, only the owner's own phone can be
paired. And none can be while alerts couldn't reach the owner away from the
Mac: today that means the alert email, tested and arrived.

    python -m assistant.phone_pair            add a phone
    python -m assistant.phone_pair list       the phones that are in
    python -m assistant.phone_pair off 2      take one off, by its number in that list
    python -m assistant.phone_pair start-over an empty list, for one that's damaged
"""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import hmac
import json
import os
import secrets
import subprocess
import sys
import threading
import time

from assistant import alerts, config, devices, heartbeat, household, json_state, packets, private_logs
from assistant.vlog import log

GOOD_S = 600
WRONG_MOST = 5
WAITING, IN, NO, CLOSED, ANOTHER = "waiting", "in", "no", "closed", "another phone"
IN_ANOTHER = "a phone is already being added in another window"
OSASCRIPT = "/usr/bin/osascript"
# macOS draws the code itself. A row of it to a line: 1 is dark. What it says goes in on standard input: any account on
# the Mac can see the words of a command.
_DRAW = """ObjC.import('CoreImage'); ObjC.import('AppKit');
function run() {
  const says = $.NSFileHandle.fileHandleWithStandardInput.readDataToEndOfFile;
  const draw = $.CIFilter.filterWithName('CIQRCodeGenerator');
  draw.setDefaults;
  draw.setValueForKey(says, 'inputMessage');
  draw.setValueForKey($('M'), 'inputCorrectionLevel');
  const got = $.NSBitmapImageRep.alloc.initWithCIImage(draw.outputImage), rows = [];
  for (let y = 0; y < got.pixelsHigh; y++) {
    let row = '';
    for (let x = 0; x < got.pixelsWide; x++) row += got.colorAtXY(x, y).redComponent < 0.5 ? '1' : '0';
    rows.push(row);
  }
  return rows.join('\\n');
}"""


class CantPair(Exception):
    """Why no phone can be added right now, in words for the owner."""


def _path():
    return devices.folder() / "pairing.json"


def _lock_path():
    return devices.folder() / "window.lock"


def _hold(name, why: str, tries: int = 5):
    """A lock that's let go when this program ends, however it ends. CantPair(why) if it's held."""
    private_logs.owner_only(devices.folder())
    f = os.fdopen(os.open(name, os.O_RDWR | os.O_CREAT, 0o600), "w")
    for left in reversed(range(tries)):
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return f
        except OSError:                       # the door holds one for an instant when it looks
            if left:
                time.sleep(0.05)
    f.close()
    raise CantPair(why)


@contextlib.contextmanager
def adding(wait: bool = True):
    """Setup holds this from before the door is switched on until a phone is in:
    a door that's on with no phone and nobody adding one is switched off
    (phone_door.nobody_left)."""
    with _hold(devices.folder() / "adding.lock", IN_ANOTHER, 20 if wait else 1):
        yield


def _kept() -> dict:
    got = json_state.read(_path(), {})
    return got if isinstance(got, dict) else {}


def _mark(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def digits(code: str, key: str) -> str:
    """The four both screens show: the first four bytes of the SHA-256 of the
    code, a line feed and the key as it was sent, as one number, and its last
    four figures."""
    return f"{int.from_bytes(hashlib.sha256(f'{code}\n{key}'.encode()).digest()[:4]) % 10000:04d}"


# ---- the door's side ------------------------------------------------------------------------------------

def window_open() -> bool:
    """Whether somebody at the Mac has the window open, right now."""
    try:
        with open(_lock_path()) as f:
            fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
        return False                          # nobody was holding it
    except BlockingIOError:
        kept = _kept()
        return kept.get("state") != CLOSED and time.time() < float(kept.get("until") or 0)
    except OSError:
        return False


def asked(code, key: str, name, login: str) -> str:
    """A phone asks to be let in, or whether it is yet. The door has checked
    that the key is one, and that it signed this."""
    code = code if isinstance(code, str) and len(code) <= 100 else ""
    with devices.held("pairing"):
        kept = _kept()
        if kept.get("state") == CLOSED or time.time() >= float(kept.get("until") or 0):
            return CLOSED
        if not hmac.compare_digest(_mark(code), str(kept.get("code") or "")):
            kept["wrong"] = int(kept.get("wrong") or 0) + 1
            if kept["wrong"] >= WRONG_MOST:
                kept["state"] = CLOSED
            json_state.write(_path(), kept)
            return CLOSED if kept["state"] == CLOSED else NO
        phone = kept.get("phone")
        if phone is None:
            kept["phone"] = {"key": key, "name": devices.plain_name(name), "login": login, "digits": digits(code, key)}
            json_state.write(_path(), kept)
        elif phone.get("key") != key:
            return ANOTHER
        return kept["state"]


# ---- the Mac's side ---------------------------------------------------------------------------------------

def why_not() -> str:
    """Why no phone can be added right now, or ""."""
    from assistant import phone_door          # it needs this one
    house, owner = household.load(), household.owner()
    if house.problem or owner is None:
        return f"the household file can't be used ({house.problem})"
    why = alerts.email_problem()
    if why:
        return f"alerts couldn't reach you away from the Mac: {why}"
    if not config.load()["phone"]["on"]:
        return "the phone's door is switched off. Setup's phone step switches it on"
    door = phone_door.state()
    if heartbeat.state(heartbeat.PHONE) != heartbeat.OK or not heartbeat.program_running():
        return "the assistant isn't running, and the phone has to reach it"
    if not door.get("open") or door.get("why"):
        return door.get("why") or "the phone's door isn't open yet. Give it a minute"
    try:
        devices.every()
    except devices.Damaged as e:
        return str(e)
    return ""


class Window:
    """One phone being added: open while the owner looks at it, at the Mac."""

    def __init__(self):
        from assistant import phone_door
        why = why_not()
        if why:
            raise CantPair(why)
        self.owner = household.owner()
        self._held = _hold(_lock_path(), IN_ANOTHER)
        door, self.code, self.until = phone_door.state(), secrets.token_urlsafe(16), time.time() + GOOD_S
        # What the phone scans. Its app reads the same three names.
        self.says = json.dumps({"assistant": 1, "host": door["name"], "port": door["port"], "code": self.code},
                               separators=(",", ":"))
        with devices.held("pairing"):
            json_state.write(_path(), {"code": _mark(self.code), "until": self.until, "wrong": 0, "state": WAITING,
                                       "phone": None})

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self) -> None:
        if not self._held.closed:
            with devices.held("pairing"):
                _path().unlink(missing_ok=True)
            self._held.close()

    def picture(self) -> list[str]:
        """The square code, a row of 1s and 0s to a line."""
        try:
            got = subprocess.run([OSASCRIPT, "-l", "JavaScript", "-e", _DRAW], capture_output=True, text=True, timeout=30,
                                 input=self.says)
            rows = got.stdout.split()
        except (OSError, subprocess.SubprocessError):
            rows = []
        if len(rows) < 21 or any(len(r) != len(rows) or set(r) - {"0", "1"} for r in rows):
            raise CantPair("macOS didn't draw the code")
        return rows

    def phone(self) -> tuple[str, str] | None:
        """(its name, the four digits) once one has asked. CantPair once the
        window has closed itself."""
        kept = _kept()
        if kept.get("state") == CLOSED:
            raise CantPair("five wrong codes came in, so this was closed. Start again for a new one")
        got = kept.get("phone")
        if got is None and time.time() >= self.until:
            raise CantPair("ten minutes went by with no phone. Start again for a new code")
        return (got["name"], got["digits"]) if got else None

    def answer(self, yes: bool, digits_: str) -> str:
        """The owner's click. `digits_` is what they were looking at: a yes is
        for that phone and no other. What to say."""
        with devices.held("pairing"):
            kept = _kept()
            got = kept.get("phone")
            if kept.get("state") != WAITING or not got or got["digits"] != digits_:
                raise CantPair("that phone isn't asking any more")
            if not yes:
                json_state.write(_path(), {**kept, "state": NO})
                return "Not added."
            if time.time() >= self.until:
                raise CantPair("the ten minutes are up. Start again for a new code")
            now = household.owner()
            if now is None or now != self.owner:
                raise CantPair("the household changed while this was open. Start again")
            devices.add(got["key"], got["name"], household.phone_line(now.id), got["login"])
            with contextlib.suppress(OSError):    # it's in either way; only the phone doesn't hear it from here
                json_state.write(_path(), {**kept, "state": IN})
        log("[phone] a phone was added at the Mac")
        _tell("A phone was added", "A phone was paired with the assistant, at the Mac. If that wasn't you, take it off: "
              "in setup's window, or by typing python -m assistant.phone_pair at the Mac.", "phone-added")
        return "Added. The phone says so too in a moment."


def _tell(title: str, text: str, tag: str) -> None:
    alerts.owner(title, text, security=True, tag=tag, only_at_the_mac=True,
                 packet=packets.make(text, origin="code", sender="phone pairing", source="pairing a phone"))


def start_over() -> None:
    """An empty list, for one that's damaged. Every phone has to be added again."""
    from assistant import phone_door
    devices.start_over()
    phone_door.nobody_left()
    log("[phone] the list of phones was started over at the Mac")
    _tell("Every phone was taken off", f"The list of phones was started over, at the Mac. {THEN}", "phone-removed")


THEN = ("If it's lost or going to somebody else, there's a second step: remove it on Tailscale's admin page too, under "
        "Machines.")


def take_off(device: str, wait: bool = True) -> bool:
    """Off from its next request on, and out of whatever it was in the middle
    of. The owner is told, which can take a while (an email): without `wait`,
    that goes on by itself. After the last one the door is switched off too."""
    from assistant import phone_door
    gone = devices.remove(device)
    if gone:
        phone_door.nobody_left()
        log("[phone] a phone was taken off")
        telling = threading.Thread(target=_tell, daemon=not wait, args=(
            "A phone was taken off", f"A phone can't reach the assistant any more. {THEN}", "phone-removed"))
        telling.start()
        if wait:
            telling.join()
    return gone


# ---- in a Terminal window -----------------------------------------------------------------------------------

def drawn(rows: list[str]) -> str:
    """The code in half-height blocks, dark on white whatever the window's colors, with the white edge it needs."""
    wide = len(rows[0]) + 6
    rows = ["0" * wide] * 3 + [f"000{r}000" for r in rows] + ["0" * wide] * 3
    rows += ["0" * wide] * (len(rows) % 2)
    look = {("1", "1"): "\u2588", ("1", "0"): "\u2580", ("0", "1"): "\u2584", ("0", "0"): " "}
    return "\n".join("\033[30;107m" + "".join(look[p] for p in zip(a, b)) + "\033[0m" for a, b in zip(rows[::2], rows[1::2]))


def _add(ask=input, sleep=time.sleep) -> int:
    with Window() as window:
        print(drawn(window.picture()))
        print("\nOn the phone: open the assistant's app and scan this. It's good for ten minutes and one phone.\n"
              "Control and C stops it.\n")
        while (got := window.phone()) is None:
            sleep(1)
        name, four = got
        print(f"{name} is asking. Its screen should say {four}.")
        said = " ".join(ask("Does it say the same four digits? Type yes to add it: ").lower().split())
        print(window.answer(said in ("yes", "y"), four))
        if said in ("yes", "y"):
            with contextlib.suppress(KeyboardInterrupt):      # it's in already
                sleep(5)                      # for the phone to hear so
    return 0


def about(p: devices.Phone) -> str:
    """When it was added and last here, for the owner."""
    from assistant import app_versions        # here: it needs the lines, and they need this
    got = app_versions.words(p.id)
    return (f"added {time.strftime('%B %-d, %Y', time.localtime(p.paired))}, last here "
            f"{time.strftime('%B %-d', time.localtime(p.seen))}" + (f", {got}" if got else "")
            + ("" if devices.standing(p.id)[1] else " (refused: its line has changed since, so it needs adding again)"))


def _list() -> list[str]:
    return [f"{n}. {p.name}, {about(p)}" for n, p in enumerate(devices.every(), 1)] or ["No phone has been added."]


def _ids() -> set[str] | None:
    try:
        return {p.id for p in devices.every()}
    except devices.Damaged:
        return None


def _what_changed(before: set[str] | None) -> str:
    """Read from the list, so it's never said that nothing was added when something was."""
    now = _ids()
    if now is None or before is None:
        return "Type python -m assistant.phone_pair list to see which phones are in."
    return ("The phone was added." if now - before else "The phone was taken off." if before - now else
            "Nothing was added or taken off.")


def main(argv: list[str]) -> int:
    cmd, *rest = argv or ["add"]
    if (cmd, len(rest)) not in (("add", 0), ("list", 0), ("off", 1), ("start-over", 0)):
        print("usage: python -m assistant.phone_pair [list | off NUMBER | start-over]")
        return 2
    if not (sys.stdin.isatty() and sys.stdout.isatty()) or any(
            os.environ.get(k) for k in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")):
        print("Phones are the owner's to add and take off, so this only runs in a Terminal window at the Mac, typed by "
              "them, never from Claude Code.")
        return 1
    before = _ids()
    try:
        if cmd == "add":
            return _add()
        if cmd == "start-over":
            if input("Every phone is taken off, and each one has to be added again. Type yes: ").strip().lower() not in ("yes", "y"):
                print("Nothing changed.")
                return 1
            start_over()
            print(f"Done. No phone can reach the assistant until it's added again. {THEN}")
            return 0
        if cmd == "list":
            print("\n".join(_list()))
            return 0
        phones = devices.every()
        if not rest[0].isdecimal() or not 0 < int(rest[0]) <= len(phones):
            print("There's no phone with that number. python -m assistant.phone_pair list shows them.")
            return 1
        phone = phones[int(rest[0]) - 1]
        if input(f"Take {phone.name} off? Type yes: ").strip().lower() not in ("yes", "y"):
            print("Nothing changed.")
            return 1
        take_off(phone.id)
        print(f"Off. {THEN}")
        return 0
    except (CantPair, devices.Damaged) as e:
        said = str(e)
        print(f"{said[:1].upper()}{said[1:]}.")
    except (EOFError, KeyboardInterrupt):
        print("\nStopped. " + _what_changed(before))
    except (OSError, ValueError) as e:
        print(f"Something went wrong ({type(e).__name__}). {_what_changed(before)}")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
