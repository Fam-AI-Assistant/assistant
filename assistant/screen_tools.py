# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The conversation's tools for its own screen.

  screen     read_screen and list_documents. Every line has them, for its own
             screen only: the model never names a line, so another line's
             documents are never found.
  documents  show_document, put_up, take_down, mark_handled and
             settle_questions, on a line with documents switched on. Each needs the person's own
             words in this turn, taken from the conversation by the program;
             after outside text they also need words asking for something on
             the screen (web_guard.py, the "screen" kind).
  drafts     ready_document, a background job's only one: it saves a document
             for the person to see later and never puts it up. Whatever a job
             saved counts as somebody else's words whenever it's read.

Sent isn't shown: putting something up sends it to the screen, and the
assistant says it's up only once the screen has said it drew it.

A read hands back the program's own words around the document's. When what
it read may be somebody else's (a job's document, one saved after reading
outside text, a part the program marked, a headline), the turn is marked as
having read outside text (`took_in`), the same as a web page.
"""
from __future__ import annotations

import asyncio
import re
import threading
import time

from assistant import canvas, household, lockdown, screen_text

NOBODY_ASKED = ("Not done: nothing the person said in this turn asked for it. Tell them, and if they want it, they'll "
                "say so.")
LISTED = 10
PLACE_KEPT_S = 12 * 3600
_places: dict[str, dict[str, float]] = {}      # line -> {a place a weather card named: when it was read}
_places_lock = threading.Lock()
_BLOCKS = {
    "type": "array", "description": (
        "What it says, in order. Each block is one of: {type: heading, text}; {type: paragraph, text}; {type: "
        "bullets|steps, items: [text]}; {type: numbered, items: [{name, text}]}; {type: checklist, items: [{text, "
        "done}]}; {type: table, header: [2 to 5 names], rows: [[cells]]}; {type: card, panel: weather|scores|news|"
        "markets, key: which team, topic or ticker (week for the weather's days ahead), label}; {type: section, title, blocks: [any of those]}. Plain "
        "words only: no links, file paths or formatting."),
    "items": {"type": "object"}}


def _reply(text: str) -> dict:
    return {"content": [{"type": "text", "text": text}]}


def _asked(turn) -> bool:
    return bool(str(turn()[0] or "").strip())


def _which(line, given: dict):
    """The document asked for, or what's up on the line's screen."""
    ref = str(given.get("document") or "").strip()
    if ref:
        rec = canvas.find(line, ref)
        return rec, (canvas.on_screen(line) or (None, None))[1] if rec else None
    up = canvas.on_screen(line)
    return (up[0], up[1]) if up else (None, None)


def read_screen(line: str | None, given: dict, took_in=None) -> str:
    if lockdown.refused(line, "mcp__screen__read_screen"):
        return "This line has no screen."
    if str(given.get("document") or "").strip().lower() == "setup":
        return screen_text.setup(line) or "Setup's window isn't open here."
    if str(given.get("document") or "").strip().lower() == "conversation":
        said = screen_text.conversation(line)
        if said and took_in:
            took_in("something said earlier")
        return said or "The conversation isn't kept for a screen here."
    if str(given.get("document") or "").strip().lower() == "pictures":
        said = screen_text.pictures(line)
        if said and took_in:
            took_in("titles of pictures")
        return said or "This line's screen shows no pictures."
    if str(given.get("document") or "").strip().lower() in ("plan", "looks"):
        said = {"plan": screen_text.plan, "looks": screen_text.how_it_looks}[str(given["document"]).strip().lower()](line)
        return said or "That isn't shown here."
    rec, sent = _which(line, given)
    if rec is None and not given.get("document") and screen_text.setup(line):
        return screen_text.setup(line)
    if rec is None:
        return ("None of their documents has that id. list_documents names them." if given.get("document") else
                "Nothing is up on their screen. list_documents names what's saved.")
    if sent and sent.get("id") != rec["id"]:
        sent = None                           # what's up is another document: this one isn't on the screen
    try:
        got = screen_text.read(rec, line, given.get("part"), sent=sent, drew=canvas.drawn(line, rec["id"]))
    except screen_text.UnreadableBlock:
        return "That document has something in it this program can't read back. Say so plainly."
    if got.outside and took_in:
        took_in(got.outside)
    if got.places:
        with _places_lock:
            _places.setdefault(str(line), {}).update({p: time.time() for p in got.places})
    return got.text


def place_in(line: str | None, text: str, own_words: str = "") -> str:
    """A place a weather card on this line's screen named lately, if `text`
    names it and the person didn't say it themselves: where they are stays
    out of a job's brief."""
    now, said = time.time(), str(own_words or "").casefold()
    with _places_lock:
        kept = {p: at for p, at in _places.get(str(line), {}).items() if now - at < PLACE_KEPT_S}
        _places[str(line)] = kept
    for place in kept:
        rx = re.compile(rf"(?<!\w){re.escape(place.casefold())}(?!\w)")
        if rx.search(str(text or "").casefold()) and not rx.search(said):
            return place
    return ""


