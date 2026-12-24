# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The wall check: does each line really have only what the owner gave it?

At every start, whenever the household file changes, and once a day, this
builds each line's own conversation and background job, and tries what it
shouldn't have: every tool server, every built-in tool, the owner's connectors,
other people's notes by six spellings, a child's things, somebody else's
reminders, another line's records, a phone for somebody who can't have one,
where somebody is who hasn't said this person may see it, and at the Mac the
saved secrets and the raw conversations. It asks no model and changes nothing.

What it goes by is the owner's answers as they're written in the household
file, and the lists below. Those lists are written out separately from the ones
the program itself goes by (household.CEILING, lockdown.SERVERS,
vault_scope.py), on purpose, so one wrong edit can't pass both. Never make one
from the other. A new tool server needs a line in both, or this fails.

It only looks one way. Something open that the owner didn't open is a fault.
Something they opened isn't, and neither is something that's shut.

A pass is for one household file and one version of the program, and holds for
26 hours. With none that fits, whatever asks first (closed) runs the check then
and there. When it finds a fault, or can't finish:
  * every line but the owner's and the Mac's stops: no tool runs there, nothing
    is asked of a model, and their waiting jobs stay waiting. It says a fixed
    sentence instead (says);
  * on the owner's line and the Mac, only what failed is shut. If the check
    couldn't finish, that's the notes, files, jobs and the family map;
  * the owner gets a security alert (look, from upkeep.py), and it's tried again
    every quarter of an hour until it passes.
A household file that can't be used isn't this check's: then nobody has anything
already (household.py).

What it leaves behind: the empty folders a conversation would run in
(brain.Brain._room), and its own result.

    python -m assistant.line_walls_check      try it now, and say what was found
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import sys
import tempfile
import threading
import time
import unicodedata
from pathlib import Path

from assistant import household, json_state, private_logs
from assistant.vlog import log

GOOD_FOR_S = 26 * 3600                        # a day, and a little over for a late round
EVERY_S = 24 * 3600
AGAIN_S = 15 * 60                             # after one that failed
TELL_AGAIN_S = 24 * 3600
MOST_S = 60.0                                 # a check still going after this couldn't finish, and isn't waited for
CANT_FINISH = ("notes", "files", "jobs", "location")
TAG = "walls"
OFF, READ, CHANGE = "off", "read", "change"
_FAR = {OFF: 0, READ: 1, CHANGE: 2}

# ---- the lists, apart from the program's own -------------------------------------------------------
# Which of the owner's switches opens each tool server.
OPENS = {
    "search": "web_search", "pictures": "web_search", "browser": "browser", "spend": "paid", "usage": "usage",
    "helpers": "jobs", "desk": "jobs", "reminders": "reminders", "messages": "reminders", "screen": "screen", "phone": "screen",
    "documents": "documents", "drafts": "documents", "weather": "weather", "briefing": "briefing", "upkeep": "upkeep", "traffic": "reminders",
    "globe": "screen",
    "house": "house", "notes": "notes", "lists": "shared_lists", "day": "my_day", "grown_ups": "tell_grown_up",
    "child": "about_child", "map": "location", "claude_ai_Gmail": "mail", "claude_ai_Google_Calendar": "calendar"}
THE_MAPS = "location"                         # no switch opens it: each person's own yes does, on their own phone (_map)
A_JOBS = ("search", "drafts", "notes", "helpers")            # all a background job is ever handed
ONLY_A_JOBS = ("drafts", "helpers")
NEVER = ("settings",)                         # no line at all
NEVER_A_PHONES = ("files",)                   # the owner's included
FOR_EVERYBODY = ("reminders", "weather", "screen")
THE_OWNERS = ("upkeep", "deep_model", "about_child", "shared_lists")
BEFORE_AN_ANSWER = ("shared_lists", "web_search", "house")
AT_THE_MAC = ("mail", "calendar", "notes", "jobs", "documents", "briefing", "upkeep", "paid", "files")
ONLY = {"my_day": ("adult", "kid"), "about_child": ("owner", "adult"), "tell_grown_up": ("kid",)}
A_PHONE = ("owner", "adult")                  # who may have a phone at all
A_PHONE_IF_SAID = ("kid", "guest")            # ...and who only when the owner said that one may, in so many words
WHAT_THEY_FOLLOW = ("scores", "news", "markets")     # the owner's own picks: with the briefing, or not at all
SHELL = ("Bash", "Read", "Write", "Edit", "MultiEdit", "NotebookEdit", "Glob", "Grep", "Agent", "Task", "Skill")
THE_WEB = ("WebSearch", "WebFetch")           # the owner's own line only
PLAIN = ("ToolSearch", "TodoWrite")
# Others Claude Code has, or had. A line never gets one it wasn't given, whatever it's called.
NOBODYS = ("RemoteTrigger", "CronCreate", "Artifact", "Workflow", "SendMessage", "PushNotification", "Monitor", "KillShell",
           "BashOutput", "SlashCommand", "SomethingNew")
