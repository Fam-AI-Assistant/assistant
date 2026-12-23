# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The link to the owner's Home Assistant, and the one door out to the house.

Setup (setup_home.py) signs in once, in the owner's browser, with an account
made just for the assistant. What's kept of that is one secret
(credentials.py): the long-lived part of the sign-in together with the address
and the certificate the owner said yes to. They're kept as one on purpose, so
no change to the settings can send the sign-in anywhere else. It's never
shown to the model, never logged and in no backup. settings.json only says
whether the link is on and which light the owner tried in setup.

act() is the only way anything in the house is worked. It takes one action
from ACTIONS and a list of single devices, never an area, a group or "all".
Each has to be one that's sorted right then (protected_devices.py), and the
owner's answers have to let this line do that to it at this moment
(house_rules.py). All of that is checked once more just before it sends. A
code is never sent: what needs one is for its keypad.

When Home Assistant doesn't answer:
  * three seconds to reach it, and one try for a request (Away)
  * a request that couldn't go is dropped. Nothing is kept to do later
  * sent and no answer: CANT_TELL, and it's never sent again
  * a way in is only told to open when it reads closed, and to close when it reads open
  * nothing is ever answered from memory: a state is read when it's asked for
  * still starting up counts as away
  * a refused sign-in isn't away (Refused). It's written down and not tried
    again until the owner has signed in again, so Home Assistant doesn't take
    this Mac for somebody guessing and shut it out
Keeper, a loop in the main program, reads the house's own lists again every
quarter of an hour, and when Home Assistant says they changed. While it's away
it tries after five seconds, then longer, up to five minutes.

Two things here are for one caller each. standing() is a connection that's
kept, on which Home Assistant says what happens as it happens (ha_events.py):
it only listens. speak() has the one speaker the owner picked say something
(home_speaker.py). It's the only other thing ever sent to the house.

  home/lists.json     what's in the house, by Home Assistant's own lists. No states
  home/refused.json   the sign-in that was turned down, as a mark
  home/worked.json    {"light", "name", "when"}: what was last worked and read back

Everything here waits on the network, so call it off the main loop.
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import dataclasses
import hashlib
import hmac
import http.client
import http.server
import ipaddress
import json
import os
import queue
import re
import secrets
import select
import shutil
import socket
import ssl
import struct
import threading
import time
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import parse_qs, quote, urlencode, urlsplit

from assistant import config, credentials, flight_recorder, house_rules, json_state, lockdown, private_logs, protected_devices as pd
from assistant.vlog import log

SECRET = "home-assistant"
REACH_S = 3                                   # to get through to it, the name looked up and all
READ_S = 5                                    # for an answer to a question
ACT_S = 8                                     # for a thing to be done: it answers only once the device is
LOCK_S, WAY_S = 12, 25                        # and a lock and a garage door take longer
LISTS_S = 20                                  # for the lists, which can be long
LISTS_NOW_S, LISTS_REST_S = 3, 60             # while somebody's waiting, and how long until they'd wait for them again
SETTLE_S, LOOK_AGAIN_S = 3.0, 0.4             # how long a thing may take to say it changed
LATE_S = 12                                   # asked for longer ago than this, it isn't sent any more
LISTS_EVERY_S = 15 * 60
CHANGED_EVERY_S = 10                          # and no sooner than this after the last time, however often they change
SPEAK_S = 20                                  # for a speaker to be given what to say: the voice is made first
AGAIN_S, AGAIN_MOST_S, TICK_S = 5, 300, 5
MOST_BYTES = 64 << 20
TAILNET = ipaddress.ip_network("100.64.0.0/10")

OFF, NEEDS_SIGN_IN, READY = "off", "needs sign-in", "ready"       # state()
DONE, ALREADY, MOVING, CANT_TELL, DIDNT = "done", "already", "still moving", "can't tell", "didn't"      # what came of it (Result.did)
UNSURE, SILENT, NOT_SENT = "not sent: open or closed can't be told", "not answering", "not sent"
AT_SETUP = object()                           # the owner trying a light in setup, before any line has it
# Everything that can ever be sent to the house: {what's done: {what Home Assistant calls the thing: what it calls doing it}}.
_ON_OFF = ("light", "fan", "switch", "camera", "siren")
ACTIONS = {
    "on": {d: "turn_on" for d in _ON_OFF}, "off": {d: "turn_off" for d in _ON_OFF},
    "lock": {"lock": "lock"}, "unlock": {"lock": "unlock"},
    "open": {"cover": "open_cover"}, "close": {"cover": "close_cover"}, "set": {"cover": "set_cover_position"},
    "temperature": {"climate": "set_temperature"}, "mode": {"climate": "set_hvac_mode"},
    **{f"arm_{how}": {"alarm_control_panel": f"alarm_arm_{how}"} for how in ("home", "away", "night")},
    "disarm": {"alarm_control_panel": "alarm_disarm"}, "set off": {"alarm_control_panel": "alarm_trigger"}}
LEVELS = {"light": "brightness_pct", "fan": "percentage", "cover": "position"}
MODES = ("heat", "cool", "heat_cool", "auto", "dry", "fan_only", "off")
MOST_THINGS = 200
_ARMED = ("armed_home", "armed_away", "armed_night", "armed_vacation", "armed_custom_bypass")
# How a thing can say it is. Anything else it says isn't passed on.
STATES = {
    **{d: ("on", "off") for d in ("light", "fan", "switch", "siren")}, "camera": ("idle", "recording", "streaming"),
    "lock": ("locked", "unlocked", "locking", "unlocking", "jammed", "open", "opening"),
    "cover": ("open", "closed", "opening", "closing"), "climate": MODES,
    "alarm_control_panel": ("disarmed", *_ARMED, "arming", "pending", "triggered", "disarming")}
_BECOMES = {"on": ("on",), "off": ("off",), "lock": ("locked",), "unlock": ("unlocked", "open"), "open": ("open",), "close": ("closed",),
            "disarm": ("disarmed",), "set off": ("triggered",), **{f"arm_{how}": (f"armed_{how}",) for how in ("home", "away", "night")}}
_ON_ITS_WAY = {"lock": ("locking",), "unlock": ("unlocking", "opening"), "open": ("opening",), "close": ("closing",),
               "disarm": ("disarming",), "set off": ("pending",), **{f"arm_{how}": ("arming", "pending") for how in ("home", "away", "night")}}


class Trouble(Exception):
    """It didn't happen, and why, in words to say."""


class Away(Trouble):
    """Home Assistant isn't answering, or is still starting."""


class Refused(Trouble):
    """It turned the sign-in down."""


class Changed(Trouble):
    """Its certificate isn't the one the owner said yes to."""


class NotTrusted(Trouble):
    """Its certificate is one it made itself, and nobody has said yes to it."""


class NotAllowed(Trouble):
    """Something this door doesn't open to."""


class _Lost(Exception):
    """The connection broke, or time ran out, after something was sent."""


class _NotThatOne(Exception):
    """Its websocket didn't take the short-lived part."""


AWAY = "Home Assistant isn't answering. Everything else still works."
STARTING = "Home Assistant is still starting up. Everything else still works."
SIGN_IN = "Home Assistant turned down the assistant's sign-in, so it needs signing in again: setup, Home Assistant."
CHANGED = ("Home Assistant's certificate isn't the one the owner said yes to, so nothing was sent to it. If it was changed on "
           "purpose, setup, Home Assistant, a new address, shows the new one.")
