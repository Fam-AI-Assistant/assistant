# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Backups, once a day: to a drive of the owner's, and to a private GitHub repository of theirs.

Both are off until the owner turns them on in setup, which makes the first one
right there.

  the drive   One locked file a day, in a folder on their drive: the notes, the
              settings, the household, the records and any change they made to
              the program. It's an ordinary Mac disk image with a password they
              picked, so it opens with a double click on any Mac, with or
              without this program. Two weeks are kept, and one a month for a
              year.
  GitHub      The notes, the settings, the household and those changes, as
              plain files. Text only: what can't be read through for passwords
              (pictures, PDFs) stays home, and so do conversations, reminders,
              records and logs. Each file is read through first, and one that
              seems to have a password or key in it isn't sent; the last clean
              one stays there. Before every send GitHub is asked whether the
              repository is still theirs, the same one, and private. Nothing
              is ever forced over what's there.

Neither ever has the saved keys and passwords (credentials.py): those belong in
the owner's password manager. What can be made or downloaded again isn't in
them either: the speech models, the orb, Python.

A backup counts once it has been opened again and is the same. The drive's is
opened each time and every file compared. GitHub's is asked each time for what
it has last, and once a month all of it is downloaded into a spare folder and
compared. Nothing is ever put back over what's in use: putting one back is the
owner's to do (docs/guide.md, "Backups, and getting it back").

The drive is known by a small file on it, never by where it's plugged in: a
folder under /Volumes with no drive behind it would be on this Mac's own disk.

    python -m assistant.backups          how they're doing, and what was kept off GitHub
    python -m assistant.backups now      make them now
"""
from __future__ import annotations

import asyncio
import contextlib
import errno
import fcntl
import hashlib
import json
import os
import re
import secrets as random
import shlex
import shutil
import stat
import subprocess
import sys
import threading
import time
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from assistant import config, credentials, heartbeat, json_state, private_logs, release_update, secret_shapes
from assistant.config import REPO
from assistant.vlog import log

DRIVE, GITHUB = "drive", "github"
SECRET = "backup-drive"                       # the drive's password, in credentials.py
# By full path: nothing earlier on the PATH stands in for them.
HDIUTIL, GIT, XCODE = "/usr/bin/hdiutil", "/usr/bin/git", "/usr/bin/xcode-select"
VOLUMES = Path("/Volumes")
SITE = "https://github.com/"
FOLDER, MARK = "Assistant Backups", "which-assistant.json"
KEEP_DAYS, KEEP_MONTHS = 14, 12
AT_HOUR = 3                                   # a day's backup is due from then on, whenever the Mac is awake
AGAIN_S = 3600                                # after one that didn't work
LATE_S = 3 * 86400                            # how old the last good one may get before the owner hears
COMPARE_S = 30 * 86400
TICK_S = 60
TOOL_WAIT_S, LONG_WAIT_S = 60, 3600
ROOM = 8 * 10 ** 9                            # what's left free on this Mac while one is made
TEXT_MOST, CHANGE_MOST = 2_000_000, 50_000_000
# The assistant's own folder: these are secrets, or can be made or downloaded again.
# So does what was only ever seen on this Mac (upkeep): on another one it wouldn't be true. And the paired phones: an
# older list put back would let in one that was taken off since, so after that each phone is paired again. And what the
# iPhone app is made from and with: it's made again. Its id is in app.json, which is kept. And what a wake name is made
# from; the one that was made is in "wake", which is kept. And what's in their house (home), which is read again. And
# everything about the family map (location): the people on it were told it's in no backup.
NOT_KEPT = {"secrets", "models", "orb", "backups", "obsidian", "hearing", "upkeep", "phone", "app", "wake-making",
            "home", "location"}
CLUTTER = {".DS_Store", ".Trash", ".Spotlight-V100", ".fseventsd", "__pycache__"}
TO_GITHUB = ("settings.json", "household.json", "choices.json", "setup.json", "added.json", "app.json")
NOTES, OWN, CHANGES = "Notes", "Settings and records", "Changes to the program"
_OURS = re.compile(r"Backup (\d{4}-\d\d)-(\d\d) (\d{4})\.dmg")
NAME = re.compile(r"(?!\.+$)[A-Za-z0-9._-]{1,80}")
NO_GIT, NO_GH, NOT_IN = "no git", "no gh", "not signed in"

READ_ME = """This is a backup of an assistant, made by the assistant itself.

"{notes}" is its memory: ordinary text files, which open in Obsidian or any
editor. "{own}" is how it was set up{records}. "{changes}", if it's
here, has the program's files that weren't as they came.

No passwords or keys are in it. Those are in your password manager.

To get it back on a Mac: install the assistant, stop it, copy the notes folder
into your home folder and what's in "{own}" into the .assistant
folder there, then go through ./setup.sh again. Your own Claude Code can do it
with you: show it this file.
"""


class Failed(Exception):
    """Why there's no backup, in words for the owner. `urgent`: they should hear now, not in a few days."""

    def __init__(self, why: str, urgent: bool = False):
        super().__init__(why)
        self.urgent = urgent


class NotThere(Failed):
    """GitHub has nothing by that name, or not for whoever is signed in."""


class Interrupted(Exception):
    """The program is stopping."""


_stopping = threading.Event()


