# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The globe on the Mac's own screen: God's Eye View, started when it's asked
for, held in one page here, and stopped when nobody has looked at it for an hour.

God's Eye View is somebody else's program (github.com/bilawalsidhu/gods-eye-view,
MIT). It isn't brought or changed by this one. The owner puts it on the Mac
themselves (docs/globe.md), and setup's globe step looks at it, tries it, and
switches this on. Nothing in its folder is ever written to from here.

It has to be exactly the version this was tested with (COMMIT), because the
steering (gev_steer.js) leans on parts inside it that move from one version to
the next. A folder is that version when the files in it make the same git tree
(TREE), which is worked out here, so it doesn't matter whether it was cloned or
downloaded, and git isn't needed.

One program of its own does it all (serve), apart from the assistant's:

  God's Eye View   its own server, started here as a child with
                   gev_vite.config.mjs: its own settings, the steering script
                   added to its page, and other websites and what costs money
                   by the use kept out. It's told which page may hold it
  the page         gev_globe_page.html, which holds the globe and passes on
                   what it's asked and what it answers
  the way in       globe_tool.py asks this server, and it asks the page

  GET  /         the page               GET  /events   what the page is sent
  POST /page     what the page answers  GET  /status   how it all is
  POST /seen     somebody's looking at the whole app, in its own tab
  POST /ask      steps for the globe (globe_tool.py)
  POST /world    a question about the world for God's Eye View's own tools
  POST /stop     put it all away

Only this Mac can reach either server, and web pages can't: a request has to
name this Mac, and one a browser made has to come from the page itself. That
doesn't stop a program already running on this Mac, in any account.

    python -m assistant.gev_globe open | stop | status
"""
from __future__ import annotations

import contextlib
import hashlib
import http.server
import itertools
import json
import os
import queue
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx

from assistant import config, credentials, json_state, private_logs, tomtom_key

COMMIT = "591f299d11f38a612629a274463196d57ae3862e"
TREE = "9c7662951151d7b949f99851571369687f018ea4"
FOLDER = "~/gods-eye-view"                    # where docs/globe.md puts it
# What it, npm or the owner may put in its folder: the names its own .gitignore has.
NOT_ITS_OWN = {".git", "node_modules", "dist", "screenshots", "qa-shots", "output", ".gev-logs", ".gev-cache", "qa-artifacts",
               ".gstack", "3d-models", ".DS_Store"}
NODES = "24.14 or a later 24, or any 26"      # what that version says it runs on
HERE = Path(__file__).resolve().parent
OURS = tuple(HERE / name for name in ("gev_globe.py", "gev_globe_page.html", "gev_steer.js", "gev_vite.config.mjs"))
TOMTOM = "globe-tomtom"                       # the saved secret: its own key, apart from traffic's (tomtom_key.py)
TILE = "https://api.tomtom.com/traffic/map/4/tile/flow/relative/10/292/391.pbf"      # what it asks TomTom for, over Washington, D.C.
IDLE_S = 3600
TRYING_S = 900
STARTS_IN_S = 90                              # the first time, it gets its own parts ready first
ANSWERS_IN_S = 30                             # and as long as its own steps say they take (takes)
MOST_S = 60
OPENS_IN_S = 20                               # a page that's been asked for, before another one is
MOST_ASKED, MOST_TOLD = 256 * 1024, 1024 * 1024
MOST_PAGES = 8
GONE = "no globe is open"                     # nobody's there to do it: another page can be opened, and asked
DOCS = "docs/globe.md says how."


def settings() -> dict:
    return config.load()["globe"]


def on() -> bool:
    return bool(settings()["on"])


def at(kept: str) -> Path:
    """The folder that's kept as this: "" is the usual one."""
    return Path(os.path.expanduser(kept or FOLDER))


def folder() -> Path:
    return at(settings()["folder"])


def page_url() -> str:
    return f"http://127.0.0.1:{settings()['port']}"


# ---- what the owner put here ---------------------------------------------------------------------------

