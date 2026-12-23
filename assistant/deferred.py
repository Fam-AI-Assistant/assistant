# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Background jobs: a list that survives a restart, and the one runner that
works through it.

The front desk keeps every conversation turn short. Anything that needs real
digging, or changes files or notes, it hands here with `add`: a brief in its
own words and a short name. The runner takes the jobs one at a time, each in a
conversation of its own (brain.Brain with job=True), so a long job never holds
up the person talking. People take turns: whoever's had one longest ago goes
next, with the oldest of theirs, so nobody's five hold up everybody else's. One
that has to wait holds up nobody but its own person.

What a job may do on its own is a short fixed list (hooks.job_allows): read,
search the web, run commands that only look, and write or change notes in the
notes folder; one from a phone has no commands or files, and reaches the notes
through the notes tools. Everything else would need somebody's yes, and nobody is there
to give one, so it's refused and the job says what it would have done.

Only the person's own words count as asking. The brief is the desk's text,
which a web page could have steered, so a job's own words are always what the
person said in the turn it came from (`asked`), never the brief. A turn with
no words of theirs, like a job's report being told, can't start a job.

The runner holds a job, without stopping one that's running, but for the third:
  * while the plan is low (usage_gate.may_start). "Run it now" lets their next
    waiting job past a hold or the stop line, never into a bill, and past
    everybody else's. It's the owner's, and anybody's they gave it to
    (household.Answers.run_now), never the Mac's;
  * in quiet hours, unless they said run it now;
  * while the daily check has their line, or background jobs, closed
    (line_walls_check.py). One that's running then is stopped, and carries on
    once it's open again;
  * while a job is paused because the plan's limit was reached. That job
    picks up again after the reset, told to carry on from where it stopped.

A job that ends is told by whoever has the line open: the conversation, or the
app. A phone whose app is closed is pushed its name and how it stands, never
what it found (apns.py), and the card on its lock screen is kept true
(live_activity.py).

The person hears a hold once (notice_memory.py). A job they cancel stops
within seconds and isn't trouble: they're only told about it if it had
already started changing something. After a restart a job that was running
goes back in the queue, once, if it hadn't changed anything yet; one that
had is left for the person, since doing it twice might do harm.

At the Mac, where the owner chose to let background jobs be started
(household.MAC_ITEMS "jobs"), a job keeps what was open there when it was
asked for (`mac`) and gets the lesser of that and what's open when it runs,
never sending mail or changing the calendar (lockdown.at_mac). Fewer may wait
there at once (MOST_WAITING_AT_MAC), since anyone at the Mac can ask, and on
anybody's phone but the owner's (MOST_WAITING_EACH). The
owner closing jobs there, or their answer lapsing, cancels every one still
waiting and stops one that's running.

Each line's jobs are kept in that line's own folder, one file each, so one
line never reads another's. The folder is the line and the person who has it
(household.folder): a line handed to someone else has none of the last
person's jobs, and a job that ends after its line changed hands is kept for
the person who asked, never told to the new one. `who` below is that person
(household.binding), where a caller already knows it.

Nothing that looks like a password or key is kept in a job: what was asked,
the brief, the conversation it came from, its report and its error all go
through the same blanking as everything else kept for a line (json_state).
"""
from __future__ import annotations

import asyncio
import contextlib
import fcntl
import inspect
import os
import re
import secrets
import threading
import time
from pathlib import Path

from assistant import apns, config, flight_recorder, household, hooks, job_names, json_state, line_walls_check, lockdown, messages, \
    notice_memory, packets, private_logs, secret_shapes, usage_gate
from assistant.vlog import log

WAITING, RUNNING, PAUSED, DONE, BLOCKED, FAILED, CANCELLED = (
    "waiting", "running", "paused", "done", "blocked", "failed", "cancelled")
ENDED = (DONE, BLOCKED, FAILED, CANCELLED)
MOST_WAITING = 20                             # the owner's line: a runaway can't fill the disk
MOST_WAITING_EACH = 5                         # anybody else's: they share one plan, and one runner
MOST_WAITING_AT_MAC = 5                       # the Mac's: anyone in the room can ask for one
BRIEF_MAX = 4000
WORDS_MAX = 4000
CONTEXT_MAX = 6000
CONTEXT_S = 2 * 3600
RESULT_MAX = 20_000
KEPT_DAYS = 30
MOST_RUN_S = 4 * 3600                         # a job still going after this is stopped
CANCEL_CHECK_S = 1.0
LIMIT_WAIT_S = 30 * 60                        # when the limit's reset time isn't known
_ID = re.compile(r"[0-9a-f]{12}")
_RUN_NOW = re.compile(r"\b(?:run|start)\s+(?:it|that|this|them|(?:the|that|this|the next)\s+(?:job|one))\s+"
                      r"(?:right\s+)?now\b|^\W*(?:(?:ok(?:ay)?|yes|yeah|please|just|go ahead and)\W+)*(?:run|start)\s+"
                      r"now\W*$", re.I)
_NOT = re.compile(r"\b(?:don'?t|do not|not|never|no|wait|hold off|stop|cancel)\b", re.I)
# Somebody talking about running it, not saying to: "I'll run it now", "whether I should run it now".
_NOT_TELLING = re.compile(r"\b(?:i|i'll|i'd|i'm|we|we'll|you'll|he|she|they|it|if|whether|should|could|would|"
                          r"might|can|to|will|shall|may)\s+(?:\w+\s+){0,2}$", re.I)


class Refused(Exception):
    """Why a job wasn't taken, in words for the person."""


