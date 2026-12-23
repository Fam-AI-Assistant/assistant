# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Building the orb: the sealed pages, the fuses, the names, and the signing.

Nothing here downloads, signs or opens anything: a small made-up Electron and a
stand-in for macOS's own programs take their places. What only a real Mac can
show (the questions macOS asks, and the window) is checked by hand on a clean
one, and `python -m assistant.orb_build check` reads a real built orb."""
import contextlib
import hashlib
import io
import json
import plistlib
import re
import shutil
import signal
import struct
import subprocess
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)

from assistant import downloads, household, orb_build as o, tray_icon

ORB = o.REPO / "orb"
WIRE = b"101100011"                           # the fuses as Electron ships them


def framework(wire=WIRE, version=1, length=None) -> bytes:
    return b"code" + o.FUSE_MARK + bytes([version, len(wire) if length is None else length]) + wire + b"\0more code"


def made_up_electron(folder: Path) -> Path:
    """What Electron's download unpacks to, as far as the builder looks."""
    app = folder / "Electron.app"
    contents = app / "Contents"
    for d in ("MacOS", "Resources/en.lproj", "Resources/fr.lproj", "Frameworks/Mantle.framework"):
        (contents / d).mkdir(parents=True)
    f = o._framework(app)
    for d in ("Libraries", "Helpers"):
        (f.parent / d).mkdir(parents=True)
    f.write_bytes(framework())
    (f.parent / "Libraries" / "libffmpeg.dylib").write_bytes(b"x")
    (contents / "MacOS" / "Electron").write_bytes(b"program")
    (contents / "Resources" / "default_app.asar").write_bytes(b"theirs")
    (contents / "Resources" / "electron.icns").write_bytes(b"theirs")
    wants = {f"NS{w}UsageDescription": "This app needs it" for w in
             ("Microphone", "Camera", "AudioCapture", "BluetoothAlways", "BluetoothPeripheral")}
    plist = {"CFBundleExecutable": "Electron", "CFBundleIdentifier": "com.example.electron",
             "CFBundleIconFile": "electron.icns", "NSAppTransportSecurity": {"NSAllowsArbitraryLoads": True},
             "LSMinimumSystemVersion": "13.0", **wants}
    (contents / "Info.plist").write_bytes(plistlib.dumps(plist))
    for name in ("Electron Helper", "Electron Helper (Renderer)"):
        inner = contents / "Frameworks" / f"{name}.app" / "Contents"
        inner.mkdir(parents=True)
        (inner / "Info.plist").write_bytes(plistlib.dumps({"CFBundleExecutable": name, "LSUIElement": True, **wants}))
    for notice in ("LICENSE", "LICENSES.chromium.html"):
        (folder / notice).write_text("their notice")
    return app


class StandIn:
    """macOS's own programs. `no` holds the first words of what goes wrong."""

    def __init__(self):
        self.ran, self.certificates, self.no, self.key_files, self.signed_by = [], [], set(), [], ""

    def __call__(self, args, wait_s=120):
        words = [str(a) for a in args]
        self.ran.append(words)
        program, out = Path(words[0]).name, ""
        if program == "ditto":
            made_up_electron(Path(words[-1]))
        elif program == "openssl":
            for flag in ("-keyout", "-out"):
                if flag in words:
                    Path(words[words.index(flag) + 1]).write_text("made up")
        elif words[1] == "find-identity":
            out = "".join(f'  {n}) {c} "{o.CERTIFICATE}" (CSSMERR_TP_NOT_TRUSTED)\n'
                          for n, c in enumerate(self.certificates, 1))
        elif words[1] == "import":
            self.key_files.append(Path(words[2]).parent)
            self.left_with_it = {p.name for p in Path(words[2]).parent.iterdir()}
            self.certificates.append(f"{0xAB + len(self.key_files):02X}" * 20)
        elif "--display" in words:
            out = f'designated => identifier "x" and certificate leaf = H"{self.signed_by.lower()}"'
        elif "--preserve-metadata=entitlements" in words:
            self.signed_by = words[words.index("--sign") + 1]
        bad = any(n in words for n in self.no)
        return subprocess.CompletedProcess(words, 1 if bad else 0, "" if bad else out, "")


