# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The phones' door: where the owner's iPhone, and anybody else's here, reaches the assistant.

It listens inside this Mac and nowhere else (127.0.0.1, written here, with no
setting for it). Tailscale's `serve` sits in front and carries the phone's
traffic (tailnet.py), so nothing opens on the home network. It's off until
setup's phone step switches it on, and off again whenever no phone is in and
none is being added (nobody_left).

What a request meets, in this order:

  1 inside the Mac    only `serve` and this Mac's own programs get this far.
                      /alive answers "yes" to those programs, and nothing more
  2 whose Tailscale   the login this Mac itself is signed in with, or the one
                      the phone it says it is was paired under, when that
                      phone is somebody else's. While the owner is adding
                      somebody else's phone, any login may ask that one thing
                      (/pair). Every other gets the same answer, which says
                      nothing. `serve` says whose it is, and throws away one a
                      caller made up
  3 never public      nothing that came through Funnel. And while Funnel is on
                      for our address the door is shut, and the owner is told
  4 our own name      asked for by the Mac's own name, and never by a browser
  5 a paired phone    signed with its key (devices.py), in the last five
                      minutes, with a number that hasn't been used. And with
                      the login that same phone was paired under: this Mac's
                      own on the owner's phone, never on anybody else's
  6 its own line      whose line it is comes from the phone's entry and
                      household.json, read fresh: never from the request. A
                      child's or a guest's isn't let in. And while the wall
                      check (line_walls_check.py) has somebody else's line
                      shut, only what's marked `shut` below answers on it
  7 what's listed     ROUTES, each with its size limit and the item on the
                      phone's menu it needs. Anything else, and anything
                      switched off, isn't there: the same answer for both
  8 limits            on time, size and how many at once
  9 a quiet log       which route and how it went: never an address, an id, a
                      login, or a word anybody said

What this doesn't stop: a program already running as the owner on this Mac can
read what the owner can, this door's files too. And somebody with another
account on the same Mac could take the port while the assistant is stopped,
and see or falsely answer what the phone sends then. They can't use the line
afterwards: no key ever crosses. They could also keep the door busy, so the
phone can't get in.

