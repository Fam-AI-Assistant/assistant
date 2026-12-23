#!/bin/bash
# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# Puts the assistant on this Mac. It asks nothing, so your own Claude Code can
# run it as well as you can: it looks the Mac over, brings Python, then leaves
# the long part going in the background and comes back in a minute or two.
# Nothing here signs in to anything, turns anything on or changes a setting:
# that's setup, which is the owner's own to answer.
#   ./start.sh          begin, or go on from wherever it stopped
#   ./start.sh status   how far it is: ends with 0 for all here, 3 for still going, 1 for stopped
set -euo pipefail
cd "$(dirname "$0")"
export PATH="$PATH:$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin"
LOG=".tools/install.log"
# Where Claude Code was the last time, for when the orb's button runs this: it doesn't know your Terminal's own folders.
if [ -s .tools/claude ]; then PATH="$PATH:$(cat .tools/claude)"; fi

working() {
  local pid
  pid="$(cat .tools/working 2>/dev/null)" && [ -n "$pid" ] \
    && ps -o command= -p "$pid" 2>/dev/null | grep -q 'install\.sh'
}

status() {
  local at=""
  at="$(cat .tools/unfinished 2>/dev/null)" || at=""
  if working; then
    echo "Still going. It's on: ${at:-getting started}."
    return 3
  fi
  if [ -e .tools/updating.json ]; then
    echo "An update was cut off partway. ./update.sh finishes it."
    return 1
  fi
  if [ ! -x .venv/bin/python ] || [ -n "$at" ]; then
    echo "It isn't all here. ${at:+It stopped at: $at. }./start.sh goes on from there."
    if [ -s "$LOG" ]; then
      echo "The end of what it said ($LOG):"
      tail -n 8 "$LOG" | sed 's/^/  /'
    fi
    return 1
  fi
  if [ -e release.json ] && ! odd="$(.venv/bin/python -m assistant.release_update check 2>&1)"; then
    # First, since what's missing can be what the rest of this needs. Only the last line: this may need it too.
    printf '%s\n' "$odd" | tail -n 1
    echo "If that's your own doing, it's fine. If not, TROUBLESHOOTING.md says how to put them back."
  fi
  if ! .venv/bin/python -m assistant.orb_build check; then
    if [ -s .tools/orb-said ]; then
      echo "The last time it was tried: $(tail -n 1 .tools/orb-said)"
    fi
    echo "Everything else is here. ./start.sh builds the orb; somebody has to be at the Mac to type its login password."
    return 1
  fi
  if .venv/bin/python -m assistant.install_steps set-up; then
    echo "It's all here, and it's been set up."
    return
  fi
  echo "It's all here. Next, the owner sets it up: they press Set it up on the card beside the orb, or type"
  echo "./setup.sh in a Terminal window in this folder. (Not from Claude Code: the answers are theirs to give.)"
}

case "${1:-}" in
  status) code=0; status || code=$?; exit "$code" ;;
  "") ;;
  *) echo "usage: ./start.sh [status]"; exit 2 ;;
esac

if working; then
  status || true
  exit 0
fi
if [ -e .tools/updating.json ]; then
  status || exit 1
fi

# ---- is this a Mac it can live on? All that's wrong at once, before anything is changed.
wrong=()
if [ "$(uname -s)" != "Darwin" ] || [ "$(uname -m)" != "arm64" ]; then
  wrong+=("It needs a Mac with Apple silicon (an M1 or newer).")
else
  macos="$(sw_vers -productVersion)"
  if [ "${macos%%.*}" -lt 15 ]; then
    wrong+=("It needs macOS 15 or later, and this is $macos. Update in System Settings, General, Software Update.")
  fi
fi
if [ "$(id -u)" = 0 ]; then
  wrong+=("Run it as yourself, without sudo.")
