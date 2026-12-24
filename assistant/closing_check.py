# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The closing check: what has been seen to work here, what hasn't been tried,
and whether all of it comes back by itself after a restart.

"Tested" is only said of something that has left a trace of working: a sign-in
that answered, the talk key heard, a test email that arrived, a backup that
was opened again. What's only been switched on is never called tested.

The restart is the owner's to make, from the Apple menu: nothing here restarts
a Mac. They say in setup that they're about to (arm), and which start of the
Mac this is gets written down. After the next one, the upkeep check (upkeep.py)
looks once a minute (look). As soon as every part is running again it says so
on a card beside the orb; if something is still missing after a few minutes,
the card says what. That's the proof, and only a real restart gives it.

Both files here are about this Mac only, so no backup has them: on a new Mac
nothing has been heard or restarted yet.

  upkeep/restart.json   {"asked", "boot", "start", "seen", "up", "over", "missing"}, no more
  upkeep/heard.json     {"key", "when"}: the talk key, once it was heard in setup
"""
from __future__ import annotations

import subprocess
import time
from datetime import datetime

from assistant import (
    alerts, backups, config, credentials, devices, ha_events, heartbeat, home_assistant, home_basics, house_rules, household, install_steps, json_state, location_sharing, orb_controls, private_logs,
    signin_expiry, system_check)
from assistant.vlog import log

SYSCTL = "/usr/sbin/sysctl"
GIVE_S = 300                                  # how long everything has to come back, from when this program is up
START_S = 90                                  # and how long it's watched starting, in setup
TITLE_BACK, TITLE_NOT = "It all came back by itself", "Not everything came back"


def _path():
    return private_logs.HOME / "upkeep" / "restart.json"


def _record() -> dict:
    got = json_state.read(_path(), {})
    return got if isinstance(got, dict) else {}


def boot() -> str:
    """Which start of this Mac it is: macOS makes a new one each time. "" if it can't be told."""
    try:
        got = subprocess.run([SYSCTL, "-n", "kern.bootsessionuuid"], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                             timeout=10)
        return got.stdout.strip() if got.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _set() -> list[str]:
    from assistant import main                # it brings in upkeep, which brings in this
    return main.agents_set()


def _by_macos() -> bool:
    from assistant import main
    return main.running_with_the_mac()


def missing(since: float = 0.0, now: float | None = None) -> list[str]:
    """What isn't running, in words, of all that should be once the Mac has started. `since`: a beat from before then doesn't count."""
    now, kinds = time.time() if now is None else now, _set()

    def up(name: str) -> bool:
        return heartbeat.state(name, now) == heartbeat.OK and (heartbeat.last(name) or 0) >= since
    if "main" not in kinds or not _by_macos() or not up(heartbeat.PROGRAM):
        return [heartbeat.RUNNERS[heartbeat.PROGRAM][0]]
    names = [n for n in heartbeat.expected() if n != heartbeat.WATCHDOG or "watchdog" in kinds]
    gone = [heartbeat.RUNNERS[n][0] for n in names if not up(n)]
    return gone + (["the orb"] if "orb" in kinds and not orb_controls.up(now) else [])


# ---- the restart -----------------------------------------------------------------------------------------

def arm(now: float | None = None) -> bool:
    """They're about to restart the Mac. False if one start couldn't be told from the next."""
    which = boot()
    if which:
        json_state.write(_path(), {"asked": time.time() if now is None else now, "boot": which})
    return bool(which)


def armed() -> bool:
    got = _record()
    return bool(got.get("boot")) and not got.get("over")


def came_back() -> float:
    """When it was seen to come back by itself after a restart, or 0."""
    got = _record()
    over = got.get("over")
    return float(over) if isinstance(over, (int, float)) and not got.get("missing") else 0.0


def not_back() -> list[str]:
    """What didn't come back after the last restart that was watched."""
    got = _record().get("missing")
    return [str(x) for x in got] if isinstance(got, list) else []