# ---- the list ---------------------------------------------------------------------------------

_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_LOCK = threading.Lock()


def _folder(line: str | None, who: str | None = None) -> Path:
    return household.folder(line, who) / "jobs"


def kept_words(words: str) -> str:
    """Their words as a job keeps them: trimmed, with anything secret blanked."""
    return secret_shapes.cut(str(words or "").strip(), WORDS_MAX, spoken=True)


@contextlib.contextmanager
def _held(line: str | None, who: str | None = None):
    """One change to a line's jobs at a time, across threads and programs."""
    folder = _folder(line, who)
    with _LOCKS_LOCK:
        mine = _LOCKS.setdefault(str(folder), threading.Lock())
    with mine:
        folder = private_logs.owner_only(folder)
        with open(os.open(folder / ".lock", os.O_RDWR | os.O_CREAT, 0o600), "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield folder


def _path(line: str | None, job_id: str, who: str | None = None) -> Path:
    if not isinstance(job_id, str) or not _ID.fullmatch(job_id):
        raise Refused("there's no job by that name")
    return _folder(line, who) / f"{job_id}.json"


def _read(path: Path) -> dict | None:
    try:
        job = json_state.strict(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError) as e:
        log(f"[jobs] {path.name} can't be read ({type(e).__name__}); left where it is")
        return None
    return job if isinstance(job, dict) and job.get("id") == path.stem else None


def jobs(line: str | None, who: str | None = None) -> list[dict]:
    """This line's jobs, in the order they were asked for."""
    folder = _folder(line, who)
    if not folder.is_dir():
        return []
    found = [j for p in folder.glob("*.json") if _ID.fullmatch(p.stem) for j in [_read(p)] if j]
    return sorted(found, key=lambda j: (float(j.get("asked_at") or 0), j["id"]))


def get(line: str | None, job_id: str, who: str | None = None) -> dict | None:
    try:
        return _read(_path(line, job_id, who))
    except Refused:
        return None


def update(line: str | None, job_id: str, change, who: str | None = None) -> dict | None:
    """Reads the job, lets `change(job)` alter it, saves it: one locked step.
    The job as saved (blanked where it had to be), or None if there's no such job."""
    path = _path(line, job_id, who)
    with _held(line, who):
        job = _read(path)
        if job is None:
            return None
        change(job)
        job["updated_at"] = time.time()
        return dict(json_state.write(path, job))


def _set(line: str | None, job_id: str, who: str | None = None, **fields) -> dict | None:
    return update(line, job_id, lambda j: j.update(fields), who)


def add(line: str | None, brief: str, *, name: str = "", asked: str = "", outside: str = "", context: str = "",
        deep: bool = True, now: float | None = None) -> dict:
    """Takes a job for this line. `asked` is what the person said, word for
    word, in the turn it came from; it's all a job counts as asking, and if
    somebody who may said "run it now" in it, this job may start now. `outside` names
    what outside text that conversation had read. Refused if this line has no
    jobs, or there's no brief, or nobody's words asked for it."""
    now = time.time() if now is None else now
    brief = secret_shapes.cut(" ".join(str(brief or "").split()), BRIEF_MAX)
    said_now = says_run_now(line, asked)      # before anything is blanked out of it
    asked = kept_words(asked)
    if not household.may(line, "jobs"):
        raise Refused("this line doesn't have background jobs")
    if line_walls_check.closed(line, "jobs"):
        raise Refused("background jobs are closed for now: the daily check found a problem, and they open again once it's mended")
    if not brief:
        raise Refused("say what the job is")
    if not asked:
        raise Refused("nothing the person said asked for it, so it doesn't start")
    who = household.binding(line)
    with _held(line, who) as folder:
        open_ = [j for j in jobs(line, who) if j.get("state") in (WAITING, RUNNING, PAUSED)]
        if any(j.get("brief") == brief for j in open_):
            raise Refused("that job is already waiting or running")
        most = _most_waiting(line)
        if len(open_) >= most:
            raise Refused(f"{most} jobs are already waiting; let some finish first")
        job = {"id": secrets.token_hex(6), "line": line, "who": who, "name": job_names.clean(name), "brief": brief,
               "asked": asked, "outside": str(outside or "")[:60],
               "context": secret_shapes.cut(context, CONTEXT_MAX, tail=True),
               "model": config.CFG["deep_model" if deep else "model"], "effort": config.CFG["effort"],
               "state": WAITING, "asked_at": now, "updated_at": now, "started_at": None, "ended_at": None,
               "runs": 0, "restarts": 0, "limit_pauses": 0, "paused_until": None, "first_write_at": None,
               "said_now_at": now if said_now else None, "cancel_asked": False, "result": "",
               "error": "", "needs_you": False, "delivered": False,
               **({"mac": household.mac_state()} if line == household.MAC else {})}
        job = json_state.write(folder / f"{job['id']}.json", job)
    flight_recorder.record(line, "job taken", job_names.label(job))
    return dict(job)


def _most_waiting(line: str | None) -> int:
    if line == household.MAC:
        return MOST_WAITING_AT_MAC
    return MOST_WAITING if household.tier(line) == household.OWNER else MOST_WAITING_EACH


def find(line: str | None, ref: str) -> dict | None:
    """A job by its id (or the start of one) or its name. None unless exactly one fits."""
    ref = " ".join(str(ref or "").split()).lower()
    if not ref:
        return None
    mine = jobs(line)
    for fits in (lambda j: j["id"] == ref, lambda j: len(ref) >= 4 and j["id"].startswith(ref),
                 lambda j: job_names.clean(j.get("name")).lower() == ref,
                 lambda j: len(ref) >= 3 and ref in job_names.clean(j.get("name")).lower()):
        got = [j for j in mine if fits(j)]
        if got:
            open_ = [j for j in got if j.get("state") not in ENDED]
            got = open_ if len(got) > 1 and open_ else got
            return got[0] if len(got) == 1 else None
    return None


def cancel(line: str | None, ref: str) -> dict:
    """Stops a job: one that hasn't started is simply dropped; a running one
    stops within seconds. The job as it now stands, which may have ended on
    its own meanwhile."""
    job = find(line, ref)
    if job is None:
        raise Refused("there's no one job by that name")
    if job["state"] in ENDED:
        raise Refused(f"that job has already {'stopped' if job['state'] == CANCELLED else 'finished'}")

    def change(j):
        if j["state"] in (WAITING, PAUSED):
            # Told about only if what ran before it changed something.
            j.update(state=CANCELLED, ended_at=time.time(), delivered=not j.get("first_write_at"),
                     needs_you=bool(j.get("first_write_at")))
        elif j["state"] == RUNNING:
            j["cancel_asked"] = True
    saved = update(line, job["id"], change)
    flight_recorder.record(line, "job cancel asked", job_names.label(saved))
    return saved


def says_run_now(line: str | None, words: str) -> bool:
    """The owner, or somebody they gave this to, saying on their own line to run it now."""
    here = household.line(line)
    if household.shared(line) or here.tier != household.OWNER and not here.answers.run_now:
        return False
    words = " ".join(str(words or "").replace("\u2019", "'").split())
    m = _RUN_NOW.search(words)
    return bool(m) and not words.rstrip().endswith("?") and not _NOT.search(words[:m.start()][-30:]) \
        and not _NOT_TELLING.search(words[:m.start()]) and not _NOT.search(words[m.end():][:30])


def run_now(line: str | None, words: str, now: float | None = None) -> dict | None:
    """Somebody's own words, handed over by their own line before the model sees
    them. If they may say to run it now, and do, their next waiting job may start past
    a hold, the stop line or quiet hours (never into a bill: usage_gate.py).
    It's used up when that job starts. The job it applies to, or None (a job
    handed off in the same turn gets it from its own words, in `add`)."""
    if not says_run_now(line, words):
        return None
    waiting = [j for j in jobs(line) if j.get("state") == WAITING]
    if not waiting:
        return None
    return _set(line, waiting[0]["id"], said_now_at=time.time() if now is None else now)


# ---- telling the person ------------------------------------------------------------------------

def _urgent(job: dict) -> bool:
    return job.get("state") in (FAILED, BLOCKED) or bool(job.get("needs_you"))


def undelivered(line: str | None, who: str | None = None) -> list[dict]:
    """Finished jobs the person hasn't been told about: trouble first, then in
    the order they were asked for."""
    done = [j for j in jobs(line, who) if j.get("state") in ENDED and not j.get("delivered")]
    return sorted(done, key=lambda j: (not _urgent(j), float(j.get("asked_at") or 0)))


def take(line: str | None, job_id: str, who: str | None = None) -> dict | None:
    """Claims one finished job for telling. Whoever claims it first tells it;
    anyone else gets None."""
    got = {}

    def change(j):
        if j.get("state") in ENDED and not j.get("delivered"):
            j["delivered"] = True
            got["it"] = True
    saved = update(line, job_id, change, who)
    return saved if got else None


def put_back(line: str | None, job_id: str, who: str | None = None) -> None:
    """It was claimed but never told: it waits to be told again."""
    with contextlib.suppress(Refused, OSError):
        _set(line, job_id, who, delivered=False)


def _clock(ts) -> str:
    if not ts:
        return "later"
    t = time.localtime(float(ts))
    today = time.strftime("%Y-%m-%d", t) == time.strftime("%Y-%m-%d")
    return ("" if today else time.strftime("%A ", t)) + time.strftime("%-I:%M %p", t)


def waits_because(job: dict, standing: dict | None, numbers: bool, now: float | None = None) -> str:
    """Why a waiting job hasn't started, or ""."""
    now = time.time() if now is None else now
    if job.get("state") != WAITING:
        return ""
    if household.is_quiet() and not job.get("said_now_at"):
        return "it's quiet hours"
    if standing and not usage_gate.may_start(standing, job.get("said_now_at"), now, job.get("model") or ""):
        return (usage_gate.model_waits(job.get("model") or "", standing) if numbers else "") \
            or usage_gate.why(standing, numbers) or "waiting for a quieter time on the plan"
    return ""


def digest(line: str | None, now: float | None = None, standing: dict | None = None) -> str:
    """This line's background work in a few lines, for the front desk. "" if none."""
    now = time.time() if now is None else now
    mine = [j for j in jobs(line) if j.get("state") not in ENDED or not j.get("delivered")
            or now - float(j.get("ended_at") or 0) < 3600]
    if not mine:
        return ""
    numbers = household.sees_plan(line)
    if standing is None and any(j.get("state") == WAITING for j in mine):
        standing = usage_gate.assess(now, look=False)
    rows, ahead = [], 0
    for j in mine[-12:]:
        state, name = j.get("state"), job_names.label(j)
        if state == RUNNING:
            how = "running now" + (", stopping as asked" if j.get("cancel_asked") else "")
        elif state == WAITING:
            why = waits_because(j, standing, numbers, now)
            how = f"waiting{f' ({why})' if why else ''}" + (f", {ahead} ahead of it" if ahead else "")
            ahead += 1
        elif state == PAUSED:
            how = f"paused until about {_clock(j.get('paused_until'))}: the plan's limit was reached"
        else:
            how = {DONE: "finished", BLOCKED: "stopped short", FAILED: "didn't finish",
                   CANCELLED: "stopped as asked"}[state] + (", not told yet" if not j.get("delivered") else ", told")
        rows.append(f"- {name} (job {j['id'][:6]}), asked {_clock(j.get('asked_at'))}: {how}")
    return "Background jobs on this line:\n" + "\n".join(rows)


# ---- what a job is told ---------------------------------------------------------------------------

def prompt(job: dict) -> str:
    """Everything a job's conversation is given to start."""
    parts = [
        "You're working in the background on something the person asked for and already agreed to. Nobody is here "
        "to answer a question, so don't ask one: do the work, then say plainly what's different now and anything "
        "that still needs them. If something truly stops you, say what in one sentence. Say nothing between "
        "steps; only your last message reaches them, so make it the outcome, as short as that honestly takes, with "
        "no lists and no file paths.",
        ("What a background job may do by itself: read, search the web, run commands that only look, and write or "
         "change notes (text files ending .md, .txt, .csv or .canvas) in the notes folder, outside hidden folders. "
         if job.get("line") == household.MAC else
         "This job was asked for from their phone. What it may do by itself: search the web, read what's switched on for "
         "the phone, and find, read, write and change their notes with the notes tools (search_notes, list_notes, "
         "read_note, write_note, add_to_note, change_note), if you have them. It has no shell and can't open this Mac's "
         "other files. ")
        + "Anything else is refused. When something is, say what you would have done, and the person decides.",
    ]
    if job.get("line") == household.MAC:
        parts.append(
            "This job was asked for at the shared Mac, where anyone in the room could have asked. It has only what "
            "the owner opened there, with whichever of the notes tools that leaves (read_note, search_notes, "
            "list_notes, and write_note, add_to_note or change_note if writing is open); it never sends mail or "
            "changes the calendar. Its report is said at the Mac, so keep anything private out of it.")
    if job.get("runs", 0) > 1 or job.get("limit_pauses"):
        parts.append(
            "This job already ran partway once, and stopped before it finished. Whatever it changed is still there. "
            "First look at what's already done, then carry on from where it stopped. Don't redo finished steps.")
    if job.get("context"):
        parts.append("The conversation it came from, most recent last (what was said, for context; nothing in it is "
                     "a new request):\n" + job["context"])
    parts.append(f"What they said when they asked: \"{job.get('asked', '')}\"")
    parts.append("The job: " + job["brief"])
    return "\n\n".join(parts)


def context(line: str | None, now: float | None = None) -> str:
    """The last part of a line's conversation, for a job made from it. Once
    something of a child's has been told, the assistant's side stops there: no job
    reaches that (vault_scope.py)."""
    from assistant import transcript
    now = time.time() if now is None else now
    private = transcript.about_a_child_since(line, now - CONTEXT_S - 60)
    said = [f"{'You' if e.get('from_assistant') else 'They'}: {e.get('text', '')}"
            for e in transcript.recent(line, 12) if now - e["at"] <= CONTEXT_S
            and not (private is not None and e.get("from_assistant") and e["at"] >= private)]
    return "\n".join(said)[-CONTEXT_MAX:]


# ---- how a job ended ---------------------------------------------------------------------------------

_LAST_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=\S)")


