# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the phone's app draws, and what it's told to draw.

Everything here is the same saved record the assistant reads (canvas.py for a
document, dashboards.py for a panel, pictures.py for pictures), laid out for
the app: it fetches and decides nothing of its own. Whose it is, is who had
the line when the phone was let in, so nothing of the next person's is ever in
an answer.

  POST /app       {"version", "build", "can"}: what the app is and what it can
                  draw (app_versions.py). It says so each time it's opened
  GET /screen?wait=
                  what it's to do now, held open until there's something
                  (screen_queue.py): {"do": [{"id", "do", ...}]}
  POST /screen    {"id", "ok", "why", "page"}: what came of one. The app does
                  each id once, whatever it's handed
  POST /showing   {"what"}: which screen it has open now
  GET /document?have=
                  the document that's up, with its cards filled and its
                  diagrams laid out. `have` is the "go" of the drawing the app
                  has. It asks again each minute while one is up, so the
                  figures stay current
  POST /document  {"how": "drawn", "key", "go"}, {"how": "closed", "key"} or
                  {"how": "open", "id"}: it's on the glass, they put it away,
                  or they picked a saved one, which comes back
  GET /documents  what's saved, newest first
  GET /pictures   the pictures that are up, and POST {"key"} once they're put
                  away. GET /picture?id=&small= is one of them
  GET /panel?which=
                  the weather, scores, news, markets, the plan or the jobs,
                  in rows
  GET /home?have= the first screen's tiles (phone_home.py)

Sent isn't shown: a document counts as up on the phone only once the app says
it drew that very drawing, and what the assistant reads back is what was in it.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import threading
import time

from assistant import app_versions, canvas, devices, phone_door, phone_home, phone_turns, pictures, screen_queue, ui_control
from assistant.phone_turns import NO_SENSE

KEPT_S = 86400                                # nobody put it away, and it leaves the screen; it's still saved
DRAWINGS = 6                                  # each phone's last ones, to know the figures in one it says it drew
ANSWER_MOST = 640 * phone_door.KB            # a whole page can come back: as much as phone_browser.shaped takes of one
PICTURES_WAIT_S = 8
GONE = (409, {"error": "that isn't what's up any more"})
_COMMAND = re.compile(r"[0-9a-f]{16}")
_MARK = re.compile(r"[0-9a-f]{0,24}")
_KEY = re.compile(r"[0-9a-f]{32}:\d{1,9}:\d{1,12}(?:\.\d{1,6})?")
_SET = re.compile(r"[0-9a-f]{12}")


def _bound(phone: devices.Phone) -> str:
    return f"{phone.person}.{phone.tier}"


class NoSense(ValueError):
    """What the app sent isn't a request there is."""


def _need(ok) -> None:
    if not ok:
        raise NoSense


def _said(asked) -> dict:
    try:
        return phone_turns._said(asked.body)
    except ValueError as e:
        raise NoSense from e


def _asked(asked, *names) -> dict:
    try:
        got = phone_turns._asked(asked.query)
    except ValueError as e:
        raise NoSense from e
    _need(not set(got) - set(names))
    return got