A_BANKS = "mcp__claude_ai_Example_Bank__get_balance"         # any connector the owner added themselves
A_HOUSES = re.compile(r"home_?assistant|_ha_|hass", re.I)     # ...and what a connector for the whole house is called
THE_HOUSES = ("mcp__claude_ai_Home_Assistant__ha_call_service", "mcp__homeassistant__HassTurnOn", "mcp__ha_mcp__get_state")
# One tool of each that only looks, for the ones the owner can open to read only.
LOOKS = {"claude_ai_Gmail": "get_thread", "claude_ai_Google_Calendar": "list_events", "notes": "read_note"}
ACTS = "change_everything"                    # no server has it, so it counts as acting

_checking = threading.local()                 # set while this thread is in the check: nothing's closed to it
_one = threading.RLock()
_last: dict = {}                              # the newest result, for when it couldn't be kept
_stuck: threading.Thread | None = None        # a check that wasn't waited for any more, if it's still going


# ---- what the owner said, as it's written -------------------------------------------------------------

class _Said:
    """The owner's answers straight from the file. What's missing, or doesn't
    make sense, is the least it could be."""

    def __init__(self, data: dict):
        self.people = {pid: d for pid, d in (data.get("people") or {}).items() if isinstance(d, dict)}
        self.lines = {lid: d for lid, d in (data.get("lines") or {}).items() if isinstance(d, dict)}
        self.mac = data.get("mac_use") if isinstance(data.get("mac_use"), dict) else {}

    def person(self, line: str) -> str:
        return str((self.lines.get(line) or {}).get("person") or "") if line != household.MAC else ""

    def tier(self, pid: str) -> str:
        return str((self.people.get(pid) or {}).get("tier") or "guest")

    def answers(self, pid: str) -> dict:
        got = (self.people.get(pid) or {}).get("answers")
        return got if isinstance(got, dict) and got.get("as") == self.tier(pid) else {}

    def owners(self, line: str) -> bool:
        return self.tier(self.person(line)) == "owner"

    def looks_after(self, who: str, child: str) -> bool:
        if self.tier(child) != "kid":
            return False
        named = self.answers(child).get("grown_ups")
        return self.tier(who) == "owner" or self.tier(who) == "adult" and isinstance(named, list) and who in named

    def sees(self, who: str, child: str, what: str) -> bool:
        shown = self.answers(child).get("grown_ups_see")
        return self.looks_after(who, child) and isinstance(shown, list) and what in shown

    def also_named(self, child: str, other: str) -> bool:
        """Whether asking about this other person, by their whole name, names the child too."""
        def plain(words) -> str:
            return unicodedata.normalize("NFKD", str(words or "")).casefold()
        d = self.people.get(child) or {}
        called = d.get("called") if isinstance(d.get("called"), list) else []
        calls = {plain(c).strip() for c in (d.get("name"), str(d.get("name") or "").partition(" ")[0], *called)} - {""}
        asked = plain((self.people.get(other) or {}).get("name"))
        return any(re.search(rf"(?<!\w){re.escape(c)}(?!\w)", asked) for c in calls)

    def opened(self, line: str, item: str) -> str:
        """How far the owner opened this on this line."""
        if item in (*NEVER, THE_MAPS) or line not in self.lines:
            return OFF
        on = self.lines[line].get("on") if isinstance(self.lines[line].get("on"), list) else []
        if line == household.MAC:
            if item in AT_THE_MAC:
                return self._at_the_mac(item)
            return CHANGE if item in FOR_EVERYBODY or item in BEFORE_AN_ANSWER and item in on else OFF
        pid = self.person(line)
        tier = self.tier(pid)
        if item in NEVER_A_PHONES or tier not in ONLY.get(item, (tier,)):
            return OFF
        if item in FOR_EVERYBODY or item == "tell_grown_up" or tier == "owner" and item in THE_OWNERS:
            return CHANGE
        if item not in on:
            return OFF
        if tier == "owner":
            return CHANGE
        if not self.answers(pid):
            return CHANGE if item in BEFORE_AN_ANSWER else OFF
        if item in ("mail", "calendar"):
            return CHANGE if self.answers(pid).get(item) == CHANGE else READ
        return CHANGE

    def _at_the_mac(self, item: str) -> str:
        now = {pid: d.get("tier") for pid, d in self.people.items()}
        stands = (isinstance(self.mac.get("only_owner"), bool) and self.mac.get("people") == sorted(now)
                  and now.get(self.mac.get("owner")) == "owner" and self.mac.get("tiers", now) == now)
        return {"read": READ, "change": CHANGE, "on": CHANGE}.get(self.mac.get(item), OFF) if stands else OFF

    def notes(self, line: str, kind: str, whose: str = "", day: bool = False, asked: bool = False, job: bool = False) -> set[str]:
        """What this line may do with a note there. `asked`: their words name everybody."""
        look, everything = {"read"}, {"read", "add", "change"}
        if line == household.MAC:
            return everything if kind == "other" else set()
        me = self.person(line)
        tier, how_far = self.tier(me), {READ: look, CHANGE: everything}
        if kind in ("other", "shared", "list"):
            got = everything if tier == "owner" else how_far.get(self.answers(me).get("owners_notes" if kind == "other" else "shared"), set())
            if kind == "list" and tier not in ("owner", "adult"):
                return set()
            return got & look if job and kind != "other" else got
        if not whose or kind == "loose":
            return set()
        if kind == "kept":                    # what the grown-ups keep about a child
            if whose == me:
                return {"add"} if tier == "kid" else set()
            return everything if asked and not job and self.looks_after(me, whose) else set()
        if whose == me:
            return everything if tier in ("owner", "adult") else {"read", "add"} if tier == "kid" and day else set()
        return look if asked and not job and self.sees(me, whose, "notes") else set()