# ---- what's known of each ---------------------------------------------------------------------------

def _folder() -> Path:
    return private_logs.HOME / "backups"


def _work() -> Path:
    return _folder() / "work"


def settings(cfg: dict | None = None) -> dict:
    return (cfg if cfg is not None else config.load())["backups"]


def _state() -> dict:
    got = json_state.read(_folder() / "state.json", {})
    return got if isinstance(got, dict) else {}


def known(kind: str) -> dict:
    """{"of", "good_at", "tried_at", "why", "urgent", "files", "bytes", "compared_at", "held", "shut", "missed", "by"}, as
    far as they go. `of`: which drive or repository all that is about."""
    got = _state().get(kind)
    return got if isinstance(got, dict) else {}


def _of(where: dict):
    return where.get("id") or where.get("number")


def _before(kind: str, where: dict) -> dict:
    """What's known of the one that goes there: nothing, if the last ones went somewhere else."""
    got = known(kind)
    return got if got.get("of") == _of(where) else {}


def _keep(kind: str, got: dict) -> None:
    json_state.write(_folder() / "state.json", {**_state(), kind: got})


def _didnt(kind: str, where: dict, why: str, urgent: bool, **more) -> None:
    """It wasn't made. Something urgent stays said until one works: a drive
    that's out, or no internet for an hour, doesn't make it better."""
    before = _before(kind, where)
    if before.get("urgent") and not urgent:
        why, urgent = before.get("why"), True
    got = {**before, "of": _of(where), **more, "why": why, "urgent": urgent}
    if got != known(kind):
        with contextlib.suppress(OSError):
            _keep(kind, got)


def ours(kind: str) -> list:
    """The folders on drives (their ids) or repositories (their numbers) that this assistant made or took for its own."""
    got = _state().get("ours")
    got = got.get(kind) if isinstance(got, dict) else None
    return got if isinstance(got, list) else []


def _is_ours(kind: str, one) -> None:
    """Written down before anything goes there, so a first try that fails can be made again in the same place."""
    if one not in ours(kind):
        json_state.write(_folder() / "state.json", {**_state(), "ours": {
            k: [*ours(k), *([one] if k == kind else [])] for k in (DRIVE, GITHUB)}})


def _at(got: dict, what: str) -> float:
    value = got.get(what)
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


@contextlib.contextmanager
def _alone(wait: bool):
    """One backup at a time, whoever makes it. Gives False if there's one going and `wait` is off."""
    private_logs.owner_only(_folder())
    with open(os.open(_folder() / "lock", os.O_RDWR | os.O_CREAT, 0o600), "w") as f:
        while True:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if not wait:
                    yield False
                    return
                time.sleep(0.5)
        yield True


# ---- running a tool ------------------------------------------------------------------------------------