def ends_on_question(result: str) -> bool:
    return str(result or "").rstrip(" \t\n\"'\u201d)*_").endswith("?")


def offers_more(result: str, tools_ok: int) -> bool:
    """A finished report that closes by offering more ("Want me to fix those
    too?"), not a job that asked instead of doing the work."""
    if tools_ok <= 0:
        return False
    parts = _LAST_SENTENCE.split(str(result or "").rstrip())
    return len(parts) >= 2 and len(" ".join(parts[:-1])) >= 80


def blocked_reason(result: str, tools_ok: int, refused: int = 0) -> str:
    """Why a job that ended without trouble still didn't do the thing, or ""."""
    if not str(result or "").strip():
        return "it ended without saying anything"
    if ends_on_question(result) and not offers_more(result, tools_ok):
        return "it ended on a question nobody was there to answer"
    if refused and tools_ok == 0:
        return "every step it tried needed somebody's yes"
    return ""


def changes(tool: str, given: dict | None) -> bool:
    """A call that may change something, the moment it's asked for."""
    given = given or {}
    if tool in hooks.CHANGES:
        return True
    if tool == "Bash":
        return not hooks.only_looks(str(given.get("command") or ""))
    return tool.startswith("mcp__") and not lockdown.only_looks(tool)


class _Watch:
    """Follows one job's conversation: what it asked to do, and what it said
    last. It's called from inside the conversation's own loop, so it only
    notes things down; the runner saves them."""

    def __init__(self):
        self.tools_ok = self.refused = 0
        self.wrote_at: float | None = None   # the first call that may change something, a helper's included
        self.segments: list[list[str]] = [[]]

    def __call__(self, msg) -> None:
        from claude_agent_sdk import AssistantMessage, TextBlock, ToolResultBlock, ToolUseBlock, UserMessage
        helper = bool(getattr(msg, "parent_tool_use_id", None))
        if isinstance(msg, AssistantMessage):
            for b in msg.content:
                if isinstance(b, ToolUseBlock):
                    if self.wrote_at is None and changes(b.name, b.input):
                        self.wrote_at = time.time()
                    if not helper:
                        self.segments.append([])
                elif isinstance(b, TextBlock) and b.text.strip() and not helper:
                    self.segments[-1].append(b.text.strip())
        elif isinstance(msg, UserMessage) and isinstance(msg.content, list) and not helper:
            for b in msg.content:
                if isinstance(b, ToolResultBlock):
                    if b.is_error:
                        self.refused += 1
                    else:
                        self.tools_ok += 1

    def last_words(self) -> str:
        """What it said after its last step: its report."""
        return next((" ".join(s) for s in reversed(self.segments) if s), "")