The door has threads of its own, so a slow phone never holds up the Mac's
voice. What the phone asks for beyond itself (phone_turns.py, phone_feed.py) is
handed in by the program (`Keeper(routes=...)`). Keeper runs beside the program's other loops: it opens and closes the
door as the setting says, puts `serve` in front, looks at both every minute,
and beats while the door is switched on (heartbeat.py). If something else has
the port, our address is taken down, so the phone's traffic doesn't go there,
and the owner is told.
"""
from __future__ import annotations

import asyncio
import contextlib
import errno
import hashlib
import http.client
import http.server
import json
import re
import socket
import socketserver
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Callable

from assistant import (
    alerts, apns, config, devices, handsfree, heartbeat, household, json_state, line_walls_check, packets, phone_pair, private_logs,
    setup_record, tailnet, wake_word)
from assistant.vlog import log

HERE = "127.0.0.1"
KB, MB = 1024, 1024 * 1024
SMALL = 64 * KB                               # an ordinary message
AT_ONCE = 32                                  # connections; any more are hung up on
BIG_AT_ONCE = 2                               # bodies bigger than SMALL, being read or worked on
HEADERS_S, SMALL_S, BIG_S = 10, 20, 120       # to send the headers, an ordinary body, and a big one
SEND_S = 30                                   # for a phone to take the next piece of an answer
OLD_S = 300                                   # a signature older than this, or as far ahead, is refused
SWEEP_S = 1.0
SAY_S = 60                                    # the same refusal is one line in the log in this long
LOOK_S, TAILSCALE_S = 5, 60                   # the Keeper: at the setting and the door, and at Tailscale
LOST_S = 300                                  # how long the door stays open while Tailscale can't be asked, and
                                              # how long the phone can't get in before the owner hears
BAD_MOST = 5                                  # bad signatures in a day, before the owner hears
FUNNEL = "Tailscale-Funnel-Request"
ADDRESS = "the phone's address"               # in setup_record's list
LOGIN = "Tailscale-User-Login"
NOT_PAIRED = {"error": "not paired"}
NOTHING = {"error": "nothing here"}
SHUT = 503, {"error": "not right now"}        # as any other time it can't be done (phone_turns.NOT_NOW)
PORT_TAG, STILL_UP, FUNNEL_TAG, SHUT_TAG = "phone-port", "phone-port-up", "phone-funnel", "phone-shut"
_ONCE = re.compile(r"[A-Za-z0-9_-]{22}")
_TIME = re.compile(r"\d{9,11}")
_SIZE = re.compile(r"\d{1,9}")


# ---- what the phone can ask for ----------------------------------------------------------------

@dataclass(frozen=True)
class Asked:
    """One request that got through."""
    phone: devices.Phone
    query: str
    body: bytes

    @property
    def line(self) -> str:
        return self.phone.line


@dataclass(frozen=True)
class Route:
    method: str
    path: str
    name: str                                 # what the log calls it
    do: Callable[[Asked], Any]                # gives a dict, (status, dict), or an iterator of bytes, sent as they come
    needs: str | None = None                  # the item on the phone's menu (household.PHONE_ITEMS)
    most: int = SMALL
    last: bool = False                        # it takes the phone off, which still hears how that went
    often: bool = False                       # asked all the time, so only what goes wrong is in the log
    shut: bool = False                        # still there while the wall check has the line shut: it sees to that itself, or
                                              # has nothing in it but what the phone brought


def _me(asked: Asked) -> dict:
    """What the app shows about itself."""
    return {"assistant": household.assistant_name(), "person": household.speaker(asked.line), "name": asked.phone.name,
            "menu": {item: household.may(asked.line, item) for item in wake_word.items()},
            **({"hands_free": wake_word.settings(asked.line)} if household.may(asked.line, handsfree.ITEM) else {}),
            **({"push": True} if apns.ready() else {})}      # so the app gives an address (phone_feed.py)


def _leave(asked: Asked) -> dict:
    """This phone takes itself off."""
    phone_pair.take_off(asked.phone.id, wait=False)
    return {"ok": True}


ROUTES = (
    Route("GET", "/me", "me", _me, shut=True),
    Route("POST", "/leave", "leave", _leave, last=True, shut=True),
)


# ---- the numbers used once --------------------------------------------------------------------------

class Once:
    """Each signed request's number, kept until its time is too old anyway: in a
    file too, so one can't be used again after a restart. If that file can't be
    read, nothing signed before now gets in."""

    def __init__(self, now: float | None = None):
        self._lock = threading.Lock()
        self._path = devices.folder() / "used.log"
        self._used: dict[str, int] = {}
        now = time.time() if now is None else now
        self._since = 0.0
        try:
            for row in self._path.read_text(encoding="ascii").splitlines():
                at, _, what = row.partition(" ")
                if at.isdecimal() and what:
                    self._used[what] = int(at)
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as e:
            log(f"[phone] the numbers used before couldn't be read ({type(e).__name__}), so nothing older gets in")
            self._since = now
        self._tidy(now)

    def _tidy(self, now: float) -> None:
        self._used = {k: at for k, at in self._used.items() if now - at <= OLD_S}
        private_logs.write(self._path, "".join(f"{at} {k}\n" for k, at in self._used.items()))
        self._tidied = now

    def take(self, device: str, once: str, at: int, now: float) -> bool:
        """False for one that's been used. Raises if it can't be written down."""
        what = hashlib.sha256(f"{device}|{once}".encode()).hexdigest()
        with self._lock:
            if what in self._used or at < self._since:
                return False
            if now - self._tidied > OLD_S:
                self._tidy(now)
            private_logs.append(self._path, f"{at} {what}")
            self._used[what] = at
        return True


# ---- telling the owner about a try at the door --------------------------------------------------------

def _tell(title: str, text: str, tag: str, security: bool = True) -> None:
    alerts.owner(title, text, security=security, tag=tag, only_at_the_mac=security,
                 packet=packets.make(text, origin="code", sender="the phone's door", source="the phone's door"))


class Tries:
    """Tries at the door that shouldn't happen. One alert a day for each kind."""
    TOLD = {"bad": ("Somebody tried the phone's door",
                    "Several requests to the phone's door today weren't signed by a phone that's paired here, so they "
                    "were refused. If you just set a phone up or took one off, that's probably why."),
            "login": ("A paired phone asked with another Tailscale login",
                      "A phone that's paired here asked with a different Tailscale login from the one it was paired "
                      "under, so it was refused. If you didn't change that, take the phone off at the Mac.")}

    def __init__(self):
        self._lock = threading.Lock()
        self._path = devices.folder() / "tries.json"

    def saw(self, kind: str, most: int) -> None:
        day = time.strftime("%Y-%m-%d")
        with self._lock:
            kept = json_state.read(self._path, {})
            kept = kept if isinstance(kept, dict) else {}
            was = kept.get(kind) if isinstance(kept.get(kind), dict) else {}
            n = was.get("n", 0) + 1 if was.get("day") == day and isinstance(was.get("n"), int) else 1
            if n > most:
                return                        # told already today, or it has been counted far enough
            with contextlib.suppress(OSError):
                json_state.write(self._path, {**kept, kind: {"day": day, "n": n}})
        if n == most:                         # not on this request's time
            threading.Thread(target=_tell, args=(*self.TOLD[kind], f"phone-{kind}"), daemon=True).start()


