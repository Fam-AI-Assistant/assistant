# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Puts the release gate to work on this Mac, once it has passed its own test.

  python3 tools/release_gate/install.py CONF      install, or update after an edit
  python3 tools/release_gate/install.py CONF --check     say if what's installed is current

CONF is an owner-only folder outside the repo holding denylist.json (the
private list, written by hand: one list of values per kind in gate.KINDS) and
settings.json ({"name", "email", "gitleaks"}: the neutral commit identity and
where the gitleaks program is). It may also hold publish-url, the one real
address; the repo's own remote is a dummy on purpose, so only
`gate.py publish` can send anything.

The canary runs against this repo's gate first. Anything it plants that gets
through, and the gate already installed stays where it is.
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
PY = "/usr/bin/python3"
HOOKS = {"pre-commit": "commit .", "pre-merge-commit": "commit .", "commit-msg": 'message . "$1"',
         "pre-push": "push ."}


def hook(conf, args):
    return f'#!/bin/sh\n# Written by tools/release_gate/install.py. Refuses if the gate is missing.\n' \
           f'{PY} -I "{conf}/gate.py" {args} || exit 1\n'


def wire(repo, conf, name, email):
    """The hooks, the identity and the dummy remote, in this repo's own settings."""
    def g(*a, check=True):
        return subprocess.run(["git", *a], cwd=repo, check=check, capture_output=True, text=True)
    folder = Path(repo) / ".git" / "hooks"
    folder.mkdir(exist_ok=True)
    for h, args in HOOKS.items():
        (folder / h).write_text(hook(conf, args))
        (folder / h).chmod(0o755)
    for k, v in (("user.name", name), ("user.email", email), ("commit.gpgsign", "false"),
                 ("tag.gpgsign", "false")):
        g("config", k, v)
    g("remote", "remove", "origin", check=False)
    g("remote", "add", "origin", "refused://use-the-publish-command")


def answers(conf, name, email):
    """A throwaway repo under this Mac's real git settings (a global hooks
    folder can replace a repo's own): a bad commit and a bad push both have to
    be refused by the installed gate itself."""
    with tempfile.TemporaryDirectory(prefix="gate-hooks-") as d:
        repo, env = Path(d) / "repo", {**os.environ, "TZ": "UTC"}

        def g(*a):
            return subprocess.run(["git", *a], cwd=repo, capture_output=True, text=True, env=env)
        repo.mkdir()
        g("init", "-q", "-b", "main")
        g("init", "-q", "--bare", str(Path(d) / "remote.git"))
        wire(repo, conf, name, email)
        (repo / "AUTHORS").write_text(name + "\n")
        (repo / "x.py").write_text("HOST = '" + ".".join(("10", "0", "4", "17")) + "'\n")
        g("add", "-A")
        commit = g("commit", "-q", "-m", "One")
        skipped = g("commit", "-q", "--no-verify", "-m", "One")
        push = g("push", str(Path(d) / "remote.git"), "HEAD:refs/heads/main")
        return (skipped.returncode == 0 and all(
            x.returncode and "REFUSED" in x.stderr and "private network address" in x.stderr
            for x in (commit, push)))


def current(conf):
    folder = REPO / ".git" / "hooks"
    return ((conf / "gate.py").exists()
            and (conf / "gate.py").read_bytes() == (HERE / "gate.py").read_bytes()
            and all((folder / h).exists() and os.access(folder / h, os.X_OK)
                    and (folder / h).read_text() == hook(conf, a) for h, a in HOOKS.items()))


def main(a):
    conf = Path(a[0]).expanduser().resolve()
    if conf == REPO or REPO in conf.parents:
        sys.exit("The private folder has to be outside the repo.")
    if "--check" in a:
        ok = current(conf)
        print("installed and current" if ok else "NOT current: run install.py again")
        return 0 if ok else 1
    s = json.loads((conf / "settings.json").read_text())
    tested = (HERE / "gate.py").read_bytes()
    if subprocess.run([PY, "-I", str(HERE / "canary.py"), str(HERE / "gate.py"), s["gitleaks"]]).returncode:
        sys.exit("The canary got something through. Nothing was installed.")
    if (HERE / "gate.py").read_bytes() != tested:
        sys.exit("gate.py changed while it was being tested. Nothing was installed.")
    new = conf / "gate.py.new"
    new.write_bytes(tested)
    new.chmod(0o600)
    new.replace(conf / "gate.py")
    wire(REPO, conf, s["name"], s["email"])
    if not answers(conf, s["name"], s["email"]):
        sys.exit("Installed, but this Mac's own git settings keep the hooks from running. Don't commit yet.")
    print("installed")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
