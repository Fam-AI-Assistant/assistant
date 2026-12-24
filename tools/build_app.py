# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Makes the iPhone app on this Mac and puts it on the owner's iPhone, in one step.

  .venv/bin/python tools/build_app.py          make it, and put it on the phone that's connected
  .venv/bin/python tools/build_app.py check    what it needs that isn't here yet; makes nothing
  .venv/bin/python tools/build_app.py status   what was made last, and when it runs out

  --team ID          which Apple account's team, if Xcode has more than one
  --account free     or paid: which kind, if Xcode has one of each

Setup's phone step runs this too, and shows what it says. What it does:

  1. Looks for Xcode, the Apple account in it, and the phone. Whatever isn't
     ready is said in plain words, and nothing is made.
  2. Copies ios/ into the assistant's own folder and draws the icon there, so
     the program's folder stays as it came.
  3. Has XcodeGen, brought at one version and checksum, make the project.
  4. Has Xcode make the app under the assistant's own name, signed with the
     owner's Apple account. An account that pays Apple gets the right to be
     pushed to; a free one can't have it, and isn't asked to.
  5. Puts it on the phone, and says when it runs out: Apple's own date, read
     from the app that was just made.

The app's id is made up once and kept (app.json, in the backups too). iOS goes
by it: the same id and the same account keep the phone's key, so an app that's
put on again is still paired. Nothing here signs in to Apple, or sees the
owner's password: Xcode does that.
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import os
import plistlib
import re
import secrets
import shutil
import signal
import subprocess
import sys
import time
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from assistant import downloads, household, json_state, private_logs, setup_record, tray_icon, wake_name  # noqa: E402

# Moving these is a release step: the new version, GitHub's own checksum for
# its xcodegen.zip, then a real build.
XCODEGEN = "2.49.1"
XCODEGEN_SHA256 = "85a9fc411a8d0c1679093b9cd56f6cc4d6b360758eb8a0819cc730e10730f63b"
XCODEGEN_URL = f"https://github.com/yonaskolb/XcodeGen/releases/download/{XCODEGEN}/xcodegen.zip"
XCODEGEN_MOST = 40_000_000
# What runs the listener for the assistant's name on the phone: ONNX Runtime, from Microsoft's own package at NuGet, the
# version LiveKit's own iPhone code uses. Only brought for a household that has a listener.
ENGINE = "1.24.2"
ENGINE_SHA256 = "782564d3d68e87269ea1812cc94710ad06fe014faf093f01a6f89d0bd58719d3"
ENGINE_URL = f"https://api.nuget.org/v3-flatcontainer/microsoft.ml.onnxruntime/{ENGINE}/microsoft.ml.onnxruntime.{ENGINE}.nupkg"
ENGINE_MOST = 200_000_000
ENGINE_PART = "runtimes/ios/native/onnxruntime.xcframework.zip"
ENGINE_KINDS = ("ios-arm64", "ios-arm64_x86_64-simulator")
ENGINE_GOES = "      # The listener's engine goes here (tools/build_app.py).\n"
XCODE_LEAST = 16                              # the first that knows Control Center's buttons

XCODE = Path("/Applications/Xcode.app")
FREE_DAYS = 7
BUILD_WAIT_S, TOOL_WAIT_S = 1800, 120
NOT_IOS = {"build", "xcuserdata"}
ICON = 1024
NEEDS_XCODE = ("Xcode isn't on this Mac. It's Apple's own free app for making apps, and a big download: get it from the App "
               "Store, open it once, agree to its license, and let it add what it needs for iOS.")
SIGN_IN = ("Xcode doesn't have your Apple account yet. In Xcode, open Settings, then Accounts, click the plus, choose Apple "
           "Account and sign in. A free one is fine.")
TRUST = ("If the phone says the developer isn't trusted: on the phone, open Settings, General, VPN & Device Management, choose "
         "your Apple account, and Trust. That's once for each account.")


class NotMade(Exception):
    """Why there's no new app on the phone, in words for the owner."""


# ---- running Apple's tools ------------------------------------------------------------------------------

def _folder() -> Path:
    return private_logs.HOME / "app"


