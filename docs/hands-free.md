<!--
Copyright (C) 2026 Project Maintainers
SPDX-License-Identifier: AGPL-3.0-or-later
-->
# Talking to your iPhone without touching it

Say "Hey" and the assistant's name, and the app on your iPhone listens, with the
phone on the counter and locked if you like. It's off until you've done all of
the below.

**Nobody has tried this with a real phone, a real voice or a real room yet.** The
listening was measured with computer voices at a desk
(`tools/wake_name/README.md`), and the app's half has only run in Apple's
simulator. Expect it to miss you now and then, most of all with a TV on, and to
wake once in a while when nobody meant it.

## Getting it

1. The app on your phone (`docs/phone.md`).
2. A name made for it: setup's **wake name** step. It takes a free LiveKit
   account and an hour and a half of your Mac's time.
3. **Hands-free** on the phone's menu: setup's phone step, under what the phone
   may do. It then asks what a locked phone may do.
4. The app put on the phone again, so the name is in it: setup's list, *Put the
   app on a phone*. The first time, that brings about 125 MB more.

Do 2 and 4 again if you rename the assistant.

## Using it

- **On:** open the app and press the ear beside the talk button. iOS asks to use
  the microphone, and speech recognition. Without the second it has nothing to
  check what it heard against, so it has to be much surer, and misses more. The
  phone needs a passcode.
- **Talk:** "Hey Juniper", then what you want, in one breath or after the tone.
  It sends once you've been quiet for three seconds, or five if you've been
  talking a while.
- **Go on:** for a minute after each answer you can leave the name out. The app
  says when. When it asks you something, you can just say yes or no.
- **Pause:** say "pause listening". The microphone shuts, and opens again when
  you press the ear, or *Listen* on the card on the lock screen.
- **Off:** say "stop listening", press the ear, or press the X on the card. It
  also goes off by itself after two hours with nothing said to it, and after
  seven and a half in any case, before iOS takes its card down.

The card is on the lock screen for as long as it's on, so anybody can see that
it is. The buttons on it need iOS 18. iOS also shows its own orange dot.

A call, Siri or another app can take the microphone. It goes on by itself
afterwards when iOS allows it. When it can't, a notification says it stopped.

## While the phone is locked

Anyone near it can talk to it then, so how much it does depends on a
conversation being open:

- **Open:** it does everything on the phone's menu. Switching hands-free on
  opens one, and so does saying anything to it while it's unlocked. It closes
  after ten quiet minutes.
- **Closed:** plain questions only, such as facts, spelling and sums, from
  something that has none of your notes. Anything else asks you to unlock the
  phone. What was said is held for two minutes: open the app and it's there, to
  send or cancel.

The ten minutes, what a locked phone may do, whether it answers aloud, and
whether AirPods in your ears count as unlocked are yours to say in setup's phone
step. `RECOMMENDATIONS.md` has what we suggest and why.

"Unlocked" means with this app on the screen, from the first word to the last.
If the phone locks halfway through, it counts as locked.

## What's heard, and where it goes

- The microphone is open the whole time it's on. The last six seconds are held
  in the phone's memory and written over. None of it is saved.
- What listens for the name, and Apple's check of it, both run on the phone.
- What follows the name goes to your Mac, and so does what's said in the minute
  after an answer. If that turns out to be a TV or people talking to each other,
  it's left alone and isn't in the conversation, but Claude Code's own record of
  the conversation, on this Mac, has it.
- The Mac keeps how the listening went as numbers: when it woke, nearly woke, or
  was wrong. Never a word.

It uses more battery than the rest of the app. How much hasn't been measured.

## When it doesn't work

| What it says | What to do |
| --- | --- |
| This app has nothing in it that listens for a name yet | Steps 2 and 4 above |
| What listens for the name has changed at the Mac | Put the app on the phone again |
| Set a passcode on this phone first | The iPhone's Settings, *Face ID & Passcode* |
| Hands-free stopped, because something else took the microphone | Open the app and press the ear |
| No card on the lock screen | The iPhone's Settings, the app, *Live Activities* |