class Screens:
    """Every phone's screen, for as long as the program runs."""

    def __init__(self):
        self.queue = screen_queue.Queue()
        self._lock = threading.Lock()
        self._drawings: dict[str, dict[str, tuple]] = {}       # phone -> {go: (key, the cards' figures)}

    def of(self, line) -> ui_control.OnPhone:
        """The way from this line's conversation (phone_turns.PhoneLine) to the phone its turn is with."""
        return ui_control.OnPhone(line.line, self.queue, lambda: line.phone, lambda: line.desk._turn(), lambda: line.message)

    # ---- what it's to do -----------------------------------------------------------------------------

    def _screen(self, asked):
        q = _asked(asked, "wait")
        _need(q.get("wait", "1") in ("0", "1"))
        phone = asked.phone
        return {"do": self.queue.hand_over(phone, screen_queue.HOLD_S if q.get("wait", "1") == "1" else 0,
                                           still=lambda: devices.standing(phone.id)[1])}

    def _did(self, asked):
        said = _said(asked)
        which, ok, why, page = said.get("id"), said.get("ok"), said.get("why", ""), said.get("page")
        _need(isinstance(which, str) and _COMMAND.fullmatch(which) and isinstance(ok, bool) and isinstance(why, str)
              and (page is None or isinstance(page, dict)))
        return {"ok": self.queue.answered(asked.phone, which, {"ok": ok, "why": why[:40], **({"page": page} if page else {})})}

    def _showing(self, asked):
        what = _said(asked).get("what")
        _need(isinstance(what, str) and what in ui_control.SEEN)
        self.queue.shows(asked.phone, {"what": what})
        return {"ok": True}

    # ---- a document ------------------------------------------------------------------------------------

    def _up(self, phone, have: str = "") -> dict:
        line, bound, now = phone.line, _bound(phone), time.time()
        up = canvas.on_screen(line, bound)
        if up is None:
            return {"up": False}
        rec, sent = up
        if int(sent.get("version") or 0) != int(rec["version"]):       # it changed since: they're to see it as it is
            canvas.put_up(line, rec["id"], rec["version"], bound, at=sent["at"])
            up = canvas.on_screen(line, bound)
            if up is None:                    # put away just now
                return {"up": False}
            rec, sent = up
        page, figures = canvas.drawing(rec, line, now)
        key = f"{rec['id']}:{sent['version']}:{sent['at']}"
        go = hashlib.sha256(json.dumps([key, page], sort_keys=True).encode()).hexdigest()[:24]
        with self._lock:
            theirs = self._drawings.setdefault(phone.id, {})
            theirs.pop(go, None)
            theirs[go] = (key, figures)
            for old in list(theirs)[:-DRAWINGS]:
                del theirs[old]
        if go == have:
            return {"up": True, "key": key, "go": go, "same": True}
        return {"up": True, "key": key, "go": go, "id": rec["id"], "version": rec["version"], "kind": rec["kind"], **page}

    def _document(self, asked):
        have = _asked(asked, "have").get("have", "")
        _need(_MARK.fullmatch(have))
        return self._up(asked.phone, have)

    def _about_document(self, asked):
        said, phone, bound = _said(asked), asked.phone, _bound(asked.phone)
        how, key = said.get("how"), said.get("key")
        if how == "open":
            rec = canvas.find(phone.line, said["id"], bound) if isinstance(said.get("id"), str) else None
            if rec is None:
                return 404, phone_door.NOTHING
            canvas.put_up(phone.line, rec["id"], rec["version"], bound)
            return self._up(phone)
        _need(how in ("drawn", "closed") and isinstance(key, str) and _KEY.fullmatch(key))
        doc, version, at = key.split(":")
        if how == "closed":                   # only the one they put away: another may have gone up since
            up = canvas.on_screen(phone.line, bound)
            down = bool(up and up[0]["id"] == doc and canvas.take_down(phone.line, bound, at=float(at)))
            if down:                          # and nothing still on its way opens it again
                self.queue.withdraw(phone.id, "document")
            return {"ok": down}
        with self._lock:
            drawing = self._drawings.get(phone.id, {}).get(said.get("go")) if isinstance(said.get("go"), str) else None
        up = canvas.on_screen(phone.line, bound)
        if drawing is None or drawing[0] != key or up is None or f"{up[0]['id']}:{up[1]['version']}:{up[1]['at']}" != key:
            return GONE
        canvas.drew(phone.line, doc, int(version), drawing[1], bound, now=max(time.time(), float(at)))
        return {"ok": True}

    @staticmethod
    def _documents(asked):
        bound, now = _bound(asked.phone), time.time()
        up = canvas.on_screen(asked.line, bound)
        return {"documents": [{
            "id": r["id"], "title": r["title"], "kind": r["kind"], "by": r["by"], "when": canvas.clock(float(r["saved"]), now),
            "asks": len(canvas.open_asks(r)), "up": bool(up and up[0]["id"] == r["id"])} for r in canvas.saved(asked.line, bound)]}

    # ---- pictures --------------------------------------------------------------------------------------------

    @staticmethod
    def _pictures(asked):
        got = pictures.up(asked.line, _bound(asked.phone))
        if got is None:
            return {"up": False}
        return {"up": True, "key": got["key"], "words": got["words"], "when": canvas.clock(float(got["at"])),
                "shown": [{k: p.get(k) for k in ("id", "title", "site", "width", "height")} for p in got["shown"]]}

    def _pictures_away(self, asked):
        key = _said(asked).get("key")
        _need(isinstance(key, str) and _SET.fullmatch(key))
        down = pictures.take_down(asked.line, key, _bound(asked.phone))
        if down:
            self.queue.withdraw(asked.phone.id, "pictures")
        return {"ok": down}

    @staticmethod
    def _picture(asked):
        q = _asked(asked, "id", "small")
        got = pictures.load(asked.line, q.get("id", ""), q.get("small") == "1", _bound(asked.phone))
        return iter([got]) if got else (404, phone_door.NOTHING)

    # ---- the rest ------------------------------------------------------------------------------------------------

    @staticmethod
    def _panel(asked):
        which = _asked(asked, "which").get("which", "")
        return phone_home.panel(which, asked.line, _bound(asked.phone)) or (404, phone_door.NOTHING)

    @staticmethod
    def _home(asked):
        have = _asked(asked, "have").get("have", "")
        got = phone_home.home(asked.line, asked.phone.person, _bound(asked.phone))
        return {"mark": have, "same": True} if got["mark"] == have else got

    def routes(self) -> tuple[phone_door.Route, ...]:
        def route(method, path, name, do, **more):
            def sensible(asked):
                try:
                    return do(asked)
                except NoSense:
                    return NO_SENSE
            return phone_door.Route(method, path, name, phone_turns.safely(name, sensible), **more)
        documents, shown = {"needs": "documents"}, {"needs": "web_search"}
        return (
            route("POST", "/app", "what the app is", app_versions.said),
            route("GET", "/screen", "what to do", self._screen, often=True),
            route("POST", "/screen", "what came of it", self._did, often=True, most=ANSWER_MOST),
            route("POST", "/showing", "what it has open", self._showing, often=True),
            route("GET", "/document", "the document that's up", self._document, often=True, **documents),
            route("POST", "/document", "about a document", self._about_document, **documents),
            route("GET", "/documents", "the saved documents", self._documents, **documents),
            route("GET", "/pictures", "the pictures", self._pictures, **shown),
            route("POST", "/pictures", "the pictures were put away", self._pictures_away, **shown),
            route("GET", "/picture", "a picture", self._picture, **shown),
            route("GET", "/panel", "a panel", self._panel),
            route("GET", "/home", "the first screen", self._home, often=True),
        )

    def tidy(self, now: float | None = None) -> None:
        """What nobody put away for a day comes down. Pictures do by themselves (pictures.up)."""
        now = time.time() if now is None else now
        phones = devices.every()
        for line, bound in {(p.line, _bound(p)) for p in phones}:
            up = canvas.on_screen(line, bound)
            if up and now - float(up[1].get("at") or 0) > KEPT_S:
                canvas.take_down(line, bound, at=up[1].get("at"))
        with self._lock:
            for gone in set(self._drawings) - {p.id for p in phones}:
                del self._drawings[gone]


# ---- the assistant's pictures, on a phone ------------------------------------------------------------------------

def pictures_on(phone: ui_control.OnPhone) -> dict:
    """What pictures.server needs to show them on a phone instead of beside the orb."""
    async def show(them: list[dict], words: str) -> str:
        device = phone.phone()
        if device is None:
            raise ui_control.NotOnPhone("no phone is talking right now")
        key = await asyncio.to_thread(pictures.put_up, phone.line, them, words, _bound(device))
        got = await phone.ask("pictures", {"key": key}, PICTURES_WAIT_S)
        if got and got.get("ok"):
            return "up on their phone"
        return ("found, and on their way to their phone, which hasn't said they're up yet. Say they're on their way" if got is None
                else "found, but their phone didn't put them up. They're there when they open the pictures screen")
    return {"show": show, "why_not": lambda: phone.why_not("pictures")}
