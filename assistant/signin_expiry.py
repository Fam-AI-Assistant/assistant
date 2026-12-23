# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""A warning before the Claude sign-in on this Mac runs out.

The sign-in the owner made in Claude Code carries its own end date, about
four weeks after they signed in, and using it doesn't move that date: only
signing in again does. When it runs out, every conversation and every
background job stops at once, and so do the mail and calendar connectors.
The date shows nowhere anyone looks, so this reads it and says so ahead.

What it reads: Claude Code's own status (`claude auth status --json`), run
with the same surroundings every conversation gets (brain.py leaves out
anything that would move it onto a bill), and only two things from the
answer: whether it's signed in, and when
that ends. Nothing else from it is looked at, printed or kept, and no
password or token is ever in it.

When it speaks (alerts.py, to the owner, every way that works):
  * three days before the end, and once more the day before, each from
    9 AM and never in the night's quiet hours;
  * at once if Claude Code says it isn't signed in, or the end has passed:
    once each time, until it's signed in again;
  * if the date can't be read three checks running, once, and again every
    three days while it lasts.
Signing in again moves the date, and everything starts over for the new one.

The upkeep checks (upkeep.py) run it every hour; it's quick.

    python -m assistant.signin_expiry            what it last saw
    python -m assistant.signin_expiry check      read the date now and say what it would do, telling nobody
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import date, datetime, timedelta

from assistant import (
    alert_outbox, alerts, brain, config, flight_recorder, household, json_state, packets, private_logs)
from assistant.vlog import log

FIRST_DAYS, LAST_DAYS = 3, 1
FROM_HOUR = 9
UNREADABLE_RUNS = 3
UNREADABLE_AGAIN_S = 3 * 86400
WAIT_S = 60
TAG = "signin"
FIX = "The fix takes two minutes at the Mac: open Terminal, type claude, then /login."
# Left out exactly as every conversation leaves them out (brain.py), so the answer is about the sign-in they use.
NOT_THE_SIGN_IN = brain.NOT_THE_PLAN


def _state_path():
    return private_logs.HOME / "upkeep" / "signin.json"


def load_state() -> dict:
    got = json_state.read(_state_path(), {})
    return got if isinstance(got, dict) else {}


# ---- the end date -------------------------------------------------------------------------------------

def parse_status(out: str) -> tuple[str, datetime | None, str]:
    """("in", end, "") when signed in with an end date; ("out", None, why)
    when Claude Code says it isn't signed in; ("unknown", None, why) when the
    answer can't be used. Only the two fields are looked at."""
    try:
        got = json.loads(out or "")
    except (ValueError, RecursionError):
        return "unknown", None, "Claude Code's answer couldn't be read"
    if not isinstance(got, dict):
        return "unknown", None, "Claude Code's answer couldn't be read"
    signed_in, raw = got.get("loggedIn"), got.get("loginExpiresAt")
    got = None
    if signed_in is False:
        return "out", None, "Claude Code says it isn't signed in"
    if signed_in is not True:
        return "unknown", None, "Claude Code didn't say whether it's signed in"
    if not isinstance(raw, str):
        return "unknown", None, "Claude Code didn't give the sign-in's end date"
    try:
        end = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return "unknown", None, "the sign-in's end date isn't a date"
    if end.tzinfo is None:
        return "unknown", None, "the sign-in's end date has no time zone"
    return "in", end.astimezone(), ""


