# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The browser inside the phone's app: its questions, and the assistant driving it.

The pages load on the phone, never here. What's here is the part that says no
(browse_gate.py has the rules, and safe_web.py what may be opened at all):

  POST /browser/check    {"url", "kind", "driver"}: may this open? Asked before
                         every page, redirect, new window and frame. Anything
                         but "ok": true is a no, and "close" shuts the browser
  GET /browser/blocking?have=
                         what a page may never load inside itself, as WebKit's
                         own rules, with a mark so it's only sent when it changes
  POST /browser/closed   the person closed it, so nothing of a page is open

The assistant's tool, "browser", goes the other way, by the command queue
(ui_control.py). The phone does one thing at a time and answers with the page
as it is then:

  {"mark", "url", "title", "text", "more", "asks_secrets", "controls": [...]}

`mark` names that very page as it stood; the next command carries it, and if
the page has changed since, the phone does nothing and says "moved". A control
has the phone's own number `n`, its `kind` (link, button, box, choice), and
what the page says of it.

A press takes two turns. The assistant points at the button, the phone makes
it glow, and it asks. A plain yes, in what the person says next, is for that
button only: the page is read again, the same button has to be there exactly
once, every rule is looked at again, and it's pressed once. If the phone never
says what came of it, nobody knows, and it isn't pressed again without asking.

Whatever's on a page is somebody else's words. The line is marked as having a
page read before the assistant gets the first of them, and until the browser is
closed nothing else that acts runs there (web_guard.py).
"""
from __future__ import annotations

import asyncio
import hashlib
import json

from assistant import browse_gate, lockdown, phone_door, phone_turns, safe_web, ui_control
from assistant.vlog import log

QUICK_S, LOADS_S = 10, 25
TEXT_MOST, CONTROLS_MOST = 8000, 80
NOT_ASKED = ("Not done: nothing the person said in this turn asked for it. Tell them, and if they want it, they'll say so.")
# What the phone may say went wrong. Anything else is "something went wrong there".
WHY = {
    "moved": "the page changed since you looked. Look again first",
    "closed": "no page is open in the browser on their phone",
    "blocked": "the page was stopped by the safety check, or tried to go somewhere that was",
    "failed": "the page didn't load",
    "gone": "that isn't on the page any more. Look again first",
    "busy": "they're using the page themselves right now",
}
KINDS = ("link", "button", "box", "choice")
_WORDS = {"role": 30, "tag": 20, "type": 30, "name": 200, "text": 200, "label": 200, "title": 200, "value": 200, "id": 120,
          "placeholder": 200, "autocomplete": 60, "href": 2000, "form_action": 2000}
_PRIVATE_TYPES = ("password",)
_PRIVATE_FILLS = ("cc-", "current-password", "new-password", "one-time-code")


# ---- a page, as the phone gave it ----------------------------------------------------------------

def shaped(raw) -> dict | None:
    """Only what's expected of a page, each piece cut to size, or None."""
    if not isinstance(raw, dict) or not isinstance(raw.get("mark"), str) or not 0 < len(raw["mark"]) <= 64:
        return None
    try:
        url = safe_web.tidy(raw.get("url"))[0]
    except safe_web.Refused:
        return None
    controls = []
    for c in raw.get("controls") if isinstance(raw.get("controls"), list) else []:
        if not isinstance(c, dict) or type(c.get("n")) is not int or c.get("kind") not in KINDS:
            continue
        got = {k: c[k][:most] for k, most in _WORDS.items() if isinstance(c.get(k), str)}
        if c["kind"] in ("box", "choice"):
            got.pop("value", None)            # what somebody typed there stays on the phone's side
        form = c.get("form") if isinstance(c.get("form"), (int, str)) else None
        controls.append({"n": c["n"], "kind": c["kind"], "form": form, **got})
        if len(controls) == CONTROLS_MOST:
            break
    private = any(c.get("type", "").lower() in _PRIVATE_TYPES or c.get("autocomplete", "").lower().startswith(_PRIVATE_FILLS)
                  for c in controls)
    return {"mark": raw["mark"], "url": url, "site": safe_web.site(url), "controls": controls,
            "part": str(raw["url"]).partition("#")[2][:300],      # some sites keep which page it is after the #
            "more": raw.get("more") is True or isinstance(raw.get("text"), str) and len(raw["text"]) > TEXT_MOST,
            "title": raw["title"][:300] if isinstance(raw.get("title"), str) else "",
            "text": raw["text"][:TEXT_MOST] if isinstance(raw.get("text"), str) else "",
            "asks_secrets": private or raw.get("asks_secrets") is not False}


