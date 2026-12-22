# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Makes the file people download: assistant-app.tar.gz, and its checksum.

  .venv/bin/python tools/make_release.py CONF OWNER/NAME FOLDER

CONF is the release gate's private folder (tools/release_gate/install.py). The
gate looks at every commit up to HEAD first, and refuses what it refuses. What
goes in is HEAD itself, never what's lying in this folder, with release.json
added: the version (pyproject.toml's), the address on GitHub it's put up at
(OWNER/NAME, where a copy looks for its updates) and each file's checksum.

It only makes the two files, in FOLDER. Putting them up is somebody's own
step: on GitHub, a release named v and the version, with both files on it.
assistant/release_update.py is what reads them.
"""
import gzip
import hashlib
import io
import json
import subprocess
import sys
import tarfile
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from assistant import release_update as ru  # noqa: E402


def pack(files: dict[str, tuple[bytes, bool]], version: str, address: str) -> bytes:
    """The archive: {name: (what's in it, whether it's run)}. The same files
    always make the same archive."""
    about = {"format": 1, "version": version, "from": address, "files": {
        name: {"sha256": hashlib.sha256(data).hexdigest(), "run": run} for name, (data, run) in sorted(files.items())}}
    raw = (json.dumps(about, indent=1) + "\n").encode()
    ru.listed(raw)                            # what a copy would refuse is refused here
    out = io.BytesIO()
    with gzip.GzipFile(fileobj=out, mode="wb", mtime=0) as z, tarfile.open(fileobj=z, mode="w") as tar:
        for name, (data, run) in [*sorted(files.items()), (ru.LIST, (raw, False))]:
            m = tarfile.TarInfo(f"{ru.FOLDER}/{name}")
            m.size, m.mode = len(data), 0o755 if run else 0o644
            tar.addfile(m, io.BytesIO(data))
    ru.unpacked(out.getvalue())
    return out.getvalue()


def _git(*args) -> bytes:
    return subprocess.run(["git", *args], cwd=REPO, check=True, capture_output=True).stdout


def committed() -> dict[str, tuple[bytes, bool]]:
    files = {}
    for row in _git("ls-tree", "-r", "-z", "HEAD").split(b"\0")[:-1]:
        about, name = row.split(b"\t", 1)
        mode, kind, sha = about.split()
        if kind != b"blob" or mode not in (b"100644", b"100755"):
            sys.exit(f"{name.decode()} is neither a plain file nor a script, so it can't go in a release.")
        files[name.decode()] = _git("cat-file", "blob", sha.decode()), mode == b"100755"
    return files


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__)
        return 2
    conf, address, folder = Path(argv[0]).expanduser().resolve(), argv[1], Path(argv[2]).expanduser().resolve()
    if folder == REPO or REPO in folder.parents:
        sys.exit("Put it in a folder outside the repo.")
    if subprocess.run(["/usr/bin/python3", "-I", str(conf / "gate.py"), "range", str(REPO), "HEAD"]).returncode:
        sys.exit("The release gate refused, so nothing was made.")
    files = committed()
    version = tomllib.loads(files["pyproject.toml"][0].decode())["project"]["version"]
    archive = pack(files, version, address)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / ru.ARCHIVE).write_bytes(archive)
    (folder / f"{ru.ARCHIVE}.sha256").write_text(f"{hashlib.sha256(archive).hexdigest()}  {ru.ARCHIVE}\n")
    print(f"Made release {version} in {folder}: {len(files)} files, {len(archive) // 1000} KB.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