def _surroundings() -> dict:
    """With Xcode's own tools, even if macOS is set to the small command line ones."""
    env = dict(os.environ)
    if not env.get("DEVELOPER_DIR") and XCODE.is_dir():
        env["DEVELOPER_DIR"] = str(XCODE / "Contents/Developer")
    return env


def _run(args: list, wait_s: float = TOOL_WAIT_S, log: Path | None = None) -> subprocess.CompletedProcess:
    args = [str(a) for a in args]
    try:
        if log is None:
            return subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace",
                                  timeout=wait_s, env=_surroundings())
        with open(os.open(log, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as out:
            r = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, timeout=wait_s, env=_surroundings())
        return subprocess.CompletedProcess(args, r.returncode, log.read_text(errors="replace"), "")
    except subprocess.TimeoutExpired:
        raise NotMade(f"{Path(args[0]).name} didn't finish. If macOS is asking for a password, answer it, then try again.") from None
    except OSError as e:
        raise NotMade(f"{Path(args[0]).name} couldn't be run ({type(e).__name__}).") from None


# ---- what has to be here first ---------------------------------------------------------------------------------

def xcode() -> int:
    """Its version. NotMade if there's none that can be used."""
    if "DEVELOPER_DIR" not in _surroundings() and "Xcode" not in _run(["/usr/bin/xcode-select", "-p"]).stdout:
        raise NotMade(NEEDS_XCODE)
    got = _run(["/usr/bin/xcodebuild", "-version"])
    if "license" in got.stdout + got.stderr:
        raise NotMade("Open Xcode once and agree to its license, then try again.")
    found = re.search(r"^Xcode (\d+)", got.stdout, re.M)
    if got.returncode or not found:
        raise NotMade("Xcode is here but won't start. Open it once, let it finish what it asks to add, then try again.")
    if int(found[1]) < XCODE_LEAST:
        raise NotMade(f"This Xcode is version {found[1]}, and the app needs {XCODE_LEAST} or later. Update it in the App Store.")
    return int(found[1])


@dataclass(frozen=True)
class Team:
    """The owner's own account, as Xcode knows it to Apple."""
    id: str
    name: str
    free: bool


def teams() -> list[Team]:
    """The Apple accounts Xcode is signed in with. Read from its settings, which have no password in them."""
    got = _run(["/usr/bin/defaults", "export", "com.apple.dt.Xcode", "-"])
    try:
        listed = plistlib.loads(got.stdout.encode()).get("IDEProvisioningTeamByIdentifier") if got.returncode == 0 else None
    except Exception:                         # a damaged file can raise almost anything from plistlib
        listed = None
    out = {}
    for account in (listed.values() if isinstance(listed, dict) else ()):
        for t in account if isinstance(account, list) else ():
            if isinstance(t, dict) and re.fullmatch(r"[A-Z0-9]{10}", str(t.get("teamID"))):
                out[t["teamID"]] = Team(t["teamID"], str(t.get("teamName") or "no name"), bool(t.get("isFreeProvisioningTeam")))
    return list(out.values())


def team(asked: str = "", account: str = "") -> Team:
    """The one to sign with: the one asked for, or one of the kind asked for, the one from last time if there are two."""
    there = teams()
    if not there:
        raise NotMade(SIGN_IN)
    before = record().get("team")
    kind = [t for t in there if account == ("free" if t.free else "paid")] or there
    for found in ([t for t in there if t.id == asked],) if asked else ([t for t in kind if t.id == before], kind):
        if len(found) == 1:
            return found[0]
    if asked:
        raise NotMade(f"Xcode has no team {asked}. It has: {_listed(there)}.")
    raise NotMade(f"Xcode has more than one Apple team: {_listed(there)}. In Terminal, in the assistant's folder, say which: "
                  ".venv/bin/python tools/build_app.py --team and its id.")


def _listed(there: list[Team]) -> str:
    return ", ".join(f"{t.name}, {'free' if t.free else 'paid'} ({t.id})" for t in there)


@dataclass(frozen=True)
class Phone:
    udid: str
    name: str


def phone() -> Phone:
    """The iPhone or iPad to put it on: the one on the cable, or the only one Xcode reaches over Wi-Fi."""
    out = _folder() / "phones.json"
    out.unlink(missing_ok=True)
    _run(["/usr/bin/xcrun", "devicectl", "list", "devices", "--timeout", "20", "--json-output", out])
    try:
        rows = json.loads(out.read_text())["result"]["devices"]
    except (OSError, ValueError, KeyError, TypeError):
        raise NotMade("Xcode couldn't say which phones are connected. Open Xcode once, then try again.") from None
    finally:
        out.unlink(missing_ok=True)
    cable, air, others = [], [], []
    for row in rows if isinstance(rows, list) else ():
        about, at, how = (row.get(k) or {} for k in ("hardwareProperties", "connectionProperties", "deviceProperties"))
        if about.get("reality") != "physical" or about.get("platform") != "iOS" or not about.get("udid"):
            continue
        it = Phone(str(about["udid"]), str(how.get("name") or about.get("marketingName") or "your phone")), at.get("pairingState"), how.get("developerModeStatus")
        if at.get("transportType") == "wired":
            cable.append(it)
        elif at.get("tunnelState") != "unavailable" and at.get("transportType") == "localNetwork":
            air.append(it)
        else:
            others.append(it)
    here = cable or air
    if not here:
        raise NotMade("No iPhone is connected. Plug it in to this Mac with a cable, unlock it, and tap Trust if it asks.")
    if len(here) > 1:
        raise NotMade(f"More than one is connected: {', '.join(p.name for p, *_ in here)}. " + (
            "Unplug all but the one it's for." if cable else "Plug in the one it's for."))
    it, paired, ready = here[0]
    if paired != "paired":
        raise NotMade(f"This Mac and {it.name} don't know each other yet. Unlock it, tap Trust and type its passcode.")
    if ready == "disabled":
        raise NotMade(f"Developer Mode is off on {it.name}, and iOS runs an app made at home only with it on. On the phone: Settings, "
                      "Privacy & Security, Developer Mode, near the end. It restarts, then asks once more.")
    return it


# ---- what's kept ---------------------------------------------------------------------------------------------------

def _path() -> Path:
    return private_logs.HOME / "app.json"


def record() -> dict:
    """What was made last: "id", "build", "team", "free", "version", "made", "ends", "phone"."""
    got = json_state.read(_path(), {})
    return got if isinstance(got, dict) else {}


def _keep(**new) -> dict:
    now = {**record(), **new}
    private_logs.owner_only(private_logs.HOME)
    json_state.write(_path(), now)
    return now


# ---- making it ----------------------------------------------------------------------------------------------------------

def drawn(size: int = ICON) -> bytes:
    """The app's icon: the orb as the menu bar has it (tray_icon.py), lit, on the dark."""
    import numpy as np
    at = (np.arange(size) + 0.5) * 24 / size - 12                          # 24 across, so there's a margin
    x, y = at[None, :], at[:, None]
    r, moon, dot = np.hypot(x, y), np.hypot(x - 5, y + 5), 24 / size

    def within(d):                            # how much of each dot is on the inside of an edge, `d` away from it
        return np.clip(0.5 - d / dot, 0, 1)
    ring = within(np.abs(r - 7) - 0.7) * (1 - within(moon - 2.7))
    points = np.sqrt(np.abs(x)) + np.sqrt(np.abs(y)) - 4.6 ** 0.5
    star = within(points / np.maximum(np.hypot(1 / (2 * np.sqrt(np.abs(x) + 1e-6)), 1 / (2 * np.sqrt(np.abs(y) + 1e-6))), 1e-6))
    shape = np.maximum(np.maximum(ring, star), within(moon - 1.6))[..., None]
    glow = np.exp(-(r / 6.5) ** 2)[..., None]
    dark, light = np.array([10, 14, 34.0]), np.array([38, 74, 150.0])
    ground = dark + (light - dark) * glow * 0.9
    lit = np.array([150, 214, 255.0]) + (np.array([255, 255, 255.0]) - np.array([150, 214, 255.0])) * np.exp(-(r / 4) ** 2)[..., None]
    dots = np.round(ground + (lit - ground) * shape).astype(np.uint8)
    lines = np.zeros((size, 1 + 3 * size), np.uint8)                       # each line begins with a 0: nothing done to it
    lines[:, 1:] = dots.reshape(size, -1)
    return tray_icon.packed(size, 2, lines.tobytes(), 9)


def _entitlements(path: Path, free: bool) -> None:
    """What the app may ask Apple for. The file it comes with asks for nothing, which is all a free account can sign."""
    if not free:
        path.write_bytes(plistlib.dumps({"aps-environment": "development"}))


def engine() -> Path:
    """What runs the listener, checked before each use, as Xcode wants it."""
    folder = private_logs.owner_only(_folder())
    kept = folder / f"onnxruntime-{ENGINE}.nupkg"
    if not kept.exists() or downloads.sha256(kept) != ENGINE_SHA256:
        try:
            downloads.fetch(ENGINE_URL, ENGINE_SHA256, kept, ENGINE_MOST)
        except downloads.Failed as e:
            raise NotMade(f"What listens for the assistant's name on the phone {e}.") from None
    out = folder / "engine"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir()
    with zipfile.ZipFile(kept) as z:
        (out / "it.zip").write_bytes(z.read(ENGINE_PART))
        (out / "LICENSE").write_bytes(z.read("LICENSE"))
        (out / "NOTICES").write_bytes(z.read("ThirdPartyNotices.txt"))
    with zipfile.ZipFile(out / "it.zip") as z:
        z.extractall(out)
    (out / "it.zip").unlink()
    at = out / "onnxruntime.xcframework"
    for kind in ENGINE_KINDS:                  # it comes without what lets Swift use it
        modules = at / kind / "onnxruntime.framework" / "Modules"
        modules.mkdir()
        (modules / "module.modulemap").write_text('framework module onnxruntime {\n  header "onnxruntime_c_api.h"\n  export *\n  link "c++"\n}\n')
    return at


def _listener(to: Path, say=print) -> None:
    """The listener for the assistant's name, with what runs it. Without one, the app has neither."""
    model = wake_name.for_the_app()
    if model is None:
        return
    say("Putting in what listens for the assistant's name. The first time, what runs it is a download of about 125 MB.")
    shutil.move(engine(), to / "onnxruntime.xcframework")
    app = to / "AssistantApp"
    shutil.copyfile(model, app / "WakeListener.onnx")
    (app / "WakeListener.json").write_text(json.dumps({"name": wake_name.record()["name"], "id": wake_name.record()["sha256"][:12]}))
    for part, name in (("LICENSE", "WakeEngine-LICENSE.txt"), ("NOTICES", "WakeEngine-NOTICES.txt")):
        shutil.move(_folder() / "engine" / part, app / name)               # its license asks to go wherever it goes
    spec = to / "project.yml"
    text = spec.read_text(encoding="utf-8")
    if text.count(ENGINE_GOES) != 1:
        raise NotMade("The app's project has no place for what listens for the name. The program's files may be from different versions.")
    spec.write_text(text.replace(ENGINE_GOES, "      - framework: onnxruntime.xcframework\n        embed: false\n      - sdk: CoreML.framework\n"),
                    encoding="utf-8")


def lay_out(free: bool, say=print) -> Path:
    """ios/, copied to where it's made, with what's this household's own put in."""
    to = _folder() / "ios"
    shutil.rmtree(to, ignore_errors=True)
    shutil.copytree(REPO / "ios", to, ignore=lambda _, names: [n for n in names if n in NOT_IOS or n.endswith(".xcodeproj")])
    icon = to / "AssistantApp/Assets.xcassets/AppIcon.appiconset"
    icon.mkdir(parents=True)
    (icon / "icon.png").write_bytes(drawn())
    (icon / "Contents.json").write_text(json.dumps({"images": [
        {"filename": "icon.png", "idiom": "universal", "platform": "ios", "size": f"{ICON}x{ICON}"}],
        "info": {"author": "xcode", "version": 1}}))
    _entitlements(to / "AssistantApp/AssistantApp.entitlements", free)
    _listener(to, say)
    return to


def xcodegen() -> Path:
    """The program that makes the project, checked before each use."""
    folder = private_logs.owner_only(_folder())
    kept = folder / f"xcodegen-{XCODEGEN}.zip"
    if not kept.exists() or downloads.sha256(kept) != XCODEGEN_SHA256:
        try:
            downloads.fetch(XCODEGEN_URL, XCODEGEN_SHA256, kept, XCODEGEN_MOST)
        except downloads.Failed as e:
            raise NotMade(f"XcodeGen, which makes the app's project, {e}.") from None
    out = folder / "xcodegen"
    shutil.rmtree(out, ignore_errors=True)    # unpacked afresh, so what runs is what was checked
    with zipfile.ZipFile(kept) as z:
        z.extractall(folder)
    program = out / "bin" / "xcodegen"
    if not program.is_file():
        raise NotMade("XcodeGen didn't come the way it should have.")
    program.chmod(0o755)
    return program


def settings(name: str, app_id: str, build: int, whose: Team) -> list[str]:
    """What's this household's own, for Xcode's command line, where it counts over the project's stand-ins.
    A dollar sign would have Xcode put something else in its place."""
    return [f"ASSISTANT_NAME={' '.join(name.replace('$', ' ').split()) or 'Assistant'}", f"ASSISTANT_BUNDLE_ID={app_id}",
            f"CURRENT_PROJECT_VERSION={build}", f"DEVELOPMENT_TEAM={whose.id}", "CODE_SIGN_STYLE=Automatic",
            "ASSETCATALOG_COMPILER_APPICON_NAME=AppIcon"]


# What went wrong, by what Xcode or the phone says of it. The first that fits.
MEANS = (
    (r"No Accounts?\b|No Account for Team|Unable to log in|session has expired|authentication failed", SIGN_IN.replace(
        "doesn't have your Apple account yet", "isn't signed in to your Apple account any more, or never was")),
    (r"Program License Agreement|PLA Update", "Apple has a new agreement for you to accept. Sign in at developer.apple.com/account, accept "
     "it, then try again."),
    (r"maximum App ID limit|maximum number of App IDs", "A free Apple account can have ten app ids at a time, and yours are used up. Each "
     "one is given back after seven days, so try again then."),
    (r"maximum number of (?:installed )?apps|ApplicationVerificationFailed[\s\S]*free", "A phone can have three apps made with free "
     "accounts on it at a time. Delete one of them, then try again."),
    (r"maximum number of (?:registered )?\w* ?devices", "That Apple account has all the devices it may have. On a free one they're given "
     "back after seven days."),
    (r"errSecInternalComponent|User interaction is not allowed|errSecAuthFailed", "macOS wouldn't let Xcode use your signing key. Try again, "
     "stay at the Mac, and when it asks for your login password, type it and choose Allow."),
    (r"iOS [\d.]+ is not installed|platform is not installed", "Xcode doesn't have its iOS part yet. In Xcode, open Settings, Components, and "
     "get iOS. It's a big download."),
    (r"Developer Mode disabled|developer mode is (?:not enabled|disabled)", "Developer Mode is off on the phone. On it: Settings, Privacy & "
     "Security, Developer Mode."),
    (r"device (?:is|was) locked|passcode[- ]protected|Unlock .* to Continue", "The phone is locked. Unlock it, leave it on, and try again."),
    (r"not have enough (?:free )?(?:space|storage)|insufficient (?:space|storage)", "The phone doesn't have the room for it."),
    (r"Unable to find a (?:device|destination)|device (?:is not|was not) (?:available|connected)|not available because", "The phone went away. "
     "Leave it plugged in and unlocked, and try again."),
    (r"error:.*(?:No profiles for|provisioning profile)", "Apple didn't give the app its papers. In Xcode, open Settings, "
     "Accounts, and see that your account is there and has no warning beside it. Then try again."),
)


def why(said: str, log: Path) -> str:
    for looks, means in MEANS:
        if re.search(looks, said, re.I):
            return means
    first = re.search(r"error: (.+)", said)
    return (f"It didn't work{': ' + first[1].strip()[:300].rstrip('.') if first else ''}. All of what Xcode said is in {log}")


def _old_papers(app_id: str) -> list[Path]:
    """The ones Xcode kept for this app. They'd be used again until they're over themselves, and a new app would run
    out as soon as the one before it."""
    out = []
    for folder in ("Library/Developer/Xcode/UserData/Provisioning Profiles", "Library/MobileDevice/Provisioning Profiles"):
        for p in (Path.home() / folder).glob("*.mobileprovision"):
            with contextlib.suppress(OSError, ValueError):
                its = (_papers(p).get("Entitlements") or {}).get("application-identifier", "").partition(".")[2]
                if its in (app_id, f"{app_id}.widgets"):
                    out.append(p)
    return out


def _papers(path: Path) -> dict:
    """What a provisioning profile says. ValueError if it can't be read."""
    data = path.read_bytes()
    begins, ends = data.find(b"<?xml"), data.find(b"</plist>")
    try:
        got = plistlib.loads(data[begins:ends + 8]) if 0 <= begins < ends else None
    except Exception as e:
        raise ValueError(type(e).__name__) from None
    if not isinstance(got, dict):
        raise ValueError("no papers in it")
    return got


def runs_out(app: Path) -> int:
    """When iOS stops opening it, by Apple's date in the app itself. 0 if it doesn't say."""
    try:
        got = _papers(app / "embedded.mobileprovision").get("ExpirationDate")
    except (OSError, ValueError):
        return 0
    return round(got.replace(tzinfo=timezone.utc).timestamp()) if isinstance(got, datetime) else 0


def on(at: float) -> str:
    return f"{datetime.fromtimestamp(at):%A, %B %-d at %-I:%M %p}"


@contextlib.contextmanager
def _alone():
    private_logs.owner_only(private_logs.HOME)
    with open(os.open(private_logs.owner_only(_folder()) / "building.lock", os.O_RDWR | os.O_CREAT, 0o600), "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise NotMade("The app is being made already, in another window. Wait for that one.") from None
        yield


def ready(asked: str = "", account: str = "") -> tuple[Team, Phone]:
    xcode()
    return team(asked, account), phone()


def make(whose: Team, to: Phone, say=print) -> Path:
    """The app, made and signed for this phone."""
    name, was = household.assistant_name(), record()
    app_id = was.get("id") or f"local.assistant.a{secrets.token_hex(5)}"
    # Written down before Apple hears of it: a free account can only have ten.
    now = _keep(id=app_id, build=int(was.get("build") or 0) + 1)
    say("Getting the app's files ready...")
    at = lay_out(whose.free, say)
    log = _folder() / "xcodegen.log"
    if _run([xcodegen(), "--quiet", "--spec", at / "project.yml", "--project", at], log=log).returncode:
        raise NotMade(f"The app's project couldn't be made. What it said is in {log}")
    for p in _old_papers(app_id):
        p.unlink(missing_ok=True)
    say(f"Making {name} for {to.name}. The first time takes several minutes. If macOS asks for your login password so that codesign "
        "can use a key, type it and choose Allow.")
    log, built = _folder() / "xcode.log", _folder() / "made"
    app = built / "Build/Products/Release-iphoneos/AssistantApp.app"
    shutil.rmtree(built, ignore_errors=True)
    got = _run(["/usr/bin/xcodebuild", "build", "-project", at / "AssistantApp.xcodeproj", "-scheme", "AssistantApp", "-configuration",
                "Release", "-destination", f"id={to.udid}", "-destination-timeout", "60", "-derivedDataPath", built, "-allowProvisioningUpdates",
                "-allowProvisioningDeviceRegistration", *settings(name, app_id, now["build"], whose)], BUILD_WAIT_S, log)
    if got.returncode or not app.is_dir():
        raise NotMade(why(got.stdout, log))
    setup_record.note("folder", "the iPhone app", f"{_folder()}: what it's made from and with; it can be deleted, and is made again")
    setup_record.note("elsewhere", "the iPhone app", "on your phone: delete it there. Your Apple account has an app id for it, "
                      f"{app_id}, and your login keychain the certificate Xcode made to sign it")
    return app


def put_on(app: Path, to: Phone, say=print) -> None:
    say(f"Putting it on {to.name}. Keep it unlocked...")
    log = _folder() / "phone.log"
    got = _run(["/usr/bin/xcrun", "devicectl", "device", "install", "app", "--device", to.udid, app], 600, log)
    if got.returncode:
        raise NotMade(why(got.stdout, log))


def opened(to: Phone) -> bool:
    """Opens it there, if it will: so the Mac hears from it. It's on the phone either way."""
    try:
        return _run(["/usr/bin/xcrun", "devicectl", "device", "process", "launch", "--device", to.udid, record()["id"]], 60,
                    _folder() / "opened.log").returncode == 0
    except NotMade:
        return False


@contextlib.contextmanager
def _put_away():
    """What Xcode made goes once it's on the phone, or won't: it's big, and other accounts could read some of it by
    how Xcode saves it. The rest is closed to them, as all of the assistant's own folder is."""
    try:
        yield
    finally:
        shutil.rmtree(_folder() / "made", ignore_errors=True)
        private_logs.tighten(_folder())


def build(asked: str = "", account: str = "", say=print) -> str:
    """All of it. What to tell the owner once it's there."""
    with _alone(), _put_away():
        say("Looking at Xcode, your Apple account and the phone...")
        whose, to = ready(asked, account)
        if account and account != ("free" if whose.free else "paid"):
            say(f"Xcode is signed in with a {'free' if whose.free else 'paid'} Apple account, so that's the one it's made with.")
        app = make(whose, to, say)
        ends = runs_out(app)
        put_on(app, to, say)
        _keep(team=whose.id, free=whose.free, version=_version(), made=round(time.time()), ends=ends, phone=to.name)
        out = f"It's on {to.name}" + (", and open there." if opened(to) else ". Open it there once, so this Mac hears from it. " + TRUST)
        if ends:
            out += f" It runs until {on(ends)}" + (", because a free Apple account's apps last a week. You're reminded the day before."
                                                   if whose.free else ".")
        if whose.free:
            out += " " + LOSES
        return out


LOSES = ("With a free account the assistant can't push to the phone. Reminders still ring there, once the phone has them, but anything "
         "unexpected reaches you by email while the app is closed. If you're on the family map, your dot stops when the app runs out, "
         "until it's put on again.")


def _version() -> str:
    found = re.search(r'^version = "([^"]+)"', (REPO / "pyproject.toml").read_text(), re.M)
    return found[1] if found else ""


def status() -> str:
    got = record()
    if not got.get("made"):
        return "The app hasn't been put on a phone from this Mac yet."
    ends = got.get("ends") or 0
    return (f"Version {got.get('version')} ({got.get('build')}) was put on {got.get('phone')} on {on(got['made'])}, with a "
            f"{'free' if got.get('free') else 'paid'} Apple account." + (
                f" It {'ran out' if ends <= time.time() else 'runs until'} {'on ' if ends <= time.time() else ''}{on(ends)}." if ends else ""))


def main(argv: list[str]) -> int:
    asks = argparse.ArgumentParser(description="Makes the iPhone app and puts it on your iPhone.")
    asks.add_argument("what", nargs="?", choices=("check", "status"))
    asks.add_argument("--team", default="")
    asks.add_argument("--account", choices=("free", "paid"), default="")
    got = asks.parse_args(argv)
    if sys.platform != "darwin":
        print("The app can only be made on a Mac.")
        return 1

    def say(words: str) -> None:
        print(words, flush=True)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))      # setup's stop: what was begun is still put away
    try:
        if got.what == "status":
            say(status())
        elif got.what == "check":
            private_logs.owner_only(_folder())
            whose, to = ready(got.team, got.account)
            say(f"All here: Xcode, a {'free' if whose.free else 'paid'} Apple account, and {to.name}.")
        else:
            say(build(got.team, got.account, say))
    except NotMade as e:
        say(str(e))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
