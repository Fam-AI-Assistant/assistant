# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Getting something to the owner, phone or no phone, and to the other adults
who hear it too.

No phone is a normal way to run this, so nothing about reaching the owner may
depend on one. Three ways:

  the Mac      Always there. The orb shows it, until somebody closes it
               (orb_controls.py). When the orb isn't up, or doesn't say it's
               on the screen, macOS's own notification does. It's also an
               entry in the Mac's Messages, and the assistant
               says it at the next conversation at the Mac. Anybody in the room
               can close an entry; a security alert stays on a list of ones
               the owner hasn't seen, which closing it doesn't clear, so
               it's always there for the owner to find.
  their phone  The owner's own phone line: saved in its Messages, which the
               app shows at once while it's open (phone_feed.py). With a paid
               Apple account it's pushed there too, with the app closed
               (apns.py). A push says what the Mac's shared screen may say.
  email        From the owner's own mail account to itself, through a sign-in
               setup makes (its password is the saved secret "alert-email",
               never in the settings). Needed whenever the phone can't be
               pushed to, which with a free Apple account is always, and for
               every security alert, pushed or not: whoever has the phone may
               be what it's about. It counts only once a test
               email has been sent and the owner has said it arrived, and only
               for the address and server that test went to. Each one is written
               down before it's sent, and tried again until the mail server has
               taken it (alert_outbox.py).

The other adults in the house hear an alarm there (smoke, gas, water, the
alarm), every one of them, and of the rest what the owner picked for each
(household.hears). It comes to their own phone's Messages with a push, and to
their own email address, sent from the owner's account, for an alarm or a
security alert, or when a push of it wasn't taken. An address counts only once
a code sent there has been read back (send_code, code_read_back), so a slip of
a letter never tells a stranger about this house. They hear what the shared
screen may say, and all of it for the house being used. Closing theirs closes
only theirs: a security alert waits for the owner. Something private of an
adult's own is never in an email: that says to look in the app (look_in_the_app).

An alert counts as told once an email was taken, once Apple took a push of it
for every phone on the owner's line, or once somebody opened it on the Mac.
One that's only saved in a list doesn't. The email is written down before the
push is tried, and crossed off when Apple takes it, so one cut off in between
is emailed after all. Whoever raised it asks
in_hand(): whether it's told, or being kept at until it is.

What goes through here: a reminder that didn't go out, a line or the assistant
in trouble, the Claude sign-in about to end, a backup that failed, a refused
try at something only the owner may do, an alarm in the house (ha_events.py).
Each is short and plain, and none carries a password, a link or anything
private to someone else. "Told" is always the owner: what another adult got
never stands in for it. A push makes a sound unless it's quiet hours, or the
owner is known to be on a call or in a Focus. A security alert's does then
too, and an alarm in the house always does.

Never raises: an alert that can't go one way still goes the others, and one
that can't go any way is logged as not delivered.
"""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import hmac
import os
import re
import secrets
import smtplib
import ssl
import subprocess
import sys
import time
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from assistant import (
    alert_outbox, apns, config, credentials, devices, flight_recorder, household, json_state, messages, orb_controls, private_logs)
from assistant.vlog import log

OSASCRIPT = "/usr/bin/osascript"              # by full path: nothing earlier on the PATH stands in for it
NOTIFY_WAIT_S = 10
EMAIL_WAIT_S = 20
SECRET = "alert-email"
TITLE_MAX, TEXT_MAX = 80, 1500
_ADDRESS = re.compile(r"[A-Za-z0-9._%+-]{1,64}@(?:[A-Za-z0-9-]{1,63}\.){1,8}[A-Za-z]{2,24}")
_SERVER = re.compile(r"(?:[A-Za-z0-9-]{1,63}\.){1,8}[A-Za-z]{2,24}")
NOT_ARRIVED = "nobody has said the test email arrived yet"
CODE_GOOD_S, CODE_TRIES = 30 * 60, 5
IN_THE_APP = "There's something for you in the app."


@dataclass(frozen=True)
class Provider:
    """A mail service: its outgoing server, and how to get a password from it
    that's only for this."""
    name: str
    domains: tuple[str, ...]
    server: str
    port: int
    how: str


