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
| macOS 26.6.2, a brand new virtual Mac with nothing on it | Installing it, power cuts partway, setup by clicking as far as starting with the Mac, updates, and the orb with its panels | A microphone: a virtual Mac has none. The setup steps after Obsidian were tried there only in an early form, or not at all |
| macOS 15 | Nothing. It's the oldest one that every package has a build for | All of it |
| Less than 16 GB of memory | Nothing | All of it |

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
| Claude Code | 2.1.355 was on the Mac where the tests ran. They use a stand-in for it, so most of them say nothing about its version | Older ones |
| Xcode | 27.3. The app's tools ask for 16 or later | Anything older |
| The iPhone app | Apple's simulators of an iPhone and an iPad, on iOS 27.0 | A real iPhone or iPad, signing it with an Apple account, and any older iOS. It's made for 16.4 and later |
| Home Assistant | A made-up one | A real one |
| Tailscale | A stand-in | A real phone coming in over it |

## Never tried for real

These have automatic tests, against stand-ins. Nobody has yet seen them work with the
real thing, so watch the first time:

- Following `README.md` and the guide from start to finish, on any Mac.
- A restart of a real Mac, and everything coming back.
- A real alert email, a real ElevenLabs voice, and pictures with real keys.
- A backup to a real drive, or to a real GitHub account, and getting one back.
- A phone, a house, or hands-free with a real voice in a real room.
- Making a floor plan by the steps in `docs/floor-plan.md`.
- Taking it off again by the steps in the guide.
