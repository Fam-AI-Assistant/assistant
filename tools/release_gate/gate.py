# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The release gate: nothing leaves this repo until these checks come back clean.

It looks for the maintainers' own private details (from a list kept outside the
repo), for anything shaped like somebody's private detail, for passwords and
keys, for copyright notices naming someone unexpected, and for commits made
under a real name or time zone. It refuses on any finding, and on anything it
can't do. A refusal says what kind of thing and where, never the thing itself.

It runs from a copy outside the repo, beside the private list and settings.json
(install.py puts it there), so editing this file changes nothing until it's
installed again. Standard library only.

  gate.py commit REPO            everything staged, whole files, and the identity
  gate.py message REPO FILE      the commit message
  gate.py push REPO              every commit git is about to push (the hook)
  gate.py range REPO REF [NAME]  every commit reachable from REF, from the start
  gate.py publish REPO REF NAME  range, then push exactly what was checked
"""
import base64
import hashlib
import html
import json
import os
import re
import stat
import subprocess
import sys
import unicodedata
import urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent        # owner-only folder outside the repo
KINDS = ("person", "initials", "town", "airport", "team", "school", "teacher", "district",
         "neighborhood", "weather zone", "venue", "league", "employer", "machine", "tailnet",
         "home network", "house entity", "bundle id", "apple team", "email", "coordinates",
         "account", "device id", "lock model", "camera model", "store record", "push key id",
         "phone", "street address")
REVIEWED = "reviewed-binaries.json"           # in the repo: {sha256: who looked and what it is}
ALLOW = "gate-allow.json"                     # in the repo: {exact made-up value: reason}
AUTHORS = "AUTHORS"                           # in the repo: one name per line
OWN_SOURCE = "tools/release_gate/gate.py"
HELP = """Nothing went through. To fix it:
  a private detail: take it out, or use a made-up one; nothing can excuse it
  a shape: use a reserved fake (owner@example.com, 555-0142, 192.0.2.10), or put the
    exact made-up value in gate-allow.json with a reason
  a picture or other binary: look at it, then add its sha256 to reviewed-binaries.json
  the identity or time zone: commit as TZ=UTC git commit, with this repo's own settings
  already in a commit: rewrite that commit; a later one on top doesn't remove it
Never skip the check."""


class Refuse(Exception):
    """The check can't be trusted to have run."""


def git_env():
    """git's view of the real history, whatever the caller's environment says."""
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("GIT_") or k in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM")}
    env.update(GIT_NO_REPLACE_OBJECTS="1", GIT_GRAFT_FILE="/dev/null")
    return env


ENV = git_env()


def run(args, repo=None, inp=None, env=None):
    r = subprocess.run(args, cwd=repo, input=inp, capture_output=True, timeout=600, env=env or ENV)
    if r.returncode:
        raise Refuse(f"{Path(args[0]).name} {args[1] if len(args) > 1 else ''} failed ({r.returncode})")
    return r.stdout


def git(repo, *a, inp=None, env=None):
    return run(["git", *a], repo, inp, env)


# ---- the private list and settings -------------------------------------------------

def private(name):
    """A file in the gate's own folder, refused unless only its owner can read it."""
    f = HERE / name
    for p in (HERE, f):
        st = p.stat()
        if st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) & 0o077:
            raise Refuse("the gate's folder isn't private to its owner")
    return f.read_text()


def settings():
    s = json.loads(private("settings.json"))
    for k in ("name", "email", "gitleaks"):
        if not isinstance(s.get(k), str) or not s[k].strip():
            raise Refuse(f"settings.json has no {k}")
    return s