class Sealed(unittest.TestCase):
    def test_each_file_is_where_the_list_says(self):
        files = {"a.js": b"one", "b.css": b"", "c.html": "caf\u00e9".encode() * 999}
        archive = o.seal(files)
        four, whole, inner, length = struct.unpack_from("<4I", archive)
        self.assertEqual((four, whole - inner, inner - 4 - length < 4, whole % 4), (4, 4, True, 0))
        listed = json.loads(archive[16:16 + length])["files"]
        self.assertEqual(list(listed), list(files))
        for name, data in files.items():
            at = 8 + whole + int(listed[name]["offset"])
            self.assertEqual(archive[at:at + listed[name]["size"]], data)
            digest = hashlib.sha256(data).hexdigest()
            self.assertEqual((listed[name]["integrity"]["hash"], listed[name]["integrity"]["blocks"]), (digest, [digest]))
        self.assertEqual(o.fingerprint(archive), hashlib.sha256(archive[16:16 + length]).hexdigest())

    def test_any_change_to_a_page_changes_the_fingerprint(self):
        self.assertNotEqual(o.fingerprint(o.seal({"a": b"one"})), o.fingerprint(o.seal({"a": b"two"})))

    def test_everything_a_page_loads_is_in_it(self):
        files = o.pages("Juniper")
        self.assertEqual(json.loads(files["package.json"])["main"], "main.js")
        self.assertEqual(json.loads(files["built.json"])["name"], "Juniper")
        served = set(re.findall(r'^  "([\w.-]+)": "', files["main.js"].decode(), re.M))
        ours = {"main.js", "state.js", "preload.js", "tray.js", *tray_icon.SIZES}      # these run beside the page, never in it
        self.assertEqual({n for n in files if not n.endswith(".json")} - ours, served)
        for name in served:
            text = files[name].decode()
            if name.endswith(".js"):          # a script loads nothing at all
                self.assertNotRegex(text, r"\bfetch\(|\bimport\b|XMLHttpRequest|WebSocket|\bWorker\(|\.src\b")
                # but for a picture, by its own name, which main.js gives only while it's up
                self.assertEqual(re.findall(r'setAttribute\("(?:src|href)".*', text),
                                 ['setAttribute("src", `picture/${id}${small ? ".small" : ""}.jpg`);'] if name == "panel.js" else [], name)
                continue
            for loaded in re.findall(r'(?:src|href)="([^"]+)"|url\(([^)]+)\)', text):
                self.assertIn("".join(loaded), served)
            self.assertNotIn("://", text)

    def test_every_page_of_the_orb_is_packed(self):
        """A page added to orb/ and forgotten here would be missing on their Mac."""
        self.assertEqual({p.name for p in ORB.iterdir() if p.is_file() and not p.name.startswith(".")}, set(o.PAGES))

    def test_the_menu_bars_icon_is_the_one_that_was_looked_at(self):
        """Changed on purpose, look at it again before changing these."""
        self.assertEqual([hashlib.sha256(data).hexdigest()[:16] for data in tray_icon.drawn().values()],
                         ["e7060fc7e5dfe59f", "f16f4353d03dc09f"])
        made = o.pages("Juniper")
        self.assertEqual({name: made[name] for name in tray_icon.SIZES}, tray_icon.drawn())
        self.assertIn('"trayTemplate.png"', (ORB / "main.js").read_text())

    def test_its_locks_are_there(self):
        main = (ORB / "main.js").read_text()
        for lock in ("contextIsolation: true", "sandbox: true", "nodeIntegration: false", "devTools: false",
                     "app.enableSandbox()", "if (process.argv.length > 1) process.exit(1)",
                     "setPermissionRequestHandler((_wc, _what, answer) => answer(false))",
                     "setPermissionCheckHandler(() => false)", "default-src 'none'", "connect-src 'none'",
                     'cancel: !d.url.startsWith("orb://app/")', 'setWindowOpenHandler(() => ({ action: "deny" }))',
                     'wc.on("will-navigate", (e) => e.preventDefault())', "setContentProtection(true)"):
            self.assertIn(lock, main)
        for never in ("shell.", "openExternal", "crashReporter", "http:", "https:", "execFile", "execSync", "fork(", "unsafe-"):
            self.assertNotIn(never, main)

    def test_whatever_its_page_says_is_checked(self):
        main = (ORB / "main.js").read_text()
        heard = main[main.index("function fromTheOrb"):].split("ipcMain.on(")[1:]
        self.assertEqual(len(heard), 17)
        for one in heard:
            self.assertTrue(any(check in one for check in ("fromTheOrb(e)", "from(e, cards, CARDS_PAGE)",
                                                           "from(e, install, INSTALL_PAGE)",
                                                           "from(e, setup.win, SETUP_PAGE)", "panelOf(e)")), one[:80])
        self.assertIn("find(([which, p]) => from(e, p.win, PANELS[which].page))", main)
        pages = main[main.index("const PANELS = {"):].split("};")[0]
        self.assertEqual(re.findall(r"^  (\w+): \{.* page: (\w+) \},$", pages, re.M), [
            ("document", "PANEL_PAGE"), ("conversation", "PANEL_PAGE"), ("pictures", "PANEL_PAGE"), ("usage", "PANEL_PAGE"),
            ("looks", "LOOKS_PAGE")])
        preload = (ORB / "preload.js").read_text()
        said = set(re.findall(r'ipcRenderer\.send\("([\w-]+)"', preload))
        self.assertEqual(said, set(re.findall(r'ipcMain\.on\("([\w-]+)"', main)))
        # Each page is given one thing: a way to hear what to show. It can't say anything.
        given = [g[:g.index("\n  });")] for g in preload.split("contextBridge.exposeInMainWorld")[1:]]
        self.assertEqual(len(given), 6)
        for one in given:
            self.assertEqual(re.findall(r"^    (\w+):", one, re.M), ["hear"])
            self.assertNotIn(".send(", one)

    def test_it_can_start_two_programs_and_nothing_else(self):
        """What it starts is fixed when it's built; a page only says which of four words."""
        main = (ORB / "main.js").read_text()
        self.assertEqual((main.count("child_process"), main.count("spawn(")), (1, 1))
        self.assertIn('spawn(path.join(BUILT.folder, ".venv", "bin", "python"), ["-m", ...MAY_START[what]],', main)
        table = main[main.index("const MAY_START = {"):].split("};")[0]
        self.assertEqual(re.findall(r"^  (\w+): (\[.*\]),$", table, re.M), [
            ("again", '["assistant.install_steps", "again"]'), ("rename", '["assistant.install_steps", "rename"]'),
            ("wake", '["assistant.install_steps", "wake"]'),
            ("setup", '["assistant.setup_window"]')])
        self.assertIn("if (!Object.hasOwn(MAY_START, what) ||", main)
        self.assertEqual(re.findall(r"\brun\((\S+)", main), ["what,", "what,", '"setup",'])     # itself, the card's, setup's
        for name in o.PAGES:
            if name != "main.js":
                self.assertNotIn("child_process", (ORB / name).read_text())

    def test_only_a_real_pointer_counts(self):
        """A page can send itself made-up clicks."""
        preload = (ORB / "preload.js").read_text()
        self.assertEqual(preload.count("addEventListener("), 1)
        self.assertIn("addEventListener(what, (e) => { if (e.isTrusted) then(e); })", preload)


