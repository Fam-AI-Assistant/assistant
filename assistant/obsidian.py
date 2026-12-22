# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Obsidian, the free app the owner reads and changes the assistant's notes in.

It isn't part of the assistant and is never packed with it. If it isn't on this
Mac, setup brings it from its makers' own releases, at one version and checksum,
and puts it in Applications only once macOS agrees it's theirs: signed by
Dynalist Inc., the company behind Obsidian, and checked by Apple. From then on
it keeps itself up to date. One that's here already is used as it is.

Obsidian opens a folder of notes only once it has been told about it. It keeps
that list in a file of its own. Setup writes the first line in it when there's no
such file yet, and never touches one that's there: then the owner opens the
folder in Obsidian themselves, and setup looks whether it's in the list.

    python -m assistant.obsidian      whether it's here, and whether the notes are open in it
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import quote

from assistant import config, downloads, json_state, private_logs, setup_record

# Moving these is a release step: the new version, and its checksum from the
# release's own page at github.com/obsidianmd/obsidian-releases.
VERSION = "1.15.1"
SHA256 = "e05c7e3e2262b14c965bb246dcb74a30fc9098bd669e42957c4d9f788d04fdf4"
URL = f"https://github.com/obsidianmd/obsidian-releases/releases/download/v{VERSION}/Obsidian-{VERSION}.dmg"
BIGGEST = 600_000_000
NEEDS_GB = 1.5
MAKERS = "6JSW4SJWN9"                         # Dynalist Inc., as Apple numbers it
APPS = (Path("/Applications/Obsidian.app"), Path.home() / "Applications" / "Obsidian.app")
LIST = Path.home() / "Library" / "Application Support" / "obsidian" / "obsidian.json"
HDIUTIL, DITTO, CODESIGN = "/usr/bin/hdiutil", "/usr/bin/ditto", "/usr/bin/codesign"
OPEN, PGREP, MDFIND = "/usr/bin/open", "/usr/bin/pgrep", "/usr/bin/mdfind"
BY_HAND = "Install it yourself from obsidian.md (it's free), then come back to this step."


class NotInstalled(Exception):
    """Why it isn't here, in words for the owner."""


def _run(args: list, wait_s: float = 120) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run([str(a) for a in args], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              timeout=wait_s)
    except (OSError, subprocess.SubprocessError):
        return None


def _ok(args: list, wait_s: float = 120) -> bool:
    got = _run(args, wait_s)
    return bool(got and got.returncode == 0)


def app() -> Path | None:
    """Where it is: Applications, or wherever else the owner keeps it."""
    here = next((a for a in APPS if a.exists()), None)
    if here:
        return here
    got = _run([MDFIND, 'kMDItemCFBundleIdentifier == "md.obsidian"'], 20)
    found = [Path(line) for line in (got.stdout if got else "").splitlines()]
    return next((a for a in found if a.is_dir() and "/.Trash/" not in str(a) and not str(a).startswith("/Volumes/")), None)


# ---- bringing it -----------------------------------------------------------------------------------

def _theirs(there: Path) -> bool:
    """Whether macOS says it's whole, signed by its makers and checked by Apple.
    Not whether Gatekeeper would open it: on a Mac set to App Store apps only,
    that's a no to every other app, whoever made it."""
    only_them = (f'=anchor apple generic and certificate leaf[subject.OU] = "{MAKERS}" and identifier "md.obsidian" '
                 "and notarized")
    return _ok([CODESIGN, "--verify", "--deep", "--strict", "-R", only_them, there], 300)


def install(say=print) -> Path:
    """Brings it and puts it in Applications. NotInstalled, with nothing left
    behind, if anything about it isn't right."""
    have = app()
    if have:
        return have
    folder = private_logs.owner_only(private_logs.HOME / "obsidian")
    try:
        if shutil.disk_usage(folder).free < NEEDS_GB * 1e9:
            raise NotInstalled(f"There isn't room for Obsidian: it needs about {NEEDS_GB} GB. Make some, then try again.")
        say("Bringing Obsidian from its makers (about 230 MB)...")
        disk = folder / "Obsidian.dmg"
        try:
            downloads.fetch(URL, SHA256, disk, BIGGEST)
        except downloads.Failed as e:
            raise NotInstalled(f"Obsidian {e}. {BY_HAND}") from None
        say("Checking it and putting it in Applications...")
        to = _put(disk, folder)
    except OSError as e:
        raise NotInstalled(f"Obsidian couldn't be put on this Mac ({type(e).__name__}). {BY_HAND}") from None
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    setup_record.note("app", "Obsidian", f"{to}, from obsidian.md. It's an app of its own, and your notes open in it: keep "
                      "it if you like")
    say("Obsidian is in Applications.")
    return to


def _put(disk: Path, folder: Path) -> Path:
    """Out of the disk image and into Applications, whole or not at all."""
    at = Path(tempfile.mkdtemp(prefix="disk-", dir=folder))
    if not _ok([HDIUTIL, "attach", "-nobrowse", "-readonly", "-noautoopen", "-mountpoint", at, disk], 300):
        raise NotInstalled(f"Obsidian came down, but macOS couldn't open it. {BY_HAND}")
    try:
        # Applications belongs to whoever may manage this Mac; without that, the owner's own does as well.
        to = next((a for a in APPS if os.access(a.parent, os.W_OK)), APPS[-1])
        to.parent.mkdir(exist_ok=True)
        part = to.with_name(f".Obsidian-{secrets.token_hex(4)}.app")
        try:
            if not _ok([DITTO, at / "Obsidian.app", part], 600):
                raise NotInstalled(f"Obsidian couldn't be copied into Applications. {BY_HAND}")
            if not _theirs(part):
                raise NotInstalled(f"macOS doesn't take that copy of Obsidian for its makers' own, so it wasn't used. {BY_HAND}")
            os.rename(part, to)
        finally:
            shutil.rmtree(part, ignore_errors=True)
        return to
    finally:
        if not _ok([HDIUTIL, "detach", at]):
            _ok([HDIUTIL, "detach", "-force", at])


