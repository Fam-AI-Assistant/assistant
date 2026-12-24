# Our recommendations

**Use at your own risk.** This is a plain-words summary; the `LICENSE` file
governs. The assistant is given away free, as is, with no warranty and no
support. Every rule below is our recommendation, not a requirement. You decide
how secure it is: keep, loosen, tighten or remove any of it. What you change,
and what it then does, is yours.

## The ones with a switch

These you change at the Mac: in setup's window (right-click the orb, "Change how
it's set up...") or typed by you in a Terminal window.
Nothing said at the Mac and no background job can change them. (These checks
read a command's text, so they stop the plain ways in, not someone set on
hiding what they're doing; at the Mac nothing has a shell that could try.)

Three of them, "Ask before acting", "Outside text is data" and "After outside
text, acting needs fresh words", are here for your own line and the Mac. For
anybody else each one is your answer for that person, and on until you've
answered. We recommend all three on for everybody.

| What | How to change it | We recommend |
|---|---|---|
| What the assistant at the Mac may open of yours: mail, calendar, notes, background jobs, documents, the briefing, the self-check, spending, the shell and the Mac's files | `.venv/bin/python -m assistant.mac_use` | All of it closed if others use the Mac; your pick if only you do (the shell and files off either way) |
| Clean language | `.venv/bin/python -m assistant.choices` | On |
| Ask before acting | the same | On |
| Open mic (always listening) | the same | Off: hold the talk key |
| Outside text is data | the same | On |
| After outside text, acting needs fresh words (your own, asking for it) | the same | On |
| Plan usage at the Mac: how full your Claude plan is, on the screen and said when asked | the same | Off |
| Premium voice: what it says out loud goes to ElevenLabs to be spoken | `./setup.sh open premium voice` | Off: the voice made on the Mac |
| Alert email: how it reaches you away from the Mac | `./setup.sh open alert email` | On, with an app password made just for it |
| Morning recap | `./setup.sh open morning recap` | Your pick |
| Traffic, and when to leave: TomTom is told where your home is | `./setup.sh open traffic` | Off, unless traffic decides when you leave |
| Your calendar watched for when to leave | the same | Your pick, if your appointments have their places |
| The globe: another maker's program, which you put on the Mac | `./setup.sh open globe` | Off, unless you'd like one to look at |
| The globe moved from other people's phones | the same | No |
| Backup to a drive of yours, locked with your own password | `./setup.sh open backup drive` | On: it's how you get its memory back if this Mac breaks |
| Backup to a private GitHub repository of yours | `./setup.sh open github backup` | On, if you're fine with GitHub keeping its notes; if not, the drive is enough |

`./setup.sh open` changes one of them by itself, and `./setup.sh again` goes
through all of setup. Each one shows what it does, what
it takes and the risk before you answer. `show` after either command says
what's chosen now.

Opening anything further at the Mac, or moving a choice away from our
recommendation, sends you a security alert, so a change you didn't make
doesn't go unnoticed. Closing one on the Mac's screen doesn't
clear it. You read and clear them at the keyboard:
`.venv/bin/python -m assistant.mac_use alerts`. Anyone at the keyboard could
do the same, so if one you never saw is gone, ask.

**One honest exception.** If you open the shell and the Mac's files, a
background job started at the Mac can read any file your Mac account can.
It has nobody to say yes, so it doesn't change or delete files, and the
assistant's own folder stays closed to it, reading included. Those checks
read a command's text, though, and a clever command could find a way they
don't name.

## The ones without a switch

Everything else it ships with is a rule in its code. To change one, open
Claude Code in this folder, in your own typed session, and ask it to: it's
your code. Each rule says where it lives.

**Passwords and keys stay out of everything** (`secret_shapes.py`,
`hooks.py`). Anything shaped like a password or key is blanked before it's
written to a note, a log or its records, and before it reaches Claude.
Without it, a key you say out loud could end up in your notes, its logs and
Claude's own record of the conversation.

**The Keychain is closed to its shell** (`keychain_guard.py`). Only the
program's own code opens it. Without it, an unanswered macOS password box
can lock the Keychain for everything, and a secret could land in front of the
model.

**Its own folder is changed only by the program** (`private_logs.py`,
`hooks.py`). Settings, the household, saved keys and records live in
`~/.assistant`, which only your Mac account can open, and no conversation
writes there. Without it, a conversation could change its own settings,
including everything on the menu above.

**A conversation doesn't change how it behaves** (`hooks.py`). It doesn't
touch its hooks and permissions, and a background job doesn't touch its
instructions file or this program either. Without it, something it read could
talk it into changing its own rules.

**It doesn't click or type in other programs' windows** (`hooks.py`). Setup
is answered in a window, and macOS asks for your yes in others, so no command
that moves the pointer or presses keys for you runs from a conversation or a
job. Without it, something it read could answer for you. The check reads a
command's text, and macOS has to have allowed that kind of control too.

**Setup's window opens only for the orb you clicked** (`setup_window.py`). It
goes on only for the orb as it was signed on this Mac, started by macOS, with a
key that works once. Without it, any program could ask setup's questions and
answer them. A program you've let control your Mac could still click it, which
is why opening something further sends you a security alert.

**Web pages are checked before they open** (`safe_web.py`). Only ordinary
https addresses, never this Mac or your home network, never a site on your
closed list, adult sites closed wherever the search is filtered (below), and
Google Safe Browsing says it's clean right then (no answer is a no). Without it, it can
open anything a search or a message points to.

**An address that came in an email never opens** (`web_guard.py`). Whoever
asks. Without it, a phishing link is one request away.

**Search is filtered for a child wherever you say** (`household.py`,
`web_search.py`, `pictures.py`). It's your answer for each person, and until
you've given one it's on for everybody but you. We recommend it on for a child,
a guest and the Mac, and off for another adult. With it on, some words aren't searched, the search's
own filter is at its strictest, adult sites are dropped, and each picture is
checked by Google before it's shown (the `picture_check` setting; with no
picture key, no pictures). The assistant fetches each one, makes a new file of
it, and gives the orb only those: the orb itself never goes to a website for
one. Searches at the Mac are written down for you, for as long as you say. The
Mac's own answers (the filter, a number of searches a day, the log, scary
pictures) are asked with the rest about the Mac
(`.venv/bin/python -m assistant.mac_use`). Until you've answered, it's filtered
and logged for 90 days, with no number.
Without it, whatever comes back is shown to whoever's in the room.