NOT_CONNECTED = "Home Assistant isn't connected."
NOW_ELSE = "Home Assistant just said that's another kind of thing than it was, so nothing was done. Ask again."
NOT_THAT = "That isn't something in the house the assistant can reach."
NO_SPEAKER = "The speaker isn't answering Home Assistant."


@dataclass(frozen=True)
class SignedIn:
    """The secret: where, by which certificate ("" for one any computer trusts,
    or none), as which program, and the long-lived part."""
    address: str
    fingerprint: str
    client: str
    token: str

    def mark(self) -> str:
        return hashlib.sha256("\n".join((self.address, self.client, self.token)).encode()).hexdigest()[:20]

    def __repr__(self) -> str:                # it could end up in what went wrong
        return "SignedIn(...)"


@dataclass(frozen=True)
class Result:
    did: str
    name: str
    now: str = ""                             # how it says it is, one of STATES, or "" if it doesn't say
    level: float | None = None                # in percent, if it says: how bright, how fast or how far open
    thing: str = ""
    target: tuple = ()                        # a thermostat's: what it's set to, or its low and its high
    warm: float | None = None                 # how warm it is there
    code: bool = False                        # it can want a code

    @property
    def on(self) -> bool | None:
        return {"on": True, "off": False}.get(self.now)


# ---- names and addresses -----------------------------------------------------------------------

def clean_name(raw, most: int = 40) -> str:
    """A name from Home Assistant as one short line of plain letters. It's
    data: whoever can rename a lamp can write anything there."""
    said = unicodedata.normalize("NFKC", str(raw or ""))[:400]
    said = "".join(c if c.isalnum() or c in " -'&" else " " for c in said)
    return " ".join(said.split())[:most].strip()


def clean_address(typed: str) -> str | None:
    """"http://homeassistant.local:8123" from what somebody typed or their
    network said, or None. Only where it is: whatever comes after is left out."""
    typed = str(typed or "").strip()
    plain = "://" not in typed
    try:
        u = urlsplit("http://" + typed if plain else typed)
        host, port = (u.hostname or "").rstrip("."), u.port
    except ValueError:
        return None
    if u.scheme not in ("http", "https") or u.username is not None or u.password is not None or not host:
        return None
    try:
        host = f"[{ipaddress.IPv6Address(host)}]" if ":" in host else host
    except ValueError:
        return None
    if not host.startswith("[") and (len(host) > 253 or not all(
            re.fullmatch(r"[a-z0-9_][a-z0-9_-]{0,62}", part) for part in host.split("."))):
        return None
    port = port or (8123 if plain else None)
    return f"{u.scheme}://{host}" + (f":{port}" if port else "")


def _at_home(ip: str) -> bool:
    """On this network, this Mac, or the owner's own Tailscale."""
    try:
        at = ipaddress.ip_address(ip.partition("%")[0])
    except ValueError:
        return False
    at = getattr(at, "ipv4_mapped", None) or at
    return at.is_private or at.is_loopback or at.is_link_local or at.version == 4 and at in TAILNET


# ---- getting through to it --------------------------------------------------------------------------

def _within(seconds: float, what):
    """what(), or Away once the time is up. In a thread, since looking up a name
    can't be hurried. A socket that comes too late is closed."""
    got, over = queue.Queue(), threading.Event()

    def run() -> None:
        try:
            out = (what(), None)
        except BaseException as e:            # it's the caller's, raised below
            out = (None, e)
        got.put(out)
        if over.is_set() and out[0] is not None:
            out[0].close()
    threading.Thread(target=run, daemon=True, name="reach-home-assistant").start()
    try:
        out, wrong = got.get(timeout=seconds)
    except queue.Empty:
        over.set()
        with contextlib.suppress(queue.Empty):        # it came just now
            late = got.get_nowait()[0]
            if late is not None:
                late.close()
        raise Away(AWAY) from None
    if wrong is not None:
        raise wrong
    return out


def _reach(address: str, fingerprint: str = "", anyone: bool = False):
    """A connection to it, its certificate checked before a word is said.
    `anyone`: only to look at the certificate."""
    u = urlsplit(address)
    safe, port = u.scheme == "https", u.port or (443 if u.scheme == "https" else 80)

    def go():
        there = socket.getaddrinfo(u.hostname, port, type=socket.SOCK_STREAM)
        if not safe:                          # one name can have an address at home and one out on the internet
            there = [t for t in there if _at_home(t[4][0])]
            if not there:
                raise NotAllowed("That address is out on the internet, and http would send the sign-in there in the "
                                 "open. It has to be https, or an address at home.")
        sock = _first_to_answer(there)
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            if not safe:
                return sock
            tls = ssl.create_default_context()
            if fingerprint or anyone:         # the fingerprint is what's checked, below
                tls.check_hostname, tls.verify_mode = False, ssl.CERT_NONE
            sock = tls.wrap_socket(sock, server_hostname=u.hostname)
            if fingerprint and not hmac.compare_digest(_fingerprint(sock), fingerprint):
                raise Changed(CHANGED)
            return sock
        except BaseException:
            sock.close()
            raise
    try:
        return _within(REACH_S, go)
    except ssl.SSLCertVerificationError:
        raise NotTrusted("Its certificate is one this Mac doesn't know.") from None
    except (OSError, UnicodeError):
        raise Away(AWAY) from None


def _first_to_answer(there: list):
    wrong = OSError("no address")
    for family, kind, proto, _, at in there:
        sock = socket.socket(family, kind, proto)
        try:
            sock.settimeout(REACH_S / min(len(there), 3))
            sock.connect(at)
            return sock
        except OSError as e:
            sock.close()
            wrong = e
    raise wrong


def _fingerprint(sock) -> str:
    return hashlib.sha256(sock.getpeercert(binary_form=True) or b"").hexdigest()


@contextlib.contextmanager
def _by(sock, seconds: float):
    """Whatever happens inside is over by then, however slowly it's answered."""
    def end() -> None:
        with contextlib.suppress(OSError):
            socket.socket.shutdown(sock, socket.SHUT_RDWR)
    timer = threading.Timer(seconds, end)
    timer.daemon = True
    sock.settimeout(seconds)
    timer.start()
    try:
        yield
    finally:
        timer.cancel()


class _Talk:
    """Questions one after another, over one connection."""

    def __init__(self, address: str, fingerprint: str):
        self.address, self.fingerprint = address, fingerprint
        self.http = self.sock = None
        self._open()

    def _open(self) -> None:
        self.sock = _reach(self.address, self.fingerprint)
        self.http = http.client.HTTPConnection("home")        # it never connects by itself: only _reach does
        self.http.auto_open, self.http.sock = 0, self.sock

    def __enter__(self) -> "_Talk":
        return self

    def __exit__(self, *_) -> None:
        self.http.close()

    def ask(self, method: str, path: str, *, access: str = "", form: dict | None = None, data: dict | None = None,
            wait_s: float | None = None) -> tuple[int, object]:
        """(status, what it said, or None if that wasn't data). A move to another
        address is never followed: it's just a status."""
        if self.http.sock is None:            # it closed the last one politely
            self._open()
        headers = {"Host": urlsplit(self.address).netloc, "Accept": "application/json"}
        body = None
        if access:
            headers["Authorization"] = f"Bearer {access}"
        if form is not None:
            headers["Content-Type"], body = "application/x-www-form-urlencoded", urlencode(form)
        elif data is not None:
            headers["Content-Type"], body = "application/json", json.dumps(data)
        try:
            with _by(self.sock, wait_s or READ_S):
                self.http.request(method, path, body=body, headers=headers)
                answer = self.http.getresponse()
                said = answer.read(MOST_BYTES + 1)
        except (OSError, http.client.HTTPException) as e:
            self.http.close()
            raise _Lost(type(e).__name__) from None
        if len(said) > MOST_BYTES:
            self.http.close()
            raise _Lost("too long")
        try:
            return answer.status, json.loads(said)
        except (ValueError, RecursionError):
            return answer.status, None


