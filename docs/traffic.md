<!--
Copyright (C) 2026 Project Maintainers
SPDX-License-Identifier: AGPL-3.0-or-later
-->
# Traffic, and when to leave

It's off until you switch it on. In Terminal, in the assistant's folder:

```
./setup.sh open traffic
```

**Not used for real yet, as of 2026-12-23.** The questions it asks TomTom and Google
Calendar were tried with the real ones, on public places, and the rest has automatic
tests. But nobody has lived with it, with a key and a commute of their own. So for the
first week or so, check it against the map you usually use.

## What you can say

| Say | What happens |
|---|---|
| "How long to the airport?" | The drive from home, leaving now, with the traffic there is |
| "How long from the library to the airport?" | The same, from a place you name |
| "How long from the airport to home?" | The drive back. It asks where from if you don't say |
| "Tell me when to leave for the dentist, I have to be there at three" | A reminder to leave, kept up with the traffic until it goes |

It says which place it means, so you can hear when it's the wrong one. If the nearest
match is more than 150 miles away, it asks first.

**Every drive starts at home** unless you name another place. It never asks a phone where
it is. If you'll be leaving from work, say so.

It doesn't show a map or give directions. It says how long, and when.

## The reminder to leave

It goes off ten minutes before you have to leave, and says when that is. It's an
ordinary reminder: ask what's set and it's in the list, and you cancel it the same way.
It asks whether it's a family reminder, on the Mac's screen, or a personal one, just for
one person.

From three hours before, it looks at the drive again every fifteen minutes, and every
five near the end.

- **Traffic gets worse:** it comes sooner.
- **Traffic clears:** it's put off only while it's still an hour away, and only by ten
  minutes or more. After that it stays, so you're never told a time that then slips.
- **TomTom can't be reached:** it still goes, at the last time it had, and says to allow
  a little more.

You're there ten minutes early, unless you picked another number in setup.

**If your phone can't get pushes** (the app was made with a free Apple account), it rings
reminders by itself, from what it last heard. If the time has moved since the app was
last open, it rings at the old one. Open the app that morning.

## From your calendar

This is a second yes, in the same setup step, and it's for the owner only. It needs your
Google Calendar connected to your Claude account, and somewhere only you would see the
reminder: alert email, or your own phone.

About once an hour in the daytime it looks at the next day or so. An appointment with a
place in it, further than the drive you named (20 minutes unless you change it), gets
you a reminder to leave. If the appointment moves or goes, so does the reminder. If you
cancel the reminder, it stays cancelled unless the appointment changes.

**It leaves these alone:**

- Flights. The time in a calendar is when the plane leaves, not when to be at the airport.
  Say "tell me when to leave for the airport, I have to be there at noon".
- What lasts all day, what you said no to, and invitations you haven't answered.
- Phone and video calls, and anything with no place, or with more than one.
- A place that's only a town or a street, anything more than three hours or 150 miles
  away, and home itself.

Somebody else can write what's in an invitation. So the assistant doesn't take it as
anything to do: its place is only looked up as a place, and its title is cut to plain
letters.

## The key

TomTom is a map company. The key is free, and asks for no payment card.

1. Sign up at my.tomtom.com.
2. Open **API & SDK Keys**. The first key is made for you. Copy it.
3. Paste it in setup. It's tried right there, on a drive in Washington, D.C.
4. Keep a copy in your password manager. No backup here has it.

**What it costs:** nothing, up to 20,000 drives and 2,500 place look-ups a month, by
TomTom's price page on 2026-12-23. That page doesn't say what happens past it. So the
assistant asks for 600 drives and 75 places a day at most, which keeps a month under
both. A home uses a small part of that.

If TomTom turns the key down, you get an alert, and a note when it works again.

## What leaves the Mac

- **To TomTom:** the places asked about, where your home is, and when the drive would be.
  Never who asked, or what for. It sees this Mac's internet address, and it's your
  account.
- **To Claude:** what's said in the conversation, as always. With the calendar on, a small
  Claude run asks your calendar the question. The answer is read here on the Mac, and
  isn't meant to be shown to Claude.

Where home is stays beside your keys, in a place only your Mac account can open. It's in
no setting, no note and no backup, so after a move to a new Mac you say it again.

## Switching it off

`./setup.sh open traffic`, and say no. It asks whether to take the key and your home's
spot off the Mac too. Reminders you asked for still go, at the last time they had. The
ones from your calendar are taken away. To switch off the key itself, delete it at
my.tomtom.com.
