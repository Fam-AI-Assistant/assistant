# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The phone's way in, looked after: what's wrong with it and how it's put right.

The door's Keeper (phone_door.py) looks every minute at whether Tailscale is
running and signed in, whether its `serve` still points at our door, and
whether Funnel is on, and tells the owner. HOW is what to do about each.

Two things run out on a date instead, and this looks at them once an hour, for
as long as the phone is switched on:

  sign-in       this Mac's own sign-in to Tailscale, about every six months
                unless the owner switched that off for it. The day it ends, the
                phone can't get in until somebody signs in at the Mac
  certificate   the one Tailscale holds for the Mac's name. Tailscale renews it
                by itself, weeks ahead, so one close to its end means it isn't

The owner hears two weeks ahead and again two days ahead, once each for each
date, from 9 AM and never in the quiet hours. The self-check and the morning
recap say it too. A date that can't be read is no news: whatever keeps the
phone out is the Keeper's to tell.

The certificate's date is read the way the phone meets it: a connection to the
Mac's own name, hung up on before anything is asked.

    python -m assistant.tailscale_watch      what it last saw
"""
from __future__ import annotations

import socket
import ssl
import sys
import time
from datetime import datetime, timezone

from assistant import (
    alert_outbox, alerts, config, household, json_state, packets, phone_door, private_logs, signin_expiry, tailnet)
from assistant.vlog import log

FIRST_DAYS, LAST_DAYS = 14, 2
WAIT_S = 10
SIGN_IN, CERTIFICATE = "sign-in", "certificate"
TAGS = {SIGN_IN: "tailscale-signin", CERTIFICATE: "tailscale-certificate"}
ADMIN = "login.tailscale.com/admin"
_OPEN = "Click Tailscale's icon in the menu bar, at the top of the screen"
HOW = {
    tailnet.NOT_HERE: "Get it from tailscale.com/download (the Mac's own version, moved into Applications), open it, and say "
                      "yes when macOS asks about a VPN.",
    tailnet.NOT_SIGNED_IN: f"{_OPEN}, and choose Log in.",
    tailnet.SWITCHED_OFF: f"{_OPEN}, and switch it on.",
    tailnet.NOT_RUNNING: "Open Tailscale from Applications, and set it to start at login in its settings.",
    tailnet.NOT_SAID: "Open Tailscale from Applications. If it's open, quit it and open it again.",
    tailnet.TAGGED: "",                       # it says so itself
    tailnet.NOBODYS: f"{_OPEN}, log out, and log in again.",
    tailnet.NO_HTTPS: f"Go to {ADMIN}/dns, signed in as you, and under HTTPS Certificates click Enable HTTPS.",
}
_RENEW = {
    SIGN_IN: f"To put it off for good, go to {ADMIN}/machines, open the menu beside this Mac, and choose Disable key expiry. "
             "Or, at the Mac, log out in Tailscale's menu and log in again.",
    CERTIFICATE: "Tailscale renews it by itself long before this, so something is stopping it. See that Tailscale is up to date "
                 "at the Mac, then quit it and open it again.",
}


def how(why: str) -> str:
    """What to do about it, or "" when that isn't known."""
    return HOW.get(why, "")


def _path():
    return private_logs.HOME / "upkeep" / "tailscale.json"


def _state() -> dict:
    got = json_state.read(_path(), {})
    return got if isinstance(got, dict) else {}


# ---- the dates -------------------------------------------------------------------------------------

def certificate_ends(name: str, port: int) -> datetime | None:
    """When the one the phone is shown runs out, or None if it can't be read."""
    try:
        with socket.create_connection((name, port), timeout=WAIT_S) as plain, \
                ssl.create_default_context().wrap_socket(plain, server_hostname=name) as tls:
            return datetime.fromtimestamp(ssl.cert_time_to_seconds(tls.getpeercert()["notAfter"]), timezone.utc).astimezone()
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _dates() -> dict[str, datetime | None]:
    try:
        signed_in = tailnet.signed_in_until()
    except tailnet.Trouble:
        signed_in = None
    door = phone_door.state()
    name, port = door.get("name"), door.get("port")
    there = door.get("open") and isinstance(name, str) and name and isinstance(port, int) and port
    return {SIGN_IN: signed_in, CERTIFICATE: certificate_ends(name, port) if there else None}