# ---- the notes, open in it ----------------------------------------------------------------------------

def _listed() -> list[str]:
    """The folders it has been told about."""
    got = json_state.read(LIST, {})
    vaults = got.get("vaults") if isinstance(got, dict) else None
    return [v["path"] for v in vaults.values() if isinstance(v, dict) and isinstance(v.get("path"), str)] \
        if isinstance(vaults, dict) else []


def knows(folder: Path) -> Path | None:
    """The folder it opens these notes in: this very one, or one of the owner's
    that this one is in."""
    for path in _listed():
        for ours in (folder, *folder.parents):
            with contextlib.suppress(OSError):
                if os.path.samefile(path, ours):
                    return Path(path)
    return None


def running() -> bool:
    return _ok([PGREP, "-x", "Obsidian"], 10)


def open_notes(folder: Path, wait_s: float = 30, sleep=time.sleep) -> bool:
    """Opens Obsidian on that folder. False if the owner has to show it the
    folder themselves; Obsidian is open for that either way."""
    there = app()
    if there is None:
        return False
    if not LIST.exists() and not running():
        LIST.parent.mkdir(parents=True, exist_ok=True)
        with contextlib.suppress(FileExistsError):
            with open(LIST, "x", encoding="utf-8") as f:
                json.dump({"vaults": {secrets.token_hex(8): {"path": str(folder), "ts": int(time.time() * 1000)}}}, f)
    known = knows(folder)
    if known is None:
        _ok([OPEN, "-a", there])
        return False
    _ok([OPEN, "-a", there, f"obsidian://open?path={quote(str(known), safe='')}"])
    end = time.monotonic() + wait_s
    while not is_open(folder):
        if time.monotonic() > end:
            return False
        sleep(0.5)
    return True


def is_open(folder: Path) -> bool:
    """Whether Obsidian really has had it open: it makes a settings folder of its
    own in every folder it opens."""
    known = knows(Path(folder))
    return bool(known and (known / ".obsidian").is_dir())


def status(folder: Path) -> str:
    if app() is None:
        return "Obsidian isn't on this Mac."
    return "Obsidian is here, and " + ("the notes are open in it." if is_open(folder) else
                                       "it hasn't opened the notes folder yet.")


# ---- a folder the notes can live in ---------------------------------------------------------------------

_ODD = re.compile(r"[\x00-\x1f\x7f:\\]")


def _same(a: Path, b: Path) -> bool:
    """One folder, however it's written: a Mac takes "assistant" and "Assistant" for the same."""
    with contextlib.suppress(OSError):
        return os.path.samefile(a, b)
    return str(a).casefold() == str(b).casefold()


def _within(inner: Path, outer: Path) -> bool:
    return any(_same(p, outer) for p in (inner, *inner.parents))


def why_not(folder: Path) -> str:
    """Why the notes can't live in this folder, or "". A name that works for a
    folder can still be the program's own, or one that breaks something."""
    home, real = Path.home(), Path(os.path.realpath(folder))
    if _ODD.search(str(folder)):
        return "That name has a letter in it that folders can't use everywhere (a colon or a backslash). Pick a plainer one."
    for one, what in ((config.REPO, "The program itself is in that folder"),
                      (private_logs.HOME, "The assistant keeps its own private things in that folder")):
        if _within(real, Path(os.path.realpath(one))):
            return (f"{what}. (A Mac takes capital and small letters for the same, so ~/assistant and ~/Assistant are one "
                    "folder.) The notes need one of their own, like ~/Assistant Notes.")
        if _within(Path(os.path.realpath(one)), real):
            return f"{what}, further in. The notes need a folder of their own, like ~/Assistant Notes."
    if real.exists() and not real.is_dir():
        return "That's a file, not a folder."
    if any(p.startswith(".") for p in folder.parts):
        return "A name that starts with a dot is hidden, and Obsidian doesn't open it. Pick one without."
    if any(p.casefold().endswith((".app", ".bundle")) for p in folder.parts):
        return "That's inside an app. Pick a plain folder."
    if not _within(real, home):
        return ("It has to be in your home folder, on this Mac's own disk, where nobody else's account can read it. "
                "Something like ~/Assistant.")
    first = real.relative_to(home).parts[0].casefold() if real.is_relative_to(home) else ""
    if first in ("desktop", "documents", "downloads", "library"):
        return ("macOS keeps programs out of that part of your home folder, or syncs it somewhere else, so the assistant "
                "couldn't rely on it. Pick a folder straight in your home folder, like ~/Assistant.")
    return ""


def pick_one() -> str:
    """The folder to suggest: the usual one, or another if the program itself is in that."""
    for name in (config.DEFAULTS["agent_dir"], "~/Assistant Notes", "~/Notes for the assistant"):
        if not why_not(Path(os.path.expanduser(name))):
            return name
    return ""


def main(argv: list[str]) -> int:
    if argv:
        print(__doc__.split("\n\n")[-1])
        return 2
    print(status(Path(config.CFG["agent_dir"])))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