**So many searches a day, and who sees them** (`web_search.py`,
`pictures.py`). We suggest 40 a day for a child or a guest and as many as they like
for another adult, so one afternoon can't use up the free ones. A child's and a
guest's are written down and kept 90 days; another adult's aren't. Each of them
is told, and all of it is your answer for that person. For a child we also
suggest no scary pictures: asking for one gets a kind no. It goes by a list of
words, so one can still slip through.

**The kid rules** (`family_tools.py`). A child's line is told to use plain, kind
words, to say it's a computer program, never to ask for private things, and to
tell the truth about who can see what, which the program writes out from your
answers. If a child may be hurt or in danger, it's told to send them to a
grown-up or the emergency number first, and to call their grown-ups for them
(below). That's the model's judgment: it can miss it or get it
wrong, and it isn't a safety service. The bigger model, the effort and the
plan aren't a child's to choose. Without these, a child gets an adult's assistant.

**A child can always reach their grown-ups** (`family_tools.py`). "Tell my
grown-ups" sends you, and any adult you named for that child, a message, up to
six an hour and six more that can't wait, and the child hears who it really reached. No answer turns this off. What shows on a
locked phone says who it's from, never what it says.

**A child in danger reaches them every way there is** (`family_tools.py`). You
and the adults you named for that child get "Robin needs a grown-up now" on the
phone, by email and on the Mac, with a sound whatever the hour, as often as it's
asked. It says nothing else, so the child's own words are never on a screen. If
the child says one of their grown-ups is who they're afraid of, that one isn't
told, you included. Then nothing shows on the Mac, and for a day nothing the
child says goes to that person, or into a note, a list or a reminder. If it's
you, nothing about it goes by email, since that leaves from your account. When it can't tell who the child
means, nobody is told, and the child hears that and the number to call. No answer
turns this off. Without it, a call for help could go to the person it's about.

**Asking about a child** (`family_tools.py`). You, and an adult you named for
that child, can ask about their day's notes, what they looked up, their reminders and how
much they use it, each only if you let grown-ups see it, and only when you
name the child. The child is told so. Without the walls, anybody could ask about anybody.

**The shared lists are everybody's** (`family_tools.py`). Anyone in the house, a
guest and the Mac too, can hear them, add to them and tick things off, without
being asked yes or no first. Switch it off for anyone you like.

**Anything that costs money asks you first** (`spend_gate.py`). Brave's free
searches are counted, and past them nothing paid runs until you say yes; at
the Mac only if you opened spending there. On your phone it's off until you
switch it on, and then each request is a question of its own. A yes is good for
a day, and only while that phone is still yours. Without it, it can run up a bill.

**Background jobs do a short list on their own** (`deferred.py`,
`hooks.py`). Read, search the web, run commands that only look, and write
notes. Anything else needs a yes, and nobody's there to give one, so it's
refused and the job says what it would have done. Without it, unattended work
can send, change and delete.

