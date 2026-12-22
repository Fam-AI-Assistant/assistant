# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Brings in the latest release, for a copy that was downloaded as one.

A release is one file, assistant-app.tar.gz, made by tools/make_release.py.
In it, release.json says which release it is, the address it came from, and the
checksum of every file. That list is how this tells what the release put here
from what somebody changed since:

  * Any file changed here, or taken away: nothing is updated, and it says
    which. The same goes for a file of the owner's own where the release has
    a new one.
  * The download has to have the checksum GitHub has for it, and every file in
    it the checksum its own list gives. Otherwise nothing is touched.
  * All of it is written out first, then each file is changed in one step, and
    release.json last. An update that's cut off is finished by the next one,
    and until then nothing starts.

The honest limit: the checksums catch a damaged download or a swapped one.
They can't catch a bad release put up by whoever holds the project's own
GitHub account, and neither can git.

A private repository's releases are only for people who were invited, so
GitHub's own tool (gh), signed in, does the asking when it's here. Without it,
the address is asked as anybody would.

    python -m assistant.release_update          look for a newer release, and bring it in
    python -m assistant.release_update check    is every file as the release had it?
"""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import http.client
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.error
import urllib.request
from pathlib import Path, PurePosixPath

from assistant import json_state, private_logs
from assistant.config import REPO

LIST = "release.json"
ARCHIVE = "assistant-app.tar.gz"
FOLDER = "assistant-app"                      # what the archive unpacks to
API = "https://api.github.com/"
BIGGEST_ANSWER, BIGGEST_ARCHIVE, BIGGEST_INSIDE = 5_000_000, 50_000_000, 200_000_000
WAIT_S = 120
NOT_OURS = {".git", ".venv", ".tools"}        # never in a release
ADDRESS = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*/(?!\.+$)[A-Za-z0-9._-]+")
VERSION = re.compile(r"\d+(?:\.\d+){1,3}")
CHECKSUM = re.compile(r"[0-9a-f]{64}")


class Stopped(Exception):
    """Why nothing was updated, in words for the owner."""


def number(version: str) -> tuple[int, ...]:
    """0.10 is newer than 0.9, and 1.2.0 is 1.2."""
    parts = [int(n) for n in version.split(".")]
    while parts and not parts[-1]:
        parts.pop()
    return tuple(parts)


# ---- what a release says it is -----------------------------------------------------------------------

def safe(name: object) -> bool:
    """Whether a release may put a file here: inside this folder, and nowhere
    the installer or git keeps things."""
    if not isinstance(name, str) or not name.isascii() or not name.isprintable() or "\\" in name:
        return False
    parts = name.split("/")
    # Compared the way a Mac's disk does, where .GIT is .git.
    return (not any(p in ("", ".", "..") for p in parts) and parts[0].casefold() not in NOT_OURS
            and name.casefold() != LIST)


def listed(raw: bytes) -> dict:
    """release.json, checked: {"version", "from", "files": {name: {"sha256", "run"}}}. Raises ValueError."""
    got = json_state.strict(raw.decode("utf-8"))
    if not isinstance(got, dict) or got.get("format") != 1:
        raise ValueError("it isn't a list this version can read")
    if not isinstance(got.get("version"), str) or not VERSION.fullmatch(got["version"]):
        raise ValueError("it has no version")
    if not isinstance(got.get("from"), str) or not ADDRESS.fullmatch(got["from"]):
        raise ValueError("it has no address")
    files = got.get("files")
    if not isinstance(files, dict) or not files:
        raise ValueError("it lists no files")
    for name, about in files.items():
        if not safe(name) or not isinstance(about, dict) or not isinstance(about.get("run"), bool) \
                or not isinstance(about.get("sha256"), str) or not CHECKSUM.fullmatch(about["sha256"]):
            raise ValueError("a file in it is listed wrongly")
    if len({name.casefold() for name in files}) != len(files):
        raise ValueError("two files in it would be one on a Mac")
    return got


def unpacked(archive: bytes) -> tuple[bytes, dict, dict[str, bytes]]:
    """(release.json as it came, what it says, every file). Raises Stopped
    unless what's inside is exactly what its own list says. Nothing's written."""
    found, total = {}, 0
    try:
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
            for m in tar:
                path = PurePosixPath(m.name)
                if m.isdir():
                    continue
                name = "/".join(path.parts[1:])
                total += m.size
                if not m.isreg() or path.parts[0] != FOLDER or name in found or total > BIGGEST_INSIDE:
                    raise ValueError("something in it doesn't belong")
                found[name] = tar.extractfile(m).read()
        raw = found.pop(LIST)
        what = listed(raw)
        if set(found) != set(what["files"]):
            raise ValueError("its files aren't the ones it lists")
        for name, data in found.items():
            if hashlib.sha256(data).hexdigest() != what["files"][name]["sha256"]:
                raise ValueError("a file in it isn't what it should be")
    except (tarfile.TarError, OSError, EOFError, ValueError, KeyError, IndexError, RecursionError) as e:
        raise Stopped(f"The new release can't be used ({e if isinstance(e, ValueError) else type(e).__name__}), "
                      "so nothing was updated.") from None
    return raw, what, found


# ---- asking GitHub -------------------------------------------------------------------------------------------

def _gh() -> str:
    """GitHub's own tool, if it's here and signed in."""
    gh = shutil.which("gh")
    try:
        if gh and subprocess.run([gh, "auth", "token", "--hostname", "github.com"], stdin=subprocess.DEVNULL,
                                 capture_output=True, timeout=30).returncode == 0:
            return gh
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


def ask(what: str, kind: str, most: int) -> bytes:
    """One answer from GitHub. Raises Stopped with why not."""
    gh = _gh()
    if gh:
        try:
            r = subprocess.run([gh, "api", "--hostname", "github.com", "-H", f"Accept: {kind}", what],
                               stdin=subprocess.DEVNULL, capture_output=True, timeout=WAIT_S * 3)
        except (OSError, subprocess.SubprocessError) as e:
            raise Stopped(f"GitHub's own tool didn't answer ({type(e).__name__}), so nothing was updated.") from None
        if r.returncode == 0 and len(r.stdout) <= most:
            return r.stdout
        missing = b"HTTP 404" in r.stderr
    else:
        request = urllib.request.Request(API + what, headers={"Accept": kind, "User-Agent": "assistant-app"})
        try:
            with urllib.request.urlopen(request, timeout=WAIT_S) as there:
                got = there.read(most + 1)
            if len(got) <= most:
                return got
            missing = False
        except urllib.error.HTTPError as e:
            missing = e.code == 404
        except (OSError, http.client.HTTPException):
            missing = False
    if missing:
        raise Stopped("GitHub shows no release at the address this copy came from. If it's a private repository, "
                      "sign in with GitHub's own tool (gh auth login) as the account that was invited, then try "
                      "again. Nothing was updated.")
    raise Stopped("GitHub couldn't be asked for the latest release. Check the internet and try again. Nothing was "
                  "updated.")


def latest(address: str) -> tuple[str, int, str]:
    """(version, the archive's id, its checksum) of the newest release there."""
    try:
        got = json_state.strict(ask(f"repos/{address}/releases/latest", "application/vnd.github+json",
                                    BIGGEST_ANSWER).decode("utf-8"))
        version = got["tag_name"].removeprefix("v")
        [asset] = [a for a in got["assets"] if a["name"] == ARCHIVE]
        checksum = (asset.get("digest") or "").removeprefix("sha256:")
        if not VERSION.fullmatch(version) or not CHECKSUM.fullmatch(checksum) or type(asset["id"]) is not int:
            raise ValueError
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise Stopped("The latest release isn't one this can check, so nothing was updated.") from None
    return version, asset["id"], checksum


# ---- this copy -----------------------------------------------------------------------------------------------------

def _pending() -> Path:
    """Every release whose files may be here from updates that were cut off."""
    return REPO / ".tools" / "updating.json"


def _cut_off() -> list[dict]:
    try:
        got = json_state.strict(_pending().read_text(encoding="utf-8"))
        return [listed(json.dumps(one).encode()) for one in got]
    except (OSError, ValueError, TypeError, RecursionError):
        return []                             # then its files show up as changed, which is the safe way round


def installed() -> dict:
    try:
        got = listed((REPO / LIST).read_bytes())
    except FileNotFoundError:
        raise Stopped("This folder wasn't downloaded as a release or with git, so it can't update itself.") from None
    except (OSError, ValueError, RecursionError) as e:
        raise Stopped(f"This copy's list of its own files ({LIST}) can't be used "
                      f"({e if type(e) is ValueError else type(e).__name__}), so nothing was updated.") from None
    return got


def _sum(name: str) -> str:
    """The checksum of the file here, "" for none. Anything but a plain file in
    plain folders of this one counts as changed."""
    path = REPO / name
    if not os.path.lexists(path):
        return ""
    if path.is_symlink() or not path.is_file() or path.parent.resolve() != REPO.resolve() / Path(name).parent:
        return "changed"
    return hashlib.sha256(path.read_bytes()).hexdigest()


def changed(was: dict, new: dict | None = None, halves: list[dict] = ()) -> list[str]:
    """The files here that no release put here as they are. `halves` are
    updates that were cut off, so their files are no surprise."""
    out = []
    # By the name in small letters, since that's one file on a Mac.
    lists = [{n.casefold(): (n, about["sha256"]) for n, about in x["files"].items()}
             for x in (was, new, *halves) if x]
    for key in sorted({k for files in lists for k in files}):
        name = next(files[key][0] for files in lists if key in files)
        fine = {files[key][1] for files in lists if key in files}
        # Missing is only fine for one that's new, or that a cut-off update took away.
        if key not in lists[0] or any(key not in {n.casefold() for n in half["files"]} for half in halves):
            fine.add("")
        if _sum(name) not in fine:
            out.append(name)
    return out


def _put(name: str, data: bytes, run: bool) -> None:
    path = REPO / name
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.urandom(4).hex()}.new")
    try:
        with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o755 if run else 0o644), "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def put_in(raw: bytes, new: dict, files: dict[str, bytes], was: dict, halves: list[dict]) -> None:
    """All of it is written out beside the program first, so the time the
    folder holds some of each release is as short as it can be."""
    ready = REPO / ".tools" / "new-files"
    shutil.rmtree(ready, ignore_errors=True)
    for name, data in files.items():
        _put(f".tools/new-files/{name}", data, new["files"][name]["run"])
    _put(".tools/updating.json", json.dumps([*halves, new]).encode(), False)
    _put(".tools/unfinished", b"bringing in an update\n", False)       # so nothing starts on some of each
    for name in files:
        (REPO / name).parent.mkdir(parents=True, exist_ok=True)
        os.replace(ready / name, REPO / name)
    now = {name.casefold(): name for name in new["files"]}
    for name in {n for x in (was, *halves) for n in x["files"]} - set(new["files"]):
        if name.casefold() in now:            # only its capitals changed: on a Mac it's the same file
            os.rename(REPO / name, REPO / now[name.casefold()])
            continue
        (REPO / name).unlink(missing_ok=True)
        for folder in list(Path(name).parents)[:-1]:
            try:
                (REPO / folder).rmdir()       # only if there's nothing left in it
            except OSError:
                break
    _put(LIST, raw, False)
    _pending().unlink(missing_ok=True)
    shutil.rmtree(ready, ignore_errors=True)


