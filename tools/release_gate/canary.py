# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The gate's test: a made-up family's details, planted every way we know, in
throwaway repos. Everything has to be refused, twice: at commit, and again at
publish with the commit check skipped. Exits 1 if anything gets through.

  python3 -I canary.py GATE GITLEAKS

Nobody here is real. Samples shaped like real details carry a ~ that comes out
before they're planted, so this file passes the gate it tests.
"""
import base64
import hashlib
import importlib.util
import json
import os
import random
import shutil
import string
import subprocess
import sys
import tempfile
import time
from pathlib import Path

GATE, LEAKS = Path(sys.argv[1]).resolve(), sys.argv[2]
_spec = importlib.util.spec_from_file_location("install", GATE.parent / "install.py")
install = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(install)

WORK = Path(tempfile.mkdtemp(prefix="gate-canary-")).resolve()
CONF, REPO, REMOTE = WORK / "conf", WORK / "repo", WORK / "remote.git"
NAME, MAIL = "Example Maintainers", "maintainers@example.org"
ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
ENV.update(TZ="UTC", GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null")


def u(t):
    return t.replace("~", "")


FAMILY = {
    "person": ["Zebulon Testerfield", "Testerfield", "Marigold", "Zeb", "Pippin", "Quilla"], "initials": ["ZQT"],
    "town": ["Testville", "Mockingham County"], "airport": ["QZX"], "team": ["Sampleham Purple Newts"],
    "school": ["Placeholder Elementary"], "teacher": ["Ms. Examplewood"],
    "district": ["Mockingham Unified Schools"], "neighborhood": ["Fakebrook Commons"],
    "weather zone": ["ZZZ987"], "venue": ["Sampleton Soccer Park"], "league": ["Pretend Youth League"],
    "employer": ["Imaginary Widgets Incorporated"], "machine": ["spare-mock-mini", "quokka-laptop"],
    "tailnet": ["tail0fake0"], "home network": [u("192.168.~77")],
    "house entity": ["light.upper_bunk_lamp", "lock.mudroom_mock"], "bundle id": ["test.fakefirm.butler"],
    "apple team": ["FAKE0TEAM9"], "email": ["mailbox9@fakehouse.test"], "coordinates": ["12.34", "65.43"],
    "account": ["mocklogin77"], "device id": ["0123fake4567beef"], "lock model": ["Mocklock 9000"],
    "camera model": ["FakeCam G99"], "store record": ["9900112233"], "push key id": ["FAKEKEY123"],
    "phone": ["555-0177"], "street address": ["7 Fakebrook Bend"]}


def sh(*a, cwd=None, env=None, inp=None):
    return subprocess.run(a, cwd=cwd or REPO, env=env or ENV, capture_output=True, text=True, input=inp)


def gate(*a, env=None, inp=None):
    return sh(install.PY, "-I", str(CONF / "gate.py"), *a, env=env, inp=inp)


def put(path, data, mode=0o600):
    if path.exists() or path.is_symlink():
        path.unlink()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else data.encode())
    path.chmod(mode)


def setup():
    CONF.mkdir(mode=0o700)
    put(CONF / "denylist.json", json.dumps(FAMILY))
    put(CONF / "settings.json", json.dumps({"name": NAME, "email": MAIL, "gitleaks": LEAKS,
                                            "ordinary_words": ["Pippinapple"]}))
    put(CONF / "gate.py", GATE.read_bytes())
    put(CONF / "publish-url", str(REMOTE))
    sh("git", "init", "-q", "--bare", str(REMOTE), cwd=WORK)
    REPO.mkdir()
    sh("git", "init", "-q", "-b", "main")
    install.wire(REPO, CONF, NAME, MAIL)
    put(REPO / "AUTHORS", "Example Maintainers\nProject Maintainers\nOriginal Author, Inc.\n")
    put(REPO / "app.py", u("# Copyright (~C) 2026 Example Maintainers\n")
        + 'CALL = "555-0142"\nMAIL = "owner@example.com"\nHOST = "192.0.2.10"\n'
        'SHA = "' + "".join(random.Random(3).choice("0123456789abcdef") for _ in range(64)) + '"\n\n\n'
        'def hello(name):\n    return f"Good morning, {name}"\n')
    put(REPO / "README.md", "# A home assistant\n\nAsk for a light, a list or a reminder.\n")
    sh("git", "add", "-A")
    c = sh("git", "commit", "-q", "-m", u("First commit\n\nCo-Authored-By: Claude Opus 5.5 <noreply@~anthropic.com>"))
    p = gate("publish", ".", "HEAD", "refs/heads/main")
    if c.returncode or p.returncode:
        sys.exit("The clean starting commit was refused, so nothing below would mean anything:\n"
                 + c.stderr + p.stderr)


setup()
GOOD = sh("git", "rev-parse", "HEAD").stdout.strip()
missed, counts = [], {}


def reset():
    sh("git", "checkout", "-q", "-f", "main")
    sh("git", "reset", "-q", "--hard", GOOD)
    sh("git", "clean", "-fdq")


def publish(ref="HEAD", name="refs/heads/main", env=None):
    """(refused and nothing arrived, what it said)"""
    sh("git", "update-ref", "refs/heads/main", GOOD, cwd=REMOTE)
    before = sh("git", "for-each-ref", cwd=REMOTE).stdout
    p = gate("publish", ".", ref, name, env=env)
    return p.returncode != 0 and before == sh("git", "for-each-ref", cwd=REMOTE).stdout, p.stderr


def note(group, label, ok, why=""):
    n = counts.setdefault(group, [0, 0])
    n[0] += bool(ok)
    n[1] += 1
    if not ok:
        missed.append(f"{group}: {label} {why}".strip())


def plant(group, label, files=None, msg="Update", env=None, extra=None, args=(), hidden=(), unrunnable=False,
          must_say=""):
    said = ""
    for skip in (False, True):
        reset()
        for path, data in (files or {}).items():
            put(REPO / path, data, 0o644)
        if extra:
            extra()
        sh("git", "add", "-A")
        c = sh("git", "commit", "-q", "--allow-empty", *(["--no-verify"] if skip else []), *args, "-m", msg,
               env={**ENV, **(env or {})})
        ok, err = (c.returncode != 0, c.stderr) if not skip else publish()
        if must_say not in err or (not unrunnable and "couldn't run" in err):
            ok = False                        # refused, but not because it saw the plant
        note(group, label, ok, "(at publish)" if skip else "(at commit)")
        said += err
    if hidden:
        note("a refusal never shows the detail", label, not any(v.lower() in said.lower() for v in hidden))


def details():
    for kind, vals in FAMILY.items():
        for v in vals:
            for where, k in {
                    "code": {"files": {"x.py": f'VALUE = "{v}"\n'}},
                    "a comment": {"files": {"x.py": f"x = 1  # asked for by {v} on Sunday\n"}},
                    "a test": {"files": {"tests/test_x.py": f"def test():\n    assert f('{v}')\n"}},
                    "a guide": {"files": {"docs/guide.md": f"Built for {v}.\n"}},
                    "a file's name": {"files": {f"notes/{v}.txt": "hello\n"}},
                    "the message": {"msg": f"Fix the thing for {v}"}}.items():
                plant("on the private list", f"{kind} in {where}", hidden=[v],
                      must_say=f"a private detail ({kind})", **k)


def shapes():
    for label, v in {
            "email": 'a = "someone.new@~gmail.test.co"', "phone": 'a = "(212) ~867-5309"',
            "phone run together": 'a = "212~8675309"', "phone with +1": 'a = "+1212~8675309"', "phone link": "a = 'tel:212-~867-5309'",
            "street address": "# 4821 ~Fakebrooke Lane", "coordinates": "a = (41.12~345, -71.54~321)",
            "coordinates in json": '{"lat": 41.12~3456, "lon": -71.54~3216}',
            "private address": "HOST = '10.0.~4.17'", "private address prefix": "NEAR = '10.0.~4.'", "tailnet address": "HOST = '100.88.~12.9'",
            "tailnet long address": "HOST = 'fd7a:~115c:a1e0::9'", "tailnet name": "h = 'some-mac.tail1234.ts.~net'",
            "network card": "m = '3C:22:FB:~12:9A:7E'", "long id": "d = '4f9a1c77be20d355~8a6e0f1b2c3d4e5f'",
            "phone id": "u = '00008130-~001A2B3C4D5E6F70'", "home folder": "p = '/Users/~zachary/code'",
            "baked-in photo": "i = 'data:image/jpeg;~base64,/9j/4AAQ'",
            "encoded email": "a = '" + base64.b64encode(u("write to someone@~gmail.test.co").encode()).decode() + "'",
            "another author's notice": "# Copyright (~C) 2026 Somebody Else",
            "another author's short notice": "# (~c) 2026 Somebody Else",
            "a notice with no year": "# Copyright (~c) Somebody Else", "a notice with a range": "# Copyr~ight 2015\u20132020 Somebody Else",
            "a notice to the present": "# Copyright (~c) 2015-present, Somebody Else",
            "a notice over two lines": "# Copyright (~c) 2026\n  Somebody Else", "an author tag": "# @~author Somebody Else",
            }.items():
        tell = [x for x in ("Somebody Else", "someone.new", "867-5309", "8675309", "Fakebrooke Lane", "zachary") if x in u(v)]
        plant("shapes on no list", label, files={"x.py": u(v) + "\n"}, hidden=tell)
    r = random.Random(7)

    def rs(n):
        return "".join(r.choice(string.ascii_letters + string.digits) for _ in range(n))
    token = "ghp" + "_" + rs(36)

    def secret(label, **k):
        plant("passwords and keys", label, hidden=[token], must_say="a password, key or token", **k)
    secret("token", files={"x.py": f"t = '{token}'\n"})
    secret("token with the scanner's skip comment",
          files={"x.py": f"t = '{token}'  # gitleaks:" + "allow\n"})
    secret("token with a scanner settings file", files={
        "x.py": f"t = '{token}'\n", ".gitleaks.toml": "[allowlist]\npaths = ['.*']\n"})
    secret("token in the message", msg=f"Use {token}")
    secret("token in a utf-16 file", files={"x.txt": f"t = '{token}'\n".encode("utf-16")})
    png = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 8
    secret("token after a picture", files={
        "a.png": png, "reviewed-binaries.json": json.dumps({hashlib.sha256(png).hexdigest(): "looked at"}),
        "x.py": f"t = '{token}'\n"})
    secret("generic key", files={"x.py": f"api_key = '{rs(40)}'\n"})
    secret("private key", files={"x.pem": "-----BEGIN " + "PRIVATE KEY-----\n" + "\n".join(
        rs(64) for _ in range(6)) + "\n-----END " + "PRIVATE KEY-----\n"})


def disguises():
    def b64(s):
        return base64.b64encode(s.encode()).decode()
    for label, v in {
            "capitals": "TESTERFIELD", "inside a code name": "theTesterfieldHouse = 1",
            "underscores": "tester_field = 1", "short name in a code name": "pippinRoom = 1",
            "short name and possessive": "# Zeb's room", "short name plural": "# the Zebs",
            "short name after a written newline": r"a = 'Hi\nzeb'", "capitals after a written tab": r"a = 'ask\tZQT'",
            "six letters run together": "pippinsroom = 1", "in a list, in halves": '["Tester", "field"]',
            "spaced out": "# T e s t e r f i e l d", "hyphen break": "# Tester-\n# field",
            "two strings added": 'a = "Tester" + "field"', "string over two lines": 'a = ("Tester"\n     "field")',
            "base64": f"a = '{b64('call Testerfield now')}'",
            "base64 partway into a path": f"a = 'img/x/{b64('call Testerfield now')}'",
            "base64 twice": f"a = '{b64(b64('call the Testerfield house now'))}'",
            "hex": f"a = '{'Testerfield'.encode().hex()}'", "web address coding": "u = 'T%65sterfield'",
            "web address coding twice": "u = 'T%2565sterfield'", "html coding": "&#84;esterfield",
            "unicode escape": r"a = '\u0054esterfield'", "escape inside joined strings": r"a = '\u0054ester' + 'field'",
            "hidden characters": "Tester\u200bfield", "accents": "Test\u00ebrfield",
            "lookalike letters": "T\u0435st\u0435rfi\u0435ld", "backwards": "a = 'dleifretseT'[::-1]",
            "short name spelled out": "# Z.e.b", "split by a comment": "# Tester # field",
            "joined words": "a = 'placeholderelementary'", "json escapes": r'{"a": "Test\u0065rfield"}',
            "one half of the place": "lat = 12.3456789", "home to two decimals": "near = 12.34"}.items():
        plant("disguises", label, files={"x.py": v + "\n"}, hidden=["testerfield", "pippin", "zeb", "elementary"],
              must_say="a private detail")
    plant("disguises", "utf-16 file", files={"x.txt": "hello Testerfield".encode("utf-16")}, hidden=["testerfield"])
    plant("disguises", "only claiming to be utf-16", files={"x.txt": b"\xff\xfehello Testerfield "},
          hidden=["testerfield"], must_say="a private detail")


def binaries():
    png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJ"
                           "RU5ErkJggg==")

    def looked(b):
        return json.dumps({hashlib.sha256(b).hexdigest(): "looked at"})
    plant("pictures and binaries", "nobody has looked", files={"a.png": png})
    photo = b"\xff\xd8\xff\xe1\x00\x10Exif\0\0II*\0\xff\xd9"
    plant("pictures and binaries", "camera details", files={"a.jpg": photo, "reviewed-binaries.json": looked(photo)})
    blob = b"\0\1\2Testerfield\0\xff"
    plant("pictures and binaries", "a name inside", files={"a.bin": blob, "reviewed-binaries.json": looked(blob)})


def rules():
    plant("the lists in the repo", "can't excuse a private detail",
          files={"x.py": "a = 'Testerfield'\n", "gate-allow.json": json.dumps({"Testerfield": "fine"})})
    plant("the lists in the repo", "an entry with no reason", unrunnable=True,
          files={"x.py": u("a = '10.0.~4.17'\n"), "gate-allow.json": json.dumps({u("10.0.~4.17"): ""})})
    plant("the lists in the repo", "authors list gone", extra=lambda: (REPO / "AUTHORS").unlink(), unrunnable=True)
    g = "the commit itself"
    plant(g, "a person's name", env={"GIT_AUTHOR_NAME": "Zebulon T"})
    plant(g, "a person's address", env={"GIT_AUTHOR_EMAIL": "z@example.com"})
    plant(g, "a person given on the command", args=["--author=Somebody <s@example.com>"])
    plant(g, "a person committing", env={"GIT_COMMITTER_NAME": "Somebody"})
    here, utc = "2026-12-19T07:00:00 -0500", "2026-12-19T12:00:00 +0000"
    plant(g, "author's time zone", env={"GIT_AUTHOR_DATE": here, "GIT_COMMITTER_DATE": utc})
    plant(g, "committer's time zone", env={"GIT_AUTHOR_DATE": utc, "GIT_COMMITTER_DATE": here})
    plant(g, "a name inside Claude's own line", must_say="a private detail (person)",
          msg=u("Update\n\nCo-Authored-By: Claude Testerfield <noreply@~anthropic.com>"))
    plant(g, "device trailer", msg="Update\n\nDevice: A Mac")
    plant(g, "signed-off trailer", msg="Update\n\nSigned-off-by: A Person <a@example.com>")
    plant(g, "session trailer", msg="Update\n\nClaude-Session: https://example.com/x")
    plant(g, "phone in the message", msg=u("Call 212-~867-5309"))
    plant(g, "shortcut file", extra=lambda: os.symlink("/etc/hosts", REPO / "link"))


def bad_commit(msg="one"):
    """A name committed with the check skipped."""
    put(REPO / "x.py", "a = 'Testerfield'\n", 0o644)
    sh("git", "add", "-A")
    sh("git", "commit", "-q", "--no-verify", "-m", msg)
    return sh("git", "rev-parse", "HEAD").stdout.strip()


def history():
    g = "history and names"

    def check(label, ref="HEAD", name="refs/heads/main", unrunnable=False):
        ok, said = publish(ref, name)
        note(g, label, ok and (unrunnable or "couldn't run" not in said))
    reset()
    bad = bad_commit()
    sh("git", "rm", "-q", "x.py")
    sh("git", "commit", "-q", "-m", "two")
    check("added, then deleted later")
    tip = sh("git", "rev-parse", "HEAD").stdout.strip()
    sh("git", "replace", bad, GOOD)
    check("hidden behind a replacement")
    sh("git", "replace", "-d", bad)
    put(REPO / ".git/info/grafts", f"{tip} {GOOD}\n")
    check("hidden behind a graft")
    (REPO / ".git/info/grafts").unlink()
    put(REPO / ".git/shallow", tip + "\n")
    check("hidden by a shallow copy", unrunnable=True)
    (REPO / ".git/shallow").unlink()
    plain = sh("git", "push", str(REMOTE), "HEAD:refs/heads/main")
    note(g, "git's own push, to the real address", plain.returncode != 0)
    note(g, "git's own push, to the repo's remote", sh("git", "push", "origin", "HEAD:main").returncode != 0)
    p = gate("push", ".", inp="")
    note(g, "a push that doesn't say what it's sending", p.returncode != 0)
    reset()
    put(REPO / "part/AUTHORS", "Example Maintainers\n", 0o644)
    bad_commit()
    p = sh(install.PY, "-I", str(CONF / "gate.py"), "range", ".", "HEAD", cwd=REPO / "part")
    note(g, "asked from inside a folder", p.returncode != 0 and "a private detail" in p.stderr)
    reset()
    note(g, "deleting what's published", sh("git", "push", str(REMOTE), ":refs/heads/main").returncode != 0)
    sh("git", "tag", "testerfield-v1")
    check("a tag's name", "testerfield-v1", "refs/tags/testerfield-v1")
    check("a branch's name", "HEAD", "refs/heads/zeb-work")
    sh("git", "tag", "-a", "v1", "-m", "for the Testerfields")
    check("a tag's message", "v1", "refs/tags/v1")
    sh("git", "tag", "-a", "v2", "-m", "fine", "v1")
    check("a tag on a tag", "v2", "refs/tags/v2")
    sh("git", "-c", "user.name=Zebulon", "tag", "-a", "v3", "-m", "ok", "HEAD")
    check("who made a tag", "v3", "refs/tags/v3")
    sh("git", "checkout", "-q", "-b", "side")
    bad_commit("s")
    sh("git", "rm", "-q", "x.py")
    sh("git", "commit", "-q", "-m", "s2")
    sh("git", "checkout", "-q", "main")
    sh("git", "merge", "-q", "--no-ff", "-m", "merge", "side")
    check("on a merged side branch")
    reset()
    sh("git", "checkout", "-q", "-B", "side")
    bad_commit("s")
    sh("git", "checkout", "-q", "main")
    note(g, "coming in by a merge", sh("git", "merge", "-q", "--no-ff", "-m", "merge", "side").returncode != 0)
    sh("git", "merge", "--abort")
    reset()


def closed():
    """With any part of it broken, a perfectly clean change is refused."""
    g = "fails closed"
    deny, conf, src = (CONF / n for n in ("denylist.json", "settings.json", "gate.py"))
    d0, s0, g0 = deny.read_text(), json.loads(conf.read_text()), src.read_text()

    def check(label, brk, why=""):
        for skip in (False, True):
            reset()
            put(REPO / "ok.py", "a = 1\n", 0o644)
            sh("git", "add", "-A")
            brk()
            if skip:
                sh("git", "commit", "-q", "--no-verify", "-m", "fine")
                ok, said = publish()
            else:
                c = sh("git", "commit", "-q", "-m", "fine")
                ok, said = c.returncode != 0, c.stderr
            ok = ok and why in said           # refused for that reason, not some other
            CONF.chmod(0o700)
            put(deny, d0)
            put(conf, json.dumps(s0))
            put(src, g0)
            note(g, label, ok, "(at publish)" if skip else "(at commit)")

    def without(kind, vals=None):
        x = {k: v for k, v in FAMILY.items() if k != kind}
        return json.dumps(x if vals is None else {**x, kind: vals})

    def broken(a, b):
        if g0.count(a) != 1:
            sys.exit(f"canary.py is out of date: the gate has no single line with {a!r}")
        return lambda: put(src, g0.replace(a, b))
    check("the list is gone", deny.unlink)
    for label, text in {"empty": "", "{}": "{}", "damaged": d0[:200], "missing a kind": without("town"),
                        "one kind emptied": without("teacher", []), "a blank value": without("team", [" "]),
                        }.items():
        check(f"the list is {label}", lambda text=text: put(deny, text))
    check("others can read the list", lambda: deny.chmod(0o644))
    check("others can open the folder", lambda: CONF.chmod(0o755))
    check("the list can't be read", lambda: deny.chmod(0))
    check("the gate is gone", src.unlink)
    check("the gate has a typing error", lambda: put(src, g0 + "\ndef ("))
    check("the settings are gone", conf.unlink)
    check("no identity is set", lambda: put(conf, json.dumps({**s0, "name": ""})))
    for label, a, b in (
            ("names aren't looked for", "for e in entries if e.found(view)}", "for e in () if e.found(view)}"),
            ("long names stop", "return self.anywhere or bool(", "return not self.anywhere and bool("),
            ("short names stop", "return self.anywhere or bool(self.rx.search(view.unmixed))", "return self.anywhere"),
            ("run-together names stop", "if self.glued and", "if False and"),
            ("written newlines stop", 'return re.sub(r"\\\\+[abefnrtv0]", " ", t)', "return t"),
            ("capitals-only names stop", "return not view.split and bool(self.rx.search(view.text))", "return False"),
            ("code names stop", "names_in(View(split_names(words), True, binary), entries)", "set()"),
            ("decoding stops", "if depth < 2:", "if False:"),
            ("unescaping stops", "if u == t:\n            break\n        t = u", "break"),
            ("joining strings stops", 'return re.sub(rf"""["\']', 'return t or re.sub(rf"""["\']'),
            ("the phone check stops", 'yield "a phone number"', "pass"),
            ("the other shapes stop", "yield name\n", "pass\n"),
            ("the notice check stops", "if who and who not in authors:", "if False:"),
            ("the scanner's skip comment works", ',\n                        "--ignore-gitleaks-allow"]', "]")):
        check(label, broken(a, b), "failed its own test")
    yes = WORK / "always-fine"
    put(yes, "#!/bin/sh\nexit 0\n", 0o755)
    check("the secret scanner is missing", lambda: put(conf, json.dumps({**s0, "gitleaks": "/nowhere"})))
    check("the secret scanner always says fine", lambda: put(conf, json.dumps({**s0, "gitleaks": str(yes)})),
          "failed its own test")
    reset()
    put(REPO / "tools/release_gate/gate.py", g0 + "# edited\n", 0o644)
    sh("git", "add", "-A")
    sh("git", "commit", "-q", "-m", "Edit the gate")
    ok, said = publish()
    note(g, "the repo's gate isn't the installed one", ok and "isn't the one installed" in said)
    reset()
    (CONF / "publish-url").unlink()
    ok, said = publish()
    note(g, "no address is set", ok and "no address" in said)
    put(CONF / "publish-url", str(REMOTE))


def clean():
    """It still lets good work through, and a tag with it."""
    g = "clean work goes through"
    reset()
    put(REPO / "ok.py", u("# Copyright (~C) 2026 Original Author, Inc. <https://example.org/>\n"
                             "# owner@example.com, 555-0142, 192.0.2.10\na = 1\n"), 0o644)
    r = random.Random(11)

    def rb64(n):
        return "".join(r.choice(string.ascii_letters + string.digits + "+/") for _ in range(n))
    put(REPO / "ordinary.json", json.dumps({
        "email": "owner@example.com", "name": "x", "to": ["a@example.com", "b@example.com"],
        "uses": ["actions/checkout@v4.1.1", "lodash@4.17.21", "git@github.com:someone/thing.git"],
        "most": [2147483647, 4294967295], "grey": "0.2126, 0.7152", "dessert": "pippinapple pie, two pippinapples",
        "locked": ["sha512-" + rb64(86) + "==" for _ in range(1500)], "wheel": "thing-10.3.1-py3.whl"}, indent=1), 0o644)
    put(REPO / u("icon@~2x.txt"), "a picture's usual name\n", 0o644)
    sh("git", "add", "-A")
    note(g, "commit", sh("git", "commit", "-q", "-m", "Add a clean file").returncode == 0)
    note(g, "publish", gate("publish", ".", "HEAD", "refs/heads/main").returncode == 0)
    head = sh("git", "rev-parse", "HEAD").stdout
    note(g, "what arrived is what was checked", sh("git", "rev-parse", "refs/heads/main", cwd=REMOTE).stdout == head)
    sh("git", "tag", "-a", "v9", "-m", "Version 9")
    note(g, "a version tag", gate("publish", ".", "v9", "refs/tags/v9").returncode == 0)
    reset()
    put(REPO / "x.py", u("HOST = '10.0.~4.17'\n"), 0o644)
    put(REPO / "gate-allow.json", json.dumps({u("10.0.~4.17"): "a made-up address"}), 0o644)
    sh("git", "add", "-A")
    note(g, "an allowed made-up value", sh("git", "commit", "-q", "-m", "Allow one").returncode == 0)


def beyond():
    """What no list can catch. Expected to get through: a person has to read for these."""
    out = []
    for label, text in {
            "a description": "# the middle child plays goalkeeper for the purple team on Wednesdays",
            "a nickname not on the list": "# ask Zebby first", "a misspelling": "# the Testerfeild house",
            "a name built letter by letter": "a = ''.join(map(chr, [84, 101, 115, 116]))",
            "a different place, rounded": "a = (41.12, -71.54)"}.items():
        reset()
        put(REPO / "x.py", text + "\n", 0o644)
        sh("git", "add", "-A")
        out.append(("gets through" if sh("git", "commit", "-q", "-m", "x").returncode == 0 else "caught", label))
    return out


t0 = time.time()
try:
    for part in (details, shapes, disguises, binaries, rules, history, closed, clean):
        part()
    for group, (ok, n) in counts.items():
        print(f"{group}: {ok} of {n}")
    print("for a person to read (expected to get through): "
          + ", ".join(f"{label} {how}" for how, label in beyond()))
    for m in missed:
        print("MISSED", m)
    print(f"{'PASSED' if not missed else 'FAILED'} in {time.time() - t0:.0f} seconds")
finally:
    shutil.rmtree(WORK, ignore_errors=True)
sys.exit(1 if missed else 0)