class _Wire:
    """Its websocket, for the lists it gives no other way, and for hearing what
    happens. Only what's needed of one: text back and forth, one question at a
    time. `passed`: what it said by itself while a question waited."""

    def __init__(self, signed: SignedIn, access: str):
        self.sock, self.n = _reach(signed.address, signed.fingerprint), 0
        self.passed: list[dict] = []
        self.file = self.sock.makefile("rb", buffering=0)     # nothing is read ahead, so says_more can tell
        try:
            key = base64.b64encode(os.urandom(16)).decode()
            self.sock.sendall((f"GET /api/websocket HTTP/1.1\r\nHost: {urlsplit(signed.address).netloc}\r\nUpgrade: websocket\r\n"
                               f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
            head = [self.file.readline(8192)]
            while head[-1] not in (b"\r\n", b"") and len(head) < 100:
                head.append(self.file.readline(8192))
            said = {k.strip().lower(): v.strip() for k, _, v in (h.decode("latin-1").partition(":") for h in head[1:])}
            want = base64.b64encode(hashlib.sha1(f"{key}258EAFA5-E914-47DA-95CA-C5AB0DC85B11".encode()).digest()).decode()
            if b" 101 " not in head[0] or said.get("sec-websocket-accept") != want:
                raise _Lost("no websocket")
            self._hear()                      # "auth_required"
            self._say({"type": "auth", "access_token": access})
            if self._hear().get("type") != "auth_ok":
                raise _NotThatOne
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        with contextlib.suppress(OSError):
            self.file.close()
            self.sock.close()

    def _send(self, kind: int, what: bytes) -> None:
        n, mask = len(what), os.urandom(4)
        size = bytes([0x80 | n]) if n < 126 else b"\xfe" + struct.pack("!H", n) if n < 1 << 16 else b"\xff" + struct.pack("!Q", n)
        self.sock.sendall(bytes([0x80 | kind]) + size + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(what)))

    def _say(self, what: dict) -> None:
        self._send(1, json.dumps(what).encode())

    def _exactly(self, n: int) -> bytes:
        got = bytearray()
        while len(got) < n:
            part = self.file.read(min(n - len(got), 1 << 20))
            if not part:
                raise _Lost("it hung up")
            got += part
        return bytes(got)

    def says_more(self, within_s: float) -> bool:
        """Whether it says anything within this long. Nothing is read yet."""
        if isinstance(self.sock, ssl.SSLSocket) and self.sock.pending():
            return True
        ready = select.poll()
        ready.register(self.sock, select.POLLIN)
        return bool(ready.poll(max(0, within_s) * 1000))

    def _hear(self, or_nothing: bool = False) -> dict:
        """The next thing it says. `or_nothing`: {} when that was only "still there?"."""
        whole = bytearray()
        while True:
            first, size = self._exactly(2)
            n = size & 0x7f
            n = struct.unpack("!H", self._exactly(2))[0] if n == 126 else struct.unpack("!Q", self._exactly(8))[0] if n == 127 else n
            if size & 0x80 or len(whole) + n > MOST_BYTES:
                raise _Lost("not what a websocket says")
            part, kind = self._exactly(n), first & 0x0f
            if kind == 9:                     # "still there?"
                self._send(10, part)
            elif kind in (0, 1):
                whole += part
                if first & 0x80:
                    try:
                        got = json.loads(bytes(whole))
                    except (ValueError, RecursionError):
                        raise _Lost("not data") from None
                    if not isinstance(got, dict):
                        raise _Lost("not data")
                    return got
            elif kind != 10:
                raise _Lost("it hung up")
            if kind in (9, 10) and or_nothing and not whole:
                return {}

    def _answer(self, what: str, more: dict) -> dict:
        self.n += 1
        self._say({**more, "id": self.n, "type": what})
        while True:
            got = self._hear()
            if got.get("id") == self.n and got.get("type") == "result":
                return got if got.get("success") is True else {}
            if got.get("type") == "event":
                self.passed.append(got)

    def ask(self, what: str):
        """What it answers, or None if it doesn't know the question (an older one)."""
        return self._answer(what, {}).get("result")

    def listen_for(self, what: str, **more) -> int:
        """Has it say something each time it happens from now on. The number
        those carry, or 0 if it doesn't know that, or won't."""
        return self.n if self._answer(what, more) else 0

    def next(self, within_s: float) -> dict | None:
        """What it says next by itself, {} for only a sign of life, or None if it says nothing for this long."""
        if self.passed:
            return self.passed.pop(0)
        return self._hear(or_nothing=True) if self.says_more(within_s) else None

    def still_there(self) -> None:
        """Asks it to say something back."""
        self.n += 1
        self._say({"id": self.n, "type": "ping"})


# ---- the sign-in ----------------------------------------------------------------------------------------

_lock = threading.RLock()
_access: dict = {}                            # {"for", "token", "until"}: the short-lived part, in memory only
_house: dict = {}                             # {"for", "at", "lists"}: the lists as this program last read them
_away = {"since": 0.0}
_news = {"n": 0}                              # how often Home Assistant said its lists changed


def _folder():
    return private_logs.HOME / "home"


def setting() -> dict:
    return config.load()["home_assistant"]


def signed_in() -> SignedIn | None:
    """The secret, or None if there isn't one that can be used."""
    try:
        got = json_state.strict(credentials.get(SECRET) or "{}")
        signed = SignedIn(*(got[k] for k in ("address", "fingerprint", "client", "token")))
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return None
    ok = all(isinstance(v, str) for v in (signed.address, signed.fingerprint, signed.client, signed.token))
    return signed if ok and signed.token and clean_address(signed.address) == signed.address else None


def _keep(signed: SignedIn) -> None:
    credentials.put(SECRET, json.dumps({"address": signed.address, "fingerprint": signed.fingerprint, "client": signed.client,
                                        "token": signed.token}))


def state() -> str:
    """OFF, NEEDS_SIGN_IN or READY. Nothing is asked of Home Assistant."""
    if not setting()["on"]:
        return OFF
    signed = signed_in()
    if signed is None:
        return NEEDS_SIGN_IN
    got = json_state.read(_folder() / "refused.json", {})
    return NEEDS_SIGN_IN if isinstance(got, dict) and got.get("mark") == signed.mark() else READY


def address() -> str:
    """Where it is, for the owner to see."""
    signed = signed_in()
    return signed.address if signed else ""


def _ready() -> SignedIn:
    now = state()
    if now == OFF:
        raise NotAllowed(NOT_CONNECTED)
    signed = signed_in()
    if now != READY or signed is None:
        raise Refused(SIGN_IN)
    return signed


def _turned_down(signed: SignedIn) -> Refused:
    """The first no is the last try: written down, so a restart doesn't try it again either."""
    with contextlib.suppress(OSError):
        json_state.write(_folder() / "refused.json", {"mark": signed.mark()})
    log("[home] Home Assistant turned the sign-in down; it isn't tried again until the owner signs in")
    return Refused(SIGN_IN)


def _token(talk: _Talk, signed: SignedIn, fresh: bool = False) -> str:
    """The short-lived part, a new one when the last has run out."""
    with _lock:
        if not fresh and _access.get("for") == signed.mark() and time.time() < _access["until"]:
            return _access["token"]
        _access.clear()
        status, got = talk.ask("POST", "/auth/token", form={
            "grant_type": "refresh_token", "refresh_token": signed.token, "client_id": signed.client})
        if status in (400, 401, 403):
            raise _turned_down(signed)
        token, lasts = (got.get("access_token"), got.get("expires_in")) if status == 200 and isinstance(got, dict) else (None, 0)
        if not isinstance(token, str) or not token or not isinstance(lasts, (int, float)):
            raise Away(AWAY)
        new = got.get("refresh_token")        # it may hand out another long-lived part to use from now on
        if isinstance(new, str) and new and new != signed.token and signed_in() == signed:
            signed = SignedIn(signed.address, signed.fingerprint, signed.client, new)
            _keep(signed)
        _access.update({"for": signed.mark(), "token": token, "until": time.time() + max(0, lasts - 60)})
        return token


@contextlib.contextmanager
def _minding():
    """Turns whatever goes wrong into words, and remembers that it's away."""
    try:
        yield
        _away["since"] = 0.0
    except _Lost:
        _went_away()
        raise Away(AWAY) from None
    except Away:
        _went_away()
        raise


def _went_away() -> None:
    _away["since"] = _away["since"] or time.time()
    _house.pop("at", None)                    # when it's back, the lists are read again first


def away_since() -> float:
    """When it stopped answering this program, or 0 while it answers."""
    return _away["since"]


def lists_changed() -> None:
    """Home Assistant said something was added, moved, renamed or labelled. The
    lists are read again before anything in the house is worked."""
    _news["n"] += 1
    for k in ("at", "tried"):
        _house.pop(k, None)


def _get(talk: _Talk, signed: SignedIn, path: str) -> tuple[int, object]:
    status, got = talk.ask("GET", path, access=_token(talk, signed))
    if status == 401:                         # the short-lived part ran out early: a new one, once
        status, got = talk.ask("GET", path, access=_token(talk, signed, fresh=True))
    if status == 401:
        raise Trouble("Home Assistant doesn't let the assistant's account see that.")
    if status == 403:
        raise _turned_down(signed)
    if status >= 500 or 300 <= status < 400:
        raise Away(AWAY)
    return status, got


def _is_running(talk: _Talk, signed: SignedIn) -> str:
    """Raises unless it is. Gives back the unit its temperatures are in."""
    _status, got = _get(talk, signed, "/api/config")
    if not isinstance(got, dict) or got.get("state") != "RUNNING":
        raise Away(STARTING if isinstance(got, dict) and got.get("state") in ("STARTING", "NOT_RUNNING") else AWAY)
    return _unit(got)


def _unit(got: dict) -> str:
    units = got.get("unit_system")
    return "°C" if isinstance(units, dict) and "C" in str(units.get("temperature")) else "°F"


# ---- signing in ----------------------------------------------------------------------------------------

def certificate(address: str) -> str:
    """The fingerprint of a certificate this Mac doesn't know, for the owner to
    look at; "" when there's nothing to say yes to."""
    if not address.startswith("https:"):
        return ""
    try:
        _reach(address).close()
        return ""
    except NotTrusted:
        sock = _reach(address, anyone=True)
        try:
            return _fingerprint(sock)
        finally:
            sock.close()


def not_it(address: str, fingerprint: str = "") -> str:
    """Why this can't be the Home Assistant to sign in to, or "". It's asked how
    people sign in there, which it tells anyone."""
    try:
        with _Talk(address, fingerprint) as talk:
            status, got = talk.ask("GET", "/auth/providers")
    except _Lost:
        return "Something is there, but it doesn't answer the way Home Assistant does."
    except Away:
        return "Nothing answered there."
    except Trouble as e:
        return str(e)
    if isinstance(got, dict) and got.get("code") == "onboarding_required":
        return "That Home Assistant hasn't been set up yet. Open it in your browser and finish its own first steps."
    there = got.get("providers") if isinstance(got, dict) else got
    return "" if status == 200 and isinstance(there, list) else "Something is there, but it isn't Home Assistant."


class SigningIn:
    """One sign-in, in the owner's browser. Home Assistant asks for the name and
    password on its own page, so they never come through here; then it sends the
    browser back to this Mac with a code that's good once."""

    PAGE = ("<!doctype html><meta charset=utf-8><title>{0}</title><body style='font:18px -apple-system;margin:4em auto;"
            "max-width:28em'><h1>{0}</h1><p>{1}")

    def __init__(self, address: str, fingerprint: str = ""):
        self.address, self.fingerprint = address, fingerprint
        self._state, self._code, me = secrets.token_urlsafe(24), "", self

        class Back(http.server.BaseHTTPRequestHandler):
            timeout = 10

            def do_GET(self) -> None:
                said = parse_qs(urlsplit(self.path).query)
                ok = urlsplit(self.path).path == "/" and hmac.compare_digest(
                    (said.get("state") or [""])[0].encode(), me._state.encode()) and bool(said.get("code"))
                if ok and not me._code:
                    me._code = said["code"][0][:400]
                page = me.PAGE.format(*(("You're signed in", "Go back to setup. You can close this page.") if ok else
                                        ("That isn't it", "Go back to setup and start the sign-in there."))).encode()
                self.send_response(200 if ok else 404)
                for k, v in (("Content-Type", "text/html; charset=utf-8"), ("Content-Length", str(len(page))),
                             ("Cache-Control", "no-store"), ("Referrer-Policy", "no-referrer")):
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(page)

            def log_message(self, *_args) -> None:
                pass                          # the code is in the address
        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Back)
        self._server.daemon_threads = True
        self.client = f"http://127.0.0.1:{self._server.server_port}/"
        threading.Thread(target=self._server.serve_forever, args=(0.05,), daemon=True, name="home-sign-in").start()

    def __enter__(self) -> "SigningIn":
        return self

    def __exit__(self, *_) -> None:
        self._server.shutdown()
        self._server.server_close()

    def url(self) -> str:
        return f"{self.address}/auth/authorize?" + urlencode(
            {"response_type": "code", "client_id": self.client, "redirect_uri": self.client, "state": self._state})

    def back(self) -> bool:
        return bool(self._code)

    def finish(self) -> SignedIn:
        """Trades the code for the sign-in, and saves it with no light picked. An
        earlier one is handed back first."""
        try:
            with _Talk(self.address, self.fingerprint) as talk:
                status, got = talk.ask("POST", "/auth/token", form={
                    "grant_type": "authorization_code", "code": self._code, "client_id": self.client})
        except _Lost:
            raise Away(AWAY) from None
        token = got.get("refresh_token") if status == 200 and isinstance(got, dict) else None
        if not isinstance(token, str) or not token:
            why = got.get("error_description") if status == 403 and isinstance(got, dict) else ""
            raise Trouble("Home Assistant didn't take that sign-in" + (f" ({clean_name(why, 80)})." if why else "."))
        lists = saved_lists() if self.address == address() else {}
        disconnect()
        signed = SignedIn(self.address, self.fingerprint, self.client, token)
        _keep(signed)
        if lists:                             # the same house, so what's left out or protected there still counts
            with contextlib.suppress(OSError):
                json_state.write(_folder() / "lists.json", {"address": signed.address, "lists": lists})
        config.apply(home_assistant={"on": True, "light": ""})
        return signed