**People take turns with background jobs** (`deferred.py`). One job runs at a
time. Whoever's had one longest ago goes next, and at most five can wait for
anybody but you. "Run it now" gets past the line, and past a wait for the plan
or quiet hours, so it's yours, and only somebody else's if you give it to them.
Without it, one person's five jobs would hold up everybody else's.

**Background work waits when your plan runs low** (`usage_gate.py`,
`fanout_guard.py`). Jobs hold near the plan's limits, a job can't start a
crowd of helpers without the gate pricing it, and nothing starts that would
be billed as extra usage. Conversations are never held. Without it, a
background job can use up your plan for the week.

**The deep model and effort are yours to choose** (`console.py`). "Go deep"
and "set effort to high" use your plan faster, so at the Mac they work only
while your answer in setup says nobody else uses it, and only for that day's
conversation. Anyone there can clear or sum up the conversation, since it's
everybody's, or go back to the everyday model. On somebody else's phone they're
off unless you switch them on for that person. Without it, anyone in the room
can spend your week's plan on the bigger model.

**Your plan's numbers aren't said at the Mac** (`console.py`, `usage_gate.py`)
unless you turn on "Plan usage at the Mac" above, and then only how full it is,
never who used it. On another adult's phone, "usage" is how much they've
asked themselves, never the plan or what it costs. Without it, whoever is in the
room can ask.

**Quiet hours: no background jobs overnight** (`household.py`). We
recommend 9:30 PM to 7 AM. Setup asks, and `./setup.sh open quiet hours` changes
them. In them no background job starts, and it doesn't bring things up by itself.
Without them, a job may start at 3 AM and say so.

**What no phone can ever have** (`household.py`, its `CEILING`). The Mac's
files and the settings are never on a phone, yours included, whatever a file
says. Without it, whoever holds the phone could change every other answer here.

**What each person has is yours to say** (`household.py`). Adult, child or
guest only picks what we suggest. Until you've answered for somebody, their own
line gets reminders, the weather and little else. Someone whose kind you change
starts over with nothing open, a new folder for notes, and no phone until it's added
again. Without that, an adult's answers would still stand for a child, and what
somebody wrote as an adult would be open to a child's grown-ups. It's asked only in
setup, at this Mac, and anything opened further for somebody with a phone here is a
security alert to you, so a change you didn't make doesn't go unseen.

**A phone of a child's own is asked by itself** (`setup_people.py`, `phone_pair.py`).
We never suggest yes. Setup shows what Anthropic's terms say about age and about
sharing an account, word for word, and it's yours to decide. A guest needs your yes too:
we suggest guests just use the Mac. The door turns down a child's or a guest's phone
without it. Without this, "use the suggestions" could put a child on your account
before you'd read what you agreed to.

**Taking somebody off ends what they had here** (`setup_people.py`). Their phone stops at
once, their jobs and personal reminders end, and what was kept for them is closed to
everybody here until you delete it. Setup asks about that right then, and keeps it unless
you say. Without it, a phone that left the house could still get in.

**The family map is each person's own yes** (`location_sharing.py`, `location.py`,
`phone_location.py`, `setup_location.py`). It's off until you turn it on in setup, which
offers it once somebody's phone has an app that can show it. Even then nobody is on it. A
grown-up is on it only after saying yes on their own
phone, to people they tick by name, and two of them see each other only when each has
ticked the other. You can't say yes for them. Their yes is signed by that one phone, and it
ends when the phone is taken off, when what they are here changes, or when they leave the
phone's reminder about it unopened for two weeks. A child's is yours to turn on, and starts
only after their own phone has shown them who can see it. Guests and the Mac never see it.
Without this, somebody could be followed who never agreed to it, or who agreed once and
forgot.

**Turning FileVault on comes first** (`setup_location.py`). With it off, whoever has the
Mac itself can read what's on it, where people are included, so setup asks whether to go on
without. We recommend it and don't insist, since it costs something: after a power cut the
Mac waits for a typed password, and the whole assistant waits with it.

**The model never hears where anybody is** (`location_tool.py`). "Where's Alex?" on a phone
is answered by the program itself, in the voice on this Mac, and the map opens. Your Claude
account, the premium voice, the kept answers and the conversation's own record get nothing
but "[where Alex was]". It names only the places you saved, and somebody who isn't sharing
is told of in the same words as somebody who isn't sharing with whoever asked. "How was my
drive?" goes the same way, about the asker's own drive only. It needs the
phone unlocked and the person's own words, so a page, an email, a reminder or a job can't
ask. At this Mac it's always "That's only on your own phones", and while this Mac is always
listening the answer is shown on the phone and not said. Without this, where your family is
would be in other companies' records, and in every conversation kept here.

