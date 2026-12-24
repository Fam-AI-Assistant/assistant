# A family AI assistant on your own Mac

It runs on a Mac you own, with your own Claude plan. You talk to it out loud
(hold a key, talk, let go) or type to it on a page in your browser, and it
answers out loud, on that page, or both.

**This version is based on the one I use, but it hasn't been tested in the real
world.** It has passed its automatic tests, and it has been installed, set up,
updated and restored twice on a virtual Mac, with stand-ins answering for Claude,
GitHub and Home Assistant. No person has yet installed it from this page, talked
to it out loud, or used it with real accounts, a real iPhone or a real house.
Expect a snag or two.

## What we aim for, and how far it is

These five are what this project aims for. They're goals, not promises. Under
each is where it stands, as of 2026-12-23.

1. **Installation: a reasonable way to a working assistant, using your own Claude
   Code.** *Not shown yet.* The steps below worked both times on the virtual Mac.
   Nobody has followed them on a Mac they use, or with Claude signed in.
2. **Privacy and security: no critical weakness we know of, and nothing personal
   from the author's own household.** *As far as we've looked.* The Python
   packages and the tool that installs them were looked up in a public list of
   known weaknesses (osv.dev). None is listed as critical. Two lesser ones are
   listed for setuptools, which the install uses to put one package together.
   That list doesn't cover the orb's Electron, and no outside security expert has
   examined the program itself. Every commit is checked for private details, but
   that check can't catch everything (the end of this page says what).
3. **What it does: the main features on this page work, and their limits are
   written down.** *Not shown yet.* Each has automatic tests, and many worked by
   typing on the virtual Mac. Talking, Claude's own answers, mail and calendar,
   web search, the iPhone app and a real house haven't been tried for real.
4. **Instructions: enough for you and your Claude Code to sort out trouble on your
   own.** *Written, not proven.* There's a [guide](docs/guide.md), a
   [troubleshooting page](TROUBLESHOOTING.md) and a [page for your Claude
   Code](CLAUDE.md). No owner has had to rely on them yet.
5. **Help: we try to fix an install that fails badly or a critical fault, when we
   can.** That's goodwill, not a service. Nobody is on call, nothing is promised,
   and it can stop at any time. So plan on the "no support" in the notice below.

## Known limits

- **Untried parts.** [Tested versions](docs/tested-versions.md) lists what has
  been tried and on what, and everything that never has been for real.
- **One kind of Mac.** Apple silicon only, and it works only while that Mac is on
  and awake. macOS 15 and less than 16 GB of memory haven't been tried.
- **It understands English only.**
- **At the Mac it can't tell who's talking.** Anybody in the room can use what
  you've opened there. A line that's one person's alone is the one on their phone.
- **Everyone shares your one Claude plan.** When it's used up, the assistant waits
  until the plan starts over. Claude's sign-in also runs out about once a month,
  and you sign in again.
- **It can get things wrong,** and text it reads, like a web page or an email, can
  try to steer it. There are guards, and none is perfect.
- **Only your own mail and calendar.** Another adult's can't be connected.
- **Pictures can cost money.** Nothing here counts Google's picture checks or
  stops at the free ones, so set a budget alert there.
- **The iPhone app on a free Apple account stops after seven days** unless you put
  it on again. While it's closed, reminders still ring, but alerts come by email.
- **Hands-free misses.** At a desk, with computer voices, about one try in four
  wasn't heard. It can also wake when nobody meant it.
- **The globe works with one version** of a program that isn't ours, God's Eye View. If
  that one can't be had any more, or the free sources behind it change, parts of the
  globe stop.
- **It isn't a safety service.** It can miss an alarm from the house, or a child
  who needs help. Keep your real alarms, and make sure a child knows who to call.
- **For a child's phone,** Anthropic's terms say 18 and over.
  [The rest of the household](docs/household.md) has the words, and it's your call.

## What it does today

**Once setup is done:**

- Talking and typing at the Mac. It keeps the day's conversation in mind and
  starts fresh the next day.
- The orb: a small circle that floats on the Mac's screen,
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
- How long a drive takes with the traffic, and a reminder of when to leave, on a
  free TomTom key of your own. It can watch your calendar for that too. Nobody
  has lived with it yet (`docs/traffic.md`).
