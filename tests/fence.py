# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Keeps the tests away from anything real.

A test may change files only in the temporary folder, talk only to a server it
started itself, and start only Python or a stand-in program it made. Anything
else is refused before it happens, and the test fails even if the code it's
testing swallowed the refusal. So no test can reach the Keychain, a real phone, the
owner's notes, or a model run that costs something.

It works through Python's own audit hook, so it holds whatever the code under
test does in Python. Every Python a test starts loads it too (tests/_site);
one started in a way that would skip it is refused. It imports nothing from
this repo until it's in place: it runs before anything else does.
"""
import atexit
import fcntl
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SITE = os.path.join(HERE, "_site")
HITS = "ASSISTANT_TEST_HITS"                  # the file a refusal in a child is written to
TEMP = os.path.realpath(tempfile.gettempdir())
WRITES = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
# event: (which argument is the path, which is the folder it's relative to)
CHANGES = {"os.remove": ((0, 1),), "os.rmdir": ((0, 1),), "os.mkdir": ((0, 2),), "os.truncate": ((0, None),),
           "os.rename": ((0, 2), (1, 3)), "os.link": ((0, 2), (1, 3)), "os.symlink": ((1, 2),),
           "os.chmod": ((0, 2),), "os.chown": ((0, 3),), "os.utime": ((0, 3),), "shutil.rmtree": ((0, 1),),
           "os.setxattr": ((0, None),), "os.removexattr": ((0, None),), "sqlite3.connect": ((0, None),)}
# event: where the program, its words and its settings are
# These act on a link itself; the rest act on whatever it points at.
ON_THE_LINK = {"os.remove", "os.rmdir", "os.mkdir", "os.rename", "os.symlink", "shutil.rmtree"}
STARTS = {"subprocess.Popen": (0, 1, 3), "os.posix_spawn": (0, 1, 2), "os.exec": (0, 1, 2), "os.spawn": (1, 2, 3)}
F_GETPATH = 50                                # macOS: which file or folder an open number is
OWN_PORTS = range(49152, 65536)               # what macOS gives a test that asks for any free port
_hits = ""
_on = False


class Refused(PermissionError):
    """Code that expects a file or a program to fail sometimes takes this for that."""


def _refuse(what):
    with open(_hits, "a") as f:
        f.write(f"{what!r}\n")
    raise Refused(f"the tests never do this for real: {what}")


def _path_of(fd):
    return os.fsdecode(fcntl.fcntl(fd, F_GETPATH, b"\0" * 1024).split(b"\0", 1)[0])


def _temporary(path):
    path = os.path.realpath(os.fsdecode(path))
    return path == TEMP or path.startswith(TEMP + os.sep) or path in ("/dev/null", "/dev/tty")


def _change(event, args):
    for i, at in CHANGES[event]:
        path = args[i] if i < len(args) else None
        if path is None or path in (":memory:", b":memory:"):
            continue
        if isinstance(path, int):
            path = _path_of(path)
        folder = args[at] if at is not None and at < len(args) else None
        if isinstance(folder, int) and folder >= 0:
            path = os.path.join(_path_of(folder), os.fsdecode(path))
        if event == "os.mkdir" and os.path.isdir(path):
            continue                          # it's there already, so nothing changes
        if event in ON_THE_LINK:
            folder, name = os.path.split(os.path.abspath(os.fsdecode(path)))
            path = os.path.join(os.path.realpath(folder), name)
            if path.startswith(TEMP + os.sep):
                continue
        if not _temporary(path):
            _refuse(f"{event} on {os.fsdecode(path)}")


def _start(program, words, env):
    if isinstance(words, (str, bytes, os.PathLike)):
        words = [words]
    program, words = os.fsdecode(program), [os.fsdecode(w) for w in words]
    if os.sep in program and _temporary(program):
        return
    if os.path.realpath(program) != os.path.realpath(sys.executable):
        _refuse(f"starting {program}")
    rest = iter(words[1:])
    for w in rest:                            # -I, -E and -S skip the folder that loads this
        if not w.startswith("-") or w in ("-c", "-m", "-"):
            break
        if w in ("-X", "-W"):
            next(rest, None)
        elif not w.startswith(("--", "-X", "-W")) and set(w) & set("IES"):
            _refuse(f"a Python without these rules ({w})")
    env = {os.fsdecode(k): os.fsdecode(v) for k, v in (os.environ if env is None else env).items()}
    if SITE not in env.get("PYTHONPATH", "").split(os.pathsep) or not env.get(HITS):
        _refuse("a Python without these rules (its settings were wiped)")


def _network(event, args):
    """The assistant may really be running on this Mac, so this Mac isn't safe
    to talk to either: only a port of the kind a test gets by asking for one."""
    if event in ("socket.connect", "socket.sendto", "socket.sendmsg"):
        where = args[1]
        if where is None:                     # sending on a connection already checked
            return
        if isinstance(where, (str, bytes)):   # a socket file
            if _temporary(where):
                return
            _refuse(f"reaching {os.fsdecode(where)}")
        host, port = where[0], where[1]
    else:                                     # looking a name up
        host, port = args[0], None
    if isinstance(host, (bytes, bytearray)):
        host = bytes(host).decode(errors="replace")
    if host not in (None, "", "localhost", "127.0.0.1", "::1") or port is not None and port not in OWN_PORTS:
        _refuse(f"reaching {host} {port or ''}")


def _hook(event, args):
    if event == "open":
        path, mode, flags = args
        writing = isinstance(flags, int) and flags & WRITES or isinstance(mode, str) and set(mode) & set("wax+")
        if writing and not isinstance(path, int) and not _temporary(path):
            _refuse(f"writing to {os.fsdecode(path)}")
    elif event in CHANGES:
        _change(event, args)
    elif event in STARTS:
        program, words, env = STARTS[event]
        _start(args[program], args[words], args[env] if env < len(args) else None)
    elif event == "os.system":
        _refuse(f"a shell command ({os.fsdecode(args[0])[:40]})")
    elif event in ("socket.connect", "socket.sendto", "socket.sendmsg", "socket.getaddrinfo",
                   "socket.gethostbyname", "socket.gethostbyaddr"):
        _network(event, args)


def take():
    """What was refused since the last look, children's included."""
    with open(_hits, "r+") as f:
        found = f.read().splitlines()
        f.truncate(0)
    return found