def find(page: dict, thing, *kinds) -> dict | None:
    """What they mean on the page: its number as `look` listed it, or its
    words. None when nothing fits, or two different things do."""
    said, them = str(thing if thing is not None else "").strip(), page["controls"]
    if said.isdigit():
        i = int(said) - 1
        return them[i] if 0 <= i < len(them) and (not kinds or them[i]["kind"] in kinds) else None
    want = browse_gate._plain(said)
    if not want:
        return None
    those = [(c, browse_gate._plain(browse_gate.name_of(c))) for c in them if not kinds or c["kind"] in kinds]
    hits = [c for c, n in those if n == want] or [c for c, n in those if f" {want} " in f" {n} "]
    same = {(c["kind"], c.get("href") or c["n"]) for c in hits}      # a picture and its caption are one link
    return hits[0] if len(same) == 1 else None


def print_of(page: dict, c: dict) -> str:
    """The same for the same button on the same page, whatever its number is
    now. One just like it on another of the site's pages is another button."""
    return hashlib.sha256(json.dumps([
        page["url"], page["part"], c["kind"], c.get("role"), c.get("type"), browse_gate._plain(browse_gate.name_of(c)),
        [browse_gate._plain(c.get(k)) for k in ("text", "label", "value", "title")],
        c.get("href"), c.get("form_action")], ensure_ascii=False).encode()).hexdigest()[:32]


# ---- the assistant driving -----------------------------------------------------------------------------

class _Stopped(Exception):
    """It didn't happen, or nobody knows, in words for the assistant."""