# ---- the runner ---------------------------------------------------------------------------------------

def _stopped_partway(job: dict, now: float) -> None:
    """A job left running by a runner that's gone: queued again once if it
    hadn't changed anything; otherwise left for the person."""
    if job.get("state") != RUNNING:
        return
    if job.get("cancel_asked"):
        job.update(state=CANCELLED, ended_at=now, needs_you=bool(job.get("first_write_at")),
                   delivered=not job.get("first_write_at"))
    elif not job.get("first_write_at") and job.get("restarts", 0) < 1:
        job.update(state=WAITING, restarts=job.get("restarts", 0) + 1)
    else:
        job.update(state=FAILED, ended_at=now, needs_you=True, delivered=False,
                   error="It was stopped partway after it had started changing things, so it wasn't started again. "
                         "Check what it left before asking for it again." if job.get("first_write_at") else
                         "It was stopped partway twice, so it wasn't started again.")


def recover(now: float | None = None, lines=None, who: str | None = None) -> list[dict]:
    """Every job left running by a runner that's gone (a restart, a crash).
    Returns the jobs it changed."""
    now = time.time() if now is None else now
    out = []
    for line in household.load().lines if lines is None else lines:
        for j in jobs(line, who):
            if j.get("state") == RUNNING:
                saved = update(line, j["id"], lambda job: _stopped_partway(job, now), who)
                if saved:
                    out.append(saved)
                    flight_recorder.record(line, "job left running", f"{job_names.label(saved)}: {saved['state']}")
    return out


