# A home assistant for your own Mac

It runs on a Mac you own, with your own Claude plan. You talk to it out loud
(hold a key, talk, let go) or type to it on a page in your browser, and it
answers out loud, on that page, or both.

**This is an early build for testing, not the finished assistant.** Nobody
has yet installed it on a brand new Mac from this page alone, so expect a snag
or two. If you hit one, see "If something isn't working" below.

## What it does today

**Once setup is done:**

- Talking and typing at the Mac. It keeps the day's conversation in mind and
  starts fresh the next day.
- The orb (see "The orb" below): a small circle that floats on the Mac's screen,
  shows what the assistant is doing, shows its alerts, and opens the
  conversation beside it, where you can type. It has an icon in the menu bar
  too, and you pick its color and size.
- Family reminders, shown on the Mac's screen. A reminder goes once, and once
  more the next day if nobody opened it. Ask for an urgent one and it comes
  back every five minutes until somebody opens it, six times at most.
- A self-check you run in Terminal, and warnings on the Mac's screen when
  something needs you, like Claude's sign-in running out.

**With two keys of your own:** web search, filtered for a child. It needs
both, a Brave Search key and a Google Safe Browsing key. With only one, it
shows nothing.

**With a third, for checking pictures:** pictures, shown beside the orb when
somebody asks for some. That's a Google Cloud Vision key, and it needs the two
above as well.

**Only if you open them for the Mac during setup** (all off until you do):

- Your Gmail and Google Calendar.
- Its notes: reading them, or reading and writing them. Until you open them it
  can't see its own notes folder.
- Background jobs ("look into this and get back to me").
- Documents and a morning briefing, made when you ask and shown beside the orb.
- Asking it out loud whether it's working, saying yes to a paid search, and
  letting background jobs read the Mac's files.

**Only if you turn them on in setup:**

- The weather, for the town you name (never your address).
- The teams, news and stocks you pick, for the cards and the morning briefing.
- Alerts by email, from your own mail account to yourself, each one tried again
  until it goes. Setup sends you a test first, and they're on once you say it
  arrived. With the phone app and a paid Apple account, they can come up on your
  phone instead, through Apple.
- A morning recap: a few sentences at the time you pick, on the Mac if you
  opened the briefing there, by email if that's on, or both.
- A premium voice from ElevenLabs, on your own account with them. What it says
  goes to them to be spoken.
- Backups once a day, to a drive you plug in, to a private GitHub repository of
  yours, or both (see "Backups, and getting it back").
- Your house, if you have Home Assistant: lights, blinds, the thermostat, locks,
  garage doors and gates, cameras' switches and the alarm, by asking. You say who
  may do what, and nothing opens until you have (`RECOMMENDATIONS.md` has what we
  suggest). It can also tell you when a smoke, gas or water sensor or the house's
  alarm goes off, and say family reminders on a speaker you pick. It hasn't been
  tried on a real one yet (`docs/home-assistant.md`).
- An app for your own iPhone, made on your Mac and put on it from there: talk or
  type from anywhere, show it a photo, and see documents, pictures, the panels,
  web pages and your messages. It's off until setup's phone step, and it hasn't
  been tried on a real iPhone yet (`docs/phone.md`, `docs/iphone-app.md`).
- Talking to that app without touching the phone, by saying "Hey" and the
  assistant's name. Off until you have a name made and pick it from the phone's
  menu, and not tried with a real phone or a real voice yet
  (`docs/hands-free.md`).

**Not here yet:** phones for anyone else in the household. At the Mac everyone
talks to the same assistant, and it can't tell who's talking. Your phone, if you
add one, is the only line that's yours alone.

## Before you install: use at your own risk

**Use at your own risk.** (A plain-words summary; the `LICENSE` file
governs.) This assistant is given away free, as is, with no warranty of any
kind and no support. It runs on an AI model that can misunderstand, make
mistakes, or be steered by text it reads. You decide what it may do and how
secure it is: the settings it ships with are our recommendations, and you
can keep, loosen, tighten or remove any of them. You're responsible for what
it does on your Mac, in your accounts and in your home, including anything
it does for you, such as sending mail, changing your calendar, spending on
paid services or controlling devices like locks. To the extent the law
allows, the people who wrote and shared it aren't liable for any loss or
damage from using it. The full terms are the GNU Affero General Public
License, version 3 or later, sections 15 to 17, in the `LICENSE` file. Every
service you connect, Claude included, is used under your own account and its
own terms.