def move(address: str, fingerprint: str) -> None:
    """The same Home Assistant, somewhere else now, which the owner has just
    confirmed. Kept only once it has taken the sign-in there."""
    was = signed_in()
    if was is None:
        raise Refused(SIGN_IN)
    signed = SignedIn(address, fingerprint, was.client, was.token)
    try:
        with _Talk(address, fingerprint) as talk:
            status, got = talk.ask("POST", "/auth/token", form={
                "grant_type": "refresh_token", "refresh_token": signed.token, "client_id": signed.client})
    except _Lost:
        raise Away(AWAY) from None
    if status != 200:
        raise Trouble("It didn't know the assistant's sign-in there, so it may be a different Home Assistant. Nothing was changed. "
                      "To use that one, sign in to it.")
    new = got.get("refresh_token") if isinstance(got, dict) else None
    _keep(SignedIn(address, fingerprint, was.client, new) if isinstance(new, str) and new else signed)
    _forget_here()


def _forget_here() -> None:
    with _lock:
        _access.clear()
        _house.clear()
        _away["since"] = 0.0


def disconnect() -> bool:
    """Hands the sign-in back to Home Assistant to cancel, then deletes it, the
    lists and the setting. False if it couldn't be handed back: then the owner
    takes it out there."""
    signed, back = signed_in(), True
    config.apply(home_assistant={"on": False, "light": ""})      # first, so nothing uses it meanwhile
    if signed:
        try:
            with _Talk(signed.address, signed.fingerprint) as talk:
                status, _ = talk.ask("POST", "/auth/revoke", form={"token": signed.token})
                if status in (404, 405):      # an older one takes it at the same place it gives them out
                    status, _ = talk.ask("POST", "/auth/token", form={"token": signed.token, "action": "revoke"})
            back = status == 200
        except (Trouble, _Lost):
            back = False
    credentials.forget(SECRET)
    shutil.rmtree(_folder(), ignore_errors=True)
    _forget_here()
    return back


