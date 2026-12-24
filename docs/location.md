<!--
Copyright (C) 2026 Project Maintainers
SPDX-License-Identifier: AGPL-3.0-or-later
-->
# The family map, on the phone

Who's where, shown to the people each person picked and to nobody else. This page
is about the phone. What it is, what it needs and what it costs is in
[What you can add](features.md), and why the rules are as they are is in
`RECOMMENDATIONS.md`.

**Nobody has tried this on a real iPhone yet.** It has only run in Apple's
simulator. Go by it for "is Alex on the way home", not for anything that matters
more. It isn't a safety service.

## Getting it

1. The app on each person's phone, in a version that can show the map
   ([Your iPhone](phone.md)).
2. The family map switched on at the Mac: `./setup.sh open family map`.
3. Each person opens the app on their own phone. A page comes up that asks
   whether they'll share where they are, and with whom. Nothing is ticked.

Until the map is on, the app says nothing about it and iOS isn't asked for
anything.

## Saying yes, or not

- **Yes** takes Face ID or the passcode. A phone with no passcode can't say it.
  Two people see each other only once each has ticked the other.
- **Not now** is a full answer. The page doesn't come back by itself. It waits in
  the app's Settings, under *Share where you are*.
- **Only look** shows a grown-up the children they look after, without a dot of
  their own.
- **A child** isn't asked. Their phone shows who can see it, with an OK. If
  somebody was put down as a child and isn't one, *I'm 18 or older* stops it at
  once, and only their own yes starts it again.
- *Is somebody making you do this?* is on every one of these pages. Opening it is
  told to nobody.

After the yes, iOS asks its own questions. Choose **Allow While Using App**, then
**Change to Always Allow**. With *While Using* alone the dot moves only while the
app is open. With *Precise Location* off it's a wide circle, and never at a place.

## Seeing the map

Press the squares at the top, then *The family map*, or ask "Where's Alex?". The
map is on top and everybody is listed under it, with how long ago their phone was
last heard from. A gray dot is an old one.

"Not on your map" is all it says of somebody with no dot, whatever the reason:
not sharing, not sharing with you, or a phone that has been silent for three
days.

A grown-up can save up to ten places, with *Add a place*, and ask to be told when
somebody gets to one or leaves it. About another grown-up, that person has to say
yes to it first.

## Stopping

In the app's Settings, or at the bottom of the map: *Who can see you, and
stopping*. Stop with one person, or with everyone. Or say "Stop sharing my
location".

It works with no signal. The phone forgets what it hadn't sent and stops looking
right then, and tells the Mac before anything else once it can. Until the Mac has
heard, the others still see the last spot it had. No message goes out, but
they'll be able to tell.

The phone reminds each grown-up to look at this page the day after they start,
and then every month. Two weeks without opening it and the sharing ends by itself.

## What the phone does, and what it costs

- **When it looks:** when iOS says the phone has moved about half a kilometer, has
  come to or left somewhere it stays, or has crossed the edge of a saved place, and
  when the app is opened. It uses Wi-Fi and cell towers, not GPS, so the dot jumps
  and can be a street off. In between, nothing runs.
- **When it says it's still there:** when iOS lets the closed app look in, which can
  be hours apart. A phone that lies on a desk all day may go gray.
- **Swiped away:** an app you swipe out of the app switcher may not be woken until
  you open it again. Apple doesn't promise either way.
- **A free Apple account:** the app stops after seven days, and so does the dot,
  until it's put on again.
- **No signal:** what it saw waits on the phone, for a day at most.

## Where it goes

To your own Mac, over Tailscale, and from there to the phones of the people picked.
On the phone, in no backup, it keeps what the Mac hasn't had yet, your yes, and the
spots of the saved places, so iOS can watch for them. The map itself is never kept: leave the app and it's gone, from iOS's app switcher too.

The map's picture is Apple's. To draw it, the phone asks Apple for the part of the
world on the screen, as Apple's own Maps does. It isn't told who the dots are.

An answer to "Where's Alex?" is on the screen for two minutes and then gone. Siri
never says it: it says to open the app.

## When something's wrong

| What you see | What to do |
|---|---|
| Nothing about a map in the app | It's off at the Mac, or not offered to you. Close the app and open it again after switching it on |
| "Location is switched off for this app" | iOS's Settings, then Apps, the assistant, Location, *Always* |
| A dot that's hours old | Open the app on that phone. Check that Tailscale is on there |
| "Your sharing is on another phone of yours" | Stop it on that one first. Only one phone of yours says where you are |
| "This changed while you were reading it" | Somebody was added or has a new phone. Read the page again |

Who else can see a phone, in Apple's own apps, is in iOS's Settings under Privacy &
Security, Safety Check.
