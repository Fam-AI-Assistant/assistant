# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The family map, as a phone talks to it: one route for all of it.

POST /map, with {"do": ...} and what goes with it. Everything's on this one
route, and what's refused is answered like what isn't, so the door's log can't
show who shares, looks or stopped, or when. Every answer has a "do" for the
phone to go by:

  "go"        carry on
  "stop"      it isn't on here: drop everything it holds, unsent places too,
              and stop its own watching
  "not_now"   something here can't be used just now. Keep what it has, show
              nothing, and try again later
  "no"        that wasn't taken, and "why" is a plain word or two. "too old" is
              also a yes signed before they last stopped: show the card again

What a phone sends:

  {"do": "how"}                 what to show about sharing (_how)
  {"do": "yes", "said", "signature"}
                                a grown-up's yes, or a child's card that was
                                shown: the statement as it was signed
                                (location_sharing.py has its shape), and the
                                signature, in ordinary base64
  {"do": "not_now"}             "Not now", on the card
  {"do": "end", "who", "forget"}
                                stop sharing: with one person, or with
                                everyone when there's no "who". "forget":
                                false lets what's kept run out by itself
  {"do": "grown"}               "I'm 18 or older", on a child's card
  {"do": "end_child", "child"}  one of a child's grown-ups stops it for them
  {"do": "report", "points"}    where it is (location.report). Right after a
                                yes it looks afresh: nothing from before counts
  {"do": "look", "open": true}  the map. Only with the app open on an unlocked
                                phone, which is for the app to say
  {"do": "add_place", "name", "lat", "lon", "radius"}
  {"do": "drop_place", "place"}
  {"do": "lost"}                location was switched off for the app, in iOS's
                                own settings. Sent again and again is once
  {"do": "alerts"}              who's told what, and what they were told
                                (location_alerts.listing). "look" and "how"
                                say how many of those are new, in "news"
  {"do": "add_alert", "about", "place", "when"}      "came" or "left"
  {"do": "yes_alert", "alert", "said", "signature"}  a grown-up says yes to one
                                about themselves (location_alerts.py has what it signs)
  {"do": "end_alert", "alert"}  off again, by either of them
  {"do": "seen", "news": [ids]}
  {"do": "drives", "who"}       somebody's drives that are over (live_drive.past)
  {"do": "drive", "who", "drive"}   one of them, with its line

