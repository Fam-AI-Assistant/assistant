# Making a wake name

What makes the small model that listens for "Hey" and your assistant's name, so
the iPhone app can be talked to with no button. `docs/hands-free.md` says how that
is used. The app gets the model the next time it's put on the phone.

## What it takes

- An Apple silicon Mac with 16 GB of memory, and about 16 GB of room while it
  works. Nearly all of the room comes back.
- A free LiveKit account (cloud.livekit.io), no card. In the project's Settings,
  under API keys, are the three things setup asks for.
- About an hour and a half. On a plain M4, making the voices took 11 minutes and
  the learning 74, after the first downloads.

The free allowance is about one name a month. If it runs out, nothing is billed:
it stops, keeps what it has, and goes on next month.

## How

Setup's wake name step does it, and the card beside the orb shows how far it is.
By hand, in the assistant's folder:

```
.venv/bin/python -m assistant.wake_name Juniper       what's worth knowing about a name first
.venv/bin/python tools/wake_name/train.py check       what isn't here yet
.venv/bin/python -m assistant.install_steps wake      make it, or go on with it
.venv/bin/python -m assistant.wake_name               how it came out
```

`config.yaml` has the settings, and `requirements.txt` every package at the
version and checksum it's brought at. Everything lands in the assistant's own
folder. What's sent to LiveKit is the phrase, some phrases that sound like it and
everyday sentences, to be said by its voices. No sound from your home is used.

## Picking a name

Two or three syllables, not a word people say all day, and not close to what
anybody at home is called. Setup says so if yours is one of those, and lets you go
on anyway.

## What it can be expected to do

Measured at a desk, December 2026, with "Hey Myrtle": 57 computer voices the
model had never heard, 28 of them natural ones that each said it at two speeds,
in six kinds of sound (510 tries), ten names and words close to it in those 28,
and ten hours of real people reading books aloud. The
second check was Apple's speech recognition, run on a Mac. No iPhone, no real
kitchen and nobody's real voice saying the name, so your own rooms may differ.

| | Missed, all | Missed, the 28 natural voices | Woke to a close name, quiet room | with a TV on | Woke for nothing in 10 hours of talk |
|---|---|---|---|---|---|
| The listener alone, at 0.3 | 7% | 2% | 26% | 55% | 21 times |
| The listener alone, at 0.6 | 29% | 14% | 20% | 18% | 2 times |
| Only when Apple's check hears the name too | 49% | 32% | 0% | 0% | never |
| **Together, as it's set** | **25%** | **12%** | **1%** | **17%** | **2 times** |

- **Close names:** in a quiet room Apple's check tells them apart nearly every
  time. With a TV on it often can't make out either, and then some get through.
- **Misses are mostly the TV.** The natural voices were missed 0% close up in the
  quiet, 0% from across the room, 5% in a kitchen, 7% in a loud one, 18% with a TV
  on and 43% with a loud TV.
- **Why Apple's check doesn't decide alone:** it wrote the name down only about
  half the time it was said.
- **"Myrtle" is a hard one.** Apple's check heard eight other names in the quiet
  219 times in 224, and took a close name for the right one once in 448.
- The rule was settled on this same sound, so expect a little worse. The numbers
  are in `assistant/wake_name.py` (`wakes`), to be changed in one place.

On the phone the second check is Apple's older recognizer, which works back to iOS
16, not the newer one these numbers were taken with. So the numbers in the table
may be off there, either way.

## The recipe, tried

December 23, 2026, on a plain M4 with 16 GB, with every package at the version in
`requirements.txt`:

- **"Hey Myrtle", all the way to its score,** on voices that had been made before.
  The tools came in under a minute, the noise in about 5, and the learning took
  71. In its makers' own test it caught 89 in 100, about the same as the one made
  by hand (88), and fired for nothing twice in an hour of talk (that one: once).
  A name needs 80 in 100 to be used. It took 13 GB while it worked and left 0.1.
- **A new name's voices haven't been made in one go.** "Hey Juniper" got 303 of
  about 2,800 clips before the month's free allowance was gone, since "Hey
  Myrtle" had used most of it. Nothing was billed. It stopped as it should, and
  those clips are used when it goes on.

The table above is from the one made by hand; the new one hasn't been through
that test. Neither has been tried on a real iPhone.