class Fuses(unittest.TestCase):
    def app(self, program: bytes) -> Path:
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder)
        f = o._framework(folder)
        f.parent.mkdir(parents=True)
        f.write_bytes(program)
        return folder

    def test_every_one_is_set_and_nothing_else_moves(self):
        app = self.app(framework())
        self.assertEqual(len(o.wrong_fuses(app)), 6)
        o.set_fuses(app)
        self.assertEqual(o.wrong_fuses(app), [])
        self.assertEqual(o._framework(app).read_bytes(), framework(b"000011001"))

    def test_one_turned_back_is_noticed(self):
        for i, (what, on) in enumerate(o.FUSES):
            wire = bytearray(b"000011001")
            wire[i] ^= 1
            self.assertEqual(o.wrong_fuses(self.app(framework(bytes(wire)))), [] if on is None else [what])

    def test_ones_it_doesnt_know_are_refused(self):
        for program in (b"none", framework() * 2, framework(version=2), framework(WIRE + b"1"),
                        framework(WIRE[:-1]), framework(b"r01100011")):
            with self.assertRaises(o.NotBuilt):
                o.set_fuses(self.app(program))


class Helper(unittest.TestCase):
    program = (ORB / "helper" / "helper").read_bytes()

    def test_its_the_source_beside_it_compiled(self):
        source = hashlib.sha256((ORB / "helper" / "helper.c").read_bytes()).hexdigest()
        self.assertIn(f"helper.c sha256:{source}".encode(), self.program)

    def test_somebody_looked_at_it(self):
        reviewed = json.loads((o.REPO / "reviewed-binaries.json").read_text())
        self.assertIn(hashlib.sha256(self.program).hexdigest(), reviewed)

    def test_nothing_of_the_mac_it_was_made_on_is_in_it(self):
        self.assertNotIn(b"/Users/", self.program)

    def test_it_doesnt_take_its_starters_word_for_whose_account_this_is(self):
        """Another app could start it with a home folder of its own, holding its own settings."""
        source = (ORB / "helper" / "helper.c").read_text()
        self.assertEqual(set(re.findall(r'getenv\("(\w+)"\)', source)), {"LANG", "__CF_USER_TEXT_ENCODING"})
        self.assertNotIn("getenv(", re.sub(r'getenv\("\w+"\)', "", source))

    def test_its_for_apple_silicon(self):
        self.assertEqual(self.program[:8], bytes.fromhex("cffaedfe0c000001"))