fi
folder="$(pwd -P | tr '[:upper:]' '[:lower:]')"
home="$(cd "$HOME" && pwd -P | tr '[:upper:]' '[:lower:]')"
case "$folder/" in
  "$home/desktop/"*|"$home/documents/"*|"$home/downloads/"*|"$home/library/mobile documents/"*|"$home/library/cloudstorage/"*)
    wrong+=("macOS keeps programs out of the folder this is in. Move this whole folder into your home folder first.") ;;
  "$home/assistant/"*)
    wrong+=("Its notes go in a folder called Assistant in your home folder, so this one needs another name, like assistant-app.") ;;
  /volumes/*)
    wrong+=("It has to be on the Mac's own disk. Move this whole folder into your home folder first.") ;;
esac
if [ ! -e release.json ] && [ ! -e .git ]; then
  wrong+=("This is GitHub's \"Source code\" download, which can't be updated later. Get it the way README.md says, under Install.")
fi
need=10
if [ -d .tools/cache ]; then need=3; fi
free="$(df -g . | awk 'NR==2 {print $4}')"
if [ "${free:-0}" -lt "$need" ]; then
  wrong+=("It needs about $need GB free, and this Mac has ${free:-0}.")
fi
# Asked the way the assistant asks, so it's about the owner's plan and never a key.
claude="$(command -v claude || true)"
if [ -z "$claude" ]; then
  wrong+=("Claude Code isn't on this Mac. Install it from code.claude.com and sign in with your own Claude plan.")
else
  signed="$(env -u ANTHROPIC_API_KEY -u ANTHROPIC_AUTH_TOKEN -u ANTHROPIC_BASE_URL -u CLAUDE_CODE_USE_BEDROCK \
    -u CLAUDE_CODE_USE_VERTEX -u CLAUDE_CODE_USE_FOUNDRY "$claude" auth status --json 2>/dev/null </dev/null \
    | plutil -extract loggedIn raw -o - - 2>/dev/null || true)"
  if [ "$signed" = "false" ]; then
    wrong+=("Claude Code isn't signed in to a Claude plan. In Terminal type claude, then /login.")
  elif [ "$signed" != "true" ]; then
    echo "(Claude Code didn't say whether it's signed in. Setup looks again.)"
  fi
fi
if [ "${#wrong[@]}" -gt 0 ]; then
  echo "It can't go on yet, and nothing was changed:"
  printf -- '- %s\n' "${wrong[@]}"
  exit 1
fi
if [ -n "${ANTHROPIC_API_KEY:-}${ANTHROPIC_AUTH_TOKEN:-}" ]; then
  echo "(There's an Anthropic API key set here. The assistant never uses one: it only uses your Claude plan.)"
fi

# ---- the short part here, the long part on its own
./install.sh --tools
dirname "$claude" > .tools/claude
built=1
.venv/bin/python -m assistant.orb_build check >/dev/null || built=""

# In a session of its own, so it outlives this window or whoever ran this, and
# the Mac doesn't doze off in the middle. install_steps.py runs install.sh, and
# shows how far it is at the orb.
(umask 077; : > "$LOG")
.venv/bin/python - "$LOG" <<'PY'
import subprocess
import sys

with open(sys.argv[1], "ab") as log:
    subprocess.Popen(["caffeinate", "-i", ".venv/bin/python", "-m", "assistant.install_steps", "run"],
                     stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
PY
for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do
  if working || [ ! -e .tools/unfinished ]; then break; fi
  sleep 0.5
done

echo ""
echo "The rest is coming down in the background: about 3 GB the first time, so ten minutes to an hour."
if [ -z "$built" ]; then
  echo ""
  echo "FOR WHOEVER IS AT THE MAC, in the next few minutes:"
  .venv/bin/python -c 'from assistant.orb_build import ASKS_TWICE; print(ASKS_TWICE)'
  echo ""
fi
echo "The orb opens as soon as it's built, and shows how far the rest is. So does ./start.sh status,"
echo "which also says what to do next."
