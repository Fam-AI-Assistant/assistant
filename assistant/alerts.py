# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Getting something to the owner, phone or no phone.

No phone is a normal way to run this, so nothing about reaching the owner may
depend on one. Three ways, and an alert takes every one that's working:

  the Mac      Always there. The orb shows it, until somebody closes it
               (orb_controls.py). When the orb isn't up, or doesn't say it's
               on the screen, macOS's own notification does. It's also an
               entry in the Mac's Messages, and the assistant
               says it at the next conversation at the Mac. Anybody in the room
               can close an entry; a security alert stays on a list of ones
               the owner hasn't seen, which closing it doesn't clear, so
               it's always there for the owner to find.
  their phone  The owner's own phone line: saved in its Messages, and pushed
               once the phone connection is built. Not yet.
  email        From the owner's own mail account to itself, through a sign-in
               setup makes (its password is the saved secret "alert-email",
               never in the settings). Needed whenever the phone can't be
               pushed to, which today is always. It counts only once a test
               email has been sent and the owner has said it arrived, and only
               for the address and server that test went to.

What goes through here: a reminder that didn't go out, a line or the assistant
in trouble, the Claude sign-in about to end, a backup that failed, a refused
try at something only the owner may do. Each is short and plain, and none
carries a password, a link or anything private to someone else.

Never raises: an alert that can't go one way still goes the others, and one
that can't go any way is logged as not delivered.
"""
from __future__ import annotations

import hashlib
import re
import smtplib
import ssl
import subprocess
import sys
import time
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from assistant import config, credentials, flight_recorder, household, json_state, messages, orb_controls, private_logs
from assistant.vlog import log

OSASCRIPT = "/usr/bin/osascript"              # by full path: nothing earlier on the PATH stands in for it
NOTIFY_WAIT_S = 10
EMAIL_WAIT_S = 20
SECRET = "alert-email"
TITLE_MAX, TEXT_MAX = 80, 1500
_ADDRESS = re.compile(r"[A-Za-z0-9._%+-]{1,64}@(?:[A-Za-z0-9-]{1,63}\.){1,8}[A-Za-z]{2,24}")
_SERVER = re.compile(r"(?:[A-Za-z0-9-]{1,63}\.){1,8}[A-Za-z]{2,24}")
_NOTIFY = ('on run argv\n'
           'display notification (item 2 of argv) with title (item 1 of argv)\n'
           'end run')


def _one_line(text, most: int) -> str:
    s = " ".join(str(text or "").split())
    return s if len(s) <= most else s[:most - 3].rstrip() + "..."


# ---- the Mac --------------------------------------------------------------------------------------

def notify(title: str, text: str, **how) -> bool:
    """On the Mac's screen: at the orb, or when the orb doesn't say it's
    showing it, as one of macOS's own notifications. False if neither did.
    `how` is orb_controls.leave_alert's: the entry in the Mac's Messages it
    goes with, its tag, and whether it's a security alert or a gentle one."""
    try:
        if orb_controls.show_alert(title, text, **how):
            return True
    except Exception as e:                    # the orb is never why an alert isn't shown
        log(f"[alerts] the orb couldn't be asked to show an alert ({type(e).__name__})")
    return macos_notification(title, text)


def macos_notification(title: str, text: str) -> bool:
    """The words go in as the script's own arguments, so nothing in them can
    become part of the script. False if macOS didn't show it (nobody logged in
    at the screen, say)."""
    try:
        r = subprocess.run([OSASCRIPT, "-e", _NOTIFY, _one_line(title, TITLE_MAX) or "Notice",
                            _one_line(text, 240)], capture_output=True, timeout=NOTIFY_WAIT_S)
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def on_the_mac(title: str, text: str, *, security: bool = False, tag: str = "", packet: dict | None = None) -> dict:
    """The Mac's own channel: the entry in its Messages, and showing it.
    {"saved": the entry's id or None, "shown": whether it was on the screen}."""
    saved = messages.record(household.MAC, title, text, packet=packet, tag=tag, security=security)
    shown = notify(f"{household.assistant_name()}: {title}", text, entry=saved, tag=tag, security=security)
    if not shown:
        log("[alerts] an alert didn't show on the Mac's screen")
    return {"saved": saved, "shown": shown}


