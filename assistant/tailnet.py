# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tailscale on this Mac: who it's signed in as, and the way in for the phone.

The only file that runs Tailscale's command. The phone's door (phone_door.py)
listens inside this Mac and nowhere else; Tailscale's own `serve` sits in
front of it, holds the certificate, and carries the phone's traffic over the
owner's own Tailscale network. The public kind, Funnel, is never switched on
from here, and is looked for.

`serve` may already carry something of the owner's. So an address port is used
only when it's free or already ours, only our own entry is ever taken down,
and the whole setup is never reset.

Tried for real on 2026-12-22, with Tailscale's own app from its website: the
name asked for arrives as it was asked, right or wrong; whose login it is
arrives, and one made up by the caller doesn't; an answer sent in pieces
arrives in pieces; a request held for 28 seconds isn't cut; the entry is still
there after Tailscale is switched off and on. A socket file in place of a port
isn't reachable from its app, so it's a port.
"""
from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from datetime import datetime

APP = "/Applications/Tailscale.app/Contents/MacOS/Tailscale"
PORTS = (443, 8443, 10443)                    # tried in this order
WAIT_S = 20
# What can be wrong with it, in words. tailscale_watch.HOW says how each is put right.
NOT_HERE = "Tailscale isn't on this Mac"
NOT_SIGNED_IN = "Tailscale isn't signed in on this Mac"
SWITCHED_OFF = "Tailscale is switched off on this Mac"
NOT_RUNNING = "Tailscale isn't running on this Mac"
NOT_SAID = "Tailscale didn't say how it is"
TAGGED = ("this Mac is signed in to Tailscale as a tagged device, which belongs to nobody, so a phone can't be checked "
          "against its owner. Sign it in with the owner's own login")
NOBODYS = "Tailscale didn't say whose Mac this is"
NO_HTTPS = "HTTPS isn't switched on for the owner's Tailscale network (its admin page, under DNS)"

NEVER = datetime.max                          # signed_in_until: this Mac's sign-in is set not to run out


class Trouble(Exception):
    """The way in can't be used, and why, in words for the owner."""


@dataclass(frozen=True)
class Me:
    name: str                                 # this Mac's own name on the owner's network
    login: str                                # the login it's signed in with


def run(args: list[str]) -> subprocess.CompletedProcess:
    """The app is its own command, when it's told so."""
    env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": os.environ.get("HOME", ""), "TAILSCALE_BE_CLI": "1"}
    try:
        return subprocess.run([APP, *args], capture_output=True, text=True, timeout=WAIT_S, env=env,
                              stdin=subprocess.DEVNULL)
    except FileNotFoundError:
        raise Trouble(NOT_HERE) from None
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        raise Trouble(f"Tailscale didn't answer ({type(e).__name__})") from None


def _asked(args: list[str]) -> dict:
    got = run(args)
    try:
        data = json.loads(got.stdout) if got.returncode == 0 else None
    except (ValueError, RecursionError):
        data = None
    if not isinstance(data, dict):
        raise Trouble(NOT_SAID)
    return data


def _name(status: dict) -> str:
    return str(_part(status, "Self").get("DNSName") or "").rstrip(".").lower()


def me(https: bool = True) -> Me:
    """This Mac on the owner's network. Trouble if it isn't on it, or can't be.
    Without `https`, that needn't be switched on yet (setup, showing the name
    before it is)."""
    got = _asked(["status", "--json"])
    state = got.get("BackendState")
    if state != "Running":
        raise Trouble({"NeedsLogin": NOT_SIGNED_IN, "Stopped": SWITCHED_OFF}.get(state, NOT_RUNNING))
    mine = _part(got, "Self")
    if mine.get("Tags"):
        raise Trouble(TAGGED)
    login = _part(_part(got, "User"), str(mine.get("UserID"))).get("LoginName")
    name = _name(got)
    if not isinstance(login, str) or not login.strip() or not name:
        raise Trouble(NOBODYS)
    if https and name not in [str(d).lower() for d in got.get("CertDomains") or []]:
        raise Trouble(NO_HTTPS)
    return Me(name, login.strip())


def signed_in_until() -> datetime | None:
    """When this Mac's own sign-in to Tailscale runs out: NEVER when it's set not
    to (Tailscale leaves the date out then), None when that can't be read."""
    mine = _part(_asked(["status", "--json"]), "Self")
    raw = mine.get("KeyExpiry")
    if mine and raw is None:
        return NEVER
    try:
        end = datetime.fromisoformat(raw)
    except (TypeError, ValueError):
        return None
    return None if not end.tzinfo else end.astimezone() if end.year > 2000 else NEVER


# ---- what `serve` carries ----------------------------------------------------------------------

def carried() -> dict:
    return _asked(["serve", "status", "--json"])


def _part(one: dict, name: str) -> dict:
    got = one.get(name)
    return got if isinstance(got, dict) else {}


def _every(status: dict) -> list[dict]:
    """What's set to stay, then what a command in an open window is carrying."""
    return [status, *(x for x in _part(status, "Foreground").values() if isinstance(x, dict))]


def _at(hostport, port: int) -> bool:
    return str(hostport).rpartition(":")[2] == str(port)


def free(status: dict, port: int) -> bool:
    return not any(_at(k, port) for one in _every(status) for part in ("TCP", "Web", "AllowFunnel")
                   for k in _part(one, part))


def ours(status: dict, port: int, door: int, name: str = "") -> bool:
    """This address port goes to our door, all of it, and nothing else has it
    too. With `name`, there's an entry for that name of the Mac's: one made
    before the Mac was renamed is ours, and no use."""
    if any(_at(k, port) for one in _every(status)[1:] for part in ("TCP", "Web") for k in _part(one, part)):
        return False
    web = {str(k).rpartition(":")[0].lower(): v for k, v in _part(status, "Web").items() if _at(k, port)}
    return (bool(web) and (not name or name in web)
            and all(isinstance(v, dict) and v.get("Handlers") == {"/": {"Proxy": f"http://127.0.0.1:{door}"}}
                    for v in web.values()))


def public(status: dict, port: int) -> bool:
    """Funnel is on for this address port: anybody on the internet can reach it."""
    return any(on and _at(k, port) for one in _every(status) for k, on in _part(one, "AllowFunnel").items())


def put_up(door: int, name: str, had: int = 0) -> int:
    """Carries the owner's network to our door, and gives the address port.
    `name` is the Mac's own (me). `had` is the port it was on before: phones
    know that one, so no other will do."""
    status = carried()
    for port in (had,) if had else PORTS:
        if public(status, port):
            continue
        if ours(status, port, door, name):
            return port
        if not free(status, port) and not ours(status, port, door):
            continue
        got = run(["serve", "--bg", f"--https={port}", f"http://127.0.0.1:{door}"])
        if got.returncode != 0 or not ours(carried(), port, door, name):
            raise Trouble("Tailscale wouldn't carry the phone's traffic to the assistant")
        return port
    raise Trouble("something else on this Mac is using the address the phone knows" if had else
                  "every address Tailscale could use for the phone is already used by something else on this Mac")


def take_down(port: int, door: int) -> bool:
    """Ours only. Whether it's gone. An entry left under a name the Mac no
    longer has leads nowhere, so it doesn't count."""
    if not port or not ours(carried(), port, door):
        return True
    run(["serve", f"--https={port}", "off"])
    now = _name(_asked(["status", "--json"]))
    return not ours(carried(), port, door, now) if now else not ours(carried(), port, door)