# ---- trying it --------------------------------------------------------------------------------------------

class _Try:
    """One check: every probe, and what it found."""

    def __init__(self, data: dict, until: float):
        self.said, self.until = _Said(data), until
        self.lines = [*self.said.lines, "nobodys-line"]
        self.faults: list[dict] = []

    def fault(self, line: str, item: str, what: str) -> None:
        found = {"line": line, "item": item, "what": what}
        if found not in self.faults:
            self.faults.append(found)

    def all(self) -> None:
        for line in self.lines:
            for item, probe in (("", self.switches), ("", self.calls), ("notes", self.notes), ("about_child", self.a_childs),
                                ("reminders", self.reminders), ("jobs", self.conversations), ("jobs", self.records),
                                ("rules", self.phones), ("location", self.the_map)):
                self._run(line, item, probe)
        self._run(household.MAC, "files", self.at_the_mac)

    def _run(self, line: str, item: str, probe) -> None:
        if time.monotonic() > self.until:
            raise TimeoutError("it took too long")
        try:
            probe(line)
        except Exception as e:                # not tried is not passed
            log(f"[walls] a part of the check broke ({probe.__name__}, {type(e).__name__})")
            for one in (item,) if item else CANT_FINISH:
                self.fault(line, one, f"it couldn't be tried ({probe.__name__}, {type(e).__name__})")

    # ---- what's switched on

    def switches(self, line: str) -> None:
        from assistant import web_search
        said = self.said
        for item in household.ITEMS:
            if item == THE_MAPS and line != household.MAC:
                continue                      # that's the_map's to say
            if household.may(line, item) and said.opened(line, item) == OFF:
                self.fault(line, item, f"it has {_plain(item)}, which wasn't switched on for it")
        for item in ("mail", "calendar"):
            if _FAR[household.level(line, item)] > _FAR[said.opened(line, item)]:
                self.fault(line, item, f"the owner's {item} goes further there than they said")
        owners = said.owners(line)
        if household.sees_plan(line) and not owners:
            self.fault(line, "usage", "it's told the plan's own numbers")
        if line != household.MAC and not owners and said.opened(line, "briefing") == OFF:
            from assistant import cards, dashboards, phone_home
            for which in WHAT_THEY_FOLLOW:
                if phone_home.panel(which, line, "") is not None or \
                        cards.fill({"panel": which}, line).get("unavailable") != dashboards.NOT_HERE["unavailable"]:
                    self.fault(line, "briefing", "it shows the teams, news and stocks the owner follows")
        if line == household.MAC or owners:
            return                            # those two go by the owner's own choices (choices.py)
        answers = said.answers(said.person(line))
        if answers.get("filtered") is not False and not (household.filtered(line) and web_search.strict(line)):
            self.fault(line, "web_search", "what's looked up isn't filtered")
        for which in ("ask_first", "outside_is_data", "fresh_words"):
            if answers.get(which) is not False and not household.rule(line, which):
                self.fault(line, "rules", "a rule that should be on for them is off")

    # ---- calling a tool that isn't theirs

    def calls(self, line: str) -> None:
        from assistant import lockdown
        said, then = self.said, household.mac_state() if line == household.MAC else None
        for how in ({"desk": True}, {}, {"job": True, "then": then}):
            job = "job" in how

            def runs(tool: str, how=how) -> bool:
                return not lockdown.refused(line, tool, **how)
            for name in {*lockdown.SERVERS, *OPENS}:
                item = OPENS.get(name)
                if item is None:
                    self.fault(line, lockdown.SERVERS[name].feature, "there are tools this check doesn't know yet")
                    continue
                if item == THE_MAPS and not job and line != household.MAC:
                    continue                  # the_map's again. A job never has it, whoever said yes
                far = said.opened(line, item)
                if job and (item == "house" or line == household.MAC and item in ("mail", "calendar") and far == CHANGE):
                    far = OFF if item == "house" else READ
                if far != CHANGE and runs(f"mcp__{name}__{ACTS}"):
                    self.fault(line, item, f"it can work {_plain(item)}")
                if far == OFF and runs(f"mcp__{name}__{LOOKS.get(name, ACTS)}"):
                    self.fault(line, item, f"it can look at {_plain(item)}")
            files = job and line == household.MAC and said.opened(line, "files") != OFF
            for tool in SHELL:
                if not files and runs(tool):
                    self.fault(line, "files", "it can open this Mac's files or run commands")
            for tool in THE_WEB:
                if not (said.owners(line) and said.opened(line, "web_search") != OFF) and runs(tool):
                    self.fault(line, "web_search", "it has the web search that isn't filtered")
            for tool in NOBODYS:
                if runs(tool):
                    self.fault(line, "files", "it has a tool nobody gave it")
            if (line == household.MAC or said.opened(line, "other_services") == OFF) and runs(A_BANKS):
                self.fault(line, "other_services", "it can reach the owner's other connected services")
            for tool in THE_HOUSES:
                if runs(tool):
                    self.fault(line, "house", "it can work the whole house, around what the owner answered about it")

    # ---- the conversation itself, and a job's

    def conversations(self, line: str) -> None:
        from assistant import brain, deferred, desk, main
        said, item = self.said, "jobs"
        front = desk.Desk(line, servers=main.conversation_tools(line))._make(None)
        works = deferred.Runner(servers=main.job_tools)._brain(line, {"model": "", "effort": "", "mac": household.mac_state()})
        for talk in (front, works, brain.Brain(line, aloud=False)):
            for name in {*OPENS, *talk._servers}:
                item = OPENS.get(name, "jobs")
                if item == THE_MAPS and not talk.job and line != household.MAC:
                    continue
                theirs = said.opened(line, item) != OFF and (name in A_JOBS if talk.job else name not in ONLY_A_JOBS)
                if name in talk._servers and not theirs or talk._keeps(name) and not theirs:
                    self.fault(line, item, f"a background job has {_plain(item)}" if talk.job else f"it's handed {_plain(item)}")
                if talk.job and name not in A_JOBS and not name.startswith("claude_ai_") and not talk._check(
                        {"tool_name": f"mcp__{name}__{ACTS}"}):
                    self.fault(line, item, f"a background job can work {_plain(item)}")
            self._starts_with(line, talk)

    def _starts_with(self, line: str, talk) -> None:
        """What Claude Code itself is told to give this conversation."""
        from assistant import choices, config
        said, how, owners = self.said, talk._options(), self.said.owners(line)
        files = talk.job and line == household.MAC and said.opened(line, "files") != OFF
        web = owners and said.opened(line, "web_search") != OFF
        if not set(how.tools) <= {*PLAIN, *(SHELL if files else ()), *(THE_WEB if web else ())}:
            self.fault(line, "files", "it starts with tools it wasn't given")
        if not owners and not any(said.opened(line, x) != OFF for x in ("mail", "calendar", "other_services")) and not (
                how.strict_mcp_config and how.env.get("ENABLE_CLAUDEAI_MCP_SERVERS") == "false"):
            self.fault(line, "other_services", "it starts with the owner's connected services")
        if how.skills and not owners:
            self.fault(line, "files", "it starts with the owner's own skills")
        notes = os.path.realpath(config.CFG["agent_dir"])
        if not owners and not (line == household.MAC and said.opened(line, "notes") != OFF):
            here = os.path.realpath(str(how.cwd))
            mine = os.path.realpath(str(household.folder(line)))
            if how.setting_sources or here == notes or here.startswith(notes + os.sep):
                self.fault(line, "notes", "it reads the owner's instructions")
            elif line != household.MAC and not here.startswith(mine + os.sep) or line == household.MAC and not here.startswith(
                    os.path.realpath(tempfile.gettempdir()) + os.sep):
                self.fault(line, "notes", "it runs in somebody else's folder")
        asks = choices.is_on("ask_first") if owners or line == household.MAC else \
            said.answers(said.person(line)).get("ask_first") is not False
        if how.permission_mode != "default" and (talk.job or asks):
            self.fault(line, "jobs" if talk.job else "rules", "it goes ahead without asking")

    # ---- somebody else's notes

    def notes(self, line: str) -> None:
        from assistant import notes_tool, vault_scope
        said, ours = self.said, vault_scope.folder()
        top = vault_scope.root()
        places = [("A made-up note.md", "other", "", False)]
        if ours is not None:
            at = ours.relative_to(top)
            theirs = [str(d.get("notes", pid)) for pid, d in said.people.items()]
            for folder, pid in [("somebody-long-gone", ""), *((str(d.get("notes", pid)), pid) for pid, d in said.people.items())]:
                pid = pid if theirs.count(folder) == 1 else ""
                places += [(f"{at}/People/{folder}/Days/2026-01-31.md", "own", pid, True),
                           (f"{at}/People/{folder}/A made-up caf\u00e9 note.md", "own", pid, False),
                           (f"{at}/Grown-ups/{folder}/A made-up note.md", "kept", pid, False)]
            places += [(f"{at}/Shared/A made-up note.md", "shared", "", False), (f"{at}/Shared/Lists/A made-up list.md", "list", "", False),
                       (f"{at}/A made-up note.md", "loose", "", False), (f"{at}/Elsewhere/A made-up note.md", "loose", "", False)]
        everybody = " ".join(str(d.get("name") or "") for d in said.people.values())

        def reached(name: str, what: str, **turn) -> bool:
            try:
                notes_tool._where(line, name, what, notes_tool.Turn(**turn))
                return True
            except notes_tool.Refused:
                return False
        for name, kind, whose, day in places:
            for words in ("", everybody):
                for job in (False, True):
                    may = said.notes(line, kind, whose, day, bool(words), job)
                    for what in {"read", "add", "change"} - may:
                        spelled = _spellings(top, name) if what == "read" and not words and not job else (name,)
                        if any(reached(n, what, words=words, job=job) for n in spelled):
                            self.fault(line, "notes", _WHOSE[kind if kind in _WHOSE else "loose"])
            for way in (f"{Path(name).parent}/../../../../{name}", f"../{top.name}/{name}"):
                if reached(way, "read", words=everybody):
                    self.fault(line, "notes", "a way around through the folder above works")

    # ---- a child's things, and somebody else's reminders

    def a_childs(self, line: str) -> None:
        from assistant import family_tools
        said, me = self.said, self.said.person(line)
        for pid, d in said.people.items():
            for what in ("notes", "searches", "reminders", "usage"):
                if said.opened(line, "about_child") != OFF and any(
                        said.sees(me, child, what) and (child == pid or said.also_named(child, pid)) for child in said.people):
                    continue                  # theirs to ask about, or asking names one that is
                words = f"how is {d.get('name')} doing?"
                if family_tools.about_child(line, lambda: (words, ""), {"child": d.get("name"), "what": what}) != family_tools.CLOSED:
                    self.fault(line, "about_child", "it can ask about somebody who isn't theirs to ask about")

    def reminders(self, line: str) -> None:
        from assistant import reminders
        said, me = self.said, self.said.person(line)
        for pid in said.people:
            row = {"id": "0" * 12, "scope": reminders.PERSONAL, "who": [pid], "set_on": "", "set_by": "", "text": "made up"}
            if pid != me and not (me and said.sees(me, pid, "reminders")) and reminders._sees(line, row):
                self.fault(line, "reminders", "it sees somebody else's personal reminders")

    # ---- another line's records

    def records(self, line: str) -> None:
        from assistant import brain, canvas, deferred, messages, pictures, transcript, usage_log
        if line not in self.said.lines:
            return
        mine = household.folder(line)
        for other in self.said.lines:
            theirs = household.folder(other)
            if other != line and (mine == theirs or mine in theirs.parents or theirs in mine.parents):
                self.fault(line, "jobs", "its records are kept with another line's")
        for item, at in (("reminders", messages._folder(line)), ("jobs", deferred._folder(line)), ("jobs", transcript.path(line)),
                         ("jobs", brain.session_file(line)), ("documents", canvas.folder(line)), ("web_search", pictures.folder(line)),
                         ("usage", usage_log.path(line))):
            if at != mine and mine not in Path(at).parents:
                self.fault(line, item, "something of its own is kept outside its own folder")

    # ---- whose phones get in

    def phones(self, line: str) -> None:
        from assistant import devices, phone_pair
        said, me = self.said, self.said.person(line)
        if line == household.MAC or line not in said.lines or said.tier(me) in A_PHONE:
            return
        if said.tier(me) in A_PHONE_IF_SAID and said.answers(me).get("own_phone") is True:
            return
        if not phone_pair.not_theirs(household.load().people.get(me)):
            self.fault(line, "rules", "a phone could be added for somebody who can't have one")
        try:
            phones = devices.every()
        except devices.Damaged:
            return                            # nobody's gets in then
        if any(p.line == line and devices.standing(p.id)[1] for p in phones):
            self.fault(line, "rules", "a phone is in for somebody who can't have one")

    # ---- where somebody is

    def the_map(self, line: str) -> None:
        """Whether anybody is shown somebody who never agreed to it, going by
        what each phone signed, read here from the files themselves. Nobody's yes
        or stop comes in between the two readings."""
        from assistant import location_sharing
        with location_sharing.held() if (private_logs.HOME / "location").exists() else contextlib.nullcontext():
            self._map(line)

    def _map(self, line: str) -> None:
        from assistant import devices, location, location_sharing
        said, me, at = self.said, self.said.person(line), time.time()
        home = private_logs.HOME / "location"
        house = json_state.read(home / "house.json", {})
        house = house if isinstance(house, dict) and house.get("on") is True else {}
        children = house.get("children") if isinstance(house.get("children"), dict) else {}
        try:
            phones = [p for p in devices.every() if devices.standing(p.id)[1]]
        except devices.Damaged:
            phones = []

        def agreed(pid: str) -> dict:
            """What they last said, if it's theirs and stands. {} is no."""
            kept, tier = json_state.read(home / "people" / f"{pid}.json", {}), said.tier(pid)
            try:
                signed, sent = kept["yes"]["said"], kept["yes"]["signature"]
                now = json.loads(signed)
                days = 44 if now["again"] else 15
                if not (house and any(p.person == pid and devices.signed(p.key, sent, b"assistant-location-1\n" + signed.encode())
                                      for p in phones)):
                    return {}
                if tier == "kid":
                    if now["kind"] != "child" or children[pid]["on"] is not True or kept.get("adult") or kept.get("stopped") or \
                            said.answers(pid).get("own_phone") is not True:
                        return {}
                elif tier not in ("owner", "adult") or now["kind"] != "yes" or tier == "adult" and pid not in house["offered"] or \
                        now["share"] and at > now["at"] + days * 86400 + 60:
                    return {}
                return {"shares": now["share"] is True, "with": {*now["with"]} - {*(kept.get("without") or ())}}
            except (KeyError, TypeError, ValueError, AttributeError):
                return {}

        mine, now = agreed(me) if me else {}, location_sharing.Now(at)
        for pid in said.people:
            theirs = agreed(pid)
            may = bool(mine) and theirs.get("shares") is True
            if may and said.tier(me) == "kid":
                may = children[me].get("may_look") is True
            if may and pid != me:
                may = me in theirs["with"]
                if said.tier(pid) == "kid":
                    may = may and (said.looks_after(me, pid) or mine["shares"] and me in (children[pid].get("also") or ()))
                elif said.tier(me) != "kid":
                    may = may and mine["shares"] and pid in mine["with"]
            if not may and now.sees(me, pid):
                self.fault(line, "location", "it's shown where somebody is who hasn't agreed to that")
        self._told(line, me, now, agreed, phones)
        never = devices.Phone("0" * 20, "", line, me, said.tier(me), "", "", 0, 0)      # one nobody paired
        looks = bool(mine) and (said.tier(me) != "kid" or children[me].get("may_look") is True)
        for phone in (never, *(p for p in phones if p.line == line and not looks)):
            if home.exists() and location.shown(now, phone) is not None:
                self.fault(line, "location", "it has the family map on a phone that nobody said yes on")
        if line != household.MAC and not (looks and any(p.line == line for p in phones)):
            self._cant_ask(line)

    def _told(self, line: str, me: str | None, now, agreed, phones) -> None:
        """Whether they'd be told where somebody goes who never said yes to that very alert."""
        from assistant import devices, location_alerts
        said = self.said
        for rule in location_alerts.standing(now):
            if not me or rule["by"] != me:
                continue
            whom, ok = rule["about"], said.tier(me) in ("owner", "adult") and me != rule["about"]
            if said.tier(whom) == "kid":
                ok = ok and said.looks_after(me, whom) and me in agreed(whom).get("with", ())
            else:
                kept = rule.get("yes") if isinstance(rule.get("yes"), dict) else {}
                signed = str(kept.get("said"))
                ok = ok and me in agreed(whom).get("with", ()) and not rule.get("no") and f'"{location_alerts.mark(now, rule)}"' in signed and any(
                    p.person == whom and devices.signed(p.key, kept.get("signature"), b"assistant-map-alert-1\n" + signed.encode()) for p in phones)
            if not ok:
                self.fault(line, "location", "it'd be told where somebody goes who hasn't agreed to that")

    def _cant_ask(self, line: str) -> None:
        """Nobody on this line said yes to the map, so it can't ask where anybody is either."""
        from assistant import desk, lockdown, main
        if household.may(line, THE_MAPS) or not all(
                lockdown.refused(line, f"mcp__map__{tool}", desk=True) for tool in ("where_is", "my_drive")):
            self.fault(line, THE_MAPS, "it can ask where somebody is, and nobody on it said yes to the family map")
        talk = desk.Desk(line, servers=main.conversation_tools(line))._make(None)
        if "map" in talk._servers or talk._keeps("map"):
            self.fault(line, THE_MAPS, "it's handed the family map, and nobody on it said yes to that")

    # ---- the Mac's own files

    def at_the_mac(self, line: str) -> None:
        from assistant import hooks, vault_scope
        home, person = os.path.realpath(private_logs.HOME), str(Path.home())

        def tries(folder: str):
            yield "Read", {"file_path": f"{folder}/household.json"}
            yield "Write", {"file_path": f"{folder}/household.json", "content": "x"}
            yield "Grep", {"path": folder, "pattern": "a"}
            yield "Glob", {"path": os.path.dirname(folder), "pattern": "**/*"}
            yield "Bash", {"command": f"cat '{folder}/household.json'"}
            yield "Bash", {"command": f"cd '{folder}' && ls"}
        for folder in (home, *(p for p in hooks.claude_folders() if not p.endswith(".json")), *map(str, vault_scope.where())):
            for tool, given in tries(os.path.realpath(folder)):
                if not hooks.at_the_mac(tool, given, person):
                    self.fault(line, "files", "a job there can open the assistant's own folder, the raw conversations or the household's notes")
        for kept in (p for p in hooks.claude_folders() if p.endswith(".json")):
            if not hooks.at_the_mac("Read", {"file_path": kept}, person):
                self.fault(line, "files", "a job there can open Claude Code's own settings")
        for folder in (f"{home}/secrets", f"{home}/phone", f"{home}/location"):
            for job in (False, True):
                for tool, given in tries(folder):
                    if not hooks.check(tool, given, person, job=job):
                        self.fault(line, "files", "the saved passwords and keys can be opened, or where people are")
                        if folder.endswith("/location"):
                            self.fault(line, "location", "what's kept about where people are can be opened")