def read() -> tuple[str, datetime | None, str]:
    """Asks Claude Code. The same three kinds of answer as parse_status."""
    cli = config.load()["cli_path"]
    if not cli or not os.path.exists(cli):
        return "unknown", None, "Claude Code isn't installed where the settings say"
    env = {k: v for k, v in os.environ.items() if k not in NOT_THE_SIGN_IN}
    try:
        where = private_logs.owner_only(private_logs.HOME / "upkeep" / "signin-check")
        got = subprocess.run([cli, "auth", "status", "--json"], cwd=where, env=env, capture_output=True, text=True,
                             timeout=WAIT_S, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return "unknown", None, "Claude Code took too long to answer"
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        return "unknown", None, f"Claude Code couldn't be asked ({type(e).__name__})"
    return parse_status(got.stdout)


# ---- what's due -------------------------------------------------------------------------------------

def when_words(end: datetime) -> str:
    return f"{end:%A}, {end:%B} {end.day} at {end:%-I:%M %p}"


def due(end: datetime, sent: list[str], now: datetime, first: int = FIRST_DAYS, last: int = LAST_DAYS) -> str | None:
    """"first", "last" or None: the warning due now, if any, that many days
    ahead. tailscale_watch.py's dates go by it too."""
    if now.hour < FROM_HOUR or household.is_quiet(now.replace(tzinfo=None)):
        return None
    days = (end.date() - now.date()).days
    if days <= last and "last" not in sent:
        return "last"
    if days <= first and not sent:
        return "first"
    return None


def words(kind: str, end: datetime | None, why: str = "") -> tuple[str, str]:
    """(title, text) for the owner, all of it the program's own."""
    if kind in ("first", "last"):
        lead = "Tomorrow" if kind == "last" else "In a few days"
        return ("Claude sign-in ends soon",
                f"{lead}, {when_words(end)}, the Claude sign-in on this Mac runs out. When it does, the assistant stops "
                f"answering until someone signs in again. {FIX}")
    if kind == "out":
        return ("Claude isn't signed in",
                f"The Claude sign-in on this Mac has run out or been signed out, so the assistant can't answer or "
                f"run anything. {FIX}")
    return ("Can't read the Claude sign-in",
            f"The daily look at when the Claude sign-in on this Mac runs out hasn't worked for a while ({why}), so "
            "there may be no warning before it does. Running the self-check at the Mac shows more.")


def _tell(kind: str, end: datetime | None, why: str = "") -> bool:
    title, text = words(kind, end, why)
    went = alerts.owner(title, text, tag=TAG, kind=household.TROUBLE, packet=packets.make(
        text, origin="code", sender="sign-in check", source="Claude Code's own status"))
    return alerts.in_hand(went)


def run(now: float | None = None, *, dry: bool = False, reader=read) -> str:
    """One look. What it found and did, in a few words."""
    at = datetime.fromtimestamp(time.time() if now is None else now).astimezone()
    st = load_state()
    kind, end, why = reader()
    if kind == "in" and end <= at:
        kind, why = "out", "its end date has passed"
    st["checked"] = round(at.timestamp())
    if kind == "unknown":
        st["unreadable"] = int(st.get("unreadable") or 0) + 1
        said = f"the sign-in's end date couldn't be read: {why}"
        if not dry:
            flight_recorder.record(None, "sign-in check failed", why, alert=True)
            if st["unreadable"] >= UNREADABLE_RUNS and at.timestamp() - float(st.get("unreadable_told") or 0) \
                    >= UNREADABLE_AGAIN_S and _tell("unknown", None, why):
                st["unreadable_told"] = at.timestamp()
            json_state.write(_state_path(), st)
        return said
    st["unreadable"] = 0
    if kind == "out":
        said = f"not signed in ({why})"
        if dry:
            return said
        if not st.get("out_since"):
            st["out_since"] = at.timestamp()
            flight_recorder.record(None, "not signed in", why, alert=True)
        if not st.get("out_told") and at.timestamp() - float(st.get("out_tried") or 0) >= 3600 - 60:
            if _tell("out", None, why):
                st["out_told"] = at.timestamp()
            else:
                st["out_tried"] = at.timestamp()
        json_state.write(_state_path(), {**st, "end": None, "sent": []})
        return said
    iso = end.isoformat()
    if st.get("end") != iso:
        if (st.get("end") or st.get("out_since")) and not dry:
            alert_outbox.withdraw(TAG)        # a warning still on its way is about the old one
            flight_recorder.record(None, "signed in again", f"it now runs out {when_words(end)}")
        st = {**st, "end": iso, "sent": [], "out_told": None, "out_since": None, "out_tried": None}
    sent = [s for s in st.get("sent") or [] if s in ("first", "last")]
    kind_due = due(end, sent, at)
    said = f"signed in until {when_words(end)}" + (f"; the {kind_due} warning is due" if kind_due else "")
    if dry:
        return said
    if kind_due and _tell(kind_due, end):
        st["sent"] = sent + [kind_due]
        flight_recorder.record(None, "sign-in warning", f"it runs out {when_words(end)}")
    json_state.write(_state_path(), st)
    return said


def days_left(now: float | None = None) -> int | None:
    """Whole days until the sign-in runs out, from the last look, or None."""
    st = load_state()
    try:
        end = datetime.fromisoformat(st["end"])
    except (KeyError, TypeError, ValueError):
        return None
    at = datetime.fromtimestamp(time.time() if now is None else now).astimezone()
    return (end.date() - at.date()).days


def problem(now: float | None = None) -> str:
    """For the self-check and the recap: what's wrong or coming soon, or ""."""
    st = load_state()
    if not st.get("checked"):
        return ""
    if st.get("out_since") or (st.get("end") is None and "end" in st):
        return "Claude isn't signed in on this Mac"
    if int(st.get("unreadable") or 0) >= UNREADABLE_RUNS:
        return "the Claude sign-in's end date can't be read"
    left = days_left(now)
    if left is not None and left <= 7:
        return ("the Claude sign-in runs out " + ("today" if left <= 0 else "tomorrow" if left == 1
                                                   else f"in {left} days"))
    return ""


def status_lines(now: float | None = None) -> list[str]:
    st = load_state()
    if not st.get("checked"):
        return ["The Claude sign-in hasn't been looked at yet."]
    checked = datetime.fromtimestamp(float(st["checked"])).strftime("%-I:%M %p %b %-d")
    if st.get("end"):
        out = [f"The Claude sign-in runs out {when_words(datetime.fromisoformat(st['end']))} (looked at {checked})."]
        if st.get("sent"):
            out.append("The owner has been warned.")
    elif "end" in st:
        out = [f"Claude isn't signed in on this Mac (looked at {checked})."]
    else:
        out = [f"The sign-in's end date couldn't be read (looked at {checked})."]
    if int(st.get("unreadable") or 0):
        out.append(f"The last {st['unreadable']} looks couldn't read it.")
    return out


def main(argv: list[str]) -> int:
    if argv == ["check"]:
        print(run(dry=True))
        return 0
    if argv in ([], ["status"]):
        print("\n".join(status_lines()))
        return 0
    print("usage: .venv/bin/python -m assistant.signin_expiry [status | check]")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
