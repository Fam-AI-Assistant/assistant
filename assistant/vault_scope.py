# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Who reaches which note. The only place that decides it.

A house with more than one person in it has one folder of its own inside the
notes, made by setup ("Household notes"):

  Shared/              what the owner lets others have: person by person, who reads it
                       and who changes it
  Shared/Lists/        the shared lists
  People/<somebody>/   one person's own
  Grown-ups/<child>/   what the grown-ups keep about a child, outside the child's own

Where a note is decides who sees it. Nothing written in a note opens it, so
there's nothing to misread and nobody can talk their way in.

  the owner     every note outside that folder, Shared, and their own. Never another
                adult's: that's the other person's privacy, so there's no switch for it
  an adult      their own, Shared as the owner answered, and the owner's other notes only
                if the owner opened them (household.Answers)
  a child       their own days and their "About me" note: reading and adding, nothing else in
                there. They add for their grown-ups and never read it back
  a guest       only what the owner opened: Shared, or the owner's other notes
  the Mac       what the owner opened there, and nothing in this folder

A child's folder opens to their grown-ups (household.looks_after), if the owner
said they may, only in a turn whose own words name that child. It isn't in an
ordinary list or search, and no background job reaches it.

Places are compared as the Mac's disk sees them: links followed, capitals and
accents evened out. A place in the folder that isn't one of these, or a name
that isn't anybody's, is closed to every line.