PROVIDERS = (
    Provider("Gmail", ("gmail.com", "googlemail.com"), "smtp.gmail.com", 587,
             "at myaccount.google.com/apppasswords (2-Step Verification has to be on for that account first)"),
    Provider("iCloud", ("icloud.com", "me.com", "mac.com"), "smtp.mail.me.com", 587,
             "at account.apple.com, under Sign-In and Security, App-Specific Passwords"),
    Provider("Yahoo", ("yahoo.com", "ymail.com", "rocketmail.com"), "smtp.mail.yahoo.com", 465,
             "in your Yahoo account's Security page, App passwords"),
    Provider("AOL", ("aol.com",), "smtp.aol.com", 465, "in your AOL account's Security page, App passwords"),
    Provider("Fastmail", ("fastmail.com", "fastmail.fm"), "smtp.fastmail.com", 465,
             "in Fastmail's settings, Privacy & Security, App passwords"))
# Microsoft's own addresses no longer let any program sign in with a password.
NO_PASSWORDS = ("outlook.com", "hotmail.com", "live.com", "msn.com")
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


def on_the_mac(title: str, text: str, *, security: bool = False, tag: str = "", packet: dict | None = None,
               **kept) -> dict:
    """The Mac's own channel: the entry in its Messages, and showing it.
    {"saved": the entry's id or None, "shown": whether it was on the screen}.
    `kept` is messages.record's: what ties it to its copies elsewhere."""
    saved = messages.record(household.MAC, title, text, packet=packet, tag=tag, security=security, **kept)
    shown = notify(f"{household.assistant_name()}: {title}", text, entry=saved, tag=tag, security=security)
    if not shown:
        log("[alerts] an alert didn't show on the Mac's screen")
    return {"saved": saved, "shown": shown}


# ---- the owner's phone ----------------------------------------------------------------------------

def owners_phone_lines() -> list[str]:
    """The owner's own lines other than the Mac that a phone is in on. Setup makes the line before there's a phone."""
    house = household.load()
    return sorted(lid for lid, ln in house.lines.items()
                  if ln.person is not None and ln.person.tier == household.OWNER and devices.on(lid))


def can_push(line: str | None) -> bool:
    """Whether this line's phones can be pushed to. An app made with a free
    Apple account never can, however often it asks (phone_feed.py), so nothing
    that matters is left to it."""
    return apns.can_push(line)


# ---- email ------------------------------------------------------------------------------------------

def _email_settings() -> dict:
    got = config.load().get("alert_email") or {}
    return {"address": str(got.get("address") or "").strip(), "server": str(got.get("server") or "").strip(),
            "port": int(got.get("port") or 587), "user": str(got.get("user") or "").strip()}


def _fingerprint(s: dict) -> str:
    return hashlib.sha256(f"{s['address'].lower()}|{s['server'].lower()}|{s['port']}|{s['user']}".encode()).hexdigest()[:16]


def domain(address: str) -> str:
    return address.rpartition("@")[2].lower()


def provider(address: str) -> Provider | None:
    return next((p for p in PROVIDERS if domain(address) in p.domains), None)


def is_address(typed: str) -> bool:
    return bool(_ADDRESS.fullmatch(typed))


def is_server(typed: str) -> bool:
    return bool(_SERVER.fullmatch(typed))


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
    return "" if _confirmed(s) else NOT_ARRIVED


def _confirmed(s: dict) -> bool:
    return _state().get("confirmed_for") == _fingerprint(s)


def email_ready() -> bool:
    return not email_problem()


def email_chosen() -> bool:
    """The owner set email alerts up and a test arrived. The sign-in may not
    work this minute; an alert is kept for it all the same."""
    s = _email_settings()
    return bool(_ADDRESS.fullmatch(s["address"]) and _SERVER.fullmatch(s["server"])) and _confirmed(s)


_WENT_WRONG = (OSError, smtplib.SMTPException, ssl.SSLError, ValueError, PermissionError)


@dataclass(frozen=True)
class NotSent:
    """Counts as no. `only_this`: the server is working, and it's this one it
    won't take. `just_now`: it said not now, which may be about this one or all."""
    why: str
    only_this: bool = False
    just_now: bool = False

    def __bool__(self) -> bool:
        return False


