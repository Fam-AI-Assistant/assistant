<!--
Copyright (C) 2026 Project Maintainers
SPDX-License-Identifier: AGPL-3.0-or-later
-->
# The guide

How to live with the assistant once you've decided to have it: what to get ready,
the first half hour, using it, changing it, keeping it well, and taking it off
again. Each part ends with something to check, so you know it worked before you go
on.

**These are suggestions, not rules.** It's your Mac and your code. Where a choice
has a risk, it's said once, and then it's yours.

**No person has followed this guide from the first line to the last yet.** The Claude
Code that helped write it went through installing, setup, changing answers, repair,
updating, getting it back and taking it off, on a new virtual Mac, with a stand-in
answering for Claude. [Tested versions](tested-versions.md) says what that covered and
what it couldn't.

1. [Before you install](#1-before-you-install)
2. [Putting it on the Mac](#2-putting-it-on-the-mac)
3. [The first half hour](#3-the-first-half-hour)
4. [Using it](#4-using-it)
5. [The orb](#5-the-orb)
6. [Your mail and calendar](#6-your-mail-and-calendar)
7. [Your phone, your house, and talking hands-free](#7-your-phone-your-house-and-talking-hands-free)
8. [The rest of the household](#8-the-rest-of-the-household)
9. [Changing your mind](#9-changing-your-mind)
10. [Backups, and getting it back](#10-backups-and-getting-it-back)
11. [Keeping it well](#11-keeping-it-well)
12. [Taking it off the Mac](#12-taking-it-off-the-mac)
13. [When something breaks](#13-when-something-breaks)

Every command here is typed in Terminal (in Applications, Utilities), in the
assistant's folder. If you kept the name from the install, get there with
`cd ~/assistant-app`.

## 1. Before you install

**Pick the Mac.** It works only while its Mac is on and awake, so a Mac that sits
on a desk is a better home for it than a laptop that gets closed. `README.md`,
"What you need", has the rest.

**Keep it awake.** Setup looks at this and says where the switch is. It's the one
setting everything else leans on: a sleeping Mac sends no reminder.

**Decide what happens after a power cut.** Two Mac settings pull against each
other here, and only you can say which matters more:

| | FileVault on | FileVault off, and the Mac logs in by itself |
|---|---|---|
| After a power cut | The Mac waits at its password. The assistant is off until somebody types it | It comes back alone |
| If somebody takes the Mac | They can't read what's on it | They can, the assistant's notes and saved keys too |

We'd keep FileVault on unless you're often away and count on the assistant while
you are. FileVault is in System Settings, Privacy & Security. Logging in by itself
is in Users & Groups, and macOS offers it only with FileVault off. On a desktop
Mac, "Start up automatically after a power failure" is in Energy.

**Lock the screen when you walk away.** Anybody at your unlocked Mac has your
notes, your files and your Claude Code, whatever the assistant itself would refuse
them. How soon it locks is in System Settings, Lock Screen.

**Know what costs money.** The assistant is free. What it uses may not be:

| What | Do you need it? | What it costs |
|---|---|---|
| A paid Claude plan | Yes | Anthropic's price. Everybody who talks to it shares that one plan and its limits. We haven't measured how far the smallest one goes. Lots of background jobs, or building new things with Claude Code, use the most |
| Search, page checking and picture keys | No | Free up to a point, then by use |
| Obsidian | Setup brings it | Free |
| Tailscale, for your phone | Only with the phone | Free for personal use |
| Apple's developer program, for your phone | No | About $99 a year. `docs/iphone-app.md`, "Free or paid", says what you get for it |
| A premium voice | No | ElevenLabs' price |
| A TomTom key, for traffic, and another for the globe | No | Free, up to far more than a home asks |

[What you can add, and what each thing costs](features.md) has the prices, and what each
one needs.

**Have a password manager.** Every key you give the assistant belongs in there
too, since none of its backups has them.

**Somebody who wants an assistant of their own,** with their own plan, installs
their own on their own Mac. The two share nothing: no reminders, lists or memory.

**Check:** the Mac is on macOS 15 or later (Apple menu, About This Mac), and in
Terminal, `claude` opens Claude Code signed in as you. The first time in a folder
it asks whether you trust it. Pick yes: "No, exit" may be the one that's marked.

## 2. Putting it on the Mac

The steps are in `README.md`, "Install", and only there, so there's one place to
follow. In short: your Claude Code can download it and start it, you type the
Mac's password twice, and then you answer setup's questions yourself. Read the
notice above those steps first.

You don't have to answer everything on the first day. Take what setup suggests,
leave the keys, the phone and the house for later, and come back for one thing at
a time (part 9).

If it stops, it goes on from where it was: press **Go on** on the card, or type
`./start.sh`. Doing it again is safe.

**Check:** setup's last step says what it saw working and what it hasn't tried.
Restart the Mac when it asks. A card beside the orb then says whether everything
came back.

## 3. The first half hour

Three small things, each of which proves a bigger one.

1. **It hears you, and you hear it.** Hold the talk key, say "Hello, what can you
   do?", and let go. *If not:* `TROUBLESHOOTING.md`, "Talking and listening".
2. **It tells you things by itself.** Say "Remind the family in three minutes to
   stretch." Three minutes later it's on the screen. Most of what it does for you
   rests on that.
3. **It knows something of yours.** If you opened your calendar at the Mac: "What's
   on my calendar tomorrow?" Look at the calendar yourself and see that it's right.

If you turned on alert email, try that too. This sends one alert every way it can
reach you, and says how each one went:

    .venv/bin/python -m assistant.system_check test-alert

**Check:** the reminder came up, and the self-check has nothing under "Needs doing"
but things you left out on purpose:

    .venv/bin/python -m assistant.system_check

## 4. Using it

- **Talk:** hold your talk key, speak, and let go. Pressing it while the
  assistant is talking cuts it off.
- **Type:** press **Chat** on the orb, or open http://127.0.0.1:8795/ on the
  same Mac while it's running. Answers show there, and are spoken too when the
  voice is on.
- **Things to try:** "Remind the family at 6:30 to feed the dog." "What
  reminders are waiting?" With both search keys: "Look up how long to boil an
  egg." With the picture key too: "Show me some pictures of red pandas."
  With background jobs open: "Look into gutter guards and get back to me."
- **When it asks a question** before doing something, the next thing said at
  the Mac is the answer, whoever says it. Anything but a yes is a no.

### Phrases it does on the spot

Say or type one of these by itself and the program does it right away. In the
middle of a longer sentence they're just words.

| Say | What happens |
|---|---|
| "Clear the session" | It forgets the conversation so far and starts fresh. The record on your Mac is kept, and so are reminders and work in the background |
| "Compact the session" | It sums the conversation up, so answers come quicker. It can take a minute or two |
| "Go deep" | It uses the model for harder work, which is slower and uses more of your plan |
| "Go fast" | Back to the everyday model |
| "Set effort to high" | How hard it thinks: low, medium, high or max. "Set effort to normal" undoes it |
| "Usage report" | How full your plan's five-hour window and week are |
| "Say that again", "Mute yourself", "Unmute yourself", "Stop talking" | The same as the orb's buttons |
| "Show the conversation", "Hide the conversation" | Opens or closes that panel beside the orb |
| "Show the pictures", "Show the plan meters" | Brings back the last pictures, for a day, or opens the plan's meters if you turned those on |
| "Make the orb green" | Or lime, teal, blue, violet or pink. "Bigger", "smaller", "more see-through", "less see-through", "faster" and "slower" work the same way |
| "Put the orb back to normal" | Its usual color, size and speed, and not see-through |
| "Change how you look" | Opens sliders for all of that beside the orb |
| "Close that", "Make that bigger", "Make that smaller", "Move that to the other screen", "Put that back beside the orb" | Does it to the panel you used last. With no panel up, they're just words |

"Go deep" and an effort level last for that day's conversation, or until the
assistant is started again. They use your plan faster, so at the Mac they work
only if you told setup that nobody else uses it. The usage report is yours too:
the Mac says it only if you turn on "Plan usage at the Mac", one of setup's
choices (`./setup.sh open plan usage`). Anyone at the Mac can hear it then, and
see it in the plan meters.

At the Mac it doesn't wake to its name: it's the talk key, the orb or the typing
page, or open mic if you turned that on, which hears everything. "Hey" and its name is
for the phone app only.

**Check:** say "say that again", by itself. It repeats its last answer at once.

## 5. The orb

`./start.sh` builds it, and it opens with the assistant when you log in, if you
said yes to that in setup. It's called Assistant until the end of setup, which
gives it your assistant's own name. That builds it again, so macOS asks for the
login password twice more: Allow, not Always Allow. The first start after a build
can take twenty seconds.

If you didn't have your password handy, or picked another name later, a card
beside the orb offers to change it: press **Change it**. In Terminal, in the
`assistant-app` folder, that's `.venv/bin/python -m assistant.install_steps rename`.

- **Talk:** hold the orb, speak, let go. The talk key still works too.
- **Move it:** drag it. It goes back to where you left it.
- **Buttons,** when the pointer is near: Stop ends what it's doing or saying.
  Replay says the last thing again. Mute keeps it quiet, through a restart too,
  until you press Unmute. Its answers still show on the typing page, and news
  of a finished background job waits until the sound is back.
- **Alerts** show on a card beside it until you close them, for a day at most
  (and twenty at once).
  When the orb isn't open, or the screen is locked, you get the Mac's own
  notification instead, and the card is there when you're back. Closing a
  security alert doesn't clear it from your list.
- **The conversation** opens beside it when you press Chat, or from its
  right-click menu: the last thirty lines said, what it's doing, and a box to
  type in. Press Reply under a line to answer that one.
- **Documents,** if you opened them for the Mac in setup, go up beside it when
  you ask for one, the morning briefing too. The scores, prices and weather on
  one keep up to date while it's there. Reply about it in the box underneath.
  Close it and it's still saved: ask for it again. One nobody closes comes down
  after a day.
- **Pictures** you ask for go up beside it, all together. Click one to see it
  bigger and where it came from. The assistant fetches and checks them, and the
  orb never goes to a website for one. It can't see them itself: it knows only
  their titles. Reply about one in the box underneath. After a day they come
  down, and can't be brought back.
- **The menu bar** has an icon for it, with how many jobs it's working on beside
  a gear, and how many messages nobody has read beside an envelope. Only
  numbers show there. Click it for the same menu as the orb's, wherever the orb
  is.
- **Plan meters,** if you turned on "Plan usage at the Mac" in setup: how full
  your plan's five-hour window and week are, and when each starts over. They're
  in the menu, and anyone at the Mac can see them.
- **How it looks:** "How the orb looks..." in the menu opens a slider each for
  its color, its size, how see-through it is and how fast it moves. The orb
  changes as you slide. "Put it back" undoes what you did since you opened it,
  and "The usual look" is how it came. Amber always means it's thinking and red
  is always an alert, so you can't pick those, and an alert is never
  see-through.
- **Moving a panel:** drag it by its top, and size it by its bottom corner. It
  stays where you put it, until you say "put that back beside the orb". Copy
  takes the words you picked, or all of them. If what you typed didn't reach the
  assistant, the panel says so and keeps your words.
- **Setup** is in its right-click menu: "Set it up..." until you've been all the
  way through, then "Change how it's set up...". While that window is open you can
  ask the assistant what a question means, once it's running. It can't answer one
  for you, see what you typed, or say how something is set now. If what you
  changed starts the orb again, a card says how it went.
- **Quit it** by right-clicking it. The assistant keeps running, and the orb is
  back at the next login. To open it sooner, it's in the Applications folder in
  your home folder, under your assistant's name.

Don't put the orb in the Trash by itself: the assistant starts through it. To do
without it, run `.venv/bin/python -m assistant.main agents remove`, put it in the
Trash, then run the same line with `install` instead of `remove`. It asks for the
microphone and Input Monitoring once more after that.

**Check:** press Chat on the orb. The conversation opens beside it.

## 6. Your mail and calendar

They stay closed unless you open them for the Mac in setup, and then they
work only as far as you chose: reading, or reading and sending or changing.
The assistant never signs in to Google and keeps no Google password. Your
Gmail and Google Calendar come through your own Claude account: in a web
browser, sign in at claude.ai with the same account Claude Code uses on this
Mac, open Settings, then Connectors, and connect Gmail and Google Calendar,
signing in with your own Google account when Google asks.
`.venv/bin/python -m assistant.connections` checks they came through, any time
(it reads nothing from them).

On a Mac others use, we recommend keeping them closed, since anyone in the
room could ask for them; it's your call. Sending mail or changing an event
asks first, unless you turned off asking before acting. What's in an email or
an invitation is treated as somebody else's words, never as something to do.
Your Claude account's other connectors stay closed at the Mac.

It's your mail and calendar only. This version has no way to connect another
adult's own. You can let somebody else ask for yours on their phone, but we'd leave
that closed.

**Check:** `.venv/bin/python -m assistant.connections` says each one you opened is
connected.

## 7. Your phone, your house, and talking hands-free

Each of these has a page of its own, and each is off until you go through its step
in setup. None has been tried on the real thing yet: no real iPhone, no real Home
Assistant. Take one at a time, and get each working before the next.

| In this order | Read | Then |
|---|---|---|
| Your iPhone | [Your iPhone](phone.md), then [putting the app on it](iphone-app.md) | `./setup.sh open phone` |
| Your house | [Your house, through Home Assistant](home-assistant.md) | `./setup.sh open home assistant` |
| "Hey" and its name | [Talking to your iPhone without touching it](hands-free.md). It needs the phone first | `./setup.sh open wake name` |

**Everything else you can add** is on one page, with what each thing costs, needs and
sends out, and where it's switched off again:
[What you can add, and what each thing costs](features.md).

**A picture of your own floors,** with the lights that are on glowing in it, is something
you make yourself in Home Assistant with your own Claude Code:
[Build your own floor plan](floor-plan.md). Nothing in setup switches it on.

**Check:** for the phone, turn its Wi-Fi off and ask it something. For the house,
work each lock and door once while you're standing beside it.

## 8. The rest of the household

At the Mac everybody talks to the same assistant, and it can't tell who's talking.
So what you open there, you open to whoever is in the room. A phone is different: it's
one person's own line. The others here can have the app on theirs, with only what you say
it may have.

**Setup asks what each person may have,** one at a time, and `./setup.sh open each
person` changes it. [The people you live with](household.md) says what each answer
means, what to know before a child has a phone here, and what happens when somebody
leaves. It ends with a page to hand to them.

- **You're the owner.** Only you change how it's set up, at the keyboard.
- **Children can use the Mac.** What the Mac may do is your answer. As it comes,
  its searches are filtered for a child and its language is clean. No filter
  catches everything. The filter, how many searches a day, how long they're
  written down, scary pictures and the shared lists are asked with the rest about
  the Mac.
- **Tell people it's there,** guests too: that it keeps what's said to it, on this
  Mac, for 90 days, and that the words go to Claude.

**Check:** `.venv/bin/python -m assistant.mac_use show` says what's open at the Mac
to anybody who walks up to it. Read it as if you were a visitor. If somebody else has a
phone here, `.venv/bin/python -m assistant.phone_pair list` says whose each one is.

## 9. Changing your mind

Type these in Terminal, in the `assistant-app` folder (`cd ~/assistant-app` gets
you there). So is anything the assistant or setup tells you to run that starts
with `.venv/bin/python`.

| To do this | Type |
|---|---|
| Change what of yours the Mac may open | `.venv/bin/python -m assistant.mac_use` |
| See what's open, or close it all | the same, then `show` or `close` |
| See security alerts and clear them | the same, then `alerts` |
| Change the other choices | `.venv/bin/python -m assistant.choices` |
| Say what somebody else here may have | `./setup.sh open each person` |
| Take somebody off, or change what they are | `./setup.sh open take somebody off`, `./setup.sh open change somebody` |
| Change one thing from setup: its name, its voice, quiet hours, a key, the talk key, your teams, the morning recap, the orb's color and size, the backups, one item at the Mac, one choice | `./setup.sh open`. It lists them with how each is set now, and asks which. (Or in its window: right-click the orb, "Change how it's set up...") |
| The same, when you know its name | `./setup.sh open talk key` |
| Go through all of setup again | `./setup.sh again` |
| Bring in a new release | `./update.sh`, however you downloaded it. It stops, rather than write over a file you changed. If it's cut off, run it again. When the orb has changed too, macOS asks for the login password twice again |

Opened by itself, a thing asks only its own questions. Return keeps it as it
is. If the assistant has to start again for the change to take hold, setup does
that at a quiet moment.

Adding or removing someone in the household closes everything of yours at the
Mac until you answer that step again, so setup asks it right after.

Every other rule is written down in `RECOMMENDATIONS.md`, with why we
recommend it and what turning it off risks. Your own Claude Code can change
any of them: it's your code.

**Check:** `./setup.sh open` lists every one with how it's set now. Press Return to leave it all as it is.

## 10. Backups, and getting it back

Both are off until you turn them on in setup (`./setup.sh open backups`).

- **A drive.** One locked file a day in a folder called `Assistant Backups`:
  its notes, settings, records, and any change you made to the program. You pick
  the password. Put it in your password manager, since nobody can reset it. It
  keeps two weeks of them, then one a month for a year. A Time Machine drive
  won't do: macOS keeps those to itself.
- **A private GitHub repository.** Its notes and settings as plain text, with
  the earlier versions. Conversations, reminders, pictures and PDFs stay home.
  Each file is looked through for passwords first, and one that seems to have
  one stays home too. No check like that catches everything, and GitHub could
  read what's there. It needs GitHub's own tool, `gh`, signed in to your account.

They're made once a day, from 3 in the morning on, whenever the Mac is awake. If
three days go by without a good one, you hear about it.
`.venv/bin/python -m assistant.backups` says how the last ones went, and the same
with `now` makes them right away.

**Your saved keys aren't in either one.** Keep those in your password manager.

**Only a note or two missing?** Open the newest backup and copy those back. The rest
of this is for when all of it is gone or broken.

**To get all of it back,** on this Mac or a new one (your own Claude Code can do this
with you). There's no button for it, so nothing can put an old copy over a good
one by accident:

1. If the assistant isn't on this Mac, install it (`README.md`, "Install"), but don't
   set it up yet.
2. Stop it: `.venv/bin/python -m assistant.main agents remove`. If you started it with
   `./run.sh`, press Ctrl-C in that window too.
3. **If this Mac had it before, put what's there aside first.** The backup may be
   older, and copying it in writes over what's newer. In the Finder, give the notes
   folder another name, like `Assistant before`. Then in Terminal:

       cp -Rp ~/.assistant ~/.assistant-before

   That copy has your saved keys in it. Delete it once everything is back and right.
4. From a drive: open the newest file in `Assistant Backups` with a double click
   and type its password. From GitHub, in your home folder:
   `gh repo clone <your name>/assistant-backup`, with your repository's own name if
   you picked another.
5. In what you opened, copy everything in `Notes` into a folder called
   `Assistant` in your home folder. Then copy its settings and records, which go
   in a folder the Finder doesn't show, in Terminal. From a drive:

       cp -R "/Volumes/Assistant backup/Settings and records/" ~/.assistant/

   From GitHub:

       cp -R ~/"assistant-backup/Settings and records/" ~/.assistant/

6. If there's a folder called `Changes to the program`, those files are ones you
   or your Claude Code changed. Leave them for last, and only put back what you
   still want.
7. Close the new files to other accounts:
   `.venv/bin/python -m assistant.system_check tighten`. Then `./setup.sh again`.
   Return keeps each answer from before, but for one: at the memory step, type
   `~/Assistant`, where you just put the notes. If you had them somewhere else, Return
   would start an empty folder there. Paste your keys again, and type the
   backup password again at the backups step. If you had Home Assistant, sign in
   again at its step: your answers about who may do what came back with the rest.
   The GitHub backup goes on in the same repository, from what's there.

**Moving to a new Mac** is the same thing, with a step before and a step after.

- **Before,** on the old one: say no in setup's phone step if you use the phone, and
  wait a minute. Make a last backup (`.venv/bin/python -m assistant.backups now`).
  Then stop it, as in step 2. Two running at once would each send your reminders.
- **After,** on the new one: sign in again to everything, which is Claude, GitHub,
  Home Assistant and Tailscale. Then add the phone again. Once it all works, take the
  assistant off the old Mac (part 12): your keys and notes are still on it.

**Check, once now and every few months:** open the newest backup and look for a
note you wrote this week. The assistant opens each one itself and compares it, so
what you're really trying is you: do you still have the password? Look only. Never
copy an old backup over the assistant while it's working.

## 11. Keeping it well

It looks after itself most of the time, and tells you when it can't. This is what
comes back around:

| How often | What | How you hear |
|---|---|---|
| About every four weeks | Claude's sign-in ends, and the assistant stops answering until you sign in again: in Terminal, `claude`, then `/login` | Three days ahead, and again the day before |
| Every week, with a free Apple account | The phone app runs out. Put it on again | The day before |
| After a big macOS update | Run the self-check. If something stopped, look first at what macOS lets it do: System Settings, Privacy & Security | You don't, so do it yourself |
| When there's a new release | `./update.sh`. Nothing looks for one by itself, and nobody promises there will be any | You don't |
| When one comes | Read the security alerts and clear them: `.venv/bin/python -m assistant.mac_use alerts` | Every way it reaches you |

**Before an update, or before you change the program,** make a backup:
`.venv/bin/python -m assistant.backups now`. If you or your Claude Code changed any
of its files, `./update.sh` stops rather than write over them. Then open Claude
Code in the assistant's folder and say, "Bring in the new release and keep my
changes." `CLAUDE.md` there tells it how.

**What the backups don't cover:** your saved keys, the phone's pairing, and Home
Assistant, which makes backups of its own (in its own settings).

**Check:** once a month, the self-check. It takes a minute.

## 12. Taking it off the Mac

There's no button for it, so nothing goes by accident. Your own Claude Code can do
most of this with you: open it in the assistant's folder and say, "Take the
assistant off this Mac." It should show you the list and wait for your yes.

**Just want it to stop?** `.venv/bin/python -m assistant.main agents remove` stops it,
and it doesn't start when you log in either. If you start it yourself with
`./run.sh`, press Ctrl-C in that window instead. Everything stays where it is.
`.venv/bin/python -m assistant.main agents install` brings it back, and has it start
when you log in.

**To take all of it off,** go in this order. The first steps need the program, so
delete nothing before step 6.

1. **See what's there.** `.venv/bin/python -m assistant.setup_record` lists what was
   added to this Mac, and what was here before and should stay. Keep a copy: the
   list goes with the rest. If you got the assistant back from another Mac's backup,
   the list came from there, so look for yourself at what it says was here before.
2. **Keep what you want.** Your notes are ordinary files, and stay unless you delete
   them. For the rest, make a last backup.
3. **Your phone,** if you had it on: `./setup.sh open phone`, and say no. Wait a
   minute, so that what Tailscale carries for it comes down. The assistant does that
   itself, so it has to be running: start it first if you'd stopped it. Then delete the app
   from the phone. The same goes for anybody else's phone here: they delete the app,
   and you stop sharing this Mac with them at Tailscale. If you made a push key with Apple, revoke it there
   (`docs/iphone-app.md`, "Alerts with the app closed, with the paid account").
4. **Home Assistant,** if you connected it: `./setup.sh open disconnect home
   assistant`. Then, in Home Assistant, delete the account you made for the
   assistant.
5. **Stop it:** `.venv/bin/python -m assistant.main agents remove`. If you started it
   with `./run.sh`, press Ctrl-C in that window too.
6. **The orb:** put it in the Trash. It's in the Applications folder in your home
   folder, under your assistant's name.
7. **The certificate:** in Keychain Access, delete "Assistant, made on this Mac",
   with its key.
8. **Its settings, saved keys, records and speech models:** the folder `.assistant`
   in your home folder. The Finder doesn't show it: choose Go, Go to Folder, and
   type `~/.assistant`. This can't be undone, except from a backup, and no backup
   has the keys.
9. **The program:** the `assistant-app` folder. Its Python and packages are in it.
10. **In your notes folder,** if you keep it: `.claude/settings.json` has the
    assistant's checks for Claude Code, which only give errors once the program is
    gone. The Finder doesn't show it: Go, Go to Folder, and your notes folder with
    `/.claude` after it, like `~/Assistant/.claude`. Delete that file, unless you put settings of your own in it. Then take
    out only the parts that say `assistant.hooks`. `CLAUDE.md` there still tells
    Claude Code it's your assistant, so delete that too if you don't want it to.

**What's left, and yours to decide:**

- **Your notes,** and **Obsidian,** if setup brought it. It's an app of its own.
- **Backups:** the `Assistant Backups` folder on your drive, and the repository on
  github.com, in its settings.
- **Claude Code's own record** of the conversations, in `~/.claude/projects`. Each
  folder there is named after the place a conversation ran. Your other work with
  Claude Code is there too, so look before you delete anything.
- **The keys, at the companies that gave them to you.** Deleting them here doesn't
  switch them off there. Do that on each one's own page: Brave, Google, ElevenLabs,
  LiveKit, TomTom (one for traffic, one for the globe). Delete the app password for the alert email at your mail service.
- **Gmail and Google Calendar,** at claude.ai, under Settings, Connectors.
- **What macOS remembers.** The assistant's name can stay in the lists under
  Privacy & Security. In the Library folder of your home folder there's a small
  settings file, `Preferences/local.assistant.orb.plist`, and an empty folder,
  `Logs/Assistant`. With the app gone they do nothing, and you can delete both.
- **God's Eye View,** if you put it here for the globe: the folder `gods-eye-view` in your
  home folder, with any keys you gave it. And Node, if you got it only for that.
- **Tailscale and Xcode,** if you got them only for this.

**Check:** restart the Mac. There's no orb, nothing of its in the menu bar, and
http://127.0.0.1:8795/ doesn't open.

## 13. When something breaks

`TROUBLESHOOTING.md` goes by what you see. When it isn't in there, open Claude Code
in the assistant's folder and say what happened, in your own words. There's no help
line, and nobody else can get into your Mac. Your Claude Code has what it needs:
the program, its log, and `CLAUDE.md`, which tells it how to go about it.
