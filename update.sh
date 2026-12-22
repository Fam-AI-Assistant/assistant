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
# Changed 2026-12-21: a copy that was downloaded as a release can be updated
# too, the orb is built again when it has changed, and an update that was cut
# off is finished by the next one.
#
# Brings in the latest release, whether this folder came from git or as a
# download. A file changed here is never written over: it stops and says so.
#   ./update.sh            look for a newer one, and bring it in
#   ./update.sh version    which one this is
set -euo pipefail
cd "$(dirname "$0")"
export PATH="$PATH:$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin"      # where GitHub's own tool may be

version() {
  if [ -e release.json ]; then shasum -a 256 release.json | cut -d' ' -f1; else git rev-parse HEAD; fi
}
case "${1:-}" in
  version) version; exit 0 ;;
  "") ;;
  *) echo "usage: ./update.sh [version]"; exit 2 ;;
esac

if [ ! -x .venv/bin/python ] || [ ! -d .tools ] || { [ -e .tools/unfinished ] && [ ! -e .tools/version ]; }; then
  echo "It isn't all installed yet. Run ./start.sh first."
  exit 1
fi
# New files under an install that's still going would end up with the old ones' packages.
pid="$(cat .tools/working 2>/dev/null)" || pid=""
if [ -n "$pid" ] && ps -o command= -p "$pid" 2>/dev/null | grep -q 'install\.sh'; then
  echo "It's still being installed. ./start.sh status says how far it is. Then run ./update.sh again."
  exit 1
fi
# The last one that was brought in all the way, packages, orb, restart and all.
[ -e .tools/version ] || version > .tools/version

if [ ! -e release.json ]; then                # only a release has one, whatever git was used for here since
  if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
    echo "Files here have been changed, so nothing was updated and your changes are as they were."
    if [ -e .tools/unfinished ]; then echo "(An update was cut off, so some of them may be from that.)"; fi
    echo "Ask Claude Code, in this folder, to bring the update in over your changes."
    exit 1
  fi
  git fetch -q origin
  git log --oneline "..@{u}" | sed "s/^/  new: /"
  before="$(cat .tools/unfinished 2>/dev/null)" || before=""
  if [ "$(git rev-parse HEAD)" != "$(git rev-parse "@{u}")" ]; then
    echo "bringing in an update" > .tools/unfinished    # so nothing starts on some of each
  fi
  if ! git merge -q --ff-only --no-overwrite-ignore "@{u}"; then
    if [ -n "$before" ]; then echo "$before" > .tools/unfinished; else rm -f .tools/unfinished; fi
    echo "This copy has commits of its own, or a file of yours is where the update has a new one (git says above),"
    echo "so nothing was updated. Ask Claude Code, in this folder, to bring the update in."
    exit 1
  fi
else
  .venv/bin/python -m assistant.release_update
fi
if [ "$(version)" = "$(cat .tools/version)" ] && [ ! -e .tools/unfinished ]; then
  echo "Nothing to update."
  exit 0
fi

# The new release's own installer, so what it needs comes at the versions it lists.
built="$(.venv/bin/python -c 'from assistant.config import ORB_APP; print(ORB_APP)')"
code=0
if [ -e "$built" ]; then ./install.sh --with-orb || code=$?; else ./install.sh || code=$?; fi
if [ "$code" != 0 ] && [ "$code" != 4 ]; then
  echo "The new files are here, but not everything they need. Run ./update.sh again to finish."
  exit 1
fi

label="$(.venv/bin/python -c 'from assistant import config; print(config.label())')"
if ! launchctl print "gui/$(id -u)/$label" >/dev/null 2>&1; then
  echo "Updated. Start it again to use the update."
elif .venv/bin/python -m assistant.line_quiet >/dev/null; then
  .venv/bin/python -m assistant.main agents install
  echo "Updated, and the assistant was restarted."
else
  echo "Updated. The assistant is busy, so it starts using the update at its next restart."
  echo "To do that yourself once it's quiet: .venv/bin/python -m assistant.main agents install"
fi
version > .tools/version
if [ "$code" = 4 ]; then
  echo "The orb is still the one from before the update (why is above). ./start.sh tries again."
fi
