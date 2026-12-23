<!--
Copyright (C) 2026 Project Maintainers
SPDX-License-Identifier: AGPL-3.0-or-later
-->
# Your iPhone

**The app isn't ready yet.** What there is of it is in `ios/`: adding the
phone, its settings, a first screen with the orb and what's new, talking and
typing, showing it a photo, and what it puts on your screen: documents,
pictures, web pages, your messages, and the weather, scores, news, markets, your
plan's use and the background jobs. Siri and the Action Button reach it too.
Everything on the Mac's side is built: the way in, adding a phone, talking and typing, what the screens show,
and the part of setup below. All of it is switched off, and setup asks nothing
about a phone until the app can be put on one. None of it has been tried with a
real phone yet. This page is what it will be like, so you can decide now
whether you'll want it.

## What it takes

- **This Mac on and awake.** Your phone talks to this Mac and to nothing else.
  While the Mac is off, asleep or offline, the app can't answer.
- **Tailscale**, a free app that joins your own devices over the internet,
  privately. It goes on the Mac and on the phone, signed in as you on both.
  It's another company's service, under your own account, free for personal use
  for up to six people. Get the Mac's from tailscale.com/download and the
  phone's from the App Store.
- **An alert email** that works (setup's alert email step). No phone can be
  added without it: if somebody ever added one that wasn't yours, you'd hear.
- **An Apple account.** The app is made on your Mac and put on your own phone
  from there, not from the App Store.
  - *Free:* Apple has the app stop after seven days, so you put it on again
    from the Mac every week.
  - *Paid:* Apple's developer program, about $99 a year. The app lasts a year
    at a time.
  - Neither one brings up an alert on the phone by itself yet. While the app is
    open, what's new comes up as a notification; when it's closed, the alert
    email is how it reaches you.

## Know this before you say yes

- **Your Mac's Tailscale name becomes public.** The certificate that protects
  the connection puts that name in records anyone can search, for good. Rename
  the Mac to something plain first, like `home-mac`, and never your family's
  name. Setup shows you the name before it goes any further.
- **An iPhone runs one VPN at a time.** Tailscale is one, so it can't be on
  together with another.
- **Your Tailscale account is part of the lock.** Turn on two-step sign-in for
  whatever you sign in to it with.
- **Other accounts on this Mac.** While the assistant is stopped, somebody
  signed in to another account here could take its place and see what your phone
  sends. If you don't trust everyone with an account on it, don't switch the
  phone on.
- **Whoever holds your phone unlocked** can ask for whatever its menu has on.
- **Notifications show on the lock screen,** what they say included. To hide
  that until the phone is unlocked: the iPhone's Settings, *Notifications*, the
  app, *Show Previews*, *When Unlocked*.
- **A photo you show it** goes to your Mac, and Claude looks at it there. Where
  it was taken isn't sent with it. The assistant doesn't save it, but Claude
  Code's own record of the conversation, on this Mac, has it. What's written in
  a photo can't tell the assistant to do anything.
- **Web pages open inside the app,** and your phone loads them itself. Your Mac
  first checks each address the way it checks every other one, so without the
  Mac nothing opens there. Closing the browser signs you out of everything in
  it and forgets where you were. It can't use the camera, the microphone or
  where you are, and it saves no files. For a page that needs any of those, the
  compass button opens it in Safari.

## Without opening the app

Every one of these needs the phone unlocked. On a locked one, iOS asks for your
face or passcode first.

- **Siri.** Say "Ask" and the app's name, then your question. Siri reads the
  answer and listens for another; "that's all" ends it. If it takes longer than
  Siri waits, the answer is in the app, and a notification says so. When the
  assistant needs a yes or no from you first, that's answered in the app. In the
  Shortcuts app it's *Ask a question*, and the answer goes to the next step.
- **The Action Button** (iPhone 15 Pro and later, on iOS 18 and later). In the
  iPhone's Settings, *Action Button*, swipe to *Controls* and choose *Talk*.
  Press once and talk, and press again to send it. It also sends by itself once
  you've been quiet for eight seconds, and gives up if you say nothing. With
  music or a television on it may not notice you've stopped: after two minutes it
  stops listening, and what it heard waits in the app, to send or not. A card
  on the lock screen shows how it's going. With headphones in, you hear the
  answer; without, the card says when it's there to read, so nobody near you
  hears it. It needs *Live Activities* on for the app, in the iPhone's Settings.
- **The same button** can go in Control Center and on the lock screen.
- **The widget** for your home screen, or the small round one for the lock
  screen, opens the conversation. It shows nothing of yours.

## Alerts and messages

Reminders, alerts and jobs that finished while you were away are in
**Messages**: tap *new messages* on the first screen, or ask for them. The orb
is red until you've opened an alert. Opening one there clears it on the Mac too,
except for one about your phones, which only the Mac can clear: somebody who took
your phone can't take that news away.

## Setting it up

Setup's phone step takes you through it, one question at a time. To open just
that one: right-click the orb, "Change how it's set up...", then **Phone**; or
in Terminal, in the assistant's folder, `./setup.sh open phone`.

1. Whether this Mac is on all the time.
2. Which Apple account you'll use.
3. Tailscale, on both.
4. The Mac's name. To change it: on login.tailscale.com/admin/machines, open the
   menu beside the Mac and choose *Edit machine name*.
5. HTTPS. On login.tailscale.com/admin/dns, under *HTTPS Certificates*, click
   *Enable HTTPS*.
6. The alert email, if it isn't on yet.
7. The phone's menu: what you may ask for from it.
8. The phone. The Mac shows a square code, and the app scans it. The app says
   which Mac the code is for: go on only if it's yours. Both screens then show
   the same four digits. Say yes at the Mac only if they match.

The way in is switched on right before the last step. If you stop before a
phone is added, or setup's window is closed on it, it's switched off again.

## Losing it, selling it, changing it

If a phone is lost, or going to somebody else, do both of these:

1. Take it off at the Mac: `./setup.sh open take a phone off`, or the same line
   in setup's window. It's shut out from its next try.
2. Remove it on Tailscale's admin page too, under *Machines*.

Taking the last one off switches the way in off, whichever way you did it. So
does saying no in the phone step, which keeps the phones on the list for if you
switch it on again. What the
phone may do: `./setup.sh open what the phone may do`.

Backups leave the phones out, so after getting a Mac back from one the way in is
off until you go through the phone step and add each phone again.

**If you take the assistant off this Mac,** say no in the phone step first, and
wait a minute. That takes down what Tailscale carries for it.

## When it can't get in

The self-check says why (`.venv/bin/python -m assistant.system_check`), and you
get an alert when it's been a while.

| What it says | What to do |
| --- | --- |
| Tailscale isn't signed in, or is switched off | Its icon in the Mac's menu bar, at the top of the screen |
| HTTPS isn't switched on | Step 5 above |
| Funnel is on for the phone's address | Funnel would let anybody on the internet try it, so the way in shut itself. Switch Funnel off for that address, and it opens again by itself |
| Something else has the port | Another program on this Mac is where the assistant should be. Find out what it is before you use the phone |
| This Mac's Tailscale sign-in runs out soon | On login.tailscale.com/admin/machines, open the menu beside the Mac and choose *Disable key expiry*. Or log out and in again at the Mac |
| The certificate runs out soon | Tailscale renews it by itself, so something is stopping it. Update Tailscale at the Mac, then quit it and open it again |

You hear about those last two dates two weeks ahead and again two days ahead.

If the Mac says all is well and the phone still can't get in, look at the phone:
Tailscale has to be on there, and no other VPN.