**Anybody can stop out loud, and nobody can start that way** (`console.py`). "Stop sharing
my location" on your own phone stops it for everybody, locked or not, before the model hears
it, and nothing keeps that it was said. Nobody is messaged, and the assistant won't say when
or why somebody stopped. A child can't stop it by themselves, and is told who can.

**GPS is on only in a car, and a drive is numbers** (`LiveDrive.swift` and `DriveMap.swift`
in the app, `live_drive.py`). A phone uses GPS only if its owner's own card said drives, you
still share them, and its motion chip says it's in a car. It goes off by itself, and at 15
percent of battery. The app shows how far, how long and how fast, and never says a drive was
good or bad, since a phone can't tell who's driving. Without this, the map would empty
everybody's battery, and somebody riding along would be told off for it.

**Where people are is kept short, and only here** (`location.py`, `backups.py`,
`hooks.py`). It keeps each person's latest spot, and deletes it after three silent days, or
at once when they stop, unless they'd rather it ran out by itself. Of where they were before
it keeps two things: drives, only if you share those and only for as many days as their own
card said, and for one day what an alert told somebody. The folder is left out of the assistant's own backups and of Time Machine, and no
conversation, job or command may open it. It asks no company for a street or a town. You own
this Mac, so you could still change the program or its files, and the card they say yes to
says whose Mac it is. Without this, a backup would hold where everybody was, long after
they'd stopped sharing.

**An alert about a grown-up takes that grown-up's yes** (`location_alerts.py`). Anybody on
the map can ask to be told when somebody gets to a saved place, or leaves it. About a child,
only the grown-ups who look after them can, and the child's own app lists it. About a
grown-up it stays off until they say yes to that very one, on their own phone, and they can
end it there. A child is never told anything about anybody. Without this, "tell me when Alex
leaves home" is a way to keep watch on somebody who only agreed to a dot on a map.

**A child's phone going quiet is told, and never as "they switched it off"**
(`location_alerts.py`). A child's grown-ups hear when its sharing begins or stops, when the
battery is low away from a saved place called Home, when the phone says location was
switched off for the app, and when nothing has come from it for a day. That last one says
only that, with the battery it had, since a phone can be off, broken or out of signal.
Without the difference, a child gets blamed for a flat battery.

**What an alert says never leaves the app's own map** (`location_alerts.py`). Messages, a
push and an email say "There's something on the family map" or less. The rest is read in the
app, so it's in no backup, no other company's records and nothing Claude is given.

**A child who's afraid of one of their grown-ups** (`family_tools.py`,
`location_alerts.py`). When a child says so, the map's alerts about that child stop going to
that grown-up for thirty days, and to none of theirs for a day if it isn't clear who. The
child is told if that grown-up can still see where the phone is. The dot isn't taken away,
since its going would show something was said. Nothing on this Mac says that alerts are being
held back. It's a file, though, and you own the Mac, so somebody who looks through the files
could find it. If a child here isn't safe, this isn't what keeps them so: the numbers on
their card are.

**A drive is told in numbers, never marked** (`live_drive.py`). Drives are kept only if you
choose that in setup, and each person's card says so before they agree. It gives how far, how
long and the fastest speed, with no score and no word on how it was driven. A phone can't
tell a driver from a passenger. Nobody sees a drive from before that person agreed to be
seen by them. Without this, it's a judge in the car, and one that's often wrong.

**A second phone in somebody's name is told to them** (`phone_pair.py`). When another
phone is added for somebody who has one already, they hear about it there. Without it,
whoever sits at the Mac could add a phone of their own as somebody else and read along.

**A line in somebody's day, by itself** (`daily_checkpoint.py`). A quarter of an hour
after an adult or a child stops talking on their phone, it looks back once and may write
a line or two in that person's own note. No tool runs while it does, and the program writes
the line, in that note and nowhere else. It never does it on a day mail was read on that
line, for a child who has said they're afraid of a grown-up here, or for you. Switch it off for anyone in
`./setup.sh open each person`. The wait is `QUIET_S` there. Without it, a day nobody
asked to have written down is gone after 90 days.

**Nobody new is ever somebody old** (`household.py`). A name used again gets a
new place of its own. Without it, a new Alex would open the last one's
conversation and notes.

**Who reaches which note** (`vault_scope.py`). In a household, the notes have a
folder with one place for what you share and one for each person. The assistant
doesn't read one person's to another, and never an adult's to you. A child's
open to their grown-ups only if you say so, and only when they ask about that
child by name. Putting a note in the shared place always asks first. Without
it, anyone with notes could ask for anyone's. The walls are the assistant's:
you can still open any file on your own Mac.