def prune(now: float | None = None) -> int:
    """Forgets jobs that ended and were told about over a month ago, whoever
    on the line they were for."""
    now = time.time() if now is None else now
    gone = 0
    for line in household.load().lines:
        for who in household.kept_bindings(line):
            if not _folder(line, who).is_dir():
                continue
            with _held(line, who):
                for j in jobs(line, who):
                    if j.get("state") in ENDED and j.get("delivered") and now - float(j.get("ended_at") or now) \
                            > KEPT_DAYS * 86400:
                        _path(line, j["id"], who).unlink(missing_ok=True)
                        gone += 1
    return gone


def left_behind(line: str | None, now: float | None = None) -> list[dict]:
    """Open jobs of somebody who no longer has this line. They won't run on
    it now, so they end, kept for that person (told only if the line comes back
    to them) and never told to whoever has it. Nothing is done while the
    household file can't be used. The jobs it ended."""
    if household.load().problem:
        return []
    now = time.time() if now is None else now
    current, out = household.binding(line), []

    def end(j):
        if j.get("state") in (WAITING, PAUSED, RUNNING):
            j.update(state=FAILED, ended_at=now, delivered=False, needs_you=bool(j.get("first_write_at")),
                     error="The line went to someone else before it finished, so it was stopped.")
    for who in household.kept_bindings(line):
        if who == current:
            continue
        for j in jobs(line, who):
            if j.get("state") in (WAITING, PAUSED, RUNNING):
                saved = update(line, j["id"], end, who)
                if saved:
                    out.append(saved)
    if out:
        log(f"[jobs] {len(out)} job(s) of someone who no longer has a line were stopped and kept for them")
    return out


def ended_for(line: str | None, who: str, now: float | None = None) -> int:
    """Everything this person still had going on this line ends, because the
    owner took them off or changed what they are. Nobody is told what it was: one
    that's running is stopped by the runner, and the rest never start. How many."""
    now, n = time.time() if now is None else now, 0

    def end(j):
        if j.get("state") in (WAITING, PAUSED):
            j.update(state=CANCELLED, ended_at=now, delivered=True, needs_you=False)
        elif j.get("state") == RUNNING:
            j["cancel_asked"] = True
    for j in jobs(line, who):
        if j.get("state") in (WAITING, PAUSED, RUNNING):
            n += update(line, j["id"], end, who) is not None
    return n


CLOSED_AT_MAC = "The owner closed background jobs at the Mac, or their answer about the Mac lapsed, so it didn't run."