def _why(e: Exception) -> NotSent:
    if isinstance(e, smtplib.SMTPAuthenticationError):
        return NotSent("the mail service turned the sign-in down")
    if isinstance(e, (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused, smtplib.SMTPDataError, ValueError)) \
            and not isinstance(e, ssl.SSLError):
        codes = [c for c, _ in getattr(e, "recipients", {}).values()] or [getattr(e, "smtp_code", 550)]
        if min(codes) < 500:                  # over its limit for the day, say
            return NotSent("the mail service isn't taking any just now", just_now=True)
        return NotSent("the mail service wouldn't take it", only_this=True)
    if isinstance(e, ssl.SSLError):
        return NotSent("the mail server couldn't be reached safely")
    if isinstance(e, PermissionError):
        return NotSent("the saved sign-in can't be used")
    if isinstance(e, smtplib.SMTPException):
        return NotSent("the mail server hung up")
    return NotSent("the mail server couldn't be reached")


def stamp(now: float) -> dict:
    """An email's date and id, made once: one sent twice by mistake is then the same email to most mail apps."""
    return {"Date": formatdate(now, localtime=True),
            "Message-ID": make_msgid(domain=domain(_email_settings()["address"]) or "localhost")}


def _send(s: dict, password: str, subject: str, body: str, stamped: dict | None = None, to: str = "") -> None:
    """Sends from the owner's own account to itself, or to another adult's
    proved address, or raises. Encrypted from
    the start on port 465, or switched to it before signing in on any other
    port; a server whose certificate doesn't check out is never signed in to."""
    msg = EmailMessage()
    msg["From"], msg["To"] = s["address"], to or s["address"]
    msg["Subject"] = _one_line(subject, 120)
    for name, value in (stamped or stamp(time.time())).items():
        msg[name] = value
    msg.set_content(str(body or "").strip()[:TEXT_MAX] + "\n")
    tls = ssl.create_default_context()
    if s["port"] == 465:
        box = smtplib.SMTP_SSL(s["server"], s["port"], timeout=EMAIL_WAIT_S, context=tls)
    else:
        box = smtplib.SMTP(s["server"], s["port"], timeout=EMAIL_WAIT_S)
    leave = box.close
    try:
        if s["port"] != 465:
            box.starttls(context=tls)
        box.login(s["user"] or s["address"], password)
        box.send_message(msg)
        leave = box.quit                      # it's been taken: how the goodbye goes changes nothing
    finally:
        with contextlib.suppress(*_WENT_WRONG):
            leave()


def _send_email(subject: str, body: str, stamp: dict | None = None, to: str = "") -> bool | NotSent:
    s = _email_settings()
    try:
        password = credentials.get(SECRET)
        if not password or not _ADDRESS.fullmatch(s["address"]) or not _SERVER.fullmatch(s["server"]):
            return NotSent("the address, the mail server or the sign-in is missing")
        _send(s, password, subject, body, stamp, **({"to": to} if to else {}))
        return True
    except _WENT_WRONG as e:
        log(f"[alerts] an email alert didn't go ({type(e).__name__})")
        return _why(e)


def post(subject: str, body: str, *, now: float | None = None, to: str = "", **how) -> tuple[bool, bool]:
    """An email to the owner, or `to` another adult by their id, written down
    first: (it's gone, it's kept and tried again until it has). Only once email
    alerts are confirmed working, and to another adult only at an address
    that's proved theirs. `how` is alert_outbox.put's: its tag, and how long
    it's worth sending."""
    where = {"to": address_of(to)} if to else {}
    if not email_chosen() or to and not where["to"]:
        return False, False
    waiting = alert_outbox.put(subject, body, now=now, **({"to": to} if to else {}), **how)
    if waiting is None:                       # it can't be written down, so this is its only try
        return bool(_send_email(subject, body, **where)), False
    gone = alert_outbox.try_now(waiting, now)
    return gone, not gone


def email_owner(subject: str, body: str, **how) -> bool:
    """Whether it has gone. If not, it's kept (post)."""
    return post(subject, body, **how)[0]


# ---- another adult's own address -------------------------------------------------------------------

def _addresses_file():
    return private_logs.HOME / "alerts" / "addresses.json"