**The walls are tried at every start and once a day** (`line_walls_check.py`).
It tries, on each line, for what you didn't give it: other people's notes, a
child's things, your mail, the tools, the saved passwords. It asks no model and
sends nothing anywhere. If something's open that shouldn't be, or it can't
finish, everybody else's line stops and says so, and on your own line and the
Mac only the part that failed is shut. You get a security alert saying what it
found, and it tries again every fifteen minutes. The same check runs whenever
an answer of yours about somebody changes. To run it yourself:
`.venv/bin/python -m assistant.line_walls_check`. It can only try what it knows
to try, so it's a second look, not a promise. Without it, a change to the code
could open somebody's things and nobody would know.

**Your instructions stay yours** (`brain.py`, `boot_file.py`). The CLAUDE.md in
your notes is read on your own line, and at the Mac only while your notes are
open there. Everyone else gets a short text that comes with the program.
Without it, anything private you wrote in that file could be said to anyone.

**The kept conversations are closed at the Mac** (`hooks.py`), Claude Code's own
files of them too, even with files open there. Without it, whoever is in the
room could ask for what was said on somebody's phone.

**The Mac's line belongs to nobody** (`household.py`, `lockdown.py`). What
you open there is a grant on that line, never "your" line, so the household's
walls keep working for everyone else at the Mac. Your Claude account's other
connectors stay closed there.

**Your iPhone has a menu of its own** (`household.py`, `lockdown.py`). This is
what it starts with, and you change it item by item in setup's phone step. On:
your mail, calendar, notes, background jobs, documents, briefing, searching the
web, the browser and your plan's usage. Off: hands-free, spending, and other
services connected to your Claude account. That last one can be a bank, or anything else you ever connected, and whoever holds your
unlocked phone could ask about it. The shell, the Mac's files and the settings
are never on a phone.

**The house: who may do what is yours to say** (`house_rules.py`,
`setup_house.py`). If you have Home Assistant, setup can connect it, and then
asks about each kind of thing you have, for this Mac and each phone. There are
four answers: yes; yes, and tell me; no, and tell me; no. Any of them can be
given for anybody, each can differ at odd hours, on a locked phone and while you're
out, and until you've answered, that thing stays closed there. Change any of it at the
keyboard, any time: `./setup.sh open home assistant`. What we suggest, and why:

| | On your phone, or another adult's | On a child's or guest's phone, and at the Mac | Why |
|---|---|---|---|
| Lights, fans, switches, blinds | Yes | Yes | Little can go wrong |
| The temperature | Yes, 50 to 90 °F | Yes, 62 to 78 °F | A slip or a joke can't freeze or bake the house |
| Heat, cool or off | No | No | Off in winter can freeze the pipes |
| Lock, or close a way in | Yes | Yes, and tell me at odd hours | Locking up should never be hard |
| Unlock, or open a garage door, a gate, a door or a motorized window | Yes | Yes, and tell me at odd hours | Nobody should be shut out, but you'd want to know at 2 AM. At the Mac it means a visitor can too |
| Ask what's on, locked or open, or whether the cameras and alarm are on | Yes | Yes | They can see most of it by looking |
| Change a camera, even its privacy mode | Yes | No, and tell me | Anyone in the room could turn a camera off |
| Arm or disarm the alarm, or quiet a siren | Yes | No, and tell me | Somebody who got into the house could tell the Mac to disarm it |
| Set off the alarm or a siren | No | No | A mistake, or a child, could bring the police |

And beside those:

- **On a locked phone:** lights, locking, closing, and 62 to 78 °F, on any
  phone. For an adult's, everything else waits until it's unlocked. For a
  child's or guest's, opening things and asking wait too. Whoever picks the
  phone up, or is heard by it, can ask.
- **Odd hours:** 11 PM to 5 AM.
- **While you're out:** the same as usual. If you'd like more, add "tell me" for the
  locks and the ways in, rather than closing them. It goes by where your phone is,
  as last heard: one that went flat can still count as home. Not knowing at all
  counts as out, which could shut out somebody at home without a key. It's asked
  only once you've picked what says where you are, and a no for it never says
  you're out.
- **Smoke, gas, water, and the house's own alarm going off:** tell me, all of them
  (`ha_events.py`). Every other adult here is told too, whatever else you answered
  for them, and never a child. It's one more way to hear, and no replacement for a real smoke
  alarm or a monitoring service: with the Mac or the network down it says nothing.
- **A speaker in the house** (`home_speaker.py`): your call. Everybody in earshot
  hears it, so it only says family reminders, outside quiet hours, and those alarms.
- **Your phone's own sensors** (`presence.py`): your call. They're for "while you're
  out", for keeping your phone silent on a call or in a Focus, and for not saying a
  reminder that's only yours to an empty room. Nothing they say is written down.