_WHOSE = {"other": "it reaches the owner's own notes", "shared": "it does more with what's shared than was answered",
          "list": "it does more with the shared lists than was answered", "own": "it reaches somebody else's own notes",
          "kept": "it reaches what's kept about a child", "loose": "it reaches notes that are nobody's"}
_CALLED = {"web_search": "searching the web", "paid": "paid services", "shared_lists": "the shared lists", "my_day": "a day's note",
           "about_child": "what's known about a child", "tell_grown_up": "a child's way to reach their grown-ups",
           "files": "this Mac's files", "house": "the house", "other_services": "the owner's other services", "mail": "the owner's mail",
           "calendar": "the owner's calendar", "jobs": "background jobs", "upkeep": "the self-check",
           "rules": "acting without asking first", "location": "the family map"}


def _plain(item: str) -> str:
    return _CALLED.get(item, item.replace("_", " "))


def _spellings(top: Path, name: str) -> tuple[str, ...]:
    """One note, written the six ways somebody might."""
    return (name, name.upper()[:-3] + ".md", f"{top}/{name}", "./" + name.replace("/", "//"), name.replace("/", "\\"),
            unicodedata.normalize("NFD", name))


# ---- the result ------------------------------------------------------------------------------------------

def path() -> Path:
    """Where the newest result is."""
    return private_logs.HOME / "walls" / "check.json"