Setup shows this again and goes no further until you say "I understand".
Every rule it ships with, and why we recommend it, is in
`RECOMMENDATIONS.md`.

## What you need

- A Mac with Apple silicon (an M1 or newer), macOS 15 or later, and about
  10 GB free. We suggest 16 GB of memory; it hasn't been tried with less. The
  assistant only works while the Mac is on and awake.
- Your own paid Claude plan, with Claude Code installed and signed in
  (code.claude.com). The assistant never signs in for you. Everyone who talks
  to it shares that one plan and its limits.
- Somebody at the Mac who can type its login password, for a few minutes while
  it installs.
- Only if you download it with git: git itself. The first time you type `git`,
  macOS offers to install Apple's command line tools, which include it.
- Obsidian (free, obsidian.md), to read and change its notes yourself. If it
  isn't here, setup brings it from its makers when you say yes, checks it's
  really theirs, and opens your notes in it.

**Optional, for web search (get both or neither):**

- A Brave Search API key, from api-dashboard.search.brave.com. The assistant
  counts searches and stops shortly before 1,000 a month, so it doesn't run
  up a bill without a yes. Check how many your own Brave plan gives you free.
- A Google Safe Browsing API key, from your own Google Cloud account. Every
  result is checked with it before anything is shown.

**Optional, for pictures (it needs the two above as well):**

- A Google Cloud Vision API key, from your own Google Cloud account. Google
  looks at each picture with it before anything is shown. Google bills you if
  you use more than it gives you free, so check its price list, and set a
  budget alert there. With no key here no pictures are shown, unless you tell
  setup to show them unchecked.

## Install

Your own Claude Code can do the first two steps for you. Open it and say,
"Install the assistant from <this repository's address>, following the Install
part of its README." The third is yours alone. To do it all yourself, open
Terminal (in Applications, Utilities) and type each command.

1. **Download it** into your home folder, one of two ways. Both end with a
   folder called `assistant-app`. Keep that name: its notes go in a folder
   called `Assistant`, and a Mac treats `assistant` as the same folder. Don't
   put it in Downloads, Documents or on the Desktop, where macOS keeps
   programs out.
   - **A release,** with GitHub's own tool (`gh`, cli.github.com), if the
     project has put one up:

         gh release download -R <owner/name> -p 'assistant-app.tar.gz*'
         shasum -a 256 -c assistant-app.tar.gz.sha256
         tar -xzf assistant-app.tar.gz

     Go on only if the second line says OK.
     Don't use the "Source code" links GitHub puts beside it: a copy from those
     can't be updated.
   - **With git:** `git clone <this repository's address> assistant-app`

   A private repository needs `gh` or git signed in to the GitHub account that
   was invited.
2. **Install it.** `cd assistant-app`, then `./start.sh`. It asks nothing. It
   checks that this Mac can run it, then brings the rest in the background
   (about 3 GB, ten minutes to an hour): Python, the orb, every package, the
   speech models. Each download is checked against a checksum kept here, or, for
   Python, in the tool that brings it.

   The orb opens as soon as it's built. A card beside it shows how far the rest
   is. If it stops, the card says why, and its **Go on** button picks up from
   there. (`./start.sh status` says the same in Terminal, and `./start.sh` goes
   on.) If the Mac was restarted partway, open the orb from the Applications
   folder in your home folder and press Go on. It may say a few words in the
   Mac's own voice, since its own isn't here yet.

   **macOS asks for your Mac's login password twice** in the first few minutes,
   once for each half of the orb. The box says "codesign wants to access key
   "Assistant" in your keychain". Type it and click Allow both times, **not
   Always Allow**. Always Allow would let any program on your account make an app
   that macOS takes for the assistant, microphone and all. Nothing can tell right
   away that it was clicked: it shows only the next time the orb is built, which
   may be months later at an update, when macOS doesn't ask. If you think you
   clicked it, don't wait for that. In Keychain Access, delete the certificate
   "Assistant, made on this Mac" with its key, then run `./start.sh` again.