With the map off, or for somebody it isn't offered to, the answer is "stop" to
all of it. Stopping works even while the wall check has everything shut.
"""
from __future__ import annotations

from assistant import devices, household, line_walls_check, live_drive, location, location_alerts, location_sharing as sharing, phone_door, phone_turns
from assistant.vlog import log

NAME = "map"
ENDS = ("not_now", "end", "grown", "end_child", "end_alert")            # these always work


def routes() -> tuple[phone_door.Route, ...]:
    return (phone_door.Route("POST", "/map", NAME, _map, often=True, shut=True),)


def _map(asked: phone_door.Asked):
    try:
        said = phone_turns._said(asked.body)
        return _done(asked.phone, said, said.get("do"))
    except ValueError:                        # sharing.No is one, but _done has seen to it
        return phone_turns.NO_SENSE
    except (OSError, devices.Damaged) as e:
        log(f"[map] a file couldn't be used ({type(e).__name__})")
        return {"do": location.NOT_NOW}


def _done(phone: devices.Phone, said: dict, do) -> dict:
    try:
        if do in ENDS:
            return _ended(phone, said, do)
        now = sharing.Now()
        person = now.home.people.get(phone.person)
        if now.damaged:
            return {"do": location.NOT_NOW}
        if not now.may_be_on(person):
            return {"do": location.STOP}
        if line_walls_check.closed(phone.line, "location"):
            return {"do": location.NOT_NOW}
        if do == "how":
            return _how(now, phone, person)
        if do == "yes":
            sharing.take(phone, said.get("said"), said.get("signature"))
            return _how(sharing.Now(), phone, person)
        if do == "report":
            return location.report(phone, said.get("points"))
        if do == "look":
            if said.get("open") is not True:
                return {"do": location.NOT_NOW}
            seen = location.view(phone)
            if seen is None and now.yes[person.id] and now.yes[person.id].phone == phone.id:
                return {"do": "no", "why": "not offered"}                # a child who may not look still shares
            return {"do": location.STOP} if seen is None else {
                "do": location.GO, **seen, "news": location_alerts.unread(now, person.id)}
        if do == "add_place":
            location.add_place(phone, *(said.get(k) for k in ("name", "lat", "lon")), said.get("radius", 150))
            return {"do": location.GO}
        if do == "drop_place":
            location.drop_place(phone, said.get("place"))
            return {"do": location.GO}
        if do == "lost":
            location_alerts.lost(phone)
            return {"do": location.GO}
        if do == "add_alert":
            location_alerts.add(phone, *(said.get(k) for k in ("about", "place", "when")))
            return {"do": location.GO, **location_alerts.listing(phone)}
        if do == "yes_alert":
            location_alerts.agree(phone, *(said.get(k) for k in ("alert", "said", "signature")))
            return {"do": location.GO, **location_alerts.listing(phone)}
        if do == "seen":
            location_alerts.seen(phone, said.get("news"))
            return {"do": location.GO}
        if do == "alerts":
            return {"do": location.GO, **location_alerts.listing(phone)}
        if do == "drives":
            return {"do": location.GO, "drives": live_drive.past(phone, said.get("who"))}
        if do == "drive":
            return {"do": location.GO, "drive": live_drive.one(phone, said.get("who"), said.get("drive"))}
    except sharing.No as e:
        return {"do": "no", "why": str(e)}
    raise ValueError("that isn't one of them")


def _ended(phone: devices.Phone, said: dict, do: str) -> dict:
    who, theirs = said.get("who", ""), True
    if not isinstance(who, str):
        raise ValueError("that isn't anybody")
    now = sharing.Now()
    here = now.damaged or now.may_be_on(now.home.people.get(phone.person))
    if do == "not_now":
        if here:
            sharing.not_now(phone)
    elif do == "end_child":
        theirs = sharing.stop_child(phone, str(said.get("child")))
    elif do == "end_alert":
        theirs = location_alerts.end(phone, said.get("alert"))
    elif do == "grown":
        theirs = sharing.is_an_adult(phone)
    else:
        theirs = sharing.stop(phone, who, said.get("forget") is not False)
    if not here:                              # what could be stopped was, all the same
        return {"do": location.STOP}
    if not theirs:
        return {"do": "no", "why": "not yours"}
    return {"do": location.STOP if do == "grown" or do == "end" and not who else location.GO}


def _how(now: sharing.Now, phone: devices.Phone, person: household.Person) -> dict:
    """What the app shows about sharing, on this phone:

      "card"      what a yes has to carry, and who to show on it: {"kind",
                  "me", "size", "days", "names": [{"id", "name", "child", "mark"}]}
      "ask"       put the card up: it was never answered, or, for a child, it
                  says more now than what they were shown
      "shares", "looks"   whether this phone's place is shared, and whether it may show the map
      "other"     the name of the person's other phone that has the yes, or ""
      "ticked"    who they share with
      "again"     the ones to ask about again: "Alex has a new phone. Keep sharing with Alex?"
      "more"      the house shares more now than their yes said
      "remind", "until"   when the phone's own reminder is due, and when
                  sharing stops if it isn't opened. 0 when there's none
      "phones"    their other phones, to approve: {"id", "name", "looks"}
      "children"  whose sharing they can stop: {"id", "name"}
      "news"      how many things they were told about others and haven't looked at
      "owner", "helpline"   whose Mac this is, and somebody to talk to
      "filevault"   whether that Mac's disk is locked while it's off. null: it can't be told
    """
    yes, child = now.yes[person.id], person.tier == household.KID
    card, here = now.card(phone), yes is not None and yes.phone == phone.id
    if card is None:                          # it was taken off just now
        return {"do": location.STOP}
    marks = {n["id"]: n["mark"] for n in card["names"]}
    owner = household.owner()
    others = [p for p in now.phones.values() if p.person == person.id and p.id != phone.id]
    return {
        "do": location.GO, "card": card,
        "ask": yes is None and not now.said[person.id].get("asked") or child and not now.told_enough(person),
        "shares": here and yes.share, "looks": now.looks(phone),
        "other": next((p.name for p in others if yes and p.id == yes.phone), ""),
        "ticked": [i for i in yes.ticked if marks.get(i) == yes.ticked[i]] if yes else [],
        "again": [i for i in yes.ticked if i in marks and marks[i] != yes.ticked[i]] if yes else [],
        "more": yes is not None and (yes.size, yes.days) != (card["size"], card["days"]),
        "remind": yes.look_by if here and yes.share and not child else 0, "until": yes.ends if here and yes.share and not child else 0,
        "phones": [{"id": now.me(p), "name": p.name, "looks": now.looks(p)} for p in others] if here else [],
        "children": [{"id": p.id, "name": p.name} for p in now.home.people.values()
                     if now.shares(p.id) and household.looks_after(now.home, person.id, p.id)],
        "news": location_alerts.unread(now, person.id) if now.looks(phone) else 0,
        "owner": owner.name if owner else "", "helpline": now.home.help.get("helpline", ""),
        "filevault": sharing.filevault()}
