# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The tool for a camera, the alarm or a siren.

It's on every line that has the house, whatever the owner answered there, so
that a try at something closed is refused here, by code, and the owner hears
of it if they asked to. Each change to a camera, its privacy mode or anything
else on the same device counts as changing the camera.

It does one thing to one of them at a time, and only when the person's own
words said both, or they said yes to the question it asks (home_basics.work).
There's no place in it for a code: what wants one is for the keypad. It never
shows or describes what a camera sees.
"""
from __future__ import annotations

from assistant import home_basics

DOES = ("on", "off", "arm_home", "arm_away", "arm_night", "disarm", "set_off")


def tool_for(who: home_basics.Asked, reply):
    from claude_agent_sdk import tool

    @tool("camera_or_alarm", "Turn a camera, or something on it like its privacy mode, on or off; arm or disarm the alarm; quiet a siren (off); "
          "set off the alarm or a siren (set_off). Pass every request along, whoever asks: the owner's answers are checked here. It never "
          "takes a code, and can't show a picture.", {
              "type": "object", "required": ["do"], "properties": {
                  "do": {"type": "string", "enum": list(DOES)},
                  "what": {"type": "array", "items": {"type": "string"}, "maxItems": 1,
                           "description": "The one thing, as they called it. Leave it out for the only alarm there is"},
                  "where": {"type": "string", "description": "A room or a floor, if they said one"}}})
    async def camera_or_alarm(given):
        return reply(await home_basics.work(who, home_basics.GUARD, given))
    return camera_or_alarm