3. **Set it up.** Press **Set it up** on the card beside the orb. A window asks
   one question at a time, and only your own clicks and typing in it count. Close
   it any time: what's finished is kept, and it picks up from there. Later,
   right-click the orb and choose "Change how it's set up..." to change just one
   thing.

   Would you rather type? `./setup.sh` in Terminal asks the same questions. It
   won't run from Claude Code.
4. **Start it.** If you had it start when you log in, it's already running.
   If not, `./run.sh` starts it in that window (`./run.sh --no-voice` for
   typing only), and Ctrl-C stops it.

**If you're the Claude Code doing this:** before `./start.sh`, tell the person
about the two passwords in step 2, in those words, and check they're at the
Mac. It comes back in a minute or two and leaves the rest going. Look at
`./start.sh status` every few minutes until it ends with 0. If it ends with 1,
it says why. Don't run `./setup.sh`, don't click or type in setup's window, and
don't answer its questions for them: tell them to press **Set it up** on the card
beside the orb.

**What setup asks, in order:**

| Step | What it's about |
|---|---|
| Notice | The notice above; say "I understand" to go on |
| Claude | Checks Claude Code is here and signed in |
| Talk key | Which key you hold to talk (the right Option key is a good choice on a laptop), then a try: hold it, say something, and see what it heard. macOS asks its two questions here |
| This Mac | Whether this Mac stays awake, and how to set that; and whether you have Home Assistant |
| Name | What your assistant is called |
| Personality | How it talks: warm, butler, cheerful, calm, businesslike, each with an example you can hear, or a sentence of your own |
| Voice | One of three, each of which you can hear first |
| Premium voice | A voice from ElevenLabs instead, if you want one: your key, then the voices in your account, each of which you can hear. No keeps the one above |
| Household | Just you, or you and others. You're the owner. In this build the others get only what the Mac gets |
| Quiet hours | When no background job starts and it brings nothing up by itself: 9:30 PM to 7 AM, other times, or none |
| Memory | Where its notes folder goes (`Assistant`, in your home folder, unless you pick another), and Obsidian to read it in |
| Keys | The keys above, hidden as you paste them. Leave one empty to skip it |
| The Mac | Who uses this Mac, then what of yours it may open here, one item at a time. An item stays as it is, which is closed, until you pick something else |
| Mail and calendar | Only if you opened them in the step before: how to connect them, and a check that it worked |
| Choices | Clean language, asking before acting, open mic, how it treats what it reads, and whether the Mac shows how full your plan is |
| Weather | Your town or its postal code, and Fahrenheit or Celsius. None is fine |
| What to follow | Teams, news topics and stocks |
| Alert email | Your email address and an app password made just for this, then a test email that you say arrived |
| Morning recap | Whether you want one, when, and how. It's asked only when there's a way for one to reach you: the morning briefing opened at the Mac, or alert email that works |
| Looks | The orb's color and size, which it shows right away |
| Backups | A drive of yours, a private GitHub repository of yours, both or neither. The first of each is made right there, then opened or downloaded again and compared |
| Start | Whether it starts when you log in. Saying no later stops it and takes that out |
| Phone | Your iPhone, if you want it there: what it needs, what it may do, the app put on it, and the phone added. `docs/phone.md` says what it asks and why |
| Home Assistant | Only if you have it: an account there for the assistant, signing in with it on Home Assistant's own page, one light to try, where the house may be asked for, and who may do what there, one kind of thing at a time or all as we suggest. Then whether you're told when a smoke, gas or water sensor or the house's alarm goes off, a speaker in the house, and what your phone may say about where you are. It hasn't been tried on a real Home Assistant yet. `docs/home-assistant.md` says what each is and isn't |
| Wake name | Waking the iPhone app by saying "Hey" and its name. It asks only once the app is on your phone. Making the name takes about an hour and a half and a free LiveKit account. `docs/hands-free.md` says how it's used and what a locked phone may do, `tools/wake_name/README.md` how a name is made |
| Last check | What was seen to work, what hasn't been tried here, and what needs doing. Then you restart the Mac yourself, and a card beside the orb says whether it all came back. If the start step closed setup's window, the card beside the orb brings you here |

