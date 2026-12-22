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
# The original author's notice is above (his-notice-kept: moved from run.sh).
# Changed 2026-12-20: it runs the copy's own program from its own folder, and
# never stops another copy by looking for it by name: the program itself
# refuses to start twice for one assistant folder.
# Changed 2026-12-21: it waits for an install that isn't finished.
#
# Starts the assistant in this Terminal window. Ctrl-C stops it.
#   ./run.sh               with the voice
#   ./run.sh --no-voice    the typing page only
set -euo pipefail
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ] || [ -e .tools/unfinished ]; then
  echo "It isn't all installed yet. ./start.sh status says how far it is, and ./start.sh goes on with it."
  exit 1
fi
exec .venv/bin/python -m assistant.main "$@"
