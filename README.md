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
- The orb, if you build it (see "The orb" below): a small circle that floats on
  the Mac's screen, shows what the assistant is doing, and shows its alerts.
- Family reminders, shown on the Mac's screen. A reminder goes once, and once
  more the next day if nobody opened it. Ask for an urgent one and it comes
  back every five minutes until somebody opens it, six times at most.
- A self-check you run in Terminal, and warnings on the Mac's screen when
  something needs you, like Claude's sign-in running out.

**With two keys of your own:** web search, filtered for a child. It needs
both, a Brave Search key and a Google Safe Browsing key. With only one, it
shows nothing.

**Only if you open them for the Mac during setup** (all off until you do):

- Your Gmail and Google Calendar.
- Its notes: reading them, or reading and writing them. Until you open them it
  can't see its own notes folder.
- Background jobs ("look into this and get back to me").
- Documents and a morning briefing, made when you ask. Nothing draws them on
  the screen yet, so it reads them out to you.
- Asking it out loud whether it's working, saying yes to a paid search, and
  letting background jobs read the Mac's files.

**Built, but setup can't switch them on yet:** the weather, the morning recap
(a short summary sent on its own each morning), alerts by email, and which
teams and stocks the briefing follows. See "Not in setup yet" below.

**Not here yet:** the iPhone app, the smart home, pictures,
and personal reminders. Nobody has a private line of their own, the owner
included: everyone talks to the same assistant at the Mac, and it can't tell
who's talking.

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

Setup shows this again and goes no further until you type "I understand".
Every rule it ships with, and why we recommend it, is in
`RECOMMENDATIONS.md`.

## What you need

- A Mac with Apple silicon (an M1 or newer), macOS 15 or later, and about
  10 GB free. We suggest 16 GB of memory; it hasn't been tried with less. The
  assistant only works while the Mac is on and awake.
- Your own paid Claude plan, with Claude Code installed and signed in
  (code.claude.com). The assistant never signs in for you. Everyone who talks
  to it shares that one plan and its limits.
- git, to download it and bring in updates. The first time you type `git`,
  macOS offers to install Apple's command line tools, which include it.
- Obsidian (free, obsidian.md), to read and change its notes yourself. Setup
  tells you if it's missing, but doesn't install it.

**Optional, for web search (get both or neither):**

- A Brave Search API key, from api-dashboard.search.brave.com. The assistant
  counts searches and stops shortly before 1,000 a month, so it doesn't run
  up a bill without a yes. Check how many your own Brave plan gives you free.
- A Google Safe Browsing API key, from your own Google Cloud account. Every
  result is checked with it before anything is shown.

Setup also asks for a Google Cloud Vision key, for checking pictures. Nothing
at the Mac shows pictures yet, so press Return to skip it.

## Install

Open Terminal (in Applications, Utilities) and type each command yourself.

1. **Download it.** `git clone <this repository's address> assistant-app`,
   then `cd assistant-app`. Keep that name: its notes go in a folder called
   `Assistant`, and a Mac treats `assistant` as the same folder. If you were
   invited to a private repository, git needs to be signed in to your GitHub
   account first.
2. **Install it.** `./install.sh` brings Python and every package it needs
   (about 3 GB the first time, with the speech models). It asks before
   installing uv, the tool that sets up Python. Running it again is safe.
3. **Set it up.** `./setup.sh` asks one question at a time. Type it yourself;
   it won't run from Claude Code. Stop any time: `./setup.sh` again picks up
   where it stopped, and `./setup.sh again` goes through every step with your
   answers kept.
4. **Start it.** If you had it start when you log in, it's already running.
   If not, `./run.sh` starts it in that window (`./run.sh --no-voice` for
   typing only), and Ctrl-C stops it.

**What setup asks, in order:**

| Step | What it's about |
|---|---|
| Notice | The notice above; type "I understand" to go on |
| Claude | Checks Claude Code is here and signed in |
| Name | What your assistant is called |
| Household | Just you, or you and others. You're the owner. In this build the others get only what the Mac gets |
| Personality | How it talks: warm, butler, cheerful, calm, businesslike, or a sentence of your own |
| Memory | Where its notes folder goes (`Assistant`, in your home folder, unless you pick another) |
| Keys | The keys above, hidden as you paste them. Return skips one |
| Talk key | Which key you hold to talk. The right Option key is a good choice on a laptop |
| The Mac | Who uses this Mac, then what of yours it may open here, one item at a time. Return leaves an item as it is, which is closed until you open it |
| Mail and calendar | Only if you opened them in the step before: how to connect them, and a check that it worked |
| Choices | Clean language, asking before acting, open mic, and how it treats what it reads |
| Start | Whether it starts when you log in. Saying no later stops it and takes that out |

**The first time it listens,** macOS asks to let it use the microphone; say
yes. The talk key also needs Input Monitoring (System Settings, Privacy &
Security, Input Monitoring): turn it on for Terminal if you started it with
`./run.sh`, or for the entry macOS lists for it, usually Python, if it starts
when you log in. Then start it again.

## Using it

- **Talk:** hold your talk key, speak, and let go. Pressing it while the
  assistant is talking cuts it off.
- **Type:** open http://127.0.0.1:8795/ on the same Mac while it's running.
  Answers show there, and are spoken too when the voice is on.
- **Things to try:** "Remind the family at 6:30 to feed the dog." "What
  reminders are waiting?" With both search keys: "Look up how long to boil an
  egg." With background jobs open: "Look into gutter guards and get back to
  me."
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