- A live 3D globe on the Mac's screen, turned by asking, with planes, satellites,
  storms and more on it. It's somebody else's free program, God's Eye View, which
  doesn't come with this one: you put it on the Mac yourself (`docs/globe.md`).
- A premium voice from ElevenLabs, on your own account with them. What it says
  goes to them to be spoken.
- Backups once a day, to a drive you plug in, to a private GitHub repository of
  yours, or both.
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

- That app on other people's iPhones too, each as a line of their own, with only
  what you say it may have. For a child, setup asks you by itself, beside what
  Anthropic's terms say (`docs/household.md`). Not tried with a real second
  phone yet either.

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
   it any time: what's finished is kept. To go on, right-click the orb and choose
   "Set it up...", and it picks up from there. Once it's all done, that line says
   "Change how it's set up...", to change just one thing.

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
| Household | Just you, or you and others. You're the owner. What each of the others may have comes later |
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
| Traffic | Whether you want drive times and reminders to leave: your TomTom key, your home's address, how early you like to be, and whether your calendar is watched for it. `docs/traffic.md` says what each does |
| Globe | Whether you want a live globe: where God's Eye View is on this Mac, a TomTom key of its own if you like, and in a household, whether other people's phones may move it. Then it opens, and you say whether you saw it. `docs/globe.md` comes first |
| Looks | The orb's color and size, which it shows right away |
| Backups | A drive of yours, a private GitHub repository of yours, both or neither. The first of each is made right there, then opened or downloaded again and compared |
| Each person | Only if there are others: what each one may have, as we suggest or one thing at a time. Before the first child, the emergency number and a helpline. `docs/household.md` says what each answer means |
| Start | Whether it starts when you log in. Saying no later stops it and takes that out |
| Phone | Your iPhone, if you want it there: what it needs, what it may do, the app put on it, and the phone added. `docs/phone.md` says what it asks and why |
| Family map | Only once somebody's phone has an app that can show it: whether you want one, which adults it's offered to, which children are on it, who else sees each child and whether they may look, and how much is shared. Each grown-up still says yes on their own phone. `RECOMMENDATIONS.md` says why it works that way |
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

## Once it's running

| To | Read |
|---|---|
| Get the Mac ready, and see the first half hour through | [The guide](docs/guide.md), parts 1 to 3 |
| Learn what it does and what to say to it | The guide, parts 4 to 6 |
| Change an answer, or bring in a new release | The guide, parts 9 and 11. In short: `./setup.sh open`, and `./update.sh` |
| Get it back from a backup, or move to a new Mac | The guide, part 10 |
| Take it off the Mac | The guide, part 12 |
| Mend it | [Troubleshooting](TROUBLESHOOTING.md). Start with `.venv/bin/python -m assistant.system_check` |
| See every rule it keeps to, and why | [Our recommendations](RECOMMENDATIONS.md) |
| Put it on your iPhone | [Your iPhone](docs/phone.md) and [the app](docs/iphone-app.md) |
| See who's where, if each of them says yes | [The family map](docs/location.md) |
| Know when to leave, with the traffic | [Traffic](docs/traffic.md) |
| Put a live globe on the screen | [The globe](docs/globe.md) |
| Connect your house | [Home Assistant](docs/home-assistant.md) |
| See what else you can add, and what each thing costs | [What you can add](docs/features.md) |
| Make a picture of your own floors, with its lights | [Build your own floor plan](docs/floor-plan.md) |
| Know what it has been tried on | [Tested versions](docs/tested-versions.md) |

Your own Claude Code can do most of this with you. Open it in the `assistant-app`
folder: `CLAUDE.md` there tells it what this is and how to look after it.

## What it keeps, and where

Your voice is turned into words on the Mac, and its own voice is made there
too, unless you turned on the premium one: then whatever it says out loud goes
to ElevenLabs, under your own account there. The words themselves go to Claude,
under your own account.

The weather services are told only where the middle of your town is. The scores,
news and stock prices come from public sites, which see which teams and
stocks are asked for, and are told nothing about you. If you turned traffic on, TomTom is
told the places asked about and where your home is, never who asked. If you turned the
globe on, the services it uses are told the places you look at. Alert emails go through your own mail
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
