# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Whether the owner is out, busy, or has something in their ears.

It goes by what their own devices last said (device_picture.py), and only ever
says yes when it was heard. What asks it:

  house_rules.py   the owner's "while you're out" answers. Not knowing counts as
                   out there: what they closed for while they're out stays closed
  apns.py          whether a push may make a sound on their phone: not on a call,
                   nor in a Focus. It still goes, and is still there to read
  reminders.py     whether the speaker in the house is worth using, or they
                   wouldn't hear it there

Not knowing changes nothing for the last two: then it goes the usual way. No
message is ever dropped, held back or sent somewhere new because of this.

Nobody is told any of it, the model included: a no that comes from the owner
being out only says "right now" (house_rules.judge). Leaving or arriving never
works anything by itself.
"""
from __future__ import annotations

import time

from assistant import device_picture as picture, household

_ON = ("on", "true", "yes")
_HANDS_FREE = "bluetoothhfp"                  # how a phone's sound goes during a call
_CALL = (*_ON, "offhook", "ringing", "in_call", "in_communication", "receiver", _HANDS_FREE)
_EARS = (*_ON, "headphones", "headset", "bluetootha2dp", "bluetootha2dpoutput", "bluetoothle", _HANDS_FREE)      # an iPhone's own words for it, among others


def _is(what: str, words: tuple) -> bool:
    said = picture.reading(what, time.time())
    return said is not None and said.replace(" ", "") in words


def out() -> bool | None:
    """Whether the owner's phone is somewhere other than home, as last heard.
    None if that isn't known: a phone that went flat isn't that."""
    said = picture.reading(picture.WHERE, time.time())
    return None if said is None else said != "home"


def counts_as_out() -> bool:
    """For what's closed while they're out: not knowing is out."""
    return out() is not False


def keep_it_down(line: str | None) -> bool:
    """Whether a push to this line should make no sound: it's the owner's own,
    and they're known to be on a call or in a Focus."""
    if household.shared(line) or household.tier(line) != household.OWNER:
        return False
    return _is(picture.CALL, _CALL) or _is(picture.FOCUS, _ON) or _is(picture.EARS, (_HANDS_FREE,))


def wouldnt_hear_the_room(people: list[str]) -> bool:
    """Whether something said in the room is for nobody: it's for the owner
    alone, and they're known to be out, or to have something in their ears."""
    owner = household.owner()
    return owner is not None and people == [owner.id] and (out() is True or _is(picture.EARS, _EARS))