In setup's window you can also **say** your answer for the name, how it talks,
the voice, and the orb's color and size: press **Say it**. That only fills it
in, and you click to go on.

**The first time it listens,** macOS asks to let it use the microphone; click
Allow. The talk key also needs Input Monitoring (System Settings, Privacy &
Security, Input Monitoring): turn it on for the assistant, which is listed
under the orb's name. Trying the talk key in setup walks you through both, and
`./setup.sh open talk key` does it again any time. If you start the assistant
with `./run.sh`, it's Terminal that has to be allowed, and then start it again.

## Using it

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

## The orb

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

## Your mail and calendar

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

## Backups, and getting it back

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

**To get it back,** on this Mac or a new one (your own Claude Code can do this
with you). There's no button for it, so nothing can put an old copy over a good
one by accident:

1. Install it, as above, but don't set it up yet. If it's running, stop it:
   `.venv/bin/python -m assistant.main agents remove`.
2. From a drive: open the newest file in `Assistant Backups` with a double click
   and type its password. From GitHub: `gh repo clone <your name>/assistant-backup`
   in your home folder.
3. In what you opened, copy everything in `Notes` into a folder called
   `Assistant` in your home folder. Then copy its settings and records, which go
   in a folder the Finder doesn't show, in Terminal. From a drive:

       cp -R "/Volumes/Assistant backup/Settings and records/" ~/.assistant/

   From GitHub, the folder to copy from is
   `~/assistant-backup/Settings and records/`.
4. If there's a folder called `Changes to the program`, those files are ones you
   or your Claude Code changed. Leave them for last, and only put back what you
   still want.
5. Close the new files to other accounts:
   `.venv/bin/python -m assistant.system_check tighten`. Then `./setup.sh again`.
   Return keeps each answer from before. Paste your keys again, and type the
   backup password again at the backups step. The GitHub backup goes on in the
   same repository, from what's there. If your account on this Mac has
   another name than before, type `~/Assistant` at the memory step instead.

## Changing your mind

Type these in Terminal, in the `assistant-app` folder. Anywhere the assistant or
setup tells you to run `python -m ...`, type `.venv/bin/python -m ...` here.

| To do this | Type |
|---|---|
| Change what of yours the Mac may open | `.venv/bin/python -m assistant.mac_use` |
| See what's open, or close it all | the same, then `show` or `close` |
| See security alerts and clear them | the same, then `alerts` |
| Change the other choices | `.venv/bin/python -m assistant.choices` |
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

## If something isn't working

Start with the self-check. It says what needs doing, then what's fine:

    .venv/bin/python -m assistant.system_check

It lists keys you skipped and email alerts as "needs doing". That's expected
if you left them out on purpose.