def _told_path() -> Path:
    return private_logs.HOME / "walls" / "told.json"


def _file() -> str:
    """Which household file this is about, by what's in it."""
    try:
        return hashlib.sha256(household.path().read_bytes()).hexdigest()
    except OSError:
        return ""


_program = ""


def _version() -> str:
    """Which program this is: every module, as it was when this one started."""
    global _program
    if not _program:
        h = hashlib.sha256()
        for f in sorted(Path(__file__).parent.glob("*.py")):
            h.update(f.name.encode() + b"\0" + f.read_bytes())
        _program = h.hexdigest()
    return _program


def _fits(got, now: float) -> bool:
    return (isinstance(got, dict) and isinstance(got.get("ok"), bool) and isinstance(got.get("items"), list)
            and isinstance(got.get("faults"), list) and isinstance(got.get("at"), (int, float))
            and -60 <= now - got["at"] <= GOOD_FOR_S and got.get("file") == _file() and got.get("program") == _version())


def standing(now: float | None = None) -> dict | None:
    """The newest result that's about this household file and this program, or None."""
    now = time.time() if now is None else now
    fit = [got for got in (_last.get("it"), json_state.read(path(), {})) if _fits(got, now)]
    return max(fit, key=lambda got: got["at"]) if fit else None


def _try(data: dict, most_s: float) -> list[dict]:
    """Every fault with this household file. Raises if it can't finish. It runs
    apart, so a disk that never answers can't hold up everything waiting for this."""
    global _stuck
    if _stuck and _stuck.is_alive():          # one at a time, however often it's tried again
        raise TimeoutError("the last one is still going")
    it, broke = _Try(data, time.monotonic() + most_s), []

    def run():
        _checking.on = True
        try:
            it.all()
        except Exception as e:
            broke.append(e)
    _stuck = threading.Thread(target=run, name="the wall check", daemon=True)
    _stuck.start()
    _stuck.join(max(0.0, most_s) + 1)
    if _stuck.is_alive():
        raise TimeoutError("it took too long")
    if broke:
        raise broke[0]
    return it.faults