# ---- the walls that need nothing but the request ----------------------------------------------------------

def wall(headers, me: tailnet.Me, known: Callable[[str], bool] = lambda login: False) -> str:
    """Why this isn't somebody of ours asking for us by name, or "". `known`:
    whether a login that isn't the owner's may go on from here."""
    logins, hosts = headers.get_all(LOGIN) or [], headers.get_all("Host") or []
    if len(logins) != 1 or not logins[0].strip():
        return "no login"
    if logins[0].strip().lower() != me.login.lower() and not known(logins[0].strip()):
        return "another login"
    if headers.get(FUNNEL) is not None:
        return "public"
    if len(hosts) != 1 or re.sub(r":\d{1,5}$", "", hosts[0].strip().lower()) != me.name:
        return "another name"
    # A page's own requests say Origin; the pictures and links in one, and an address typed in, only the others.
    if any(k.lower() == "origin" or k.lower().startswith("sec-fetch-") for k in headers):
        return "a browser"
    return ""


# ---- the door itself --------------------------------------------------------------------------------------

class _Conn:
    """One connection: when it has to be done by, and whose it is."""

    def __init__(self, by: float):
        self.by: float | None = by
        self.phone = ""


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    block_on_close = False
    request_queue_size = 32
    allow_reuse_address = True                # its own last connections don't count as somebody else (open_door asks first)

    def __init__(self, port: int, me: tailnet.Me, routes=ROUTES):
        self.me, self.routes = me, {(r.method, r.path): r for r in routes}
        self.once, self.tries = Once(), Tries()
        self.big = threading.BoundedSemaphore(BIG_AT_ONCE)
        self.conns: dict[socket.socket, _Conn] = {}
        self.lock = threading.Lock()
        self.shut = threading.Event()
        self._said: dict[str, list] = {}      # what was refused: when that was last in the log, and how often since
        super().__init__((HERE, port), Handler)
        self._own = [threading.Thread(target=self.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True,
                                          name="phone-door"),
                         threading.Thread(target=self._sweep, daemon=True, name="phone-door-sweep")]
        for t in self._own:
            t.start()

    def server_bind(self):                    # without looking this Mac's own name up, which can take a while
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = HERE, self.server_address[1]

    def handle_error(self, request, client_address):
        pass                                  # a phone that went away; what breaks in a route is logged there

    def process_request(self, request, client_address):
        with self.lock:
            room = len(self.conns) < AT_ONCE and not self.shut.is_set()
            if room:
                self.conns[request] = _Conn(time.monotonic() + HEADERS_S)
        if not room:
            self.say("too many at once, so one was turned away")
            self.shutdown_request(request)
            return
        super().process_request(request, client_address)

    def shutdown_request(self, request):
        with self.lock:
            self.conns.pop(request, None)
        super().shutdown_request(request)

    def say(self, what: str) -> None:
        """A refusal, in the log once a minute with how many: so nobody can push
        what else is in it out by knocking."""
        now = time.monotonic()
        with self.lock:
            was = self._said.setdefault(what, [float("-inf"), 0])
            was[1] += 1
            if now - was[0] < SAY_S:
                return
            n, was[:] = was[1], [now, 0]
        log(f"[phone] {what}" + (f" ({n} times)" if n > 1 else ""))

    def running(self) -> bool:
        return all(t.is_alive() for t in self._own)

    def _sweep(self) -> None:
        """Hangs up on what's past its time, and on a phone that isn't one of
        ours any more, whatever it was in the middle of."""
        while not self.shut.wait(SWEEP_S):
            with self.lock:
                now = list(self.conns.items())
            phones = {c.phone for _, c in now if c.phone}
            gone = {p for p in phones if not devices.standing(p)[1]}
            for sock, c in now:
                if c.phone in gone or c.by is not None and time.monotonic() > c.by:
                    with contextlib.suppress(OSError):
                        sock.shutdown(socket.SHUT_RDWR)

    def close(self) -> None:
        """Shut, and whatever was under way with it."""
        self.shut.set()
        self.shutdown()
        self.server_close()
        with self.lock:
            left = list(self.conns)
        for sock in left:
            with contextlib.suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)


