# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Nothing that costs money runs until somebody the owner lets has said yes to it.

  1. Something paid is wanted, so a request is written down: what for, which
     service, how many uses and the most it can come to.
  2. They answer, in their own words. The program hears those words
     itself, before the model does, and writes down the yes or no. The model
     can ask; it has no way to answer.
  3. The paid tool uses the request up, one use at a time, never past the
     number or the amount. A yes is good for a day.

That's the owner, on their own phone, and anybody else whose phone the owner
switched "paid" on for (off for everybody until they do): each answers for what
their own line asked, and nobody for anyone else's.

On a phone the question is put to them by itself, with its own id
(phone_turns.py), and only an answer sent to that question, from the phone it
was put to and within a few minutes, counts. Anything but a plain yes is a
no, and so is moving on to something else. A "yes, spend it" said in a message
answers nothing there. ("Mute yourself" and "say that again" aren't moving on.)

At the shared Mac nobody can answer, since anybody could be talking there,
unless the owner chose to let a yes be said there (household.MAC_ITEMS
"paid", off unless they pick it). Then it asks out loud each time, and only
words said at the Mac that name spending ("yes, spend it") answer, and only a
request the Mac's own line made. Whoever is at the Mac, a child included, can
say it: that's the owner's choice, warned about at setup.

Either way a request is answered only on the line that made it, and it's good
only while that line is still the same person's and still has "paid" on.

If the records can't be read, nothing is spent.
"""
from __future__ import annotations

import asyncio
import contextlib
import fcntl
import math
import os
import re
import secrets
import time

from assistant import household, json_state, lockdown, private_logs, secret_shapes, yes_words
from assistant.vlog import log

SERVICES = {"brave-search": "Brave web searches past the free ones"}
GOOD_FOR_S = 24 * 3600                        # a question nobody answered, and a yes nobody used
JUST_ASKED_S = 1800                           # how long "yes, spend it" at the Mac can still mean that one
PHONE_WAIT_S = 330                            # how long after it was asked a phone's answer to it still counts
MOST_USES = 100
MOST_DOLLARS = 100
KEPT_S = 90 * 24 * 3600
WAITING, YES, NO, LAPSED, USED = "waiting", "yes", "no", "lapsed", "used up"

_SPEND = re.compile(r"\b(?:and |to )?(?:spend|pay(?: for)?|buy|charge)(?: (?:it|that|this|the money))?\b", re.I)
_NO = re.compile(r"(?:no|nope|nah|don't|do not|not now|never mind|cancel|skip)\b", re.I)


class Refused(Exception):
    """Why nothing is spent, in words for the person."""


@contextlib.contextmanager
def _records():
    """The requests, held by one at a time. What's changed in the list is saved."""
    try:
        folder = private_logs.owner_only(private_logs.HOME / "spend")
        with open(os.open(folder / "lock", os.O_RDWR | os.O_CREAT, 0o600), "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            found, now = json_state.load_list(folder / "requests.json"), time.time()
            before = [dict(r) for r in found]
            for r in found:
                since = r["asked"] if r["state"] == WAITING else r["answered"]
                if r["state"] in (WAITING, YES) and not 0 <= now - since <= GOOD_FOR_S:
                    r["state"] = LAPSED
            yield found
            keep = [r for r in found if now - r["asked"] < KEPT_S]
            if keep != before:
                json_state.save_list(folder / "requests.json", keep)
    except (OSError, KeyError, TypeError) as e:
        raise Refused(f"the money records can't be used ({type(e).__name__}), so nothing is spent") from None


def ask(what: str, dollars: float, service: str, line: str, uses: int = 1) -> dict:
    """Writes a request down. Putting it to the owner is the caller's."""
    what = secret_shapes.cut(" ".join(str(what or "").split()), 300)
    if not household.may(line, "paid"):
        raise Refused("this line doesn't have anything that costs money")
    if service not in SERVICES:
        raise Refused("that isn't a paid service this program uses")
    if not what:
        raise Refused("say what the money is for")
    try:
        dollars, uses = math.ceil(round(float(dollars) * 100, 6)) / 100, int(uses)
    except (TypeError, ValueError, OverflowError):
        raise Refused("say the most it can cost, in dollars") from None
    if not 0 < dollars <= MOST_DOLLARS or not 1 <= uses <= MOST_USES:
        raise Refused(f"a request is for up to {MOST_DOLLARS} dollars and {MOST_USES} uses")
    r = {"id": secrets.token_hex(4), "what": what, "most": dollars, "service": service, "uses": uses, "used": 0,
         "spent": 0.0, "line": line, "who": household.binding(line), "asked": time.time(), "state": WAITING, "answered": None}
    with _records() as all_:
        all_.append(r)
    return dict(r)


def get(request: str) -> dict | None:
    with _records() as all_:
        return next((dict(r) for r in all_ if r["id"] == request), None)


def waiting() -> list[dict]:
    with _records() as all_:
        return [dict(r) for r in all_ if r["state"] == WAITING]


def describe(r: dict) -> str:
    return (f"up to ${r['most']:.2f} on {SERVICES.get(r['service'], 'a paid service')}"
            + (f", {r['uses']} uses" if r["uses"] > 1 else "") + f", for: {r['what']}")


# ---- the owner's answer ------------------------------------------------------------------

def _answer(words: str, plain: bool) -> bool | None:
    """Yes, no, or neither. `plain` is when a bare yes is clear enough: they're
    answering this very question."""
    rest, named = _SPEND.subn(" ", words)
    if not named and not plain or yes_words.is_question(words):
        return None
    rest = " ".join(re.sub(r"[^\w' ]+", " ", rest.replace("\u2019", "'")).split())
    if _NO.match(rest):
        return False
    return True if yes_words.is_yes(rest) or named and not rest else None


def _may_answer(line: str) -> bool:
    return household.may(line, "paid") and (line == household.MAC or not household.shared(line))


def _still_theirs(r: dict) -> bool:
    """Whoever has the line now is who had it when this was asked, and it may still spend."""
    return _may_answer(r["line"]) and r.get("who") == household.binding(r["line"])


def heard(line: str, words: str) -> dict | None:
    """Words said at the Mac, handed over before the model sees them, when the
    owner chose to let a yes be said there: only about the Mac's own requests,
    and only words that name spending, never a bare yes. The request they
    answered, or None if this wasn't an answer. What's said in a message on
    any other line never is (`answered`)."""
    if line != household.MAC or not _may_answer(line):
        return None
    yes = _answer(str(words or ""), plain=False)
    if yes is None:
        return None
    with _records() as all_:
        now = time.time()
        meant = [r for r in all_ if r["state"] == WAITING and r["line"] == line and _still_theirs(r)
                 and now - r["asked"] <= JUST_ASKED_S]
        if len(meant) != 1:                   # with two waiting, "yes, spend it" could mean either
            return None
        meant[0].update(state=YES if yes else NO, answered=now)
        return dict(meant[0])


def answered(line: str, request: str, words: str) -> dict | None:
    """What the owner said to this very question, put to them on their own
    phone. Anything but a plain yes is a no. The request as it stands now, or
    None if it isn't this line's to answer, or isn't waiting any more."""
    if line == household.MAC or not _may_answer(line):
        return None
    yes = _answer(str(words or ""), plain=True) is True
    with _records() as all_:
        now = time.time()
        r = next((r for r in all_ if (r["id"], r["line"], r["state"]) == (request, line, WAITING)
                  and _still_theirs(r) and 0 <= now - r["asked"] <= PHONE_WAIT_S), None)
        if r is None:
            return None
        r.update(state=YES if yes else NO, answered=now)
        return dict(r)


# ---- using it up ----------------------------------------------------------------------------

_NOT_YES = {WAITING: "the owner hasn't answered yet", NO: "the owner said no", LAPSED: "that yes or question ran out",
            USED: "that request is used up"}


def use(request: str, service: str, dollars: float) -> None:
    """One use, before it's made. Raises Refused unless the owner said yes to
    this service and there's enough of that yes left."""
    with _records() as all_:
        r = next((r for r in all_ if r["id"] == request), None)
        if r is None or r["service"] != service or not _still_theirs(r):
            raise Refused("there's no request for that")
        if r["state"] != YES:
            raise Refused(_NOT_YES.get(r["state"], "the owner hasn't said yes"))
        if not dollars >= 0 or r["spent"] + dollars > r["most"] + 1e-9:
            raise Refused("it would come to more than the owner said yes to")
        r["used"] += 1
        r["spent"] = round(r["spent"] + dollars, 6)
        if r["used"] >= r["uses"]:
            r["state"] = USED


def approved(service: str, line: str, dollars: float) -> str:
    """A request of this line's for this service with this much yes left, or ""."""
    with _records() as all_:
        return next((r["id"] for r in all_ if (r["service"], r["line"], r["state"]) == (service, line, YES) and _still_theirs(r)
                     and r["spent"] + dollars <= r["most"] + 1e-9), "")


# ---- the model's side: asking, and looking -------------------------------------------------------

def server(line: str, put=None):
    """The tools for one line. On a phone, `put(question)` puts it to the person
    holding it and gives back what they said to it, "" for no answer."""
    from claude_agent_sdk import create_sdk_mcp_server, tool

    def reply(text: str) -> dict:
        return {"content": [{"type": "text", "text": text}]}

    @tool("ask_to_spend", "Ask the owner before anything that costs money. It only asks: nothing is spent until they "
          "say yes, and only their own words count.", {
              "type": "object", "required": ["what", "most_dollars", "service"], "properties": {
                  "what": {"type": "string", "description": "What it's for, in plain words."},
                  "most_dollars": {"type": "number", "description": "The most it can come to."},
                  "service": {"type": "string", "enum": list(SERVICES)},
                  "uses": {"type": "integer", "description": "How many times it may be used. 1 if left out."}}})
    async def ask_to_spend(given):
        if await asyncio.to_thread(lockdown.refused, line, "mcp__spend__ask_to_spend"):
            return reply("Not asked: this line doesn't have that.")
        try:
            r = ask(given.get("what"), given.get("most_dollars"), given.get("service"), line, given.get("uses") or 1)
        except Refused as e:
            return reply(f"Not asked: {e}.")
        if line == household.MAC:
            return reply(f"Request {r['id']}: {describe(r)}. Ask out loud now what it's for and the most it can "
                         "cost, then stop: it's answered only by someone at the Mac saying yes to spend it, in "
                         "those words. Nothing is spent until then.")
        said = ""
        try:
            said = str(await put(f"Can I spend {describe(r)}?") or "") if put else ""
        except Exception as e:                # the question couldn't be put: nobody said yes
            log(f"[spend] the question wasn't put to them ({type(e).__name__})")
        finally:                              # cut off in the middle counts as a no too
            try:
                now = answered(line, r["id"], said)
            except Refused as e:
                now, said = None, ""
                log(f"[spend] the answer wasn't kept: {e}")
        if now and now["state"] == YES:
            return reply(f"Request {r['id']}: {describe(r)}. They said yes. It's good for a day.")
        return reply(f"Request {r['id']}: {describe(r)}. " + ("They didn't say yes" if said.strip() else "They didn't answer")
                     + ", so nothing is spent. Don't ask again unless they bring it up.")

    @tool("check_spending", "Whether the owner has answered a request to spend.", {
        "type": "object", "required": ["request"], "properties": {"request": {"type": "string"}}})
    async def check_spending(given):
        try:
            r = get(str(given.get("request") or ""))
        except Refused as e:
            return reply(f"Can't tell: {e}.")
        return reply(f"{r['id']}: {r['state']}, {describe(r)}." if r and r["line"] == line else "There's no such request.")

    return create_sdk_mcp_server(name="spend", version="1.0.0", tools=[ask_to_spend, check_spending])