class Browser:
    """One line's. The page is on the phone in the person's hand; another phone
    starts with none."""

    def __init__(self, phone: ui_control.OnPhone):
        self.phone, self.line = phone, phone.line
        self._one = asyncio.Lock()
        self._forget("")

    def _forget(self, device: str) -> None:
        self.on, self.page, self.pointed = device, None, ""

    async def do(self, given: dict) -> str:
        if await asyncio.to_thread(lockdown.refused, self.line, "mcp__browser__browser"):
            return "The browser isn't on this line."
        words, what = str(self.phone.turn()[0] or ""), str(given.get("action") or "")
        doing = {"open": self._open, "look": self._look, "scroll": self._scroll, "back": self._back,
                 "forward": self._forward, "follow": self._follow, "point": self._point, "type": self._type,
                 "press": self._press, "close": self._close}.get(what)
        if doing is None:
            return "The browser doesn't do that."
        if not words.strip():
            return NOT_ASKED
        async with self._one:
            device = self.phone.phone()
            if device and device.id != self.on:
                self._forget(device.id)
            try:
                return await doing(given, words)
            except (ui_control.NotOnPhone, _Stopped) as e:
                return f"Not done: {e}."
            except OSError as e:
                log(f"[phone] the browser couldn't write down that a page is open ({type(e).__name__})")
                return "Not done: this Mac couldn't write down that a page was open, so nothing on it was read."

    # ---- one thing at a time ------------------------------------------------------------------------

    async def _ask(self, act: str, what: dict, wait_s: float) -> dict:
        got = await self.phone.ask("browser", {"act": act, **what}, wait_s, once=True)
        if got is None:
            raise _Stopped("their phone didn't take it in time, so nothing happened there")
        if not got.get("ok"):
            why = got.get("why")
            if why == "closed":
                self.page, self.pointed = None, ""
                await asyncio.to_thread(browse_gate.closed, self.line, self.on)
            elif why == "no_answer":
                raise _Stopped("their phone took it and never said what came of it. Look at the page to find out")
            raise _Stopped(WHY.get(why, "something went wrong there"))
        return got

    async def _paged(self, act: str, what: dict | None = None, wait_s: float = LOADS_S) -> dict:
        """Does it and keeps the page it left. The page counts as read from here on."""
        got = await self._ask(act, what or {}, wait_s)
        page = shaped(got.get("page"))
        await asyncio.to_thread(browse_gate.page_read, self.line, self.on)
        if page is None:
            self.page, self.pointed = None, ""
            raise _Stopped("the phone did that, but what's on the page didn't come back. Look at it")
        self.page = page
        return page

    def _here(self) -> dict:
        if self.page is None:
            raise _Stopped("you haven't looked at a page yet. Open one, or look")
        return self.page

    @staticmethod
    def _seen(page: dict, first: str) -> str:
        more = " There's more further down (scroll)." if page["more"] else ""
        return f"{first}{more}\n{json.dumps(browse_gate.look(page, TEXT_MOST), ensure_ascii=False)}"

    # ---- what it does ---------------------------------------------------------------------------------

    async def _go(self, url: str, part: str = "") -> str:
        """`part` is what a link has after the #: where on the page, or on some sites which page."""
        got = await asyncio.to_thread(browse_gate.check, self.line, url, "page", "assistant")
        if not got.ok:
            raise _Stopped(f"that page stays closed: {got.why}. Say so, and don't look for another way to it")
        self.pointed = ""
        there = f"{got.url}#{part}" if part else got.url
        return self._seen(await self._paged("open", {"url": there}), "It's open on their phone.")

    async def _open(self, given: dict, words: str) -> str:
        search = str(given.get("search") or "").strip()
        if search:
            why = browse_gate.type_refused({"type": "search"}, [], search, words)
            if why:
                raise _Stopped(why)
            url = browse_gate.search_address(str(given.get("site") or "google"), search)
            if not url:
                raise _Stopped("that site's search isn't one of the known ones: "
                               + ", ".join(browse_gate.SEARCHES) + ". Open the site itself instead")
        else:
            address = str(given.get("address") or "").strip()
            url = browse_gate.spoken_address(address if "://" in address else f"https://{address}", words)
            if not url:
                raise _Stopped("only a site they named just now opens, at its front page unless they said the rest of the "
                               "address too. Ask them which site, or search for their own words")
        return await self._go(url)

    async def _look(self, _given, _words) -> str:
        return self._seen(await self._paged("look", wait_s=QUICK_S), "This is what's on the page now.")

    async def _scroll(self, given: dict, _words) -> str:
        way = str(given.get("way") or "down")
        if way not in ("down", "up", "top", "bottom"):
            raise _Stopped("it scrolls down, up, to the top or to the bottom")
        return self._seen(await self._paged("scroll", {"way": way}, QUICK_S), "Scrolled.")

    async def _back(self, _given, _words) -> str:
        return self._seen(await self._paged("back"), "Went back.")

    async def _forward(self, _given, _words) -> str:
        return self._seen(await self._paged("forward"), "Went forward.")

    async def _follow(self, given: dict, _words) -> str:
        link = find(self._here(), given.get("item"), "link")
        if link is None or not link.get("href"):
            raise _Stopped("no one link there fits that. Look again, and use its number")
        why = browse_gate.follow_refused(link)
        if why:
            raise _Stopped(f"{why}. You can point at it")
        return await self._go(link["href"], link["href"].partition("#")[2])

    async def _point(self, given: dict, _words) -> str:
        page = self._here()
        c = find(page, given.get("item"))
        if c is None:
            raise _Stopped("no one thing there fits that. Look again, and use its number")
        self.pointed = ""
        await self._ask("point", {"mark": page["mark"], "n": c["n"]}, QUICK_S)
        why = browse_gate.press_refused(page, c)
        if why:
            return f"It's glowing on their screen. You can't press it: {why}. Show them, and leave it to them."
        mark = print_of(page, c)
        if sum(print_of(page, x) == mark for x in page["controls"]) > 1:
            return ("It's glowing on their screen. You can't press it: there's more than one just like it, so nobody could be "
                    "sure which. Show them, and leave it to them.")
        self.pointed = mark
        browse_gate.offer(self.line, self.pointed, self.phone.message())
        return ("It's glowing on their screen. Ask them in one short question whether to press it, and stop there. Their "
                "own yes, next, is for this one press; then call press straight away, before anything else.")

    async def _type(self, given: dict, words: str) -> str:
        page, text = self._here(), str(given.get("text") or "").strip()
        box = find(page, given.get("item"), "box")
        if box is None:
            raise _Stopped("no one box there fits that. Look again, and use its number")
        rest = [c for c in page["controls"] if c["kind"] in ("box", "choice") and c is not box
                and (box["form"] is None or c["form"] == box["form"])]
        why = browse_gate.type_refused(box, rest, text, words)
        if why:
            raise _Stopped(why)
        self.pointed = ""
        return self._seen(await self._paged("type", {"mark": page["mark"], "n": box["n"], "text": text}), "Typed, and searched.")

    async def _press(self, _given, words: str) -> str:
        want, turn = self.pointed, self.phone.message()
        if not want or not turn:
            raise _Stopped("nothing is waiting for a yes; point at it and ask first")
        why = browse_gate.take_yes(self.line, want, turn, words)
        if why:
            raise _Stopped(why)
        self.pointed = ""                     # that yes is used up, whatever comes of it
        page = await self._paged("look", wait_s=QUICK_S)
        same = [c for c in page["controls"] if print_of(page, c) == want]
        why = browse_gate.press_refused(page, same[0]) if len(same) == 1 else \
            "the page isn't as it was when you pointed. Point at it and ask again"
        if why:
            raise _Stopped(why)
        got, how = None, "went wrong here"
        try:
            got = await self.phone.ask("browser", {"act": "press", "mark": page["mark"], "n": same[0]["n"]}, LOADS_S, once=True)
            how = "never taken" if got is None else "" if got.get("ok") else str(got.get("why"))[:20]
        except asyncio.CancelledError:
            how = "cut off, may have happened"
            raise
        except ui_control.NotOnPhone:
            how = "never sent"
            raise
        finally:                              # cut off or not, it's written down
            await asyncio.shield(asyncio.to_thread(browse_gate.pressed, self.line, page["site"], how == "", how))
        if got is None:
            raise _Stopped("their phone didn't take it in time, so it wasn't pressed")
        if got.get("why") == "no_answer":
            self.page = None
            return ("Their phone took the press and never said what came of it, so it may have happened. Say exactly that. Don't "
                    "press again unless they look and ask you to.")
        if not got.get("ok"):
            raise _Stopped(f"it wasn't pressed: {WHY.get(got.get('why'), 'something went wrong there')}")
        self.page = shaped(got.get("page"))
        return self._seen(self.page, "Pressed, once.") if self.page else "Pressed, once. Look to see what came of it."

    async def _close(self, _given, _words) -> str:
        await self._ask("close", {}, QUICK_S)
        self.page, self.pointed = None, ""
        await asyncio.to_thread(browse_gate.closed, self.line, self.on)
        return "The browser is closed."


