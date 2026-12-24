# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the assistant can do to the phone's screen, all of it listed here.

Nothing else hands a phone a command: everything goes through OnPhone below,
which looks at this list first. A line's menu decides what of it is there
(household.py), the app says what it can draw (app_versions.py), and the
phone it goes to is the one the person is using this turn, never one the
conversation names.

What the assistant never reaches, so it isn't in the list: the phone's
settings and the app's own, the microphone, the camera, the photos, and where
the phone is. Those are the person's to touch.

Its tools for a phone's line ("phone" in lockdown.SERVERS):

  show_on_phone   opens one of the app's own screens (PLACES), when they ask
  close_on_phone  puts away what's on top of the conversation
  phone_screen    says which screen the phone last said it has open
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import threading

from assistant import app_versions, dashboards, household, lockdown, screen_queue

NOBODY_ASKED = ("Not done: nothing the person said in this turn asked for it. Tell them, and if they want it, they'll "
                "say so.")
# a screen of the app's own: (what it's called, the menu item it needs, what the app must have said it can do)
PLACES = {
    "home": ("its first screen", None, None),
    "conversation": ("the conversation", None, None),
    "messages": ("their messages", None, None),
    "weather": ("the weather", None, "panels"),
    "scores": ("the scores", None, "panels"),
    "news": ("the news", None, "panels"),
    "markets": ("the markets", None, "panels"),
    "plan": ("how much it's been used", "usage", "panels"),
    "jobs": ("the background jobs", "jobs", "panels"),
    "documents": ("the list of saved documents", "documents", "documents"),
}
# Everything a command can be: the same three. A place is a "show" too, with its own row above.
CONTROLS = {
    "show": ("a screen of the app's own", None, None),
    "document": ("a document", "documents", "documents"),
    "pictures": ("the pictures", "web_search", "pictures"),
    "browser": ("the browser", "browser", "browser"),
    "map": ("the family map", household.THE_MAP, "map"),      # only location_tool.py opens it
    "close": ("putting away what's up", None, None),
}
BY_NAME = ("document", "pictures", "map")     # each is a "show" too: only one thing is up at a time
# What the app may say it has open (POST /showing), and how that's told. The pages about sharing where they are, and
# "Is somebody making you do this?", say "other": which of those somebody has open is nobody's to know.
SEEN = {**{k: v[0] for k, v in PLACES.items()}, "document": "a document", "pictures": "pictures", "browser": "a web page", "map": "the family map",
        "settings": "the app's settings", "question": "a question it asked them", "other": "something else in the app"}
SHOW_WAIT_S = 6                               # for the phone to say it's up; it may still come after


class NotOnPhone(Exception):
    """It can't go to their phone, and why, in words the assistant can say."""


class OnPhone:
    """One phone line's way to the screen of the phone in the person's hand.
    `phone()`, `turn()` and `message()` are the turn under way: which phone,
    the person's own words and what it has read, and the message's id."""

    def __init__(self, line: str, queue: screen_queue.Queue, phone, turn, message):
        self.line, self.queue = line, queue
        self.phone, self.turn, self.message = phone, turn, message

    def _ready(self, control: str, what: dict):
        phone = self.phone()
        if phone is None:
            raise NotOnPhone("no phone is talking right now")
        name, item, can = CONTROLS[control]
        if control == "show":
            if what.get("what") not in PLACES:
                raise NotOnPhone("the app has no screen by that name")
            name, item, can = PLACES[what["what"]]
        followed = control == "show" and what["what"] in dashboards.FOLLOWED
        if item and not household.may(self.line, item) or followed and not household.sees_followed(self.line):
            raise NotOnPhone(f"{name} isn't on this line")
        if not app_versions.of(phone.id):
            raise NotOnPhone("the app on that phone hasn't said what it can show yet; opening it again fixes that")
        if can and not app_versions.can(phone.id, can):
            raise NotOnPhone(f"the app on that phone can't {app_versions.CAN[can]} yet; it needs a newer one")
        if control == "browser" and not self.queue.is_open(phone.id):
            raise NotOnPhone("the app isn't open on their phone, and the browser is only there while it is")
        return phone

    def why_not(self, control: str, what: dict | None = None) -> str:
        """Why this can't go to their phone just now, or "". Reads files, so
        call it off the main loop."""
        try:
            self._ready(control, what or {})
        except (NotOnPhone, OSError) as e:
            return str(e) if isinstance(e, NotOnPhone) else "what their phone's app can show couldn't be read"
        return ""

    def send(self, control: str, what: dict | None = None, *, once: bool = False,
             stopped: threading.Event | None = None) -> screen_queue.Command:
        """On its way. NotOnPhone if it can't be."""
        phone = self._ready(control, what or {})
        do = "show" if control in BY_NAME else control
        told = {**(what or {}), **({"what": control} if control in BY_NAME else {})}
        return self.queue.put(phone, do, told, once=once, stopped=stopped)

    async def ask(self, control: str, what: dict | None = None, wait_s: float | None = None, *,
                  once: bool = False) -> dict | None:
        """Sends it and waits for the phone's word on it. None: the phone hasn't
        had it. {"ok": False, "why": "no_answer"}: it had one that acts and
        never said, so nobody knows. One that only shows something stays on its
        way after this."""
        stopped = threading.Event()
        sending = asyncio.ensure_future(asyncio.to_thread(self.send, control, what, once=once, stopped=stopped))
        try:
            command = await asyncio.shield(sending)
        except asyncio.CancelledError:        # stopped while it was on its way in: one that acts mustn't happen after that
            if once:
                stopped.set()
            sending.add_done_callback(lambda f: f.cancelled() or f.exception() or once and self.queue.take_back(f.result()))
            raise
        try:
            return await asyncio.wait_for(asyncio.shield(asyncio.wrap_future(command.answer)),
                                          SHOW_WAIT_S if wait_s is None else wait_s)
        except (asyncio.TimeoutError, asyncio.CancelledError) as e:
            if once:
                self.queue.take_back(command)
            if isinstance(e, asyncio.CancelledError):
                raise
            return command.answer.result() if command.answer.done() else None

    def ask_now(self, control: str, what: dict | None = None, wait_s: float | None = None) -> dict | None:
        """`ask`, for something that only shows, from a thread that may wait."""
        command = self.send(control, what)
        try:
            return command.answer.result(SHOW_WAIT_S if wait_s is None else wait_s)
        except concurrent.futures.TimeoutError:
            return None


