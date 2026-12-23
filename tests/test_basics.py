# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Settings, secrets, what counts as a yes, and the Keychain."""
import asyncio
import base64
import contextlib
import hashlib
import io
import json
import re
import subprocess
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from assistant import (app_versions, canvas, config, credentials as cr, devices, household, keychain_guard as kg, phone_door,
                       phone_home, phone_pair, phone_turns, private_logs, secret_shapes as ss, ui_control, vlog, yes_words as yw)

REPO = Path(__file__).resolve().parent.parent


class Settings(unittest.TestCase):
    def setUp(self):
        self.f = config.HOME / "settings.json"
        self.addCleanup(self.f.unlink, missing_ok=True)

    def test_no_file_is_the_defaults(self):
        c = config.load()
        self.assertEqual((c["permission_mode"], c["mic_mode"], c["problems"]), ("ask", "ptt", []))
        self.assertTrue(c["agent_dir"].startswith("/"))

    def test_a_wrong_value_falls_back_alone(self):
        private_logs.write(self.f, json.dumps({
            "voice": "af_heart", "speed": 1, "permission_mode": "yes", "mic_mode": 3, "effort": "huge",
            "show_usage": "true", "model": None, "nonsense": 1, "visible_skills": ["a"],
            "elevenlabs": {"enabled": 1, "voice_id": "abc"}, "text_chat": {"port": -5}}))
        c = config.load()
        self.assertEqual((c["voice"], c["speed"], c["visible_skills"]), ("af_heart", 1, ["a"]))
        self.assertEqual((c["permission_mode"], c["mic_mode"], c["effort"], c["show_usage"], c["model"]),
                         ("ask", "ptt", "", False, config.DEFAULTS["model"]))
        self.assertEqual((c["elevenlabs"]["enabled"], c["elevenlabs"]["voice_id"]), (False, "abc"))
        self.assertEqual(c["text_chat"], config.DEFAULTS["text_chat"])
        self.assertEqual(len(c["problems"]), 8)

    def test_numbers_have_limits(self):
        for speed, ok in ((0.5, True), (2, True), (0.4, False), (1e300, False), (True, False)):
            private_logs.write(self.f, json.dumps({"speed": speed}))
            self.assertEqual(config.load()["speed"], speed if ok else 1.0)

    def test_a_file_thats_no_use_asks_first(self):
        for bad in ("", "{", "[]", "[" * 200_000, '{"speed": NaN}',
                    '{"permission_mode": "ask", "permission_mode": "bypassPermissions"}'):
            private_logs.write(self.f, bad)
            c = config.load()
            self.assertEqual(c["permission_mode"], "ask")
            self.assertTrue(c["problems"])
        private_logs.write(self.f, '{"permission_mode": "bypassPermissions"}')
        self.assertEqual(config.load()["permission_mode"], "bypassPermissions")
        self.f.chmod(0o644)
        self.assertEqual(config.load()["permission_mode"], "ask")

    def test_loading_never_raises(self):
        private_logs.write(self.f, json.dumps({"agent_dir": "~\0x", "thinking_sound": "\0"}))
        self.assertEqual(len(config.load()["problems"]), 2)
        with mock.patch.object(Path, "exists", side_effect=PermissionError):
            self.assertTrue(config.load()["problems"])

    def test_change(self):
        config.change(voice="af_heart", elevenlabs={"voice_id": "abc"})
        config.change(effort="low", elevenlabs={"enabled": True})
        self.assertEqual(json.loads(self.f.read_text()), {
            "voice": "af_heart", "effort": "low", "elevenlabs": {"voice_id": "abc", "enabled": True}})
        for bad in ({"effort": "huge"}, {"nonsense": 1}, {"elevenlabs": {"enabled": "yes"}}):
            with self.assertRaises(ValueError):
                config.change(**bad)
        private_logs.write(self.f, "{")
        with self.assertRaises(ValueError):
            config.change(effort="low")
        self.assertEqual(self.f.read_text(), "{")

    def test_several_saving_at_once_all_count(self):
        saves = [threading.Thread(target=config.change, kwargs=kw)
                 for kw in ({"voice": "af_heart"}, {"effort": "low"}, {"speed": 1.2}, {"mic_mode": "open"})]
        for s in saves:
            s.start()
        for s in saves:
            s.join()
        self.assertEqual(len(json.loads(self.f.read_text())), 4)