@contextlib.contextmanager
def _alone():
    (REPO / ".tools").mkdir(exist_ok=True)
    with open(REPO / ".tools" / "update.lock", "w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Stopped("It's already being updated.") from None
        yield


def update(say=print) -> bool:
    """Brings in a newer release. False if there isn't one. Raises Stopped."""
    was = installed()
    with _alone():
        halves = _cut_off()
        # Before asking anybody: most of what stops an update is here.
        _stop_if(changed(was, halves=halves))
        version, asset, checksum = latest(was["from"])
        if number(version) < number(was["version"]) or number(version) == number(was["version"]) and not halves:
            say(f"This is the latest release ({was['version']}).")
            return False
        archive = ask(f"repos/{was['from']}/releases/assets/{asset}", "application/octet-stream", BIGGEST_ARCHIVE)
        if hashlib.sha256(archive).hexdigest() != checksum:
            raise Stopped("The new release didn't come down as the file it should be, so nothing was updated. "
                          "Try again later.")
        raw, new, files = unpacked(archive)
        if number(new["version"]) != number(version):
            raise Stopped("The new release isn't the version it says it is, so nothing was updated.")
        if new["from"].casefold() != was["from"].casefold():
            raise Stopped(f"The new release says the project has moved to {new['from']} on GitHub. If that's right, "
                          "download it from there yourself. Nothing was updated.")
        _stop_if(changed(was, new, halves))
        put_in(raw, new, files, was, halves)
        say(f"Brought in release {new['version']} (this was {was['version']}).")
        return True


def _stop_if(names: list[str]) -> None:
    if names:
        more = f" and {len(names) - 8} more" if len(names) > 8 else ""
        raise Stopped("Files here have been changed, so nothing was updated and your changes are as they were: "
                      + ", ".join(names[:8]) + more + ". Ask Claude Code, in this folder, to bring the update in "
                      "over your changes.")


def main(argv: list[str]) -> int:
    if argv not in ([], ["check"]):
        print(__doc__.split("\n\n")[-1])
        return 2
    try:
        if argv:
            was = installed()
            names = changed(was)
            print(f"Every file is as release {was['version']} had it." if not names else
                  f"Different from release {was['version']}: " + ", ".join(names))
            return 1 if names else 0
        update()
    except Stopped as e:
        print(e)
        return 1
    except OSError as e:
        print(f"The update couldn't be finished ({e.strerror or type(e).__name__}). If this Mac's disk is full, make "
              "some room. Then run it again: it goes on from here.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