- **The same thing over and over:** the fourth try on one thing in half a minute
  is refused, for a child, a guest and the Mac. Never locking or closing.
- **Always check before unlocking or opening:** off. It asks by itself when
  somebody's words didn't name the door.
- **What the Mac's screen says of an alert about the house:** only that something
  happened, since everybody sees it. Which thing it was, and who asked, goes to
  your phone and your email.
- **An account in Home Assistant made just for the assistant,** not an
  administrator's. The sign-in is kept on this Mac, and whoever got hold of it
  could do whatever that account can: every lock, camera and alarm in the house.
- **https,** if you've set Home Assistant up with it. Most homes use http, and then
  somebody already on your home network could read the sign-in.
- **Two labels in Home Assistant** (`protected_devices.py`): "Assistant off"
  leaves a thing out, and "Assistant protected" treats it like a camera. Use
  them for what the assistant can't know, like a smart plug a camera hangs from.
  Lights, fans and switches that look like they do something else ("garage
  opener", "freezer") are left out until you put them back in setup.

Opening something up later, or having less of it told to you, sends you a
security alert, in case it wasn't you. Your first answers don't. Switching an alarm
off counts too, and so does changing which sensor says you're out.

**What isn't a setting about the house, and why.** None of these says who's
allowed. They make your answers hold. It's still your code to change.

| Fixed | Where | Why |
|---|---|---|
| Somebody has to have asked, in that turn. To unlock, open, disarm, or change a camera, their words have to say what to do and to which one, or they get asked and say yes. "Unlock everything" isn't done | `home_basics.py`, `house_words.py` | Or an email, a television or a misheard word opens a door |
| What it reads can't work the house. The one honest limit: with both "Ask before acting" and "After outside text, acting needs fresh words" off, something it read could work a light, a fan, a blind, a switch or the thermostat, never the rest | `web_guard.py`, `brain.py` | It can't tell a good page from a bad one |
| Nothing is done late, sent twice, or answered from memory | `home_assistant.py` | A door mustn't unlock ten minutes after you gave up |
| It never says something happened unless it read it back | `home_assistant.py` | A wrong "locked" is worse than none |
| Background jobs can't touch the house, not even to look | `lockdown.py` | Nobody's there to ask |
| No code for a lock or an alarm is ever asked for, kept or sent | `home_basics.py` | It would end up in the kept conversation. Use the keypad, or set a default code in Home Assistant, which then works for whoever you said yes to |
| One thing at a time from a short list: never a scene, script or automation, and Claude's own connector for Home Assistant is refused everywhere | `home_assistant.py`, `household.py` | Any of them could do what you said no to |
| The sign-in goes only to the address and the certificate you said yes to | `home_assistant.py` | Anything on your network can say it's Home Assistant |
| Coming home, leaving, or an alarm going off never works anything by itself | `ha_events.py` | A sensor can be wrong, or fooled. What should happen by itself belongs in Home Assistant |
| The speaker says those two things and nothing else, and no conversation can make it talk | `home_speaker.py` | Everybody hears it |
| No answer is closed, and answers that can't be read close the whole house. Alarms are still told then. They're changed at the keyboard only | `house_rules.py`, `hooks.py` | So it's you who decides, not whoever is talking |

It hasn't been tried on a real Home Assistant yet, so try each lock and door
once while you're standing beside it.

**On a locked phone, "Hey" and its name gets plain questions only**
(`handsfree.py`, `locked_brain.py`). Hands-free is off until you pick
it from the phone's menu, and then setup asks what a locked phone may do. It also
takes a name made for it (`docs/hands-free.md`). We suggest:

- You switch it on with the phone unlocked. From then on it can do everything on
  the phone's menu, locked or not, until it's been quiet for ten minutes. Each
  answer starts the ten again.
- After that, a locked phone gets facts, spelling, sums and jokes, from
  something that has none of your notes and no idea who you are. The house, if
  you connected it, goes by your answers for a locked phone, above.
  Anything else asks you to unlock the phone, and what you said waits two
  minutes for you to send it.
- It answers aloud. Headphones in your ears don't count as unlocking it.

Without it, whoever picks up your phone, or stands near it, could have your mail
read out. Every part is yours to change in setup's phone step, up to a locked
phone doing everything on its menu, spending too if you put that there. We
wouldn't. Inside those ten minutes that's already so, for anyone who says its
name, so choose fewer if you leave your phone lying about. After an answer it
listens another minute without its name, so people talking nearby can be heard.
It's told to ignore what isn't meant for it and nothing here saves it, but
Claude Code's own record of the conversation, on this Mac, has it. That minute is
`follow_up_s`, under `hands_free` in `settings.json`; 0 is never.

**The phone gets in over your own Tailscale network, never the open internet**
(`phone_door.py`, `tailnet.py`). The door listens inside this Mac only, and
Tailscale carries your phone to it, signed in as you, and anybody else's signed
in as them. If Tailscale's public
kind, Funnel, is ever on for that address, the door shuts and you're told. It's
off until setup's phone step switches it on, which is the last thing that step
does, and it's off again whenever no phone is in. Without it, anyone who found the
address could try the door. Your Tailscale account is part of the lock, so
turn on two-step sign-in for whatever you sign in to it with. If this Mac has
other accounts, somebody on one could take the door's place while the
assistant is stopped, and see what the phone sends then.

**Each phone has its own key, and you say yes at the Mac**
(`devices.py`, `phone_pair.py`). The key is made in the phone and never leaves
it, every request is signed with it, and any phone can be taken off by itself.
Adding one takes a code from the Mac's screen, the same four digits on both
screens, and your yes; you get a security alert each time. It can't be done
from a conversation, a job or your own Claude Code, and not until an alert
could reach you away from the Mac. Without it, one stolen password would be
every phone. For a lost phone, take it off here and then remove it on
Tailscale's admin page too. Backups leave the phones out, so after getting a
Mac back from one you add them again.

**Somebody else's phone is on a Tailscale login of their own**
(`phone_pair.py`, `phone_door.py`, `setup_people.py`). The login has to be theirs: each request is checked against the
one that phone was added with, yours never counts on anybody else's phone, and two
people can't have the same one. Before there's a code you say what they may have,
the teams, news and stocks you follow included (they come with the briefing), and
every line is checked for anything it shouldn't have, then and again at your
yes. If that check fails later, their line stops until it's mended, but for a smoke,
gas or water alarm. You share this Mac with their login at Tailscale, and we recommend
saving the rule in `docs/phone.md` first, which keeps a share to the app's one door. Without
it, they could try whatever else this Mac has open to the network. Without the
rest, whoever has a phone here could be taken for you.

**At most three phones' conversations are open at once** (`phone_turns.py`).
Each takes a hundred megabytes of memory or more. The one that's been quiet longest
makes room, and it picks up where it was when it's asked again. The numbers are
`AWAKE_MOST` and `ROOM_S` there. Without it, a full house could slow this Mac to a
crawl.

**A question on your phone is answered on your phone** (`phone_turns.py`).
When it asks before doing something, only your answer to that question counts,
from the phone it asked, within five minutes. Saying something else instead
means no. Without it, a "yes" about one thing could go to another.

**What the phone hears is kept a day** (`phone_replies.py`). Each answer to
your phone, its sound too, stays on this Mac for a day, so a phone that loses
its signal gets the rest and nothing is done twice. It's in a folder no
conversation can open and backups leave out. Without it, a dropped call could
mean the same email sent again.

**In your phone's browser it can look, but what counts is yours to press**
(`browse_gate.py`, `phone_browser.py`). It opens only a site you just named, a
search in your own words, or a link on the page, and each one goes through the
same safety check as everything else. It presses a button only after pointing at
it and hearing your yes, one press to a yes, and never one that looks like it
buys, orders, sends or signs up, and nothing on a page that asks for a password,
a card or a code. It types only your words, only in a search box. While a page
it has read is open, it can't send, change or control anything else. Without
it, a page could talk it into doing something in your name. It goes by what a
page calls its buttons, and a dishonest page can lie, so look before you say yes.

**What's on your phone's screen is yours alone** (`phone_screens.py`). A
document, a picture or a panel goes only to a phone paired to you, and a phone
taken off, or moved to somebody else, gets none of it. It says something is up
only when the phone says so. Without it, one person's papers could open on
another's screen, or you'd be told you're looking at something that never came.

**The weather gets a town, never an address** (`place_lookup.py`,
`weather_here.py`). Setup turns a street address down, and what's kept and sent
is rounded to about half a mile. Without it, outside services learn where you
live.

**Traffic knows where home is, and nothing about who's asking** (`traffic.py`,
`tomtom_key.py`). A drive time needs your address, so this is the one place it's
asked for. Only the spot is kept, with the saved keys, in no setting, note, log or
backup. TomTom gets places and times, never a name or a reason, and no phone is
asked where it is. No more is asked in a day than keeps a month inside the free
amount. Without it, an outside company could learn who goes where, or you could get
a bill.