class Yes(unittest.TestCase):
    def test_yes(self):
        for t in ("Yes.", "yeah", "Okay, go ahead.", "Um, sure, why not", "Yes please!", "OK do it, thanks",
                  "Sounds good", "that\u2019s fine", "approved"):
            self.assertTrue(yw.is_yes(t), t)

    def test_anything_else_isnt(self):
        for t in ("", None, "no", "nope", "Yes, but not tonight", "sure, after dinner", "yes no", "okay wait",
                  "go ahead and stop", "thank you", "so", "um", "don't do it", "not okay", "yesterday",
                  "okay the other one", "please don't", "why not", "okay so", "yes and", "oh please", "ok hmm",
                  "please", "yes \u4e0d\u8981", "Okay, \u043d\u043e \u043d\u0435", "yes \U0001f44e", "ok\u061f",
                  "yes\uff1f", "yes, 5", "do it later", "yesyes"):
            self.assertFalse(yw.is_yes(t), t)

    def test_a_question_is_never_a_yes(self):
        for t in ("Okay, how much is that?", "ok how much is that", "Yes, what will it send", "sure is it safe",
                  "yeah when", "Yes?", "okay so are we sure", "wait"):
            self.assertTrue(yw.is_question(t), t)
            self.assertFalse(yw.is_yes(t), t)
        for t in ("sure why not", "yes", "turn it off"):
            self.assertFalse(yw.is_question(t), t)


def fake(*parts):
    """Put together here, so this file doesn't look like it holds a key."""
    return "".join(parts)


SECRETS = {
    "sk-": fake("sk-", "ant-", "abcdefghijKLMNOP0123456789"), "gh": fake("gh", "p_", "abcdefghijklmnopqrst0123456789"),
    "aws": fake("AK", "IA", "ABCDEFGHIJKLMNOP"), "google": fake("ya", "29.", "abcdefghijklmnopqrstuvwxyz"),
    "jwt": fake("ey", "Jabcdefghijklmnop.ey", "Jabcdefghijklmnop.abcdefghijkl"),
    "run": fake("Ab3", "xYz9" * 10)}