# ---- what the assistant is told -----------------------------------------------------------------------

def came_up(name: str, got: dict | None) -> str:
    if got and got.get("ok"):
        return f"{name[:1].upper()}{name[1:]}: up on their phone."
    if got:
        return f"Their phone didn't open {name}. Say so plainly."
    return (f"{name[:1].upper()}{name[1:]}: on its way to their phone, which hasn't said it's up. It opens when the app "
            "is next open, in the next ten minutes. Say it's on its way, not that they're looking at it.")


def on_it(phone: OnPhone) -> str:
    """What the phone in their hand last said it has open, in our own words."""
    device = phone.phone()
    if device is None:
        return ""
    what = str(phone.queue.showing(device.id).get("what") or "")
    return SEEN.get(what, "")


def _reply(text: str) -> dict:
    return {"content": [{"type": "text", "text": text}]}


def server(phone: OnPhone):
    from claude_agent_sdk import create_sdk_mcp_server, tool

    def asked() -> bool:
        return bool(str(phone.turn()[0] or "").strip())

    @tool("show_on_phone", "Open one of the app's own screens on their phone, when they ask to see it.", {
        "type": "object", "required": ["what"], "properties": {
            "what": {"type": "string", "enum": list(PLACES), "description":
                     "; ".join(f"{k}: {v[0]}" for k, v in PLACES.items())}}})
    async def show_tool(given):
        what = str((given or {}).get("what") or "")
        if await asyncio.to_thread(lockdown.refused, phone.line, "mcp__phone__show_on_phone"):
            return _reply("This line has no phone screen.")
        if not asked():
            return _reply(NOBODY_ASKED)
        try:
            got = await phone.ask("show", {"what": what})
        except NotOnPhone as e:
            return _reply(f"Not shown: {e}. Say so, and tell them what they wanted to know instead if you can.")
        return _reply(came_up(PLACES[what][0], got))

    @tool("close_on_phone", "Put away what's on top of the conversation on their phone, when they ask.",
          {"type": "object", "properties": {}})
    async def close_tool(_given):
        if await asyncio.to_thread(lockdown.refused, phone.line, "mcp__phone__close_on_phone"):
            return _reply("This line has no phone screen.")
        if not asked():
            return _reply(NOBODY_ASKED)
        try:
            got = await phone.ask("close", {})
        except NotOnPhone as e:
            return _reply(f"Not done: {e}.")
        return _reply("Put away." if got and got.get("ok") else "Their phone hasn't said it's put away. Say it may still be up.")

    @tool("phone_screen", "Which screen the phone in their hand last said it has open. What's on a document that's up: "
          "read_screen.", {"type": "object", "properties": {}})
    async def screen_tool(_given):
        if await asyncio.to_thread(lockdown.refused, phone.line, "mcp__phone__phone_screen"):
            return _reply("This line has no phone screen.")
        what = on_it(phone)
        return _reply(f"Their phone's app has {what} open." if what else "Their phone hasn't said what it has open.")

    return create_sdk_mcp_server(name="phone", version="1.0.0", tools=[show_tool, close_tool, screen_tool])
