<!--
Copyright (C) 2026 Project Maintainers
SPDX-License-Identifier: AGPL-3.0-or-later
-->
# Putting the app on your iPhone

The app is made on your own Mac, under the name you gave the assistant, and put
on your phone from there. It isn't in the App Store. It's one step, and setup's
phone step does it for you (`docs/phone.md` has the rest of what a phone needs).

**Nobody has tried this on a real iPhone yet.** The app has been made this way,
and its screens and its talk with the Mac tried in Apple's simulators of an
iPhone and an iPad. Signing it with your account and putting it on a phone is
the part that's still to be seen.

## What you need

- **An iPhone on iOS 16.4 or later.** An iPad works too, on the same.
- **Xcode 16 or later,** Apple's free app for making apps, from the App Store.
  It's a big download. Open it once, agree to its license, and let it add what
  it needs for iOS.
- **Your Apple account in Xcode:** *Settings*, *Accounts*, the plus, *Apple
  Account*. The assistant never sees your password.
- **A cable,** at least the first time.
- **Developer Mode on the phone:** *Settings*, *Privacy & Security*, *Developer
  Mode*, near the end. iOS runs an app made at home only with it on. It restarts
  the phone. It may only be listed once the phone has been plugged in to a Mac
  with Xcode.

## Free or paid

| | A free Apple account | Apple's developer program, about $99 a year |
| --- | --- | --- |
| How long the app runs | Seven days, then you put it on again | Much longer. You're told the date |
| Reminders | The phone rings them itself | The same |
| Anything unexpected, with the app closed | An alert email | It comes up on the phone, once this Mac has Apple's key (below). Until then, an alert email |
| Apple's limits | Three such apps on a phone, three devices, ten app ids in seven days. This app uses two | None you'd notice |

**What a free account loses:** Apple doesn't let its apps be pushed to. So while
the app is closed, the Mac can't make the phone ring. What it does instead:

- **Reminders ring by themselves.** The Mac hands the phone what's coming up in
  the next week, and the phone rings each one on time, even with no signal. It
  has to have heard of it first, which it does whenever the app is open. The Mac
  knows which ones the phone holds, and emails you the others.
- **It looks for news now and then.** iOS lets a closed app do that when iOS
  likes, maybe hours apart, and not at all if you swiped the app away. So
  nothing counts on it: an alert is emailed as well.
- **You hear before it runs out,** the day before, by email and in the app, and about
  anybody else's phone here too. Its settings show the date too, and so does setup's list.

An app that has run out won't open, and nothing in it is lost. Put it on again
and it's still paired.

## Alerts with the app closed, with the paid account

Apple passes them on, and wants a key that proves they're yours. You make it
once, in a browser. Setup asks for it right after the app is on the phone, and
it's in setup's list as **alerts while the app is closed**.

1. Go to developer.apple.com/account/resources/authkeys and sign in. Press the
   plus and give the key a name.
2. Tick *Apple Push Notifications service*. Under *Configure*, choose *Sandbox &
   Production*, and *Team Scoped*.
3. *Continue*, *Register*, *Download*. Leave the file in Downloads with the name
   it has, and tell setup it's there. Setup saves the key and tries it with
   Apple.

**Keep the file somewhere safe,** like your password manager. Apple lets you
download it only once, and the assistant's backups leave it out.

Then open the app once. A first push comes up on the phone, and from then on:

- **Alerts, reminders the phone doesn't ring itself, the morning recap and
  finished jobs** come up with the app closed. A tap opens the app at the one
  it's about.
- **A job that's running** has a card on the lock screen that keeps up with it
  while the app is closed.
- **Email is the backup.** What Apple doesn't take is emailed, as it was before.
  An alert about your safety, like a phone being added, is always emailed too.
  With notifications off for the app, everything is emailed.
- **With two phones on your line,** both have to be able to get them, or alerts
  are emailed as well. Take one you no longer use off the list.

**What Apple sees:** the words of each one, so they're kept short. A personal
reminder says only that there is one, a finished job only its name and how it
ended, and the recap only that it's there. The app gets the rest from your Mac.

    .venv/bin/python -m assistant.apns status     whether it works, and if not, why
    .venv/bin/python -m assistant.apns off        takes the key off this Mac

To take a key back for good, revoke it at Apple, on the same page.

## The one step

Plug the iPhone in and unlock it. Then right-click the orb, "Change how it's set
up...", and choose **Put the app on a phone**. Or in Terminal, in the assistant's
folder:

    .venv/bin/python tools/build_app.py

It looks for what it needs and says in plain words what's missing. The first
time takes several minutes. If macOS asks for your login password so that
*codesign* can use a key, type it and choose *Always Allow*, or it asks each
time.

The first time, iOS may say the developer isn't trusted. On the phone:
*Settings*, *General*, *VPN & Device Management*, your Apple account, *Trust*.
Then open the app and say yes to notifications: without that, no reminder rings.

After that it can go over Wi-Fi too, if Xcode still knows the phone and it's
unlocked nearby.

    .venv/bin/python tools/build_app.py check     what's still missing; makes nothing
    .venv/bin/python tools/build_app.py status    what was put on, and until when

**Do it again** every week with a free account, and after the assistant itself
is updated with either one: setup's list says when the app is from an older
version. If you rename the assistant, the app has the new name from the next
time on. The same goes for a wake name: the app gets it the next time it's put on
(`docs/hands-free.md`).

## When it doesn't work

| What it says | What to do |
| --- | --- |
| Xcode has more than one Apple team | Say which: `tools/build_app.py --team` and the id it shows |
| No iPhone is connected | The cable, and the phone unlocked. Tap *Trust* if it asks |
| Yours are used up (ten app ids) | Wait: Apple gives each one back after seven days |
| Three apps made with free accounts | Delete one of them from the phone |
| macOS wouldn't let Xcode use your signing key | Try again and stay at the Mac for the password |
| Apple doesn't know the push key | Make another on Apple's page, and open **alerts while the app is closed** in setup's list. Until then alerts are emailed |
| Apple didn't give the app its papers | Xcode's *Settings*, *Accounts*: a warning beside yours says why |

For anything else, all of what Xcode said is in the assistant's own folder,
in `app/xcode.log`.

## What it leaves behind

- In the assistant's own folder, `app/`: what the app was made from and with. It
  can be deleted, and is made again.
- Beside it, `app.json`: the app's id, made up once. It's in your backups,
  because an app with another id would be another app, and have to be paired
  again.
- With a paid account: Apple's push key, in the assistant's own folder, readable
  only by you. It stays at Apple until you revoke it there.
- With Apple: that id, on your account. In your login keychain: the certificate
  Xcode made to sign it.
- XcodeGen, which makes the app's project, comes from its own page at one
  version, and is checked before every use.
- On the phone: delete the app like any other.