def _run(real):
    def run(self, result=None):
        out = real(self, result)
        hits = take()
        if hits and result is not None:
            try:
                raise AssertionError("This test reached something real (refused):\n  " + "\n  ".join(hits))
            except AssertionError:
                result.addFailure(self, sys.exc_info())
        return out
    return run


def _at_the_end():
    """Anything refused after the last test looked: a clean-up, or a thread still going."""
    hits = take()
    if hits:
        print("\nSomething reached for something real (refused):\n  " + "\n  ".join(hits), file=sys.stderr, flush=True)
        os._exit(1)


def _no_wall_check():
    """Every saved household file would bring on a wall check, a second or so
    each. So nothing's shut here, but where the check itself is what's tried
    (tests/test_line_walls.py puts it back)."""
    global WALL_CHECK
    sys.path[:0] = [os.path.dirname(HERE)] if os.path.dirname(HERE) not in sys.path else []
    from assistant import line_walls_check
    WALL_CHECK = {name: getattr(line_walls_check, name) for name in ("closed", "look", "at_start")}
    line_walls_check.closed = lambda line, *items: False
    line_walls_check.look = lambda now=None: ""
    line_walls_check.at_start = lambda: None


WALL_CHECK = {}


def install(child=False):
    global _on, _hits
    if _on:
        return
    _on = True
    if not child:
        if any(m.startswith("assistant.") for m in sys.modules):
            sys.exit("The assistant's code was loaded before the fence, so it may be pointed at the real folder. "
                     "Put `from tests import fence` first.")
        fd, os.environ[HITS] = tempfile.mkstemp(prefix="refused-")
        os.close(fd)
        os.environ["ASSISTANT_HOME"] = os.path.join(tempfile.mkdtemp(prefix="assistant-"), "home")
        os.environ["PYTHONPATH"] = os.pathsep.join(
            [SITE, os.path.dirname(HERE)] + [p for p in [os.environ.get("PYTHONPATH")] if p])
        os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
        unittest.TestCase.run = _run(unittest.TestCase.run)
        atexit.register(_at_the_end)
    _hits = os.environ[HITS]
    sys.dont_write_bytecode = True
    sys.addaudithook(_hook)
    if not child:
        _no_wall_check()