def server(browser: Browser):
    from claude_agent_sdk import create_sdk_mcp_server, tool

    @tool("browser", "The browser inside their phone's app, where they see the page too. open: a site they named just now "
          "(address), or a search with their own words (search, and site for one of the known ones). look: what's on the page, "
          "with a number for each thing. follow: a link by its number, once you've looked. type: their own words into a search box. scroll, back, forward, close. point: "
          "makes a button glow so you can ask about it. press: only the one you pointed at, and only when what they've just "
          "said is a plain yes to it. It never pays, orders, signs up or fills in anything private: that's theirs to do.", {
              "type": "object", "required": ["action"], "properties": {
                  "action": {"type": "string", "enum": ["open", "look", "scroll", "back", "forward", "follow", "point", "type",
                                                        "press", "close"]},
                  "address": {"type": "string", "description": "open: the site they named"},
                  "search": {"type": "string", "description": "open: the words to search for, exactly as they said them"},
                  "site": {"type": "string", "description": "open with search: " + ", ".join(browse_gate.SEARCHES)},
                  "item": {"type": "string", "description": "follow, point, type: its number from the last look, or its words"},
                  "text": {"type": "string", "description": "type: exactly their words"},
                  "way": {"type": "string", "enum": ["down", "up", "top", "bottom"]}}})
    async def browser_tool(given):
        return {"content": [{"type": "text", "text": await browser.do(given or {})}]}

    return create_sdk_mcp_server(name="browser", version="1.0.0", tools=[browser_tool])


# ---- the phone's side ---------------------------------------------------------------------------------------

def _check(asked):
    try:
        said = phone_turns._said(asked.body)
        url, kind, driver = said["url"], said.get("kind", "page"), said.get("driver", "person")
        if not all(isinstance(x, str) for x in (url, kind, driver)):
            raise ValueError
    except (ValueError, KeyError):
        return phone_turns.NO_SENSE
    got = browse_gate.check(asked.line, url, kind, driver)
    return {"ok": got.ok, "url": got.url, "site": got.site, "why": got.why, "close": got.close}


def _blocking(asked):
    try:
        have = phone_turns._asked(asked.query).get("have", "")
    except ValueError:
        return phone_turns.NO_SENSE
    rules = browse_gate.blocking()
    mark = hashlib.sha256(json.dumps(rules).encode()).hexdigest()[:24]
    return {"mark": mark, "same": True} if have == mark else {"mark": mark, "rules": rules}


def _closed(asked):
    browse_gate.closed(asked.line, asked.phone.id)
    return {"ok": True}


def routes() -> tuple[phone_door.Route, ...]:
    def route(method, path, name, do, **more):
        return phone_door.Route(method, path, name, phone_turns.safely(name, do), needs="browser", **more)
    return (
        route("POST", "/browser/check", "a page's address", _check, often=True),
        route("GET", "/browser/blocking", "what pages may not load", _blocking),
        route("POST", "/browser/closed", "the browser was closed", _closed),
    )