def _its_own(name: str, at: str) -> bool:
    return not (name in NOT_ITS_OWN or name.endswith(".log") or name.startswith(".env") and name != ".env.example"
                or at in ("pinokio/ENVIRONMENT", "pinokio/.installed"))


def tree_of(at: Path, under: str = "") -> str:
    """The name git gives what's in this folder, by git's own way of making it."""
    def named(kind: str, data: bytes) -> bytes:
        return hashlib.sha1(f"{kind} {len(data)}\0".encode() + data, usedforsecurity=False).digest()
    rows = []
    for e in os.scandir(at):
        if not _its_own(e.name, under + e.name):
            continue
        if e.is_symlink():
            rows.append((e.name, b"120000", named("blob", os.fsencode(os.readlink(e.path)))))
        elif e.is_dir():
            inside = tree_of(Path(e.path), f"{under}{e.name}/")
            rows += [(e.name + "/", b"40000", bytes.fromhex(inside))] if inside else []
        elif e.is_file():
            rows.append((e.name, b"100755" if e.stat().st_mode & 0o100 else b"100644", named("blob", Path(e.path).read_bytes())))
    rows.sort(key=lambda r: os.fsencode(r[0]))
    return named("tree", b"".join(mode + b" " + os.fsencode(name.rstrip("/")) + b"\0" + sha for name, mode, sha in rows)).hex() if rows else ""