def _run(args: list, words: str | None = None, wait_s: float = TOOL_WAIT_S, env: dict | None = None,
         at: Path | None = None) -> subprocess.CompletedProcess:
    """`words` go in on standard input: a command's own words can be seen by
    every program on the Mac. Ended when the program stops."""
    args = [str(a) for a in args]
    try:
        p = subprocess.Popen(args, stdin=subprocess.DEVNULL if words is None else subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, env=env, cwd=at)
    except OSError as e:
        raise Failed(f"{Path(args[0]).name} couldn't be started ({type(e).__name__})") from None
    given, end = None if words is None else words.encode(), time.monotonic() + wait_s
    while True:
        try:
            out, err = p.communicate(given, timeout=0.5)
            return subprocess.CompletedProcess(args, p.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace"))
        except subprocess.TimeoutExpired:
            given = None                      # it's all been handed over, or still is being
            if _stopping.is_set() or time.monotonic() > end:
                p.kill()
                p.communicate()
                if _stopping.is_set():
                    raise Interrupted from None
                raise Failed(f"{Path(args[0]).name} took too long") from None


# ---- gathering what goes in --------------------------------------------------------------------------------

@dataclass
class Gathered:
    """`sums`: {name: checksum, or where a link points}. `missed`: how many
    couldn't be read. `held`: the names of those that seem to have a password
    in them. `shut`: the folders that couldn't be looked into."""
    sums: dict
    size: int = 0
    missed: int = 0
    held: tuple = ()
    shut: tuple = ()


def _name(path: str) -> str:
    """One spelling for a name with accents: a disk may keep it in another."""
    return unicodedata.normalize("NFC", path)


def _walk(root: Path, skip=lambda rel: False, lost: list | None = None):
    """(name inside, whole path) of every file and link, never following one.
    Without the "._" files a Mac puts beside others on some drives: a disk image leaves those out by itself.
    A folder that can't be looked into goes in `lost`; without one, it raises."""
    def trouble(e):
        if isinstance(e, FileNotFoundError):
            return
        if lost is None:
            raise e
        lost.append(e)
    for at, folders, files in os.walk(root, onerror=trouble):
        inside = Path(at).relative_to(root)
        links = [d for d in folders if os.path.islink(os.path.join(at, d))]
        folders[:] = sorted(d for d in folders if d not in CLUTTER and d not in links and not skip(inside / d))
        for name in sorted(files + links):
            if name not in CLUTTER and not name.startswith("._") and not skip(inside / name):
                yield (inside / name).as_posix(), Path(at) / name


def _read(path: Path):
    """The file, open, or None for one that isn't a plain file."""
    f = os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb")
    if stat.S_ISREG(os.fstat(f.fileno()).st_mode):
        return f
    f.close()
    return None


def _copy(path: Path, to: Path) -> tuple[str, int] | None:
    """(checksum of what was copied, its size); None for something that isn't a file."""
    f = _read(path)
    if f is None:
        return None
    total, size = hashlib.sha256(), 0
    to.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with f, open(os.open(to, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as out:
        while block := f.read(1 << 20):
            if _stopping.is_set():
                raise Interrupted
            total.update(block)
            out.write(block)
            size += len(block)
    return total.hexdigest(), size


def _sums(root: Path, but: str = "") -> dict:
    """What's in a folder now, to compare."""
    out = {}
    for rel, path in _walk(root, lambda r: bool(but) and r.parts[0] == but):
        if path.is_symlink():
            out[_name(rel)] = "to " + os.readlink(path)
        else:
            with open(path, "rb") as f:
                out[_name(rel)] = hashlib.file_digest(f, "sha256").hexdigest()
        if _stopping.is_set():
            raise Interrupted
    return out


def _git_env() -> dict:
    """Git with none of the owner's own settings, which could sign, run a
    program or send it somewhere else, and that never stops to ask."""
    return {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(Path.home()), "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "/usr/bin/false", "LC_ALL": "C"}


def _any_case(sums: dict) -> dict:
    """On a Mac's disk git goes on calling a file what it was called first, whatever its capitals are now."""
    return {name.casefold(): total for name, total in sums.items()}


def program_changes() -> list[str]:
    """The program's files that aren't as they came: changed ones, and any that were added."""
    if (REPO / release_update.LIST).exists():
        was = release_update.installed()
        came = {n.casefold() for n in was["files"]} | {release_update.LIST}
        added = [rel for rel, _ in _walk(REPO, lambda r: r.parts[0] in release_update.NOT_OURS or r.name.startswith("."))
                 if rel.casefold() not in came]
        return sorted({*release_update.changed(was), *added})

    def git(*words) -> list[str] | None:
        got = _run([GIT, "-C", REPO, *words], env=_git_env())
        return [n for n in got.stdout.split("\0") if n] if got.returncode == 0 else None
    changed = git("diff", "--name-only", "-z", "@{upstream}")
    changed = git("diff", "--name-only", "-z", "HEAD") if changed is None else changed
    new = git("ls-files", "--others", "--exclude-standard", "-z")
    if changed is None or new is None:
        raise Failed("which of the program's files were changed couldn't be looked up")
    return sorted({*changed, *new})


def _sources(names: tuple[str, ...] | None = None):
    """(name in the backup, path) of everything there is to keep, and (name,
    None) for what's there but can't be looked into. `names`: only these of the
    assistant's own folder, and nothing hidden."""
    notes, home = Path(os.path.realpath(config.load()["agent_dir"])), Path(os.path.realpath(private_logs.HOME))
    if not notes.is_dir():
        raise Failed("the notes folder isn't there")

    def hidden(rel: Path) -> bool:
        return names is not None and rel.name.startswith(".")

    def not_kept(rel: Path) -> bool:
        return (rel.parts[0] in NOT_KEPT or rel.name.startswith(".") or rel.name.endswith(".lock")
                or names is not None and rel.as_posix() not in names)
    for root, called, skip in ((notes, NOTES, hidden), (home, OWN, not_kept)):
        lost, some = [], False
        for rel, path in _walk(root, skip, lost):
            some = True
            yield f"{called}/{rel}", path
        shut = [Path(e.filename or root) for e in lost]
        if root in shut:                      # one with none of the notes in it would push out the ones that have them
            raise Failed(f"{'the notes folder' if called == NOTES else 'its own folder'} can't be looked into")
        if called == NOTES and not some:
            raise Failed("there's nothing in the notes folder that can be read")
        for at in shut:
            yield f"{called}/{at.relative_to(root).as_posix()}", None
    try:
        changes = program_changes()
    except (Failed, OSError, ValueError, release_update.Stopped) as e:      # the notes still have to be kept
        log(f"[backups] the program's changes couldn't be looked up ({type(e).__name__})")
        yield CHANGES, None
        return
    for rel in changes:
        path = REPO / rel
        with contextlib.suppress(OSError):
            if path.is_file() and not path.is_symlink() and path.stat().st_size <= CHANGE_MOST:
                yield f"{CHANGES}/{rel}", path


def _read_me(records: str) -> str:
    return READ_ME.format(notes=NOTES, own=OWN, changes=CHANGES, records=records)


def _everything(to: Path) -> Gathered:
    """All of it, copied into `to`."""
    got = Gathered({})
    free = shutil.disk_usage(private_logs.HOME).free
    for rel, path in _sources():
        if path is None:
            got.missed += rel == CHANGES
            got.shut += () if rel == CHANGES else (rel,)
            continue
        try:
            if path.is_symlink():
                where = os.readlink(path)
                (to / rel).parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                os.symlink(where, to / rel)
                got.sums[_name(rel)] = "to " + where
                continue
            if free - 2 * (got.size + path.stat().st_size) < ROOM:      # the copy, and the locked file made from it
                raise Failed("there isn't enough free space on this Mac to make it")
            made = _copy(path, to / rel)
        except FileNotFoundError:             # it went between looking and reading
            continue
        except OSError as e:
            if e.errno == errno.ENOSPC:
                raise Failed("there isn't enough free space on this Mac to make it") from None
            got.missed += 1
            (to / rel).unlink(missing_ok=True)
            continue
        if made:
            got.sums[_name(rel)], got.size = made[0], got.size + made[1]
    readme = _read_me(", who's in the household, reminders, conversations and logs")
    private_logs.write(to / "Read me first.txt", readme)
    got.sums["Read me first.txt"] = hashlib.sha256(readme.encode()).hexdigest()
    return got


def _saved_secrets() -> list[str]:
    """What's saved in credentials.py, to be sure none of it is in a file that's sent."""
    out = []
    folder = private_logs.HOME / "secrets"
    for f in folder.iterdir() if folder.is_dir() else ():
        value = f.read_text(encoding="utf-8").strip() if f.is_file() else ""
        out += [value] if len(value) >= 6 else []
    return out


def _text_into(tree: Path) -> Gathered:
    """What goes to GitHub, brought up to date in `tree`: files that are gone
    here go there too, and one with a password in it, or that can't be read just now, stays as it last was."""
    got, held, theirs = Gathered({}), [], _saved_secrets()
    want, stays = set(), []

    def put(rel: str, data: bytes) -> None:
        path = tree / rel
        for at in (tree / up for up in Path(rel).parents if up.name):
            if at.is_symlink() or at.is_file():      # it was a file, and is a folder now
                at.unlink()
        if path.is_symlink():
            path.unlink()
        elif path.is_dir():                   # and the other way round
            shutil.rmtree(path)
        if not path.is_file() or path.read_bytes() != data:
            private_logs.write_bytes(path, data)
        want.add(_name(rel))
        got.size += len(data)
    for rel, path in _sources(TO_GITHUB):
        if path is None:
            stays.append(rel)
            got.missed += rel == CHANGES
            got.shut += () if rel == CHANGES else (rel,)
            continue
        try:
            f = None if path.is_symlink() or path.stat().st_size > TEXT_MOST else _read(path)
            if f is None:
                got.missed += 1
                continue
            with f:
                data = f.read(TEXT_MOST + 1)
            text = data.decode("utf-8")
        except FileNotFoundError:
            continue
        except (OSError, UnicodeDecodeError) as e:
            got.missed += 1
            stays += [rel] if isinstance(e, OSError) else []
            continue
        if "\0" in text or len(data) > TEXT_MOST:
            got.missed += 1
            continue
        looks = secret_shapes.surely if rel.startswith(CHANGES + "/") else secret_shapes.in_a_note      # code is full of "token="
        if looks(f"{rel}\n{text}") or any(s in text or s in rel for s in theirs):
            held.append(rel)
            if (tree / rel).is_file():
                want.add(_name(rel))
            continue
        put(rel, data)
    put("README.md", _read_me(" and who's in the household").encode())
    cases, stays = {w.casefold(): w for w in want}, tuple(_name(s).casefold() + "/" for s in stays)
    for rel, path in list(_walk(tree, lambda r: r.parts[0] == ".git")):
        if _name(rel) not in want and not f"{_name(rel).casefold()}/".startswith(stays):
            now = cases.get(_name(rel).casefold())
            if now:                           # the same file on a Mac, with another capital letter now
                path.rename(path.with_name(Path(now).name))
            else:
                path.unlink()
    for at, folders, files in os.walk(tree, topdown=False):
        if not folders and not files and Path(at) != tree and ".git" not in Path(at).relative_to(tree).parts:
            with contextlib.suppress(OSError):
                os.rmdir(at)
    got.sums, got.held = _sums(tree, but=".git"), tuple(held)
    return got


# ---- the drive ------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Drive:
    path: Path
    name: str
    free: int


def drives() -> list[Drive]:
    """What's plugged in that could take a backup: not this Mac's own disk, and nothing that can't be written to."""
    out, own = [], {os.stat("/").st_dev, os.stat(Path.home()).st_dev}
    with contextlib.suppress(OSError):
        for path in sorted(VOLUMES.iterdir()):
            with contextlib.suppress(OSError):
                room = os.statvfs(path)
                if (path.name.startswith((".", "com.apple.")) or path.is_symlink() or os.stat(path).st_dev in own
                        or room.f_flag & os.ST_RDONLY):
                    continue
                out.append(Drive(path, path.name, room.f_bavail * room.f_frsize))
    return out


def _marked(folder: Path) -> str:
    got = json_state.read(folder / MARK, {})
    return got["id"] if isinstance(got, dict) and isinstance(got.get("id"), str) else ""


def _cant_use(drive: str, e: OSError) -> Failed:
    if isinstance(e, PermissionError):
        return Failed(f"macOS doesn't let the assistant use {drive}. In System Settings, Privacy & Security, Files & Folders, turn "
                      "on Removable Volumes for it. (A Time Machine drive can't be used: macOS keeps those to itself.)")
    if e.errno == errno.ENOSPC:
        return Failed(f"there's no room left on {drive}")
    return Failed(f"{drive} couldn't be used ({type(e).__name__})")


def claim(drive: Drive, mine: str = "") -> str:
    """Makes the assistant's folder on that drive, or finds the one it has there
    (`mine`, or one from before), and gives its id. Another assistant's backups
    are left alone: this one gets a folder beside them."""
    try:
        its = [m for name in sorted(os.listdir(drive.path)) if name.startswith(FOLDER) and (m := _marked(drive.path / name))]
        for one in (mine, *reversed(ours(DRIVE))):
            if one in its:
                return one
        n, folder = 2, drive.path / FOLDER
        while folder.exists():
            n, folder = n + 1, drive.path / f"{FOLDER} {n}"
        folder.mkdir(mode=0o700)
        mine = random.token_hex(8)            # a new one each time, so no two drives have the same
        _is_ours(DRIVE, mine)
        (folder / MARK).write_text(json.dumps({"id": mine}) + "\n", encoding="utf-8")
        return mine
    except OSError as e:
        raise _cant_use(drive.name, e) from None


def place(mine: str, name: str = "") -> Path | None:
    """The assistant's folder on the drive that has it, wherever that's plugged
    in, or None. Failed if macOS keeps it out of the drive with that `name`:
    any other it's kept out of (a Time Machine drive always is) isn't the one."""
    refused = None
    for drive in drives():
        try:
            for found in os.listdir(drive.path):
                if mine and found.startswith(FOLDER) and _marked(drive.path / found) == mine:
                    return drive.path / found
        except PermissionError as e:
            refused = _cant_use(name, e) if drive.name == name else refused
        except OSError:                       # it was just taken out
            continue
    if refused:
        raise refused
    return None


def made_there(mine: str) -> int:
    """How many backups are in that folder already."""
    with contextlib.suppress(OSError, Failed):
        folder = place(mine)
        return sum(bool(_OURS.fullmatch(name)) for name in os.listdir(folder)) if folder else 0
    return 0


def _clear() -> None:
    """Whatever one that was cut off left behind."""
    at = _work() / "open"
    if os.path.ismount(at):
        _close(at)
    shutil.rmtree(_work(), ignore_errors=True)
    if _work().exists():
        raise Failed("what's left of an earlier one couldn't be cleared away")


def _close(at: Path) -> None:
    for how in ((), (), ("-force",)):
        if _run([HDIUTIL, "detach", at, *how]).returncode == 0:
            return
        time.sleep(1)


def _locked(folder: Path, to: Path, password: str) -> None:
    """Everything in `folder`, as one locked file."""
    got = _run([HDIUTIL, "create", "-srcfolder", folder, "-volname", "Assistant backup", "-fs", "APFS", "-format", "UDZO",
                "-encryption", "AES-256", "-stdinpass", "-nospotlight", to], password, LONG_WAIT_S)
    if got.returncode != 0 or not to.is_file():
        raise Failed("macOS couldn't make the locked file")


def _compare_file(file: Path, password: str, want: dict) -> None:
    """Opens the locked file, without showing it to anyone, and compares everything in it."""
    at = private_logs.owner_only(_work() / "open")
    if _run([HDIUTIL, "attach", file, "-stdinpass", "-readonly", "-nobrowse", "-noautoopen", "-mountpoint", at], password,
            LONG_WAIT_S).returncode != 0:
        raise Failed("the file on the drive didn't open again, so it isn't counted", urgent=True)
    try:
        same = _sums(at) == want
    finally:
        _close(at)
    if not same:
        raise Failed("what's in the file on the drive isn't the same as what went in, so it isn't counted", urgent=True)


def _older(folder: Path) -> None:
    """Takes away the backups past the ones that are kept: the last of each day
    for two weeks, and the first of each month for a year."""
    ours = sorted((m.groups(), f) for f in folder.iterdir() if (m := _OURS.fullmatch(f.name)))
    days, months = {}, {}
    for (month, day, _), f in ours:
        days[month, day] = f
        months.setdefault(month, f)
    keep = {*list(days.values())[-KEEP_DAYS:], *list(months.values())[-KEEP_MONTHS:]}
    for _, f in ours:
        if f not in keep:
            f.unlink(missing_ok=True)


def _to_drive(mine: str, name: str, password: str, now: float) -> dict:
    folder = place(mine, name)
    if folder is None:
        raise Failed(f"{name or 'the backup drive'} isn't plugged in")
    if not password:
        raise Failed("its password isn't saved any more", urgent=True)
    _clear()
    try:
        inside = private_logs.owner_only(_work() / "inside")
        got = _everything(inside)
        here = _work() / "backup.dmg"
        _locked(inside, here, password)
        shutil.rmtree(inside)
        size = here.stat().st_size
        there = folder / f"Backup {datetime.fromtimestamp(now):%Y-%m-%d %H%M}.dmg"
        making = folder / ".making.dmg"
        try:
            making.unlink(missing_ok=True)
            if shutil.disk_usage(folder).free < size + 50_000_000:
                raise Failed(f"there's no room left on {name}: it needs {size / 1e9:.1f} GB")
            _copy(here, making)
            here.unlink()
            with open(making, "rb") as f:
                private_logs._onto_the_disk(f.fileno())
            _compare_file(making, password, got.sums)
            os.replace(making, there)
        except OSError as e:
            raise _cant_use(name, e) from None
        finally:
            with contextlib.suppress(OSError):
                making.unlink(missing_ok=True)
        with contextlib.suppress(OSError):    # an old one that stays is no reason to say this one failed
            _older(folder)
        return {"files": len(got.sums), "bytes": size, "missed": got.missed, "shut": list(got.shut), "compared_at": now,
                "held": []}
    finally:
        with contextlib.suppress(Failed):
            _clear()


# ---- GitHub -----------------------------------------------------------------------------------------------------

def _gh() -> str:
    more = f"{Path.home()}/.local/bin:/opt/homebrew/bin:/usr/local/bin"
    return shutil.which("gh", path=f"{more}:{os.environ.get('PATH', '')}") or ""


def _gh_env() -> dict:
    """Signed in the way it is at any time, not by a key somebody set in one Terminal window."""
    env = {k: v for k, v in os.environ.items() if not re.match(r"(?:GH|GITHUB)_", k)}
    return {**env, "GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1", "NO_COLOR": "1"}


def _api(path: str, *more: str):
    """What GitHub answers. Failed, or NotThere, with why."""
    gh = _gh()
    if not gh:
        raise Failed("GitHub's own tool (gh) isn't on this Mac")
    got = _run([gh, "api", "--hostname", "github.com", path, *more], env=_gh_env())
    if got.returncode == 0:
        with contextlib.suppress(ValueError):
            return json.loads(got.stdout)
        raise Failed("GitHub's answer made no sense")
    if "HTTP 404" in got.stderr:
        raise NotThere("GitHub has no such repository for the account that's signed in here")
    if "HTTP 401" in got.stderr or "auth login" in got.stderr:
        raise Failed("GitHub's own tool isn't signed in here any more: in Terminal, gh auth login", urgent=True)
    raise Failed("GitHub couldn't be reached" if "HTTP" not in got.stderr else "GitHub turned that down")


def has_git() -> bool:
    """Apple's command line tools are here. Without them, git itself would put up Apple's window."""
    try:
        return _run([XCODE, "-p"]).returncode == 0
    except Failed:
        return False


def ask_for_git() -> None:
    """Apple's own window, which asks whether to bring them."""
    with contextlib.suppress(Failed):
        _run([XCODE, "--install"])


def account() -> tuple[str, str]:
    """(who's signed in to GitHub here, ""), or ("", what's missing): NO_GIT, NO_GH or NOT_IN. Failed if it can't be asked."""
    if not has_git():
        return "", NO_GIT
    gh = _gh()
    if not gh:
        return "", NO_GH
    if _run([gh, "auth", "token", "--hostname", "github.com"], env=_gh_env()).returncode != 0:
        return "", NOT_IN
    login = _api("user").get("login")
    if not isinstance(login, str) or not NAME.fullmatch(login):
        raise Failed("GitHub's answer made no sense")
    return login, ""


def _about(repo: str) -> dict:
    got = _api(f"repos/{repo}")
    if not isinstance(got, dict) or not isinstance(got.get("id"), int) or not release_update.ADDRESS.fullmatch(
            str(got.get("full_name"))):
        raise Failed("GitHub's answer made no sense")
    return got


def repository(login: str, name: str, mine: int = 0) -> tuple[str, int]:
    """(its whole name, its number): a private repository of theirs by that
    name, made now if there isn't one. One with something in it already is only
    used if it's `mine`, or one this assistant has used before."""
    try:
        got = _about(f"{login}/{name}")
    except NotThere:
        got = _api("user/repos", "-X", "POST", "-f", f"name={name}", "-F", "private=true", "-F", "has_issues=false",
                   "-F", "has_wiki=false", "-F", "has_projects=false", "-f", "description=My assistant's backup")
        if not isinstance(got, dict) or got.get("private") is not True or not isinstance(got.get("id"), int):
            raise Failed("GitHub didn't make it private, so nothing was sent. Look at it on github.com, and delete it "
                         "there") from None
        _is_ours(GITHUB, got["id"])
        return str(got.get("full_name")), got["id"]
    if got["id"] in (mine, *ours(GITHUB)):
        return got["full_name"], got["id"]
    if got.get("private") is not True or got.get("fork") is not False or _api(f"repos/{got['full_name']}/branches"):
        raise Failed("there's already a repository by that name, and it isn't an empty private one. Pick another name")
    _is_ours(GITHUB, got["id"])
    return got["full_name"], got["id"]


def _git(tree: Path, *words, wait_s: float = LONG_WAIT_S) -> subprocess.CompletedProcess:
    helper = f"!{shlex.quote(_gh())} auth git-credential"
    return _run([GIT, "-c", "core.hooksPath=/dev/null", "-c", "credential.helper=", "-c", f"credential.helper={helper}",
                 "-c", "user.name=Assistant", "-c", "user.email=assistant@example.invalid", "-c", "core.autocrlf=false",
                 "-c", "commit.gpgSign=false", "-c", "gc.auto=0", *words],
                wait_s=wait_s, env=_git_env(), at=tree)


def _tree(tree: Path, url: str, number: int) -> None:
    """The folder it's sent from, ready to use. If it isn't here, or was for
    another repository, it's made from what's on GitHub: after a new Mac, or a
    try at another name, the next one has to go on from there."""
    which = tree / ".git" / "assistant-number"
    with contextlib.suppress(OSError):
        if which.read_text(encoding="utf-8") == str(number):
            for left in (tree / ".git").rglob("*.lock"):      # by one that was cut off; only one is made at a time
                left.unlink(missing_ok=True)
            return
    shutil.rmtree(tree, ignore_errors=True)
    private_logs.owner_only(tree)
    there = _git(tree, "ls-remote", url, "refs/heads/main")
    if there.returncode != 0:
        raise Failed("GitHub couldn't be reached")
    if there.stdout.strip():
        if _git(tree, "-c", "core.symlinks=false", "clone", "--quiet", "--depth", "1", "--branch", "main", url,
                ".").returncode != 0:
            raise Failed("what's on GitHub couldn't be fetched to go on from")
    elif _git(tree, "init", "--quiet", "--initial-branch=main").returncode != 0:
        raise Failed("git couldn't get it ready")
    private_logs.write(which, str(number))


def _to_github(repo: str, number: int, now: float, compare: bool) -> dict:
    try:
        got = _about(repo)
    except NotThere:
        raise Failed(f"{repo} isn't there for the GitHub account that's signed in here. It was deleted, or somebody else is "
                     "signed in", urgent=True) from None
    if got["id"] != number:
        raise Failed(f"{repo} on GitHub isn't the one setup made any more, so nothing was sent", urgent=True)
    if got.get("private") is not True:
        raise Failed(f"{repo} on GitHub isn't private any more, so nothing was sent. What went before can be read by "
                     "anyone: make it private again on github.com, in its settings", urgent=True)
    url, tree = f"{SITE}{got['full_name']}.git", _folder() / "github"

    def git(*words) -> str:
        done = _git(tree, *words)
        if done.returncode != 0:
            shutil.rmtree(tree, ignore_errors=True)      # damaged, perhaps: the next one starts from what's on GitHub
            raise Failed("git couldn't get it ready")
        return done.stdout.strip()
    _tree(tree, url, number)
    text = _text_into(tree)
    git("add", "--all", "--force", ".")
    if git("status", "--porcelain"):
        git("commit", "--quiet", "--message", f"Backup, {datetime.fromtimestamp(now):%Y-%m-%d}")
    last = git("rev-parse", "HEAD")
    sent = _git(tree, "push", "--quiet", url, "HEAD:refs/heads/main")
    if sent.returncode != 0:
        if "[rejected]" in sent.stderr:       # git's own word for it; "[remote rejected]" is GitHub's, for anything else
            raise Failed(f"{repo} has something in it that didn't come from here, and nothing is ever written over it. Set the "
                         "GitHub backup up again with a new name", urgent=True)
        raise Failed("GitHub turned it down" if "[remote rejected]" in sent.stderr else "GitHub didn't take it")
    there = _git(tree, "ls-remote", url, "refs/heads/main")
    if there.returncode != 0:
        raise Failed("GitHub couldn't be asked whether it has what was sent")
    if not there.stdout.startswith(last):
        raise Failed("GitHub doesn't have what was just sent")
    out = {"files": len(text.sums), "bytes": text.size, "missed": text.missed, "held": list(text.held),
           "shut": list(text.shut)}
    if compare:
        _clear()
        try:
            spare = private_logs.owner_only(_work()) / "spare"
            if _git(_work(), "clone", "--quiet", "--depth", "1", "--branch", "main", url, spare).returncode != 0:
                raise Failed("what's on GitHub didn't come down again")
            if _any_case(_sums(spare, but=".git")) != _any_case(text.sums):
                raise Failed("what came down from GitHub isn't the same as what went up", urgent=True)
        finally:
            with contextlib.suppress(Failed):
                _clear()
        out["compared_at"] = now
    return out


# ---- making one -------------------------------------------------------------------------------------------------------

def make(kind: str, where: dict, password: str = "", by: str = "program", now: float | None = None, wait: bool = True) -> dict:
    """One backup, and what became of it (known). Raises Failed. `where` is its
    settings, which setup hasn't saved yet the first time. A try in setup that
    fails is only said there: what's switched on, if anything is, is still the one from before."""
    now = time.time() if now is None else now
    with _alone(wait) as mine:
        if not mine:
            return known(kind)
        before = _before(kind, where)
        try:
            if kind == DRIVE:
                got = _to_drive(where["id"], where["name"], password or credentials.get(SECRET), now)
            else:
                got = _to_github(where["repo"], where["number"], now,
                                 by == "setup" or now - _at(before, "compared_at") >= COMPARE_S)
        except Interrupted:
            raise
        except (Failed, OSError, ValueError) as e:
            wrong = e if isinstance(e, Failed) else Failed(f"it went wrong partway ({type(e).__name__})")
            log(f"[backups] the {called(kind)} didn't work this time" + ("" if e is wrong else f" ({type(e).__name__})"))
            if by != "setup":
                _didnt(kind, where, str(wrong), wrong.urgent, tried_at=now)
            raise wrong from None
        _keep(kind, {**before, "of": _of(where), "tried_at": now, "good_at": now, "why": "", "urgent": False, "by": by, **got})
        return known(kind)


def on(cfg: dict | None = None) -> list[str]:
    now = settings(cfg)
    return [k for k in (DRIVE, GITHUB) if now[k]["on"]]


def due(kind: str, now: float, there: bool = True) -> bool:
    """Whether today's is still to be made. The first one after setup is made
    right away, by the program itself: macOS may ask once more then whether it may use the drive, while they're there."""
    got = known(kind)
    if not there or now - _at(got, "tried_at") < AGAIN_S and got.get("why"):
        return False
    since = datetime.fromtimestamp(now).replace(hour=AT_HOUR, minute=0, second=0, microsecond=0)
    if since.timestamp() > now:
        since -= timedelta(days=1)
    return got.get("by") == "setup" or _at(got, "good_at") < since.timestamp()


def run_due(now: float | None = None) -> dict:
    """Makes whichever are due. {kind: "" or why not}."""
    now, cfg, did = time.time() if now is None else now, settings(), {}
    for kind in on({"backups": cfg}):
        where = cfg[kind]
        try:
            if not due(kind, now):
                continue
            if kind == DRIVE and place(where["id"], where["name"]) is None:      # it isn't a try, so it's made as soon as it's plugged in
                _didnt(kind, where, f"{where['name'] or 'the backup drive'} isn't plugged in", False)
                continue
            make(kind, where, now=now, wait=False)
            did[kind] = ""
        except Interrupted:
            break
        except Failed as e:
            did[kind] = str(e)
            _didnt(kind, where, str(e), e.urgent, tried_at=now)
        except Exception as e:                # one never stops the other
            did[kind] = type(e).__name__
            log(f"[backups] the {called(kind)} went wrong ({type(e).__name__})")
    return did


class Runner:
    """Looks once a minute whether one is due (main starts it)."""

    def __init__(self, every_s: float = TICK_S):
        self.every_s = every_s
        self._stop = asyncio.Event()
        _stopping.clear()

    def stop(self) -> None:
        self._stop.set()
        _stopping.set()                       # one that's being made is left off; the next start makes it

    async def run(self) -> None:
        beating = asyncio.ensure_future(heartbeat.keep_beating("backups"))      # a long one isn't a stopped one
        try:
            while not self._stop.is_set():
                try:
                    await asyncio.to_thread(run_due)
                except Exception as e:
                    log(f"[backups] looking went wrong this time ({type(e).__name__})")
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(self._stop.wait(), self.every_s)
        finally:
            beating.cancel()
            with contextlib.suppress(BaseException):
                await beating


# ---- how they're doing, in words ---------------------------------------------------------------------------------------

def called(kind: str) -> str:
    return "backup to your drive" if kind == DRIVE else "backup to GitHub"


def day(at: float) -> str:
    return f"{datetime.fromtimestamp(at):%A, %B %-d}"


def trouble(kind: str, now: float | None = None) -> str:
    """What the owner should know is wrong with it, or "". One missed night, or
    a drive that's out for a day or two, isn't."""
    now, got = time.time() if now is None else now, known(kind)
    good, why = _at(got, "good_at"), str(got.get("why") or "")
    if why and got.get("urgent") or not good:
        return f"the {called(kind)} isn't working: {why or 'none has been made yet'}"
    if now - good < LATE_S:
        n = _many(got, "shut")
        return f"the {called(kind)} is without {n} folder{'s' * (n > 1)} that can't be looked into" if n else ""
    return f"the last {called(kind)} is from {day(good)}" + (f": {why}" if why else "")


def problems(now: float | None = None) -> list[str]:
    return [t for kind in on() if (t := trouble(kind, now))]


def _many(got: dict, what: str) -> int:
    return len(got[what]) if isinstance(got.get(what), list) else 0


def describe(now: float | None = None) -> list[str]:
    """A line for each that's on, with only what's true of it: nothing in it is a file's name."""
    out = []
    for kind in on():
        got = known(kind)
        good, compared = _at(got, "good_at"), _at(got, "compared_at")
        if not good:
            continue
        line = f"The last {called(kind)}: {day(good)}, {got.get('files')} files"
        line += ", opened again and compared." if compared == good else f". All of it was last compared on {day(compared)}." \
            if compared else "."
        if held := _many(got, "held"):
            line += (f" {held} seem{'s' if held == 1 else ''} to have a password or key in, so what's there now wasn't "
                     "sent (.venv/bin/python -m assistant.backups, typed at the Mac, says which).")
        if got.get("missed"):
            line += (f" {got['missed']} couldn't be read, so they aren't in it." if kind == DRIVE else
                     f" {got['missed']} aren't plain text, like pictures, or couldn't be read, so they aren't there.")
        out.append(line)
    return out


def main(argv: list[str]) -> int:
    if argv not in ([], ["now"]):
        print(__doc__.split("\n\n")[-1])
        return 2
    which, cfg = on(), settings()
    if not which:
        print("Backups are off. ./setup.sh open backups turns them on.")
        return 0
    if argv:
        for kind in which:
            print(f"Making the {called(kind)}...")
            try:
                make(kind, cfg[kind], by="hand")
            except Failed as e:
                print(f"It didn't work: {e}.")
    probs = problems()
    for line in [*(f"Needs doing: {p}." for p in probs), *describe()]:
        print(line)
    for name in known(GITHUB).get("held") or [] if GITHUB in which else ():
        print(f"  Kept off GitHub: {name}")
    for name in sorted({n for kind in which for n in known(kind).get("shut") or []}):
        print(f"  Can't be looked into: {name}")
    return 1 if probs else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