| What you see | What to try |
|---|---|
| The install stopped, or seems stuck | The card beside the orb says why; press Go on. With no orb, `./start.sh status` says where, and `./start.sh` goes on from there |
| You closed the install's card | Right-click the orb; it's in the menu |
| Setup's window doesn't open, or says it stopped | Press Try again, or type `./setup.sh`: it's the same questions |
| Nothing happens when you hold the talk key | Input Monitoring, as above, then start it again. The typing page works meanwhile |
| It hears the key but not you | System Settings, Privacy & Security, Microphone |
| It says it can't reach Claude | Claude's sign-in runs out about once a month. In Terminal type `claude`, then `/login` |
| Web search finds nothing | Both keys have to be saved: `./setup.sh open keys` |
| It finds no pictures | They need all three keys: `./setup.sh open keys`. And they show only beside the orb, so it has to be open and the screen unlocked |
| It says something isn't available here | It's closed at the Mac: `.venv/bin/python -m assistant.mac_use show` |
| The test email doesn't arrive | Look in Junk. Then `./setup.sh open alert email`, which can send another or change the address |
| A backup isn't working | `.venv/bin/python -m assistant.backups` says why. Is the drive plugged in? If macOS keeps it out: System Settings, Privacy & Security, Files & Folders, Removable Volumes |
| Something didn't come back after a restart | `./setup.sh open last check` says what isn't running |
| It's back to its first voice | ElevenLabs couldn't be reached, or this month's allowance there is used up. It tries again by itself |
| It doesn't talk | It may be muted: press Unmute on the orb, or `.venv/bin/python -m assistant.orb_controls unmute` |
| The orb is gone | It was quit. Open it from the Applications folder in your home folder |
| The orb says the assistant isn't running | Run `.venv/bin/python -m assistant.main agents install` |
| "It's already running" | It started when you logged in, so there's no need for `./run.sh` |
| Anything else | Open Claude Code in the `assistant-app` folder and tell it what happened. The log is `~/.assistant/logs/assistant.log` |

**To start it again,** if it starts when you log in:

    .venv/bin/python -m assistant.main agents install

**To stop it for good,** so it doesn't start when you log in either:

    .venv/bin/python -m assistant.main agents remove

To take it off the Mac after that, first type
`.venv/bin/python -m assistant.setup_record`, which lists what was added to this
Mac and what was here before. Then delete the orb from the Applications folder in
your home folder; in Keychain Access, the certificate "Assistant, made on this
Mac", with its key; the `assistant-app` folder, which has its Python and packages
in it; and `~/.assistant`, which holds your settings, saved keys, records and the
speech models. Your notes folder is yours: keep it or delete it. So is Obsidian,
if setup brought it: it's an app of its own, in the Applications folder. Backups
stay where they are until you delete them: the `Assistant Backups` folder on your
drive, and the repository on github.com, in its settings.

## What it keeps, and where

Your voice is turned into words on the Mac, and its own voice is made there
too, unless you turned on the premium one: then whatever it says out loud goes
to ElevenLabs, under your own account there. The words themselves go to Claude,
under your own account.

The weather services are told only where the middle of your town is. The scores,
news and stock prices come from public sites, which see which teams and
stocks are asked for, and are told nothing about you. Alert emails go through your own mail
service, and nothing here reads your mail for them. If alerts come up on your
phone while the app is closed, their words go through Apple. If you turned on the
GitHub backup, its notes and settings are kept by GitHub too.

Everything it keeps about you is in `~/.assistant`, which only your Mac account can
open: settings, who's in the household, saved keys, and each line's
conversation and records. Its notes are in the folder you picked at setup.

Anything that looks like a password or key is blanked before anything said to
it is kept, shown or passed on, and a message that's nothing but a password is
blanked whole: in the conversation, on its screen and typing page, in its
logs, and in what reaches Claude. Claude Code keeps its own record of each
conversation under your account (`~/.claude`); what you say reaches it already
blanked, but what the assistant reads, such as a web page, is in that record
as it was read.

It's open source, under the GNU Affero General Public License, version 3 or
later (`LICENSE`): use it, change it and share it. A changed copy you share,
or let others use over a network, stays under that license, with its source.
Its voice at the Mac grew out of backtalk, by Jared Rhodenizer, the original
author of that part, whose notice stays on each of his files. Whose code is
whose is in `AUTHORS` and at the top of each file, and the other projects it
uses are in `THIRD-PARTY-NOTICES.md`.

## For anyone changing this repo

Every commit and every push goes through the checks in `tools/release_gate`.
They refuse private details, passwords and keys, unexpected copyright notices
and commits made under a real name or time zone. To turn them on in your own
copy, read the top of `tools/release_gate/install.py`; then commit with
`TZ=UTC git commit`.

`tools/make_release.py` makes the file people download, from a commit those checks
have passed. A release on GitHub is named `v` and the version in
`pyproject.toml`, with both files it makes attached.

The checks can't catch a description of a real family, a nickname nobody
listed, a misspelled name, or a place given only roughly. A person reads every
release for those.