def _version(runs: str) -> str:
    try:
        return subprocess.run([runs, "--version"], capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def node() -> str:
    """The Node it runs on: the one setup found, or one that's here now. What's
    started with the Mac doesn't see all that a Terminal does, so setup keeps where it was."""
    there = [n for n in dict.fromkeys((shutil.which(settings()["node"] or "node"), shutil.which("node"),
                                       shutil.which("node", path=config.TOOLS_ARE_IN))) if n]
    return next((n for n in there if _fits(_version(n))), there[0] if there else "")


def _fits(version: str) -> bool:
    got = re.fullmatch(r"v?(\d+)\.(\d+)\.\d+\S*", version.strip())
    return bool(got) and (int(got[1]) == 26 or int(got[1]) == 24 and int(got[2]) >= 14)


def problem(where: Path | None = None) -> str:
    """Why the globe can't be started from this folder, in words for the owner, or ""."""
    at = where or folder()
    if not (at / "package.json").is_file():
        return f"God's Eye View isn't in {at}. {DOCS}"
    try:
        exact = tree_of(at) == TREE
    except OSError as e:
        return f"God's Eye View's folder can't be read ({type(e).__name__})."
    if not exact:
        return ("That isn't exactly the version of God's Eye View this was tested with, or something in its folder was changed. "
                f"The steering could break, so it stays off. {DOCS}")
    runs = node()
    if not runs:
        return f"Node isn't on this Mac, and God's Eye View runs on it. {DOCS}"
    if not _fits(version := _version(runs)):
        return f"This Mac's Node is {version.strip()[:20] or 'one that does not answer'}, and God's Eye View wants {NODES}. {DOCS}"
    try:
        wanted, has = (json.loads((at / f).read_text(encoding="utf-8"))["packages"] for f in ("package-lock.json", "node_modules/.package-lock.json"))
        same = all(has[k]["version"] == v["version"] for k, v in wanted.items() if k and k in has) and "node_modules/vite" in has
    except (OSError, ValueError, KeyError, TypeError):
        same = False
    if not same:
        return f"God's Eye View's own packages aren't in its folder, or aren't the ones it asks for: npm ci puts them there. {DOCS}"
    return ""


# ---- its own TomTom key --------------------------------------------------------------------------------------

def own_key() -> str:
    """The globe's TomTom key, or "": then its road traffic is made up."""
    try:
        return credentials.get(TOMTOM)
    except (OSError, ValueError):
        return ""


def key_problem(key: str) -> str:
    """What's wrong with this key, in words, or "" when it works. TomTom's own
    errors aren't passed on: the key is in the address."""
    try:
        r = httpx.get(TILE, params={"key": key}, timeout=15, follow_redirects=False)
    except httpx.HTTPError:
        return "TomTom couldn't be reached just now."
    if r.status_code == 200:
        return ""
    if wrong := tomtom_key.kind_of(r.status_code, r.text[:500]):
        return "TomTom says that key has asked for all it may for now." if wrong == tomtom_key.LIMIT else "TomTom turned that key down."
    return "TomTom didn't answer the way it should."


# ---- the server ------------------------------------------------------------------------------------------

def version() -> str:
    """Of what this server is made from, so one from before an update is changed for a new one."""
    return hashlib.sha256(b"".join(f.read_bytes() for f in OURS)).hexdigest()[:12]


def takes(steps: list[dict]) -> float:
    """How long these say they take, in seconds."""
    return sum(s.get("seconds", 1.5) for s in steps if s.get("do") in ("fly", "camera", "wait"))


class Globe:
    """What the server knows: the pages that are open, and who's waiting for an answer from one."""

    def __init__(self, port: int, app_port: int):
        self.port, self.app_port, self.version = port, app_port, version()
        self.used = time.monotonic()          # when anybody last did anything with it, or had it in view
        self.app_ready = False
        self.over = threading.Event()
        self._lock = threading.Lock()
        self._pages: dict[str, dict] = {}     # its number: {"to": what it's sent, "ready": whether its globe can be steered}
        self._waiting: dict[str, tuple[str, queue.Queue]] = {}      # what was asked: of which page, and where its answer goes
        self._n = itertools.count(1)

    @property
    def app(self) -> str:
        return f"http://127.0.0.1:{self.app_port}"

    def touch(self) -> None:
        self.used = time.monotonic()

    def status(self) -> dict:
        with self._lock:
            ready = [p["ready"] for p in self._pages.values()]
        return {"globe": self.version, "app": self.app_ready, "pages": len(ready), "ready": sum(ready)}

    def opened(self) -> tuple[str, queue.Queue] | None:
        with self._lock:
            if len(self._pages) >= MOST_PAGES or self.over.is_set():
                return None
            page, to = str(next(self._n)), queue.Queue()
            self._pages[page] = {"to": to, "ready": False}
        self.touch()
        return page, to

    def closed(self, page: str) -> None:
        with self._lock:
            self._pages.pop(page, None)
            left = [answer for asked, answer in self._waiting.values() if asked == page]
        for answer in left:
            answer.put({"error": GONE})

    def heard(self, told: dict) -> None:
        """What a page said: its globe is ready or loading again, it's in view, or an answer."""
        event, page = told.get("event"), str(told.get("page"))
        with self._lock:
            known = self._pages.get(page)
            if known is None:
                return
            if event in ("ready", "loading"):
                known["ready"] = event == "ready"
            asked, waiting = self._waiting.get(str(told.get("id")), ("", None)) if event == "answer" else ("", None)
        if event == "gone":
            return self.closed(page)
        self.touch()
        if waiting is not None and asked == page:
            waiting.put(told.get("answer"))

    def ask(self, what: dict, for_s: float = 0) -> dict:
        """Sends this to the globe, and waits for what it says. With several pages open, the newest one is asked."""
        self.touch()
        with self._lock:
            ready = [page for page, p in self._pages.items() if p["ready"]]
            if not ready:
                return {"error": GONE}
            n, answer, to = str(next(self._n)), queue.Queue(), self._pages[ready[-1]]["to"]
            self._waiting[n] = ready[-1], answer
        try:
            to.put({**what, "id": n})
            got = answer.get(timeout=ANSWERS_IN_S + for_s)
        except queue.Empty:
            return {"error": "the globe didn't answer"}
        finally:
            with self._lock:
                self._waiting.pop(n, None)
            self.touch()
        return got if isinstance(got, dict) else {"error": "the globe's answer made no sense"}

    def world(self, tool: str, given: dict) -> dict:
        """One of God's Eye View's own tools for assistants, which only look."""
        self.touch()
        try:
            r = httpx.post(f"{self.app}/mcp", timeout=ANSWERS_IN_S, trust_env=False, headers={"Accept": "application/json, text/event-stream"},
                           json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": given}})
            got = r.json()["result"]
            said = next((str(c.get("text") or "") for c in got.get("content") or [] if c.get("type") == "text"), "")     # what's after it is the data again
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
            return {"error": "God's Eye View didn't answer"}
        if got.get("isError"):
            return {"error": said or "God's Eye View couldn't say"}
        return {"data": got.get("structuredContent"), "said": said}

    def end(self) -> None:
        """Tells every page it's being put away."""
        self.over.set()
        with self._lock:
            pages = list(self._pages.values())
        for p in pages:
            p["to"].put({"type": "bye"})


class _Handler(http.server.BaseHTTPRequestHandler):
    timeout = 20
    server: "_Server"

    def log_message(self, *_):
        pass

    def _allowed(self) -> bool:
        """It named this Mac, and if a browser made it, it was the page itself or the owner opening it."""
        ours = {f"{host}:{self.server.globe.port}" for host in ("127.0.0.1", "localhost")}
        origin = self.headers.get("Origin")
        if self.headers.get("Host") in ours and origin in (None, *(f"http://{o}" for o in ours)) \
                and self.headers.get("Sec-Fetch-Site") in (None, "none", "same-origin"):
            return True
        self.close_connection = True
        self._reply(403, {"error": "only this Mac's own page"})
        return False

    def _send(self, code: int, data: bytes, kind: str, **more) -> None:
        self.send_response(code)
        for name, value in {"Content-Type": kind, "Content-Length": str(len(data)), "Cache-Control": "no-store",
                            "X-Content-Type-Options": "nosniff", "Referrer-Policy": "origin", **more}.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def _reply(self, code: int, said: dict) -> None:
        self._send(code, json.dumps(said).encode(), "application/json")

    def do_GET(self):
        if not self._allowed():
            return
        globe = self.server.globe
        if self.path == "/status":            # looking whether it's up isn't using it
            self._reply(200, globe.status())
        elif self.path == "/":
            globe.touch()
            page = (HERE / "gev_globe_page.html").read_text(encoding="utf-8").replace("__APP__", globe.app)
            self._send(200, page.encode(), "text/html; charset=utf-8", **{
                "Content-Security-Policy": f"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; "
                                           f"frame-src {globe.app}; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"})
        elif self.path == "/events":
            self._events(globe)
        else:
            self._reply(404, {"error": "nothing there"})

    def _events(self, globe: Globe) -> None:
        got = globe.opened()
        if not got:
            return self._reply(503, {"error": "no more pages"})
        page, to = got
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            said = {"type": "hello", "page": page}
            while True:
                self.wfile.write(f"data: {json.dumps(said)}\n\n".encode() if said else b": still here\n\n")
                self.wfile.flush()
                if said and said["type"] == "bye":
                    break
                try:
                    said = to.get(timeout=5)
                except queue.Empty:
                    said = None
        except OSError:                       # the page was closed
            pass
        finally:
            globe.closed(page)
            self.close_connection = True

    def do_POST(self):
        if not self._allowed():
            return
        globe = self.server.globe
        try:
            size = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            size = -1
        if self.headers.get_content_type() != "application/json" or not 0 < size <= (MOST_TOLD if self.path == "/page" else MOST_ASKED):
            self.close_connection = True
            return self._reply(400, {"error": "that isn't something it takes"})
        try:
            given = json_state.strict(self.rfile.read(size).decode("utf-8"))
        except (ValueError, RecursionError):
            given = None
        if not isinstance(given, dict):
            return self._reply(400, {"error": "that isn't something it takes"})
        if self.path == "/page":
            globe.heard(given)
            self._reply(200, {})
        elif self.path == "/seen":
            globe.touch()
            self._reply(200, {})
        elif self.path == "/ask":
            steps = given.get("steps") if isinstance(given.get("steps"), list) else []
            try:
                for_s = min(MOST_S, max(0.0, takes(steps)))
            except (AttributeError, TypeError):
                return self._reply(400, {"error": "that isn't something it takes"})
            self._reply(200, globe.ask({"type": "steer", "steps": steps}, for_s))
        elif self.path == "/world":
            self._reply(200, globe.world(str(given.get("tool")), given.get("given") or {}))
        elif self.path == "/stop":
            self._reply(200, {})
            globe.over.set()
        else:
            self._reply(404, {"error": "nothing there"})


class _Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, globe: Globe):
        self.globe = globe
        super().__init__(("127.0.0.1", globe.port), _Handler)

    def handle_error(self, *_):               # a page that went away in the middle
        pass


def _start_app(globe: Globe, at: Path) -> subprocess.Popen:
    """God's Eye View's own server. It gets nothing of this program's: only
    where tools are, and what it's told here. Its log starts over each time."""
    log = private_logs.owner_only(private_logs.HOME / "globe") / "gods-eye-view.log"
    env = {k: os.environ[k] for k in ("HOME", "USER", "TMPDIR", "LANG") if k in os.environ}
    page = f"http://127.0.0.1:{globe.port}"
    runs = node()
    env |= {"PATH": f"{os.path.dirname(runs)}:{config.TOOLS_ARE_IN}:/usr/bin:/bin:/usr/sbin:/sbin", "GLOBE_FOLDER": str(at), "GLOBE_PORT": str(globe.app_port),
            "GLOBE_PAGE": page, "GEV_EMBED_FRAME_ANCESTORS": page, "HOST": "127.0.0.1", "PORT": str(globe.app_port),
            "GEV_ALLOWED_HOSTS": ""}          # said here, so what's in its own settings file for these doesn't count
    if key := own_key():
        env["TOMTOM_API_KEY"] = key           # with none here, one in its own settings counts
    with open(os.open(log, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600), "w") as out:
        return subprocess.Popen([runs, str(at / "node_modules/vite/bin/vite.js"), "--config", str(HERE / "gev_vite.config.mjs"),
                                 "--configLoader", "native"],
                                cwd=at, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, start_new_session=True)


def _app_up(globe: Globe) -> bool:
    """It answers, and what answers is the one started here, with the steering in it."""
    try:
        r = httpx.get(f"{globe.app}/@fs{HERE / 'gev_steer.js'}", timeout=5, trust_env=False)
        return r.status_code == 200 and "javascript" in r.headers.get("content-type", "")
    except httpx.HTTPError:
        return False


def _end_app(app: subprocess.Popen) -> None:
    for how in (signal.SIGTERM, signal.SIGKILL):
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(app.pid, how)           # with whatever it started
        with contextlib.suppress(subprocess.TimeoutExpired):
            app.wait(8)
            return


class _Wanted:
    """Whether it may go on: it's switched on, or setup is trying it (start),
    which is for a while only, and over once it's been switched on."""

    def __init__(self):
        self.trying_until = time.monotonic() + TRYING_S if os.environ.get("GLOBE_TRY") == "1" else 0.0

    def __call__(self) -> bool:
        if on():
            self.trying_until = 0.0
            return True
        return time.monotonic() < self.trying_until


def serve(every_s: float = 5.0) -> int:
    """Runs until it's told to stop, God's Eye View stops or never comes up,
    the globe is switched off, or nobody has looked at it for an hour."""
    port = settings()["port"]
    globe = Globe(port, port + 1)
    try:
        server = _Server(globe)               # first, so a second one of these ends here
    except OSError:
        return 1
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: globe.over.set())
    app, wanted = None, _Wanted()
    try:
        app = _start_app(globe, folder())
        threading.Thread(target=server.serve_forever, daemon=True).start()
        late = time.monotonic() + STARTS_IN_S
        while not globe.over.is_set() and app.poll() is None and wanted():
            if not globe.app_ready:
                globe.app_ready = _app_up(globe)
                if not globe.app_ready and time.monotonic() > late:
                    break
            elif time.monotonic() - globe.used > IDLE_S:
                break
            globe.over.wait(every_s if globe.app_ready else 0.5)
    finally:
        globe.end()
        if app:
            _end_app(app)
        time.sleep(0.3)                       # the pages hear it before they're cut off
        server.server_close()
    return 0