**A calendar is read by the program, not by Claude** (`trip_leave.py`). Anybody can
send an invitation, and its words could try to steer what reads them. So Claude
only passes on one question that's already written, the program reads the answer, and
an invitation you haven't answered doesn't count. A reminder from there goes to
the owner alone. Without it, a stranger's invitation could give orders, or your
appointments could show on the family's screen.

**The globe is somebody else's program, kept at arm's length** (`gev_globe.py`,
`gev_steer.js`, `globe_tool.py`). It runs only if every file in its folder is the
version this was tried with, it's given none of your keys but its own TomTom one, and
nothing in its folder is changed. Only this Mac reaches it, and what costs money by the
use is shut. The assistant can send it only the steps on a list, and never where anybody
is. What it says about the world counts as an outsider's words. Without it, an update
nobody had looked at could run here, or a ship's name could give orders.

**An alert email goes only to an address that's proved** (`alerts.py`). It goes
from your own account to the same address, over an encrypted connection or not
at all, and it's on only after a test you said arrived. Another adult's own
address counts only once they've read back a code that was sent there. Without
it, an alert could go to a stranger, or nowhere, and nobody would know.

**Who else hears an alert is your pick** (`household.py`, `alerts.py`). For each
other adult: security alerts, how the house was used, and the assistant itself
in trouble. We suggest none until you want it. You always hear all of them, and
only you clear a security alert: closing theirs closes only theirs. What's
personal is never in anybody's email but yours: theirs says to look in the app.
Without it, either nobody hears when you can't, or everybody hears everything.

