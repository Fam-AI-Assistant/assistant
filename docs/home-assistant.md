<!--
Copyright (C) 2026 Project Maintainers
SPDX-License-Identifier: AGPL-3.0-or-later
-->
# Your house, through Home Assistant

If you run Home Assistant at home, the assistant can work your lights, blinds,
thermostat, locks, garage doors, cameras' switches and alarm when somebody asks.
It can also tell you when a smoke, gas or water sensor goes off. Who may do what
is yours to say. `RECOMMENDATIONS.md` has every answer we'd suggest, and why.

**None of it has been tried on a real Home Assistant yet.** It's only met made-up
ones. Try each lock and door once while you're standing beside it, and each
sensor with its own test button.

Setup asks about all of it: `./setup.sh open home assistant`, any time. What's
below is what helps to know first.

## Before you start

- **Home Assistant running at home,** and this Mac on the same network.
- **An account in it just for the assistant,** not an administrator's. Setup says
  where to make one. Home Assistant's own history then shows what the assistant
  did, and you can take the account out any time.
- **Names people would say.** The assistant goes by the names and rooms Home
  Assistant has. "Back door" works better than "lock 2".
- **Two labels, if you need them,** made in Home Assistant and put on a thing:
  "Assistant off" leaves it out, and "Assistant protected" treats it like a
  camera. Neither one stops an alarm from being told.

## Alarms

Setup lists the smoke, carbon monoxide, gas and water sensors Home Assistant has,
and the house's own alarm. Say yes, and leave out any you like. When one goes off:

- You're told every way you have: this Mac, your phone, and your email. Every
  other adult in the household is told on their phone and by email, once they have
  one set up here. A child's phone is never told. On a phone that can be pushed
  to, it makes a sound even in quiet hours.
- It's said on the speaker in the house, if you picked one.
- It's one alert, however long it goes on. The same sensor going off again within
  ten minutes of stopping counts as the same one.

One that hasn't answered for ten minutes is told too, since a dead battery is
silent. A few sensors say nothing until something happens; those get a day.

**What it isn't.** It's one more way to hear, never the only one:

- If this Mac is off or asleep, or your network, the internet or Home Assistant is
  down, nothing is said.
- Nobody outside the household is told. It doesn't call the fire service, and it isn't a
  monitoring service.
- It only knows what a sensor calls itself. One that only says "heat" or "problem"
  isn't on the list. If yours is missing, change what it shows as in Home
  Assistant.
- Some alarms' test buttons aren't passed on to Home Assistant. Then a test here
  shows nothing, and says nothing about whether it works.

Keep your real smoke alarms, and your monitoring if you have it.

## The speaker

You can pick one speaker Home Assistant has. It says two things: a family reminder
when it's due, outside quiet hours, and an alarm in the house, at any hour. A
reminder that's only for one person is never said there, and nothing in a
conversation can make it talk. It's always one more way: both are on this Mac too.

It needs a voice in Home Assistant (*Settings*, *Devices & services*, *Add
integration*, one that does text to speech). Piper makes the voice at home. Some
others are made by a company, which then gets the words.

## While you're out

Setup can use what your own phone tells Home Assistant, through Home Assistant's
own app on it. Each of these is off until you pick it:

| What it says | What it's for |
|---|---|
| Whether you're home | Your answers for while you're out, and not saying a reminder that's only yours to an empty room |
| You're on a call | Your phone shows what's sent without a sound |
| A Focus is on (never which) | The same |
| Where your phone's sound goes | With headphones on, a reminder that's only yours isn't said in the room |

A message is never dropped or held back because of these. An alarm always makes a
sound. What they say is kept in memory, one word for each, and never written down.

**"While you're out"** is one more moment in your answers, beside odd hours and a
locked phone. We suggest leaving it the same as usual, or adding "tell me" for the
locks and the ways in. If you close something for while you're out:

- It goes by where your phone is, and nothing else. A phone that's flat, or stopped
  saying where it is, can count as being where it last was.
- **Not knowing at all counts as out,** like while Home Assistant restarts. Then it's
  closed to everybody asking there, someone at home without a key included.
- The answer is "not right now", never that you're out.

Coming home or leaving never works anything by itself.

## When Home Assistant doesn't answer

Everything else goes on. What's asked for meanwhile isn't done, and isn't done
later either. The assistant connects again by itself. A restart of Home Assistant
says nothing. After five minutes you're told once, and a quiet note says when it's
back. An alarm that started meanwhile and is still going is told then.

If it turned down the assistant's sign-in, you're told at once: sign in again in
setup.

## What stays in Home Assistant

- **Locking up by itself at night,** or anything else that happens without being
  asked. Make it an automation there. The assistant only does what somebody asks,
  and can't work automations, scenes or scripts.
- **Codes.** The assistant never asks for one or keeps one. If a lock or the alarm
  wants one, use its keypad, or set a default code in Home Assistant. That then
  works for whoever you said yes to.
- **Looking through a camera.** Use Home Assistant's own app. The assistant can say
  whether a camera is on, and never shows a picture from one.

## If something isn't right

- `.venv/bin/python -m assistant.system_check` says whether Home Assistant is
  answering, and what you haven't answered yet.
- **A thing it can't find:** it may be hidden or switched off in Home Assistant, or
  left out in setup ("switches and lights left out").
- **An alarm that never came:** open "smoke, gas and water alarms" in setup and
  check it's listed there as "You're told".
- **Nothing on the speaker:** open "a speaker in the house" in setup and try it.