# ---- from the rest of the program ---------------------------------------------------------------------------

class NotUp(Exception):
    """The globe can't be used now, and why, in words that can be said."""


def _call(method: str, path: str, given: dict | None = None, wait_s: float = 5) -> dict:
    try:
        got = httpx.request(method, page_url() + path, json=given, timeout=wait_s, trust_env=False).json()
    except (httpx.HTTPError, ValueError):
        got = None
    if not isinstance(got, dict):
        raise NotUp("The globe didn't answer.")
    return got


def status() -> dict | None:
    """How it is, or None when it isn't up."""
    try:
        got = _call("GET", "/status", wait_s=3)
    except NotUp:
        return None
    return got if got.get("globe") else None


def _taken(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) == 0


def start(trying: bool = False, sleep=time.sleep) -> None:
    """Has God's Eye View and its page's server up. NotUp if they don't come up,
    and then what was started is ended. Setup's `sleep` ends it too, by raising that."""
    started = None
    now = status()
    if now and now["globe"] != version():     # from before an update
        stop(sleep=sleep)
        now = None
    if not now:
        if wrong := problem():
            raise NotUp(wrong)
        port = settings()["port"]
        if taken := next((p for p in (port, port + 1) if _taken(p)), 0):
            raise NotUp(f"Another program on this Mac is using {taken}, which the globe needs. {DOCS}")
        sleep(0)
        started = subprocess.Popen([sys.executable, "-m", "assistant.gev_globe", "serve"], cwd=config.REPO, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                                   env={**os.environ, **({"GLOBE_TRY": "1"} if trying else {})})
    try:
        for n in range(STARTS_IN_S * 2):
            now = status()
            if now and now["app"]:
                return
            if not now and n > 20:            # it was up, or should have been by now
                break
            sleep(0.5)
        raise NotUp("God's Eye View didn't start. What it said is in gods-eye-view.log, in the globe folder of ~/.assistant.")
    except NotUp:
        if started:
            started.terminate()               # it ends God's Eye View on its way out
            with contextlib.suppress(subprocess.TimeoutExpired):
                started.wait(20)
        raise


