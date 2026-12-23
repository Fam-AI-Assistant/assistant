# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What each thing in the house is, so the owner's answers can be kept to.

It's sorted from Home Assistant's own lists every time, never from one kept by
hand, so a new camera is covered by itself. First match wins:

  a lock             even one on a device with a camera in it
  a way in           a garage door, a gate, or another door or motorized window, by
                     its kind or its name; and any cover that doesn't say what it is
  a blind            and shades, curtains, shutters and awnings
  a thermostat
  a camera, an alarm or a siren, with every switch and light on the same device,
                     on the parts and twins Home Assistant links to it, and the
                     switches of the hub it hangs from
  a light, fan or switch

Anything else doesn't exist for the assistant. This only says what a thing is.
What may be done with it, and by whom, is the owner's answer (house_rules.py).

Some lights, fans and switches are left out at first, each with its reason,
since what they really work can't be told. The owner can put one back in setup,
as an everyday thing or as a way in. Two labels in Home Assistant tighten it:
"Assistant off" leaves a thing out, "Assistant protected" has it treated like a
camera too. No label loosens anything: anybody with a sign-in there can set one.

What it can't know: that a smart plug feeds a camera, or that a switch is
really a script. The labels are for those.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

LOCK, GARAGE, GATE, DOOR = "lock", "garage", "gate", "door"
BLIND, THERMOSTAT, LIGHT, FAN, SWITCH = "blind", "thermostat", "light", "fan", "switch"
CAMERA, ALARM, SIREN, GUARD = "camera", "alarm", "siren", "guard"      # GUARD: something else on an alarm's or a siren's device
WAYS = (GARAGE, GATE, DOOR)
GUARDED = frozenset({CAMERA, ALARM, SIREN, GUARD})
EVERYDAY = "everyday"                         # how a left-out thing can be put back, besides as one of WAYS
PUT_BACK = (EVERYDAY, *WAYS)

ID = re.compile(r"[a-z_]{1,40}\.[a-z0-9_]{1,200}")
_PLAIN = {"light": LIGHT, "fan": FAN, "switch": SWITCH}
_WATCHES = {"camera": CAMERA, "alarm_control_panel": ALARM, "siren": SIREN}
# The only kinds of thing ever sorted. A scene, a script, a button or a valve isn't here, so it can't be reached.
DOMAINS = frozenset({"lock", "cover", "climate", *_PLAIN, *_WATCHES})
NOT_ITSELF = frozenset({"group", "switch_as_x", "template"})
NETWORK = frozenset("unifi tplink_omada fritz asuswrt mikrotik netgear netgear_lte opnsense keenetic_ndms2 ruckus_unleashed synology_dsm "
                    "qnap proxmoxve portainer truenas glances hassio adguard pi_hole nextdns nut apcupsd eero".split())
APPLIANCES = frozenset("home_connect lg_thinq smartthinq_sensors miele whirlpool ge_home electrolux_status hon roborock roomba "
                       "liebherr anova".split())
# A relay that works a garage door looks like any other switch. Lights don't go by name, or "front door light" would be gone.
_NOT_BY_NAME = re.compile(r"(?<!out)(?<!in)door|gate(?!way)|garage|opener|\block|unlock|alarm|siren|camera|motion|record|privacy|freezer|fridge|"
                          r"refrigerat|sump|router|gateway|modem|server|\bnvr\b|\bnas\b", re.I)
_COVERS = {"garage": GARAGE, "gate": GATE, "door": DOOR, "window": DOOR}
_SHADES = frozenset({"blind", "shade", "curtain", "shutter", "awning"})
_SAYS_SHADE = re.compile(r"\b(?:blind|shade|curtain|drape|awning)s?\b", re.I)
_WAY_BY_NAME = ((re.compile(r"garage", re.I), GARAGE), (re.compile(r"\bgates?\b", re.I), GATE), (re.compile(r"(?<!out)(?<!in)door", re.I), DOOR))
_OFF, _PROTECTED = "assistant off", "assistant protected"
HIDDEN = "Home Assistant hides it"


@dataclass(frozen=True)
class Thing:
    id: str
    name: str
    kinds: frozenset                          # one, or several for a group or a labelled thing: every one of them counts
    area: str = ""                            # names, as the owner calls them
    floor: str = ""
    members: tuple = ()                       # a group's single things, all the way down
    back: bool = False                        # left out at first, put back in by the owner
    alone: bool = True                        # False: hidden, so only reached through a group it's in

    @property
    def domain(self) -> str:
        return self.id.partition(".")[0]


@dataclass(frozen=True)
class Sorted:
    things: dict                              # {which: Thing}
    left: dict                                # {which: (its name, why)}: what the owner can put back in


def _families(devices: dict) -> dict[str, str]:
    """{a device: one name for it with its parts, its twins and what it's a part of}."""
    top = {d: d for d in devices}

    def root(d: str) -> str:
        while top[d] != d:
            d = top[d]
        return d
    for d, about in devices.items():
        for other in (about.get("part_of"), *(about.get("twins") or ())):
            if other in top:
                top[root(d)] = root(other)
    return {d: root(d) for d in devices}


def _cover(kind: str, name: str) -> str:
    if kind in _COVERS:
        return _COVERS[kind]
    if not _SAYS_SHADE.search(name):          # some garage doors say they're a shutter
        for word, what in _WAY_BY_NAME:
            if word.search(name):
                return what
    return BLIND if kind in _SHADES else DOOR


