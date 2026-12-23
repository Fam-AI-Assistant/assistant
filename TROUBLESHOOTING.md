<!--
Copyright (C) 2026 Project Maintainers
SPDX-License-Identifier: AGPL-3.0-or-later
-->
# When something isn't working

For you, and for your own Claude Code. Find what you see and try what's beside it.
Every command is typed in Terminal, in the assistant's folder (`cd ~/assistant-app`,
if you kept that name).

## Start here

The self-check says what needs doing, then what's fine. It only looks:

    .venv/bin/python -m assistant.system_check

It lists keys you skipped as "needs doing". That's expected if you left them out on
purpose.

If that doesn't help, or doesn't run, open Claude Code in this folder and say what
happened. `CLAUDE.md` here tells it how to go about it.

## Installing and updating

| What you see | What to try |
|---|---|
| The install stopped, or seems stuck | The card beside the orb says why; press Go on. With no orb, `./start.sh status` says where, and `./start.sh` goes on from there |
| You closed the install's card | Right-click the orb; it's in the menu |
| You clicked Always Allow when macOS asked for the password | In Keychain Access, delete the certificate "Assistant, made on this Mac" with its key. Then `./start.sh` |
| It says a package is missing or damaged | `./start.sh` puts back only what's wrong |
| A file of the program is gone or was changed by mistake, or it stops right away with "cannot import name" or "No module named 'assistant.…'" | `./start.sh status` names the files that aren't as your release had them. Open Claude Code in this folder and say, "Put those files back from the release `release.json` says this is". `./start.sh` doesn't: it only mends what it downloaded |
| An update or setup says the orb wasn't signed | The one from before stays. Sit at the Mac, type `./start.sh` in Terminal, and answer both password boxes with Allow |
| Setup's window doesn't open, or says it stopped | Press Try again, or type `./setup.sh`: it's the same questions |
| Setup says it only runs in a Terminal window | It was started from Claude Code. Open Terminal yourself and type it there |
| `./update.sh` says files here have been changed | You or your Claude Code changed the program, and it won't write over that. Open Claude Code in this folder and say, "Bring in the new release and keep my changes" |
| An update was cut off | Run `./update.sh` again. It finishes the first one |
| "This is GitHub's Source code download" | That one can't be updated. Download it the way `README.md` says, under "Install" |

## Talking and listening

| What you see | What to try |
|---|---|
| Nothing happens when you hold the talk key | System Settings, Privacy & Security, Input Monitoring: turn it on for the assistant, then `./setup.sh open talk key`. The typing page works meanwhile |
| It hears the key but not you | System Settings, Privacy & Security, Microphone |
| It doesn't talk | It may be muted: press Unmute on the orb, or `.venv/bin/python -m assistant.orb_controls unmute` |
| It's back to its first voice | ElevenLabs couldn't be reached, or this month's allowance there is used up. It tries again by itself |
| It says it can't reach Claude | Claude's sign-in runs out about once a month. In Terminal type `claude`, then `/login` |
| It says the Claude plan is used up for now | It goes on by itself when the plan starts over. `/usage` in Claude Code says when |
| It's signed in, there's plan left, and it still can't answer | Anthropic may be having trouble: `.venv/bin/python -m assistant.system_check services` |
| It lost the thread, or answers oddly | Say "clear the session". Its notes and reminders stay |

## It says no, or finds nothing

| What you see | What to try |
|---|---|
| It says something isn't available here | It's closed at the Mac: `.venv/bin/python -m assistant.mac_use show` |
| It says it has read something, and wants you to ask again | That's a rule of its own: after a web page or an email, acting needs your own fresh words. Say what you want, in full. `RECOMMENDATIONS.md` says why |
| Web search finds nothing | Both keys have to be saved: `./setup.sh open keys` |
| It finds no pictures | They need all three keys: `./setup.sh open keys`. And they show only beside the orb, so it has to be open and the screen unlocked |
| It can't say how long a drive takes | `.venv/bin/python -m assistant.system_check` says whether it's your TomTom key or home's address, then `./setup.sh open traffic` |
| No reminder to leave came for an appointment | `docs/traffic.md`, "From your calendar", says which ones it leaves alone. The calendar has to be connected, and the appointment needs one full address |
| The globe doesn't open, or the page is black | `.venv/bin/python -m assistant.system_check` says whether it can start. Then `docs/globe.md`, "When something's wrong" |
| It can't find your mail or calendar | `.venv/bin/python -m assistant.connections`. If one isn't connected: claude.ai, Settings, Connectors |
| A background job doesn't start | It may be waiting for quiet hours to end, or for your plan to fill up again. Ask, "What's happening with my jobs?" |