def is_admin() -> bool:
    """Whether the account signed in with is an administrator's."""
    signed = _ready()
    with _minding(), _wire(signed, READ_S) as wire:
        who = wire.ask("auth/current_user")
    if not isinstance(who, dict) or not isinstance(who.get("is_admin"), bool):
        raise Away(AWAY)
    return who["is_admin"]


@contextlib.contextmanager
def _wire(signed: SignedIn, wait_s: float | None):
    """`wait_s`: all of it is over by then. None for one that's kept: then only each thing said has to come through in time."""
    wire = None
    try:
        for fresh in (False, True):           # the short-lived part may have run out early: a new one, once
            with _Talk(signed.address, signed.fingerprint) as talk:
                access = _token(talk, signed, fresh)
            signed = signed_in() or signed    # it may have been given a new long-lived part just now
            try:
                wire = _Wire(signed, access)
                break
            except _NotThatOne:
                if fresh:
                    raise _turned_down(signed) from None
        with _by(wire.sock, wait_s) if wait_s else contextlib.nullcontext(wire.sock.settimeout(READ_S)):
            yield wire
    except OSError as e:
        raise _Lost(type(e).__name__) from None
    finally:
        if wire:
            wire.close()


@contextlib.contextmanager
def standing():
    """A connection that's kept, for hearing what happens in the house. Raises
    Trouble when there can't be one, or when it breaks."""
    signed = _ready()
    with _minding(), _wire(signed, None) as wire:
        now = wire.ask("get_config")
        if not isinstance(now, dict) or now.get("state") != "RUNNING":
            raise Away(STARTING)
        _away["since"] = 0.0
        yield wire


# ---- what's in the house ---------------------------------------------------------------------------------

def _rows(got, key: str) -> dict[str, dict]:
    return {r[key]: r for r in got if isinstance(r, dict) and isinstance(r.get(key), str)} if isinstance(got, list) else {}


def _ids(got) -> list[str]:
    return [x for x in got if isinstance(x, str)] if isinstance(got, (list, tuple)) else []


def _twins(devices: dict[str, dict]) -> dict[str, list[str]]:
    """The devices that are one thing, listed once for each program that knows it: they share a number."""
    by: dict = {}
    for i, d in devices.items():
        if d.get("parent_device_id"):
            continue                          # a part's numbers only mean something to its own program
        marks = [("was", d["composite_device_id"])] if isinstance(d.get("composite_device_id"), str) else []
        for key in ("connections", "identifiers"):
            got = d.get(key)
            marks += [(key, *map(str, m)) for m in (got if isinstance(got, list) else ()) if isinstance(m, (list, tuple))]
        for mark in marks:
            by.setdefault(mark, []).append(i)
    out: dict = {}
    for same in by.values():
        for i in same:
            out.setdefault(i, set()).update(x for x in same if x != i)
    return {i: sorted(x) for i, x in out.items() if x}


def read_lists(wait_s: float | None = None) -> dict:
    """What's in the house, from Home Assistant's own lists, read now and saved.
    What things are called and what they hang from, never how they are: that's
    only true when it's read."""
    signed, news = _ready(), _news["n"]
    with _minding(), _wire(signed, wait_s or LISTS_S) as wire:
        now = wire.ask("get_config")
        if not isinstance(now, dict) or now.get("state") != "RUNNING":
            raise Away(STARTING)
        states = _rows(wire.ask("get_states"), "entity_id")
        listed = _rows(wire.ask("config/entity_registry/list"), "entity_id")
        devices = _rows(wire.ask("config/device_registry/list"), "id")
        areas = _rows(wire.ask("config/area_registry/list"), "area_id")
        floors = _rows(wire.ask("config/floor_registry/list"), "floor_id")
        labels = _rows(wire.ask("config/label_registry/list"), "label_id")
    if not states or not listed:
        raise Away(AWAY)                      # half a list would call a camera's light an ordinary one
    things, twins = {}, _twins(devices)
    for eid in {*states, *listed}:
        row, about = listed.get(eid, {}), states.get(eid, {}).get("attributes")
        about = about if isinstance(about, dict) else {}
        things[eid] = {
            "name": clean_name(about.get("friendly_name") or row.get("name") or row.get("original_name") or eid.partition(".")[2]),
            "listed": bool(row), "platform": str(row.get("platform") or ""), "device": row.get("device_id") or "",
            "area": row.get("area_id") or "", "labels": _ids(row.get("labels")), "hidden": bool(row.get("hidden_by")),
            "disabled": bool(row.get("disabled_by")),
            "setting": bool(row.get("entity_category")), "kind": str(about.get("device_class") or ""),
            "group": bool({"entity_id", "lights", "is_hue_group", "is_deconz_group"} & set(about)),
            "members": _ids(about.get("entity_id"))}
    lists = {"things": things,
             "devices": {i: {"name": clean_name(d.get("name_by_user") or d.get("name")), "area": d.get("area_id") or "",
                             "via": d.get("via_device_id") or "", "part_of": d.get("parent_device_id") or "",
                             "twins": twins.get(i, []), "labels": _ids(d.get("labels"))} for i, d in devices.items()},
             "areas": {i: {"name": clean_name(a.get("name")), "floor": a.get("floor_id") or "", "labels": _ids(a.get("labels"))}
                       for i, a in areas.items()},
             "floors": {i: clean_name(f.get("name")) for i, f in floors.items()},
             "labels": {i: clean_name(x.get("name")) for i, x in labels.items()}, "unit": _unit(now)}
    if signed_in() != signed and (signed_in() is None or signed_in().address != signed.address):
        raise Away(AWAY)                      # disconnected, or another one, while it was being read
    with contextlib.suppress(OSError):
        json_state.write(_folder() / "lists.json", {"address": signed.address, "lists": lists})
    _house.update({"for": signed.address, "at": time.time(), "lists": lists, "stamp": _stamp()})
    if _news["n"] != news:                    # something changed while they were being read, so they count as old already
        _house.pop("at", None)
    return lists