def show(trying: bool = False, sleep=time.sleep) -> None:
    """Has a globe open on the Mac's screen, in the owner's own browser, and
    ready to be steered. One that's open already is used."""
    start(trying, sleep)
    opened = None
    for n in range(STARTS_IN_S * 2):
        now = status()
        if not now:
            break
        if now["ready"]:
            return
        if not now["pages"] and (opened is None or n - opened > OPENS_IN_S * 2):
            sleep(0)
            opened = n
            subprocess.run(["/usr/bin/open", page_url() + "/"], check=False, stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
        sleep(0.5)
    raise NotUp("The globe's page was opened in this Mac's browser, but the globe in it didn't get ready.")


def ask(steps: list[dict]) -> dict:
    """Has the open globe do these. The screen is woken: they want to see it."""
    with contextlib.suppress(OSError):
        subprocess.Popen(["/usr/bin/caffeinate", "-u", "-t", "5"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return _call("POST", "/ask", {"steps": steps}, ANSWERS_IN_S + takes(steps) + 10)


def world(tool: str, given: dict) -> dict:
    return _call("POST", "/world", {"tool": tool, "given": given}, ANSWERS_IN_S + 10)


def stop(sleep=time.sleep) -> bool:
    """Puts it away. Whether it's gone."""
    with contextlib.suppress(NotUp):
        _call("POST", "/stop", {"now": True})
    for _ in range(50):
        if not status():
            return True
        sleep(0.5)
    return False


def main(argv: list[str]) -> int:
    if argv == ["serve"]:
        return serve()
    if argv == ["status"]:
        print("The globe is up." if status() else "The globe isn't up. It starts when it's asked for." if on() else "The globe is switched off.")
        return 0
    if argv == ["stop"]:
        gone = stop()
        print("The globe is put away." if gone else "The globe is still up.")
        return 0 if gone else 1
    if argv == ["open"]:
        if not on():
            print("The globe is switched off. To switch it on: ./setup.sh open globe")
            return 1
        try:
            show()
        except NotUp as e:
            print(e)
            return 1
        print("The globe is open in this Mac's browser.")
        return 0
    print(__doc__.split("\n\n")[-1])
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