class Secrets(unittest.TestCase):
    def test_each_shape_is_found_and_blanked(self):
        for v in SECRETS.values():
            for t in (v, f"it's {v}, keep it", f"a={v}", f'{{"k": "{v}"}}', f"123456789:{v}"):
                self.assertTrue(ss.found(t), t)
                self.assertNotIn(v, ss.redact(t))

    def test_named_ones(self):
        for before, v, after in (
                ("password: ", "hunter22 ok", "\nnext"), ("Password: ", "correct horse battery", ""),
                ("passphrase=", "ab,cd&Ef!9x", ""), ('"api_key": "', "two words", '"'), ("DB_PASSWORD=", "hunter22", ""),
                ('{"accessToken": "', "made-up", '"}'), ("clientSecret=", "made-up", " b=1"),
                ("the pin is ", "4821", ""), ("pin: ", "4821", "."), ("PIN code is ", "482199", ""),
                ("Authorization: Basic ", "dXNlcjpwYXNz", ""), ("{'Authorization': 'Basic ", "dXNlcjpwYXNz", "'}"),
                ("Bearer ", "abc.def-123", ""), ("https://sam:", "hunter22", "@example.com/"),
                ("https://sam:", "p@ss", "@example.com/"), ("https://example.com/a?b=1&code=", "abc123", "&c=2"),
                ("https://example.com/reset/", "a1b2c3d4e5f6a7b8c9", ""), ("token='", "it is this one", "'")):
            t = before + v + after
            self.assertTrue(ss.found(t), t)
            self.assertEqual(ss.redact(t), before + ss.BLANK + after)

    def test_a_private_key_goes_whole(self):
        body = "\n".join("abcd" * 16 for _ in range(4))
        key = fake("-----BEGIN ", "PRIVATE KEY-----\n", body, "\n-----END ", "PRIVATE KEY-----")
        self.assertEqual(ss.redact(f"a\n{key}\nb"), f"a\n{ss.BLANK}\nb")
        self.assertNotIn("abcd", ss.redact(key[:120]))

    def test_ordinary_words_are_left_alone(self):
        for t in ("Turn off the kitchen light at 9:30.", "the token ring network", "the key is under the mat",
                  "See https://example.com/recipes/apple-pie?page=2", "/usr/local/lib/python3.12/site-packages/x.py",
                  "the password is wrong", "pinned 1999 notes", "monkey: banana-split", "page 4: key lime pie",
                  "the pin is bent", "", None):
            self.assertIsNone(ss.found(t), t)
            self.assertEqual(ss.redact(t), t or "")

    def test_long_text_is_quick(self):
        for t in ('["https://example.com/a",' * 4000, "eyJ-" * 20_000, "https://" * 10_000, "password" * 10_000,
                  "key " * 20_000, "-----BEGIN PRIVATE KEY-----" * 3000, "a" * 100_000, "pin " * 20_000,
                  "bearer " * 10_000, "key" + " " * 100_000, "\n" * 100_000, "A=1 " * 20_000, "if " * 20_000):
            start = time.perf_counter()
            ss.redact(t)
            kg.refuses(t)
            self.assertLess(time.perf_counter() - start, 1.5, t[:30])

    def test_a_password_on_its_own(self):
        self.assertTrue(ss.looks_secret("Tr0ub4dor&3"))
        for t in ("pineapple", "Owner.1@example.com", "/Users/example/X1", "Hello There 1!", "Ab1!"):
            self.assertIsNone(ss.looks_secret(t), t)