def _stamp() -> int:
    try:
        return os.stat(_folder() / "lists.json").st_mtime_ns
    except OSError:
        return 0


def saved_lists() -> dict:
    """As they were last read from the Home Assistant that's connected, or {}."""
    signed = signed_in()
    if signed is None:
        return {}
    if _house.get("for") == signed.address and _house.get("lists") and _house.get("stamp") == _stamp():
        return _house["lists"]                # setup may have read them since, in a program of its own
    got = json_state.read(_folder() / "lists.json", {})
    ok = isinstance(got, dict) and got.get("address") == signed.address and isinstance(got.get("lists"), dict)
    lists = got["lists"] if ok else {}
    return lists if isinstance(lists.get("things"), dict) and all(isinstance(t, dict) for t in lists["things"].values()) else {}


def _lists_due(now: float) -> bool:
    signed = signed_in()
    at = _house.get("at")
    return signed is None or _house.get("for") != signed.address or at is None or not 0 <= now - at < LISTS_EVERY_S


def known_lists() -> dict:
    """The lists to go by when somebody asks for something: the ones read last.
    With none, they're read now, and if that can't be done, only how things are:
    that much is enough for what's plainly a lock, a light, a fan or a thermostat.
    Raises Trouble if nothing can be read at all."""
    lists = saved_lists()
    if lists:
        return lists
    signed = _ready()
    try:
        return read_lists(LISTS_NOW_S)
    except Refused:
        raise
    except Trouble:
        pass
    with _minding(), _Talk(signed.address, signed.fingerprint) as talk:
        _is_running(talk, signed)
        _status, got = _get(talk, signed, "/api/states")
    things = {}
    for eid, row in _rows(got, "entity_id").items():
        about = row.get("attributes") if isinstance(row.get("attributes"), dict) else {}
        things[eid] = {"name": clean_name(about.get("friendly_name") or eid.partition(".")[2]), "group": "entity_id" in about,
                       "members": _ids(about.get("entity_id"))}
    if not things:
        raise Away(AWAY)
    _house["bare"] = {"for": signed.address, "lists": {"things": things, "bare": True}}
    return _house["bare"]["lists"]


def everything() -> pd.Sorted:
    """What's in the house and what each thing is, by the lists as they are now
    and what the owner put back in."""
    lists, bare, signed = saved_lists(), _house.get("bare"), signed_in()
    if not lists and bare and signed and bare["for"] == signed.address:
        lists = bare["lists"]
    return pd.sort(lists, house_rules.back())


def plain_lights(lists: dict) -> dict[str, str]:
    """{which: its name}: every light that's plainly just that, to try one in setup."""
    return {t.id: t.name for t in pd.sort(lists).things.values()
            if t.kinds == {pd.LIGHT} and t.domain == "light" and t.alone and not t.members}


def speakers(lists: dict) -> dict[str, tuple[str, str]]:
    """{which: (its name, its room)}: what could be the speaker the owner picks.
    One that's part of a camera, an alarm, a siren or a lock isn't offered."""
    things, devices, areas = (lists.get(k) or {} for k in ("things", "devices", "areas"))
    family = pd._families(devices)
    guards = {family.get(t.get("device")) for eid, t in things.items() if eid.partition(".")[0] in ("camera", "alarm_control_panel", "siren", "lock")}
    out = {}
    for eid, t in things.items():
        if eid.startswith("media_player.") and pd.ID.fullmatch(eid) and not t.get("disabled") and not t.get("hidden") \
                and (not t.get("device") or family.get(t["device"]) not in guards):
            area = areas.get(t.get("area") or (devices.get(t.get("device")) or {}).get("area")) or {}
            out[eid] = str(t.get("name") or "a speaker"), str(area.get("name") or "")
    return out


def voices(lists: dict) -> dict[str, str]:
    """{which: its name}: the voices Home Assistant has, for that speaker to talk with."""
    return {eid: str(t.get("name") or eid.partition(".")[2]) for eid, t in (lists.get("things") or {}).items()
            if eid.startswith("tts.") and pd.ID.fullmatch(eid) and not t.get("disabled")}


def picked() -> tuple[str, str]:
    """(which light the owner tried in setup, its name), or ("", "")."""
    light = setting()["light"]
    return (light, plain_lights(saved_lists()).get(light) or "the light") if light else ("", "")


# ---- the one door out -------------------------------------------------------------------------------------

def fahrenheit(t: float, unit: str) -> float:
    return t * 9 / 5 + 32 if unit.endswith("C") else t


def in_unit(f: float, unit: str) -> float:
    return round((f - 32) * 5 / 9 * 2) / 2 if unit.endswith("C") else f


