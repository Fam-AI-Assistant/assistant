# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Builds the orb, on the Mac it will run on, with nothing but what macOS has.

The orb is Electron's own ready-made Mac app, at one version and checksum,
with our few pages (orb/) put in place of its own. Building it here means:

  * The pages go into one sealed archive whose fingerprint is in the app's
    Info.plist, and Electron checks it at every launch.
  * Electron's safety fuses are set: it can't be run as a bare Node, given
    Node's options, opened to a debugger, or made to load anything else.
  * Inside it goes a second, tiny app that starts the assistant's program
    (orb/helper), so what macOS asks for is asked in the assistant's name.
    macOS gives the microphone to the app on the outside, so the orb has to be
    signed as one that may ask for it. Its own pages are refused it (main.js).
  * Everything else Electron would let the app ask for (the camera, Bluetooth,
    the Mac's own sound) is taken out.
  * Both are signed with a certificate made on this Mac, for this only. That's
    what keeps the permissions given to them through an update or a new name.

The certificate's key is in the owner's Keychain, set to ask each time it's
used. Whoever could use it without asking could make an app of their own that
macOS takes for the assistant, microphone and all. So macOS asks for the
login password when the orb is built, and the answer to give is Allow, not
Always Allow. That's at the install, at an update that changes the orb, and
when the assistant gets a new name (install_steps.py does that one); a build
with nothing to change stops before it.

The honest limit: none of this stops a program already running on the owner's
account. It could change the assistant's own Python, which the orb's helper
starts, and be heard through that. The signing keeps out everything else, and
keeps what was allowed from being asked again.

    python -m assistant.orb_build          build it, if anything it's made from has changed
    python -m assistant.orb_build check    is it built, and still the way it was made?
"""
from __future__ import annotations

import contextlib
import ctypes
import fcntl
import hashlib
import json
import os
import plistlib
import re
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from assistant import downloads, household, private_logs, setup_record, tray_icon
from assistant.config import ORB_APP, REPO, label

# Moving these is a release step: the new version, its checksum from
# Electron's own SHASUMS256.txt, then a real build and `check` on a clean Mac.
ELECTRON = "45.8.2"
ELECTRON_SHA256 = "4b70082b29acbb746d1a0d4f20290ca7f988f2c07a29a2082b2b3b88bac79b1e"
ELECTRON_URL = f"https://github.com/electron/electron/releases/download/v{ELECTRON}/electron-v{ELECTRON}-darwin-arm64.zip"
BIGGEST_DOWNLOAD = 400_000_000

ORB = REPO / "orb"
# What goes in the sealed archive, with built.json. main.js says which of them the page may load.
PAGES = ("main.js", "state.js", "tray.js", "preload.js", "orb.html", "orb.css", "orb.js", "face.js", "noise.js", "alert.html",
         "alert.css", "alert.js", "installer.html", "installer.js", "setup.html", "setup.css",
         "setup.js", "panel.html", "panel.css", "panel.js", "cards.js", "looks.html", "looks.js")
FOLDER = private_logs.HOME / "orb"
CERTIFICATE = "Assistant, made on this Mac"
LOGIN_KEYCHAIN = Path.home() / "Library" / "Keychains" / "login.keychain-db"
SECURITY, CODESIGN, DITTO, OPENSSL = "/usr/bin/security", "/usr/bin/codesign", "/usr/bin/ditto", "/usr/bin/openssl"
# Tells macOS about an app, or it goes on showing the name it had before.
REGISTER = "/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
ASK_WAIT_S = 600                              # somebody may be typing their password
SWAP = 2                                      # macOS's RENAME_SWAP: two folders trade places in one step

FUSE_MARK = b"dL7pKGdnNz796PbbjQWNKmHXBZaB9tsX"
# In Electron's own order. None is left as Electron ships it.
FUSES = (
    ("run as a bare Node", False),
    ("encrypt cookies", None),                # there are none, and it would ask for the Keychain
    ("take Node's options", False),
    ("open to a debugger", False),
    ("check the sealed archive", True),
    ("load only the sealed archive", True),
    ("a start-up snapshot of its own", None),
    ("extra rights for pages from files", False),
    ("quick memory checks", None),
)
WANTS = re.compile(r"NS\w+UsageDescription")  # what an app says when it asks macOS for something
MICROPHONE = "NSMicrophoneUsageDescription"
PART_MAY = {"com.apple.security.cs.allow-jit": True,                     # how Electron runs a page at all
            "com.apple.security.cs.disable-library-validation": True}    # its parts have no Apple team to match
HELPER_MAY = {"com.apple.security.device.audio-input": True}


ASKS_TWICE = (
    "macOS asks for your Mac's login password twice, once for each half of the orb. The box says \"codesign wants to "
    "access key \"Assistant\" in your keychain\". Type the password and choose Allow both times, not Always Allow. "
    "Always Allow would let any program on this account make an app that macOS takes for the assistant. Nothing here "
    "can tell right away that it was chosen: it shows only the next time the orb is built, when macOS doesn't ask.")


ALWAYS_ALLOWED = "macOS didn't ask, so Always Allow was chosen before."


class NotBuilt(Exception):
    """Why there's no new orb, in words for the owner. The one there was stays."""


def _run(args: list, wait_s: float = 120) -> subprocess.CompletedProcess:
    try:
        return subprocess.run([str(a) for a in args], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              timeout=wait_s)
    except subprocess.TimeoutExpired:
        raise NotBuilt(f"{Path(args[0]).name} didn't finish. If macOS is asking for a password, "
                       "answer it, then build again.") from None
    except OSError as e:
        raise NotBuilt(f"{Path(args[0]).name} couldn't be run ({type(e).__name__}).") from None


def _must(args: list, what: str, wait_s: float = 120) -> str:
    r = _run(args, wait_s)
    if r.returncode:
        raise NotBuilt(f"{what} ({Path(args[0]).name} said {r.returncode}).")
    return r.stdout


def _plist(path: Path) -> dict:
    """An app's settings. A damaged file can raise almost anything from
    plistlib, so all of it comes out as ValueError."""
    data = path.read_bytes()
    try:
        info = plistlib.loads(data)
    except Exception as e:
        raise ValueError(type(e).__name__) from None
    if not isinstance(info, dict):
        raise ValueError("not a list of settings")
    return info


# ---- Electron itself ---------------------------------------------------------------------

def electron(say=print) -> Path:
    """Electron's ready-made app, still zipped, checked every time it's used."""
    kept = private_logs.owner_only(FOLDER) / f"electron-{ELECTRON}.zip"
    if kept.exists() and downloads.sha256(kept) == ELECTRON_SHA256:
        return kept
    say(f"Downloading Electron {ELECTRON}, which draws the orb (about 120 MB)...")
    try:
        downloads.fetch(ELECTRON_URL, ELECTRON_SHA256, kept, BIGGEST_DOWNLOAD)
    except downloads.Failed as e:
        raise NotBuilt(f"Electron {e}.") from None
    for old in FOLDER.glob("electron-*.zip"):
        if old != kept:
            old.unlink()
    return kept


# ---- the sealed archive ----------------------------------------------------------------------

def _header(archive: bytes) -> bytes:
    """An archive's list of files, which its fingerprint is of."""
    length = struct.unpack_from("<I", archive, 12)[0]
    return archive[16:16 + length]


def seal(files: dict[str, bytes]) -> bytes:
    """One archive in Electron's own form (asar): each file's place, size and
    checksum in a list, then the files."""
    listed, at = {}, 0
    for name, data in files.items():
        digest = hashlib.sha256(data).hexdigest()
        block = 4 * 1024 * 1024
        blocks = [hashlib.sha256(data[i:i + block]).hexdigest() for i in range(0, max(len(data), 1), block)]
        listed[name] = {"size": len(data), "offset": str(at),
                        "integrity": {"algorithm": "SHA256", "hash": digest, "blockSize": block, "blocks": blocks}}
        at += len(data)
    header = json.dumps({"files": listed}, separators=(",", ":")).encode()
    padded = header + b"\0" * (-len(header) % 4)
    return (struct.pack("<4I", 4, len(padded) + 8, len(padded) + 4, len(header)) + padded
            + b"".join(files.values()))


def fingerprint(archive: bytes) -> str:
    return hashlib.sha256(_header(archive)).hexdigest()


def pages(name: str) -> dict[str, bytes]:
    """Everything that goes in the archive."""
    out = {f: (ORB / f).read_bytes() for f in PAGES} | tray_icon.drawn()      # the menu bar's icon: no page may load it
    out["package.json"] = json.dumps({"name": "assistant-orb", "version": "1.0.0", "main": "main.js"}).encode()
    # "folder" is where the one program the orb may start is (install_steps.py).
    out["built.json"] = json.dumps({"name": name, "home": str(private_logs.HOME), "folder": str(REPO),
                                    "second": bool(_other_home())}).encode()
    return out


# ---- the fuses ---------------------------------------------------------------------------------

def _framework(app: Path) -> Path:
    return app / "Contents/Frameworks/Electron Framework.framework/Versions/A/Electron Framework"


def _fuses_at(program: bytes) -> int:
    """Where the fuses begin. Anything but the one place and form this was
    written for is refused: a new Electron may have a fuse nobody here chose."""
    at = program.find(FUSE_MARK)
    if at < 0 or program.find(FUSE_MARK, at + 1) >= 0:
        raise NotBuilt("Electron's safety fuses aren't where they should be, so the orb can't be trusted")
    at += len(FUSE_MARK)
    if program[at:at + 2] != bytes([1, len(FUSES)]) or not set(program[at + 2:at + 2 + len(FUSES)]) <= set(b"01"):
        raise NotBuilt("Electron's safety fuses aren't the ones this was written for, so the orb can't be trusted")
    return at + 2


def set_fuses(app: Path) -> None:
    f = _framework(app)
    program = bytearray(f.read_bytes())
    at = _fuses_at(program)
    for i, (_what, on) in enumerate(FUSES):
        if on is not None:
            program[at + i] = ord("1" if on else "0")
    f.write_bytes(program)


def wrong_fuses(app: Path) -> list[str]:
    program = _framework(app).read_bytes()
    at = _fuses_at(program)
    return [what for i, (what, on) in enumerate(FUSES) if on is not None and program[at + i] != ord("1" if on else "0")]


# ---- putting it together ----------------------------------------------------------------------------

def _helper_app(app: Path) -> Path:
    return app / "Contents/Helpers/Assistant.app"


def _other_home() -> str | None:
    """Where a second assistant on this Mac keeps its things. None for the usual one."""
    return str(private_logs.HOME) if os.environ.get("ASSISTANT_HOME") else None


def _shown_as(contents: Path, info: dict, file_name: str, name: str) -> None:
    """Gives an app the assistant's name. macOS shows an app's file name unless
    the app says it has a name for each language, so it says that, and the
    name is the same in all of them. The file name never has to change."""
    info.update({"CFBundleDisplayName": file_name, "CFBundleName": name, "LSHasLocalizedDisplayName": True,
                 "CFBundleDevelopmentRegion": "en"})
    (contents / "Info.plist").write_bytes(plistlib.dumps(info))
    (contents / "Resources" / "en.lproj").mkdir(parents=True, exist_ok=True)
    for language in (contents / "Resources").glob("*.lproj"):
        (language / "InfoPlist.strings").write_bytes(
            plistlib.dumps({"CFBundleDisplayName": name, "CFBundleName": name}))


def assemble(app: Path, name: str) -> None:
    """Electron's app, just unpacked, made into the orb. Everything but the signing."""
    contents = app / "Contents"
    archive = seal(pages(name))
    (contents / "Resources" / "default_app.asar").unlink()
    (contents / "Resources" / "electron.icns").unlink(missing_ok=True)
    (contents / "Resources" / "app.asar").write_bytes(archive)
    os.rename(contents / "MacOS" / "Electron", contents / "MacOS" / "Assistant")

    starter = {k: v.replace("ASSISTANT", name) if isinstance(v, str) else v
               for k, v in plistlib.loads((ORB / "helper" / "Info.plist").read_bytes()).items()}
    info = plistlib.loads((contents / "Info.plist").read_bytes())
    for key in [k for k in info if WANTS.fullmatch(k)] + ["CFBundleIconFile", "NSAppTransportSecurity"]:
        info.pop(key, None)
    info.update({
        "CFBundleExecutable": "Assistant", "CFBundleIdentifier": label("orb"), "LSUIElement": True,
        "CFBundleShortVersionString": "1.0", "CFBundleVersion": "1",
        MICROPHONE: starter[MICROPHONE], "LSApplicationCategoryType": "public.app-category.utilities",
        "ElectronAsarIntegrity": {"Resources/app.asar": {"algorithm": "SHA256", "hash": fingerprint(archive)}}})
    _shown_as(contents, info, ORB_APP.stem, name)
    for part in (contents / "Frameworks").glob("*.app"):     # Electron's own helpers, which draw the page
        inner = part / "Contents" / "Info.plist"
        info = {k: v for k, v in plistlib.loads(inner.read_bytes()).items() if not WANTS.fullmatch(k)}
        info["CFBundleIdentifier"] = label("orb") + ".part"
        inner.write_bytes(plistlib.dumps(info))
    set_fuses(app)

    helper = _helper_app(app) / "Contents"
    (helper / "MacOS").mkdir(parents=True)
    shutil.copyfile(ORB / "helper" / "helper", helper / "MacOS" / "Assistant")
    (helper / "MacOS" / "Assistant").chmod(0o755)
    starter.update({"CFBundleIdentifier": label("program"), "AssistantFolder": str(REPO)})
    if _other_home():
        starter["AssistantHome"] = _other_home()
    _shown_as(helper, starter, "Assistant", name)


# ---- signing -----------------------------------------------------------------------------------------------

_IDENTITY = re.compile(r'^\s*\d+\) ([0-9A-F]{40}) "' + re.escape(CERTIFICATE) + '"', re.M)
_REQUEST = f"""[req]
distinguished_name = who
x509_extensions = what
prompt = no
[who]
CN = {CERTIFICATE}
[what]
basicConstraints = critical,CA:false
keyUsage = critical,digitalSignature
extendedKeyUsage = critical,codeSigning
"""


def _identity() -> str:
    """The certificate made here, or ""."""
    found = _IDENTITY.findall(_must([SECURITY, "find-identity", "-p", "codesigning", LOGIN_KEYCHAIN],
                                    "The Keychain couldn't be looked in"))
    return found[0] if found else ""


def identity(say=print) -> str:
    """The certificate the orb is signed with, made the first time. Its key is
    made here, goes straight into the Keychain, and can't be copied out again."""
    have = _identity()
    if have:
        return have
    say("Making a certificate on this Mac to sign the orb with...")
    with tempfile.TemporaryDirectory(prefix=".signing-", dir=private_logs.owner_only(FOLDER)) as folder:
        t = Path(folder)
        (t / "request").write_text(_REQUEST)
        _must([OPENSSL, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "3650", "-keyout", t / "key",
               "-out", t / "certificate", "-config", t / "request"], "The certificate couldn't be made")
        password = os.urandom(16).hex()       # only for the moment between the two programs
        (t / "password").write_text(password)
        _must([OPENSSL, "pkcs12", "-export", "-inkey", t / "key", "-in", t / "certificate", "-out", t / "Assistant.p12",
               "-passout", f"file:{t / 'password'}"], "The certificate couldn't be packed")
        (t / "key").unlink()
        # macOS asks about the key by this file's name.
        _must([SECURITY, "import", t / "Assistant.p12", "-k", LOGIN_KEYCHAIN, "-f", "pkcs12", "-x", "-P", password,
               "-T", CODESIGN], "The Keychain didn't take the certificate", ASK_WAIT_S)
    have = _identity()
    if not have:
        raise NotBuilt("The Keychain didn't keep the certificate.")
    setup_record.note("keychain", CERTIFICATE, "the certificate the orb is signed with, and its key, in the login "
                      "keychain")
    return have


def sign(app: Path, who: str) -> bool:
    """Inside out. Electron's own parts hold no permission, so they get a
    signature with no name behind it, which needs no key and so no password.
    Whether macOS asked for the password: far too quick for one to be typed
    means it didn't. So Always Allow is noticed at the build after the one it
    was chosen in, since choosing it takes as long as choosing Allow."""
    frameworks = app / "Contents" / "Frameworks"
    inner = frameworks / "Electron Framework.framework" / "Versions" / "A"
    with tempfile.TemporaryDirectory(prefix=".signing-", dir=private_logs.owner_only(FOLDER)) as folder:
        part_may, helper_may, orb_may = (Path(folder) / f"{part}.plist" for part in ("part", "helper", "orb"))
        part_may.write_bytes(plistlib.dumps(PART_MAY))
        helper_may.write_bytes(plistlib.dumps(HELPER_MAY))
        orb_may.write_bytes(plistlib.dumps(PART_MAY | HELPER_MAY))
        how = [CODESIGN, "--force", "--options", "runtime", "--timestamp=none"]
        loose = [*sorted((inner / "Libraries").glob("*.dylib")), *sorted((inner / "Helpers").iterdir()),
                 *sorted(frameworks.glob("*.framework"))]
        what = "Electron's own parts couldn't be signed"
        _must([*how, "--sign", "-", *loose], what)
        _must([*how, "--sign", "-", "--entitlements", part_may, *sorted(frameworks.glob("*.app"))], what)
        what = "The orb wasn't signed. If macOS asked for your password, build again and answer Allow"
        began = time.monotonic()
        for part, may in ((_helper_app(app), helper_may), (app, orb_may)):
            _must([*how, "--sign", "-", "--entitlements", may, part], what)
        unasked = time.monotonic() - began
        # Both at once with the key, so there's as little to answer as there can be.
        began = time.monotonic()
        _must([*how, "--sign", who, "--preserve-metadata=entitlements", _helper_app(app), app], what, ASK_WAIT_S)
        return time.monotonic() - began > unasked + 1


# ---- is it as it was made? ------------------------------------------------------------------------------------

def _signed_by(part: Path) -> str:
    """Which certificate an app says it must always be signed with, or ""."""
    got = _run([CODESIGN, "--display", "--requirements", "-", part])
    found = re.findall(r'certificate leaf = H"([0-9a-fA-F]{40})"', got.stdout + got.stderr)
    return found[0].upper() if len(found) == 1 else ""


def problems(app: Path) -> list[str]:
    """What's wrong with a built orb, in plain words; [] for nothing."""
    if not app.exists():
        return ["the orb isn't built"]
    out = []
    try:
        out += [f"a safety fuse isn't set ({what})" for what in wrong_fuses(app)]
        info = _plist(app / "Contents/Info.plist")
        archive = (app / "Contents/Resources/app.asar").read_bytes()
        if info["ElectronAsarIntegrity"]["Resources/app.asar"]["hash"] != fingerprint(archive):
            out.append("its pages aren't the ones it was sealed with")
        if any(WANTS.fullmatch(k) and k != MICROPHONE for k in info):
            out.append("it could ask for something the orb never needs")
        starter = _plist(_helper_app(app) / "Contents/Info.plist")
        if (starter.get("AssistantFolder"), starter.get("AssistantHome")) != (str(REPO), _other_home()):
            out.append("it was made for an assistant in another folder")
    except NotBuilt as e:
        out.append(str(e))
    except (OSError, ValueError, KeyError, TypeError, struct.error) as e:
        out.append(f"a part of it can't be read ({type(e).__name__})")
    if _run([CODESIGN, "--verify", "--deep", "--strict", app]).returncode:
        out.append("it was changed after it was signed")
    try:
        ours = _identity()
    except NotBuilt as e:
        return [*out, str(e)]
    if not ours or {_signed_by(app), _signed_by(_helper_app(app))} != {ours}:
        out.append("it isn't signed with this Mac's own certificate")
    return out


# ---- building ----------------------------------------------------------------------------------------------------

def _made_from(name: str) -> str:
    """One fingerprint of everything that goes into it."""
    h = hashlib.sha256()
    parts = {**pages(name), "helper": (ORB / "helper" / "helper").read_bytes(),
             "helper plist": (ORB / "helper" / "Info.plist").read_bytes(), "how": Path(__file__).read_bytes(),
             "folder": str(REPO).encode()}
    for k, v in sorted(parts.items()):
        h.update(f"{k}\0{len(v)}\0".encode() + v)
    return h.hexdigest()


def behind() -> bool:
    """Whether the next build would make a different orb from the one here:
    after an update, say, or the assistant's name was changed."""
    try:
        return (FOLDER / "built").read_text().strip() != _made_from(household.load().assistant)
    except OSError:
        return True


@contextlib.contextmanager
def _alone():
    with open(os.open(private_logs.owner_only(FOLDER) / "build.lock", os.O_RDWR | os.O_CREAT, 0o600), "w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise NotBuilt("The orb is already being built.") from None
        yield


@contextlib.contextmanager
def _tidy_if_stopped():
    """Closing the Terminal window, or being told to stop, ends a build the way
    Ctrl-C does, so what it was in the middle of (a key among it) is cleared up."""
    if threading.current_thread() is not threading.main_thread():
        yield                                 # only the main one may say what a signal does
        return
    before = {s: signal.signal(s, signal.default_int_handler) for s in (signal.SIGTERM, signal.SIGHUP)}
    try:
        yield
    finally:
        for s, was in before.items():
            signal.signal(s, was)


def _is_ours(record: Path) -> None:
    """Raises if what's where the orb goes is some other app. A damaged one is
    the orb if one was ever finished here."""
    try:
        ours = _plist(ORB_APP / "Contents/Info.plist").get("CFBundleIdentifier") == label("orb")
    except (OSError, ValueError):
        ours = record.exists()
    if not ours:
        raise NotBuilt(f"There's a different app called {ORB_APP.name} in the Applications folder in your home "
                       "folder, right where the orb goes. Move it somewhere else, then build again.")


def _put_in_place(app: Path) -> None:
    """In one step, so there's a whole orb there at every moment. The one that
    was there ends up where the new one was."""
    if not ORB_APP.exists():
        os.rename(app, ORB_APP)
        return
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.renamex_np(os.fsencode(app), os.fsencode(ORB_APP), ctypes.c_uint(SWAP)):
        raise OSError(ctypes.get_errno(), "the two couldn't trade places")


def build(say=print) -> bool:
    """Builds the orb and puts it in the Applications folder in the owner's
    home. False if there was nothing to do. Raises NotBuilt with the reason,
    and whatever orb was there is untouched."""
    try:
        with _tidy_if_stopped():
            return _build(say)
    except OSError as e:
        raise NotBuilt(f"The orb couldn't be built: {e.strerror or type(e).__name__}. If this Mac's disk is full, "
                       "make some room, then build again.") from None


def _build(say) -> bool:
    if not private_logs.HOME.is_absolute():
        raise NotBuilt("ASSISTANT_HOME has to be a whole path, starting with /.")
    house = household.load()
    if house.problem and household.path().exists():      # or the orb would be renamed to nobody's choice
        raise NotBuilt(f"The household file can't be used: {house.problem}. Put that right, then build again.")
    name = house.assistant
    with _alone():
        made_from, record = _made_from(name), FOLDER / "built"
        for left in [*FOLDER.glob(".signing-*"), *FOLDER.glob(".electron-*")]:      # from a build that was cut off
            shutil.rmtree(left) if left.is_dir() else left.unlink()
        if ORB_APP.exists():
            _is_ours(record)
        if record.exists() and record.read_text().strip() == made_from and not problems(ORB_APP):
            say("The orb is built, and nothing it's made from has changed.")
            return False
        zipped = electron(say)
        ORB_APP.parent.mkdir(mode=0o700, exist_ok=True)
        for left in ORB_APP.parent.glob(f".{ORB_APP.stem}-building-*"):
            shutil.rmtree(left, ignore_errors=True)
        with tempfile.TemporaryDirectory(prefix=f".{ORB_APP.stem}-building-", dir=ORB_APP.parent,
                                         ignore_cleanup_errors=True) as folder:
            t = Path(folder)
            say("Putting the orb together...")
            _must([DITTO, "-x", "-k", zipped, t], "Electron's download couldn't be unpacked")
            app = t / "Electron.app"
            assemble(app, name)
            for notice in ("LICENSE", "LICENSES.chromium.html"):
                shutil.copyfile(t / notice, app / "Contents/Resources" / f"Electron {notice}")
            who = identity(say)
            say("Signing it. " + ASKS_TWICE)
            if not sign(app, who):
                say(f"{ALWAYS_ALLOWED} Any program on this account could now make "
                    "an app that macOS takes for the assistant. To undo that, open Keychain Access, delete "
                    f"\"{CERTIFICATE}\" with its key, and build again; macOS then asks for the assistant's "
                    "permissions once more.")
            wrong = problems(app)
            if wrong:
                raise NotBuilt(f"The new orb didn't pass its own check: {'; '.join(wrong)}.")
            _put_in_place(app)
            private_logs.write(record, made_from + "\n")
            setup_record.note("app", ORB_APP.name, f"the orb, at {ORB_APP}")
        try:
            for part in (ORB_APP, _helper_app(ORB_APP)):
                _run([REGISTER, "-f", part])
        except NotBuilt:                      # it's built all the same
            say("macOS may go on showing the orb's old name until you next log in.")
    say(f"The orb is built: {ORB_APP.name}, in the Applications folder in your home folder.")
    return True


def main(argv: list[str]) -> int:
    if argv == ["check"]:
        wrong = problems(ORB_APP)
        if wrong:
            print(f"Something's wrong with the orb: {'; '.join(wrong)}. Building it again puts it right.")
        elif behind():
            print("The orb works, but what it's made from has changed since. Building it again brings that in.")
        else:
            print("The orb is built, sealed and signed the way it should be.")
        return 1 if wrong or behind() else 0
    if argv:
        print(__doc__.split("\n\n")[-1])
        return 2
    try:
        build()
    except NotBuilt as e:
        print(e)
        return 1
    except KeyboardInterrupt:
        print("Stopped before it was finished. Build again when you're ready.")
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