**An alert is kept at until it has really reached you** (`alert_outbox.py`).
Each email is written down first and tried again until your mail service takes
it, for up to a week. One that's only saved in a list never counts as told.
Without it, one bad minute on your internet could lose the alert that mattered.

**Nothing leans on the phone app being open** (`phone_feed.py`,
`reminders.py`). An app made with a free Apple account can't be sent alerts
while it's closed, and it stops opening after seven days. So email carries
every alert, and any reminder of yours your phone hasn't said it's holding,
and you're told the day before the app runs out, on anybody's phone. An adult
hears about their own too, and a child's grown-ups about the child's. With a paid one, Apple can
carry them (`apns.py`), and email is still the backup: an alert is written down
as an email first, and that's called off only once Apple has taken the push for
every phone of yours. One about your safety is always emailed too, since a
phone somebody took would be the only thing told. Apple can read a push, so a
personal reminder's words and what a job found are never in one. Opening an alert on your
phone clears it, but one about your phones is cleared only at the Mac, so
whoever has a lost phone can't hide that it got in.

**One way to remind anyone** (`reminders.py`). Every reminder goes through
one runner that checks it went out. Gentle unless asked: once, and once more
the next day if nobody opened it. A personal one is seen by the person it's for
and whoever set it, and a child's by their grown-ups if you said so. Another
adult's isn't yours to read: if it doesn't go out, you hear whose it was and
never what it said. Whether any reach a child's phone, and set by whom, is your
answer. We suggest you, their grown-ups and the child, for family ones; the rest
show on the Mac. If somebody's phone hasn't picked up a personal one by its time,
an email or the Mac says something is waiting for them, never what.

**Its conversations ignore your own Claude Code settings**
(`brain.py`). A conversation uses only the notes folder's settings, never the
permissions you gave your own Claude Code elsewhere on the Mac. What you
allowed yourself isn't allowed to whoever is talking in the room.

**No backup holds a saved key, and none is sent unless it's private**
(`backups.py`). Saved keys and passwords are left out of both. Before each send
GitHub is asked whether the repository is still private and still the same one,
each file is looked through for passwords, and nothing there is ever written
over by force. Without it, one changed setting on github.com could put your
notes in front of everyone.

## The Mac itself

None of these is in the program. They're settings of your Mac, and the rest leans
on them. `docs/guide.md` says where each one is.

**The screen locks by itself, soon.** Anybody at your unlocked Mac can open your
notes, your files and Claude Code, which counts as you. No rule here stops that.
Without it, every wall above has a door beside it.

**FileVault stays on,** unless you're often away and need the assistant to come
back alone after a power cut. With it on, somebody has to type the Mac's password
first. Without it, whoever takes the Mac can read what's on it, the saved keys
included.

**Every key is in your password manager too.** No backup has them, and Apple lets
you download its push key only once. Without it, a broken Mac means making each
one again.

**A backup is opened now and then by you.** The assistant checks each one itself,
but only you can find out that you've lost the password.

**Before the program is changed, there's a way back** (`CLAUDE.md` in the
program's folder, which your own Claude Code reads). One change at a time, each
saved by itself. Without it, a change that went wrong has to be found by hand.

## What isn't ours to waive

Other people's terms: Anthropic's for your Claude plan (one plan shared by a
household is between you and them), Google's, Apple's and every service you
connect. And the license's conditions if you share a changed copy: under the
GNU Affero General Public License it stays under that license, with its
source. Before sharing one, see "For anyone changing this repo" in the
README.

Not legal advice. Nobody here is a lawyer.