def _is_number(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _bad(action: str, given: dict) -> str:
    """Why these settings can't go with this action, or ""."""
    if action in ("on", "set"):
        level = given.get("level")
        ok = set(given) <= {"level"} and (level is None and action == "on" or isinstance(level, int) and not isinstance(level, bool)
                                          and (0 if action == "set" else 1) <= level <= 100)
        return "" if ok else "How bright, how fast or how far open goes from 1 to 100 percent."
    if action == "temperature":
        ok = set(given) in ({"temperature"}, {"low", "high"}) and all(_is_number(v) for v in given.values())
        return "" if ok and given.get("low", 0) <= given.get("high", 0) else "Say one temperature, or a low and a high."
    if action == "mode":
        return "" if set(given) == {"mode"} and given["mode"] in MODES else "That isn't something a thermostat can be set to."
    return "" if not given else NOT_THAT


def _why_not(who, action: str, things: list, given: dict, locked: bool, unit: str) -> str:
    """Why this isn't sent, or "". Asked again just before it goes."""
    if state() == OFF:
        return NOT_CONNECTED
    if action not in (*ACTIONS, "look") or not isinstance(things, list) or not 0 < len(things) <= MOST_THINGS:
        return NOT_THAT
    here = everything().things
    for thing in things:
        t = here.get(thing) if isinstance(thing, str) else None
        if t is None or t.members or action != "look" and t.domain not in ACTIONS[action]:
            return NOT_THAT
        if action == "set" and pd.BLIND not in t.kinds:
            return "Only a blind goes partway."
    bad = "" if action == "look" else _bad(action, given)
    if bad:
        return bad
    if who is AT_SETUP:
        return "" if action in ("on", "off", "look") and set(things) <= set(plain_lights(saved_lists())) else NOT_THAT
    why = lockdown.refused(who, "mcp__house__look" if action == "look" else "mcp__house__control")
    if why:
        return why
    for thing in things:
        got = house_rules.judge(who, here[thing].kinds, "arm" if action.startswith("arm_") else action, locked=locked)
        if not got.ok:
            return got.why
    return _too_far(who, given, locked, unit) if action == "temperature" else ""


def _too_far(who, given: dict, locked: bool, unit: str) -> str:
    far = house_rules.limits(who, locked=locked)
    if far is None:
        return "The owner hasn't said how low and how high the temperature may go from here."
    if far[0] > far[1]:
        return "By the owner's answers no temperature can be set from here at this moment."
    if all(in_unit(far[0], unit) <= t <= in_unit(far[1], unit) for t in given.values()):
        return ""
    return f"From here it goes between {in_unit(far[0], unit):g} and {in_unit(far[1], unit):g} degrees, by the owner's answer."


def _allowed(*asked) -> None:
    why = _why_not(*asked)
    if why:
        raise NotAllowed(why)


def _as_read(thing: str, name: str, got) -> Result:
    """One thing's state as this program passes it on: known words and numbers, never anything else it says."""
    domain, about = thing.partition(".")[0], got.get("attributes") if isinstance(got, dict) else None
    about = about if isinstance(about, dict) else {}
    now = got.get("state") if isinstance(got, dict) else None
    if now == "unavailable" or not isinstance(now, str):
        return Result(SILENT, name, thing=thing)
    if now not in STATES[domain]:
        return Result(DONE, name, thing=thing, code=bool(about.get("code_format")))
    level, raw = None, about.get({"light": "brightness", "fan": "percentage", "cover": "current_position"}.get(domain, ""))
    if _is_number(raw) and 0 <= raw <= 255 and (now == "on" or domain == "cover"):
        level = max(1, round(raw * 100 / 255)) if domain == "light" else min(100, round(raw))
    target, warm = (), None
    if domain == "climate":
        two = (about.get("target_temp_low"), about.get("target_temp_high"))
        target = two if all(map(_is_number, two)) else (about["temperature"],) if _is_number(about.get("temperature")) else ()
        warm = about.get("current_temperature") if _is_number(about.get("current_temperature")) else None
    return Result(DONE, name, now, level, thing, target, warm, bool(about.get("code_format")))


def _how_it_is(talk: _Talk, signed: SignedIn, thing: str, name: str) -> Result:
    status, got = _get(talk, signed, f"/api/states/{quote(thing)}")
    if status == 404:
        raise Trouble(f"Home Assistant doesn't have {name} any more.")
    return _as_read(thing, name, got if status == 200 else None)


def look(who, things: list[str], locked: bool = False) -> list[Result]:
    """How each of these is right now, read this moment."""
    return _through(who, "look", things, {}, locked)


def act(who, action: str, things: list[str], given: dict | None = None, locked: bool = False) -> list[Result]:
    """Does one thing to each of these, for the line that asked (`who`, or
    AT_SETUP). `given` is {"level"}, {"temperature"}, {"low", "high"} (in the
    home's own unit) or {"mode"}. `locked`: it was asked on a locked phone. What
    came of each comes back in the same order: DONE only when it was read back.
    Trouble if nothing was sent."""
    given = dict(given or {})
    try:
        got = _through(who, action, things, given, locked)
    except Trouble as e:
        _write_down(who, action, things, given, f"not sent: {type(e).__name__}" if type(e) is not Trouble else f"not sent: {e}")
        raise
    for one in got:
        _write_down(who, action, [one.thing], given, one.did)
    did = next((one for one in got if one.did == DONE), None)
    if did:
        with contextlib.suppress(OSError):
            json_state.write(_folder() / "worked.json", {"name": did.name, "when": f"{datetime.now():%B %-d}"})
    return got


def _write_down(who, action, things, given, came: str) -> None:
    """In the owner-only records: which device, what, whose line, and what came of it."""
    which = ", ".join(clean_name(str(t).replace("_", " ").replace(".", " "), 60) for t in things[:20]) if isinstance(things, list) else ""
    how = ", ".join(clean_name(v, 20) + (" percent" if k == "level" else "") for k, v in given.items() if v is not None)
    flight_recorder.record(None if who is AT_SETUP else who, f"house: {which} {action}" + (f" at {how}" if how else ""),
                           ("tried in setup, " if who is AT_SETUP else "") + came)


def _wait_s(domain: str, action: str) -> float:
    return LOCK_S if domain == "lock" else WAY_S if action in ("open", "close") else ACT_S


def _data(domain: str, given: dict) -> dict:
    """The settings as Home Assistant calls them. There's no such thing here as a code."""
    if "level" in given:
        return {LEVELS[domain]: given["level"]} if domain in LEVELS and given["level"] is not None else {}
    return {{"low": "target_temp_low", "high": "target_temp_high", "mode": "hvac_mode"}.get(k, k): v for k, v in given.items()}


def _through(who, action: str, things: list, given: dict, locked: bool) -> list[Result]:
    began = time.monotonic()
    signed = _ready()
    with _minding(), _Talk(signed.address, signed.fingerprint) as talk:
        meant = everything().things           # what they are now is what whoever asked was judged by
        unit = _is_running(talk, signed)
        signed = signed_in() or signed
        if _lists_due(time.time()) and not 0 <= time.time() - _house.get("tried", 0) < LISTS_REST_S:
            try:                              # it's been away, or it's a while since: what's there may have changed
                read_lists(LISTS_NOW_S)
            except Refused:
                raise
            except Trouble:                   # then the last ones count, and Keeper goes on trying
                _house["tried"] = time.time()
        asked = who, action, things, given, locked, unit
        _allowed(*asked)
        here = everything().things
        if any(t in meant and meant[t].kinds != here[t].kinds for t in things):
            raise NotAllowed(NOW_ELSE)
        if action == "look" and len(things) > 5:
            rows = _rows(_get(talk, signed, "/api/states")[1], "entity_id")
            return [_as_read(t, here[t].name, rows.get(t)) for t in things]
        was = {}
        for t in things:
            try:
                was[t] = _how_it_is(talk, signed, t, here[t].name)
            except Trouble as e:              # one that's gone doesn't keep the others from being done
                if len(things) == 1 or isinstance(e, (Away, Refused)):
                    raise
                was[t] = Result(SILENT, here[t].name, thing=t)
        if action == "look":
            return [was[t] for t in things]
        came = {t: r for t, r in ((t, _no_need(action, here[t], was[t])) for t in things) if r}
        lots: dict = {}                       # one request for all of a kind
        for t in dict.fromkeys(things):
            if t not in came:
                lots.setdefault(here[t].domain, []).append(t)
        lost = sent = False
        for domain, some in lots.items():
            if lost:                          # an earlier one got no answer, so the rest isn't sent after it
                came.update({t: Result(NOT_SENT, here[t].name, thing=t) for t in some})
                continue
            try:
                took = _send(talk, signed, asked, began, domain, ACTIONS[action][domain], {"entity_id": some, **_data(domain, given)},
                             _wait_s(domain, action))
            except Trouble:
                if not sent:
                    raise
                lost = True                   # some of it was sent, so what came of that is still told
                came.update({t: Result(NOT_SENT, here[t].name, thing=t) for t in some})
                continue
            sent = True
            if took is None:
                lost = True
                came.update({t: Result(CANT_TELL, here[t].name, thing=t) for t in some})
                continue
            until = time.monotonic() + (SETTLE_S if took else 0)
            for t in some:
                try:
                    came[t] = _read_back(talk, signed, here[t], action, given, took, until)
                except (Trouble, _Lost):
                    came[t] = Result(CANT_TELL, here[t].name, thing=t)
        return [came[t] for t in things]


def _no_need(action: str, thing: pd.Thing, was: Result) -> Result | None:
    """What came of it already, when nothing is to be sent; None to go ahead."""
    if was.did == SILENT:
        return was
    if action not in ("open", "close") or thing.kinds.isdisjoint(pd.WAYS):
        return None
    if was.now in _BECOMES[action]:
        return Result(ALREADY, was.name, was.now, was.level, thing.id)
    if was.now in _ON_ITS_WAY[action]:
        return Result(MOVING, was.name, was.now, was.level, thing.id)
    return None if was.now == ("closed" if action == "open" else "open") else Result(UNSURE, was.name, was.now, thing=thing.id)


def _send(talk: _Talk, signed: SignedIn, asked: tuple, began: float, domain: str, service: str, what: dict, wait_s: float) -> bool | None:
    """Whether Home Assistant took it, or None if that can't be told. Nowhere else is anything in the house worked."""
    access = _token(talk, signed)
    _allowed(*asked)                          # once more, as it goes
    now = signed_in()
    if now is None or (now.address, now.client) != (signed.address, signed.client):
        raise NotAllowed(NOT_CONNECTED)
    if time.monotonic() - began > LATE_S:
        raise Away(AWAY)
    try:
        if talk.http.sock is None:
            talk._open()                      # nothing has been sent yet if this can't
        return talk.ask("POST", f"/api/services/{domain}/{service}", access=access, data=what, wait_s=wait_s)[0] == 200
    except _Lost:                             # it may have got there or not, and it's never sent twice
        _went_away()
        return None


def speak(words: str) -> bool | None:
    """Has the speaker the owner picked say this: whether Home Assistant took
    it, or None if that can't be told. Only home_speaker.py calls it, and which
    speaker can't be said from outside. Never sent twice."""
    signed, began = _ready(), time.monotonic()
    with _minding(), _Talk(signed.address, signed.fingerprint) as talk:
        one = house_rules.read().speaker
        if not one or one["which"] not in speakers(saved_lists()):
            raise NotAllowed(NOT_THAT)
        _is_running(talk, signed)
        signed = signed_in() or signed
        status, got = _get(talk, signed, f"/api/states/{quote(one['which'])}")
        if status != 200 or not isinstance(got, dict) or got.get("state") in ("unavailable", None):
            raise Trouble(NO_SPEAKER)
        access, now = _token(talk, signed), signed_in()
        if state() != READY or now is None or (now.address, now.client) != (signed.address, signed.client) or house_rules.read().speaker != one:
            raise NotAllowed(NOT_CONNECTED)
        if time.monotonic() - began > LATE_S:
            raise Away(AWAY)
        try:
            if talk.http.sock is None:
                talk._open()
            return talk.ask("POST", "/api/services/tts/speak", access=access, wait_s=SPEAK_S, data={
                "entity_id": one["voice"], "media_player_entity_id": one["which"], "message": words, "cache": False})[0] == 200
        except _Lost:
            _went_away()
            return None


def _is_right(now: Result, action: str, given: dict) -> bool:
    if action in ("on", "off"):
        level = given.get("level")
        return now.now in _BECOMES[action] and (level is None or now.level is None or abs(now.level - level) <= 2)
    if action == "set":
        return now.level is not None and abs(now.level - given["level"]) <= 3
    if action == "temperature":
        want = tuple(given[k] for k in ("temperature", "low", "high") if k in given)
        return len(now.target) == len(want) and all(abs(a - b) <= 0.5 for a, b in zip(now.target, want))
    if action == "open" and now.level is not None and now.level < 95:
        return False                          # it calls itself open however little it is
    return now.now == given["mode"] if action == "mode" else now.now in _BECOMES[action]


def _read_back(talk: _Talk, signed: SignedIn, thing: pd.Thing, action: str, given: dict, took: bool, until: float) -> Result:
    while True:
        now = _how_it_is(talk, signed, thing.id, thing.name)
        if now.did == SILENT:
            return Result(CANT_TELL, thing.name, thing=thing.id)
        if _is_right(now, action, given):
            return now
        if time.monotonic() >= until:
            moving = took and (now.now in _ON_ITS_WAY.get(action, ()) or action == "set" and now.now in ("opening", "closing"))
            did = MOVING if moving else DIDNT if not took or now.now == "jammed" else CANT_TELL
            return dataclasses.replace(now, did=did)
        time.sleep(LOOK_AGAIN_S)


def worked() -> tuple[str, str]:
    """(what was last worked and read back, the day), or ("", "")."""
    got = json_state.read(_folder() / "worked.json", {})
    return (str(got.get("name") or "something"), str(got.get("when") or "")) if isinstance(got, dict) and got else ("", "")


# ---- keeping in touch ---------------------------------------------------------------------------------------

class Keeper:
    """Reads the lists again when they're due, and finds Home Assistant again
    after it's been away. Nothing it does works anything."""

    def __init__(self):
        self.wait = self.again = self.read = 0.0
        self.away = False                     # that's why it's waiting

    def once(self, now: float | None = None) -> None:
        now = time.time() if now is None else now
        if state() != READY:
            self.wait = self.again = 0.0
            return
        if self.away and not away_since():    # somebody else got through to it meanwhile
            self.wait = self.again = 0.0
            self.away = False
            log("[home] Home Assistant is answering again")
        if not _lists_due(now) or now < self.again or 0 <= now - self.read < CHANGED_EVERY_S:
            return
        was = away_since()
        try:
            read_lists()
            self.wait, self.again, self.read, self.away = 0.0, 0.0, now, False
            if was:
                log("[home] Home Assistant is answering again")
        except Trouble as e:
            self.wait = min(AGAIN_MOST_S, self.wait * 2 or AGAIN_S)
            self.again, self.away = now + self.wait, bool(away_since())
            if self.wait == AGAIN_S:
                log(f"[home] Home Assistant isn't answering ({type(e).__name__}); trying again by itself")

    async def run(self, stop: asyncio.Event, every_s: float = TICK_S) -> None:
        while not stop.is_set():
            try:
                await asyncio.to_thread(self.once)
            except Exception as e:
                log(f"[home] the link to Home Assistant wasn't looked at ({type(e).__name__})")
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(stop.wait(), every_s)