def sort(lists: dict, back: dict | None = None) -> Sorted:
    """Everything the assistant could be asked about, and what was left out.
    `back` is what the owner put back in: {which: EVERYDAY or one of WAYS}."""
    things = lists.get("things") if isinstance(lists, dict) else None
    if not isinstance(things, dict):
        return Sorted({}, {})
    back, bare = back or {}, bool(lists.get("bare"))      # bare: only how things are could be read, not the lists
    devices, areas = lists.get("devices") or {}, lists.get("areas") or {}
    floors, labels = lists.get("floors") or {}, lists.get("labels") or {}
    family = _families(devices)

    def fam(eid: str) -> str:
        d = things[eid].get("device") or ""
        return family.get(d, d)

    def having(*domains: str) -> set[str]:
        return {fam(e) for e in things if e.partition(".")[0] in domains} - {""}

    cameras, alarms = having("camera"), having("alarm_control_panel", "siren")
    # What hangs from a camera is part of it. So are the switches of the hub a camera or an alarm hangs from, but not
    # the other things on that hub.
    cameras |= {family[d] for d, about in devices.items() if family.get(about.get("via")) in cameras}
    camera_hubs = {about.get("via") for d, about in devices.items() if family[d] in cameras}
    alarm_hubs = {about.get("via") for d, about in devices.items() if family[d] in alarms}
    doors = having("lock") | {fam(e) for e, t in things.items() if e.startswith("cover.")
                              and _cover(str(t.get("kind") or ""), str(t.get("name") or "")) != BLIND} - {""}

    def where(t: dict) -> tuple[dict, dict]:
        device = devices.get(t.get("device")) or {}
        return device, areas.get(t.get("area") or device.get("area")) or {}

    def labelled(t: dict) -> set[str]:
        return {" ".join(str(labels.get(x) or x).replace("_", " ").split()).casefold()
                for of in (t, *where(t)) for x in of.get("labels") or ()}

    def alone(eid: str, t: dict) -> tuple[str, str]:
        """(what it is, why it's left out at first): one of them, or neither when it doesn't exist here."""
        domain, name, device = eid.partition(".")[0], str(t.get("name") or ""), t.get("device") or ""
        if domain == "lock":
            return LOCK, ""
        if domain == "cover":
            return _cover(str(t.get("kind") or ""), name), ""
        if domain == "climate":
            return THERMOSTAT, ""
        if domain in _WATCHES:
            return _WATCHES[domain], ""
        if device and (fam(eid) in cameras or device in camera_hubs):
            return CAMERA, ""
        if device and (fam(eid) in alarms or device in alarm_hubs):
            return GUARD, ""
        if eid in back:
            return _PLAIN[domain] if back[eid] == EVERYDAY else back[eid], ""
        if bare:                              # what a switch works can't be told without the lists
            return ("" if domain == "switch" else _PLAIN[domain]), ""
        platform = str(t.get("platform") or "")
        why = ("it isn't in Home Assistant's own list" if not t.get("listed") else
               "Home Assistant calls it a setting of something else" if t.get("setting") else
               "it stands in for something else" if platform in NOT_ITSELF else
               "it's part of a lock or a way in" if device and fam(eid) in doors else
               "it's part of network gear or a server" if platform in NETWORK else
               "it's part of an appliance" if platform in APPLIANCES else
               "its name says it may work something that matters" if domain == "switch" and _NOT_BY_NAME.search(name) else "")
        return ("", why) if why else (_PLAIN[domain], "")

    found, left, waiting = {}, {}, {}         # waiting: groups, once everything single is known
    for eid, t in things.items():
        domain = eid.partition(".")[0]
        if domain not in DOMAINS or not ID.fullmatch(eid) or t.get("disabled") or bare and domain in ("cover", *_WATCHES):
            continue
        said = labelled(t)
        if _OFF in said:
            continue
        area = where(t)[1]
        about = (str(t.get("name") or "") or f"a {domain}".replace("_", " "), str(area.get("name") or ""),
                 str(floors.get(area.get("floor")) or ""))
        extra = frozenset({CAMERA}) if _PROTECTED in said else frozenset()
        hidden = bool(t.get("hidden")) and eid not in back
        if t.get("group") or t.get("members"):
            if not hidden:
                waiting[eid] = about, extra
            continue
        what, why = alone(eid, t)
        if hidden and what in _PLAIN.values():
            why = HIDDEN
        if why:
            left[eid] = about[0], why
        if what:                              # a group often hides what's in it, and still works it
            found[eid] = Thing(eid, about[0], frozenset({what}) | extra, *about[1:], back=eid in back, alone=not hidden)

    def leaves(eid: str, above: tuple = ()) -> list[str]:
        """The single things in it, or none if any of them can't be told."""
        if eid in found:
            return [eid]
        parts = [leaves(m, (*above, eid)) for m in things[eid].get("members") or ()] if eid in waiting and eid not in above else []
        return [x for part in parts for x in part] if parts and all(parts) else []
    groups = {}
    for eid, (about, extra) in waiting.items():
        single = tuple(dict.fromkeys(leaves(eid)))
        if single:
            groups[eid] = Thing(eid, about[0], frozenset().union(*(found[x].kinds for x in single)) | extra, *about[1:],
                                members=single, back=any(found[x].back for x in single))
    return Sorted({**found, **groups}, left)


def kinds(everything: Sorted) -> set[str]:
    """Every kind of thing this house has."""
    return {k for t in everything.things.values() if t.alone for k in t.kinds}
