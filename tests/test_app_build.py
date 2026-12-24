# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""tools/build_app.py: what it looks for, what it says when that isn't there,
what each kind of Apple account gets, and that the app keeps its id. Xcode, the
phone and Apple are stand-ins: nothing here is signed or put on anything."""
import io
import json
import os
import plistlib
import re
import subprocess
import tempfile
import time
import unittest
import zipfile
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)

from assistant import backups, downloads, household as hh, json_state, private_logs, setup_record, wake_name
from tools import build_app as app

FREE, PAID = app.Team("AAAAAAAAAA", "Sam Example (Personal Team)", True), app.Team("BBBBBBBBBB", "Sam Example", False)
ENDS = datetime(2027, 1, 27, 9, 30, tzinfo=timezone.utc)


def profile(app_id="local.assistant.a0", ends=ENDS):
    """Apple's papers: a list, with a signature around it that isn't text."""
    return b"\x30\x82\xff\x00" + plistlib.dumps({"ExpirationDate": ends.replace(tzinfo=None), "Entitlements": {
        "application-identifier": f"AAAAAAAAAA.{app_id}"}}) + b"\xfe\x00\x01"


def row(udid="U1", name="Sam's phone", transport="wired", paired="paired", developer="enabled", tunnel="disconnected", platform="iOS",
        reality="physical"):
    return {"hardwareProperties": {"udid": udid, "platform": platform, "reality": reality, "marketingName": "iPhone 17"},
            "connectionProperties": {"transportType": transport, "pairingState": paired, "tunnelState": tunnel},
            "deviceProperties": {"name": name, "developerModeStatus": developer}}


class AMac(unittest.TestCase):
    """A Mac with Xcode, one free account and one phone, each of which a test can change."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.ran, self.said, self.fails = [], [], {}
        self.accounts, self.phones, self.version = [FREE], [row()], "Xcode 27.3\nBuild version 27D1\n"
        for where, name, value in ((private_logs, "HOME", self.home / "own"), (app, "_run", self.run_it), (app, "XCODE", self.home),
                                   (app, "xcodegen", lambda: Path("xcodegen")), (app, "drawn", lambda: b"a picture"),
                                   (hh, "assistant_name", lambda: "Juniper"), (app, "_old_papers", lambda _: [])):
            p = mock.patch.object(where, name, value)
            p.start()
            self.addCleanup(p.stop)

    def run_it(self, args, wait_s=0, log=None):
        args = [str(a) for a in args]
        self.ran.append(args)
        for looks, said in self.fails.items():
            if looks in args:
                return subprocess.CompletedProcess(args, 1, said, "")
        out = ""
        if "-version" in args:
            out = self.version
        elif "export" in args:
            out = plistlib.dumps({"IDEProvisioningTeamByIdentifier": {"an account": [
                {"teamID": t.id, "teamName": t.name, "isFreeProvisioningTeam": t.free} for t in self.accounts]}}).decode()
        elif "list" in args:
            Path(args[args.index("--json-output") + 1]).write_text(json.dumps({"result": {"devices": self.phones}}))
        elif "build" in args:
            made = Path(args[args.index("-derivedDataPath") + 1]) / "Build/Products/Release-iphoneos/AssistantApp.app"
            made.mkdir(parents=True)
            (made / "embedded.mobileprovision").write_bytes(profile())
        return subprocess.CompletedProcess(args, 0, out, "")

    def build(self, *given):
        return app.build(*given, say=self.said.append)

    def ran_with(self, word):
        return next(a for a in self.ran if word in a)

    def refused(self, says, what=None):
        with self.assertRaises(app.NotMade) as no:
            (what or self.build)()
        self.assertIn(says, str(no.exception))


