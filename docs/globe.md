<!--
Copyright (C) 2026 Project Maintainers
SPDX-License-Identifier: AGPL-3.0-or-later
-->
# The globe

A live 3D Earth on the Mac's screen, that you steer by asking. It's off until you
switch it on.

The globe itself is **God's Eye View**, a free program by somebody else
(github.com/bilawalsidhu/gods-eye-view). It isn't part of the assistant and doesn't come
with it, and nobody here vouches for it. You put it on the Mac yourself, below. The
assistant starts it, turns it where you say, and puts it away.

**Not lived with yet, as of 2026-12-23.** Every kind of step was tried with the real
God's Eye View, in Chrome with no window, with no keys. Nobody has yet used it day to
day, by voice, or in Safari.

## What you can say

| Say | What happens |
|---|---|
| "Show me the Eiffel Tower on the globe, from the side" | It opens in the Mac's browser and flies there |
| "Closer", "turn it around", "straight down", "show me all of the Earth" | The view changes from where it is |
| "Turn on the planes and the clouds" | Layers: planes, satellites, launches, earthquakes, storms, radar, wind, lightning, undersea cables and more |
| "Draw the drive from Denver to Boulder" | A line on the map. Pins, arrows and outlines too |
| "Follow the space station" | It stays with one plane or satellite. A ship it only finds and flies to |
| "Make it black and white" | Its looks: retro, surveillance, thermal, anime, noir, snow, or normal |
| "Any earthquakes today?", "When does the space station come over Denver?" | An answer, with nothing put on the screen |

It says how far away it is, what's on, and what didn't work.

- **It's one screen, in a room.** Whoever asks moves it for everybody there. If the Mac is
  locked or another window is over it, the assistant says nobody can see it.
- **It isn't told where anybody is.** "Here" and "home" aren't places it knows. Name a town.
- **Its radio stays off** when the assistant is asked, because it plays out loud.
- **Its cars aren't real ones.** With a TomTom key they go as fast as the traffic does, but
  no one car is anybody's.
- **How long a drive takes** isn't its job. That's [Traffic](traffic.md).

## Putting God's Eye View on this Mac

About ten minutes, and about 520 MB. It has to be exactly the version the assistant was
tried with, because the steering leans on parts inside it that move from one version to
the next. Setup checks every file, and says so if one is different.

1. **Node, which it runs on.** If you don't have it, get version 26 from nodejs.org, with
   the installer for macOS. 24.14 or a later 24 works too.
2. **God's Eye View.** Paste this in Terminal, all of it, and press Return:

```
cd ~
curl -fL -o gods-eye-view.zip https://github.com/bilawalsidhu/gods-eye-view/archive/591f299d11f38a612629a274463196d57ae3862e.zip
unzip -q gods-eye-view.zip
mv gods-eye-view-591f299d11f38a612629a274463196d57ae3862e gods-eye-view
rm gods-eye-view.zip
cd gods-eye-view && npm ci
```

   The last line brings the packages it needs. It may warn about install scripts it left
   out. That's fine: the globe works without them.
3. **Switch it on.** In Terminal, in the assistant's folder: `./setup.sh open globe`. It
   looks at the folder, asks about the key below, opens the globe and flies it to the
   Grand Canyon. It's on once you say you saw that.

If you have God's Eye View already, in another folder, setup asks where. If yours is
another version, keep it, and put this one in a folder of its own.

**Don't update it by itself.** The assistant won't start a newer one until it has been
tried with it.

## Its keys

It works with none. Each of these adds something, and all of them are yours, from the
company named.

**TomTom, asked for in setup.** With it, the roads are colored by how they're really
moving. It's a key of its own, so what the globe asks for doesn't use up what
[drive times](traffic.md) needs. At my.tomtom.com, under **API & SDK Keys**, make another
one and call it "globe". It's kept with the assistant's other keys, and given to God's
Eye View when it starts. TomTom's price page said 200,000 traffic map pieces a month are
free, with no payment card, on 2026-12-23. God's Eye View stops itself at 6,000 a day.

**The rest go into God's Eye View itself.** With the globe open, press **Open the whole
app**, then **POWER UP** at the bottom right. It keeps them in a file in its own folder.

| Key | What it adds | What it costs |
|---|---|---|
| Cesium ion | Cities in 3D, from Google, and real hills | Free, for personal use |
| AISStream | Ships | Free |
| NASA FIRMS | Fires seen from space | Free |
| Mapillary | Photos from the street | Free |
| Google Maps | The same 3D cities, and Google's own place search | **By the use. Leave it out, or set a limit at Google first** |

Its own voice and its written summary, which cost money by the use, are shut off when the
assistant starts it.

## Who can move it

Anybody at the Mac, and you from your own phone. In a household, setup asks whether other
people's phones may too, children's included. The answer starts at no: they'd be changing
what's on a screen in another room, and it shows public road cameras, license plate
readers and military bases. Background jobs never have it.

What it says about the world has names in it that anybody may have written, like a
ship's. So after an answer like that, anything that matters needs your own fresh words,
the same as after a web page.

## What leaves the Mac

- **To the services God's Eye View uses:** the places you ask for, and which part of the
  Earth is on the screen. Places are looked up at OpenStreetMap-based services, or at
  Google with a key for it. The map comes from Esri and OpenStreetMap, or Google with a key,
  and planes, weather and the rest from dozens of public sources. Its own
  `DATA_SOURCES.md` lists them. They see this Mac's internet address.
- **To TomTom, with a key:** which map pieces are on the screen, when traffic is on.
- **To Claude:** what's said in the conversation, and what the globe says back.

Never who asked. Only this Mac can reach the globe, and other websites are turned away.
Another program running on this Mac could reach it, in any account.

## When it starts and stops

It starts when it's asked for. The first time takes a minute. It stops when nobody has
looked at it for an hour, when you switch it off, or when you type
`.venv/bin/python -m assistant.gev_globe stop`. While it runs it works the Mac's graphics
hard, so on a laptop, close its tab when you're done.

It uses ports 8871 and 8872 on this Mac. If something else has them, change `port` under
`globe` in `~/.assistant/settings.json`, and it uses that one and the next.

## When something's wrong

`.venv/bin/python -m assistant.system_check` says whether it can start, and why not. What
God's Eye View itself said is in `~/.assistant/globe/gods-eye-view.log`.

| What you see | What to try |
|---|---|
| "That isn't exactly the version" | It was updated, or a file in it changed. Move the folder to the Trash and do step 2 again. Its keys are in the file `.env` in there, so keep that one |
| The page is black, or never gets ready | Another browser. It opens in the one you picked in System Settings, and it needs 3D graphics (WebGL) |
| Planes or a layer show nothing | Its source may be down or want a key. The whole app says which |
| It went somewhere else with the same name | Say the state or the country too |

## Switching it off

`./setup.sh open globe`, and say no. It's put away within seconds, and setup asks whether
to take its TomTom key off the Mac too. To switch off the key itself, delete it at
my.tomtom.com.

To take God's Eye View off the Mac, move the folder `gods-eye-view` in your home folder
to the Trash. Any keys you gave it go with it, so delete those at their companies too.
Node stays until you take it off, by nodejs.org's own steps.
