#!/bin/bash
# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# Sets the assistant up for you: its name, who it's for, how it talks, its
# notes, your keys and how your Mac is handled. Type it yourself in a
# Terminal window, after ./install.sh. Stopping halfway keeps what's done.
#   ./setup.sh           start, or pick up where it stopped
#   ./setup.sh again     every step again, keeping what's saved unless you change it
#   ./setup.sh show      what's set up and what's left
set -euo pipefail
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  echo "It isn't installed yet. Run ./install.sh first."
  exit 1
fi
exec .venv/bin/python -m assistant.setup "$@"