class OneStep(AMac):
    def test_a_free_account(self):
        said = self.build("", "free")
        built = self.ran_with("-allowProvisioningUpdates")
        kept = app.record()
        for word in ("ASSISTANT_NAME=Juniper", f"ASSISTANT_BUNDLE_ID={kept['id']}", "CURRENT_PROJECT_VERSION=1",
                     "DEVELOPMENT_TEAM=AAAAAAAAAA", "ASSETCATALOG_COMPILER_APPICON_NAME=AppIcon", "Release", "id=U1"):
            self.assertIn(word, built)
        self.assertRegex(kept["id"], r"^local\.assistant\.a[0-9a-f]{10}$")
        self.assertEqual((kept["free"], kept["ends"], kept["phone"]), (True, round(ENDS.timestamp()), "Sam's phone"))
        self.assertIn(app.on(ENDS.timestamp()), said)
        self.assertIn("last a week", said)
        self.assertIn(app.LOSES, said)
        made = self.home / "own/app/ios/AssistantApp"
        self.assertEqual(plistlib.loads((made / "AssistantApp.entitlements").read_bytes()), {})
        self.assertEqual((made / "Assets.xcassets/AppIcon.appiconset/icon.png").read_bytes(), b"a picture")
        self.assertIn(kept["id"], self.ran_with("launch"))
        self.assertEqual({(e["kind"], e["name"]) for e in setup_record.added() if e["name"] == "the iPhone app"},
                         {("folder", "the iPhone app"), ("elsewhere", "the iPhone app")})

    def test_a_paid_one_may_be_pushed_to_and_isnt_told_what_a_free_one_loses(self):
        self.accounts = [PAID]
        said = self.build("", "free")                                      # it's what's there that counts, not what was said
        self.assertIn("a paid Apple account, so that's the one", " ".join(self.said))
        entitled = plistlib.loads((self.home / "own/app/ios/AssistantApp/AssistantApp.entitlements").read_bytes())
        self.assertEqual(entitled, {"aps-environment": "development"})
        self.assertNotIn("last a week", said)
        self.assertNotIn(app.LOSES, said)

    def test_the_programs_own_folder_stays_as_it_came(self):
        before = {p: p.stat().st_mtime_ns for p in (app.REPO / "ios").rglob("*") if "build" not in p.relative_to(app.REPO / "ios").parts}
        self.build()
        self.assertEqual(before, {p: p.stat().st_mtime_ns for p in before})
        self.assertFalse((self.home / "own/app/ios/build").exists())

    def test_the_next_one_has_the_same_id_and_a_higher_number(self):
        self.build()
        first = app.record()
        self.build()
        self.assertEqual((app.record()["id"], app.record()["build"]), (first["id"], 2))

    def test_the_id_is_kept_even_if_apple_says_no(self):
        """A free account can only have ten, so one that failed isn't thrown away."""
        self.fails = {"-allowProvisioningUpdates": "error: maximum App ID limit reached"}
        self.refused("ten app ids")
        first = app.record()["id"]
        self.assertEqual(app.status(), "The app hasn't been put on a phone from this Mac yet.")
        self.fails = {}
        self.build()
        self.assertEqual(app.record()["id"], first)

    def test_a_name_cant_put_a_setting_of_its_own_in(self):
        for name, comes in (("Juniper $(HOME)", "Juniper (HOME)"), ("Two\nlines", "Two lines"), ("$", "Assistant")):
            self.assertEqual(app.settings(name, "x", 1, FREE)[0], f"ASSISTANT_NAME={comes}")

    def test_one_it_couldnt_open_is_on_there_and_says_what_to_do(self):
        self.fails = {"launch": "it isn't trusted"}
        self.assertIn("Trust", self.build())

    def test_one_that_never_opens_is_still_on_there(self):
        real = self.run_it

        def hangs(args, wait_s=0, log=None):
            if "launch" in args:
                raise app.NotMade("xcrun didn't finish.")
            return real(args, wait_s, log)
        with mock.patch.object(app, "_run", hangs):
            self.assertIn("Open it there once", self.build())
        self.assertTrue(app.record()["made"])

    def test_nothing_it_leaves_is_open_to_other_accounts(self):
        for fails in ({}, {"-allowProvisioningUpdates": "error: no"}):
            self.fails = fails
            with self.subTest(fails):
                if fails:
                    self.refused("It didn't work")
                else:
                    self.build()
                self.assertEqual(private_logs.open_entries(self.home / "own"), [])
                self.assertFalse((self.home / "own/app/made").exists())

    def test_not_two_at_once(self):
        with app._alone():
            self.refused("in another window")

    def test_where_it_says_it(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(app.main(["check"]), 0)
            self.assertEqual(app.main([]), 0)
            self.assertEqual(app.main(["status"]), 0)
            self.phones = []
            self.assertEqual(app.main([]), 1)
        self.assertIn("All here: Xcode, a free Apple account, and Sam's phone.", out.getvalue())
        self.assertIn("(1) was put on Sam's phone", out.getvalue())
        self.assertIn("No iPhone is connected", out.getvalue().splitlines()[-1])       # setup shows the last line


class WhatItNeeds(AMac):
    def test_xcode(self):
        self.version = "Xcode 15.4\nBuild version 15F31d\n"
        self.refused("version 15")
        self.fails = {"-version": "You have not agreed to the Xcode license agreements"}
        self.refused("agree to its license")
        self.fails = {"-version": "something else"}
        self.refused("won't start")
        with mock.patch.dict(os.environ), mock.patch.object(app, "XCODE", self.home / "none"):
            os.environ.pop("DEVELOPER_DIR", None)
            self.refused("Xcode isn't on this Mac")
        self.assertFalse([a for a in self.ran if "build" in a])

    def test_which_account(self):
        self.accounts = []
        self.refused("doesn't have your Apple account yet")
        self.accounts = [FREE, PAID]
        self.refused("--team")
        self.assertEqual((app.team(account="paid"), app.team("AAAAAAAAAA", "paid")), (PAID, FREE))
        self.refused("no team CCCCCCCCCC", lambda: app.team("CCCCCCCCCC"))
        self.build("", "paid")
        self.assertEqual(app.team(), PAID)                                 # the one from last time
        self.assertEqual(app.team(account="free"), FREE)                   # unless they've changed their mind
        self.fails = {"-allowProvisioningUpdates": "error: no"}
        self.refused("It didn't work", lambda: self.build("", "free"))
        self.assertEqual(app.team(), PAID)                                 # one that didn't work isn't last time's
        self.fails = {"export": "no such domain"}
        self.refused("doesn't have your Apple account yet")

    def test_which_phone(self):
        for phones, says in (
                ([], "No iPhone is connected"), ([row(platform="macOS")], "No iPhone is connected"),
                ([row(reality="virtual")], "No iPhone is connected"), ([row(transport=None)], "No iPhone is connected"),
                ([row(transport="localNetwork", tunnel="unavailable")], "No iPhone is connected"),
                ([row(), row("U2", "Alex's tablet")], "Unplug all but"),
                ([row(transport="localNetwork"), row("U2", "Alex's tablet", "localNetwork")], "Plug in the one"),
                ([row(paired="unpaired")], "tap Trust"), ([row(developer="disabled")], "Developer Mode is off on Sam's phone")):
            self.phones = phones
            self.refused(says)
        self.phones = [row("U2", "Alex's tablet", "localNetwork"), row()]
        private_logs.owner_only(app._folder())
        self.assertEqual(app.phone().udid, "U1")                           # the cable says which

    def test_what_xcode_says_in_words(self):
        for said, means in (
                ("error: No Account for Team \"X\".", "isn't signed in"), ("error: Unable to process request - PLA Update available", "agreement"),
                ("The maximum number of installed apps using a free developer profile", "three apps"),
                ("errSecInternalComponent", "choose Allow"), ("iOS 27.0 is not installed. Please download", "iOS part"),
                ("The device was not, or could not be, unlocked. Unlock Sam's phone to Continue", "locked"),
                ("error: No profiles for 'x' were found", "papers"),
                ("Provisioning Profile: \"iOS Team\"\nerror: no room on the disk", "It didn't work: no room on the disk"), ("error: something new.", "It didn't work: something new. All of"),
                ("", "All of what Xcode said is in")):
            self.assertIn(means, app.why(said, Path("/x/xcode.log")), said)


class ItsDate(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.at = Path(temp.name)

    def test_from_apples_own_papers(self):
        (self.at / "embedded.mobileprovision").write_bytes(profile())
        self.assertEqual(app.runs_out(self.at), ENDS.timestamp())
        for bad in (b"", b"<?xml no end", b"<?xml version='1.0'?><plist><array/></plist>", b"<?xml </plist>"):
            (self.at / "embedded.mobileprovision").write_bytes(bad)
            self.assertEqual(app.runs_out(self.at), 0, bad)

    def test_its_old_papers_go_and_nobody_elses(self):
        folder = self.at / "Library/Developer/Xcode/UserData/Provisioning Profiles"
        folder.mkdir(parents=True)
        for name, its in (("a", "local.assistant.a1"), ("b", "local.assistant.a1.widgets"), ("c", "local.assistant.a12"), ("d", "com.example.other")):
            (folder / f"{name}.mobileprovision").write_bytes(profile(its))
        (folder / "e.mobileprovision").write_bytes(b"damaged")
        with mock.patch.object(Path, "home", return_value=self.at):
            self.assertEqual({p.stem for p in app._old_papers("local.assistant.a1")}, {"a", "b"})


class ItsParts(AMac):
    def setUp(self):
        self.real = app.xcodegen, app.drawn
        super().setUp()

    def test_xcodegen_is_checked_before_every_use(self):
        zipped = self.home / "x.zip"
        with zipfile.ZipFile(zipped, "w") as z:
            z.writestr("xcodegen/bin/xcodegen", "a program")
        with mock.patch.object(app, "XCODEGEN_SHA256", downloads.sha256(zipped)), \
                mock.patch.object(downloads, "fetch", side_effect=lambda url, sha, to, most: to.write_bytes(zipped.read_bytes())) as fetch:
            program = self.real[0]()
            self.assertEqual((program.read_text(), os.access(program, os.X_OK)), ("a program", True))
            program.write_text("changed by somebody")
            self.assertEqual(self.real[0]().read_text(), "a program")
            fetch.assert_called_once()
            (self.home / f"own/app/xcodegen-{app.XCODEGEN}.zip").write_bytes(b"changed")
            self.real[0]()
            self.assertEqual(fetch.call_count, 2)
        with mock.patch.object(downloads, "fetch", side_effect=downloads.Failed("couldn't be downloaded")):
            self.refused("XcodeGen, which makes the app's project, couldn't be downloaded", self.real[0])

    def the_engine(self):
        """Microsoft's package, as far as it's used."""
        inner, whole = io.BytesIO(), self.home / "engine.zip"
        with zipfile.ZipFile(inner, "w") as z:
            for kind in app.ENGINE_KINDS:
                z.writestr(f"onnxruntime.xcframework/{kind}/onnxruntime.framework/onnxruntime", "a library")
        with zipfile.ZipFile(whole, "w") as z:
            z.writestr("LICENSE", "its license")
            z.writestr("ThirdPartyNotices.txt", "its notices")
            z.writestr(app.ENGINE_PART, inner.getvalue())
        return whole

    def test_a_listener_goes_in_with_what_runs_it(self):
        zipped, model = self.the_engine(), self.home / "made.onnx"
        model.write_bytes(b"a listener")
        with mock.patch.object(app, "ENGINE_SHA256", downloads.sha256(zipped)), mock.patch.object(wake_name, "for_the_app", return_value=model), \
                mock.patch.object(wake_name, "record", return_value={"name": "Juniper", "sha256": "0123456789abcdef"}), \
                mock.patch.object(downloads, "fetch", side_effect=lambda url, sha, to, most: to.write_bytes(zipped.read_bytes())) as fetch:
            self.build()
            self.build()
        fetch.assert_called_once()            # kept for the next time, and checked before each
        self.assertTrue(fetch.call_args[0][0].startswith("https://api.nuget.org/"))
        at = self.home / "own/app/ios"
        its = at / "AssistantApp"
        self.assertEqual((its / "WakeListener.onnx").read_bytes(), b"a listener")
        self.assertEqual(json.loads((its / "WakeListener.json").read_text()), {"name": "Juniper", "id": "0123456789ab"})
        self.assertEqual([(its / f"WakeEngine-{n}.txt").read_text() for n in ("LICENSE", "NOTICES")], ["its license", "its notices"])
        for kind in app.ENGINE_KINDS:
            self.assertIn("onnxruntime_c_api.h", (at / f"onnxruntime.xcframework/{kind}/onnxruntime.framework/Modules/module.modulemap").read_text())
        spec = (at / "project.yml").read_text()
        self.assertIn("      - framework: onnxruntime.xcframework\n        embed: false\n", spec)
        self.assertNotIn(app.ENGINE_GOES, spec)
        self.assertIn("about 125 MB", " ".join(self.said))

    def test_with_none_the_app_has_neither(self):
        with mock.patch.object(downloads, "fetch") as fetch:
            self.build()
        fetch.assert_not_called()
        at = self.home / "own/app/ios"
        self.assertEqual([p.name for p in at.rglob("*") if p.name.startswith(("WakeListener", "WakeEngine", "onnx"))], [])
        self.assertNotIn("onnxruntime", (at / "project.yml").read_text())

    def test_one_that_cant_be_brought_stops_it(self):
        with mock.patch.object(wake_name, "for_the_app", return_value=self.home / "made.onnx"), \
                mock.patch.object(downloads, "fetch", side_effect=downloads.Failed("couldn't be downloaded")):
            self.refused("What listens for the assistant's name on the phone couldn't be downloaded")

    def test_the_icon_is_a_picture_with_nothing_see_through(self):
        data = self.real[1](64)
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual((int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big"), data[25]), (64, 64, 2))

    def test_the_backup_has_the_id_and_not_what_the_apps_made_from(self):
        self.build()
        self.assertIn("app", backups.NOT_KEPT)
        self.assertIn("app.json", backups.TO_GITHUB)
        self.assertTrue((self.home / "own/app.json").is_file())

    def test_a_damaged_record_is_a_new_one(self):
        private_logs.owner_only(private_logs.HOME)
        json_state.write(app._path(), ["not", "one"])
        self.assertEqual(app.record(), {})

    def test_it_says_when_its_over(self):
        self.build()
        app._keep(ends=time.time() - 60)
        self.assertIn("ran out on", app.status())
        app._keep(ends=time.time() + 60)
        self.assertIn("runs until", app.status())


class TheProject(unittest.TestCase):
    def test_its_version_is_the_programs(self):
        """The Mac says an app is from another version by comparing these."""
        said = re.search(r'MARKETING_VERSION: "([^"]+)"', (app.REPO / "ios/project.yml").read_text())
        self.assertEqual(said[1], app._version())

    def test_it_says_why_it_asks_where_the_phone_is(self):
        """Without these words iOS never asks, and without "location" among the modes the app stops the moment it watches."""
        said = plistlib.loads((app.REPO / "ios/AssistantApp/Info.plist").read_bytes())
        for key in ("NSLocationWhenInUseUsageDescription", "NSLocationAlwaysAndWhenInUseUsageDescription", "NSMotionUsageDescription", "NSFaceIDUsageDescription"):
            self.assertTrue(said[key])
        self.assertEqual(said["UIBackgroundModes"], ["audio", "fetch", "location"])
        told = plistlib.loads((app.REPO / "ios/AssistantApp/PrivacyInfo.xcprivacy").read_bytes())
        self.assertEqual([(d["NSPrivacyCollectedDataType"], d["NSPrivacyCollectedDataTypeTracking"]) for d in told["NSPrivacyCollectedDataTypes"]],
                         [("NSPrivacyCollectedDataTypePreciseLocation", False), ("NSPrivacyCollectedDataTypeFitness", False)])

    def test_it_has_the_listeners_place_once(self):
        self.assertEqual((app.REPO / "ios/project.yml").read_text().count(app.ENGINE_GOES), 1)
