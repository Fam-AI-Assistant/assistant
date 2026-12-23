# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pairing a phone at the Mac: the owner's, or somebody else's here.

  1 The owner opens "Add a phone" in setup's window for their own, or types the
    command below. They pick whose it is before there's a code.
  2 The Mac shows a square code to scan: the Mac's name on the owner's own
    Tailscale network, the port, and a one-time code. Never a key. It's good
    for ten minutes, one phone, and the person they picked.
  3 The phone makes its key and sends the public half, with the code, signed
    with that key (phone_door.py's /pair).
  4 Both screens show the same four digits, worked out from that key and the
    code. The owner says yes at the Mac, beside the phone's name, whose it is
    and which Tailscale login it came with.
  5 The Mac saves the public half (devices.py). If the answer is lost on the
    way, the phone asks again whether it's in.

A conversation or a job can never do any of this: the hooks refuse these
commands and close this folder everywhere, the owner's own Claude Code
included (hooks.py), and this refuses to run under Claude Code. The assistant
is never told the code, the digits, the login or the phone's name: they aren't
logged, and no alert has them. When somebody else has another phone added, they
hear about it on the ones they had.

Setup's window and the assistant are separate programs, so what they tell each
other goes through pairing.json, in the phone's owner-only folder. While a
window is open it holds window.lock, and macOS lets go of that however the
window ends: with nobody holding it there's no /pair at all. Five wrong codes
close it too.

None can be added while alerts couldn't reach the owner away from the Mac:
today that means the alert email, tested and arrived.

Somebody else's phone, on top of that:
  * a child's or a guest's is refused, here and at the door, unless the owner
    has said that one may have a phone. For a child setup asks it beside
    Anthropic's own terms (not_theirs);
  * is signed in to Tailscale as them, never as the owner: with one login for
    two people, neither could be told from the other. The owner shares the Mac
    with that login, and only the phone's door through it (setup_people.sharing);
  * waits for the owner's answers about what they may have (setup_people.py);
  * waits for the wall check, run fresh before the code is shown and again at
    the yes (line_walls_check.py). If it finds anything, there's no phone.

    python -m assistant.phone_pair            add a phone
    python -m assistant.phone_pair answers    what somebody else may have, asked again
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

from assistant import alerts, apns, config, devices, heartbeat, household, json_state, line_walls_check, messages, packets, private_logs
from assistant.vlog import log

MAY_HAVE_ONE = (household.OWNER, household.ADULT, household.KID, household.GUEST)      # a change here is a change to the walls: it gets its own review
KINDS = {household.ADULT: "an adult", household.KID: "a child", household.GUEST: "a guest"}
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


def for_somebody_else() -> bool:
    """Whether the window that's open is for a phone that isn't the owner's, so
    one with another Tailscale login may knock."""
    return window_open() and _kept().get("owners") is False


def _wrong_login(kept: dict, login: str, macs: str) -> str:
    """Why a phone with this login can't be that person's, or ""."""
    macs_own = login.strip().lower() == macs.strip().lower()
    if kept.get("owners") and not macs_own:
        return "that phone isn't signed in to Tailscale the way this Mac is"
    if macs_own and not kept.get("owners"):
        return ("that phone is signed in to Tailscale as you. It has to be signed in as the person whose phone it is, or the "
                "assistant couldn't tell the two of you apart")
    return _somebody_elses(str(kept.get("person") or ""), login)


def _somebody_elses(who: str, login: str) -> str:
    """One login for two people is refused, whichever of them came first."""
    return ("that phone has the same Tailscale login as somebody else's phone here. Each person needs a login of their own, or "
            "the assistant couldn't tell them apart"
            if any(p.person != who and devices.login_mark(p.id, login) == p.login for p in devices.every()) else "")


def asked(code, key: str, name, login: str, macs: str) -> str:
    """A phone asks to be let in, or whether it is yet. The door has checked
    that the key is one, and that it signed this. `login` is the Tailscale
    login it came with, and `macs` this Mac's own. A phone with the right code
    and the wrong login closes the window: the owner reads why, the phone doesn't."""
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
            try:
                why = _wrong_login(kept, login, macs)
            except devices.Damaged as e:
                why = str(e)
            if why:
                json_state.write(_path(), {**kept, "state": CLOSED, "why": why})
                return CLOSED
            kept["phone"] = {"key": key, "name": devices.plain_name(name), "from": login.strip(), "digits": digits(code, key),
                             "login": devices.login_mark(devices.id_of(key), login)}
            json_state.write(_path(), kept)
        elif phone.get("key") != key:
            return ANOTHER
        return kept["state"]


# ---- the Mac's side ---------------------------------------------------------------------------------------

def not_theirs(person: household.Person | None) -> str:
    """Why this person can't have a phone here at all, or "". A child's or a guest's needs the owner's own yes, whatever else was answered."""
    if person is None:
        return "there's nobody here by that name"
    if person.tier not in MAY_HAVE_ONE:
        return "nobody like that can have a phone here"
    if person.tier in (household.KID, household.GUEST) and not (person.answers.given_as and person.answers.own_phone):
        return f"you haven't said this {KINDS[person.tier].partition(' ')[2]} may have a phone of their own (./setup.sh open each person)"
    return ""


def _walls() -> str:
    """Why the walls aren't there for somebody else's phone, or "". Run now, whatever the last one said."""
    got = line_walls_check.check()
    return "" if got and got["ok"] else (
        "the check on who can reach what found a problem, so nobody else's phone can be added until it's mended. To see what, "
        "type .venv/bin/python -m assistant.line_walls_check")


def why_not(who: str = "") -> str:
    """Why no phone can be added right now, or "". `who`: whose, if it isn't the owner's."""
    from assistant import phone_door          # it needs this one
    house, owner = household.load(), household.owner()
    if house.problem or owner is None:
        return f"the household file can't be used ({house.problem})"
    person = house.people.get(who) if who else owner
    why = not_theirs(person)
    if why:
        return why
    if person.tier != household.OWNER and not person.answers.given_as:
        return f"you haven't said yet what {first(person)} may have. .venv/bin/python -m assistant.phone_pair asks that first"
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
    return _walls() if person.tier != household.OWNER else ""


def first(person: household.Person) -> str:
    return person.name.split()[0]


class Window:
    """One phone being added, for one person: open while the owner looks at it,
    at the Mac. `who`: their id, if it isn't the owner's own."""

    def __init__(self, who: str = ""):
        from assistant import phone_door
        why = why_not(who)
        if why:
            raise CantPair(why)
        self.owner = household.owner()
        self.person = household.load().people.get(who) if who else self.owner
        if self.owner is None or not_theirs(self.person):
            raise CantPair("the household just changed. Start again")
        self.owners = self.person.tier == household.OWNER
        self._held = _hold(_lock_path(), IN_ANOTHER)
        door, self.code, self.until = phone_door.state(), secrets.token_urlsafe(16), time.time() + GOOD_S
        # What the phone scans. Its app reads the same three names.
        self.says = json.dumps({"assistant": 1, "host": door["name"], "port": door["port"], "code": self.code},
                               separators=(",", ":"))
        with devices.held("pairing"):
            json_state.write(_path(), {"code": _mark(self.code), "until": self.until, "wrong": 0, "state": WAITING,
                                       "phone": None, "person": self.person.id, "owners": self.owners})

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
            raise CantPair(f"{kept['why']}. Nothing was added. Start again for a new code" if kept.get("why") else
                           "five wrong codes came in, so this was closed. Start again for a new one")
        got = kept.get("phone")
        if got is None and time.time() >= self.until:
            raise CantPair("ten minutes went by with no phone. Start again for a new code")
        return (got["name"], got["digits"]) if got else None

    def login(self) -> str:
        """The Tailscale login of the phone that's asking. For the owner's own
        eyes, in this window: it's written down nowhere else, and gone when the
        window closes."""
        return str((_kept().get("phone") or {}).get("from") or "")

    def whose(self) -> str:
        """Whose phone is being added, and what they are here."""
        return "yours" if self.owners else f"{self.person.name}'s, {KINDS[self.person.tier]} here"

    def _for(self) -> str:
        return "" if self.owners else f" for {self.person.name}"

    def _same_people(self) -> None:
        now = household.load()
        if household.owner() != self.owner or now.people.get(self.person.id) != self.person:
            raise CantPair("the household changed while this was open. Start again")

    def answer(self, yes: bool, digits_: str) -> str:
        """The owner's click. `digits_` is what they were looking at: a yes is
        for that phone and no other. What to say."""
        if yes and not self.owners:           # no walls, no phone: looked at with their line as it will be
            self._same_people()
            household.phone_line(self.person.id)
            why = _walls()
            if why:
                raise CantPair(why)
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
            self._same_people()
            why = _somebody_elses(self.person.id, got["from"])
            if why:                           # its login was somebody's already: a phone of theirs came in meanwhile
                raise CantPair(why)
            added = devices.add(got["key"], got["name"], household.phone_line(self.person.id), got["login"])
            with contextlib.suppress(OSError):    # it's in either way; only the phone doesn't hear it from here
                json_state.write(_path(), {**kept, "state": IN})
        log("[phone] a phone was added at the Mac")
        after = ("If that wasn't you, take it off: in setup's window, or by typing .venv/bin/python -m assistant.phone_pair list at the Mac.")
        _tell("A phone was added", f"A phone was paired with the assistant{self._for()}, at the Mac. {after}", "phone-added",
              f"A phone was paired with the assistant, at the Mac. {after}")
        _tell_them(added)
        return "Added. The phone says so too in a moment."


def _tell(title: str, text: str, tag: str, on_screen: str | None = None) -> None:
    """`on_screen`: what anybody at the Mac may read, when the rest says whose phone it is."""
    alerts.owner(title, text, security=True, tag=tag, only_at_the_mac=True, on_screen=None if on_screen == text else on_screen,
                 packet=packets.make(text, origin="code", sender="phone pairing", source="pairing a phone"))


def _tell_them(added: devices.Phone) -> None:
    """Somebody else who had a phone here already is told there's another: one
    paired in their name would see what theirs does. The owner has just been told."""
    if added.tier == household.OWNER or not any(p.id != added.id for p in devices.of(added.person)):
        return
    boss = household.owner()
    ask = boss.name.split()[0] if boss and added.tier != household.KID else "a grown-up"
    title, text = "Another phone was added for you", (
        "Another phone was added to your line, at the Mac. It can see your conversation here. If it isn't yours, ask " + ask + ".")
    how = {"tag": "phone-added", "packet": packets.make(text, origin="code", sender="phone pairing", source="pairing a phone")}
    if added.tier == household.ADULT:
        alerts.adult(added.person, title, text, every_way=True, **how)
    else:
        mid = messages.record(added.line, title, text, bound=household.binding(added.line), **how)
        apns.message(added.line, mid, title, "Open the app to read it.")


def start_over() -> None:
    """An empty list, for one that's damaged. Every phone has to be added again."""
    from assistant import phone_door
    devices.start_over()
    phone_door.nobody_left()
    log("[phone] the list of phones was started over at the Mac")
    _tell("Every phone was taken off", f"The list of phones was started over, at the Mac. {THEN}", "phone-removed")


THEN = ("If it's lost or going to somebody else, there's a second step: remove it on Tailscale's admin page too, under "
        "Machines.")
THEN_THEIRS = ("If none of their phones should reach this Mac any more, there's a second step: on Tailscale's admin page, under "
               "Machines, stop sharing this Mac with them.")


def then(phone: devices.Phone | None) -> str:
    """The second step, once this phone is off here."""
    return THEN if phone is None or phone.tier == household.OWNER else THEN_THEIRS


def _whose(phone: devices.Phone) -> str:
    """Whose it is, or "" for the owner's own."""
    if phone.tier == household.OWNER:
        return ""
    person = household.load().people.get(phone.person)
    return f"{person.name}'s" if person else "somebody's who isn't here any more"


def take_off(device: str, wait: bool = True) -> bool:
    """Off from its next request on, and out of whatever it was in the middle
    of. The owner is told, which can take a while (an email): without `wait`,
    that goes on by itself. After the last one the door is switched off too."""
    from assistant import phone_door
    phone, _ = devices.standing(device)
    gone = devices.remove(device)
    if gone:
        phone_door.nobody_left()
        log("[phone] a phone was taken off")
        whose, start = _whose(phone) if phone else "", "A phone can't reach the assistant any more"
        telling = threading.Thread(target=_tell, daemon=not wait, args=(
            "A phone was taken off", f"{start}{f'. It was {whose}' if whose else ''}. {then(phone)}", "phone-removed",
            f"{start}. {THEN}"))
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


def _others() -> list[household.Person]:
    return [p for p in household.load().people.values() if p.tier != household.OWNER]


def _who(ask, which: str = "Whose phone is it?", yours: bool = True) -> str | None:
    """Which person, by a number: their id, "" for the owner, None for nobody. The owner alone here isn't asked."""
    can = [("", "yours")] * yours + [(p.id, f"{p.name}'s, {KINDS[p.tier]}") for p in _others()]
    if yours and len(can) == 1:
        return ""
    if not can:
        print("There's nobody else in the household, so there's nobody to answer for.")
        return None
    print(which)
    for n, (_, name) in enumerate(can, 1):
        print(f"  {n}. {name}")
    while True:
        said = ask("Its number: ").strip().rstrip(".")
        if said.isdecimal() and 0 < int(said) <= len(can):
            return can[int(said) - 1][0]
        print(f"Type a number from 1 to {len(can)}, or stop with Control and C.")


def _add(ask=input, sleep=time.sleep) -> int:
    who = _who(ask)
    if who:
        from assistant import setup_people    # it asks with setup's own machinery, which draws the code with this
        why = why_not()                       # what would stop any phone, before a page of questions for one that can't be added
        if why:
            raise CantPair(why)
        if not setup_people.at_the_keyboard(who, for_a_phone=True):
            print("No phone was added. What you answered is kept, and this picks up from there next time.")
            return 1
    with Window(who or "") as window:
        print(drawn(window.picture()))
        print("\nOn the phone: open the assistant's app and scan this. It's good for ten minutes and one phone.\n"
              "Control and C stops it.\n")
        while (got := window.phone()) is None:
            sleep(1)
        name, four = got
        print(f"{name} is asking. Its screen should say {four}.")
        if not window.owners:
            print(f"It would be {window.whose()}. It's signed in to Tailscale as {window.login()}: that has to be them.")
        said = " ".join(ask("Does it say the same four digits? Type yes to add it: " if window.owners else
                            "Is all of that right, and does it say the same four digits? Type yes to add it: ").lower().split())
        print(window.answer(said in ("yes", "y"), four))
        if said in ("yes", "y"):
            with contextlib.suppress(KeyboardInterrupt):      # it's in already
                sleep(5)                      # for the phone to hear so
    return 0


def _answers(ask=input) -> int:
    from assistant import setup_people
    who = _who(ask, "Whose answers?", yours=False)
    return 0 if who and setup_people.at_the_keyboard(who) else 1


def about(p: devices.Phone) -> str:
    """When it was added and last here, for the owner."""
    from assistant import app_versions        # here: it needs the lines, and they need this
    got = app_versions.words(p.id)
    whose = _whose(p)
    return (f"{whose}, " if whose else "") + (f"added {time.strftime('%B %-d, %Y', time.localtime(p.paired))}, last here "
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
        return "Type .venv/bin/python -m assistant.phone_pair list to see which phones are in."
    return ("The phone was added." if now - before else "The phone was taken off." if before - now else
            "Nothing was added or taken off.")


def main(argv: list[str]) -> int:
    cmd, *rest = argv or ["add"]
    if (cmd, len(rest)) not in (("add", 0), ("answers", 0), ("list", 0), ("off", 1), ("start-over", 0)):
        print("usage: .venv/bin/python -m assistant.phone_pair [answers | list | off NUMBER | start-over]")
        return 2
    if not (sys.stdin.isatty() and sys.stdout.isatty()) or any(
            os.environ.get(k) for k in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")):
        print("Phones are the owner's to add and take off, and what each person may have is the owner's to say, so this only runs "
              "in a Terminal window at the Mac, typed by them, never from Claude Code.")
        return 1
    before = _ids()
    try:
        if cmd == "add":
            return _add()
        if cmd == "answers":
            return _answers()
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
            print("There's no phone with that number. .venv/bin/python -m assistant.phone_pair list shows them.")
            return 1
        phone = phones[int(rest[0]) - 1]
        if input(f"Take {phone.name} off? Type yes: ").strip().lower() not in ("yes", "y"):
            print("Nothing changed.")
            return 1
        take_off(phone.id)
        print(f"Off. {then(phone)}")
        return 0
    except (CantPair, devices.Damaged, household.Problem) as e:
        said = str(e)
        print(f"{said[:1].upper()}{said[1:]}.")
    except (EOFError, KeyboardInterrupt):
        print("\nStopped. " + _what_changed(before))
    except (OSError, ValueError) as e:
        print(f"Something went wrong ({type(e).__name__}). {_what_changed(before)}")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