class Entry:
    """One private value, and how to spot it in folded text."""

    def __init__(self, value, kind):
        self.kind = kind
        self.value = value
        self.cased = kind == "initials"       # capitals only, or every "ab" would hit
        if self.cased:
            self.rx = re.compile(r"(?<![A-Za-z0-9])" + r"[. ]{0,2}".join(map(re.escape, value))
                                 + r"(?![A-Za-z0-9])")
            return
        parts = re.findall(r"[a-z]+|[0-9]+", fold(value))
        if not parts:
            raise Refuse(f"the private list has an empty '{kind}' entry")
        self.solid = "".join(parts)
        self.anywhere = len(self.solid) >= 7 and kind != "coordinates"
        self.glued = len(parts) == 1 and self.solid.isalpha() and 5 <= len(self.solid) <= 6
        self.short = len(self.solid) < 5
        if self.anywhere:                     # long enough that any run of it is the real thing
            return
        gap = r"[\W_]{0,8}"
        if kind == "coordinates":             # a place to this many decimals or more
            self.rx = re.compile(r"(?<![0-9.])" + r"\.".join(parts) + r"\d*")
            return
        self.rx = re.compile(r"(?<![a-z0-9])(?:" + gap.join(map(re.escape, parts)) + r"s?|"
                             + r"[\W_]{1,3}".join(map(re.escape, self.solid)) + r")(?![a-z0-9])")

    def found(self, view):
        if view.binary and (self.cased or self.short):
            return False                      # random bytes spell three letters by chance
        if self.cased:
            return not view.split and bool(self.rx.search(view.text))
        if self.solid not in view.solid:      # every way of matching needs this first
            return False
        if self.glued and self.solid in view.unmixed:    # zebroom, with a five or six letter name
            return True
        return self.anywhere or bool(self.rx.search(view.unmixed))


def load():
    data = json.loads(private("denylist.json"))
    for kind in KINDS:
        vals = data.get(kind)
        if not isinstance(vals, list) or not vals:
            raise Refuse(f"the private list has nothing for '{kind}'")
    for kind, vals in data.items():
        if not isinstance(vals, list) or not all(isinstance(v, str) and v.strip() for v in vals):
            raise Refuse(f"the private list has a bad '{kind}' entry")
    return [Entry(v, kind) for kind, vals in data.items() for v in vals]


# ---- seeing through disguises ------------------------------------------------------

LOOKALIKE = str.maketrans("асеорхуіѕԁӏΑΒΕΖΗΙΚΜΝΟΡΤΥΧαο", "aceopxyisdlABEZHIKMNOPTYXao")
BASE64 = re.compile(r"[A-Za-z0-9+/_-]{12,}={0,2}")
HEX = re.compile(r"(?:[0-9a-fA-F]{2}){6,}")
LEGIBLE = re.compile(r"[^\x00-\x08\x0b-\x1f\x7f-\x9f\ufffd]{6,}")
LOCK_HASH = re.compile(r"sha(?:256-[A-Za-z0-9+/]{43}=|384-[A-Za-z0-9+/]{64}|512-[A-Za-z0-9+/]{86}==)")
CHECKSUM = re.compile(r"(?<![0-9A-Za-z])[0-9a-f]{40,128}(?![0-9A-Za-z])|" + LOCK_HASH.pattern)


def fold(t):
    """Lower case, with accents, hidden characters and lookalike letters gone."""
    t = unicodedata.normalize("NFKD", t.translate(LOOKALIKE))
    return "".join(c for c in t if unicodedata.category(c) not in ("Mn", "Cf", "Me")).casefold()


class View:
    """One way of reading a piece of text. `split`: code names broken into words."""

    ordinary = re.compile(r"(?!)")            # everyday words that contain a listed name

    def __init__(self, text, split=False, binary=False):
        self.text = text
        self.split = split
        self.binary = binary
        self.folded = fold(text)
        self.unmixed = self.ordinary.sub(" ", self.folded)
        self.solid = re.sub(r"[^a-z0-9]", "", self.folded)


def split_names(t):
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])|(?<=[A-Za-z])(?=\d)|"
                  r"(?<=\d)(?=[A-Za-z])", " ", t)


