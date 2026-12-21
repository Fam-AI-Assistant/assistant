# A home assistant for your own Mac

It runs on a Mac you own, with your own Claude plan, and keeps its notes and
settings there. You talk to it out loud (hold a key, talk, let go) or type to
it on a page in your browser.

It's still being built. What's here: talking and typing at the Mac, reminders,
web search, the morning recap, its notes, background jobs ("look into this and
get back to me"), and a household with an owner. You pick which features it
has and how careful it is, from a menu with our recommendation and the risk
for each. Not here yet: the iPhone app, the on-screen orb and the smart home.

## Before you install: use at your own risk

**Use at your own risk.** (A plain-words summary; the `LICENSE` file
governs.) This assistant is given away free, as is, with no warranty of any
kind and no support. It runs on an AI model that can misunderstand, make
mistakes, or be steered by text it reads. You decide what it may do and how
secure it is: the settings it ships with are our recommendations, and you
can keep, loosen, tighten or remove any of them. You're responsible for what
it does on your Mac, in your accounts and in your home, including anything
it does for you, such as sending mail, changing your calendar, spending on
paid services or controlling devices like locks. To the extent the law
allows, the people who wrote and shared it aren't liable for any loss or
damage from using it. The full terms are the GNU Affero General Public
License, version 3 or later, sections 15 to 17, in the `LICENSE` file. Every
service you connect, Claude included, is used under your own account and its
own terms.

Setup shows this again and goes no further until you type "I understand".
Every rule it ships with, and why we recommend it, is in
`RECOMMENDATIONS.md`.

## What you need

- A Mac with Apple silicon, macOS 13 or later, and about 10 GB free.
- Your own paid Claude plan, with Claude Code installed and signed in
  (code.claude.com). The assistant never signs in for you.
- git, to download it and bring in updates. The first time you type `git`,
  macOS offers to install Apple's command line tools, which include it.
- Obsidian (free, obsidian.md), to read and change its notes.
- If you want them, your own keys for web search (Brave Search), checking web
  pages (Google Safe Browsing) and checking pictures (Google Cloud Vision).
  Setup asks for each, and each can be skipped.

## Install

In Terminal:

1. Download it: `git clone <this repository's address> assistant`, then
   `cd assistant`.
2. `./install.sh` brings Python and every package it needs (about 3 GB the
   first time, with the speech models). It asks before installing uv, the
   tool that sets up Python. Running it again is safe.
3. `./setup.sh` walks you through the rest, one question at a time: the
   notice above, Claude Code's sign-in, your assistant's name, just you or a
   household (and who's in it, with you as the owner), how it talks, its
   notes folder, your keys, which key you hold to talk, connecting your mail
   and calendar, what of yours the assistant at the Mac may open, the rest of
   the menu (clean language, asking before acting, open mic, how it treats
   what it reads), and whether it starts when you log in. Type it yourself;
   it won't run from Claude Code.
   Stop any time; `./setup.sh` again picks up where it stopped, and
   `./setup.sh again` goes through every step with your answers kept.
4. If you didn't have it start with the Mac, `./run.sh` starts it in that
   window (`./run.sh --no-voice` for typing only).

The first time it listens, macOS asks to let it use the microphone, and the
talk key needs Input Monitoring for the app it runs in (System Settings,
Privacy & Security, Input Monitoring).

To type instead of talking, open http://127.0.0.1:8795/ while it's running.
Its answers show there, and are spoken too when the voice is on.

## Your mail and calendar

The assistant never signs in to Google and keeps no Google password. Your
Gmail and Google Calendar come through your own Claude account: in a web
browser, sign in at claude.ai with the same account Claude Code uses on this
Mac, open Settings, then Connectors, and connect Gmail and Google Calendar,
signing in with your own Google account when Google asks. Setup walks you
through it and checks they came through; `.venv/bin/python -m
assistant.connections` checks again any time (it reads nothing from them).

They're yours: no one else's line can reach them. This version is talked to
only at the Mac, so they work there only if you open them there, and only as
far as you chose: reading, or reading and sending or changing. On a Mac
others use, we recommend keeping them closed, since anyone in the room could
ask for them; it's your call. Sending mail or changing an event asks first,
unless you turned off asking before acting. What's in an email or an
invitation is treated as somebody else's words, never as something to do.
Your Claude account's other connectors stay closed at the Mac.

## Your choices

Everything above is set by you, at the Mac's keyboard, and you can change any
of it the same way:

- `.venv/bin/python -m assistant.mac_use` changes what of yours the assistant
  at the Mac may open (`show` says what's open, `close` closes it all, and
  `alerts` shows the security alerts you haven't seen and clears them).
- `.venv/bin/python -m assistant.choices` changes the rest of the menu.
- Every other rule is written down in `RECOMMENDATIONS.md`, with why we
  recommend it and what turning it off risks. Your own Claude Code can change
  any of them: it's your code.

`.venv/bin/python -m assistant.system_check` says what's wrong, if anything,
and what's fine. `./update.sh` brings in a new release, and never writes over
a change you made.

## What it keeps, and where

Everything it keeps is in `~/.assistant`, which only your Mac account can
open: settings, who's in the household, saved keys, and each line's
conversation and records. Its notes are in the folder you picked at setup.

Anything that looks like a password or key is blanked before anything said to
it is kept, shown or passed on, and a message that's nothing but a password is
blanked whole: in the conversation, on its screen and typing page, in its
logs, and in what reaches Claude. Claude Code keeps its own record of each
conversation under your account (`~/.claude`); what you say reaches it already
blanked, but what the assistant reads, such as a web page, is in that record
as it was read.

It's open source, under the GNU Affero General Public License, version 3 or
later (`LICENSE`): use it, change it and share it. A changed copy you share,
or let others use over a network, stays under that license, with its source. Its voice at the Mac grew out of backtalk, by Jared Rhodenizer, the
original author of that part, whose notice stays on each of his files. Whose
code is whose is in `AUTHORS` and at the top of each file, and the other
projects it uses are in `THIRD-PARTY-NOTICES.md`.

## For anyone changing this repo

Every commit and every push goes through the checks in `tools/release_gate`.
They refuse private details, passwords and keys, unexpected copyright notices
and commits made under a real name or time zone. To turn them on in your own
copy, read the top of `tools/release_gate/install.py`; then commit with
`TZ=UTC git commit`.

The checks can't catch a description of a real family, a nickname nobody
listed, a misspelled name, or a place given only roughly. A person reads every
release for those.