class Log(unittest.TestCase):
    logs = config.HOME / "logs"

    def test_it_never_holds_a_secret(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            vlog.log(f"signed in with {SECRETS['gh']}")
        log = self.logs / "assistant.log"
        self.assertIn(ss.BLANK, log.read_text())
        self.assertNotIn(SECRETS["gh"], log.read_text() + out.getvalue())
        self.assertTrue(private_logs.is_private(log))

    def test_a_big_one_is_set_aside(self):
        with mock.patch.object(vlog, "BIG", 5), contextlib.redirect_stdout(io.StringIO()):
            for n in range(6):
                vlog.log(f"line {n}")
        self.assertIn("line 5", (self.logs / "assistant.log").read_text())
        old = "".join(p.read_text() for p in self.logs.glob("assistant-*.log"))
        self.assertEqual([n for n in range(6) if f"line {n}" in old], [2, 3, 4])

    def test_it_never_takes_anything_down(self):
        shut = io.StringIO()
        shut.close()
        with contextlib.redirect_stdout(shut), contextlib.redirect_stderr(shut):
            vlog.log("no window")
            with mock.patch.object(private_logs, "append", side_effect=OSError):
                vlog.log("no window and no file")
        self.assertIn("no window", (self.logs / "assistant.log").read_text())


class FakeKeychain:
    """Stands in for the `security` program."""

    def __init__(self):
        self.items, self.stuck, self.seen, self.typed, self.deaf = {}, None, [], [], False

    def __call__(self, args, *, input, timeout, **_):
        assert 0 < timeout < 30
        self.seen.append(args)
        self.typed += (input or "").split()
        if self.stuck == "silent":
            raise subprocess.TimeoutExpired(args, timeout)
        if self.stuck:
            return subprocess.CompletedProcess(args, self.stuck, "", "")
        words = args[1:] if args[1] != "-i" else input.split()
        name, code, out = words[words.index("-s") + 1], 0, ""
        if words[0] == "find-generic-password":
            code, out = (0, self.items[name] + "\n") if name in self.items else (44, "")
        elif words[0] == "add-generic-password" and not self.deaf:
            self.items[name] = words[-1]
        elif words[0] == "delete-generic-password":
            code = 0 if self.items.pop(name, None) else 44
        return subprocess.CompletedProcess(args, code, out, "")


class Credentials(unittest.TestCase):
    token = "made-up-token-0123456789"

    def test_owner_only_files(self):
        self.assertEqual(cr.get("elevenlabs"), "")
        cr.put("elevenlabs", " made-up \n")
        self.assertEqual(cr.get("elevenlabs"), "made-up")
        f = config.HOME / "secrets" / "elevenlabs"
        self.assertTrue(private_logs.is_private(f))
        f.chmod(0o644)
        with self.assertRaises(PermissionError):
            cr.get("elevenlabs")
        cr.forget("elevenlabs")
        self.assertEqual(cr.get("elevenlabs"), "")
        with self.assertRaises(ValueError):
            cr.put("elevenlabs", " ")
        for bad in ("../x", "A", "", "a/b", "a b", None):
            with self.assertRaises(ValueError):
                cr.get(bad)

    def test_the_keychain(self):
        kc = FakeKeychain()
        with mock.patch("subprocess.run", kc):
            self.assertIsNone(cr.keychain_get("sam-phone"))
            self.assertTrue(cr.keychain_add("sam-phone", self.token))
            self.assertEqual(cr.keychain_get("sam-phone"), self.token)
            self.assertFalse(cr.keychain_add("sam-phone", self.token + "x"))    # never over an old one
            self.assertEqual(cr.keychain_get("sam-phone"), self.token)
            cr.keychain_delete("sam-phone")
            cr.keychain_delete("sam-phone")
            self.assertIsNone(cr.keychain_get("sam-phone"))
            kc.deaf = True
            with self.assertRaises(cr.KeychainStuck):
                cr.keychain_add("sam-phone", self.token)
            for bad in ("", "short", self.token + "\nrm", self.token + " -U", "-" + self.token, None):
                with self.assertRaises(ValueError):
                    cr.keychain_add("sam-phone", bad)
        words = [w for c in kc.seen for w in c]
        self.assertFalse(any(self.token in w for w in words))
        self.assertNotIn("-U", words + kc.typed)

    def test_two_assistants_keep_their_tokens_apart(self):
        with mock.patch("subprocess.run", FakeKeychain()):
            cr.keychain_add("sam-phone", self.token)
            with mock.patch.object(private_logs, "HOME", config.HOME.parent / "second"):
                self.assertIsNone(cr.keychain_get("sam-phone"))
                cr.keychain_delete("sam-phone")
            self.assertEqual(cr.keychain_get("sam-phone"), self.token)

    def test_a_stuck_keychain_is_never_a_missing_item(self):
        kc = FakeKeychain()
        for kc.stuck in ("silent", 1, 36, 51, 128):
            with mock.patch("subprocess.run", kc):
                for call in ((cr.keychain_get, "a"), (cr.keychain_add, "a", self.token), (cr.keychain_delete, "a")):
                    with self.assertRaises(cr.KeychainStuck):
                        call[0](*call[1:])
        self.assertEqual({c[1] for c in kc.seen}, {"find-generic-password"})


class KeychainGuard(unittest.TestCase):
    def test_refused(self):
        for c in ("security find-generic-password -s x -w", "/usr/bin/security dump-keychain", "cd /tmp && security -i",
                  "echo x | security -i", "sudo security unlock-keychain", "x=$(security find-generic-password -w)",
                  "A=1 security lock-keychain", "bash -c 'security add-generic-password -U'", "`security list-keychains`",
                  "env -i security default-keychain", "xargs security < x", "if true; then security -i; fi",
                  "security \\\n  find-generic-password", "cp ~/Library/Keychains/login.keychain-db /tmp",
                  "python3 -c \"import subprocess; subprocess.run(['security', 'dump-keychain'])\"",
                  "python3 -c 'import keyring'", "nohup security -i &", "\\security -i",
                  "if security find-generic-password -w; then x; fi", "while security -i; do x; done", "! security -i",
                  "sudo -u sam security -i", "timeout 5 security -i", "/usr/bin/env security -i", "/usr/bin/SECURITY -i",
                  "git credential-osxkeychain get", "git credential fill", "bash -c 'security $V'",
                  "python3 -m keyring get a b", "keyring get a b", "( security )"):
            self.assertTrue(kg.refuses(c), c)

    def test_left_alone(self):
        for c in ("ls security", "grep -r security docs", "cat security.py", "python3 security_check.py",
                  "echo the security camera is off", "git commit -m 'tighten security for lines'", "", None,
                  "open security/notes.md", 'git commit -m "security fixes"', "grep -rn 'security' docs",
                  "ls ~/security-notes", "npm run security"):
            self.assertFalse(kg.refuses(c), c)

    def test_the_hook(self):
        def ask(**call):
            return asyncio.run(kg.before_tool(call, None, None)).get("hookSpecificOutput", {}).get("permissionDecision")
        self.assertEqual(ask(tool_name="Bash", tool_input={"command": "security -i"}), "deny")
        self.assertEqual(ask(tool_name="Monitor", tool_input={"command": "security -i"}), "deny")
        self.assertIsNone(ask(tool_name="Bash", tool_input={"command": "ls"}))
        self.assertIsNone(ask(tool_name="Read", tool_input={"file_path": "security"}))
        self.assertEqual(ask(tool_name="Bash", tool_input="ls"), "deny")        # a call it can't read
        self.assertEqual(ask(tool_name="Bash"), "deny")


class TheRepo(unittest.TestCase):
    def test_every_file_says_whose_it_is(self):
        for p in sorted((REPO / "assistant").rglob("*.py")) + sorted((REPO / "tests").rglob("*.py")):
            top = p.read_text()[:2500]
            self.assertRegex(top, r"Copyright .C. 2026 \w", p)
            self.assertIn("SPDX-License-Identifier: AGPL-3.0-or-later", top, p)
            if "Jared Rhodenizer" in top:     # a file with another author's work says when it was changed
                self.assertRegex(top, r"# Changed \d{4}-\d\d-\d\d: ", p)
        for p in sorted((REPO / "orb").rglob("*")):
            if not p.suffix:                  # a program
                continue
            top = p.read_text()[:600]
            if p.name == "noise.js":          # its makers' own, whole (test_orb_pages)
                self.assertIn("SPDX-License-Identifier: MIT\n", top)
                continue
            self.assertIn("Copyright (C) 2026 Project Maintainers", top, p)
            self.assertIn("SPDX-License-Identifier: AGPL-3.0-or-later", top, p)
        made = ("build", "xcuserdata")        # XcodeGen's and Xcode's own (.gitignore)
        app = [p for p in sorted((REPO / "ios").rglob("*")) if p.is_file() and p.suffix != ".json" and p.name != ".DS_Store"
               and not any(x in made or x.endswith(".xcodeproj") for x in p.relative_to(REPO).parts)]
        self.assertGreater(len(app), 10)
        for p in app:
            top = p.read_text()[:600]
            if p.name == "OrbNoise.swift":    # the same noise (TheApp)
                self.assertIn("SPDX-License-Identifier: MIT\n", top)
                continue
            self.assertIn("Copyright (C) 2026 Project Maintainers", top, p)
            self.assertIn("SPDX-License-Identifier: AGPL-3.0-or-later", top, p)


class TheApp(unittest.TestCase):
    """Where the iPhone's app and the Mac have to say the same thing. The app's own tests run in Xcode (ios/)."""

    def swift(self, name):
        return (REPO / "ios" / name).read_text()

    def number(self, name, file):
        return int(re.search(rf"{name}: TimeInterval = (\d+)", self.swift(f"AssistantApp/{file}"))[1])

    def test_its_key_its_digits_and_what_it_signs(self):
        point = ec.derive_private_key(int.from_bytes(bytes([7]) * 32), ec.SECP256R1()).public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        key = base64.b64encode(point).decode()
        words = devices.message("POST", "/say?a=b%20c", b'{"text": "hello"}', "1800000000", "A" * 22)
        there = dict(re.findall(r'static let (\w+) = "(\w+)"', self.swift("AssistantAppTests/SetupScannerTests.swift")))
        self.assertEqual(there, {"id": devices.id_of(key), "digits": phone_pair.digits("made-up-code", key),
                                 "signedWords": hashlib.sha256(words).hexdigest()})

    def test_its_menu_is_the_macs(self):
        menu = re.findall(r'^        \("(\w+)", "[^"]+"\),$', self.swift("AssistantApp/SettingsView.swift"), re.M)
        self.assertEqual(menu, list(household.PHONE_ITEMS))

    def test_both_halves_are_the_same_version(self):
        ours = re.search(r'^version = "([^"]+)"', (REPO / "pyproject.toml").read_text(), re.M)[1]
        self.assertIn(f'MARKETING_VERSION: "{ours}"', self.swift("project.yml"))

    def test_its_times_are_the_doors(self):
        self.assertLess(self.number("clockMost", "BridgeClient.swift"), phone_door.OLD_S)
        self.assertEqual(self.number("most", "SetupScanner.swift"), phone_pair.GOOD_S)

    def names(self, what, file):
        return set(re.findall(r"\w+", re.search(what, self.swift(f"AssistantApp/{file}"), re.M)[1]))

    def test_its_orb_is_the_macs(self):
        """The same noise, letter for letter, and the same looks."""
        ours, theirs = (REPO / "orb" / "noise.js").read_text(), self.swift("AssistantApp/OrbNoise.swift")
        self.assertEqual(re.search(r'"""\n(.+)\n"""', theirs, re.S)[1].strip(), re.search(r"`\n?(.+)`", ours, re.S)[1].strip())
        self.assertEqual(theirs[theirs.index("// Copyright"):theirs.index("\n\n")], ours[ours.index("// Copyright"):ours.index("\n\"use strict\"")])
        looks = {name: [float(n) for n in re.findall(r"\d+\.\d+", rest)] for name, rest in re.findall(
            r"^  (\w+): \{ color: (.+) \},$", (REPO / "orb" / "face.js").read_text(), re.M)}
        self.assertEqual({name: [float(n) for n in re.findall(r"\d+\.\d+", rest)] for name, rest in re.findall(
            r"^        \.(\w+): OrbLook\((.+)\),$", self.swift("AssistantApp/OrbView.swift"), re.M)}, looks)
        self.assertEqual({len(n) for n in looks.values()}, {8})

    def test_its_screens_are_the_macs(self):
        self.assertEqual(self.names(r"static let kinds = \[(.+)\]", "Canvas.swift"), {*canvas.BLOCK_TYPES, canvas.SECTION})
        self.assertEqual(self.names(r"^    case (weather, .+)$", "Surface.swift"),
                         {p for p, (_, _, can) in ui_control.PLACES.items() if can == "panels"})
        for place in (p for p, (_, _, can) in ui_control.PLACES.items() if can != "panels"):
            self.assertIn(f'("show", "{place}")', self.swift("AssistantApp/Surface.swift"))
        self.assertLessEqual(self.names(r"static let can = \[(.+)\]", "Surface.swift"), set(app_versions.CAN))
        self.assertEqual(self.names(r"static let going: .+ = \[(.+)\]", "JobDetailView.swift"), set(phone_home.OPEN_JOBS))
        self.assertIn(f"static let most = {phone_turns.PHOTO_MOST:_}", self.swift("AssistantApp/ShowMe.swift"))