def _known(st: dict, what: str) -> tuple[datetime | None, list[str]]:
    """(the end date it last saw, which warnings went for it)"""
    kept = st.get(what) if isinstance(st.get(what), dict) else {}
    try:
        return datetime.fromisoformat(kept["end"]).astimezone(), [s for s in kept.get("sent") or [] if s in ("first", "last")]
    except (KeyError, TypeError, ValueError):
        return None, []


# ---- one look ----------------------------------------------------------------------------------------

def _tell(what: str, end: datetime) -> bool:
    title, lead = {
        SIGN_IN: ("This Mac's Tailscale sign-in ends soon", "This Mac is signed in to Tailscale until"),
        CERTIFICATE: ("The phone's certificate ends soon", "The certificate for the address your phone uses is good until")}[what]
    text = f"{lead} {signin_expiry.when_words(end)}. After that your phone can't reach the assistant. {_RENEW[what]}"
    return alerts.in_hand(alerts.owner(title, text, tag=TAGS[what], kind=household.TROUBLE, packet=packets.make(
        text, origin="code", sender="tailscale watch", source="Tailscale's own dates")))


def look(now: float | None = None) -> dict:
    """{"sign-in" or "certificate": "first" or "last"} for what was told now."""
    if not config.load()["phone"]["on"]:
        if _path().exists():
            for tag in TAGS.values():
                alert_outbox.withdraw(tag)
            _path().unlink(missing_ok=True)
        return {}
    at, st, did = datetime.fromtimestamp(time.time() if now is None else now).astimezone(), _state(), {}
    for what, end in _dates().items():
        if end is None:                       # not read this time: what was known still is
            continue
        was, sent = _known(st, what)
        if end is tailnet.NEVER:              # the owner switched that off for this Mac: nothing's left to warn of
            if sent:
                alert_outbox.withdraw(TAGS[what])
            st.pop(what, None)
            continue
        if was != end:
            if sent:                          # a warning still on its way is about the old one
                alert_outbox.withdraw(TAGS[what])
            sent = []
        due = signin_expiry.due(end, sent, at, FIRST_DAYS, LAST_DAYS)
        if due and _tell(what, end):
            sent, did[what] = [*sent, due], due
            log(f"[phone] the {what} warning went, {(end.date() - at.date()).days} days ahead")
        st[what] = {"end": end.isoformat(), "sent": sent}
    json_state.write(_path(), {**st, "checked": round(at.timestamp())})
    return did


def problems(now: float | None = None) -> list[str]:
    """For the self-check and the recap: what runs out soon, from the last look."""
    if not config.load()["phone"]["on"]:
        return []
    at, st, out = datetime.fromtimestamp(time.time() if now is None else now).astimezone(), _state(), []
    for what, name in ((SIGN_IN, "this Mac's Tailscale sign-in, which the phone needs,"),
                       (CERTIFICATE, "the certificate for the phone's address")):
        end, _ = _known(st, what)
        left = (end.date() - at.date()).days if end else FIRST_DAYS + 1
        if left <= FIRST_DAYS:
            when = ("has run out" if end <= at else "runs out today" if left == 0 else "runs out tomorrow" if left == 1 else
                    f"runs out in {left} days")
            out.append(f"{name} {when}. {_RENEW[what].rstrip('.')}")
    return out


def status_lines() -> list[str]:
    if not config.load()["phone"]["on"]:
        return ["The phone is switched off."]
    st = _state()
    if not st:
        return ["Tailscale's dates haven't been looked at yet."]
    ends = [(name, _known(st, what)[0]) for what, name in (
        (SIGN_IN, "This Mac's Tailscale sign-in"), (CERTIFICATE, "The certificate for the phone's address"))]
    return [f"{name}: " + (f"good until {signin_expiry.when_words(end)}." if end else "no end date was seen.") for name, end in ends]


if __name__ == "__main__":
    print("\n".join(status_lines()))
    sys.exit(0)