def look(now: float | None = None, up: float | None = None) -> str | None:
    """From the upkeep check, once a minute: "waiting", "back" or "missing", or
    None when there's nothing to watch for. `up`: how long the Mac has been
    awake since it was started, so time asleep isn't time they had to come back."""
    if not armed():
        return None
    now, up, got, which = time.time() if now is None else now, time.monotonic() if up is None else up, _record(), boot()
    if not which or which == got["boot"]:
        return None                           # they haven't restarted it yet
    if got.get("start") != which or not all(isinstance(got.get(k), (int, float)) for k in ("seen", "up")):
        got = {**got, "start": which, "seen": now, "up": up}      # and from the beginning, if it was restarted once more
        json_state.write(_path(), got)
    gone = missing(min(got["seen"], now) - 60, now)      # what was running before the restart has old beats
    if gone and up - got["up"] < GIVE_S:
        return "waiting"
    json_state.write(_path(), {**got, "over": now, **({"missing": gone} if gone else {})})
    log("[closing check] " + (f"{len(gone)} didn't come back after the restart" if gone else "everything came back after the restart"))
    _tell(gone)
    return "missing" if gone else "back"


def _tell(gone: list[str]) -> None:
    title = TITLE_NOT if gone else TITLE_BACK
    text = (f"The Mac restarted, and this isn't running: {', '.join(gone)}. To look further, in Terminal, in the assistant's "
            "folder: ./setup.sh open last check" if gone else
            "The Mac restarted, and everything that should be running started without you. That was the last check.")
    if "orb" in _set() and config.ORB_APP.exists() and not install_steps.installing():
        shown = install_steps.Shown("setup", title, ())
        shown.done(text, next="read")         # it stays a day, for whenever they're back
        if orb_controls.up():
            return
    alerts.notify(title, text)


# ---- what's been tested -------------------------------------------------------------------------------------

def _heard():
    return private_logs.HOME / "upkeep" / "heard.json"


def heard_now(key: str) -> None:
    """Setup just heard them, with that key."""
    json_state.write(_heard(), {"key": key, "when": f"{datetime.now():%B %-d}"})


def heard() -> str:
    """The day their talk key was heard in setup on this Mac, or "" (another key since then hasn't been)."""
    got = json_state.read(_heard(), {})
    return str(got.get("when") or "") if isinstance(got, dict) and got.get("key") == config.load()["ptt_key"] else ""


def _saved(name: str) -> bool:
    try:
        return bool(credentials.get(name))
    except (OSError, ValueError):
        return False


def _backups(now: float) -> tuple[list[str], list[str]]:
    tested, not_yet = [], []
    for kind in (backups.DRIVE, backups.GITHUB):
        name = backups.called(kind)
        got = backups.known(kind) if kind in backups.on() else {}
        compared = got.get("compared_at")
        if kind not in backups.on():
            not_yet.append(f"the {name}: it's off")
        elif not compared:
            not_yet.append(f"the {name}: none has been made and compared yet")
        else:
            tested.append(f"The {name}: made, then " + ("opened again" if kind == backups.DRIVE else "downloaded again") +
                          f" and compared with what went in, on {backups.day(compared)}.")
    return tested, not_yet


def _phone() -> tuple[list[str], list[str]]:
    """A phone has worked once it has come back after being added: its first signed request moves `seen` (devices.saw)."""
    if not config.load()["phone"]["on"]:
        return [], []
    try:
        phones = devices.every()
    except devices.Damaged:
        return [], []                         # the self-check says so
    owner = household.owner()
    theirs = [p for p in phones if owner is None or p.person != owner.id]
    yours = [p for p in phones if p not in theirs]
    back = max((p.seen for p in yours if p.seen > p.paired), default=0)
    did = [f"Your phone: it reached the assistant on {backups.day(back)}."] if back else []
    didnt = [] if back else ["your phone: " + ("open its app and ask it something" if yours else "none has been added yet")]
    waiting = sum(p.seen <= p.paired for p in theirs)
    if theirs and waiting < len(theirs):
        did.append(f"Other people's phones: {len(theirs) - waiting} of {len(theirs)} reached the assistant.")
    if waiting:
        didnt.append(f"other people's phones: {waiting} added, and not heard from yet. Have them open the app and ask it something")
    return did, didnt


def _others() -> tuple[list[str], list[str]]:
    """Whether the owner has said what each other person may have. How many, never who: setup's words can be read by the assistant."""
    people = [p for p in household.load().people.values() if p.tier != household.OWNER]
    left = sum(not p.answers.given_as for p in people)
    return [], [f"what {left} of the {len(people)} others here may have: until you say, only the plain things, and no phone "
                "(setup, each person)"] if left else []


