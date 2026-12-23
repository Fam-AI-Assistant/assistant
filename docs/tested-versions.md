<!--
Copyright (C) 2026 Project Maintainers
SPDX-License-Identifier: AGPL-3.0-or-later
-->
# What it's been tried on

What each part was tested with, and what hasn't been tried at all. Newer versions of
things may work. If something stops after one of them changed, this is what to
compare with. Last brought up to date 2026-12-23, for version 0.1.0.

## The Mac

| What | Tried | Not tried |
|---|---|---|
| macOS 27.0, on a Mac with Apple's developer tools | Every automatic test | Installing it from the start |
| macOS 26.6.2, a brand new virtual Mac with nothing on it | See "The full drill", below | A microphone and a voice out loud: that Mac had no microphone, and its sound was off |
| macOS 15 | Nothing. It's the oldest one that every package has a build for | All of it |
| Less than 16 GB of memory | Nothing | All of it |

## The full drill

On 2026-12-23 the Claude Code that helped make this went through all of it on that
virtual Mac, from a release, by `README.md` and the guide. Claude's sign-in and answers
came from a stand-in, since nobody's account was put on it. So did GitHub. What was seen
to work there, after what it found was mended:

- **Installing,** from the download to the orb, twice. It stopped where it should with
  no Claude sign-in, and with too little room on the disk.
- **Every step of setup,** in its window and again in Terminal, with a household of an
  adult, a child and a guest. A power cut in the middle lost nothing. The phone step
  went only as far as asking for Tailscale. The steps for keys, email, a premium voice
  and Home Assistant were left for later or answered no.
- **Changing answers after,** a person changed, and a person taken off.
- **Using it by typing:** chat, the weather, a reminder on time, a new list, the
  briefing on screen, a background job, and picking up after it was stopped mid-answer.
- **A restart,** and everything coming back by itself.
- **Repair:** a deleted package and a deleted voice file, both put back by `./start.sh`.
- **Updating,** twice. One was cut off partway and finished on the next try. One was
  refused, as it should be, because a file had been changed.
- **Backups to a drive** (a disk image standing in for one), each opened and compared.
- **Taking it off** by the guide, a restart, and nothing of it running.
- **Getting it back** by the guide, from that drive, on the emptied Mac: the notes, the
  people, the settings and the start with the Mac.

## What the install brings

It always brings these exact versions, and checks each one, so they're the ones that
were tested.

| What | Version |
|---|---|
| uv | 0.12.10 |
| Python | 3.12 |
| Electron, which the orb is made from | 45.8.2 |
| claude-agent-sdk, which talks to Claude Code | 0.2.200 |
| kokoro, the voice | 0.9.4 |
| mlx-whisper, the listening | 0.4.3 |
| torch | 2.14.0 |
| Obsidian, if setup brings it | 1.15.1 |
| ffmpeg, only for the premium voice | 9.0 |
| XcodeGen, only for the phone app | 2.49.1 |
| ONNX Runtime, only for a wake name | 1.24.2 |

Every other Python package is in `requirements.txt`, and whose work each one is in
`THIRD-PARTY-NOTICES.md`.

## What you bring

These update themselves, or you do.

| What | Tried with | Not tried |
|---|---|---|
| Claude Code | 2.1.357 opened a conversation with every option the assistant uses, not signed in. The tests and the drill use a stand-in for its answers | A signed-in conversation with it from this copy, and older ones |
| Xcode | 27.3. The app's tools ask for 16 or later | Anything older |
| The iPhone app | Apple's simulators of an iPhone and an iPad, on iOS 27.0 | A real iPhone or iPad, signing it with an Apple account, and any older iOS. It's made for 16.4 and later |
| Home Assistant | A made-up one | A real one |
| Tailscale | A stand-in | A real phone coming in over it |

## Never tried for real

These have automatic tests, against stand-ins. Nobody has yet seen them work with the
real thing, so watch the first time:

- A person following `README.md` and the guide from start to finish, or any of it on a
  Mac that isn't a virtual one.
- Signing in to Claude, and Claude's own answers.
- Talking to it, and hearing it answer.
- A release from GitHub itself, downloaded and updated from there.
- A real alert email, a real ElevenLabs voice, and web search and pictures with real keys.
- Mail and calendar, connected to a real account.
- A backup to a real drive, or to a real GitHub account, and getting one back from GitHub.
- A phone, a house, or hands-free with a real voice in a real room.
- Making a floor plan by the steps in `docs/floor-plan.md`.