# ---- the owner's phone ----------------------------------------------------------------------------

def owners_phone_lines() -> list[str]:
    """The owner's own lines other than the Mac."""
    house = household.load()
    return sorted(lid for lid, ln in house.lines.items()
                  if ln.person is not None and ln.person.tier == household.OWNER)


def can_push(line: str | None) -> bool:
    """Whether this line's phone can be pushed to. The phone connection isn't
    built yet, so no line can; until then everything that would push says so."""
    return False


# ---- email ------------------------------------------------------------------------------------------

def _email_settings() -> dict:
    got = config.load().get("alert_email") or {}
    return {"address": str(got.get("address") or "").strip(), "server": str(got.get("server") or "").strip(),
            "port": int(got.get("port") or 587), "user": str(got.get("user") or "").strip()}


def _fingerprint(s: dict) -> str:
    return hashlib.sha256(f"{s['address'].lower()}|{s['server'].lower()}|{s['port']}|{s['user']}".encode()).hexdigest()[:16]


def _state_file():
    return private_logs.HOME / "alerts" / "email.json"


def email_problem() -> str:
    """Why email alerts can't go right now, in words for the owner, or ""."""
    s = _email_settings()
    if not s["address"] or not s["server"]:
        return "email alerts aren't set up yet"
    if not _ADDRESS.fullmatch(s["address"]) or not _SERVER.fullmatch(s["server"]):
        return "the email alert settings have an address or mail server that doesn't look right"
    try:
        if not credentials.get(SECRET):
            return "the email alert sign-in hasn't been saved"
    except (OSError, PermissionError) as e:
        return f"the email alert sign-in can't be used ({type(e).__name__})"
    got = json_state.read(_state_file(), {})
    if not isinstance(got, dict) or got.get("confirmed_for") != _fingerprint(s):
        return "nobody has said the test email arrived yet"
    return ""


def email_ready() -> bool:
    return not email_problem()


def _send_email(subject: str, body: str) -> bool:
    """Sends from the owner's own account to itself. Encrypted from the start
    on port 465, or switched to it before signing in on any other port; a
    server whose certificate doesn't check out is never signed in to."""
    s = _email_settings()
    try:
        password = credentials.get(SECRET)
        if not password or not _ADDRESS.fullmatch(s["address"]) or not _SERVER.fullmatch(s["server"]):
            return False
        msg = EmailMessage()
        msg["From"] = msg["To"] = s["address"]
        msg["Subject"] = _one_line(subject, 120)
        msg["Date"] = formatdate(localtime=True)
        msg["Message-ID"] = make_msgid(domain=s["address"].rsplit("@", 1)[1])
        msg.set_content(str(body or "").strip()[:TEXT_MAX] + "\n")
        tls = ssl.create_default_context()
        if s["port"] == 465:
            box = smtplib.SMTP_SSL(s["server"], s["port"], timeout=EMAIL_WAIT_S, context=tls)
        else:
            box = smtplib.SMTP(s["server"], s["port"], timeout=EMAIL_WAIT_S)
        with box:
            if s["port"] != 465:
                box.starttls(context=tls)
            box.login(s["user"] or s["address"], password)
            box.send_message(msg)
        return True
    except (OSError, smtplib.SMTPException, ssl.SSLError, ValueError, PermissionError) as e:
        log(f"[alerts] an email alert didn't go ({type(e).__name__})")
        return False


def email_owner(subject: str, body: str) -> bool:
    """An email to the owner, only once email alerts are confirmed working."""
    return email_ready() and _send_email(subject, body)


