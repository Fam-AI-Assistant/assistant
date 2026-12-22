# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What's on a screen: one saved record for each document, the same one the screen draws and the assistant reads.

Whatever the assistant puts on a screen, it's saying, so it has to know every
word of it. There's no second copy that could drift: the screen draws from the
saved record, and the assistant's read tool (screen_text.py) reads the same
record fresh from disk each time. An update is a new version of the same
record, and each part of a document keeps the time it last changed, so the
assistant can say how current each part is.

What a record holds:
  id, version, saved, created   the document and when; a version counts up
  kind                          a document, the morning briefing, or a panel
                                in a window of the Mac's own (KINDS)
  by                            who made it: the desk, a background job, or
                                the program itself
  outside                       why some of its words may be someone else's
                                (a job made it, or it was saved after reading
                                outside text); never cleared by an update
  outside_parts                 parts that are, set only by the program's
                                own builders (the briefing's headlines)
  title, source, blocks         what it says, checked (`check`)
  asks                          questions it's waiting on the person to answer
  parts_at                      when each top-level part last changed

Each line keeps its own, in its own folder (household.folder), so nobody
reads anyone else's screen and a line handed to someone else starts with
nothing on it. Like everything else kept for a line, whatever looks like a
password is blanked before it's written.

Beside the records, per line:
  up.json      what was last sent to the line's screen, and when each
               document was first sent there
  drawn.json   what the screen says it drew: the version, when, and the
               figures each card showed (the screen tells this, when it has
               a way to: the phone connection and the Mac's own windows do)

The orb at the Mac and the app on a phone draw it from `drawing`: the same
record laid out for them, with the cards already filled and a diagram's boxes
already placed (canvas_draw.py), so neither fetches or decides anything.

The Mac's own windows that aren't documents keep their saved record
elsewhere: the alert panel and a reminder on the Mac are the Mac line's
Messages (messages.py), read with its Messages tools, and what setup's window
is asking is a note its own program leaves (signals.set_setup), read with
read_screen.
"""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import re
import secrets
import time
from pathlib import Path

from assistant import canvas_draw, cards, household, json_state, private_logs, secret_shapes

KINDS = ("document", "briefing", "panel")
BY = ("desk", "job", "program")
KEEP = 30                                     # documents kept per person on a line
ASK_KEEP_S = 14 * 86400                       # one still waiting on an answer is kept this long
ASKS_MOST, ASK_MAX, HOW_MAX = 6, 140, 80
CAPS = {"title": 120, "source": 160, "heading": 120, "paragraph": 1200, "item": 300, "name": 80,
        "section": 80, "label": 40, "header": 40, "cell": 80, "layer": 40, "note": 80, "link": 24}
LIST_TYPES = ("bullets", "numbered", "steps", "checklist")
BLOCK_TYPES = ("heading", "paragraph", *LIST_TYPES, "table", "card", "diagram")
SECTION = "section"
ITEMS_MOST, BLOCKS_MOST, SECTIONS_MOST, CARDS_MOST = 40, 60, 12, 7
TABLE_COLS, TABLE_ROWS = (2, 5), 12
LAYERS_MOST, BOXES_MOST, LAYER_BOXES, LINKS_MOST = 6, 24, 6, 20
TONES = ("plain", "key", "good", "warn", "alert")
CHARS_MOST = 24000
ID = re.compile(r"[0-9a-f]{32}")
_REF = re.compile(r"[0-9a-f]{6,32}")

_HIDDEN = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff]")
_MD_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_WIKI = re.compile(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]")
_TAG = re.compile(r"<[^>]{0,200}>")
_MARKS = re.compile(r"\*\*|__|`+|^#+\s*|^>\s*", re.M)
_ADDRESS = re.compile(r"\b(?:https?|ftp|file|javascript|data):\S*|\bwww\.\S+|(?<![\w.])~?/(?:[\w.-]+/)+[\w.-]*", re.I)


class Refused(ValueError):
    """The document can't be saved as it is, and why, in plain words for the model."""


# ---- where a line's screen is kept ------------------------------------------------------------

def folder(line: str | None, bound: str | None = None) -> Path:
    return household.folder(line, bound) / "screen"


@contextlib.contextmanager
def _held(line: str | None, bound: str | None = None):
    """The line's screen, under its own lock, so two writers never lose each other's."""
    here = private_logs.owner_only(folder(line, bound))
    with open(os.open(here / ".lock", os.O_RDWR | os.O_CREAT, 0o600), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield here


def clock(at: float, now: float | None = None) -> str:
    """"7:02 AM", "yesterday 9:15 PM" or "Dec 18, 7:02 AM": a clock time, never a running age."""
    now = time.time() if now is None else now
    when, today = time.localtime(at), time.localtime(now)
    words = time.strftime("%-I:%M %p", when)
    if when[:3] == today[:3]:
        return words
    if time.localtime(now - 86400)[:3] == when[:3]:
        return f"yesterday {words}"
    return time.strftime("%b %-d, ", when) + words


# ---- checking what goes on a screen -----------------------------------------------------------

def clean(value, most: int) -> str:
    """One line of plain words: no formatting, no hidden letters, no links or
    file paths (a link's own words stay), cut at a word to `most`."""
    s = value if isinstance(value, str) else "" if value is None else str(value)
    s = _HIDDEN.sub(" ", s)
    s = _WIKI.sub(lambda m: m.group(2) or m.group(1).rsplit("/", 1)[-1], s)
    s = _MD_LINK.sub(lambda m: m.group(1), s)
    s = _TAG.sub(" ", s)
    s = _MARKS.sub("", s)
    s = _ADDRESS.sub("", s)
    s = re.sub(r"\(\s*\)|\[\s*\]", "", s)
    s = secret_shapes.redact(re.sub(r"\s+([,.;:!?])", r"\1", " ".join(s.split())))   # before a cut can hide one
    if len(s) > most:
        cut = s[:most - 1]
        if " " in cut[most // 2:]:
            cut = cut[:cut.rfind(" ")]
        s = secret_shapes.redact(cut.rstrip(" ,;:")) + "\u2026"
    return s


def _items(raw, what: str) -> list:
    if not isinstance(raw, list) or not raw:
        raise Refused(f"a {what} needs a list of items")
    if len(raw) > ITEMS_MOST:
        raise Refused(f"a {what} can hold {ITEMS_MOST} items at most")
    return raw


def _block(b, state: dict) -> dict:
    if not isinstance(b, dict):
        raise Refused("every block needs a type")
    kind = str(b.get("type") or "").strip().lower()
    state["blocks"] += 1
    if kind in ("heading", "paragraph"):
        text = clean(b.get("text"), CAPS[kind])
        if not text:
            raise Refused(f"a {kind} has no words")
        return {"type": kind, "text": text}
    if kind in ("bullets", "steps"):
        items = [clean(x.get("text") if isinstance(x, dict) else x, CAPS["item"]) for x in _items(b.get("items"), kind)]
        return {"type": kind, "items": [x for x in items if x] or _none(kind)}
    if kind == "numbered":
        items = []
        for x in _items(b.get("items"), kind):
            x = x if isinstance(x, dict) else {"text": x}
            name, text = clean(x.get("name"), CAPS["name"]), clean(x.get("text"), CAPS["item"])
            if name or text:
                items.append({"name": name, "text": text})
        return {"type": kind, "items": items or _none(kind)}
    if kind == "checklist":
        items = []
        for x in _items(b.get("items"), kind):
            x = x if isinstance(x, dict) else {"text": x}
            text = clean(x.get("text"), CAPS["item"])
            if text:
                items.append({"text": text, "done": x.get("done") is True})
        return {"type": kind, "items": items or _none(kind)}
    if kind == "table":
        return _table(b)
    if kind == "card":
        return _card(b, state)
    if kind == "diagram":
        return _diagram(b)
    if kind == SECTION:
        raise Refused("a section can't go inside another section")
    raise Refused(f"there's no {kind or 'unnamed'} block; the kinds are " + ", ".join((*BLOCK_TYPES, SECTION)))


def _none(kind: str):
    raise Refused(f"a {kind} has no words in it")


def _table(b: dict) -> dict:
    header = [clean(h, CAPS["header"]) for h in b.get("header") or []] if isinstance(b.get("header"), list) else []
    if not TABLE_COLS[0] <= len(header) <= TABLE_COLS[1] or not all(header):
        raise Refused(f"a table needs a header of {TABLE_COLS[0]} to {TABLE_COLS[1]} named columns")
    rows = b.get("rows")
    if not isinstance(rows, list) or not rows or len(rows) > TABLE_ROWS:
        raise Refused(f"a table needs 1 to {TABLE_ROWS} rows")
    out = []
    for row in rows:
        cells = [clean(c, CAPS["cell"]) for c in (row if isinstance(row, list) else [row])][:len(header)]
        cells += [""] * (len(header) - len(cells))
        if any(cells):
            out.append(cells)
    if not out:
        raise Refused("a table has no words in it")
    return {"type": "table", "header": header, "rows": out}


def _diagram(b: dict) -> dict:
    """What's in a diagram and what leads to what. Where it all goes is worked
    out here (canvas_draw.py), so any places or colors it was given are dropped."""
    layers, names = [], {}
    for la in b.get("layers") if isinstance(b.get("layers"), list) else []:
        la, boxes = la if isinstance(la, dict) else {}, []
        for x in la.get("boxes") if isinstance(la.get("boxes"), list) else []:
            x = x if isinstance(x, dict) else {"label": x}
            label = clean(x.get("label"), CAPS["label"])
            if not label:
                raise Refused("a box in a diagram needs a label")
            if label.casefold() in names:
                raise Refused(f"two boxes in a diagram are both called {label}; each needs its own name")
            names[label.casefold()] = label
            box, note = {"label": label}, clean(x.get("note"), CAPS["note"])
            tone = str(x.get("tone") or "plain").strip().lower()
            if tone not in TONES:
                raise Refused("a box's tone is one of: " + ", ".join(TONES))
            if note:
                box["note"] = note
            if tone != "plain":
                box["tone"] = tone
            boxes.append(box)
        if not 1 <= len(boxes) <= LAYER_BOXES:
            raise Refused(f"a diagram's layer needs 1 to {LAYER_BOXES} boxes")
        layers.append({"title": clean(la.get("title"), CAPS["layer"]), "boxes": boxes})
    if not 1 <= len(layers) <= LAYERS_MOST or len(names) > BOXES_MOST:
        raise Refused(f"a diagram needs 1 to {LAYERS_MOST} layers, from the top down, and {BOXES_MOST} boxes at most")
    links = []
    for x in b.get("links") if isinstance(b.get("links"), list) else []:
        x = x if isinstance(x, dict) else {}
        one, two = (names.get(clean(x.get(end), CAPS["label"]).casefold()) for end in ("from", "to"))
        if not one or not two or one == two:
            raise Refused("a link in a diagram goes from one box's label to another's")
        if any((k["from"], k["to"]) == (one, two) for k in links):
            continue
        label = clean(x.get("label"), CAPS["link"])
        links.append({"from": one, "to": two, **({"label": label} if label else {})})
    if len(links) > LINKS_MOST:
        raise Refused(f"a diagram can hold {LINKS_MOST} links at most")
    return {"type": "diagram", "layers": layers, **({"links": links} if links else {})}


def _card(b: dict, state: dict) -> dict:
    panel = str(b.get("panel") or "")
    if panel not in cards.PANELS:
        raise Refused("a card shows one of these: " + ", ".join(f"{k} ({v})" for k, v in cards.PANELS.items()))
    if not cards.key_ok(b.get("key")):
        raise Refused("a card's key is which team, topic or ticker, in a few plain words")
    state["cards"] += 1
    if state["cards"] > CARDS_MOST:
        raise Refused(f"a document can hold {CARDS_MOST} cards at most")
    card = {"type": "card", "panel": panel}
    key, label = str(b.get("key") or "").strip(), clean(b.get("label"), CAPS["label"])
    if key:
        card["key"] = key
    if label:
        card["label"] = label
    return card


def check(raw) -> dict:
    """A document as the model or a program handed it, made safe to keep and
    draw: {"title", "source", "blocks", and "asks" if it gave any}. Refused,
    with why, when it can't be."""
    if not isinstance(raw, dict):
        raise Refused("a document needs a title and blocks")
    title = clean(raw.get("title"), CAPS["title"])
    if not title:
        raise Refused("a document needs a title")
    blocks = raw.get("blocks")
    if not isinstance(blocks, list) or not blocks:
        raise Refused("a document needs at least one block")
    state, out, sections = {"blocks": 0, "cards": 0}, [], 0
    for b in blocks:
        if isinstance(b, dict) and str(b.get("type") or "").strip().lower() == SECTION:
            sections += 1
            if sections > SECTIONS_MOST:
                raise Refused(f"a document can have {SECTIONS_MOST} sections at most")
            inner = b.get("blocks")
            if not isinstance(inner, list) or not inner:
                raise Refused("a section needs blocks inside it")
            out.append({"type": SECTION, "title": clean(b.get("title"), CAPS["section"]),
                        "blocks": [_block(x, state) for x in inner]})
        else:
            out.append(_block(b, state))
        if state["blocks"] > BLOCKS_MOST:
            raise Refused(f"a document can hold {BLOCKS_MOST} blocks at most")
    doc = {"title": title, "source": clean(raw.get("source"), CAPS["source"]), "blocks": out}
    if len(json.dumps(doc, ensure_ascii=False)) > CHARS_MOST:
        raise Refused("it's too long for one screen; split it or say less")
    if "asks" in raw and raw["asks"] is not None:
        asks = raw["asks"]
        if not isinstance(asks, list) or len(asks) > ASKS_MOST:
            raise Refused(f"a document can wait on {ASKS_MOST} questions at most")
        doc["asks"] = [q for q in (clean(a, ASK_MAX) for a in asks) if q]
    return doc


# ---- saving -------------------------------------------------------------------------------------

def fingerprint(block) -> str:
    return hashlib.sha256(json.dumps(block, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def _stamp_parts(rec: dict, old: dict | None, now: float) -> None:
    """Each top-level block keeps the time it last changed: one whose words are
    the same as in the version before keeps its old time."""
    was: dict[str, list[float]] = {}
    if old:
        for st in old.get("parts_at") or []:
            if isinstance(st, dict) and st.get("fp"):
                was.setdefault(st["fp"], []).append(float(st.get("at") or old.get("saved") or now))
    rec["parts_at"] = [{"fp": fp, "at": (was.get(fp) or [round(now, 3)]).pop(0)}
                       for fp in (fingerprint(b) for b in rec["blocks"])]


def _path(here: Path, doc_id: str) -> Path:
    return here / f"{doc_id}.json"


def _read(path: Path) -> dict | None:
    """A saved record, or None if it isn't one that makes sense: a damaged
    file is left where it is and treated as gone."""
    got = json_state.read(path, None)
    try:
        ok = (isinstance(got, dict) and ID.fullmatch(str(got.get("id") or "")) and got["id"] == path.stem
              and isinstance(got["version"], int) and got["version"] >= 1 and got.get("kind") in KINDS
              and got.get("by") in BY and isinstance(got.get("title"), str) and isinstance(got.get("blocks"), list)
              and all(isinstance(b, dict) for b in got["blocks"]) and float(got["saved"]) >= 0
              and float(got["created"]) >= 0 and isinstance(got.get("parts_at", []), list)
              and isinstance(got.get("asks", []), list))
    except (KeyError, TypeError, ValueError):
        ok = False
    return got if ok else None


def _all(here: Path) -> list[dict]:
    recs = [r for r in (_read(p) for p in here.glob("*.json") if ID.fullmatch(p.stem)) if r]
    return sorted(recs, key=lambda r: float(r.get("saved") or 0), reverse=True)


def _find(here: Path, ref) -> dict | None:
    ref = str(ref or "").strip().lower()
    if not _REF.fullmatch(ref):
        return None
    if ID.fullmatch(ref):
        return _read(_path(here, ref))
    hits = [p for p in here.glob(f"{ref}*.json") if ID.fullmatch(p.stem)]
    return _read(hits[0]) if len(hits) == 1 else None


def save(line: str | None, doc: dict, *, update: str | None = None, kind: str = "document", by: str = "desk",
         outside: str = "", outside_parts=(), bound: str | None = None, now: float | None = None,
         expect: int | None = None, asks: list[dict] | None = None) -> dict:
    """Saves a checked document (from `check`) for this line and gives back the
    record: a new one, or the next version of `update`, which has to be one of
    this line's own and, if `expect` is given, still that version. `outside`
    says why its words may be someone else's; once a record has it, every
    later version keeps it. Questions: the document's own (`check`'s "asks")
    start fresh, `asks` are kept as given, and with neither an update keeps
    the old ones. Refused when it can't."""
    if kind not in KINDS:
        raise Refused(f"there's no {kind!r} kind of screen")
    if by not in BY:
        raise Refused("who made it isn't known")
    with _held(line, bound) as here:
        now = time.time() if now is None else now
        old = None
        if update is not None:
            old = _find(here, update)
            if old is None:
                raise Refused("there's no saved document of theirs with that id")
            if old.get("kind") != kind:
                raise Refused(f"that one is a {old.get('kind')}, not a {kind}")
            if expect is not None and int(old["version"]) != expect:
                raise Refused(f"it's version {old['version']} now, so it changed since it was read; read it again")
        rec = {"id": old["id"] if old else secrets.token_hex(16), "version": int(old["version"]) + 1 if old else 1,
               "saved": round(now, 3), "created": old["created"] if old else round(now, 3), "kind": kind,
               "by": old["by"] if old else by, "title": doc["title"], "source": doc.get("source") or "",
               "blocks": doc["blocks"]}
        why = str(outside or "").strip()[:60] or (old or {}).get("outside") or ("a background job" if by == "job" else "")
        if why:
            rec["outside"] = why
        parts = [str(p) for p in outside_parts or ()] or (old or {}).get("outside_parts") or []
        if parts and rec["by"] == "program":          # who made it, whoever changes it now
            rec["outside_parts"] = parts
        if asks is not None:
            rec["asks"] = [dict(a) for a in asks]
        elif "asks" in doc:
            rec["asks"] = [{"n": n, "q": q, "open": True} for n, q in enumerate(doc["asks"], 1)]
        elif old and old.get("asks"):
            rec["asks"] = old["asks"]
        _stamp_parts(rec, old, now)
        json_state.write(_path(here, rec["id"]), rec)
        _trim(here, now, keep={rec["id"], (_up(here).get("up") or {}).get("id")})
        return rec


def _trim(here: Path, now: float, keep: set) -> None:
    """The newest KEEP stay, and any still waiting on an answer for two weeks."""
    for rec in _all(here)[KEEP:]:
        if rec["id"] in keep or open_asks(rec) and now - float(rec["saved"]) < ASK_KEEP_S:
            continue
        _path(here, rec["id"]).unlink(missing_ok=True)


def find(line: str | None, ref, bound: str | None = None) -> dict | None:
    """One of this line's own documents, by its id or the start of it (six
    characters at least, and only one may fit). Another line's finds nothing."""
    try:
        return _find(folder(line, bound), ref)
    except OSError:
        return None


def saved(line: str | None, bound: str | None = None) -> list[dict]:
    """This line's documents, newest first."""
    try:
        return _all(folder(line, bound))
    except OSError:
        return []


# ---- what's on the line's screen ------------------------------------------------------------------

def _up(here: Path) -> dict:
    got = json_state.read(here / "up.json", {})
    return got if isinstance(got, dict) else {}


def put_up(line: str | None, doc_id: str, version: int, bound: str | None = None, now: float | None = None,
           at: float | None = None) -> bool:
    """This version was sent to the line's screen. Sent isn't drawn: the screen
    says when it drew something (`drew`). With `at`, only if what's up is still
    what was sent then: it may have been put away since. Whether it did."""
    with _held(line, bound) as here:
        now = time.time() if now is None else now
        got = _up(here)
        if at is not None and (got.get("up") or {}).get("at") != at:
            return False
        sent = {k: v for k, v in (got.get("sent") or {}).items() if _path(here, k).exists()} if isinstance(
            got.get("sent"), dict) else {}
        sent.setdefault(doc_id, round(now, 3))
        json_state.write(here / "up.json", {"up": {"id": doc_id, "version": int(version), "at": round(now, 3)},
                                            "sent": sent})
        return True


def take_down(line: str | None, bound: str | None = None, at: float | None = None) -> bool:
    """Nothing is up on the line's screen now. With `at`, only if what's up is
    still what was sent then: another may have gone up since. Whether it did."""
    with _held(line, bound) as here:
        got = _up(here)
        if at is not None and (got.get("up") or {}).get("at") != at:
            return False
        json_state.write(here / "up.json", {"up": None, "sent": got.get("sent") or {}})
        return True


def on_screen(line: str | None, bound: str | None = None) -> tuple[dict, dict] | None:
    """(the record, what was sent: {"id", "version", "at"}) for what's up on
    the line's screen, or None."""
    try:
        here = folder(line, bound)
        up = _up(here).get("up")
        rec = _find(here, up.get("id")) if isinstance(up, dict) else None
    except OSError:
        return None
    return (rec, up) if rec else None


def ever_sent(line: str | None, doc_id: str, bound: str | None = None) -> float | None:
    """When this document was first sent to the screen, or None."""
    try:
        at = (_up(folder(line, bound)).get("sent") or {}).get(doc_id)
    except (OSError, AttributeError):
        return None
    return float(at) if isinstance(at, (int, float)) else None


def drew(line: str | None, doc_id: str, version: int, shown_cards: list[dict] | None = None,
         bound: str | None = None, now: float | None = None) -> None:
    """The screen drew this version, with these cards' figures
    ([{"panel", "key", "text"}]), so a read can say what it shows."""
    if not ID.fullmatch(str(doc_id or "")):
        return
    with _held(line, bound) as here:
        got = json_state.read(here / "drawn.json", {})
        got = {k: v for k, v in got.items() if _path(here, k).exists()} if isinstance(got, dict) else {}
        got[doc_id] = {"version": int(version), "at": round(time.time() if now is None else now, 3),
                       "cards": [{"panel": str(c.get("panel") or ""), "key": str(c.get("key") or ""),
                                  "text": secret_shapes.cut(" ".join(str(c.get("text") or "").split()),
                                                            cards.TEXT_MAX)}
                                 for c in (shown_cards or [])[:CARDS_MOST] if isinstance(c, dict)]}
        json_state.write(here / "drawn.json", got)


def drawn(line: str | None, doc_id: str, bound: str | None = None) -> dict | None:
    """What the screen last said it drew of this document, or None (never known)."""
    try:
        got = json_state.read(folder(line, bound) / "drawn.json", {})
    except OSError:
        return None
    rec = got.get(str(doc_id or "")) if isinstance(got, dict) else None
    return rec if isinstance(rec, dict) else None


CARD_TITLES = {"weather": "Weather", "scores": "Scores", "news": "Headlines", "markets": "Markets"}    # with no label of its own


def _laid(b: dict, fill, now: float, filled: list[dict]) -> dict:
    if b.get("type") == SECTION:
        return {**b, "blocks": [_laid(x, fill, now, filled) for x in b.get("blocks") or [] if isinstance(x, dict)]}
    if b.get("type") == "diagram":
        return {"type": "diagram", "narrow": canvas_draw.layout(b, canvas_draw.NARROW),
                "wide": canvas_draw.layout(b, canvas_draw.WIDE), "words": canvas_draw.said(b)}
    if b.get("type") != "card":
        return b
    got, panel, key = fill(b), str(b.get("panel") or ""), str(b.get("key") or "")
    filled.append({"panel": panel, "key": key, "text": got["text"]})
    label = str(b.get("label") or "") or CARD_TITLES.get(panel, panel)
    text = got["text"]
    if got.get("unavailable") and text.startswith(f"{b.get('label') or cards.PANELS.get(panel)}: "):
        text = text.partition(": ")[2]        # the label is over it already
        text = text[:1].upper() + text[1:]
    return {"type": "card", "panel": panel, "key": key, "label": label, "text": text,
            "when": f"From {clock(got['as_of'], now)}" if got.get("as_of") else "",
            "old": str(got.get("stale_note") or "") if got.get("stale") else "", "none": bool(got.get("unavailable"))}


def drawing(rec: dict, line: str | None, now: float | None = None) -> tuple[dict, list[dict]]:
    """(what the orb or a phone draws, the cards' figures in it, as `drew` keeps them)."""
    now = time.time() if now is None else now
    filled: list[dict] = []
    blocks = [_laid(b, lambda c: cards.fill(c, line, now), now, filled) for b in rec["blocks"]]
    return {"title": rec["title"], "source": rec.get("source") or "", "when": f"Updated {clock(float(rec['saved']), now)}",
            "blocks": blocks, "asks": [str(a.get("q") or "") for a in open_asks(rec)]}, filled


# ---- questions a document waits on ----------------------------------------------------------------

def open_asks(rec: dict | None) -> list[dict]:
    return [a for a in (rec or {}).get("asks") or [] if isinstance(a, dict) and a.get("open")]


def waiting(line: str | None, bound: str | None = None, now: float | None = None) -> list[dict]:
    """This line's documents still waiting on an answer, newest first."""
    now = time.time() if now is None else now
    return [r for r in saved(line, bound) if open_asks(r) and now - float(r["saved"]) < ASK_KEEP_S]


def numbers(value) -> list[int]:
    """[1, 3] from 1, "1", "1 and 3", [1, "3"]."""
    items = value if isinstance(value, list) else [value]
    out = []
    for x in items:
        out += [int(n) for n in re.findall(r"\d{1,2}", str(x))]
    return sorted(set(out))


def settle(line: str | None, ref, which, how, version, bound: str | None = None) -> tuple[dict | None, str]:
    """Closes these questions on a document with the person's answer (`how`, a
    few of their words), as a new version. Refused if the document changed
    since `version` was read."""
    rec = find(line, ref, bound)
    if rec is None:
        return None, "Nothing changed: none of their documents has that id."
    if _version(version) != int(rec["version"]):
        return None, (f"Nothing changed: it's version {rec['version']} now, so it changed since it was read. Read it "
                      "again, then settle it.")
    words = clean(how, HOW_MAX)
    if not words:
        return None, "Nothing changed: say in a few of their words what they answered."
    wanted, waiting_on = numbers(which), {a["n"]: a for a in open_asks(rec)}
    if not wanted or any(n not in waiting_on for n in wanted):
        listed = ", ".join(str(n) for n in waiting_on) or "none"
        return None, f"Nothing changed: the questions still waiting are {listed}."
    now = time.time()
    asks = [dict(a, open=False, how=words, at=round(now, 3)) if a.get("n") in wanted else a for a in rec["asks"]]
    doc = {"title": rec["title"], "source": rec.get("source") or "", "blocks": rec["blocks"]}
    try:
        new = save(line, doc, update=rec["id"], kind=rec["kind"], by=rec["by"], bound=bound, expect=rec["version"],
                   asks=asks)
    except (Refused, OSError) as e:
        return None, f"Nothing changed: {e}."
    left = len([a for a in asks if a.get("open")])
    return new, (f"Settled question{'s' if len(wanted) > 1 else ''} {', '.join(map(str, wanted))}, now version "
                 f"{new['version']}; {left or 'no'} question{'s' if left != 1 else ''} still waiting.")


def _version(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
