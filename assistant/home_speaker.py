# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The one speaker in the house the owner picked, and the only things it says.

Two: a family reminder when it's due (reminders.py), not in quiet hours; and a
smoke, gas or water alarm, or the house's own alarm going off (ha_events.py),
at any hour. Everybody in earshot hears it, so nothing personal is ever said
there, and nothing the model wrote: it has no tool for this.

Home Assistant makes the voice and plays it (home_assistant.speak). It's always
one more way, never the only one: whatever it says is also on the Mac, and an
alarm also goes to the owner. What it says isn't written down.
"""
from __future__ import annotations

from assistant import flight_recorder, home_assistant as ha, house_rules, household
from assistant.vlog import log

MOST = 400
TRY = "This is a try, from setup. Family reminders are said here from now on."


def called() -> str:
    """What the speaker is called, or "" when there's none to use."""
    one = house_rules.read().speaker
    return str(one["name"]) if one and ha.state() == ha.READY else ""


def remind(text: str) -> bool:
    """A family reminder. Not in quiet hours: somebody may be asleep in there."""
    return not household.is_quiet() and _say("a reminder", text) == ""


def alarm(text: str) -> bool:
    """Something's wrong in the house, so at any hour."""
    return _say("an alarm", text) == ""


def a_try() -> str:
    """From setup, when the owner asked for it: "" once it was taken, or why not."""
    return _say("a try", TRY)


def _say(what: str, text: str) -> str:
    """"" once it was taken, or why not, in words. Never raises."""
    if not called():
        return "There's no speaker to use."
    try:
        took = ha.speak(" ".join(str(text or "").split())[:MOST])
        why = "" if took else "It was sent, but there was no answer." if took is None else "Home Assistant couldn't play it there."
    except ha.Trouble as e:
        why = str(e)
    except Exception as e:                    # it's one more way, so it never stops the others
        why = "It couldn't be said there."
        log(f"[speaker] something wasn't said in the house ({type(e).__name__})")
    flight_recorder.record(None, f"speaker: {what}", "said" if not why else f"not said: {why}")
    return why