@contextlib.contextmanager
def _addresses():
    """{a person's id: {"proved": the address's mark, "asked": the code that's out}}, saved again if it's changed. Kept as a list,
    so a damaged one is put back; json_state.Unreadable when it can't be."""
    folder = private_logs.owner_only(_addresses_file().parent)
    with open(os.open(folder / "addresses.lock", os.O_RDWR | os.O_CREAT, 0o600), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        rows = json_state.load_list(_addresses_file())
        them = {r["who"]: dict(r) for r in rows if isinstance(r.get("who"), str)}
        yield them
        now = [{**d, "who": who} for who, d in them.items()]
        if now != rows:
            json_state.save_list(_addresses_file(), now)


def addresses_problem() -> str:
    """Why nobody can tell which addresses are proved, or ""."""
    try:
        with _addresses():
            return ""
    except OSError:
        return "which email addresses are proved for the other adults can't be read, so none of them gets alerts by email until they're proved again"


def _mark(who: str, address: str, salt: str = "") -> str:
    return hashlib.sha256(f"{salt}|{who}|{address.strip().lower()}".encode()).hexdigest()


def address_of(who: str, house: household.Household | None = None) -> str:
    """Where this adult's alert emails go: what the owner answered, and only
    once it's proved theirs. "" for none. The owner's own is setup's."""
    person = (house or household.load()).people.get(who)
    if person is None or person.tier != household.ADULT or not is_address(person.answers.email):
        return ""
    try:
        with _addresses() as them:
            return person.answers.email if them.get(who, {}).get("proved") == _mark(who, person.answers.email) else ""
    except OSError:
        return ""


def send_code(who: str, address: str, now: float | None = None) -> str:
    """Setup's first half of proving an adult's address: a code goes there, for
    them to read back. "" once it's gone, or why not, in words for the owner."""
    now, address, house = time.time() if now is None else now, str(address or "").strip(), household.load()
    person = house.people.get(who)
    if person is None or person.tier != household.ADULT:
        return "Only another adult here has alerts by email."
    if not is_address(address):
        return "That doesn't look like an email address."
    if not email_chosen():
        return "Set up your own alert email first: theirs are sent from it."
    code, salt = f"{secrets.randbelow(10_000):04d}", secrets.token_hex(8)
    boss = next((p for p in house.people.values() if p.tier == household.OWNER), None)
    if not _send_email(f"{house.assistant}: a code to read back", (
            f"{boss.name if boss else 'Somebody'} is setting up {house.assistant}, an assistant for the house, and gave this address "
            f"for alerts to {person.name}. If that's you, the code to read back is {code}. If it isn't, there's nothing to do: "
            "without the code, nothing more is sent here."), to=address):
        return "The code didn't go. Check the address, and that your own alert email still works."
    asked = {"for": address, "salt": salt, "code": _mark(code, address, salt), "until": now + CODE_GOOD_S, "left": CODE_TRIES}
    try:
        with _addresses() as them:
            them[who] = {**them.get(who, {}), "asked": asked}
    except json_state.Unreadable:             # nobody's counts any more, so it starts over
        json_state.save_list(_addresses_file(), [{"who": who, "asked": asked}])
        json_state.settled(_addresses_file())
    return ""


def code_read_back(who: str, code: str, now: float | None = None) -> str:
    """The second half: the address the code went to, now proved, or "" when
    that isn't the code, it's too old, or it was tried too often. Whoever asks
    saves it with the rest of the answers (household.answer, email=)."""
    now, said = time.time() if now is None else now, "".join(str(code or "").split())
    try:
        with _addresses() as them:
            asked = them.get(who, {}).get("asked")
            if not isinstance(asked, dict) or not 0 < float(asked.get("left") or 0) \
                    or not now <= float(asked.get("until") or 0) <= now + CODE_GOOD_S:
                return ""
            address = str(asked.get("for") or "")
            if hmac.compare_digest(_mark(said, address, str(asked.get("salt"))), str(asked.get("code"))):
                them[who] = {"proved": _mark(who, address)}
                return address
            them[who] = {**them[who], "asked": {**asked, "left": asked["left"] - 1}}
    except OSError:
        pass
    return ""


def _the_test() -> tuple[str, str]:
    name = household.assistant_name()
    return (f"{name}: a test email", f"This is a test from {name}, your assistant. If you're reading it, email alerts "
                                     "reach you. Say so in setup, where it asks whether this arrived.")


def _tested(s: dict) -> None:
    """A test has gone to these settings. Whether it arrives is a new question,
    even if an earlier one did."""
    json_state.write(_state_file(), {"tested_for": _fingerprint(s), "tested_at": round(time.time())})


def tested() -> bool:
    """Whether a test email has gone to the settings as they are now."""
    return _state().get("tested_for") == _fingerprint(_email_settings())


def try_email(s: dict, password: str) -> str:
    """Setup's test, before anything is saved: sends one with these settings.
    "" once it's gone, or why it didn't, in words for the owner."""
    try:
        _send(s, password, *_the_test())
    except smtplib.SMTPAuthenticationError:
        return ("The mail service turned the sign-in down. It wants an app password (one made just for this), not the "
                "password you read your mail with.")
    except ssl.SSLError:
        return "The mail server couldn't be reached safely, so nothing was sent and no password was given to it."
    except (smtplib.SMTPServerDisconnected, smtplib.SMTPConnectError):
        return "The mail server hung up. Check its name and its port."
    except (smtplib.SMTPException, ValueError) as e:
        return f"The mail service wouldn't send it ({type(e).__name__})."
    except OSError:
        return "The mail server couldn't be reached. Check its name, its port, and this Mac's connection."
    _tested(s)
    return ""


def send_test_email() -> str:
    """The owner's own test, of the settings that are saved: sends one and says what to do next."""
    why = email_problem()
    if why and why != NOT_ARRIVED:
        return f"Not sent: {why}."
    if not _send_email(*_the_test()):
        return "The test email didn't go. Check the address, the mail server and the sign-in, then try again."
    _tested(_email_settings())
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
    alert_outbox.again()
    return "Email alerts are on."


def email_needed() -> bool:
    """Email is required while the owner can't be pushed to on every phone of theirs."""
    lines = owners_phone_lines()
    return not lines or not all(can_push(line) for line in lines)


# ---- the other adults ------------------------------------------------------------------------------

def lines_of(person: str, house: household.Household | None = None) -> list[str]:
    """This person's own lines that a phone is in on."""
    return sorted(lid for lid, ln in (house or household.load()).lines.items()
                  if ln.person is not None and ln.person.id == person and devices.on(lid))


def reachable(person: str) -> bool:
    """Whether something gets this adult's attention by itself: a phone that can be pushed to, or their email."""
    return any(can_push(line) for line in lines_of(person)) or email_chosen() and bool(address_of(person))


def look_in_the_app(person: str, **how) -> tuple[bool, bool]:
    """The email that something private of theirs is waiting, with nothing of what it is (post)."""
    return post(f"{household.assistant_name()}: something for you", IN_THE_APP, to=person, **how)


def _begin(person: str, title: str, text: str, *, tag: str = "", packet: dict | None = None, sound: bool | None = None,
           every_way: bool = False, looks_like: tuple[str, str] | None = None, by_mail: bool = True, house_alarm: bool = False) -> tuple[dict, object]:
    """Everything of an alert to this adult that's quick, and what's left to do:
    sending the email, which is written down by now, or None."""
    went, named = {"phone": None, "push": None, "email": None, "kept": False}, f"{household.assistant_name()}: {title}"
    where, waiting = address_of(person) if by_mail and email_chosen() else "", None
    if where:
        waiting = alert_outbox.put(named, text, tag=tag, security=every_way, to=person)
        went["kept"] = waiting is not None
    lines = lines_of(person)
    if lines:
        saved = {line: messages.record(line, title, text, packet=packet, tag=tag, house_alarm=house_alarm) for line in lines}
        went["phone"] = all(saved.values())
        if apns.ready():
            went["push"] = all([apns.message(line, mid, *(looks_like or (title, text)), sound=sound, house_alarm=house_alarm)
                                for line, mid in saved.items()])
    if not where:
        return went, None
    if went["push"] and not every_way:
        if waiting:
            alert_outbox.drop(waiting)
        else:
            alert_outbox.withdraw(tag, person)
        went["kept"] = False
        return went, None

    def rest() -> None:
        went["email"] = alert_outbox.try_now(waiting) if waiting else bool(_send_email(named, text, to=where))
    return went, rest


def adult(person: str, title: str, text: str, **how) -> dict:
    """Tells one other adult: their phone's Messages, a push, and their email
    if Apple didn't take the push, or `every_way`. The same answer as owner's,
    without the Mac. `looks_like` is what a push says instead. `by_mail` is no when the
    owner, whose account it would leave from, mustn't see it. Never raises."""
    try:
        went, rest = _begin(person, title, text, **how)
        if rest:
            rest()
        return went
    except Exception as e:
        log(f"[alerts] an alert to another adult went wrong partway ({type(e).__name__})")
        return {}


def _begin_others(kind: str, but: str, title: str, text: str, **how) -> list:
    """The adults who hear this kind besides the owner: what's still to be sent
    for each. It's what the owner was told, so it says so, but for an alarm."""
    left = []
    try:
        house = household.load()
        boss = next((p for p in house.people.values() if p.tier == household.OWNER), None)
        if kind != household.ALARM and boss:
            text = f"{(boss.called or (boss.name.split()[0],))[0]} was told this too: {text}"
        for p in household.hears(house, kind):
            if p.id != but:
                try:
                    left.append(_begin(p.id, title, text, every_way=kind in (household.ALARM, household.SECURITY),
                                       house_alarm=kind == household.ALARM, **how)[1])
                except Exception as e:
                    log(f"[alerts] an alert didn't get to another adult ({type(e).__name__})")
    except Exception as e:
        log(f"[alerts] an alert didn't get to the other adults ({type(e).__name__})")
    return [rest for rest in left if rest]


# ---- one alert, every way -----------------------------------------------------------------------

def _nowhere_else(by_email: bool) -> bool:
    """The owner has no phone here and no email, so an alert says no more than
    the shared screen may. Their own list at the keyboard then has the rest."""
    try:
        return not by_email and not owners_phone_lines()
    except Exception:                         # never what stops the alert itself
        return False


def owner(title: str, text: str, *, security: bool = False, tag: str = "", packet: dict | None = None,
          on_screen: str | None = None, only_at_the_mac: bool = False, not_on_the_mac: bool = False, loud: bool = False,
          kind: str | None = None, but: str = "", never_on_the_mac: bool = False, email_too: bool = False) -> dict:
    """Tells the owner, every way that works. {"mac": it was on the screen,
    "phone": saved to the owner's phone lines, "push": Apple took it for them,
    "email": taken by the mail server, or None where it wasn't tried, "kept":
    it's written down and kept at until it's told}. `on_screen`, when given, is
    what the Mac's shared screen and panel, and a push, say instead of `text`,
    for an alert whose details are only the owner's. `only_at_the_mac`: a phone
    can't clear it, since it's about the phones. `not_on_the_mac`: the owner
    chose not to have this kind on the shared screen, so it goes there only if
    neither their phone nor their email could take it. `loud`: its push makes a sound,
    whatever the hour. `kind` is which of the other adults hear it too
    (household.hears); "" is nobody, and a security alert says so by itself.
    `but` is one who needn't, since it's about what they did. `never_on_the_mac`:
    nothing of it is on this Mac's screen, now or later, or in its records of
    what happened. `email_too`: a push alone isn't enough. Never raises."""
    title, text = _one_line(title, TITLE_MAX) or "Notice", str(text or "").strip()[:TEXT_MAX]
    went = {"mac": False, "phone": None, "push": None, "email": None, "kept": False}
    kind = household.SECURITY if kind is None and security else kind or ""
    others = []
    try:
        named = f"{household.assistant_name()}: {title}"
        by_email = email_chosen()
        waiting = None
        if by_email:                          # before anything that can take a while, or be cut off
            waiting = alert_outbox.put(named, text, tag=tag, security=security)
            went["kept"] = waiting is not None
        shared = text if on_screen is None else str(on_screen).strip()[:TEXT_MAX]
        copies = {"alert": secrets.token_hex(6), "only_at_the_mac": only_at_the_mac}
        only_here = {"whole": text} if security and shared != text and _nowhere_else(by_email) else {}
        try:
            mac = {"saved": None, "shown": False} if not_on_the_mac or never_on_the_mac else on_the_mac(
                title, shared, security=security, tag=tag, packet=packet if on_screen is None else None, **copies, **only_here)
        except Exception as e:
            log(f"[alerts] an alert didn't get to the Mac ({type(e).__name__})")
            mac = {"saved": None, "shown": False}
        went["mac"] = bool(mac["shown"])
        phones = owners_phone_lines()
        sound = True if loud else not household.is_quiet() if security else None
        if phones:
            saved = {line: messages.record(line, title, text, packet=packet, tag=tag, security=security, **copies)
                     for line in phones}
            went["phone"] = all(saved.values())
            if apns.ready():
                went["push"] = all([apns.message(line, mid, title, shared, sound=sound) for line, mid in saved.items()])
        if kind:                              # how the house was used is only worth hearing whole
            whole = on_screen is None or kind == household.HOUSE_USE
            others = _begin_others(kind, but, title, text if whole else shared, tag=tag, packet=packet if whole else None, sound=sound,
                                   looks_like=None if on_screen is None else (title, shared))
        if went["push"] and not security and not (email_too and by_email):     # told, so the email needn't go
            if waiting:
                alert_outbox.drop(waiting)
            else:
                alert_outbox.withdraw(tag, "")    # an older one about the same thing is out of date
            went["kept"] = False
        elif by_email:
            went["email"] = alert_outbox.try_now(waiting) if waiting else bool(_send_email(named, text))
            if waiting and not went["email"] and not never_on_the_mac:
                alert_outbox.on_the_mac_too(waiting, named, shared, shown=went["mac"], entry=mac["saved"])
        elif not never_on_the_mac and not (not_on_the_mac and (went["push"] or went["phone"])):
            went["kept"] = alert_outbox.follow(named, shared, shown=went["mac"], entry=mac["saved"], tag=tag,
                                               security=security)
        if not never_on_the_mac:
            flight_recorder.record(None, "alert", title, alert=True)
        if not (went["mac"] or went["push"] or went["email"] or never_on_the_mac):
            log(f"[alerts] NOT SEEN ANYWHERE YET: {title} (kept in the Mac's alert panel"
                + (")" if mac["saved"] else ", and even that failed)"))
    except Exception as e:                    # an alert is never the thing that breaks
        log(f"[alerts] an alert went wrong partway ({type(e).__name__})")
    for rest in others:                       # last: a mail server can take a while, and the owner's came first
        try:
            rest()
        except Exception as e:
            log(f"[alerts] an email to another adult went wrong this time ({type(e).__name__})")
    return went


def also_told(tag: str) -> list[str]:
    """The other adults' lines that have this alert, so they hear when it's over."""
    return [lid for lid, ln in household.load().lines.items() if tag and ln.person and ln.person.tier == household.ADULT
            and any(m.get("tag") == tag.lower() for m in messages.all_of(lid))]


def settled(title: str, text: str, *, tag: str, packet: dict | None = None) -> None:
    """It's over: a note in the alert's place, with no notification and no
    email. The alert itself needn't go any more, if it was still on its way.
    Another adult who was told gets it too."""
    alert_outbox.withdraw(tag)
    for line in (household.MAC, *owners_phone_lines(), *also_told(tag)):
        messages.record(line, title, text, tag=tag, packet=packet)


def in_hand(went: dict) -> bool:
    """Whether whoever raised an alert (owner's answer) can leave it: it's been
    told, or it's kept at until it is. Never because it was only saved."""
    return bool(went.get("kept") or went.get("push") or went.get("email") or went.get("mac"))


def problems() -> list[str]:
    """For the self-check: what's missing for the owner to be reached."""
    out = []
    why = email_problem()
    if why:
        out.append(f"{why}, and " + ("with no phone to push to they're how the owner hears about trouble" if email_needed() else
                                     "an alert about the phones or a way in is always emailed too, in case it's the phone that's gone"))
    return out + [x for x in (addresses_problem(),) if x] + apns.problems() + alert_outbox.problems()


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
        print("usage: .venv/bin/python -m assistant.alerts status | test-email | email-arrived")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