def send_test_email() -> str:
    """Setup's test, and the owner's own: sends one and says what to do next."""
    s = _email_settings()
    why = email_problem()
    if why and why != "nobody has said the test email arrived yet":
        return f"Not sent: {why}."
    name = household.assistant_name()
    if not _send_email(f"{name}: a test email",
                       f"This is a test from {name}, your assistant. If you're reading it, email alerts reach you. "
                       "Tell it the test email arrived."):
        return "The test email didn't go. Check the address, the mail server and the sign-in, then try again."
    json_state.write(_state_file(), {**_state(), "tested_for": _fingerprint(s), "tested_at": round(time.time())})
    return "Sent. Once it's arrived, say so, and email alerts are on."


def _state() -> dict:
    got = json_state.read(_state_file(), {})
    return got if isinstance(got, dict) else {}


def confirm_email() -> str:
    """The owner says the test email arrived. Only counts for the settings the
    test went to; setup and the owner's own command line call this, never a
    conversation."""
    s, got = _email_settings(), _state()
    if got.get("tested_for") != _fingerprint(s):
        return "No test email has gone to these settings yet. Send one first."
    json_state.write(_state_file(), {**got, "confirmed_for": _fingerprint(s), "confirmed_at": round(time.time())})
    return "Email alerts are on."


def email_needed() -> bool:
    """Email is required while the owner can't be pushed to on a phone."""
    return not any(can_push(line) for line in owners_phone_lines())


# ---- one alert, every way -----------------------------------------------------------------------

def owner(title: str, text: str, *, security: bool = False, tag: str = "", packet: dict | None = None,
          on_screen: str | None = None) -> dict:
    """Tells the owner, every way that works. {"mac": shown or saved, "phone":
    saved to the owner's phone lines, "email": sent, or None where it wasn't
    tried}. `on_screen`, when given, is what the Mac's shared screen and panel
    say instead of `text`, for an alert whose details are only the owner's.
    Never raises."""
    title, text = _one_line(title, TITLE_MAX) or "Notice", str(text or "").strip()[:TEXT_MAX]
    went = {"mac": False, "phone": None, "email": None}
    try:
        shared = text if on_screen is None else str(on_screen).strip()[:TEXT_MAX]
        mac = on_the_mac(title, shared, security=security, tag=tag, packet=packet if on_screen is None else None)
        went["mac"] = bool(mac["shown"] or mac["saved"])
        phones = owners_phone_lines()
        if phones:
            went["phone"] = all(messages.record(line, title, text, packet=packet, tag=tag, security=security)
                                for line in phones)
        if not any(can_push(line) for line in phones) or not mac["shown"]:
            went["email"] = email_owner(f"{household.assistant_name()}: {title}", text) if email_ready() else None
        flight_recorder.record(None, "alert", title, alert=True)
        if not (mac["shown"] or went["email"]):
            log(f"[alerts] NOT SEEN ANYWHERE YET: {title} (kept in the Mac's alert panel"
                + (")" if mac["saved"] else ", and even that failed)"))
    except Exception as e:                    # an alert is never the thing that breaks
        log(f"[alerts] an alert went wrong partway ({type(e).__name__})")
    return went


def problems() -> list[str]:
    """For the self-check: what's missing for the owner to be reached."""
    out = []
    if email_needed():
        why = email_problem()
        if why:
            out.append(f"{why}, and with no phone to push to they're how the owner hears about trouble")
    return out


def main(argv: list[str]) -> int:
    """At the Mac, by the owner: status | test-email | email-arrived."""
    cmd = argv[0] if argv else "status"
    if cmd == "test-email":
        print(send_test_email())
    elif cmd == "email-arrived":
        print(confirm_email())
    elif cmd == "status":
        print("Email alerts: " + (email_problem() or "on") + ".")
        for why in problems():
            print("Needs doing: " + why + ".")
    else:
        print("usage: python -m assistant.alerts status | test-email | email-arrived")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