class _TooMuch(Exception):
    pass


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"             # so an answer can go in pieces; each connection still carries one request
    timeout = SEND_S
    server: Server
    doing = "something else"                  # what the log calls it, when it goes wrong on the way

    def log_message(self, *_):
        pass

    def version_string(self):
        return "assistant"

    def send_error(self, code, message=None, explain=None):
        self._answer(400 if code < 500 else 404, NOTHING)

    def _answer(self, status: int, what: Any) -> None:
        self.close_connection = True
        pieces = what if isinstance(what, Iterator) else None
        data = b"" if pieces else what.encode() if isinstance(what, str) else json.dumps(what, ensure_ascii=False).encode()
        self.send_response(status)
        for k, v in (("Content-Type", "application/octet-stream" if pieces else "text/plain" if isinstance(what, str)
                      else "application/json"), ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
                     ("Connection", "close"),
                     ("Transfer-Encoding", "chunked") if pieces else ("Content-Length", str(len(data)))):
            self.send_header(k, v)
        self.end_headers()
        if not pieces:
            self.wfile.write(data)
            return
        try:
            for piece in pieces:
                if piece:
                    self.wfile.write(b"%x\r\n%s\r\n" % (len(piece), piece))
                    self.wfile.flush()
            self.wfile.write(b"0\r\n\r\n")
        finally:
            if hasattr(pieces, "close"):
                pieces.close()                # whatever was making it stops

    def do_GET(self):
        self._go()

    do_POST = do_GET

    def _go(self) -> None:
        name = how = ""
        status = 0
        self.often = False
        try:
            name, how, status, what = self._through()
            self._answer(status, what)
        except (OSError, TimeoutError):
            how = "the phone went away"
        except _TooMuch:
            how = "too much"
            with contextlib.suppress(OSError):
                self._answer(413, {"error": "too much"})
        except Exception as e:
            how = f"went wrong ({type(e).__name__})"
            with contextlib.suppress(OSError):
                self._answer(500, {"error": "that went wrong here"})
        if name != "alive" and not (self.often and status == 200):
            said = f"{name or self.doing}: {how}"
            log(f"[phone] {said}") if status == 200 else self.server.say(said)

    # ---- the walls ---------------------------------------------------------------------------------

    def _through(self) -> tuple[str, str, int, Any]:
        """(what the log calls it, how it went, status, answer)."""
        me, where = self.server.me, self.path.partition("?")[0]
        if where == "/alive" and self.command == "GET" and not any(
                k.lower().startswith(("tailscale-", "x-forwarded-")) for k in self.headers):
            return "alive", "", 200, "yes"
        pairing = where == "/pair" and self.command == "POST"
        why = wall(self.headers, me, lambda login: pairing and phone_pair.for_somebody_else() or self._theirs(login))
        if why:
            if why == "another login":
                self._another_login()
            return "the door", f"refused, {why}", 403, NOTHING
        if pairing and phone_pair.window_open():
            return self._pair(me)
        route = self.server.routes.get((self.command, where))
        phone, theirs = devices.standing(self._one("X-Phone"))
        if phone is None:
            if self.headers.get("X-Phone") is not None:       # something only lost doesn't say it's a phone
                self.server.tries.saw("bad", BAD_MOST)
            return "the door", "refused, not a paired phone", 401, NOT_PAIRED
        most = route.most if route else SMALL
        with self.server.big if self._size() > SMALL else contextlib.nullcontext():
            body = self._body(most)
            why = self._unsigned(phone.key, phone.id, body)
            if why:
                return "the door", f"refused, {why}", 401, NOT_PAIRED
            login = self._one(LOGIN)
            owners, macs = phone.tier == household.OWNER, login.lower() == me.login.lower()
            if devices.login_mark(phone.id, login) != phone.login or owners != macs:
                self.server.tries.saw("login", 1)
                return "the door", "refused, paired under another login", 401, NOT_PAIRED
            phone, theirs = devices.standing(phone.id)        # again: the body may have been a while coming
            if phone is None or not theirs:
                return "the door", "refused, taken off or its line has changed", 401, NOT_PAIRED
            if phone_pair.not_theirs(household.load().people.get(phone.person)):
                return "the door", "refused, nobody who may have a phone", 401, NOT_PAIRED
            if route is None or route.needs and not household.may(phone.line, route.needs):
                return "something else", "not here", 404, NOTHING
            self._now(None, "" if route.last else phone.id)      # the wall check may have to run first
            if not route.shut and phone.tier != household.OWNER and line_walls_check.closed(phone.line):
                return route.name, "not now, the wall check has that line shut", *SHUT
            self._now(*((time.monotonic() + BIG_S, "") if route.last else (None, phone.id)))
            devices.saw(phone)
            self.doing, self.often = route.name, route.often
            got = route.do(Asked(phone, self.path.partition("?")[2], body))
        status, what = got if isinstance(got, tuple) else (200, got)
        return route.name, str(status), status, what

    def _pair(self, me: tailnet.Me) -> tuple[str, str, int, Any]:
        """The one thing a phone nobody has paired can ask. It's signed with the
        key it brings, so a phone can only bring its own."""
        body = self._body(SMALL)
        try:
            said = json_state.strict(body.decode("utf-8"))
            key, code, name = (said[k] for k in ("key", "code", "name"))
        except (ValueError, KeyError, TypeError, RecursionError):
            return "pair", "made no sense", 400, NOTHING
        pid = devices.id_of(key)
        if not pid or self._one("X-Phone") != pid or self._unsigned(key, pid, body):
            return "pair", "refused, not signed", 401, NOT_PAIRED
        got = phone_pair.asked(code, key, name, self._one(LOGIN), me.login)
        return "pair", got, 200, {"state": got, **({"assistant": household.assistant_name()} if got == phone_pair.IN else {})}

    def _one(self, header: str) -> str:
        """What this header says, if it's there once."""
        got = self.headers.get_all(header) or []
        return got[0].strip() if len(got) == 1 else ""

    def _unsigned(self, key: str, pid: str, body: bytes) -> str:
        """Why this isn't signed by that key, just now and for the first time, or ""."""
        at, once, now = self._one("X-Phone-Time"), self._one("X-Phone-Once"), time.time()
        if not _TIME.fullmatch(at) or not _ONCE.fullmatch(once) or not devices.signed(
                key, self._one("X-Phone-Signature"), devices.message(self.command, self.path, body, at, once)):
            self.server.tries.saw("bad", BAD_MOST)
            return "not signed by it"
        if abs(now - int(at)) > OLD_S:
            return "too old"
        return "" if self.server.once.take(pid, once, int(at), now) else "seen before"

    def _theirs(self, login: str) -> bool:
        """Whether it says it's somebody else's phone, and this is the login that phone was paired under. It still has to sign."""
        phone, _ = devices.standing(self._one("X-Phone"))
        return phone is not None and phone.tier != household.OWNER and devices.login_mark(phone.id, login) == phone.login

    def _another_login(self) -> None:
        """Refused either way. If a phone of ours signed it, the owner hears."""
        phone, _ = devices.standing(self._one("X-Phone"))
        if phone and self._size() <= SMALL:
            at, once = self._one("X-Phone-Time"), self._one("X-Phone-Once")
            if devices.signed(phone.key, self._one("X-Phone-Signature"),
                              devices.message(self.command, self.path, self._body(SMALL), at, once)):
                self.server.tries.saw("login", 1)

    # ---- the body --------------------------------------------------------------------------------------

    def _now(self, by: float | None, phone: str | None = None) -> None:
        """When it has to be done by, and whose it is: "" for nobody's, so a phone
        that's leaving still hears that it has."""
        with self.server.lock:
            c = self.server.conns.get(self.request)
            if c:
                c.by, c.phone = by, c.phone if phone is None else phone

    def _size(self) -> int:
        said = self.headers.get_all("Content-Length") or ["0"]
        if self.headers.get("Transfer-Encoding") is not None or len(said) != 1 or not _SIZE.fullmatch(said[0].strip()):
            raise _TooMuch
        return int(said[0])

    def _body(self, most: int) -> bytes:
        size = self._size()
        if size > most:
            raise _TooMuch
        self._now(time.monotonic() + (SMALL_S if size <= SMALL else BIG_S))
        body = self.rfile.read(size) if size else b""
        if len(body) != size:
            raise OSError("cut short")
        return body


