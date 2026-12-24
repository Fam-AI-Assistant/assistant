# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The few things said to the program itself, not to the conversation.

Each is an exact phrase said (or typed) on its own, and code does it before
the model hears anything, so it works the moment it's said and nothing in a
page, an email or a job's report can set it off:

  clear the session       starts the conversation over (the record of what was
                          said is kept; the assistant just doesn't carry it on)
  compact the session     sums the conversation up now, so answers come quicker
  go deep / go fast       the model for harder work, or the everyday one
  set effort to high      low, medium, high or max; "set effort to normal" is
                          back to what the settings say
  usage report            how much of the Claude plan is used
  mute yourself, unmute yourself, say that again, stop talking
                          the same as the orb's buttons (main.MacLine). On a
                          phone (phone_turns.PhoneLine) muted means its answers
                          come as words only
  stop sharing my location  nobody sees where they are any more, and what was
                          kept of it is deleted (location_tool.py). On a phone;
                          nothing keeps that it was said. Starting is never out loud
  show the conversation, hide the conversation, close that, make that bigger
  or smaller, move that to the other screen, put that back beside the orb
                          the orb's panels, at the Mac, while one's there. With
                          none, it's for the conversation like anything else.
                          "The pictures", "the plan meters" and "the looks" are
                          panels too, when there's something to show in them
  make the orb green, make the orb bigger or smaller, more or less see-through,
  faster or slower, put the orb back to normal, change how you look
                          how the orb looks (looks.py), at the Mac, while it's
                          there to be seen. The last opens sliders for it

A model or an effort chosen this way lasts for the day's conversation, never
longer, and changes no setting: a new day, someone else's line or a restart is
back on the settings.

Who may: clearing, compacting, and going back to the everyday model or effort
are anyone's on their own line and at the Mac, where the conversation is
everybody's. The deep model and an effort level use up the owner's plan
faster, so they're the owner's, and anybody's the owner switched them on for
("deep_model"); at the Mac only while the owner's answer there says nobody
else uses it (household.only_owners_mac). A child who hasn't got them isn't
told about them, and saying one gets a kind no. The
plan's numbers are the owner's too; the Mac says them only if they switched on
showing them there ("show_usage"). Both are read fresh each time.
"""
from __future__ import annotations

import asyncio
import re
import time

from assistant import config, household, line_walls_check, looks, usage_gate, usage_log, usage_meters
from assistant.vlog import log

EFFORTS = tuple(e for e in config.CHOICES["effort"] if e)
_WHAT = r"(?:the |this |our )?(?:session|conversation|context)"
_TO = r"(?:(?:go |switch |change )?(?:back )?to |use )?(?:the )?"
_PHRASES = {verb: re.compile(p) for verb, p in {
    "clear": rf"clear {_WHAT}|(?:start )?(?:a )?(?:new|fresh) (?:session|conversation)|(?:a )?fresh slate",
    "compact": rf"compact {_WHAT}",
    "deep": rf"go deep|switch to deep|{_TO}deep model",
    "fast": rf"go fast|switch to fast|{_TO}(?:fast|everyday) model",
    "usage": r"(?:give me |show me )?(?:the |a )?usage report",
    "mute": r"mute yourself",
    "unmute": r"unmute yourself",
    "replay": r"(?:say|repeat|replay) that again|(?:repeat|replay) that",
    "stop": r"stop talking",
    "unshare": (r"stop (?:sharing|showing|sending) (?:my location|where i am)(?: (?:with|to) (?:everybody|everyone|anybody|anyone))?|"
                r"(?:stop|turn off|switch off) (?:my )?location sharing|(?:turn|switch) (?:my )?location sharing off"),
}.items()}
_NAMED = {"the conversation": "conversation", "the chat": "conversation", "the pictures": "pictures",
          "the plan meters": "usage", "the usage meters": "usage", "the looks": "looks"}
_WHICH = {**_NAMED, "the document": "document"}
_THAT = rf"(?P<which>that|this|the panel|{'|'.join(_WHICH)})"
_PANELS = {do: re.compile(p) for do, p in {
    "show": rf"(?:show|open|bring up|pull up)(?: me)? (?P<which>{'|'.join(_NAMED)})",
    "close": rf"(?:close|hide|put away) {_THAT}|(?:put|take) (?P<that>that|this) (?:away|down)",
    "bigger": rf"make {_THAT} (?:bigger|larger)",
    "smaller": rf"make {_THAT} smaller",
    "move": rf"(?:move|put) {_THAT} (?:to|on|onto) the other screen",
    "back": rf"put {_THAT} back(?: (?:beside|by|next to) the orb)?",
}.items()}
_ORB = r"(?:the orb|yourself)"
_LOOKS = {do: re.compile(p) for do, p in {
    "color": rf"(?:make|turn|change) {_ORB} (?:to )?(?P<color>{'|'.join((*looks.COLORS, *looks.ALSO))})",
    "size:up": rf"make {_ORB} (?:bigger|larger)",
    "size:down": rf"make {_ORB} smaller",
    "clear:up": rf"make {_ORB} more (?:see through|transparent)",
    "clear:down": rf"make {_ORB} (?:less (?:see through|transparent)|more solid)",
    "speed:up": rf"make {_ORB} (?:(?:move|go|spin) )?faster|speed the orb up",
    "speed:down": rf"make {_ORB} (?:(?:move|go|spin) )?slower|slow the orb down",
    "usual": rf"(?:put|change) {_ORB} back to (?:normal|the usual(?: look)?)|make {_ORB} (?:look )?normal(?: again)?",
}.items()}
_OPEN_LOOKS = re.compile(r"(?:change|show me|let me change) how (?:you look|the orb looks)")
_EFFORT = re.compile(rf"set (?:the |your )?effort to ({'|'.join(EFFORTS)}|normal)")
UNSHARE = "unshare"                           # done by the line itself too, and kept nowhere
BUTTONS = ("mute", "unmute", "replay", "stop")    # done by the line itself, as the orb's buttons are
# Cut off partway, these are dropped. The rest take a moment and are finished first: half
# a model switch would leave it on one model believing it's on the other.
MAY_DROP = ("compact", "usage")

OWNERS = "That uses up the Claude plan faster, so it's the owner's to change, on their own line."
OWNERS_AT_MAC = ("That uses up the Claude plan faster, so at this Mac it only works while the owner is the only one "
                 "who uses it.")
A_CHILDS = "That one's a setting for your grown-ups. We can carry on just as we are."
USAGE_OWNERS = ("The plan's numbers are for the owner to see. They can have me say them here by turning on show usage "
                "in the settings.")
SORRY = "That didn't work just then. Try it again in a minute."


def _plain(text) -> str:
    return " ".join(re.sub(r"[^a-z0-9' ]+", " ", str(text or "").lower().replace("\u2019", "'")).split())


def match(text: str, name: str = "", line: str = household.MAC) -> str | None:
    """Which command this is, or None. Only the phrase by itself counts, with
    at most a hey, a please or the assistant's name around it. "effort:high"
    is a level, "effort:" is back to normal; "panel:close:document" is one of
    the orb's panels, "panel:close:" the last one used; "looks:size:up" is how
    the orb looks (looks.do). The panels and the looks are the Mac's alone: on a
    phone's `line` those words are for the conversation."""
    whole, called = _plain(text), _plain(name)
    around = "hey|okay|ok|please|now" + (f"|{re.escape(called)}" if called else "")
    begun = re.sub(rf"^(?:(?:{around}) )+", "", whole)
    for said in (begun, re.sub(rf"(?: (?:{around}))+$", "", begun)):      # whole first: an assistant may be called Max
        for verb, phrase in _PHRASES.items():
            if phrase.fullmatch(said):
                return verb
        if level := _EFFORT.fullmatch(said):
            return f"effort:{'' if level[1] == 'normal' else level[1]}"
        if line != household.MAC:
            continue
        for do, phrase in _PANELS.items():
            if m := phrase.fullmatch(said):
                return f"panel:{do}:{_WHICH.get(m['which'], '')}"
        for do, phrase in _LOOKS.items():
            if m := phrase.fullmatch(said):
                return f"looks:color:{m['color']}" if do == "color" else f"looks:{do}"
        if _OPEN_LOOKS.fullmatch(said):
            return "panel:show:looks"
    return None


def may_spend_more(line: str | None) -> bool:
    """Whether the deep model and an effort level are this line's to choose."""
    if line == household.MAC:
        return household.only_owners_mac()
    return household.may(line, "deep_model") and not household.shared(line)


def _a_childs(line: str | None) -> bool:
    return household.tier(line) == household.KID and not household.shared(line)


def about(line: str | None) -> str:
    """What the conversation is told, so it can say the phrase when asked."""
    more = may_spend_more(line)
    if _a_childs(line) and not more:
        return ("A few exact phrases, said on their own, are done by the program before you hear them: \"clear the session\" (starting "
                "over), \"mute yourself\", \"say that again\". You can't do any of them yourself: if they ask for one another way, "
                "tell them the phrase, and never say it's done. How the assistant itself is set up is for their grown-ups.")
    return ("A few exact phrases, said on their own, are done by the program before you hear them: \"clear the "
            "session\", \"compact the session\", \"go fast\", \"usage report\", \"mute yourself\", \"say that again\""
            + (", \"go deep\" (the model for harder work), \"set effort to high\" (or low, medium, max, normal)" if more
               else "")
            + (", and for the panels beside the orb \"show the conversation\", \"close that\", \"make that bigger\" (or "
               "smaller), \"move that to the other screen\", \"put that back beside the orb\", \"show the pictures\" (the last "
               "ones), and for how the orb looks \"make the orb green\" (or another color, bigger, smaller, more "
               "see-through, faster, slower), \"put the orb back to normal\", \"change how you look\" (sliders for it)"
               if line == household.MAC
               else "") + ". You can't do any of them yourself: if they ask for one another way, tell them the phrase, "
            "and never say it's done."
            + (" Taking a document off the screen is the exception: take_down does that."
               if line == household.MAC and household.may(line, "documents") else "")
            + ("" if more else " Switching to the deep model or another effort isn't open here; it's the owner's."))


# ---- how much of the plan is used --------------------------------------------------------------------

def usage_words(line: str | None, now: float | None = None) -> str:
    """The usage report, to be said aloud. Blocking: it may take a new reading."""
    if household.may(line, "usage"):
        said = usage_log.report(line)         # somebody else's own counts; the plan's meters are the owner's
        if household.tier(line) == household.OWNER:
            said = f"{usage_gate.plan_words(line, now)} {said}"
    elif line != household.MAC or not config.load()["show_usage"]:
        return USAGE_OWNERS if line == household.MAC else usage_log.report(line)
    else:
        # What the owner chose to show on this Mac's screen, and no more: never who used it, or what for.
        now = time.time() if now is None else now
        said = usage_gate.meters_words(usage_meters.fresh(now), now) or "The plan's meters can't be read right now."
    return said.replace("%", " percent")


# ---- doing one -----------------------------------------------------------------------------------------

async def run(desk, verb: str) -> str:
    """Does it on this desk's line (desk.Desk), and gives back what to say.
    Raises nothing but being cancelled."""
    try:
        return await _run(desk, verb)
    except Exception as e:
        log(f"[console] {verb.partition(':')[0]} didn't work ({type(e).__name__})")
        return SORRY


async def _run(desk, verb: str) -> str:
    line = desk.line
    if await asyncio.to_thread(line_walls_check.closed, line):     # the daily check has shut it: nothing runs there
        return await asyncio.to_thread(line_walls_check.says, line)
    if verb == "usage":
        return await asyncio.to_thread(usage_words, line)
    if verb == "clear":
        await desk.clear()
        return "Cleared. We're starting fresh."
    if verb == "compact":
        return {"done": "Done. It's the same conversation, summed up.",
                "nothing": "There's nothing to sum up yet."}.get(await desk.compact(), SORRY)
    what, _, level = verb.partition(":")
    if (verb == "deep" or level) and not await asyncio.to_thread(may_spend_more, line):
        return OWNERS_AT_MAC if line == household.MAC else A_CHILDS if _a_childs(line) else OWNERS
    if what == "effort":
        await desk.switch(effort=level or config.CFG["effort"])
        return f"Effort is {level} now, for today's conversation." if level else "Effort is back to normal."
    await desk.switch(model=config.CFG["deep_model" if verb == "deep" else "model"])
    return ("I'm on the deep model now, for today's conversation. Say go fast to switch back." if verb == "deep" else
            "I'm on the everyday model now.")