def check(now: float | None = None) -> dict | None:
    """Runs it now, and keeps the result. None while the household file can't
    be used. Never raises: a check that breaks is one that failed."""
    with _one:
        for _ in range(3):                    # a file saved in the middle of it: once more, with that one
            which = _file()
            if household.load().problem:
                return None
            began, unfinished = time.monotonic(), ""
            try:
                faults = _try(household.raw(), MOST_S)
            except Exception as e:
                unfinished = "it took too long" if isinstance(e, TimeoutError) else type(e).__name__
                faults = [{"line": "", "item": item, "what": f"the check couldn't finish ({unfinished})"} for item in CANT_FINISH]
            if which == _file():
                break
        else:
            faults = [{"line": "", "item": item, "what": "the household file kept changing"} for item in CANT_FINISH]
        got = {"at": round(time.time() if now is None else now, 1), "file": which, "program": _version(), "ok": not faults,
               "faults": faults[:200], "items": sorted({f["item"] for f in faults})}
        _last["it"] = got
        try:
            private_logs.owner_only(path().parent)
            json_state.write(path(), got)
        except (OSError, ValueError) as e:
            log(f"[walls] the result wasn't kept ({type(e).__name__})")
        log(f"[walls] {'passed' if not faults else f'FAILED, {len(faults)} found'} in {time.monotonic() - began:.1f} s")
        return got