"Go deep" and an effort level last for that day's conversation, or until the
assistant is started again. They use your plan faster, so at the Mac they work
only if you told setup that nobody else uses it. The usage report is yours too:
the Mac says it only if you turn on `show_usage`. To do that, open Claude Code
in the `assistant-app` folder and ask it, "Turn on show_usage in this
assistant's settings, using the change function in `assistant/config.py`."
Anyone at the Mac can hear it then.

## The orb

Setup doesn't build it yet, so for now it's two lines in Terminal, in the
`assistant-app` folder:

    .venv/bin/python -m assistant.orb_build
    .venv/bin/python -m assistant.main agents install

The first puts it together on your Mac (it downloads about 120 MB). macOS asks
for your Mac's login password twice, to sign it: click Allow, not Always Allow.
The second starts it, and starts it again each time you log in, with the
assistant. If you use `./run.sh` instead, stop that first, with Ctrl-C.

From then on macOS asks for the microphone and Input Monitoring in the
assistant's own name, instead of Terminal's or Python's. Say yes to those again,
once, then run the second line again. The first start after a build can take
twenty seconds.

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
- **Quit it** by right-clicking it. The assistant keeps running, and the orb is
  back at the next login. To open it sooner, it's in the Applications folder in
  your home folder, under your assistant's name.

After an update or a new name for your assistant, type both lines again. Don't
put the orb in the Trash by itself: the assistant starts through it. To do
without it, run `.venv/bin/python -m assistant.main agents remove`, put it in
the Trash, then run the second line above. It asks for the microphone and Input
Monitoring once more after that.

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

## Changing your mind

Type these in Terminal, in the `assistant-app` folder. Anywhere the assistant or
setup tells you to run `python -m ...`, type `.venv/bin/python -m ...` here.

| To do this | Type |
|---|---|
| Change what of yours the Mac may open | `.venv/bin/python -m assistant.mac_use` |
| See what's open, or close it all | the same, then `show` or `close` |
| See security alerts and clear them | the same, then `alerts` |
| Change the other choices | `.venv/bin/python -m assistant.choices` |
| Add a key, or change anything else in setup | `./setup.sh again` |
| Bring in a new release | `./update.sh` (it stops, rather than write over a change you made) |

Adding or removing someone in the household closes everything of yours at the
Mac until you answer that step again.

Every other rule is written down in `RECOMMENDATIONS.md`, with why we
recommend it and what turning it off risks. Your own Claude Code can change
any of them: it's your code.

## Not in setup yet

- **Teams, stocks and news for the briefing:** the first line here finds a
  team's id, and the rest say what to follow (a comma between several):

      .venv/bin/python -m assistant.dashboards find nfl bears
      .venv/bin/python -m assistant.dashboards follow teams nfl:3
      .venv/bin/python -m assistant.dashboards follow tickers AAPL,MSFT
      .venv/bin/python -m assistant.dashboards follow topics top,tech

- **The weather and the morning recap:** open Claude Code in the
  `assistant-app` folder and ask it, for example, "Set the weather in this assistant's
  settings to my town, using the change function in `assistant/config.py`" or
  "Turn on the morning recap in the settings, the same way." The recap shows
  up at the Mac only if you've opened the morning briefing there.
- **Alerts by email:** leave these until setup asks for them. There's no safe
  way to type in the email password yet. Until then the self-check says email
  alerts aren't set up, and alerts show only on the Mac.

## If something isn't working

Start with the self-check. It says what needs doing, then what's fine:

    .venv/bin/python -m assistant.system_check

It lists keys you skipped and email alerts as "needs doing". That's expected
if you left them out on purpose.

| What you see | What to try |
|---|---|
| Nothing happens when you hold the talk key | Input Monitoring, as above, then start it again. The typing page works meanwhile |
| It hears the key but not you | System Settings, Privacy & Security, Microphone |
| It says it can't reach Claude | Claude's sign-in runs out about once a month. In Terminal type `claude`, then `/login` |
| Web search finds nothing | Both keys have to be saved: `./setup.sh again` |
| It says something isn't available here | It's closed at the Mac: `.venv/bin/python -m assistant.mac_use show` |
| It doesn't talk | It may be muted: press Unmute on the orb, or `.venv/bin/python -m assistant.orb_controls unmute` |
| The orb is gone | It was quit. Open it from the Applications folder in your home folder |
| The orb says the assistant isn't running | Run `.venv/bin/python -m assistant.main agents install` |
| "It's already running" | It started when you logged in, so there's no need for `./run.sh` |
| Anything else | Open Claude Code in the `assistant-app` folder and tell it what happened. The log is `~/.assistant/logs/assistant.log` |

**To start it again,** if it starts when you log in:

    .venv/bin/python -m assistant.main agents install

**To stop it for good,** so it doesn't start when you log in either:

    .venv/bin/python -m assistant.main agents remove

To take it off the Mac after that, delete the `assistant-app` folder and
`~/.assistant`, which holds your settings, saved keys and its records. If you
built the orb, also delete it from the Applications folder in your home folder,
and in Keychain Access delete the certificate "Assistant, made on this Mac",
with its key. Your notes folder is yours: keep it or delete it.

## What it keeps, and where

Your voice is turned into words on the Mac, and its own voice is made there
too. The words themselves go to Claude, under your own account.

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

The checks can't catch a description of a real family, a nickname nobody
listed, a misspelled name, or a place given only roughly. A person reads every
release for those.