Which folder it is: setup leaves a hidden file in it with a mark that's also in
household.json, so it's known wherever the owner moves it and whatever they
call it. One with somebody else's mark, or that was ours in another notes
folder, is closed to every line, and so is one that lost its mark and isn't where setup
put it. The files are still on the owner's Mac, and they can open any of them by
hand.
"""
from __future__ import annotations

import os
import re
import secrets
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from assistant import config, household, private_logs
from assistant.household import ADULT, KID, MAC, OWNER

NAME = "Household notes"
SHARED, LISTS, PEOPLE, GROWN_UPS, DAYS, ABOUT = "Shared", "Lists", "People", "Grown-ups", "Days", "About me.md"
MARKER = ".made-by-setup"
READ, ADD, CHANGE = "read", "add", "change"
NOTHING, LOOK, LOOK_AND_ADD, ALL = frozenset(), frozenset({READ}), frozenset({READ, ADD}), frozenset({READ, ADD, CHANGE})
CLOSED = "that isn't open on this line"       # the same whether it's there or not
WALKED = 5000                                 # folders looked through for one that was moved


@dataclass(frozen=True)
class Place:
    """Where something is. `kind`: "other" (outside the household folder), "top"
    (that folder, or one in it that only holds people's), "shared", "person",
    "grown_ups" or "closed". `who` is the name of the person's folder."""
    kind: str
    who: str = ""
    rest: tuple[str, ...] = ()                # what's under it, evened out


def key(name: str) -> str:
    """A name as the Mac's disk tells names apart: capitals and accents evened out."""
    return unicodedata.normalize("NFD", unicodedata.normalize("NFD", name).casefold())


def root() -> Path:
    return Path(os.path.realpath(config.CFG["agent_dir"]))


def _recorded() -> dict:
    """What setup wrote about the folder, even while the rest of the file can't be used."""
    got = household.raw().get("notes_folder")
    return got if isinstance(got, dict) else {}


def _mark_in(folder: Path) -> str | None:
    """The mark in this folder, "" for one that can't be read, None for no mark at all."""
    try:
        with open(folder / MARKER, encoding="utf-8") as f:
            return f.read(200).strip()
    except (FileNotFoundError, NotADirectoryError):
        return None
    except (OSError, ValueError):
        return ""


def _keys(rec: dict, which: str) -> set[str]:
    got = rec.get(which)
    return {key(n) for n in (got if isinstance(got, list) else [got]) if isinstance(n, str) and n}


def _folder_of(real: Path, rec: dict) -> tuple[Path, bool] | None:
    """The household folder this is in, and whether it's the one setup made here.
    None for a note outside any."""
    top = root()
    if top not in real.parents:
        return None
    way = [real, *real.parents]
    way = way[:way.index(top)]
    for folder in way:
        mark = _mark_in(folder)
        if mark is not None:
            return folder, bool(mark) and mark == rec.get("mark")
    first = way[-1]
    if key(first.name) in _keys(rec, "closed"):
        return first, False
    if key(first.name) in _keys(rec, "name"):  # the mark's gone (a backup that leaves hidden files out): its name will do, here
        return first, rec.get("in") == str(top) and _marked(rec) is None
    return next(((f, False) for f in way if _looks_like_one(f)), None)


def _looks_like_one(folder: Path) -> bool:
    """Built like the household's folder. With no mark to say which it is (a copy
    put back from a backup that leaves hidden files out), it's closed to be safe."""
    return (folder / PEOPLE).is_dir() and ((folder / GROWN_UPS).is_dir() or (folder / SHARED / LISTS).is_dir())


def place(real: Path) -> Place:
    """Where this real path is. Whether anything's there doesn't matter."""
    found = _folder_of(real, _recorded())
    if found is None:
        return Place("other")
    folder, ours = found
    if not ours:
        return Place("closed")
    parts = tuple(key(p) for p in real.relative_to(folder).parts)
    if not parts or parts in ((key(PEOPLE),), (key(GROWN_UPS),)):
        return Place("top", rest=parts)
    if parts[0] == key(SHARED):
        return Place("shared", rest=parts[1:])
    if parts[0] in (key(PEOPLE), key(GROWN_UPS)):
        return Place("person" if parts[0] == key(PEOPLE) else "grown_ups", parts[1], parts[2:])
    return Place("closed")


def inside(real: Path) -> bool:
    """In a household folder, ours or not."""
    return _folder_of(real, _recorded()) is not None


# ---- who may ---------------------------------------------------------------------------------------

def names_them(words: str, person: household.Person) -> bool:
    """These words name this person: their whole name, their first name, or
    anything they're called."""
    said = key(str(words or "").replace("\u2019", "'"))
    calls = {person.name, person.name.split()[0], *person.called}
    return any(re.search(rf"(?<!\w){re.escape(key(c.strip()))}(?!\w)", said) for c in calls if c.strip())


def _as_answered(how_far: str) -> frozenset[str]:
    return {household.READ: LOOK, household.CHANGE: ALL}.get(how_far, NOTHING)


def allowed(line: str | None, real: Path, words: str = "", job: bool = False) -> frozenset[str]:
    """What this line may do with a note there: read it, add to it, change it.
    `words` are the person's own in this turn. Whether the line has notes at all,
    and how far they go at the Mac, is lockdown.refused's to say."""
    at, house = place(real), household.load()
    here = house.lines.get(line or "")
    if here is None or at.kind in ("closed", "top"):
        return NOTHING
    me = here.person
    if me is None:
        return ALL if line == MAC and at.kind == "other" else NOTHING
    if at.kind == "other":
        return ALL if me.tier == OWNER else _as_answered(me.answers.owners_notes)
    if at.kind == "shared":
        if at.rest[:1] == (key(LISTS),) and me.tier not in (OWNER, ADULT):
            return NOTHING                    # only through the list tool
        may = ALL if me.tier == OWNER else _as_answered(me.answers.shared)
        return may & LOOK if job else may     # putting something there is sharing it, and a job has nobody to ask
    theirs = next((p for p in house.people.values() if p.notes and p.notes == at.who), None)
    if theirs is None:
        return NOTHING
    if at.kind == "grown_ups":
        if theirs == me:
            return frozenset({ADD}) if me.tier == KID and at.rest else NOTHING
        return ALL if _asked_about(house, me, theirs, words, job) else NOTHING
    if theirs == me:
        if me.tier in (OWNER, ADULT):
            return ALL
        day = len(at.rest) == 2 and at.rest[0] == key(DAYS) and at.rest[1].endswith(".md")
        return LOOK_AND_ADD if me.tier == KID and (day or at.rest == (key(ABOUT),)) else NOTHING
    seen = household.NOTES in theirs.answers.grown_ups_see
    return LOOK if seen and _asked_about(house, me, theirs, words, job) else NOTHING


def _asked_about(house, me, child, words: str, job: bool) -> bool:
    return not job and household.looks_after(house, me.id, child.id) and names_them(words, child)


def lists(line: str | None, real: Path, words: str = "", job: bool = False) -> bool:
    """Whether this line may look in this folder. What's shown of it is checked
    one by one (notes_tool.py), so a folder that only leads to something open can
    be looked in."""
    at, here = place(real), household.load().lines.get(line or "")
    if here is None:
        return False
    me = here.person
    if at.kind == "top":
        return me is not None
    if real == root():
        return me is not None or line == MAC
    if at.kind == "other" and me is not None and (ours := folder()) is not None and real in ours.parents:
        return True                           # on the way to theirs, where the owner moved it
    if at.kind == "person" and me and me.tier == KID and at.who == me.notes:
        return at.rest in ((), (key(DAYS),))
    return READ in allowed(line, real, words, job)


def private(real: Path) -> bool:
    """A child's folder, or what's kept about them: never part of an ordinary
    list or search but the child's own, whoever may ask about it."""
    at = place(real)
    return at.kind == "grown_ups" or at.kind == "person" and any(
        p.notes == at.who and p.tier == KID for p in household.load().people.values())


def own(line: str | None, real: Path) -> bool:
    """In the folder of whoever has this line."""
    at, me = place(real), household.line(line).person
    return at.kind == "person" and me is not None and at.who == me.notes


def is_shared(real: Path) -> bool:
    return place(real).kind == "shared"


# ---- the folder itself ---------------------------------------------------------------------------------

def _below(top: Path):
    """Folders under this one, nearest first, hidden ones and links left out."""
    level, seen = [top], 0
    while level and seen < WALKED:
        after = []
        for folder in level:
            try:
                with os.scandir(folder) as found:
                    after += sorted(Path(e.path) for e in found if not e.name.startswith(".") and e.is_dir(follow_symlinks=False))
            except OSError:
                continue
        yield from after
        seen += len(after)
        level = after


def _marked(rec: dict) -> Path | None:
    """The folder with our own mark, wherever it is in the notes now."""
    mark, name = rec.get("mark"), rec.get("name")
    if not isinstance(mark, str) or not mark:
        return None
    if isinstance(name, str) and name and _mark_in(root() / name) == mark:
        return root() / name
    return next((f for f in _below(root()) if _mark_in(f) == mark), None)


def folder() -> Path | None:
    """The one setup made here, if it's there."""
    rec = _recorded()
    ours, name = _marked(rec), rec.get("name")
    if ours is None and isinstance(name, str) and name and (root() / name).is_dir():
        ours = root() / name
    return ours if ours is not None and place(ours).kind == "top" else None


def where() -> list[Path]:
    """Every household folder in the notes, ours or not, for the checks at the
    Mac (hooks.py)."""
    rec, ours = _recorded(), folder()
    known = _keys(rec, "name") | _keys(rec, "closed")
    out = {root() / n for n in (rec.get("name"),) if isinstance(n, str) and n} | ({ours} if ours else set())
    out |= {f for f in _below(root()) if f.parent == root() and key(f.name) in known or _mark_in(f) is not None or _looks_like_one(f)}
    return sorted(out)


def names() -> set[str]:
    """Every name a person's folder has in there. None of them is ever somebody
    new's (household.used_ids)."""
    out = set()
    for house in where():
        for part in (PEOPLE, GROWN_UPS):
            try:
                with os.scandir(house / part) as found:
                    out |= {key(e.name) for e in found if not e.name.startswith(".")}
            except OSError:
                continue
    return out


def make() -> Path | None:
    """Makes the folder, or finds the one that's there, and writes down which it
    is. Nothing for a house of one. A folder by that name that setup didn't make
    is left alone and another name is picked, so an old note about somebody never
    lands in front of them. Only setup calls this."""
    house = household.load()
    if house.problem or house.kind != "household":
        return None
    made: list[Path] = []

    def with_it(data: dict) -> dict:
        top = private_logs.owner_only(root())
        rec = data.get("notes_folder") if isinstance(data.get("notes_folder"), dict) else {}
        mark = rec["mark"] if isinstance(rec.get("mark"), str) and rec["mark"] else secrets.token_hex(16)
        closed = [n for n in rec["closed"] if isinstance(n, str)] if isinstance(rec.get("closed"), list) else []
        name = rec.get("name")
        name = name if isinstance(name, str) and name and "/" not in name and not name.startswith(".") else ""
        ours = _marked(rec)
        if ours is None and name and rec.get("in") == str(top) and _mark_in(top / name) is None \
                and ((top / name).is_dir() and not (top / name).is_symlink() or not os.path.lexists(top / name)):
            ours = top / name                 # still here but for its mark, or gone altogether: the same one again
        if ours is None:
            if name and os.path.lexists(top / name) and name not in closed:
                closed.append(name)           # it may be ours from before the notes moved here, or it may not
            name, n = NAME, 1
            while os.path.lexists(top / name) or key(name) in map(key, closed):
                n += 1
                name = f"{NAME} {n}"
            ours = top / name
        (ours / SHARED / LISTS).mkdir(mode=0o700, parents=True, exist_ok=True)
        if _mark_in(ours) != mark:
            private_logs.write(ours / MARKER, mark + "\n")
        made.append(ours)
        return {**data, "notes_folder": {"name": ours.name if ours.parent == top else "", "mark": mark, "in": str(top),
                                         **({"closed": closed} if closed else {})}}
    household.change(with_it)
    return made[0]


# ---- what a conversation is told -----------------------------------------------------------------------

def _called(p: household.Person) -> str:
    return p.called[0] if p.called else p.name.split()[0]


def about(line: str | None) -> str:
    """Which notes this line reaches, for the front of its conversation. "" when
    there's nothing to say."""
    house, ours = household.load(), folder()
    me = (house.lines.get(line or "") or household.Line("", None)).person
    if me is None or not household.may(line, "notes") or me.tier == OWNER and ours is None:
        return ""
    opened = me.answers.owners_notes
    others = "the owner's other notes" + ("" if opened == household.CHANGE else ", to read and not change")
    if ours is None:
        return f"Their notes tools reach {others}." if opened != household.OFF else \
            "There's no place for notes of theirs yet: the owner runs setup at the Mac, and it makes one."
    at = str(ours.relative_to(root()))
    shared = household.CHANGE if me.tier == OWNER else me.answers.shared
    said = []
    if shared == household.CHANGE:
        said.append(f"\u201c{at}/{SHARED}\u201d is shared with others in the house. Putting something there is sharing it: do it only when "
                    "they ask for that. The program asks them itself, so don't ask as well.")
    elif shared == household.READ:
        said.append(f"\u201c{at}/{SHARED}\u201d is shared: they can hear it, not change it.")
    if me.tier in (OWNER, ADULT) and me.notes:
        said.append(f"\u201c{at}/{PEOPLE}/{me.notes}\u201d is theirs alone"
                    + ("." if me.tier == OWNER else ": what they want written down goes there."))
    if me.tier == KID and me.notes:
        said.append(
            f"Theirs are \u201c{at}/{PEOPLE}/{me.notes}/{DAYS}\u201d, one note for each day named like 2026-01-31.md, and "
            f"\u201c{at}/{PEOPLE}/{me.notes}/{ABOUT}\u201d. You can read those and add to them, never change what's there. "
            f"Something for their grown-ups is added to a note in \u201c{at}/{GROWN_UPS}/{me.notes}\u201d and can't be read back.")
        said.append("If they ask who can see their notes, tell them the truth: " + (
            "their grown-ups can ask to hear them" if household.NOTES in me.answers.grown_ups_see else
            "their grown-ups can't ask an assistant for them")
            + ", and the owner can open any file on this Mac.")
    if me.tier != OWNER and opened != household.OFF:
        said.append(f"The owner opened {others}, to them.")
    children = [p for p in house.people.values() if p.notes and household.looks_after(house, me.id, p.id)]
    if children:
        said.append("They look after " + " and ".join(
            f"{_called(p)} (\u201c{at}/{GROWN_UPS}/{p.notes}\u201d is what the grown-ups keep"
            + (f", \u201c{at}/{PEOPLE}/{p.notes}\u201d is the child's own" if household.NOTES in p.answers.grown_ups_see else "") + ")"
            for p in children)
            + ". That opens only in a turn where they name the child, and never to a background job. Say what was asked, and don't "
              "copy it into another note.")
    said.append("Nobody else's own notes open here. Say so plainly, and don't look for another way to them.")
    return " ".join(said)
