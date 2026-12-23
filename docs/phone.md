<!--
Copyright (C) 2026 Project Maintainers
SPDX-License-Identifier: AGPL-3.0-or-later
-->
# Your iPhone

Talk or type to the assistant from your own iPhone, show it a photo, and see
what it puts up: documents, pictures, web pages, your messages, and the weather,
scores, news, markets, your plan's use and the background jobs. Siri and the
Action Button reach it too. All of it is off until you go through setup's phone
step.

The others in the household can have one too, each on a line of their own:
"Somebody else's phone", below.

**None of it has been tried with a real phone yet.** The app and the Mac's side
have only met in Apple's simulators. Expect a rough edge the first time.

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
  from there, not from the App Store. That takes Xcode, Apple's free app for
  making apps, which is a big download, and a cable.
  - *Free:* Apple has the app stop after seven days, so you put it on again
    from the Mac every week. You're reminded the day before.
  - *Paid:* Apple's developer program, about $99 a year. The app lasts much
    longer at a time.
  - With either one, reminders ring on the phone by themselves. Only with the
    paid one can an alert come up there while the app is closed. With a free
    one, the alert email is how it reaches you then.

  `docs/iphone-app.md` has all of it: what a free account loses, how the app is
  put on, and what to do when it won't.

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

The first four need the phone unlocked. On a locked one, iOS asks for your face
or passcode first.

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
- **"Hey" and its name,** with nobody touching the phone, locked or not. It's off
  until you switch it on, and a locked phone can do less: `docs/hands-free.md`.

## Alerts and messages

Reminders, alerts and jobs that finished while you were away are in
**Messages**: tap *new messages* on the first screen, or ask for them. The orb
is red until you've opened an alert. Opening one there clears it on the Mac too,
except for one about your phones, which only the Mac can clear: somebody who took
your phone can't take that news away.

**Reminders** ring on the phone even with the app closed or no signal, once the
phone has heard of them: open the app now and then, and say yes when it asks
about notifications. One the phone doesn't hold is emailed to you. With the app
open, anything else that's new comes up as a notification. With it closed, that
takes a paid Apple account and a key from Apple (`docs/iphone-app.md`); without
them, the alert email is what to count on.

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
8. The app, made here and put on the phone. With a paid Apple account, then the
   key that lets alerts come up while it's closed. That can wait.
9. The phone. The Mac shows a square code, and the app scans it. The app says
   which Mac the code is for: go on only if it's yours. Both screens then show
   the same four digits. Say yes at the Mac only if they match.

The way in is switched on right before the last step. If you stop before a
phone is added, or setup's window is closed on it, it's switched off again.

## Somebody else's phone

Another adult can have the app on their own iPhone, and so can a child or a guest once
you've said that one may. It's a line of their own: their own conversation and
messages, and only what you say it may have. It never gets yours.

**What they have is your answer,** one person at a time. Nothing's on until you've
given it, and each question says what it does and what it risks.
[The people you live with](household.md) goes through it, and what Anthropic's terms say
about a child. For an adult we suggest looking
things up, the shared lists, notes of their own, jobs, documents, the browser and
reminders. The teams, news and stocks you follow come with the morning briefing, so
without that their phone doesn't show them. We'd leave your mail, your calendar, your other notes, your other
connected services and paid searches closed. If Home Assistant is connected, what
they may do in the house is asked right after.

**Before it can be added:**

1. **Tailscale on their phone, signed in to an account of their own.** Never
   yours. The account is how this Mac tells the two of you apart, so a phone
   signed in as you is refused as anybody else's, and so are two people on one
   account.
2. **A rule that keeps a share to one door. Save it before you share anything.**
   Without it, whoever you share with can reach whatever else this Mac has open to the network: file sharing,
   say. On login.tailscale.com/admin/acls, a file you never changed has one
   grant, from everybody to everything. Put these two in its place:

   ```
   {"src": ["autogroup:member"], "dst": ["*"], "ip": ["*"]},
   {"src": ["autogroup:shared"], "dst": ["*"], "ip": ["443"]},
   ```

   The first is your own devices, as before. The second is everybody you share
   with, and only the port the app uses. Setup shows them with the
   port yours has. If you've changed that file before, add the second, and see
   that nothing left in it still begins with `"src": ["*"]`: that takes in the
   people you share with too.
3. **Then this Mac shared with their account.** On
   login.tailscale.com/admin/machines, open the menu beside this Mac, choose
   *Share*, and send them the link. Don't invite them into your network: a share
   is this one Mac and nothing else of yours.
4. **The app on their phone,** put there from this Mac with a cable, as yours
   was. Setup offers to on the way.

**Then, in Terminal, in the assistant's folder:** `./setup.sh open add a phone`. It
asks whose phone it is, then what they may have, says the steps above again, and
shows the code to scan. (`.venv/bin/python -m assistant.phone_pair` does the same in the
Terminal window.) Before your yes it says whose it would be and which Tailscale account the
phone is signed in to: look at both, and at the four digits.

Right before the code, and again at your yes, the assistant checks that every
line has only what you gave it. If it finds anything wrong, no phone but yours can
be added until it's mended. That check goes on every day after. If it ever fails,
everybody else's line stops, their phone says so, and only a smoke, gas or water
alarm still gets through to it.

- **To change what they may have:** `./setup.sh open each person`. It counts from the
  next thing they ask.
- **To take it off:** `./setup.sh open take a phone off`. If none of their phones
  should reach this Mac any more, stop sharing it with them on Tailscale's
  *Machines* page too.
- **An adult hears smoke, gas and water either way.** With the app closed that takes a paid
  Apple account, as it does for yours. With a free one they hear it only while the app
  is open, unless you've added an email of theirs with the rest of their answers. So do
  that, and keep smoke alarms they can hear.
- **Three conversations at once.** Each one takes memory on the Mac, so a fourth
  phone waits until one of them has gone quiet, or is told to try again in a
  minute.
- **You can open any file on this Mac,** theirs too. Tell them. The guide for the
  household has a page to hand them: `docs/household.md`, "A page to hand them".

*Sharing a Mac this way hasn't been tried for real. It goes by what Tailscale's own
pages say.*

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
off until you go through the phone step and add each phone again. The app on it
can stay.

**If you take the assistant off this Mac,** say no in the phone step first, and
wait a minute, with the assistant running. That takes down what Tailscale carries
for it.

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

When a phone is being added, the Mac's screen says why it closed the code. A
phone signed in to the wrong Tailscale account closes it: sign in to the right one
on the phone, and start again for a new code. The phone itself isn't told why.

You hear about those last two dates two weeks ahead and again two days ahead.

If the Mac says all is well and the phone still can't get in, look at the phone:
Tailscale has to be on there, and no other VPN.