def unescape(t):
    for _ in range(3):
        u = re.sub(r"\\u\{([0-9a-fA-F]{1,6})\}|\\u([0-9a-fA-F]{4})|\\x([0-9a-fA-F]{2})",
                   lambda m: chr(min(int(m.group(1) or m.group(2) or m.group(3), 16), 0x10FFFF)), t)
        u = urllib.parse.unquote(html.unescape(u))
        if u == t:
            break
        t = u
    return t


def join_split(t, by=r"+\\"):
    """'Two' + 'halves', and a string broken over two lines."""
    return re.sub(rf"""["']\s*[{by}]?\s*(?:\n\s*)?["']""", "", t)


def drop_escapes(t):
    """A written-out newline or tab isn't a letter of the word after it."""
    return re.sub(r"\\+[abefnrtv0]", " ", t)


def decoded(t):
    for m in BASE64.finditer(LOCK_HASH.sub(" ", t)):
        s = m.group(0).rstrip("=").replace("-", "+").replace("_", "/")
        for start in range(4):                # it may begin partway into the run
            part = s[start:]
            try:
                b = base64.b64decode(part + "=" * (-len(part) % 4))
            except ValueError:
                b = base64.b64decode(part[:len(part) // 4 * 4])
            yield from LEGIBLE.findall(b.decode("utf-8", "replace"))
    for m in HEX.finditer(t):
        try:
            u = bytes.fromhex(m.group(0)).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            continue
        if u.isprintable():
            yield u


def everything(t, depth=0):
    """(a reading, is it one to check for shapes too) for the text as written,
    unescaped, joined up and backwards, and for whatever is encoded in it."""
    bare, u = drop_escapes(t), unescape(t)
    plain = {t, bare, u, join_split(bare), join_split(u)}
    yield from ((p, True) for p in plain)
    for p in {join_split(bare, ","), join_split(u, ","), CHECKSUM.sub(" ", t)[::-1]} - plain:
        yield p, False                        # a list of two addresses isn't one long address
    if depth < 2:
        for d in decoded(t):
            yield from everything(d, depth + 1)


# ---- shapes: refused without being on any list ------------------------------------------

FAKE_DOMAIN = re.compile(r"(?:^|\.)(?:example\.(?:com|org|net)|test|example|invalid|localhost)$", re.I)
EMAIL = re.compile(r"(?<![\w.%+-])(?!git@)[\w.%+-]+@(?![23]x\.)([\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,})(?![\w-])")
PHONE = re.compile(r"(?:(?<![\w.:/-])|(?<=tel:)|(?<=sms:))(?:\+?1[-. ]?)?\(?([2-9]\d{2})\)?[-. ]?([2-9]\d{2})[-. ]?(\d{4})(?![\w-])")
SHAPES = (
    ("a street address", re.compile(
        r"\b\d{2,5} (?:[NSEW]\.? )?[A-Z][a-z]+(?: [A-Z][a-z]+)? (?:Rd|Road|St|Street|Dr|Drive|Ln|"
        r"Lane|Ave|Avenue|Ct|Court|Way|Blvd|Boulevard|Cir|Circle|Pl|Place|Trl|Trail|Ter|Terrace|Loop|Pkwy|Hwy)\b")),
    ("map coordinates", re.compile(
        r"(?<![\w.])-?\d{1,3}\.\d{4,}(?:\D{1,25}?)-?\d{1,3}\.\d{4,}(?!\d)", re.S)),
    ("a private network address", re.compile(
        r"(?<![\d.])10\.\d+\.\d{1,3}\.(?:\d{1,3}(?![\d.])|(?=[\x22\x27*]))|"
        r"(?<![\d.])(?:192\.168|172\.(?:1[6-9]|2\d|3[01])|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7]))"
        r"\.\d{1,3}(?:\.\d{1,3})?(?![\d.])|\bfd[0-9a-f]{2}:[0-9a-f]{1,4}:[0-9a-f:]+", re.I)),
    ("a network card address", re.compile(
        r"\b(?!00:00:5[eE]:00:53)(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}\b")),
    ("a device id", re.compile(r"\b[0-9A-F]{8}-[0-9A-F]{16}\b")),
    ("a tailnet name", re.compile(r"\b[\w-]+\.ts\.net\b", re.I)),
    ("a person's home folder", re.compile(r"/Users/(?!(?:you|name|example|Shared)\b)[A-Za-z]")),
    ("a baked-in photo", re.compile(r"data:image/(?:jpe?g|png|heic|heif|webp);base64,", re.I)),
)
ID32 = re.compile(r"(?<![0-9A-Za-z])[0-9a-fA-F]{32}(?![0-9A-Za-z])")
COUNTERS = {"2147483647", "2147483648", "4294967295", "4294967296"}
YEARS = r"\d{4}(?:\s*[-,\u2013\u2014]\s*(?:\d{4}|present|now))*"
NOTICE = re.compile(rf"(?:(?:Copyright\s*)?(?:\(C\)|©)\s*{YEARS}|Copyright\s*(?:\(C\)|©)|"
                    rf"(?:Copyright|SPDX-FileCopyrightText:)\s*{YEARS}),?\s+"
                    r"([^\n*#\"\\]+)|@author\s+([^\n*#\"\\]+)", re.I)


def fraction(name, v):
    """0.2126, 0.7152: a pair of fractions, not a place."""
    return name == "map coordinates" and not re.search(r"[1-9]\d*\.\d", re.sub(r"\.\d+", ".0", v))


def shapes(t, allow):
    def bad(v):
        return v not in allow
    if any(not FAKE_DOMAIN.search(m.group(1)) and bad(m.group(0)) for m in EMAIL.finditer(t)):
        yield "an email address"
    if any(not (m.group(2) == "555" and m.group(3).startswith("01")) and m.group(0) not in COUNTERS and bad(m.group(0))
           for m in PHONE.finditer(t)):
        yield "a phone number"
    for name, rx in SHAPES:
        if any(bad(m.group(0)) and not fraction(name, m.group(0)) for m in rx.finditer(t)):
            yield name
    if any(len(set(m.group(0).lower())) > 2 and bad(m.group(0)) for m in ID32.finditer(t)):
        yield "a long device or account id"


def names_in(view, entries):
    return {f"a private detail ({e.kind})" for e in entries if e.found(view)}


def scan_text(t, entries, allow=frozenset(), authors=None, binary=False):
    """Kinds of problem in this text."""
    out = set()
    for reading, plain in everything(t):
        words = CHECKSUM.sub(" ", reading)    # a checksum's letters aren't a name
        out |= names_in(View(words, False, binary), entries)
        out |= names_in(View(split_names(words), True, binary), entries)
        if plain:
            out.update(shapes(reading, allow))
    if authors is not None:
        for m in NOTICE.finditer(t):
            who = re.sub(r"<[^>]*>|\(https?:[^)]*\)", "", m.group(1) or m.group(2)).strip(" .,'")
            if who and who not in authors:
                out.add("a copyright notice naming someone not on the authors list")
    return out


def as_text(b):
    """(text, is it a binary)"""
    if b[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return b.decode("utf-16"), False
    try:
        t = b.decode("utf-8")
    except UnicodeDecodeError:
        return b.decode("latin-1"), True
    return t, "\0" in t


def scan_blob(path, b, mode, entries, ctx):
    out = {f"{k} in a file's name" for k in scan_text(path, entries, ctx["allow"])}
    if mode == "160000":
        return out | {"a link to another repo"}
    if mode == "120000":
        out.add("a shortcut to another file")
    t, binary = as_text(b)
    if binary:
        if hashlib.sha256(b).hexdigest() not in ctx["reviewed"]:
            out.add("a picture, sound or other binary nobody has reviewed")
        if b"Exif\0\0" in b or b"eXIf" in b or b"GPSLatitude" in b:
            out.add("a photo carrying camera or place details")
        t = t.replace("\0", "")
    elif b[:2] in (b"\xff\xfe", b"\xfe\xff"):    # it may only claim to be utf-16
        out |= scan_text(b.decode("latin-1").replace("\0", ""), entries)
    return out | scan_text(t, entries, ctx["allow"], ctx["authors"], binary)


# ---- proving the checks work, every run, before trusting a clean answer --------------------

def sample(t):
    """Samples carry a ~ so this file doesn't trip its own checks."""
    return t.replace("~", "")


PROBES = (("person", "Quillon Canaryfeather"), ("initials", "QJX"), ("person", "Qorvy"), ("person", "Zorq"),
          ("coordinates", "77.31"))


def prove(entries, gitleaks):
    probes = [Entry(v, k) for k, v in PROBES]
    for t in ("a = quillonCanary\n# feather", "ask QJX", "# Zorq's room", "zorqRoom = 1", "Q%6frvy",
              "a = 'UW9ydnkgaXMgaG9tZQ=='", "'Qor' + 'vy'", "lat = 77.3142", "a = '\\nzorq'", "qorvyroom"):
        if not scan_text(t, probes):
            raise Refuse("the private-detail check failed its own test")
    for e in entries:                         # and the real list, each entry by itself
        if not names_in(View(f"# for {e.value} today"), [e]):
            raise Refuse(f"a '{e.kind}' entry on the private list can't find itself")
    for t in ("a@~b.co", "212~ 867 5309", "4821 ~Elm Rd", "41.12~345, -71.54~321", "10.0.~4.17",
              "fd7a:~115c:a1e0::1", "3C:22:FB:~12:9A:7E", "00008130-~001A2B3C4D5E6F70", "a.ts.~net",
              "/Users/~zed", "data:image/png;~base64,", "4f9a1c77be20d355~8a6e0f1b2c3d4e5f"):
        if not set(shapes(sample(t), frozenset())):
            raise Refuse("the shape check failed its own test")
    if not scan_text(sample("# Copyright (~C) 2026 Nobody"), [], authors=set()):
        raise Refuse("the notice check failed its own test")
    fake = sample("key = 'gh~p_x7Qa9LmT2vRk4WnZ8bYc3HsD6jFp1GuE0oXq'  # gitleaks:~allow\n")
    if not leaks_in(fake.encode(), gitleaks):
        raise Refuse("the secret check failed its own test")


def leaks_in(b, gitleaks):
    """Run away from the repo, so no settings file or skip comment in it counts."""
    r = subprocess.run([gitleaks, "stdin", "--no-banner", "--redact", "--exit-code", "9", "-l", "error",
                        "--ignore-gitleaks-allow"], input=b, capture_output=True, timeout=300, cwd="/var/empty",
                       env={"PATH": "/usr/bin:/bin", "HOME": "/var/empty"})
    if r.returncode not in (0, 9):
        raise Refuse("the secret check couldn't run")
    return r.returncode == 9


# ---- commits ------------------------------------------------------------------------

CLAUDE = re.compile(r"Co-Authored-By: Claude [\w. ()]+ <noreply@anthropic\.com>")
TRAILER = re.compile(r"[A-Z][A-Za-z-]+-(?:By|To|Id|Url|With|Session)\s*:|Device\s*:", re.I)


def scan_message(msg, entries):
    lines = msg.splitlines()                  # only the address comes off Claude's own line
    text = "\n".join(x.split("<")[0] if CLAUDE.fullmatch(x) else x for x in lines)
    out = {f"{k} in the commit message" for k in scan_text(text, entries)}
    if any(TRAILER.match(x) and not CLAUDE.fullmatch(x) for x in lines):
        out.add("a trailer that isn't allowed")
    return out


def check_who(text, want, role):
    """Problems with one 'Name <address> when zone' line."""
    m = re.fullmatch(r"(.*) <(.*)> \d+ ([+-]\d{4})", text)
    if not m or (m.group(1), m.group(2)) != want:
        return {f"{role} that isn't the neutral one"}
    return set() if m.group(3) == "+0000" else {"a time zone that isn't UTC"}


def context(read):
    """The repo's own short lists, as they stand in what's being checked."""
    def reasons(name):
        b = read(name)
        d = json.loads(b) if b is not None else {}
        if not isinstance(d, dict) or not all(isinstance(v, str) and v.strip() for v in d.values()):
            raise Refuse(f"{name} has an entry without a reason")
        return frozenset(d)
    names = read(AUTHORS)
    if names is None:
        raise Refuse("the authors list is missing")
    return {"reviewed": reasons(REVIEWED), "allow": reasons(ALLOW),
            "authors": {n.strip(" .,'") for n in names.decode().splitlines() if n.strip()}}


class Checker:
    def __init__(self, repo):
        self.repo = git(repo, "rev-parse", "--show-toplevel").decode().rstrip("\n")
        self.conf = settings()
        words = self.conf.get("ordinary_words", [])
        if words:
            View.ordinary = re.compile("|".join(re.escape(fold(w)) for w in words))
        self.want = (self.conf["name"], self.conf["email"])
        self.entries = load()
        prove(self.entries, self.conf["gitleaks"])
        self.bad = {}
        self.seen = set()
        self.text = []                        # everything new, for one secret check at the end

    def add(self, where, got):
        if got:
            self.bad.setdefault(where, set()).update(got)

    def files(self, listing, label=""):
        """listing: (mode, sha, path). Whole files, never just the changed lines."""
        index = {p: s for _, s, p in listing}
        ctx = context(lambda n: self.blob(index[n]) if n in index else None)
        for mode, sha, path in listing:
            if (mode, sha, path) in self.seen:
                continue
            self.seen.add((mode, sha, path))
            b = b"" if mode == "160000" else self.blob(sha)
            self.text += [path.encode("utf-8", "replace"), b]
            if b[:2] in (b"\xff\xfe", b"\xfe\xff"):
                self.text.append(as_text(b)[0].encode("utf-8", "replace"))
            got = scan_blob(path, b, mode, self.entries, ctx)
            hide = any("file's name" in g for g in got)
            self.add(label + ("a file whose name can't be shown" if hide else path), got)

    def blob(self, sha):
        return git(self.repo, "cat-file", "blob", sha)

    def done(self):
        if self.text and leaks_in(b"\n" + b"\n".join(self.text), self.conf["gitleaks"]):
            self.add("somewhere in what's being sent", {"a password, key or token"})
        return self.bad


def entries_of(raw, sha_at):
    out = []
    for rec in raw.split(b"\0"):
        if rec:
            meta, path = rec.split(b"\t", 1)
            meta = meta.split()
            out.append((meta[0].decode(), meta[sha_at].decode(), path.decode("utf-8", "surrogateescape")))
    return out


def commit(repo):
    env = {**os.environ, "GIT_NO_REPLACE_OBJECTS": "1"}      # git hands the hook its index and identity
    c = Checker(repo)
    for who in ("AUTHOR", "COMMITTER"):
        line = git(c.repo, "var", f"GIT_{who}_IDENT", env=env).decode().strip()
        c.add("the commit", check_who(line, c.want, f"an {who.lower()}"))
    c.files(entries_of(git(c.repo, "ls-files", "-s", "-z", env=env), 1))
    return c.done()


def message(repo, f):
    c = Checker(repo)
    msg = Path(f).read_text()
    c.add("the commit", scan_message(msg, c.entries))
    c.text.append(msg.encode())
    return c.done()


def check_tags(c, sha):
    """Walks a tag, or a tag of a tag, down to its commit."""
    kind = git(c.repo, "cat-file", "-t", sha).strip()
    while kind == b"tag":
        raw = git(c.repo, "cat-file", "tag", sha).decode("utf-8", "replace")
        head, _, msg = raw.partition("\n\n")
        fields = dict(x.split(" ", 1) for x in head.splitlines() if " " in x)
        got = check_who(fields.pop("tagger", ""), c.want, "a tagger")
        got |= scan_message(msg, c.entries) | scan_text(fields.get("tag", ""), c.entries)
        if set(fields) != {"object", "type", "tag"}:
            got.add("an extra field")
        c.add("the tag", got)
        c.text.append(raw.encode())
        sha = fields.get("object", "")
        kind = git(c.repo, "cat-file", "-t", sha).strip()
    if kind != b"commit":
        raise Refuse("only commits can be published")
    return sha


def check_history(c, ref, name=None):
    if name and (not re.fullmatch(r"refs/(?:heads/main|tags/v\d+(?:\.\d+)*)", name)
                 or scan_text(name, c.entries)):
        c.add("the branch or tag", {"a name that isn't allowed"})
    if git(c.repo, "rev-parse", "--is-shallow-repository").strip() != b"false":
        raise Refuse("this copy of the repo is missing its older history")
    sha = check_tags(c, git(c.repo, "rev-parse", "--verify", "--end-of-options", ref).decode().strip())
    for k in git(c.repo, "rev-list", sha).decode().split():
        raw = git(c.repo, "cat-file", "commit", k).decode("utf-8", "replace")
        head, _, msg = raw.partition("\n\n")
        got = scan_message(msg, c.entries)
        c.text.append(msg.encode())
        roles = []
        for line in head.splitlines():
            m = re.fullmatch(r"(author|committer) (.*)", line)
            if m:
                roles.append(m.group(1))
                got |= check_who(m.group(2), c.want, f"an {m.group(1)}")
            elif not re.fullmatch(r"(?:tree|parent) [0-9a-f]{40,64}", line):
                got.add("an extra field")
        if roles != ["author", "committer"]:
            got.add("an unusual author line")
        c.add(f"commit {k[:7]}", got)
        c.files(entries_of(git(c.repo, "ls-tree", "-r", "-z", "--full-tree", k), 2), f"{k[:7]} ")


def range_(repo, ref, name=None):
    c = Checker(repo)
    check_history(c, ref, name)
    return c.done()


def push(repo):
    """git's pre-push hook: the refs come on standard input."""
    lines = [x.split() for x in sys.stdin.read().splitlines() if x.strip()]
    if not lines:
        raise Refuse("git didn't say what it's pushing")
    c = Checker(repo)
    for _, sha, name, _ in lines:
        if not sha.strip("0"):
            c.add("the branch or tag", {"a deletion; do that by hand"})
        else:
            check_history(c, sha, name)
    return c.done()


def publish(repo, ref, name):
    url = private("publish-url").strip() if (HERE / "publish-url").exists() else ""
    if not url:
        raise Refuse("no address to publish to has been set")
    sha = git(repo, "rev-parse", "--verify", "--end-of-options", ref).decode().strip()
    ours = subprocess.run(["git", "show", f"{sha}:{OWN_SOURCE}"], cwd=repo, capture_output=True, env=ENV)
    if ours.returncode == 0 and ours.stdout != Path(__file__).read_bytes():
        raise Refuse("the gate in the repo isn't the one installed; run install.py first")
    bad = range_(repo, sha, name)
    there = run(["git", "ls-remote", url, name], repo).split()
    if not bad and sha.encode() not in there:     # the hooks run too; nothing is switched off here
        run(["git", "push", "--no-follow-tags", "--recurse-submodules=no", "-q", url, f"{sha}:{name}"], repo)
    return bad


def main(a):
    try:
        if not a or a[0] not in COMMANDS:
            raise Refuse("no such check")
        bad = COMMANDS[a[0]](*a[1:])
    except BaseException as e:                # anything at all: refused
        why = str(e) if isinstance(e, Refuse) else type(e).__name__
        print(f"REFUSED: the check couldn't run ({why}). Nothing went through.", file=sys.stderr)
        return 1
    for where, got in sorted(bad.items()):
        print(f"REFUSED: {where}: {'; '.join(sorted(got))}", file=sys.stderr)
    if bad:
        print(HELP, file=sys.stderr)
    return 1 if bad else 0


COMMANDS = {"commit": commit, "message": message, "push": push, "range": range_, "publish": publish}

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