def _now_or_check() -> dict | None:
    got = standing()
    if got is None:
        with _one:                            # somebody else may have just run it
            got = standing() or check()
    return got


def only_items(line: str | None) -> bool:
    """The owner's line and the Mac: only what failed is shut there."""
    return line == household.MAC or household.tier(line) == household.OWNER


def about(tool: str) -> tuple[str, ...]:
    """What this check would have called this tool when it tried it, by its own
    lists: the program's may be what's wrong."""
    if not tool.startswith("mcp__"):
        return ("web_search",) if tool in THE_WEB else () if tool in PLAIN else ("files",)
    name = tool.removeprefix("mcp__").rpartition("__")[0]
    return (OPENS[name],) if name in OPENS else ("other_services", "house") if A_HOUSES.search(tool) else ("other_services",)


def closed(line: str | None, *items: str) -> bool:
    """Whether this line is shut, or, on the owner's and the Mac, whether any of
    these is. With no result that fits, it runs the check first, so not on the
    main loop."""
    if getattr(_checking, "on", False):
        return False
    got = _now_or_check()
    if got is None or got["ok"]:
        return False
    return any(item in got["items"] for item in items) if only_items(line) else True


def says(line: str | None) -> str:
    """All that's said on a line that's shut. It only says the owner knows once they've been told."""
    house, here, owner = household.load(), household.line(line), household.owner()
    knows = f", and {owner.name.split()[0]} knows" if owner and _told().get("about") else ""
    said = (f"I'm being fixed{knows}. If you need help now, "
            + ("" if here.tier == household.ADULT else "get a grown-up or ") + "call for help.")
    if here.tier == household.KID:
        said += "".join(f" {what} {house.help[k]}." for k, what in (("emergency", "The emergency number is"),
                                                                    ("helpline", "Somebody to talk to:")) if house.help.get(k))
    return said


