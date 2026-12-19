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
# The original author's notice is above (his-notice-kept: moved from backtalk/vlog.py).
# Changed 2026-12-19: Mac only, kept in the assistant's own owner-only folder,
# secrets blanked, and an old log set aside once it's big.
"""Session log: every line that matters is printed, and added with its time to
logs/assistant.log.

The hardest faults to find are the ones that only ever printed to a window
nobody saved. So the window and the file get the same line, and a log that
can't be written never takes the voice down.
"""
import datetime
import sys
import threading

from assistant import private_logs, secret_shapes

BIG = 5_000_000
OLD_KEPT = 3
LONG = 20_000
_lock = threading.Lock()


def _add(line: str):
    path = private_logs.HOME / "logs" / "assistant.log"
    now = datetime.datetime.now()
    with _lock:
        if path.exists() and path.stat().st_size > BIG:
            path.replace(path.with_name(f"assistant-{now:%Y%m%d-%H%M%S-%f}.log"))
            for old in sorted(path.parent.glob("assistant-*.log"))[:-OLD_KEPT]:
                old.unlink(missing_ok=True)
        private_logs.append(path, f"{now:%Y-%m-%d %H:%M:%S} {line}")


def log(line: str):
    line = str(line)
    line = secret_shapes.redact(line if len(line) <= LONG else line[:LONG] + " (cut short)")
    try:
        print(line, flush=True)
    except UnicodeEncodeError:                # a terminal that can't draw a letter
        print(line.encode("ascii", "replace").decode("ascii"), flush=True)
    except (OSError, ValueError):
        pass                                  # the window is gone; the file isn't
    try:
        _add(line)
    except Exception as e:
        try:
            print(f"[log] couldn't write the log ({type(e).__name__})", file=sys.stderr)
        except (OSError, ValueError):
            pass