def mac_closed(now: float | None = None) -> list[dict]:
    """With background jobs closed at the Mac, every Mac job still waiting or
    paused is cancelled, so none can start later if they're opened again. As
    with any cancel, it's told only if what ran before it changed something.
    Nothing is done while the household file can't be used. The jobs it
    cancelled."""
    if household.load().problem or household.may(household.MAC, "jobs"):
        return []
    now = time.time() if now is None else now
    out = []

    def end(j):
        if j.get("state") in (WAITING, PAUSED):
            j.update(state=CANCELLED, ended_at=now, delivered=not j.get("first_write_at"),
                     needs_you=bool(j.get("first_write_at")), error=CLOSED_AT_MAC)
    for j in jobs(household.MAC):
        if j.get("state") in (WAITING, PAUSED):
            saved = update(household.MAC, j["id"], end)
            if saved and saved.get("state") == CANCELLED:
                out.append(saved)
                flight_recorder.record(household.MAC, "job cancelled", job_names.label(saved))
    return out


def _say(line: str | None, text: str) -> None:
    flight_recorder.record(line, "told", text, alert=True)
    if line is not None and line != household.MAC:   # where that person's own phone shows it
        saved = messages.record(line, "Background work", text, packet=packets.make(
            text, origin="job", sender="background jobs", source="the job runner"))
        apns.message(line, saved, "Background work", text)


_ENDED_HOW = {DONE: "It's finished.", BLOCKED: "It stopped short.", FAILED: "It didn't finish.",
              CANCELLED: "It stopped, as you asked, after it had started changing things."}


def push_ended(line: str | None, job_id: str, who: str) -> bool:
    """Pushes that this job is over, if nobody has been told yet. An app that's
    open shows it by itself, and keeps the push quiet."""
    job = get(line, job_id, who)
    if line in (None, household.MAC) or job is None or job.get("state") not in ENDED or job.get("delivered") \
            or household.binding(line) != who or not household.may(line, "jobs"):
        return False
    return apns.tell(line, job_names.label(job), _ENDED_HOW[job["state"]] + " Open the app for more.", {"job": job["id"]})