class Building(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder)
        self.app = self.folder / "Applications" / "Assistant.app"
        self.mac, self.said, self.name = StandIn(), [], "Juniper"
        self.addCleanup(shutil.rmtree, o.FOLDER, ignore_errors=True)
        for p in (mock.patch.object(o, "ORB_APP", self.app), mock.patch.object(o, "_run", self.mac),
                  mock.patch.object(o, "electron", lambda say: self.folder / "electron.zip"),
                  mock.patch.object(household, "load", lambda: household.Household(assistant=self.name))):
            p.start()
            self.addCleanup(p.stop)

    def build(self, seconds=30):
        """`seconds`: how long signing with the key took."""
        clock = iter([0, 1, 1, 1 + seconds])
        with mock.patch.object(o, "time", types.SimpleNamespace(monotonic=lambda: next(clock))):
            return o.build(self.said.append)

    def info(self, part="") -> dict:
        return plistlib.loads((self.app / part / "Contents" / "Info.plist").read_bytes())

    def test_a_whole_one(self):
        self.assertTrue(self.build())
        self.assertEqual(o.problems(self.app), [])
        self.assertEqual([p.name for p in self.app.parent.iterdir()], ["Assistant.app"])
        self.assertFalse(self.mac.key_files[0].exists())
        self.assertNotIn("key", self.mac.left_with_it)      # the bare one is gone as soon as it's packed
        self.assertFalse(any("didn't ask" in s for s in self.said))
        resources = self.app / "Contents" / "Resources"
        self.assertFalse((resources / "default_app.asar").exists())
        self.assertEqual((resources / "Electron LICENSE").read_text(), "their notice")

    def test_it_can_ask_for_the_microphone_and_nothing_else(self):
        self.build()
        for part in ("", "Contents/Helpers/Assistant.app"):
            wants = {k: v for k, v in self.info(part).items() if o.WANTS.fullmatch(k)}
            self.assertEqual(list(wants), [o.MICROPHONE])
            self.assertIn("talk to Juniper", wants[o.MICROPHONE])
        for part in (self.app / "Contents" / "Frameworks").glob("*.app"):
            self.assertFalse([k for k in plistlib.loads((part / "Contents/Info.plist").read_bytes())
                              if o.WANTS.fullmatch(k)])
        self.assertNotIn("NSAppTransportSecurity", self.info())

    def test_macos_is_given_the_assistants_name(self):
        """It shows the file's name unless the app has one for each language."""
        self.build()
        for part, languages in (("", {"en", "fr"}), ("Contents/Helpers/Assistant.app", {"en"})):
            info = self.info(part)
            self.assertEqual((info["CFBundleDisplayName"], info["LSHasLocalizedDisplayName"], info["LSUIElement"]),
                             ("Assistant", True, True))
            shown = {p.parent.stem: plistlib.loads(p.read_bytes())["CFBundleDisplayName"]
                     for p in (self.app / part / "Contents" / "Resources").glob("*.lproj/InfoPlist.strings")}
            self.assertEqual(shown, dict.fromkeys(languages, "Juniper"))
            self.assertTrue((self.app / part / "Contents" / "MacOS" / info["CFBundleExecutable"]).exists())

    def test_the_helper_knows_where_the_assistant_is(self):
        self.build()
        info = self.info("Contents/Helpers/Assistant.app")
        self.assertEqual((info["AssistantFolder"], info["AssistantHome"]), (str(o.REPO), str(o.private_logs.HOME)))
        self.assertNotEqual(info["CFBundleIdentifier"], self.info()["CFBundleIdentifier"])
        with mock.patch.dict(o.os.environ):
            del o.os.environ["ASSISTANT_HOME"]
            shutil.rmtree(self.app)           # the second assistant's, which the usual one wouldn't replace
            self.name = "Robin"
            self.build()
            info = self.info("Contents/Helpers/Assistant.app")
            self.assertNotIn("AssistantHome", info)
            self.assertEqual((info["CFBundleIdentifier"], self.info()["CFBundleIdentifier"]),
                             ("local.assistant.program", "local.assistant.orb"))

    def test_signing(self):
        self.build()
        signed = [w for w in self.mac.ran if w[0] == o.CODESIGN and "--sign" in w]
        for w in signed:                      # nothing else may load itself into any of it
            self.assertEqual(w[w.index("--options") + 1], "runtime")
        with_key = [w for w in signed if w[w.index("--sign") + 1] != "-"]
        self.assertEqual(len(with_key), 1)    # each time the key is used, macOS asks
        self.assertEqual([Path(x).parent.name for x in with_key[0][-2:]][0], "Helpers")
        imported = next(w for w in self.mac.ran if "import" in w)
        self.assertIn("-x", imported)
        self.assertNotIn("-A", imported)      # -A: any program may use it without asking
        self.assertEqual([imported[i + 1] for i, w in enumerate(imported) if w == "-T"], [o.CODESIGN])

    def test_nothing_changed_means_nothing_is_asked(self):
        self.build()
        self.mac.ran.clear()
        self.assertFalse(self.build())
        self.assertFalse([w for w in self.mac.ran if "--sign" in w])

    def test_a_new_name_is_a_new_build_with_the_same_certificate(self):
        self.build()
        self.name = "Robin"
        self.assertTrue(self.build())
        self.assertEqual(len(self.mac.certificates), 1)
        self.assertEqual(self.info()["CFBundleName"], "Robin")

    def test_one_that_was_changed_is_built_again(self):
        self.build()
        (self.app / "Contents" / "Resources" / "app.asar").write_bytes(o.seal({"main.js": b"theirs"}))
        self.assertEqual(o.problems(self.app), ["its pages aren't the ones it was sealed with"])
        self.assertTrue(self.build())
        self.assertEqual(o.problems(self.app), [])

    def test_a_no_leaves_the_old_one_as_it_was(self):
        self.build()
        self.name = "Robin"
        for no in ("--preserve-metadata=entitlements", "--verify"):
            self.mac.no = {no}
            with self.assertRaises(o.NotBuilt):
                self.build()
            self.assertEqual(self.info()["CFBundleName"], "Juniper")
            self.assertEqual([p.name for p in self.app.parent.iterdir()], ["Assistant.app"])

    def test_always_allow_is_noticed(self):
        self.build(seconds=0.5)
        self.assertTrue(any("Always Allow was chosen" in s for s in self.said))

    def test_two_at_once(self):
        with o._alone(), self.assertRaisesRegex(o.NotBuilt, "already being built"):
            self.build()

    def test_check_says_what_it_found(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(o.main(["check"]), 1)
            self.build()
            self.assertEqual(o.main(["check"]), 0)
            self.assertEqual(o.main(["nonsense"]), 2)
            self.name = "Robin"               # or an update that changed its pages
            self.assertEqual(o.main(["check"]), 1)
        self.assertIn("isn't built", out.getvalue())
        self.assertIn("has changed since", out.getvalue())
        self.app.joinpath("Contents/Info.plist").write_bytes(b"not one")
        self.assertIn("a part of it can't be read (ValueError)", o.problems(self.app))

    def test_a_damaged_one_is_built_again(self):
        self.build()
        plist = self.app / "Contents" / "Info.plist"
        for damaged in (plist.read_bytes()[:200], b"", b"not one", plistlib.dumps(["a list"])):
            plist.write_bytes(damaged)
            self.assertIn("a part of it can't be read (ValueError)", o.problems(self.app))
            self.assertTrue(self.build())
            self.assertEqual(o.problems(self.app), [])

    def test_somebody_elses_app_is_left_alone(self):
        contents = self.app / "Contents"
        contents.mkdir(parents=True)
        for theirs in (plistlib.dumps({"CFBundleIdentifier": "com.example.assistant"}), b"not one"):
            (contents / "Info.plist").write_bytes(theirs)
            with self.assertRaisesRegex(o.NotBuilt, "different app called Assistant.app"):
                self.build()
            self.assertEqual((contents / "Info.plist").read_bytes(), theirs)
        self.assertFalse(self.mac.ran)

    def test_only_this_macs_certificate_will_do(self):
        self.build()
        wrong = ["it isn't signed with this Mac's own certificate"]
        self.mac.signed_by = "CD" * 20
        self.assertEqual(o.problems(self.app), wrong)
        self.assertTrue(self.build())
        self.mac.certificates.clear()         # what the Always Allow warning says to do
        self.assertEqual(o.problems(self.app), wrong)
        self.assertTrue(self.build())
        self.assertEqual((len(self.mac.key_files), o.problems(self.app)), (2, []))

    def test_one_made_for_another_folder_is_noticed(self):
        self.build()
        with mock.patch.object(o, "REPO", Path("/moved")):
            self.assertEqual(o.problems(self.app), ["it was made for an assistant in another folder"])

    def test_what_a_cut_off_build_left_is_cleared_up(self):
        left = [o.private_logs.owner_only(o.FOLDER / ".signing-x") / "key", o.FOLDER / ".electron-x",
                self.app.parent / ".Assistant-building-x" / "old"]
        left[2].parent.mkdir(parents=True)
        for f in left:
            f.write_text("made up")
        self.build()
        self.assertFalse([f for f in left if f.exists() or (f.parent.name.startswith(".") and f.parent.exists())])

    def test_the_old_one_is_there_until_the_new_one_is(self):
        self.build()
        self.name = "Robin"
        with (mock.patch.object(o.ctypes, "CDLL", side_effect=OSError(28, "No space left on device")),
              self.assertRaisesRegex(o.NotBuilt, "No space left on device")):
            self.build()
        self.assertEqual((o.problems(self.app), self.info()["CFBundleName"]), ([], "Juniper"))

    def test_being_told_to_stop_tidies_up(self):
        was = signal.getsignal(signal.SIGTERM)
        for s in (signal.SIGTERM, signal.SIGHUP):
            def stopped(_app, _who, s=s):
                self.assertTrue(list(self.app.parent.glob(".Assistant-building-*")))
                signal.raise_signal(s)
            with mock.patch.object(o, "sign", stopped), self.assertRaises(KeyboardInterrupt):
                self.build()
            self.assertEqual(list(self.app.parent.iterdir()), [])
        self.assertEqual(signal.getsignal(signal.SIGTERM), was)

    def test_its_built_even_if_macos_isnt_told(self):
        def run(args, wait_s=120):
            if args[0] == o.REGISTER:
                raise o.NotBuilt("lsregister couldn't be run")
            return self.mac(args, wait_s)
        with mock.patch.object(o, "_run", run):
            self.assertTrue(self.build())
            self.assertFalse(self.build())
        self.assertTrue(any("old name" in s for s in self.said))

    def test_a_household_file_it_cant_use_never_renames_it(self):
        self.build()
        household.path().write_text("{")
        self.addCleanup(household.path().unlink)
        with (mock.patch.object(household, "load", lambda: household.Household(problem="it can't be read")),
              self.assertRaisesRegex(o.NotBuilt, "it can't be read")):
            self.build()
        self.assertEqual(self.info()["CFBundleName"], "Juniper")

    def test_a_home_that_isnt_a_whole_path_is_refused(self):
        with (mock.patch.object(o.private_logs, "HOME", Path("second")),
              self.assertRaisesRegex(o.NotBuilt, "whole path")):
            self.build()


class Download(unittest.TestCase):
    def setUp(self):
        self.addCleanup(shutil.rmtree, o.FOLDER, ignore_errors=True)

    def get(self, sends, expects=None):
        with (mock.patch.object(downloads.urllib.request, "urlopen", return_value=io.BytesIO(sends)) as asked,
              mock.patch.object(o, "ELECTRON_SHA256", hashlib.sha256(expects or sends).hexdigest())):
            return o.electron(lambda _: None), asked.call_count

    def test_its_checked_and_kept(self):
        kept, asked = self.get(b"electron")
        self.assertEqual((kept.read_bytes(), asked), (b"electron", 1))
        self.assertEqual(self.get(b"electron")[1], 0)
        kept.write_bytes(b"changed since")
        self.assertEqual(self.get(b"electron")[1], 1)
        self.assertEqual(kept.read_bytes(), b"electron")

    def test_the_wrong_file_is_never_kept(self):
        with self.assertRaisesRegex(o.NotBuilt, "as the file it should be"):
            self.get(b"something else", b"electron")
        with mock.patch.object(o, "BIGGEST_DOWNLOAD", 3), self.assertRaisesRegex(o.NotBuilt, "far bigger"):
            self.get(b"electron")
        self.assertEqual(list(o.FOLDER.iterdir()), [])

    def test_no_internet_is_said_plainly(self):
        with (mock.patch.object(downloads.urllib.request, "urlopen", side_effect=OSError),
              mock.patch.object(downloads.time, "sleep"),
              self.assertRaisesRegex(o.NotBuilt, "Check the internet")):
            o.electron(lambda _: None)

    def test_the_address_and_the_checksum_go_together(self):
        self.assertIn(f"/v{o.ELECTRON}/electron-v{o.ELECTRON}-darwin-arm64.zip", o.ELECTRON_URL)
        self.assertRegex(o.ELECTRON_SHA256, r"^[0-9a-f]{64}$")
        self.assertIn(f"| {o.ELECTRON} |", (o.REPO / "THIRD-PARTY-NOTICES.md").read_text())