# ---- opening it, and keeping it as it should be ----------------------------------------------------------

class Taken(Exception):
    """Something else has the port."""


def alive(port: int, timeout: float = 5) -> bool:
    """Whether the door on this port is working. One that hangs up is: it does
    that when it's full, and somebody filling it is no reason to restart."""
    ask = http.client.HTTPConnection(HERE, port, timeout=timeout)
    try:
        ask.connect()
    except OSError:
        return False
    try:
        ask.request("GET", "/alive")
        return ask.getresponse().read(10) == b"yes"
    except (ConnectionError, http.client.RemoteDisconnected):
        return True
    except (OSError, http.client.HTTPException):
        return False
    finally:
        ask.close()


def _somebody_has(port: int) -> bool:
    """macOS lets two programs have one port in some cases (one listening
    everywhere, one only here), so it's asked, not only tried."""
    try:
        socket.create_connection((HERE, port), timeout=2).close()
        return True
    except OSError:
        return False


def open_door(port: int, me: tailnet.Me, routes=ROUTES, tries: int = 3, sleep=time.sleep) -> Server:
    for left in reversed(range(tries)):       # the last start may only just be letting go of it
        if not _somebody_has(port):
            try:
                return Server(port, me, routes)
            except OSError as e:
                if e.errno != errno.EADDRINUSE:
                    raise
        if left:
            sleep(1)
    raise Taken


