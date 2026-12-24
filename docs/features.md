<!--
Copyright (C) 2026 Project Maintainers
SPDX-License-Identifier: AGPL-3.0-or-later
-->
# What you can add, and what each thing costs

Talking, typing, the orb and family reminders come with it and need nothing more
than your Claude plan. Everything here is extra: leave out what you like, and add it
later. Each one says what you get, what it needs, what it costs, what leaves the
Mac, and where it's switched on and off.

**All of it uses your one Claude plan,** and what's said or read in a conversation
goes to Claude, under your own account. "What leaves the Mac" is what goes to
anybody else.

**Prices are what each company's own page said on 2026-12-23,** in US dollars.
They change, so look before you pay. Some free offers are for private use only, not
for a business: Google's page check, Tailscale and Open-Meteo say so.

| What | Costs | The main thing it needs |
|---|---|---|
| [Web search](#web-search) | Free for about 950 searches a month | Two keys, and a payment card at Brave |
| [Pictures](#pictures) | Free for about 80 askings a month | A third key, and billing switched on at Google |
| [Mail and calendar](#mail-and-calendar) | Nothing | Gmail and Google Calendar |
| [Its notes, at the Mac](#its-notes-at-the-mac) | Nothing | Your yes |
| [Background jobs](#background-jobs) | Nothing, but they use the most of your plan | Your yes |
| [Documents and the morning briefing](#documents-and-the-morning-briefing) | Nothing | Your yes |
| [The morning recap](#the-morning-recap) | Nothing | The briefing, or alert email |
| [Traffic, and when to leave](#traffic-and-when-to-leave) | Nothing | A TomTom key, and your home's address |
| [The globe](#the-globe) | Nothing | God's Eye View and Node, which you put on the Mac |
| [The weather](#the-weather) | Nothing | Your town's name |
| [Teams, news and stocks](#teams-news-and-stocks) | Nothing | Your picks |
| [Alerts by email](#alerts-by-email) | Nothing | A mail account of yours |
| [A premium voice](#a-premium-voice) | From $6 a month | An ElevenLabs key |
| [Backups](#backups) | Nothing, or the price of a drive | A drive, a GitHub account, or both |
| [Your iPhone](#your-iphone) | Nothing, or $99 a year | Tailscale, Xcode and a cable |
| [Something for each person](#something-for-each-person) | Nothing | Your answers, one person at a time |
| [The family map](#the-family-map) | Nothing | An app that can show it, and each person's own yes |
| [Talking hands-free](#talking-hands-free) | Nothing | The iPhone app first |
| [Your house](#your-house) | Nothing, if you have Home Assistant | Home Assistant |
| [A floor plan of your home](#a-floor-plan-of-your-home) | Nothing, unless you pay for a drawing | Home Assistant, and an afternoon or more |
| [The small switches](#the-small-switches) | Nothing | Your yes |

**If you want only three,** we'd take backups, alerts by email and the weather. The
first two are for the day something goes wrong.

Every line that starts with `./setup.sh` is typed in Terminal, in the assistant's
folder. The same things are in setup's window: right-click the orb, "Change how it's
set up...".

## Web search

- **What you get:** "Look up how long to boil an egg." At the Mac it's filtered for a
  child.
- **It needs:** two keys, and shows nothing with only one. A Brave Search API key
  (api-dashboard.search.brave.com), and a Google Safe Browsing API key from your own
  Google Cloud account, which checks every result before it's shown.
- **It costs:** Brave charges $5 for 1,000 searches and gives back $5 every month, so
  about the first 1,000 are free. It wants a payment card anyway. The assistant counts,
  and stops at 950 until somebody says yes to more. Safe Browsing is free.
- **What leaves the Mac:** the words searched for go to Brave, and the addresses it
  finds go to Google. A page it opens sees this Mac's internet address.
- **On your own phone** it also has Claude's own search, which needs no key, uses your
  Claude plan and isn't in that count.
- **On and off:** `./setup.sh open keys`. Whether the Mac may say yes to a paid search
  is `./setup.sh open paid searches`. On your phone, it's on the phone's menu. At the
  Mac there's no switch for search by itself: to end it, delete the key at Brave.

## Pictures

- **What you get:** "Show me some pictures of red pandas." Up to four, beside the orb or
  on your phone.
- **It needs:** both web search keys, and a Google Cloud Vision API key. Google wants
  billing switched on for that one.
- **It costs:** each time somebody asks, it's one of Brave's searches, and Google looks
  at up to twelve pictures to find four that are fit to show. Google's first 1,000 looks
  a month are free, which is about 80 askings, and after that it's $1.50 for 1,000, or
  about two cents each time. **Nothing here counts Google's looks or stops at the free
  ones,** so set a budget alert in Google Cloud.
- **What leaves the Mac:** the words go to Brave, and each picture found goes to Google
  to be looked at, with its address. The sites the pictures are on see this Mac's
  internet address.
- **On and off:** `./setup.sh open picture key`. With no key saved, it asks whether to show
  pictures unchecked, and no means no pictures at all. We'd say no in a house with
  children. Once a key is saved there's no switch for them at the Mac: to end them, delete
  the key at Google.

## Mail and calendar

- **What you get:** "What's on my calendar tomorrow?" "Anything from the dentist?" It
  can also send mail and change events, if you let it, and asks first.
- **It needs:** Gmail and Google Calendar, connected to your own Claude account at
  claude.ai. No other mail service works here. Only yours, not another adult's.
- **It costs:** nothing more than your Claude plan.
- **What leaves the Mac:** nothing goes to anybody new. Google already has it, and what
  it reads goes to Claude.
- **On and off:** `./setup.sh open mail` and `./setup.sh open calendar`, for the Mac.
  Your phone has its own menu. Anyone at the Mac can ask for what's open there. The
  guide's part 6 has the rest ([Your mail and calendar](guide.md#6-your-mail-and-calendar)).

## Its notes, at the Mac

- **What you get:** it can look in its notes folder when you talk to it at the Mac:
  "What did we decide about the fence?" With writing on, it can add to them.
- **It needs:** nothing more.
- **It costs:** nothing.
- **What leaves the Mac:** only what it reads, to Claude.
- **On and off:** `./setup.sh open notes`. Anyone at the Mac can then ask about anything
  in them.

## Background jobs

- **What you get:** "Look into gutter guards and get back to me." It works by itself and
  tells you when it's done.
- **It needs:** nothing more. With the web search keys it can look things up.
- **It costs:** no money, but a job uses far more of your plan than an answer does. Jobs
  wait when the plan runs low, and never start what would be billed as extra.
- **What leaves the Mac:** its searches, as above.
- **On and off:** `./setup.sh open background jobs`. Letting a job at the Mac read the
  Mac's own files is a separate switch, `./setup.sh open shell and files`. We'd leave
  that one off: `RECOMMENDATIONS.md` says why.

## Documents and the morning briefing

- **What you get:** "Make me a packing list for a week at the beach" goes up beside the orb
  and is saved. The briefing is one it makes from the weather, your teams, the markets,
  headlines and reminders.
- **It needs:** nothing more. The briefing is better with a town and some teams or news
  picked.
- **It costs:** nothing.
- **What leaves the Mac:** what the weather and the news need, below.
- **On and off:** `./setup.sh open documents` and `./setup.sh open morning briefing`.
  Whoever is in the room can see what's up.

## The morning recap

- **What you get:** a few sentences once a day, at the time you pick: the weather, what
  it did overnight, what's waiting, today's reminders.
- **It needs:** a way to reach you, which is the morning briefing opened at the Mac or
  alert email that works, and the Mac awake at that time.
- **It costs:** nothing. No model writes it, so it doesn't use your plan either.
- **What leaves the Mac:** the recap itself, if you have it emailed.
- **On and off:** `./setup.sh open morning recap`.

## Traffic, and when to leave

- **What you get:** "How long to the airport?", with the traffic there is. "Tell me when
  to leave for the dentist, I have to be there at three": a reminder that comes sooner
  when the traffic gets worse. If you like, the same for appointments in your own
  calendar. Nobody has lived with it yet. [More about it](traffic.md).
- **It needs:** a free key from TomTom, a map company, and your home's address. For your
  calendar, that connected, and alert email or your phone.
- **It costs:** nothing, up to 20,000 drives and 2,500 place look-ups a month, with no
  payment card. TomTom doesn't say what happens past that, so the assistant stops well
  before. Watching your calendar uses a little of your Claude plan.
- **What leaves the Mac:** the places asked about, where your home is and when the drive
  would be go to TomTom. Never who asked. No phone is asked where it is.
- **On and off:** `./setup.sh open traffic`.

## The globe

- **What you get:** "Show me the Eiffel Tower on the globe": a live 3D Earth on the Mac's
  screen, with planes, satellites, storms and more if you ask. And answers with nothing on
  the screen, like "any earthquakes today?" Nobody has lived with it yet.
  [More about it](globe.md).
- **It needs:** God's Eye View, somebody else's free program, and Node. You put both on
  the Mac yourself, in about ten minutes.
- **It costs:** nothing. Keys are optional: the one setup asks for, from TomTom, is free
  with no payment card, and it's apart from the one for drive times.
- **What leaves the Mac:** the places you ask for and what part of the Earth is on the
  screen go to the map and data services it uses. Never who asked, or where anybody is.
- **On and off:** `./setup.sh open globe`.

## The weather

- **What you get:** "Do I need a coat?" It's in the briefing and the recap too.
- **It needs:** the name of your town or its postal code. Never your address.
- **It costs:** nothing, and no key.
- **What leaves the Mac:** the middle of your town, to within half a mile or so. It goes
  to the United States' National Weather Service, and to Open-Meteo, which looks up the
  town and does the forecast where the first has none.
- **On and off:** `./setup.sh open weather`. Type "none" for off.

## Teams, news and stocks

- **What you get:** scores, headlines and prices, on cards and in the briefing. The teams
  are from the big American leagues and college, and the news is national and world news.
- **It needs:** your picks. Up to eight teams and twenty stocks.
- **It costs:** nothing, and no keys. ESPN's scores and CNBC's prices come from pages
  meant for their own sites, so either can stop working one day.
- **What leaves the Mac:** ESPN, CNBC, CoinGecko, the US Treasury and the news sites see this
  Mac's internet address, and which teams and stocks are asked for. None is told who you
  are or what you own.
- **On and off:** `./setup.sh open what to follow`. Type "none" for any you don't want.
  Until you've answered, the news is top and world stories. The big indexes are always there when a card or the briefing asks for the markets.

## Alerts by email

- **What you get:** news that can't wait reaches you away from the Mac: a security alert,
  a reminder nobody picked up, the assistant in trouble. The phone app can't be added
  without it.
- **It needs:** an email address of yours (not Outlook, Hotmail, Live or MSN, which don't
  let programs send this way), and an app password made just for this at your
  mail service. Not your real password.
- **It costs:** nothing.
- **What leaves the Mac:** the alert, from your own mail account to yourself. It can't
  read your mail this way.
- **On and off:** `./setup.sh open alert email`. It's on once you've said the test came. Type "none"
  for off.

## A premium voice

- **What you get:** a more lifelike voice than the one on the Mac. That one is free, and
  takes over whenever this one can't be reached.
- **It needs:** an ElevenLabs account and a key from it. Setup brings ffmpeg, a free
  program, about 23 MB.
- **It costs:** $6 a month for 30,000 credits, or $22 a month for 121,000. A letter
  it says is one credit at most, so the first is at least 150 answers of a couple of
  sentences. When they're used up, the Mac's own voice takes over.
- **What leaves the Mac:** everything it says out loud goes to ElevenLabs, what it reads you
  from your mail included.
- **On and off:** `./setup.sh open premium voice`. No takes the voice off, and offers to
  take the key off this Mac. End the plan at ElevenLabs yourself.

## Backups

- **What you get:** its memory back, if this Mac breaks or is stolen. Once a day, to a
  drive, to a private GitHub repository of yours, or both.
- **It needs:** for the drive, one that can stay plugged in and isn't your Time Machine
  drive, and a password you pick. For GitHub, an account and its own free tool, `gh`.
- **It costs:** a drive if you don't have one. A free GitHub account does.
- **What leaves the Mac:** with the drive, nothing. With GitHub, your notes, settings,
  who's in the household and any changes to the program, as plain text, which GitHub could
  read. Never your saved keys.
- **On and off:** `./setup.sh open backup drive` and `./setup.sh open github backup`.
  The guide's part 10 says how to get it back.

## Your iPhone

- **What you get:** the assistant from anywhere: talk, type, show it a photo, and see its
  documents, pictures and alerts. The others here can have it on theirs, if you say so.
- **It needs:** an iPhone on iOS 16.4 or later, a cable, Tailscale on both, Xcode on the
  Mac (free, a big download), alert email, and the Mac on and awake.
- **It costs:** nothing with a free Apple account, but the app stops after seven days and
  you put it on again. With Apple's developer program, $99 a year, it lasts much longer
  and alerts come up while it's closed. Tailscale is free for up to six people.
- **What leaves the Mac:** what you say and hear goes between your own two devices, over
  Tailscale. The Mac's Tailscale name becomes public. The address of a page you open in the
  app is checked with Google, and the phone loads the page itself. With the paid account, alerts go
  through Apple.
- **On and off:** `./setup.sh open phone`. Read [Your iPhone](phone.md) first. The next
  one, yours or somebody else's, is `./setup.sh open add a phone`: that page has the steps.
  *Not tried on a real iPhone yet.*

## Something for each person

- **What you get:** each other person here has what you say: a phone of their own, notes,
  a line or two in their own day once they've stopped talking, reminders only they see,
  alerts they should hear. Children's grown-ups can ask how their day was.
- **It needs:** your answers. For their own line, an iPhone, and a Tailscale login of
  theirs. For alerts by email, your own alert email first.
- **It costs:** nothing, but everybody uses your one Claude plan. Its terms are for adults
  and for you alone: setup shows you the words before you answer for a child.
- **What leaves the Mac:** what they say goes to Claude under your account. An alert to an
  adult's email goes from your own mail account.
- **On and off:** `./setup.sh open each person`. Read [The people you live with](household.md)
  first. *Not tried with a real family yet.*

## The family map

- **What you get:** "Where's Alex?" on your own phone, answered out loud, and a map in the
  app of whoever is on it. You can ask to be told when somebody gets to a saved place or
  leaves it: about a child if you look after them, about a grown-up only once they say yes to
  that one. A child's grown-ups also hear when its phone is low, goes quiet for a day, or
  starts or stops sharing. If you choose to share drives, there's a line for one under way,
  the drives of the last days, and "How was my drive?"
- **It needs:** the assistant's app on each phone, in a version that can show the map: setup
  asks about it only once somebody's phone has one. Then each person's own yes, on their
  own phone, and the names of who may see them. A child's is yours to turn on.
- **It costs:** nothing, and some of each phone's battery, more if you share drives: GPS
  is on while a phone is in a car, and only then. An app put on with a free Apple
  account stops after seven days, and so does this. With one, nothing can be pushed, so an
  alert waits in the app, or comes as an email that only says to look there: we'd leave
  alerts off.
- **What leaves the Mac:** nothing about where anybody is, but to the phones of the people
  they picked, over Tailscale. Claude never hears it, and it's in no backup. It isn't a
  safety service: a phone that's off or out of signal says nothing.
- **On and off:** `./setup.sh open family map`. Off deletes everything it kept. "Stop
  sharing my location", said on a phone, stops it for whoever said it. The phone's side is in
  [The family map, on the phone](location.md). *Not tried on a real phone yet.*

## Talking hands-free

- **What you get:** say "Hey" and its name, and the phone app listens, locked or not. The
  Mac doesn't wake to its name.
- **It needs:** the app on your phone, a free LiveKit account, an hour and a half of the
  Mac's time, about 16 GB free while it works, and 16 GB of memory.
- **It costs:** nothing. LiveKit's free allowance is about one name a month.
- **What leaves the Mac:** the name, phrases that sound like it and everyday sentences go to
  LiveKit, to be said by its voices. What the phone hears stays on the phone until it
  wakes.
- **On and off:** `./setup.sh open wake name` makes it. It works once the app has been put on the
  phone again. The phone's menu has the switch. Read [Talking to your iPhone without touching it](hands-free.md) first.
  *Not tried with a real phone or voice yet.*

## Your house

- **What you get:** lights, blinds, the thermostat, locks, garage doors and the alarm by
  asking, who may do what as you say, and word when a smoke, gas or water sensor goes off.
- **It needs:** Home Assistant already running at home, with your things in it, and an
  account in it made just for the assistant.
- **It costs:** nothing here. Home Assistant is free, and needs something of its own to
  run on. Its makers' small box for it, Home Assistant Green, is $199.
- **What leaves the Mac:** nothing new, but for two things. An alarm is told by email and
  on your phone, so it goes the way those do. And if you pick a speaker with a voice a
  company makes, that company gets the words it says.
- **On and off:** `./setup.sh open home assistant`, and `./setup.sh open disconnect home
  assistant`. Read [Your house](home-assistant.md) first.
  *Not tried on a real Home Assistant yet.*

## A floor plan of your home

- **What you get:** a picture of your own floors in Home Assistant, where the lights that
  are on glow, and a tap works them. You and your own Claude Code make it. Nothing of
  it comes with the assistant.
- **It needs:** Home Assistant, and measurements, a drawing or a scan of your home. The
  assistant doesn't have to be connected to your house for it.
- **It costs:** nothing but your time and some of your Claude plan. Having it redrawn by a
  picture service can cost a little more.
- **What leaves the Mac:** the layout of your home goes to Claude, and to a picture
  service if you use one.
- **On and off:** nothing to switch. [Build your own floor plan](floor-plan.md) takes you
  through it.

## The small switches

None of these costs anything.

| What you get | On and off |
|---|---|
| Asking out loud whether it's working | `./setup.sh open self-check` |
| How full your Claude plan is, said and shown at the Mac | `./setup.sh open plan usage at the Mac` |
| It listens all the time at the Mac, with no key to hold. It hears the whole room, and what anybody there says can go to Claude, so we'd leave it off | `./setup.sh open open mic` |