def list_documents(line: str | None) -> str:
    if lockdown.refused(line, "mcp__screen__list_documents"):
        return "This line has no screen."
    recs = canvas.saved(line)
    if not recs:
        return "Nothing saved for their screen."
    up = (canvas.on_screen(line) or ({}, {}))[0].get("id")
    rows = []
    for r in recs[:LISTED]:
        who = {"job": ", made by a background job", "program": ", made by the program"}.get(r.get("by"), "")
        asks = len(canvas.open_asks(r))
        rows.append(f"{r['id'][:8]} {screen_text.named(r)} ({r['kind']}{who}, {screen_text.stamp(r)}"
                    + (f", {asks} question{'s' if asks != 1 else ''} waiting" if asks else "")
                    + (", up on the screen now" if r["id"] == up else "") + ")")
    more = len(recs) - LISTED
    return "\n".join(rows) + (f"\nand {more} more" if more > 0 else "")


NOT_ON_A_PHONE = "Their phone can't show documents yet, so it isn't up anywhere. Say so, and tell them what matters in it."


def show_document(line: str | None, turn, given: dict) -> str:
    if lockdown.refused(line, "mcp__documents__show_document"):
        return "Documents aren't on this line."
    if not _asked(turn):
        return NOBODY_ASKED
    raw = {"title": given.get("title"), "source": given.get("source"), "blocks": given.get("blocks")}
    if given.get("questions") is not None:
        raw["asks"] = given.get("questions")
    try:
        doc = canvas.check(raw)
        rec = canvas.save(line, doc, update=given.get("update") or None, outside=turn()[1] or "")
    except canvas.Refused as e:
        return f"Not saved: {e}. Fix that and send it again."
    except OSError as e:
        return f"Not saved: their screen's records can't be written right now ({type(e).__name__})."
    canvas.put_up(line, rec["id"], rec["version"])
    if line != household.MAC:
        return f"Saved as version {rec['version']} (id {rec['id'][:8]}). {NOT_ON_A_PHONE}"
    return (f"Saved as version {rec['version']} (id {rec['id'][:8]}) and sent to their screen. It's up once the screen "
            "draws it, so say it's on its way, not that they're looking at it. read_screen reads it back.")


def put_up(line: str | None, turn, given: dict) -> str:
    if lockdown.refused(line, "mcp__documents__put_up"):
        return "Documents aren't on this line."
    if not _asked(turn):
        return NOBODY_ASKED
    rec = canvas.find(line, given.get("document"))
    if rec is None:
        return "None of their documents has that id. list_documents names them."
    canvas.put_up(line, rec["id"], rec["version"])
    if line != household.MAC:
        return NOT_ON_A_PHONE
    return f"Sent version {rec['version']} of it to their screen. It's up once the screen draws it."


def take_down(line: str | None, turn) -> str:
    if lockdown.refused(line, "mcp__documents__take_down"):
        return "Documents aren't on this line."
    if not _asked(turn):
        return NOBODY_ASKED
    if canvas.on_screen(line) is None:
        return "Nothing is up on their screen."
    canvas.take_down(line)
    return "Taken off their screen. It's still saved."


def mark_handled(line: str | None, turn, given: dict) -> str:
    if lockdown.refused(line, "mcp__documents__mark_handled"):
        return "Documents aren't on this line."
    if not _asked(turn):
        return NOBODY_ASKED
    rec, said = screen_text.handled(line, given.get("document"), given.get("part"), given.get("item"),
                                    given.get("how"), given.get("version"))
    return said + (_up_too(line, rec) if rec else "")


def settle_questions(line: str | None, turn, given: dict) -> str:
    if lockdown.refused(line, "mcp__documents__settle_questions"):
        return "Documents aren't on this line."
    if not _asked(turn):
        return NOBODY_ASKED
    rec, said = canvas.settle(line, given.get("document"), given.get("questions"), given.get("answer"),
                              given.get("version"))
    return said + (_up_too(line, rec) if rec else "")


def _up_too(line, rec: dict) -> str:
    """The change they asked for goes on the screen too, if that's what's up."""
    up = canvas.on_screen(line)
    if up and up[0]["id"] == rec["id"]:
        canvas.put_up(line, rec["id"], rec["version"])
        return " It's what's on their screen, so the new version was sent there too; it's up once the screen draws it."
    return ""


def ready_document(line: str | None, given: dict) -> str:
    if lockdown.refused(line, "mcp__drafts__ready_document"):
        return "Documents aren't on this line."
    raw = {"title": given.get("title"), "source": given.get("source"), "blocks": given.get("blocks")}
    if given.get("questions") is not None:
        raw["asks"] = given.get("questions")
    try:
        rec = canvas.save(line, canvas.check(raw), by="job", outside="a background job")
    except canvas.Refused as e:
        return f"Not saved: {e}. Fix that and send it again."
    except OSError as e:
        return f"Not saved: their screen's records can't be written right now ({type(e).__name__})."
    return (f"Saved for their screen (id {rec['id'][:8]}), not put up. Say in your report that it's ready to show; "
            "they'll see it when they ask.")