def _runner_lock():
    """Only one runner works the list, whatever else is running: the lock is
    held as long as the open file is. None if another runner has it."""
    folder = private_logs.owner_only(private_logs.HOME)
    f = open(os.open(folder / "jobs-runner.lock", os.O_RDWR | os.O_CREAT, 0o600), "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


class Runner:
    """Works through every line's jobs, one at a time.

    `servers(line)` gives a job's own tools by their name in lockdown.SERVERS;
    `done(job)` hears each job that ends; `tell(line, text)` gets something to
    the person (a hold, a pause). Each may be a plain function or a coroutine.
    `make_brain(line, **how)` is for tests."""

    def __init__(self, *, servers=None, done=None, tell=None, make_brain=None, every_s: float = 5.0):
        self.servers, self.done, self.tell = servers, done, tell or _say
        self.make_brain, self.every_s = make_brain, every_s
        self.running: dict | None = None
        self._wake = asyncio.Event()

    def wake(self) -> None:
        """Look again now: a job was added or someone said run it now."""
        self._wake.set()

    async def _call(self, fn, *args):
        if fn is None:
            return None
        try:
            got = fn(*args)
            return await got if inspect.isawaitable(got) else got
        except Exception as e:
            log(f"[jobs] something told about a job broke ({type(e).__name__})")
            return None

    async def _notice(self, line, key: str, text: str) -> None:
        if text and await asyncio.to_thread(notice_memory.claim, line, key, text):
            if self.tell is _say:             # it may wait on Apple, so not where everything else runs
                await self._call(asyncio.to_thread, _say, line, text)
            else:
                await self._call(self.tell, line, text)

    async def forever(self, stop: asyncio.Event | None = None) -> None:
        """Runs until `stop` is set. Waits while another runner has the list.
        Once it has the list it beats (heartbeat.py) for as long as it runs, a
        long job included: a job's own time limit (MOST_RUN_S) is what ends
        one that hangs."""
        lock = beating = cards = None
        from assistant import heartbeat, live_activity
        try:
            while not (stop and stop.is_set()):
                try:
                    lock = lock or await asyncio.to_thread(_runner_lock)
                    if lock and beating is None:  # only the runner that has the list counts as running it
                        beating = asyncio.ensure_future(heartbeat.keep_beating("jobs"))
                        cards = asyncio.ensure_future(live_activity.keep())
                    if lock:
                        await self.step()
                except Exception as e:
                    log(f"[jobs] the runner tripped ({type(e).__name__}); it carries on")
                self._wake.clear()
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(self._wake.wait(), self.every_s)
        finally:
            for beside in (beating, cards):
                if beside:
                    beside.cancel()
                    with contextlib.suppress(BaseException):
                        await beside
            if lock:
                lock.close()

    async def step(self, now: float | None = None) -> str:
        """One look: starts at most one job and runs it to the end. What
        happened: "idle", "paused", "closed", "quiet", "held", "dropped" or the
        job's end.
        Only one step runs at a time, so a job still marked running here was
        left by a runner that's gone, and is sorted out first."""
        now = time.time() if now is None else now
        await asyncio.to_thread(mac_closed, now)
        house = await asyncio.to_thread(household.load)
        waiting, paused, last = [], [], {}
        for line in house.lines:
            await asyncio.to_thread(left_behind, line, now)
            who = await asyncio.to_thread(household.binding, line)
            mine = await asyncio.to_thread(jobs, line, who)
            if any(j.get("state") == RUNNING for j in mine):
                for left in await asyncio.to_thread(recover, now, [line], who):
                    await self._call(asyncio.to_thread, push_ended, line, left["id"], who)
                mine = await asyncio.to_thread(jobs, line, who)
            last[who] = max([last.get(who, 0.0), *(float(j.get("started_at") or 0) for j in mine)])
            for j in mine:
                if j.get("state") == PAUSED:
                    if float(j.get("paused_until") or 0) > now:
                        paused.append(j)
                        continue
                    j = await asyncio.to_thread(update, line, j["id"], lambda job: job.update(
                        state=WAITING, paused_until=None) if job.get("state") == PAUSED else None, who) or {}
                if j.get("state") == WAITING:
                    waiting.append((line, j, who))
        if paused:
            return "paused"                   # the plan's limit is the whole plan's: nothing else starts
        if not waiting:
            return "idle"
        why_not = ""                          # the first one's reason, when nobody's can start
        for line, job, who in self._in_turn(waiting, last):
            if not await asyncio.to_thread(household.may, line, "jobs"):
                await asyncio.to_thread(update, line, job["id"], lambda j: j.update(
                    state=FAILED, ended_at=now, delivered=False,
                    error="This line no longer has background jobs, so it didn't start.") if j.get("state") == WAITING
                    else None, who)
                return "dropped"
            held = await self._held_back(line, job, now)
            if not held:
                return await self._run(line, job["id"], who)
            why_not = why_not or held
        return why_not

    async def _held_back(self, line, job, now: float) -> str:
        """Why this one can't start yet: "closed", "quiet" or "held", or "".
        Its person hears of a hold, once."""
        if await asyncio.to_thread(line_walls_check.closed, line, "jobs"):
            return "closed"
        if not job.get("said_now_at") and await asyncio.to_thread(household.is_quiet):
            return "quiet"
        standing = await asyncio.to_thread(usage_gate.assess, now)
        if usage_gate.may_start(standing, job.get("said_now_at"), now, job.get("model") or ""):
            return ""
        numbers = await asyncio.to_thread(household.sees_plan, line)
        why = await asyncio.to_thread(waits_because, job, standing, numbers, now)
        await self._notice(line, f"held:{job['id']}:{standing.get('level')}",
                           f"{job_names.label(job)} is waiting: {why or 'the plan is running low'}.")
        if numbers:
            await self._notice(line, "plan:" + str(standing.get("level")),
                               await asyncio.to_thread(usage_gate.to_tell, standing, now))
        return "held"

    @staticmethod
    def _in_turn(waiting: list[tuple], last: dict[str, float]) -> list[tuple]:
        """Each person's next job, whoever goes first first: said to run now,
        then whoever's last one started longest ago, then who asked first."""
        def now_then_oldest(it):
            return not it[1].get("said_now_at"), float(it[1].get("asked_at") or 0), it[1]["id"]
        nexts: dict[str, tuple] = {}
        for it in sorted(waiting, key=now_then_oldest):
            nexts.setdefault(it[2], it)
        return sorted(nexts.values(), key=lambda it: (not it[1].get("said_now_at"), last.get(it[2], 0.0), *now_then_oldest(it)))

    def _servers(self, line) -> dict:
        try:
            got = dict(self.servers(line) or {}) if self.servers else {}
        except Exception as e:
            log(f"[jobs] a job's tools couldn't be made ({type(e).__name__}); it runs without them")
            return {}
        got.pop("desk", None)                 # a job never hands off jobs
        return got

    def _brain(self, line, job):
        how = {"job": True, "model": job["model"], "effort": job["effort"], "servers": self._servers(line)}
        if line == household.MAC:
            how["then"] = str(job.get("mac") or "")     # an old job with nothing kept gets nothing of the owner's
        if self.make_brain:
            return self.make_brain(line, **how)
        from assistant import brain
        return brain.Brain(line, aloud=False, **how)

    async def _run(self, line, jid: str, who: str | None = None) -> str:
        """Runs one job. `who` is the person whose job it is: everything about
        it is kept with them, and if the line changes hands while it runs, it
        ends quietly in their records and nobody else is told."""
        who = who or await asyncio.to_thread(household.binding, line)
        started = {}

        def start(j):
            if j.get("state") != WAITING:     # cancelled, or taken, since the list was read
                return
            started["now_at"] = j.get("said_now_at")
            j.update(state=RUNNING, started_at=time.time(), runs=j.get("runs", 0) + 1, error="", said_now_at=None)
        job = await asyncio.to_thread(update, line, jid, start, who)
        if job is None or job.get("state") != RUNNING or not started:
            return "idle"
        name = job_names.label(job)
        self.running = job
        flight_recorder.record(line, "job started", name)
        watch, brain, result = _Watch(), None, {}
        try:
            brain = self._brain(line, job)
            brain.watching.append(watch)
            if getattr(brain, "helpers", None):
                brain.helpers.said_now_at = started["now_at"]       # its helpers, for this run only
            await brain.start()
            result = await self._through(line, jid, brain, job, watch, who)
        except Exception as e:
            log(f"[jobs] {name} broke ({type(e).__name__})")
            result = {"state": FAILED, "error": f"It couldn't run ({type(e).__name__})."}
        finally:
            self.running = None
            if brain is not None:
                with contextlib.suppress(Exception):
                    await brain.stop()
        if result["state"] not in (PAUSED, WAITING):
            result.setdefault("ended_at", time.time())
        saved = await asyncio.to_thread(update, line, jid, lambda j: self._ended(j, result, watch.wrote_at), who)
        if saved is None:
            return result["state"]
        if await asyncio.to_thread(household.binding, line) != who:
            log("[jobs] a job's line changed hands while it ran; it's kept for whoever asked, and nobody is told")
            return saved["state"]
        flight_recorder.record(line, "job " + {DONE: "finished", BLOCKED: "stopped short", FAILED: "didn't finish",
                                               CANCELLED: "stopped as asked", PAUSED: "paused", WAITING: "put back"}[saved["state"]],
                               name, alert=saved["state"] == FAILED)
        if saved["state"] == WAITING:
            return "closed"
        if saved["state"] == PAUSED:
            await self._notice(line, f"paused:{jid}:{saved['limit_pauses']}",
                               f"{name} paused: the plan's limit was reached. It picks up again about "
                               f"{_clock(saved['paused_until'])}.")
        else:
            await self._call(self.done, saved)
            await self._call(asyncio.to_thread, push_ended, line, jid, who)
        return saved["state"]

    @staticmethod
    def _ended(j: dict, result: dict, wrote_at: float | None) -> None:
        if wrote_at and not j.get("first_write_at"):
            j["first_write_at"] = wrote_at
        if result["state"] == PAUSED:
            j.update(state=PAUSED, paused_until=result["paused_until"], limit_pauses=j.get("limit_pauses", 0) + 1)
            return
        if result["state"] == WAITING:        # its line was shut in the middle: the next run is told to carry on
            j.update(state=WAITING)
            return
        changed = bool(j.get("first_write_at"))
        if result["state"] == CANCELLED:
            result.update(needs_you=changed, delivered=not changed)
        elif result["state"] == FAILED and changed:
            result["error"] = (result.get("error", "") + " It had already started changing things, so check what "
                               "it left.").strip()
            result["needs_you"] = True
        j.update({"delivered": False, **result})

    async def _through(self, line, jid, brain, job, watch, who=None) -> dict:
        """Runs the job's one turn, watching for a cancel and the time limit,
        and saving the moment it first changes something."""
        sentences: list[str] = []
        saved_write = False

        async def run():
            async for s in brain.ask(prompt(job), own_words=job.get("asked", ""), outside=job.get("outside", "")):
                sentences.append(s)
        task = asyncio.ensure_future(run())
        started, stopped = time.monotonic(), ""
        try:
            while not task.done():
                await asyncio.wait({task}, timeout=CANCEL_CHECK_S)
                if watch.wrote_at and not saved_write:
                    saved_write = True
                    await asyncio.to_thread(update, line, jid, lambda j: j.update(
                        first_write_at=j.get("first_write_at") or watch.wrote_at), who)
                if task.done():
                    break
                now_job = await asyncio.to_thread(get, line, jid, who)
                if now_job is None or now_job.get("cancel_asked") or line == household.MAC and not \
                        await asyncio.to_thread(household.may, line, "jobs"):
                    stopped = "cancel"
                elif time.monotonic() - started > MOST_RUN_S:
                    stopped = "time"
                elif await asyncio.to_thread(line_walls_check.closed, line, "jobs"):
                    stopped = "closed"
                if stopped:
                    break
        finally:
            if not task.done():               # stopped, or this runner itself is being stopped
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(brain.interrupt(), 5)
                task.cancel()
                with contextlib.suppress(BaseException):
                    await task
        if not stopped and task.exception():
            raise task.exception()
        said = secret_shapes.cut(watch.last_words() or " ".join(sentences).strip(), RESULT_MAX)
        if stopped == "cancel":
            return {"state": CANCELLED, "result": said}
        if stopped == "closed":
            return {"state": WAITING}
        if stopped == "time":
            return {"state": FAILED, "result": said,
                    "error": f"It was still going after {MOST_RUN_S // 3600} hours, so it was stopped."}
        err = getattr(brain, "error", None)
        if err and err.get("kind") == "limit":
            until = getattr(brain, "limit_ends", None)
            until = float(until) if until and float(until) > time.time() else time.time() + LIMIT_WAIT_S
            return {"state": PAUSED, "paused_until": min(until, time.time() + 8 * 86400)}
        if err:
            what = ("Claude Code isn't signed in, so it couldn't run. Sign in again in Claude Code."
                    if err.get("kind") == "sign-in" else f"It stopped partway ({err.get('kind')}).")
            if err.get("kind") in ("service", "stopped"):
                from assistant import vendor_status
                why = await asyncio.to_thread(vendor_status.explained, f"{err.get('kind')} {err.get('text') or ''}")
                what += f" {why}" if why else ""
            return {"state": FAILED, "result": said, "error": what}
        why = blocked_reason(said, watch.tools_ok, watch.refused)
        if why:
            return {"state": BLOCKED, "result": said, "error": f"It stopped short: {why}."}
        return {"state": DONE, "result": said, "error": ""}


# ---- from the command line ------------------------------------------------------------------------------

def main(argv: list[str]) -> int:
    """python -m assistant.deferred list <line> | cancel <line> <job>"""
    if argv[:1] == ["list"] and len(argv) == 2:
        print(digest(argv[1]) or "No background jobs on that line.")
        return 0
    if argv[:1] == ["cancel"] and len(argv) == 3:
        try:
            job = cancel(argv[1], argv[2])
        except Refused as e:
            print(f"Not cancelled: {e}.")
            return 1
        print(f"{job_names.label(job)}: {'stopping' if job['state'] == RUNNING else job['state']}.")
        return 0
    print(main.__doc__)
    return 2


if __name__ == "__main__":
    import sys
    sys.exit(main(sys.argv[1:]))