## The orb and the screen

| What you see | What to try |
|---|---|
| The orb is gone | Just after a restart, give it a minute. Otherwise it was quit: open it from the Applications folder in your home folder |
| The orb says the assistant isn't running | If it should start with the Mac: `.venv/bin/python -m assistant.main agents install`. If you start it yourself: `./run.sh` |
| "It's already running" | It started when you logged in, so there's no need for `./run.sh` |
| Something didn't come back after a restart | `./setup.sh open last check` says what isn't running |
| It has the wrong name | `.venv/bin/python -m assistant.install_steps rename`, with somebody there to type the Mac's password |

## Reminders, alerts and email

| What you see | What to try |
|---|---|
| A reminder didn't come up | Was the Mac asleep or off? `./setup.sh open this mac` says how to keep it awake |
| You're not sure an alert would reach you | `.venv/bin/python -m assistant.system_check test-alert` sends one every way there is, and says how each went |
| The test email doesn't arrive | Look in Junk. Then `./setup.sh open alert email`, which can send another or change the address |
| It says the check on who can reach what found a problem | Part of it is shut until that's mended. `.venv/bin/python -m assistant.line_walls_check` says what was found. If the program was changed lately, start there |
| A security alert you don't recognize | Don't clear it. See what's open now (`.venv/bin/python -m assistant.mac_use show`), and close it all if you're unsure (the same, with `close`). Then ask who was at the Mac |

## Backups

| What you see | What to try |
|---|---|
| A backup isn't working | `.venv/bin/python -m assistant.backups` says why. Is the drive plugged in? If macOS keeps it out: System Settings, Privacy & Security, Files & Folders, Removable Volumes |
| You got it back from a backup, and the drive's backup isn't working | A backup never has its own password in it. `./setup.sh open backups`, and type it again |
| GitHub's says it isn't signed in | In Terminal, `gh auth login`, as yourself |
| Something wasn't sent to GitHub | It looked like it had a password in it. `.venv/bin/python -m assistant.backups` says which. If there really is one, move it to your password manager |
| You need to get something back | `docs/guide.md`, "Backups, and getting it back" |

## Your phone, your house, hands-free

Each has its own list: `docs/phone.md`, "When it can't get in"; `docs/iphone-app.md`,
"When it doesn't work"; `docs/home-assistant.md`, "If something isn't right"; and
`docs/hands-free.md`, "When it doesn't work".

## Starting it again

First see whether it's in the middle of something. This says "quiet" or what it's
busy with, and a restart cuts that off:

    .venv/bin/python -m assistant.line_quiet

Then start it again. If it starts with the Mac:

    .venv/bin/python -m assistant.main agents install

If you start it yourself, press Ctrl-C in its window, and type `./run.sh` again.

**It won't stay up?** `.venv/bin/python -m assistant.main agents` says what macOS has
running, and `.venv/bin/python -m assistant.line_watchdog status` what the watch over
it last saw. What it said while it was starting is in `~/.assistant/logs/main.out`. To
see it start with your own eyes: `.venv/bin/python -m assistant.main agents remove`,
then `./run.sh`. Afterwards Ctrl-C, and `install` in place of `remove`.

**To stop it for good:** `.venv/bin/python -m assistant.main agents remove`, or Ctrl-C if
you started it with `./run.sh`. To take it off the Mac: `docs/guide.md`, "Taking it off the Mac".

## It got worse after a change

Stop there: another change on top makes it harder to find.

- **An answer in setup:** `./setup.sh open` lists each one with how it's set now.
- **The program, changed by you or your Claude Code:** go back to the last point that
  worked. `CLAUDE.md`, "Before you change anything", is how those are made. In a
  downloaded release, `.venv/bin/python -m assistant.release_update check` lists every
  file that isn't as it came.
- **An update:** the self-check first. If the release itself is at fault, there may be
  a newer one.
- **A note that was changed or lost:** the newest backup has it. Copy that one note
  back, not all of them.

## Where things are

| What | Where |
|---|---|
| What happened, line by line | `~/.assistant/logs/assistant.log`, and three older ones beside it |
| What the assistant, the orb and the watch said as they started | `main.out`, `orb.out` and `watchdog.out`, in the same folder |
| What the install said | `.tools/install.log`, in this folder |
| What Xcode said about the phone app | `~/.assistant/app/xcode.log` |
| Settings, choices, and who's in the household | `settings.json`, `choices.json` and `household.json`, in `~/.assistant` |
| Its notes | The folder you picked in setup; `Assistant`, in your home folder, unless you chose another |
| What each part of the program does | The top of each file in `assistant/` |

The log can have words people said in it. Read it through before you send any of it
to somebody.