def _day_words(day: str | None) -> str:
    """"2026-01-05" as it's said beside the others: "January 5"."""
    try:
        return f"{datetime.strptime(day or '', '%Y-%m-%d'):%B %-d}"
    except ValueError:
        return day or ""


def _house() -> tuple[list[str], list[str]]:
    """The house counts once something in it was worked and read back. Nothing is asked of Home Assistant here."""
    if home_assistant.state() == home_assistant.OFF:
        return [], []
    if home_assistant.state() == home_assistant.NEEDS_SIGN_IN:
        return [], ["the house: Home Assistant needs signing in again (setup, Home Assistant)"]
    if home_basics.unanswered():
        return [], ["the house: who may do what there hasn't all been answered, so what's left is closed (setup, Home Assistant)"]
    what, when = home_assistant.worked()
    did, didnt = ([f"Home Assistant: {what} was worked and read back on {when}."], []) if when else (
        [], ["the house, through Home Assistant: ask it to turn a light on"])
    rules = house_rules.read()
    if rules.speaker:
        heard_on = _day_words(rules.speaker.get("heard"))
        (did if heard_on else didnt).append(f"The speaker in the house: heard on {heard_on}." if heard_on else
                                            "the speaker in the house (setup, a speaker in the house, tries it)")
    if rules.alarms and rules.alarms["on"] and ha_events.alarms_in(home_assistant.saved_lists()):
        didnt.append("being told of smoke, gas or water: a sensor's own test button shows it, if Home Assistant hears that one's test")
    return did, didnt


def summary(now: float | None = None) -> tuple[list[str], list[str], list[str]]:
    """(what's been seen to work, what hasn't been tried here, what needs doing), a line each."""
    now, cfg = time.time() if now is None else now, config.load()
    tested, not_yet = [], []
    if signin_expiry.read()[0] == "in":
        tested.append("Claude: signed in, on your own plan.")
    if _set() and not missing(now=now):
        tested.append("Every part of it is running, started by macOS.")
    when = heard()
    (tested if when else not_yet).append(f"Your talk key and the microphone: heard in setup on {when}." if when else
                                         "your talk key and the microphone (setup, talk key, tries them)")
    opened = [what for what in ("mail", "calendar") if household.mac_level(what) != household.OFF]
    if opened:
        not_yet.append(f"reading your {' and '.join(opened)}: ask it something about {'them' if opened[1:] else 'it'}")
    if alerts.email_ready():
        tested.append("Alerts by email: a test one arrived.")
    else:
        not_yet.append("alerts by email: they're off, so it can only reach you at this Mac")
    for did, didnt in (_others(), _phone(), _house(), _backups(now)):
        tested, not_yet = tested + did, not_yet + didnt
    if _saved("brave-search"):
        not_yet.append("the web search key: ask it to look something up")
    if _saved("brave-search") and _saved("safe-browsing") and (_saved("google-vision") or not cfg["picture_check"]):
        not_yet.append("pictures beside the orb: ask it to show you some of something")
    if cfg["elevenlabs"]["enabled"]:
        not_yet.append("the premium voice in a conversation: you'll hear it the next time it talks")
    if cfg["morning"]["on"]:
        not_yet.append("the morning recap: the first one comes in the morning")
    if cfg["traffic"]["on"]:
        not_yet.append("traffic: ask how long it takes to drive somewhere")
    if cfg["globe"]["on"]:
        not_yet.append("the globe, asked for out loud: \u201cshow me Paris on the globe\u201d")
    if location_sharing.house().on:
        seen = location_sharing.heard_from()
        (tested if seen else not_yet).append("The family map: a phone has said where it is." if seen else
                                             "the family map: say yes in the app on your own phone, then ask \u201cwhere am I?\u201d")
    back = came_back()
    if back:
        tested.append(f"A restart: on {backups.day(back)} everything came back by itself.")
    elif not not_back():
        not_yet.append("whether it all comes back by itself after a restart")
    probs = system_check.everything(now)[0]
    if not_back():
        probs = [f"after the last restart this didn't come back: {', '.join(not_back())}", *probs]
    return tested, not_yet, probs


def now_words() -> str:
    """How it stands, in a few words, for the list of what can be changed."""
    if armed():
        return "waiting for a restart"
    if not_back():
        return "not everything came back"
    back = came_back()
    return f"came back after a restart on {datetime.fromtimestamp(back):%B %-d}" if back else "no restart seen yet"
