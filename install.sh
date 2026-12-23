#!/bin/bash
# backtalk: talk to your Claude Code agent out loud.
# Copyright (C) 2026 Jared Rhodenizer
# Changes: Copyright (C) 2026 Project Maintainers
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published
# by the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program. If not, see <https://www.gnu.org/licenses/>.
#
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# The original author's notice is above (his-notice-kept: moved from install.sh).
# Changed 2026-12-20: for a Mac with Apple silicon only; it brings a pinned
# uv, installs every package at the exact version and checksum in
# requirements.txt, and needs no Homebrew (the voice's pronouncing library
# comes inside its own package), and ends by pointing to ./setup.sh.
# Changed 2026-12-21: it asks nothing. uv comes at one version and checksum and
# is kept in this folder with the Python it brings, every download is checked,
# it can build the orb, and it can be run again wherever it stopped.
# Changed 2026-12-22: it says when it got to its end, for the orb's card.
# Changed 2026-12-23: a Mac without Apple's developer tools isn't asked for them,
# and a package with files missing or cut short is put in again.
#
# Brings everything the assistant needs to this Mac. ./start.sh is the usual way
# in: it looks the Mac over first, then runs this in the background. Running it
# again is safe, since each step skips what's already done.
#   ./install.sh               Python, every package and the speech models
#   ./install.sh --with-orb    the orb as well
#   ./install.sh --tools       only uv and Python, which the rest needs
#   ./install.sh --no-models   leaves the speech models to download on first use
# It ends with 0 when it's all here, or 4 when only the orb isn't.
set -euo pipefail
cd "$(dirname "$0")"
for name in $(compgen -e UV_ || true); do unset "$name"; done      # the owner's own uv may be set to work otherwise
export PYTHONUNBUFFERED=1                     # so the log says what's happening while it happens

UV_VERSION="0.12.10"
# From uv's own release page. The two move together, and so does the Python it brings.
UV_SHA256="51c6170e8e3a01cef9f33b94f582b7b81ac65046f55d40afb35f9cff5a68c179"
UV_URL="https://github.com/astral-sh/uv/releases/download/$UV_VERSION/uv-aarch64-apple-darwin.tar.gz"
PYTHON_VERSION="3.12"

tools_only="" orb="" models=1
for word in "$@"; do
  case "$word" in
    --tools) tools_only=1 ;;
    --with-orb) orb=1 ;;
    --no-models) models="" ;;
    *) echo "usage: ./install.sh [--with-orb] [--tools] [--no-models]"; exit 2 ;;
  esac
done

if [ "$(uname -s)" != "Darwin" ] || [ "$(uname -m)" != "arm64" ]; then
  echo "This needs a Mac with Apple silicon."
  exit 1
fi

# One at a time. The file says which, and one left by an install that was cut
# off doesn't count: nothing with that number is an install any more.
mkdir -p .tools
working() {
  local pid
  pid="$(cat .tools/working 2>/dev/null)" && [ -n "$pid" ] \
    && ps -o command= -p "$pid" 2>/dev/null | grep -q 'install\.sh'
}
if working; then
  echo "It's already being installed. ./start.sh status says how far it is."
  exit 1
fi
rm -f .tools/working
if ! (set -o noclobber; echo $$ > .tools/working) 2>/dev/null; then
  echo "It's already being installed. ./start.sh status says how far it is."
  exit 1
fi
trap 'rm -f .tools/working' EXIT
trap 'exit 130' INT TERM HUP

# .tools/unfinished is there from the first step to the last, and says which one.
step() {
  echo "-- $1"
  echo "$1" > .tools/unfinished
}

uv=".tools/uv-$UV_VERSION/uv"
rm -rf .tools/new.*
if [ ! -x "$uv" ]; then
  step "uv, which sets up Python (about 17 MB)"
  new="$(mktemp -d .tools/new.XXXXXX)"
  if ! curl -fsSL --proto '=https' --retry 3 --connect-timeout 20 --speed-limit 1000 --speed-time 60 \
    -o "$new/uv.tar.gz" "$UV_URL"; then
    echo "uv couldn't be downloaded. Check the internet, then run this again."
    exit 1
  fi
  if ! echo "$UV_SHA256  $new/uv.tar.gz" | shasum -a 256 -c - >/dev/null 2>&1; then
    echo "uv didn't come down as the file it should be, so it wasn't used. Try again later."
    exit 1
  fi
  tar -xzf "$new/uv.tar.gz" -C "$new" --strip-components 1
  rm -rf .tools/uv-* "$new/uv.tar.gz"
  mv "$new" ".tools/uv-$UV_VERSION"
fi

# All of it stays in this folder, whatever uv the owner has and however it's set.
export UV_CACHE_DIR="$PWD/.tools/cache" UV_PYTHON_INSTALL_DIR="$PWD/.tools/python"
export UV_PYTHON_PREFERENCE="only-managed" UV_NO_CONFIG=1
step "Python (about 25 MB)"
# uv ends by running install_name_tool, one of Apple's developer tools, on the
# Python it brought. A Mac without those puts up a window that offers them. It's
# only for building programs against this Python, which nothing here does, so
# there uv gets one that does nothing.
without=""
if ! xcode-select -p >/dev/null 2>&1; then
  without="$PWD/.tools/without:"
  mkdir -p .tools/without
  printf '#!/bin/sh\nexit 0\n' > .tools/without/install_name_tool
  chmod 755 .tools/without/install_name_tool
fi
PATH="$without$PATH" "$uv" venv --quiet --allow-existing --python "$PYTHON_VERSION" .venv      # uv checks what it brings
PATH="$PATH:$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin" .venv/bin/python -m assistant.setup_record installed
if [ -n "$tools_only" ]; then
  exit 0
fi

# Before the long part, while the person who has to type a password is still there.
if [ -n "$orb" ]; then
  step "the orb (about 120 MB). macOS asks for the Mac's login password twice"
  if .venv/bin/python -m assistant.orb_build | tee .tools/orb-said; then
    orb=""
    rm -f .tools/orb-said
  fi
fi

# Ready-made packages only, each at its checksum. docopt has none, so it's put
# together here, by the setuptools requirements.txt lists, checked the same way.
step "every Python package (about 2 GB)"
packages() {
  "$uv" pip sync --quiet --python .venv/bin/python --require-hashes --only-binary :all: --no-binary docopt \
    --build-constraints requirements.txt "$@" requirements.txt
}
packages
# uv takes a package for whole if its own list is there, whatever became of its files since.
damaged="$(.venv/bin/python -m assistant.install_steps damaged)"
again=()
for name in $damaged; do again+=(--reinstall-package "$name"); done
if [ "${#again[@]}" -gt 0 ]; then packages "${again[@]}"; fi

if [ -n "$models" ]; then
  step "the speech models (about 800 MB)"
  .venv/bin/python -m assistant.models
  .venv/bin/python -W ignore -c 'from assistant import ears, mouth; ears.warm(); mouth.warm()'      # its libraries warn their own makers
fi

rm -f .tools/unfinished
if [ -z "$orb" ]; then .venv/bin/python -m assistant.install_steps finished; fi
[ -e .tools/version ] || ./update.sh version > .tools/version
echo ""
if [ -n "$orb" ]; then
  echo "== Installed, all but the orb (why is above) =="
  echo "./start.sh tries the orb again."
  exit 4
fi
echo "== Installed =="
if .venv/bin/python -m assistant.install_steps set-up; then exit 0; fi
echo "Next, set it up: press Set it up on the card beside the orb, or type ./setup.sh in a Terminal window in this folder."
