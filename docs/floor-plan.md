<!--
Copyright (C) 2026 Project Maintainers
SPDX-License-Identifier: AGPL-3.0-or-later
-->
# Build your own floor plan

A picture of your own floors in Home Assistant: the lights that are on glow in the
right rooms, and a tap works them. You bring the measurements, and your own Claude
Code draws it and writes what Home Assistant needs.

**Nothing of this comes with the assistant.** No plan, picture or code for it is in
the program, so it's yours from the first line. It's seen in Home Assistant, in a
browser or its own app, not in the orb or the assistant's phone app.

**Nobody has followed this page yet,** though the way of doing it has worked. Start with one room, and see that room work before you do the rest.

1. [What it takes](#1-what-it-takes)
2. [Know this first](#2-know-this-first)
3. [Gather what you have](#3-gather-what-you-have)
4. [A folder for it](#4-a-folder-for-it)
5. [The flat plan, and checking it](#5-the-flat-plan-and-checking-it)
6. [Which light is where](#6-which-light-is-where)
7. [How it should look](#7-how-it-should-look)
8. [Putting it in Home Assistant](#8-putting-it-in-home-assistant)
9. [Keeping it right](#9-keeping-it-right)

## 1. What it takes

| What | What it costs |
|---|---|
| Home Assistant, with your lights in it, and an administrator's sign-in to it | Free, if you have it running |
| Your own Claude Code, the one that installed the assistant | Part of your Claude plan. Drawing takes many tries, so do it when you have plan left |
| Measurements: a drawing, a scan, or a tape measure | Yours to get |
| A picture service to redraw it, only if you want it to look painted | Theirs to say, usually cents a picture. Check first |
| Your time | An afternoon for one plain floor. Much more for a handsome one |

The assistant doesn't have to be connected to your house for this.

## 2. Know this first

- **It's a map of your home.** It shows how to get in and who sleeps where. Keep
  people's names, alarm panels, cameras, safes and where keys hang out of the pictures. Don't put it
  anywhere public.
- **Your drawings go to Claude** when Claude Code looks at them, and to a picture
  service if you use one.
- **The assistant's rules don't hold here.** What you answered about who may do what is
  only for asking the assistant. On a Home Assistant screen, whoever is standing there
  can do what that screen's account can. So on a tablet on the wall, leave out the
  locks, garage doors, gates, cameras and the alarm, and sign it in with an account of its own
  that isn't an administrator's. Hiding a page in Home Assistant doesn't close what's
  on it.
- **A builder's or an agent's drawing belongs to them.** Measure from it at home. Don't
  pass it on, or a picture made from it.

## 3. Gather what you have

One of the first three is enough. More makes it truer.

- **A drawing with sizes on it:** from the builder, the sale, or the town's permit
  office. Photograph it flat, from straight above, in good light.
- **Your own sketch and a tape measure.** Pencil is fine. For each room write how long
  and how wide, and where the doors and windows are. Measure one long wall right
  through the house too, to check the rest against.
- **A scan from a phone.** Several apps walk you round a room and save a model of it
  (as GLB, USDZ or OBJ). Take one of the whole floor and one of each room. The whole
  floor says where the rooms sit, and each room has the detail. Phones with a LiDAR
  scanner do this best. Read where the app sends your scan before you use it.
- **A photo of each room,** if you want the furniture in.

**Houses are often built as a mirror image of the drawing.** Stand at your front door
with it and look: is the kitchen on the side it says?

Would you rather draw it yourself? Sweet Home 3D (sweethome3d.com) is free, runs on a
Mac, and lets you draw walls over a picture of a plan. Use what it makes as your
drawing here, or as the finished picture.

## 4. A folder for it

Give it a folder of its own. In the program's folder, an update would trip over it. In
the assistant's notes, anybody who may ask about the notes could ask about it.

    mkdir -p ~/"Floor plan"
    cd ~/"Floor plan"
    claude

Put your drawings, scans and photos in there. Then tell Claude Code this, in your own
words or these:

> I want a floor plan of my home for a Home Assistant dashboard, starting with one
> floor. Read `~/assistant-app/docs/floor-plan.md` first. What I have is in this
> folder. Don't guess a size: if you can't tell, ask me. Show me each step before you
> go on. Don't sign in to anything of mine, and don't send my drawings anywhere without
> asking.

Say yes when it asks to read that page. It doesn't need Home Assistant's password, or the
sign-in the assistant has. Everything that goes into Home Assistant, you put there.

## 5. The flat plan, and checking it

First comes a plain plan from straight above: walls, doors, windows, room names and
sizes. **Everything after this is laid on top of it, so a wall in the wrong place now
is wrong in every picture later.**

Ask for:

- One floor at a time, drawn to scale by a small program it keeps in the folder, so a
  change is a number and not a new drawing.
- Rooms that share a wall sharing one line, with no gaps between them.
- A list of which sizes were measured, which were read off the drawing and which it
  worked out.
- From scans: the whole-floor scan as the frame, each room fitted into it, and how well
  each one fitted. Scans are the tape measure here, not the picture. They're lumpy to
  look at.

**Check it yourself, walking through the house with it:**

- The long wall you measured is as long as the plan says.
- The front door, the stairs and the garage are on the right sides.
- Every door opens into the room it should.
- Nothing is left over: a gap between two rooms is a closet, a pipe or a mistake.

Mark it with a pen, photograph it and hand it back, until it's right.

## 6. Which light is where

Home Assistant knows your things by ids, like `light.kitchen_ceiling`. To get the list,
open *Settings*, *Tools*, *Template* in Home Assistant (older versions call it
*Developer tools*), clear the box, and paste this:

    {% set kinds = ['light', 'switch', 'fan', 'cover', 'climate'] -%}
    {% for a in areas() -%}
    {% for e in area_entities(a) if e.split('.')[0] in kinds -%}
    {{ area_name(a) }} | {{ state_attr(e, 'friendly_name') }} | {{ e }}
    {% endfor -%}
    {% endfor %}

It only looks. Copy what comes out and paste it to Claude Code, and have it keep that as
`devices.txt` in your folder. A thing in no room isn't in the list, so give it one in
Home Assistant first.

It lists more than you want: a light strip can be a dozen lines. Cross out what you
don't need. Then print the flat plan, walk round, switch each light on, and write its
name where it hangs. That finds the switch that's named for the wrong room too.
Photograph the marked plan, put it in the folder, and tell Claude Code it's there: that's
how it knows where each glow and each icon goes.

## 7. How it should look

Pick one. You can start with the first and change later, since the plan underneath
stays the same.

| | What it is | What to know |
|---|---|---|
| **Flat** | The plan itself, in color | Quickest, and easy to read on a phone |
| **A dollhouse** | The floor seen from a corner, the near walls cut low, simple furniture, drawn by the program from the plan | Many tries. Everything still lines up, since it's all worked out from one plan |
| **Painted** | A picture service redraws the dollhouse | Handsomest. It moves things a little and makes some up, so check it against your home |

**The one rule that makes it work: every picture is the same size and the same view.**
There's one picture of the floor with the lights off. For each light there's another,
see-through everywhere but where that light falls. Home Assistant lays them on top of
each other. If they're all the same size, they line up by themselves.

So ask for:

- `day.png` and `night.png`, the whole floor with no lights on.
- One see-through picture for each light, called after its id, with only its glow,
  stopped at the walls of its room.
- `blank.png`, see-through all over, for a light that's off.
- One more with everything on, for you to look at.

If a picture service paints it, have it paint **one** picture. Then have Claude Code make
the night picture and every glow from that one with its program. Asked for each one,
the service draws a slightly different house every time.

## 8. Putting it in Home Assistant

**The pictures.** They go in a folder inside `www`, in Home Assistant's own settings
folder (`/config`). Tell Claude Code how your Home Assistant was installed, and it can
say how files get there. On Home Assistant's own box, or its own system, the usual ways
are two of its add-ons (newer versions say *Apps*): *File editor*, which takes files in
the browser, or *Samba share*, which shows `/config` in the Finder. If there was no `www` folder before, restart Home Assistant
once.

**A picture in `www` opens without signing in,** for anybody who can reach your Home
Assistant and knows the address. So give the folder a name nobody would guess, and use
that instead of `floor-7k2q` below.

**The page.** Make a new one, so nothing you have can break: *Settings*, *Dashboards*,
*Add dashboard*. Open it and edit it. Set the page's view type to *Panel*, or the plan
sits in a narrow column, and make a page for each floor. Then add a card, choose the one for writing it yourself
(*Manual*), and paste what Claude Code wrote. For one floor with one light it looks
like this:

```yaml
type: picture-elements
image: /local/floor-7k2q/night.png?v=1
elements:
  # The day picture covers the night one while the sun is up.
  - type: conditional
    conditions:
      - condition: state
        entity: sun.sun
        state: above_horizon
    elements:
      - type: image
        image: /local/floor-7k2q/day.png?v=1
        tap_action: {action: none}
        style: {left: 50%, top: 50%, width: 100%, pointer-events: none}
  # One of these for each light: its glow.
  - type: image
    entity: light.kitchen_ceiling
    image: /local/floor-7k2q/blank.png?v=1
    state_image:
      "on": /local/floor-7k2q/light.kitchen_ceiling.png?v=1
      "off": /local/floor-7k2q/blank.png?v=1
    tap_action: {action: none}
    style: {left: 50%, top: 50%, width: 100%, pointer-events: none}
  # And one of these, after all the pictures: what you tap.
  - type: state-icon
    entity: light.kitchen_ceiling
    tap_action: {action: toggle}
    hold_action: {action: more-info}
    style: {left: 32%, top: 41%}
```

- **The last two numbers** say where the icon sits: how far from the left, and from the
  top. Its program knows them from the plan.
- **`pointer-events: none`** lets a tap through the pictures to the icon.
- **`"on"` and `"off"`** keep their quotes, or Home Assistant reads them as yes and no.
- **For a lock or a garage door,** if you want one on your own phone's page: use
  `more-info` for the tap, so one touch only opens a card about it.
- **For a camera,** on your own page only: a `state-icon` with the camera's id (it begins
  with `camera.`) and `more-info` for the tap. Touch it and Home Assistant shows what the
  camera sees. Whoever can open the page can look, so think about who that is, and about a
  camera indoors most of all. The assistant itself never shows a camera's picture.
- **A glow made for the night can look too strong by day.** If so, have it make a second,
  gentler set, and put those with the day picture.

**Check:** switch the light on at the wall. The room glows on the page within a second or
two. Tap the icon, and it goes off in the room. Do that for each one.

| What you see | What to try |
|---|---|
| No picture at all | Restart Home Assistant, if `www` was new. Then open the picture's own address in a browser: `/local/` stands for the `www` folder |
| The old picture, after you changed it | Put `?v=2` at the end of every address, then `?v=3` the next time. Browsers and phones keep the old one for weeks |
| The room never glows | The id is wrong, or was changed: look it up as in part 6 |
| It glows, but not where the lamp is | That picture isn't the same size as the others |
| A tap does nothing | A picture lies over the icon: the icons come last in the list, and every picture has `pointer-events: none` |
| The icon shows a warning | Home Assistant can't reach that light, here or anywhere |

## 9. Keeping it right

- **Back it up.** The assistant's own backups don't have this folder, and neither has the
  program. A copy on a drive will do. Home Assistant's backups have what you put in
  Home Assistant.
- **A new lamp or a moved one:** open Claude Code in the folder and say so. It changes the
  list, draws the one picture and gives you the card again.
- **If you change a light's id in Home Assistant,** change it here too, or its room stays
  dark on the plan.
- **Before you paste a new card,** keep the old one: open it in the editor, copy all of it
  into a file, and you can always put it back.
- **To take it off,** delete the page in Home Assistant, then its folder in `www`.
