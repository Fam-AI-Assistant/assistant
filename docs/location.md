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

If your card said drives are shared too, iOS asks one more thing after that, or
the next time you open the app: *Motion & Fitness*. The app uses it only to tell when the phone is in a
car. Say no and there's still a dot, but no speed and no drives.

## Seeing the map

Press the squares at the top, then *The family map*, or ask "Where's Alex?". The
map is on top and everybody is listed under it, with how long ago their phone was
last heard from. A gray dot is an old one.

"Not on your map" is all it says of somebody with no dot, whatever the reason:
not sharing, not sharing with you, or a phone that has been silent for three
days.

Where drives are shared, somebody in a car has a car for a dot, with their speed and
the line of the drive so far. The map is asked for again every fifteen seconds then,
and every minute the rest of the time.

A grown-up can save up to ten places, with *Add a place*, and ask to be told when
somebody gets to one or leaves it. About another grown-up, that person has to say
yes to it first.

## Drives

Only in a house that shares them, and only for somebody whose own card said so.
*Drives*, under the map, lists the drives of the last days: when, how far, how long and
the fastest. Press one to see where it went. How many days they're kept is on the card.

- **It's numbers, never marks.** Nothing says a drive was good or bad, or too fast.
- **A phone can't tell who's driving.** Riding along looks the same.
- **The first stretch is often missing.** iOS wakes the app once the phone has gone
  about half a kilometer, and only then does it ask whether it's in a car. A short
  drive may not show at all.
- **It's there ten minutes after it ends**, so a stop for gas doesn't make it two.
- A bus or a taxi is a car to a phone. A train can be one too.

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
  and can be a street off. In between, nothing runs, but on a drive that's shared.
- **GPS, only on a drive that's shared:** it goes on once the phone says it's in a car.
  It goes off a minute after you walk, five minutes after the car stops for good, or
  when nothing has moved for ten. It needs *Always*, *Precise Location* and *Motion &
  Fitness*. While it's on, iOS may show that in its own way, and the app's Settings
  say *GPS: On, for this drive*.
- **What GPS takes:** we guess 4 to 8 percent of the battery for an hour's driving,
  unplugged. It's a guess until somebody tries it on a real phone.
- **A low battery:** at 20 percent, or in Low Power Mode, it looks and sends less often
  on a drive. At 15 GPS goes off, and moves are told of 15 minutes apart, then 20 at 10
  percent and 30 at 5. Coming to a saved place, or leaving one, is told of at once all the same.
  On a charger none of this counts.
- **When it says it's still there:** when iOS lets the closed app look in, which can
  be hours apart. A phone that lies on a desk all day may go gray.
- **Swiped away:** an app you swipe out of the app switcher may not be woken until
  you open it again. Apple doesn't promise either way.
- **A free Apple account:** the app stops after seven days, and so does the dot,
  until it's put on again.
- **No signal:** what it saw waits on the phone, for a day at most, and about five hours
  of driving.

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
| No speed and no drives, in a house that shares them | In iOS's Settings for the app: Location on *Always* with *Precise Location*, and *Motion & Fitness* on. Then a battery over 15 percent, or a charger |
| A dot that's hours old | Open the app on that phone. Check that Tailscale is on there |
| "Your sharing is on another phone of yours" | Stop it on that one first. Only one phone of yours says where you are |
| "This changed while you were reading it" | Somebody was added or has a new phone. Read the page again |

Who else can see a phone, in Apple's own apps, is in iOS's Settings under Privacy &
Security, Safety Check.