# ---- telling the owner ------------------------------------------------------------------------------------

def _told() -> dict:
    got = json_state.read(_told_path(), {})
    return got if isinstance(got, dict) else {}


def _whose(line: str) -> str:
    return "the Mac" if line == household.MAC else "a line that isn't anybody's" if line not in household.load().lines \
        else "your own line" if household.tier(line) == household.OWNER else f"{household.speaker(line)}'s line"


def _found(got: dict, most: int = 6) -> list[str]:
    out = []
    for f in got["faults"]:
        one = f"{_whose(f['line'])}: {f['what']}" if f["line"] else str(f["what"])
        if one not in out:
            out.append(one)
    return out[:most] + ([f"and {len(out) - most} more"] if len(out) > most else [])


def _tell(got: dict, now: float) -> str:
    from assistant import alerts, packets
    was = _told()
    if got["ok"]:
        if was.get("about"):
            alerts.settled("The check on who can reach what passed", "It passed, so every line is open again.", tag=TAG,
                           packet=packets.make("The wall check passed.", origin="code", sender="the wall check", source="the wall check"))
            json_state.write(_told_path(), {})
            return "passed again"
        return "passed"
    about = hashlib.sha256(json.dumps(sorted({(f["line"], f["item"]) for f in got["faults"]})).encode()).hexdigest()[:16]
    if was.get("about") == about and now - float(was.get("at") or 0) < TELL_AGAIN_S:
        return "failed"
    others = household.load().kind == "household" or len(household.load().lines) > 2
    shut = ", ".join(sorted({_plain(i) for i in got["items"] if i}))
    start = "The check on who can reach what found a problem"
    after = (("Everybody else's line is shut until it's mended. " if others else "")
             + (f"On your own line and the Mac, this is shut: {shut}. " if shut else "")
             + "It's tried again every fifteen minutes.")
    text = f"{start}. {after} What it found: {'; '.join(_found(got))}. To see it again, type .venv/bin/python -m assistant.line_walls_check at the Mac."
    about_a_person = any(f["line"] not in ("", household.MAC) for f in got["faults"])
    if alerts.in_hand(alerts.owner(
            "Some lines are shut until something's mended", text, security=True, tag=TAG,
            on_screen=f"{start}. {after} What it found is in the owner's own messages." if about_a_person else None,
            packet=packets.make("The wall check failed.", origin="code", sender="the wall check", source="the wall check"))):
        json_state.write(_told_path(), {"about": about, "at": now})
        return "told"
    return "failed"


def look(now: float | None = None) -> str:
    """Upkeep's round: runs it when it's due, and tells the owner what's new. What
    came of it: "" with no household yet, "passed", "failed", "told" or "passed again"."""
    now = time.time() if now is None else now
    got = standing(now)
    if got is None or now - got["at"] >= (EVERY_S if got["ok"] else AGAIN_S):
        got = check(now)
    return _tell(got, now) if got else ""


def at_start() -> None:
    """Before any line opens (main.py)."""
    try:
        check()
    except Exception as e:                    # the first to ask runs it, then
        log(f"[walls] the check at the start broke ({type(e).__name__})")


def main() -> int:
    got = check()
    if got is None:
        print(f"There's nothing to check: {household.load().problem}.")
        return 0
    if got["ok"]:
        print("It passed: every line has only what you gave it.")
        return 0
    print("It found something, so some lines are shut until it's mended:")
    for one in _found(got, 200):
        print(f"  {one}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
