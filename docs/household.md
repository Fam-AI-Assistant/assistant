<!--
Copyright (C) 2026 Project Maintainers
SPDX-License-Identifier: AGPL-3.0-or-later
-->
# The people you live with

What each other person here may have, how to change it, and what happens when
somebody leaves. The last part is a page to hand to them.

**It's your call, one person at a time.** Adult, child or guest only picks what we'd
suggest. We don't set any rule for you, and you can change any answer later.

**None of this has been tried with a real family or a real second phone yet.**

## What each person may have

`./setup.sh open each person` asks about everybody you haven't answered for yet, and
later lets you pick whose answers to change. It's typed at this Mac. Nobody can change
any of it by asking the assistant, on any phone, and you can't either.

For each person it shows what we'd answer and what that risks. Then you take it, or go
through it one thing at a time. Press Return through it the first time and nothing is
opened: that isn't an answer. If Home Assistant is connected, what they may do in the
house is asked right after.

| | An adult | A child | A guest |
|---|---|---|---|
| A phone of their own | Yes | Asked by itself | No: they can use the Mac |
| Looking things up | Yes, not filtered | Yes, filtered, 40 a day | Yes, filtered, 40 a day |
| A log of what they look up | No | 90 days | 90 days |
| The shared lists | Yes | Yes | Yes |
| Notes of their own | Yes | Yes | No |
| A line in their day by itself | Yes | Yes | Never |
| Background jobs | Yes | No | No |
| Your mail, your calendar, your other notes | Closed | Closed | Closed |

That's what we suggest, not what you have to pick. Setup shows the whole of it.

**Whoever holds a phone while it's unlocked is that person,** as far as the assistant
can tell. So is anybody you let use yours.

**Their notes are closed to everybody else's line, yours too, but not to you.** You can
open any file on your own Mac. Tell them so.

**A line in their day by itself.** About a quarter of an hour after somebody stops
talking on their phone, the assistant looks back once and may write a line or two in
that person's own note for the day. It's nothing after small talk. It never happens on
a day mail was read there, and not for you: you ask for yours. "Clear the session" means
nothing is kept.

## A child

**A phone of a child's own is always asked by itself,** even if you take everything
else as we suggest. The assistant runs on your Claude plan, and Anthropic's consumer
terms (in effect October 8, 2025, as we read them on December 22, 2026) say "You must
be at least 18 years old" and "You also may not make your Account available to anyone
else." It's your account, so it's yours to decide. Look at the terms as they are today
before you do.

**Who looks after them** is asked by itself too. You always do. Any other adult you name
hears when that child needs a grown-up, and can ask about them, on their own phone, by
the child's name. You say what can be asked about: their days, what they looked up,
their reminders, how much they use it. The child is told what grown-ups can see.

**If a child says they're in danger,** it tells their grown-ups every way it can, and
gives the child the emergency number and the helpline you put in. If the child says one of
them is who they're afraid of, that one isn't told, you included. Setup asks for both
before the first child, and fills in the number it thinks is right for where this Mac
is. Check it. To change them: `./setup.sh open the emergency number and helpline`.

**It isn't a safety service, and it can miss.** A program is judging what a child meant.
Make sure they know who to go to and what to call without it.

It never starts a conversation with a child. A reminder is all it sends one.

## A guest

We suggest guests just use the Mac. If somebody stays a while and you want them to have
a phone here, say so in their answers. They have no notes of their own.

## Who hears what

Each adult can hear security alerts, when somebody uses something in the house you
asked to be told about, and when part of the assistant isn't working. We suggest none
until you want it. Every adult hears about smoke, gas and water and the house's alarm,
whatever you answered. A child never does.

They hear on their phone, or by email. For email they read you a code that was sent
there, so have them beside you. It goes out from your own mail account, so a copy is in
what you've sent.

## Adding their phone

`./setup.sh open add a phone`, once your own is in. It asks whose. What it needs on
their side, and at Tailscale, is in `docs/phone.md`, "Somebody else's phone".

## When something changes

- **One answer:** `./setup.sh open what somebody may have`, pick them, then *one of them*.
  It counts from the next thing they ask. Anything opened further for somebody with a
  phone here is a security alert to you.
- **A child who's grown up, or any other change of what they are:**
  `./setup.sh open change somebody`. They start over: you answer again, their phone is
  added again, and their notes get a new folder. What they wrote before stays closed to
  everybody here, their old grown-ups too.
- **Their name:** the same place. Nothing else changes.
- **Somebody leaves:** `./setup.sh open take somebody off`. Their phone stops working here
  at once. What they had running ends, and so do personal reminders for them or from
  them. Family reminders they set stay. Then it asks whether to put their notes in the
  Trash and delete what was kept of their conversations. Say no and both stay, closed to
  everybody here. A backup made before then still has them until it's too old and goes.
  Then stop sharing this Mac with them on Tailscale's *Machines* page.
- **A phone that's handed on:** take it off first (`./setup.sh open take a phone off`),
  then delete the app, put it on again and add it as the new person's.
- **What the Mac opens of yours is closed** whenever somebody comes, goes or changes,
  until you answer it again. You answered it for who was here then.

Somebody you add is always somebody new, even by a name that was here before.

## A page to hand them

Change it to fit. It's written for a grown-up. For a child, read it with them.

> **There's an assistant in this house.** It's a computer program, not a person, and it
> gets things wrong. It runs on a Mac here, and thinks with Claude, made by a company
> called Anthropic.
>
> **What you say to it goes to Claude,** under the account of whoever runs it here. What
> was said is also kept on the Mac: 90 days, or longer if it's in a note, a list or a
> reminder.
>
> **At the Mac it can't tell who's talking.** Anybody in the room can use it, and hear it.
>
> **On your phone it's yours.** It doesn't read your conversations, notes or private
> reminders to anybody else. If you're a child, the grown-ups who look after you can ask
> about some of it. Ask it, "What can my grown-ups see?"
>
> **Whoever runs it owns the Mac,** and could open the files on it. Ask them what they
> look at.
>
> **Lock your phone.** Whoever has it open is you, to the assistant. If you lose it, or
> sell it, tell whoever runs the assistant first, so they can take it off.
>
> **Your phone needs Tailscale, signed in as you.** That's how it reaches the Mac. Don't
> sign in with anybody else's account.
>
> **You can say:** "What's in my day?", "Clear the session", "Remind me at six,
> just me", "Put that in my day."
>
> **Don't count on it in an emergency.** Call the emergency number yourself, and keep
> smoke alarms you can hear.
