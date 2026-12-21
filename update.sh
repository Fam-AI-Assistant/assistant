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
# The original author's notice is above (his-notice-kept: moved from update.sh).
# Changed 2026-12-20: it never overwrites a change made here (it stops and
# says so instead), installs the packages at the versions the update lists,
# and restarts the assistant only when that cuts nothing off.
#
# Brings in the latest release from the folder's own repository.
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -d .git ]; then
  echo "This folder wasn't downloaded with git, so it can't update itself."
  exit 1
fi
if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
  echo "Files here have been changed, so nothing was updated and your changes are as they were."
  echo "Ask Claude Code, in this folder, to bring the update in over your changes."
  exit 1
fi

git fetch -q origin
git log --oneline "..@{u}" | sed "s/^/  new: /"
if ! git merge -q --ff-only "@{u}"; then
  echo "This copy has commits of its own, so nothing was updated."
  echo "Ask Claude Code, in this folder, to bring the update in over them."
  exit 1
fi
export PATH="$HOME/.local/bin:$PATH"
uv pip sync --quiet --python .venv/bin/python --require-hashes requirements.txt

label="$(.venv/bin/python -c 'from assistant import line_watchdog; print(line_watchdog.label())')"
if ! launchctl print "gui/$(id -u)/$label" >/dev/null 2>&1; then
  echo "Updated. Start it again to use the update."
elif .venv/bin/python -m assistant.line_quiet >/dev/null; then
  launchctl kickstart -k "gui/$(id -u)/$label"
  echo "Updated, and the assistant was restarted."
else
  echo "Updated. The assistant is busy, so it starts using the update at its next restart."
fi
