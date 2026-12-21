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
# comes inside its own package).
#
# Sets the assistant up on this Mac. Run it once; running it again is safe,
# since each step skips what's already done.
#   ./install.sh               everything
#   ./install.sh --no-models   leaves the speech models to download on first use
set -euo pipefail
cd "$(dirname "$0")"

UV_VERSION="0.12.10"
export PATH="$HOME/.local/bin:$PATH"

if [ "$(uname -s)" != "Darwin" ] || [ "$(uname -m)" != "arm64" ]; then
  echo "This needs a Mac with Apple silicon."
  exit 1
fi

if ! command -v uv >/dev/null 2>&1; then
  echo "-- uv, which sets up Python for the assistant, isn't on this Mac yet."
  read -r -p "   Install uv $UV_VERSION now, from astral.sh? [Y/n] " answer
  case "$answer" in
    n|N|no|No) echo "   Install uv yourself (docs.astral.sh/uv), then run this again."; exit 1 ;;
  esac
  curl -LsSf "https://astral.sh/uv/$UV_VERSION/install.sh" | sh
fi

echo "-- Python and every package (the first time, about 2 GB)"
uv venv --quiet --allow-existing --python 3.12 .venv
uv pip sync --quiet --python .venv/bin/python --require-hashes requirements.txt

if [ "${1:-}" != "--no-models" ]; then
  echo "-- the speech models (the first time, about 1 GB)"
  .venv/bin/python -c 'from assistant import ears, mouth; ears.warm(); mouth.warm()'
fi

echo ""
echo "== Installed =="
echo "To try it in this window:        ./run.sh"
echo "To start it with the Mac:        .venv/bin/python -m assistant.main agents install"
echo "To see that everything's right:  .venv/bin/python -m assistant.system_check"
echo ""
echo "The first time it listens, macOS asks to let it use the microphone. The talk"
echo "key also needs Input Monitoring for the app it runs in (System Settings,"
echo "Privacy & Security, Input Monitoring)."