def servers(line: str | None, turn, took_in=None, *, job: bool = False) -> dict:
    """This line's screen tools by their name in lockdown.SERVERS: "screen"
    and, with documents on, "documents" for a conversation, or "drafts" for a
    background job. `turn()` gives (the person's own words this turn, what
    outside text it has read); `took_in(why)` marks the turn as having read
    some."""
    from claude_agent_sdk import create_sdk_mcp_server, tool

    if job:
        @tool("ready_document", "Save a document for their screen, to show when they ask. It isn't put up.", {
            "type": "object", "required": ["title", "blocks"], "properties": {
                "title": {"type": "string"}, "source": {"type": "string", "description": "Where it came from"},
                "blocks": _BLOCKS, "questions": {"type": "array", "items": {"type": "string"},
                                                 "description": "Questions it waits on them to answer, up to 6"}}})
        async def ready_tool(given):
            return _reply(await asyncio.to_thread(ready_document, line, given or {}))
        if not household.may(line, "documents"):
            return {}
        return {"drafts": create_sdk_mcp_server(name="drafts", version="1.0.0", tools=[ready_tool])}

    @tool("read_screen", "The full text of what's up on their screen (or a saved document), with each part's age and "
          "the cards' figures right now. Call it before saying anything about what's on the screen.", {
              "type": "object", "properties": {
                  "document": {"type": "string", "description":
                               "A saved document's id, or one of: setup, what setup's window is asking; conversation, the last "
                               "lines said; pictures, the titles of the last pictures; plan, the plan's meters; looks, how "
                               "the orb is set to look. Leave it out for the document that's up"},
                  "part": {"type": "string", "description": "One part, by its number or title"}}})
    async def read_tool(given):
        return _reply(await asyncio.to_thread(read_screen, line, given or {}, took_in))

    @tool("list_documents", "The documents saved for their screen, newest first, with their ids.",
          {"type": "object", "properties": {}})
    async def list_tool(_given):
        return _reply(await asyncio.to_thread(list_documents, line))

    out = {"screen": create_sdk_mcp_server(name="screen", version="1.0.0", tools=[read_tool, list_tool])}
    if not household.may(line, "documents"):
        return out

    @tool("show_document", "Put a document on their screen when they ask to see something, or seeing it would help. "
          "Give update with a saved id to change that one instead of making another.", {
              "type": "object", "required": ["title", "blocks"], "properties": {
                  "title": {"type": "string"}, "source": {"type": "string", "description": "Where it came from"},
                  "blocks": _BLOCKS, "update": {"type": "string", "description": "A saved document's id"},
                  "questions": {"type": "array", "items": {"type": "string"},
                                "description": "Questions it waits on them to answer, up to 6"}}})
    async def show_tool(given):
        return _reply(await asyncio.to_thread(show_document, line, turn, given or {}))

    @tool("put_up", "Send a saved document to their screen again, by its id.", {
        "type": "object", "required": ["document"], "properties": {"document": {"type": "string"}}})
    async def up_tool(given):
        return _reply(await asyncio.to_thread(put_up, line, turn, given or {}))

    @tool("take_down", "Take what's up off their screen, when they ask. It stays saved.",
          {"type": "object", "properties": {}})
    async def down_tool(_given):
        return _reply(await asyncio.to_thread(take_down, line, turn))

    @tool("mark_handled", "Mark one line of a document handled when they say it's dealt with: the part and the line's "
          "[number] as read_screen shows them, the version you read, and how in a few of their words.", {
              "type": "object", "required": ["document", "part", "item", "how", "version"], "properties": {
                  "document": {"type": "string"}, "part": {"type": "string"}, "item": {"type": "integer"},
                  "how": {"type": "string"}, "version": {"type": "integer"}}})
    async def handled_tool(given):
        return _reply(await asyncio.to_thread(mark_handled, line, turn, given or {}))

    @tool("settle_questions", "Close questions a document is waiting on, with their answer in a few of their words and "
          "the version you read.", {
              "type": "object", "required": ["document", "questions", "answer", "version"], "properties": {
                  "document": {"type": "string"}, "questions": {"type": "array", "items": {"type": "integer"}},
                  "answer": {"type": "string"}, "version": {"type": "integer"}}})
    async def settle_tool(given):
        return _reply(await asyncio.to_thread(settle_questions, line, turn, given or {}))

    out["documents"] = create_sdk_mcp_server(name="documents", version="1.0.0",
                                             tools=[show_tool, up_tool, down_tool, handled_tool, settle_tool])
    return out


def took_in_guard(brain_of):
    """`took_in` for a conversation: marks its turn guard. `brain_of()` gives
    the conversation's brain as it is now."""
    def took_in(why: str) -> None:
        brain = brain_of()
        if brain is not None:
            brain.guard.took_in(why)
    return took_in