def _state_path():
    return devices.folder() / "door.json"


def state() -> dict:
    """{"open", "why", "name", "port"}: how the door was at the Keeper's last look."""
    got = json_state.read(_state_path(), {})
    return got if isinstance(got, dict) else {}


class Keeper:
    """Keeps the door as the setting says, for as long as the program runs."""

    def __init__(self, every_s: float = LOOK_S, routes=ROUTES):
        self.every_s, self.routes = every_s, routes
        self.server: Server | None = None
        self.why = ""
        self._asked_at = self._good_at = float("-inf")
        self._bad_at: float | None = None     # since when the phone hasn't been able to get in
        self._told: set[str] = set()
        self._stop = asyncio.Event()

    def stop(self) -> None:
        self._stop.set()

    async def run(self) -> None:
        try:
            while not self._stop.is_set():
                try:
                    await asyncio.to_thread(self.look)
                except Exception as e:
                    log(f"[phone] looking after the door went wrong this time ({type(e).__name__})")
                    await asyncio.to_thread(self._went_wrong, e)
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(self._stop.wait(), self.every_s)
        finally:
            await asyncio.to_thread(self._shut)

    def _shut(self) -> None:
        server, self.server = self.server, None
        if server:
            server.close()

    def _say(self, **now) -> None:
        if now != {k: v for k, v in state().items() if k != "at"}:
            json_state.write(_state_path(), {**now, "at": round(time.time())})

    def _went_wrong(self, e: Exception, now: float | None = None) -> None:
        """Said like any other reason it's shut. It still beats: starting the
        whole assistant again wouldn't mend it, and would cut everything off."""
        why = f"something went wrong in it ({type(e).__name__})"
        with contextlib.suppress(Exception):
            if config.load()["phone"]["on"]:
                self.why = why
                self._hear(time.monotonic() if now is None else now)
                heartbeat.beat(heartbeat.PHONE)
                self._say(open=self.server is not None, why=why, name="", port=0)

    def _hear(self, now: float) -> None:
        """The owner hears when the phone hasn't been able to get in for a while, once each time."""
        if not self.why:
            self._bad_at = None
            self._told.clear()
            return
        self._bad_at = now if self._bad_at is None else self._bad_at
        if now - self._bad_at > LOST_S and not self._told:
            self._once(SHUT_TAG, "The phone can't reach the assistant",
                       f"Your phone hasn't been able to reach the assistant for a while: {self.why}. It keeps trying by itself.",
                       security=False)

    def look(self, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        phone = config.load()["phone"]
        if phone["on"] and nobody_left():
            phone = config.load()["phone"]
        if not phone["on"]:
            self._off(phone)
            return
        port = phone["port"]
        if self.server and (self.server.server_port != port or not self.server.running()):
            self._shut()
        # At once when it isn't open and nothing was wrong at the last look; otherwise once a minute.
        if now - self._asked_at >= TAILSCALE_S or not self.server and not self.why:
            self._asked_at = now
            self._see_to_it(phone, now)
            self._hear(now)
        self._say(open=self.server is not None, why=self.why,
                  name=self.server.me.name if self.server else "", port=phone["address_port"] if self.server else 0)
        heartbeat.beat(heartbeat.PHONE)

    def _see_to_it(self, phone: dict, now: float) -> None:
        port, had, to = phone["port"], phone["address_port"], phone["address_to"] or phone["port"]
        try:
            me = tailnet.me()
            if had and tailnet.public(tailnet.carried(), had):
                self._shut()
                self.why = "Funnel is on for the phone's address, so anybody on the internet could reach it"
                self._once(FUNNEL_TAG, "The phone's door is shut",
                           "Tailscale's Funnel is on for the address the phone uses, which would let anybody on the internet "
                           "reach it, so the assistant shut the door. Switch Funnel off for it, and it opens again by itself.")
                return
            if self.server is None:
                self.server = open_door(port, me, self.routes)
            self.server.me = me
            if had and to != port:            # the door has moved: nothing may be carried to where it was
                tailnet.take_down(had, to)
            got = tailnet.put_up(port, me.name, had)
            if (got, port) != (had, phone["address_to"]):
                config.change(phone={"address_port": got, "address_to": port})
                phone["address_port"] = got
            self.why, self._good_at = "", now
        except Taken:
            self.why = "something else on this Mac has the port the phone's door uses"
            try:
                down = tailnet.take_down(had, to)
            except tailnet.Trouble:
                down = False
            if down:
                self._once(PORT_TAG, "The phone can't reach the assistant",
                           "Another program on this Mac has the port the phone's door uses, so the door stayed shut and the "
                           "phone's address was taken down. It's tried again every minute. If you don't know what that "
                           "program is, find out before you use the phone.")
            else:
                self._once(STILL_UP, "Don't use the phone with the assistant for now",
                           "Another program on this Mac has the port the phone's door uses, and the phone's address couldn't "
                           "be taken down, so what the phone sends may go to that program. It's tried again every minute. "
                           "Find out what the program is, or switch Tailscale off on this Mac.")
        except tailnet.Trouble as e:
            self.why = str(e)
            if now - self._good_at > LOST_S:  # nobody to check a login against
                self._shut()

    def _once(self, tag: str, title: str, text: str, security: bool = True) -> None:
        if tag not in self._told:
            self._told.add(tag)
            _tell(title, text, tag, security)

    def _off(self, phone: dict) -> None:
        was = bool(self.server) or _state_path().exists()
        self._shut()
        heartbeat.forget(heartbeat.PHONE)
        if was or phone["address_port"]:
            if phone["address_port"]:
                try:
                    if not tailnet.take_down(phone["address_port"], phone["address_to"] or phone["port"]):
                        return                # tried again at the next look
                except tailnet.Trouble as e:
                    if self.why != str(e):    # it can't be asked just now: said once, and tried again
                        self.why = str(e)
                        log(f"[phone] the phone's address couldn't be taken down yet: {e}")
                    return
                config.change(phone={"address_port": 0, "address_to": 0})
            _state_path().unlink(missing_ok=True)
        self.why, self._asked_at, self._bad_at = "", float("-inf"), None
        self._told.clear()


def switch(on: bool) -> None:
    """On is setup's phone step, and nothing else. Its first beat gives the door
    the usual time to open before the watch for dead lines judges it."""
    if on:
        heartbeat.beat(heartbeat.PHONE)
    config.change(phone={"on": bool(on)})
    if on:
        setup_record.note("elsewhere", ADDRESS, "Tailscale on this Mac carries your phone to the assistant (its serve setting). "
                          "Saying no in setup's phone step takes it down")
    else:
        setup_record.gone("elsewhere", ADDRESS)


def nobody_left() -> bool:
    """Switches the door off when it's on for nobody: no phone is in, and none is
    being added. That's after the last one came off, however it did; when setup
    was closed partway; and when settings came back from a backup, which leaves
    the phones out. Whether it did."""
    try:
        if not config.load()["phone"]["on"] or devices.every() or phone_pair.window_open():
            return False
        with phone_pair.adding(wait=False):   # so setup can't begin between looking and switching
            if devices.every():
                return False
            switch(False)
    except (devices.Damaged, phone_pair.CantPair, OSError):
        return False
    log("[phone] no phone is in, so the door was switched off")
    return True
