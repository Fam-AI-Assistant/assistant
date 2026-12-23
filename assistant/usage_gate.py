# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Holds background work when the Claude plan is running low.

A Claude plan has two limits: a five-hour window and a week. Run into either
and everything stops, the conversations too, until it starts again. With
extra usage switched on in the account, it doesn't stop: it's billed. So
before a background job starts, or a job asks for several helpers at once,
this looks at the plan's own meters (usage_meters.py):

  ok        under the hold line: work starts
  hold      the five-hour window is past the hold line (75%): background
            work waits for the window to start again
  stop      either meter is past the stop line (90%): nothing in the
            background starts until that meter starts again
  spill     a meter is used up and extra usage is on, so anything run now
            is billed. Nothing in the background starts, whatever anyone
            says; the window has to start again
  unread    the meters can't be read and extra usage might be on. Nothing in
            the background starts without the owner's "run it now", given
            after the meters went quiet
  unknown   the meters can't be read, but the last reading said extra usage
            is off, so nothing can be billed: the plan's own limit is the
            backstop, and nothing is held
  off       the owner switched the gate off

Conversations are never held: the person talking is right there. A running
job is never stopped. The owner's "run it now" lets one job past hold and
stop, never past a used-up meter.

The meters cover the whole account, so the numbers are the owner's alone.
On anyone else's line a wait is described with no numbers.

Settings, in settings.json, read fresh each time:
  "usage_gate": {"on": true, "hold_at": 75, "stop_at": 90}
"""
from __future__ import annotations

import os
import statistics
import time
from pathlib import Path

from assistant import config, household, json_state, private_logs, usage_log, usage_meters
from assistant.vlog import log

OFF, OK, HOLD, STOP, SPILL, UNREAD, UNKNOWN = "off", "ok", "hold", "stop", "spill", "unread", "unknown"
FILL_TO = 85.0                                # a fan-out may take the five-hour window this far, no further
TELL_UNREAD_S = 30 * 60
WINDOW_S = 5 * 3600
NAMES = {"five_hour": "five-hour window", "week": "week"}


def settings() -> dict:
    s = dict(config.load()["usage_gate"])
    s["stop_at"] = max(s["stop_at"], s["hold_at"])
    return s


def _clock(ts) -> str:
    if not ts:
        return "later"
    ts = round(float(ts) / 60) * 60
    t = time.localtime(ts)
    today = time.strftime("%Y-%m-%d", t) == time.strftime("%Y-%m-%d")
    return ("" if today else time.strftime("%A ", t)) + time.strftime("%-I:%M %p", t)


def _bills(reading: dict) -> bool:
    """Extra usage is on, with some of its monthly cap left, no cap, or numbers
    that couldn't be read (then it counts as billing)."""
    extra = reading.get("extra")
    if not isinstance(extra, dict):
        return reading.get("extra_on") is True
    return extra.get("cap") is None or float(extra.get("used") or 0) < float(extra["cap"])


def _meters(reading: dict, now: float) -> dict:
    """{"five_hour": (pct, resets), "week": ...}; a meter past its reset reads 0."""
    out = {}
    for key in ("five_hour", "week"):
        m = reading.get(key)
        if isinstance(m, dict) and isinstance(m.get("pct"), (int, float)):
            resets = m.get("resets")
            out[key] = (0.0 if resets and resets <= now else float(m["pct"]), resets)
    return out


def assess(now: float | None = None, reading: dict | None = None, look: bool = True) -> dict:
    """Where the plan stands: {"level", "meter", "pct", "until", "five_hour",
    "week", "models", "since", "last_seen"}. `look` takes a new reading if the
    last is a few minutes old, which can take a while: call it off the event
    loop. Never raises."""
    now = time.time() if now is None else now
    out = {"level": UNKNOWN, "meter": None, "pct": None, "until": None, "five_hour": None, "week": None,
           "models": []}
    try:
        lines = settings()
        if not lines["on"]:
            out["level"] = OFF
            return out
        if reading is None:
            reading = usage_meters.fresh(now) if look else usage_meters.latest(now)
        current = bool(reading) and now - float(reading.get("at") or 0) <= usage_meters.STALE_S
        meters = _meters(reading, now) if current else {}
        if not meters:
            return _unread(out, reading, now)
        out.update({k: v[0] for k, v in meters.items()})
        out["models"] = [m for m in reading.get("models") or [] if isinstance(m, dict)]
        out["bills"] = _bills(reading)
        top = max(meters, key=lambda k: meters[k][0])
        out.update(meter=top, pct=meters[top][0])
        high = [k for k in meters if meters[k][0] >= lines["stop_at"]]
        if meters[top][0] >= 100 and _bills(reading):
            out["level"] = SPILL
        elif high:
            out["level"] = STOP
        elif meters.get("five_hour", (0, None))[0] >= lines["hold_at"]:
            out.update(level=HOLD, meter="five_hour", pct=meters["five_hour"][0])
            high = ["five_hour"]
        else:
            out["level"] = OK
            return out
        if out["level"] == SPILL:
            high = [k for k in meters if meters[k][0] >= 100]
        resets = [meters[k][1] for k in high]
        out["until"] = max(resets) if resets and all(resets) else None
        if out["level"] == STOP:
            worst = max(high, key=lambda k: meters[k][0])
            out.update(meter=worst, pct=meters[worst][0])
    except Exception as e:
        log(f"[usage] the gate couldn't read the plan ({type(e).__name__})")
        out.update(meter=None, pct=None, until=None, five_hour=None, week=None)
        return _unread(out, reading if isinstance(reading, dict) else None, now)
    return out


def _unread(out: dict, reading: dict | None, now: float) -> dict:
    """No current reading. Unread unless the last one said nothing can be billed."""
    last = reading if isinstance(reading, dict) else {}
    if last.get("extra_on") is False:
        out["level"] = UNKNOWN
        return out
    seen = _meters(last, now) if last else {}
    out.update(level=UNREAD, last_seen={"at": last.get("at"), **{k: v[0] for k, v in seen.items()},
                                        "spilling": any(v[0] >= 100 for v in seen.values()) and _bills(last)})
    since = usage_meters.trouble().get("since")
    out["since"] = float(since) if since else float(last["at"]) + usage_meters.STALE_S if last.get("at") else now
    return out


def owners_yes_counts(standing: dict, said_now_at: float | None) -> bool:
    """The owner's "run it now" lets work through: given after the meters
    went quiet if they're unread, and never into a bill."""
    if not said_now_at:
        return False
    level = standing.get("level")
    if level == UNREAD:
        return float(said_now_at) > float(standing.get("since") or 0) \
            and not (standing.get("last_seen") or {}).get("spilling")
    return level in (OK, HOLD, STOP) and float(standing.get("pct") or 0) < 100


def may_start(standing: dict, said_now_at: float | None = None, now: float | None = None, model: str = "") -> bool:
    """Whether a background job (on this model, if it says) may start now."""
    level, own = standing.get("level"), model_state(model, standing)
    if own == SPILL:
        return False
    if own == STOP and not said_now_at:
        return False
    if level in (OK, OFF, UNKNOWN, None):
        return True
    if owners_yes_counts(standing, said_now_at):
        return True
    if level == HOLD:
        until = standing.get("until")
        return bool(until) and until <= (time.time() if now is None else now)
    return False


def _model_meter(model: str, standing: dict) -> dict | None:
    fam = family(model)
    for m in standing.get("models") or []:
        if fam and m.get("model") == fam and isinstance(m.get("pct"), (int, float)) \
                and not (m.get("resets") and m["resets"] <= time.time()):
            return m
    return None


def model_state(model: str, standing: dict) -> str:
    """A model's own weekly meter: SPILL when it's used up and would bill,
    STOP past the stop line, else ""."""
    m = _model_meter(model, standing) if model and standing.get("level") != OFF else None
    if not m:
        return ""
    if m["pct"] >= 100 and standing.get("bills"):
        return SPILL
    return STOP if m["pct"] >= settings()["stop_at"] else ""


def model_waits(model: str, standing: dict) -> str:
    """Why heavy work on this model waits for its own weekly meter, or ""."""
    if not model_state(model, standing):
        return ""
    m = _model_meter(model, standing)
    return f"the {family(model).capitalize()} weekly meter is at {m['pct']:.0f}%, until about {_clock(m.get('resets'))}"


def why(standing: dict, numbers: bool) -> str:
    """Why background work waits, or "". Numbers only for the owner."""
    level, until = standing.get("level"), standing.get("until")
    when = f" until about {_clock(until)}" if until else ""
    if level in (OK, OFF, UNKNOWN, None):
        return ""
    if not numbers:
        return f"waiting for a quieter time on the plan{when}"
    name, pct = NAMES.get(standing.get("meter") or "", "plan"), float(standing.get("pct") or 0)
    if level == UNREAD:
        if (standing.get("last_seen") or {}).get("spilling"):
            return ("the plan's meters can't be read, and when they last could, extra usage was being billed. "
                    "Nothing starts until they read again")
        return ("the plan's meters can't be read and extra usage may be on, so running now might be billed. "
                "It starts on the owner's run it now")
    if level == SPILL:
        return f"the {name} is used up and extra usage is on, so running now would be billed{when}"
    if level == STOP:
        return f"the {name} is at {pct:.0f}%, the stop line{when}"
    return f"the five-hour window is at {pct:.0f}%{when}"


# ---- what the owner should hear, once ---------------------------------------------------------

def _told_file() -> Path:
    return usage_meters.folder() / "told.json"


def to_tell(standing: dict, now: float | None = None) -> str:
    """Something the owner should hear, the first time it's true: a window
    that will bill (once per window), or meters unread for half an hour (once
    per outage). "" otherwise. Whoever asks first claims it."""
    now = time.time() if now is None else now
    level = standing.get("level")
    if level == SPILL:
        key = f"spill:{standing.get('meter')}:{int(round(float(standing.get('until') or 0) / 1800))}"
        text = (f"The plan's {NAMES.get(standing.get('meter') or '', 'limit')} is used up and extra usage is on, so "
                f"anything run now is billed. Background work waits until about {_clock(standing.get('until'))}; "
                "talking still works.")
    elif level == UNREAD and now - float(standing.get("since") or now) >= TELL_UNREAD_S:
        key = f"unread:{int(float(standing.get('since') or 0))}"
        text = ("I can't read how much of the plan is used, so background work is waiting in case extra usage would "
                "be billed. Say run it now to let one through.")
    else:
        return ""
    try:
        private_logs.owner_only(usage_meters.folder())
        import fcntl
        with open(os.open(usage_meters.folder() / "told.lock", os.O_RDWR | os.O_CREAT, 0o600), "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            told = json_state.read(_told_file(), {})
            told = {k: v for k, v in (told if isinstance(told, dict) else {}).items()
                    if isinstance(v, (int, float)) and now - v < 8 * 86400}
            if key in told:
                return ""
            told[key] = now
            json_state.write(_told_file(), told)
    except OSError as e:
        log(f"[usage] couldn't keep what's been said ({type(e).__name__}), so it isn't said")
        return ""
    return text


# ---- sizing work to this plan ---------------------------------------------------------------------
# How much of a five-hour window a dollar at list prices takes depends on the
# plan. It's learned from this household's own records: in each window that's
# over, how full the meter got against what every line logged. Until three
# windows have taught it, a cautious guess by the kind of plan.

PER_DOLLAR = {"pro": 32.0, "max": 6.4}        # window points per list-price dollar, before anything is learned
PER_DOLLAR_UNKNOWN = 32.0


def calibrate(now: float | None = None, readings: list[dict] | None = None,
              records: list[dict] | None = None) -> dict:
    """{"k": window points per dollar, "windows": how many it was learned from}."""
    now = time.time() if now is None else now
    readings = usage_meters.history(14, now) if readings is None else readings
    records = usage_log.rows(days=15, now=now) if records is None else records
    windows: dict = {}
    for r in readings:
        m = r.get("five_hour") or {}
        if isinstance(m.get("pct"), (int, float)) and m.get("resets"):
            end = round(float(m["resets"]) / 600) * 600
            windows[end] = max(windows.get(end, 0.0), float(m["pct"]))
    first = min((r["at"] for r in records), default=now)
    ks = []
    for end, top in windows.items():
        if end > now or end - WINDOW_S < first or top < 10:
            continue                          # still open, before the records began, or too little to tell
        spent = usage_log.dollars_between(end - WINDOW_S, end, records)
        if spent > 3:
            ks.append(top / spent)
    if len(ks) >= 3:
        return {"k": round(min(max(statistics.median(ks), 0.2), 50.0), 3), "windows": len(ks)}
    plan = str((usage_meters.latest(now) or {}).get("plan") or "")
    return {"k": next((v for name, v in PER_DOLLAR.items() if name in plan), PER_DOLLAR_UNKNOWN), "windows": 0}


# A helper's cost before it reads anything, and per thousand lines it reads,
# for the dearest model at high effort; the others scaled by list price.
PER_HELPER = 1.0
PER_KLINE = 0.30
MARGIN = 1.2
MODELS = {"haiku": 0.025, "sonnet": 0.5, "opus": 1.0, "fable": 2.0}
EFFORTS = {"low": 0.5, "medium": 0.75, "high": 1.0, "xhigh": 1.3, "max": 1.6}
_SKIP = {".git", "node_modules", ".venv", "venv", "__pycache__", "build", "dist", "logs"}
BYTES_PER_LINE = 45


def family(model) -> str | None:
    name = str(model or "").lower()
    return next((f for f in MODELS if f in name), None)


def count_lines(paths, biggest: int = 2_000_000) -> int:
    """Lines of text under these paths, the way a reader would meet them: a
    paragraph thousands of letters long counts as the lines its size would be.
    Version control, packages, logs and anything that isn't text are left out."""
    private = os.path.realpath(private_logs.HOME)

    def one(p: Path) -> int:
        real = os.path.realpath(p)
        if real == private or real.startswith(private + os.sep):
            return 0                          # the assistant's own records aren't anybody's reading
        try:
            if p.stat().st_size > biggest:
                return 0
            data = p.read_bytes()
        except OSError:
            return 0
        if b"\0" in data[:4096]:
            return 0
        return max(data.count(b"\n") + (1 if data and not data.endswith(b"\n") else 0), len(data) // BYTES_PER_LINE)
    total = 0
    for raw in paths:
        p = Path(str(raw)).expanduser()
        if p.is_file():
            total += one(p)
            continue
        for root, dirs, files in os.walk(p):
            dirs[:] = [d for d in dirs if d not in _SKIP and not d.startswith(".")]
            total += sum(one(Path(root) / f) for f in files)
    return total


def size(helpers: int, model: str, effort: str, lines: int, k: float | None = None) -> dict:
    """{"helpers", "model", "effort", "lines", "dollars", "pct"}: what a fan-out
    will take, as list-price dollars and points of a five-hour window."""
    fam, eff = family(model) or "opus", str(effort or "high").lower()
    dollars = (max(int(helpers), 0) * PER_HELPER + max(int(lines), 0) / 1000 * PER_KLINE) \
        * MODELS[fam] * EFFORTS.get(eff, 1.0) * MARGIN
    k = calibrate()["k"] if k is None else k
    return {"helpers": int(helpers), "model": fam, "effort": eff if eff in EFFORTS else "high", "lines": int(lines),
            "dollars": round(dollars, 2), "pct": round(dollars * k, 1)}


def fanout(helpers: int, model: str, effort: str, lines: int, said_now_at: float | None = None,
           standing: dict | None = None) -> tuple[bool, str, dict]:
    """Before a job starts several helpers: (go, why, the size). Holds when the
    plan is held, or when the five-hour window would pass FILL_TO after it.
    The owner's "run it now" lets it go short of a used-up window."""
    standing = assess() if standing is None else standing
    got = size(helpers, model, effort, lines)
    level = standing.get("level")
    yes = owners_yes_counts(standing, said_now_at)
    own = model_state(model, standing)
    if own == SPILL or own == STOP and not yes:
        return False, "hold: " + model_waits(model, standing), got
    if level in (OFF, UNKNOWN):
        return True, f"go: about {got['pct']:.0f}% of a window, and the gate isn't holding anything", got
    if level == UNREAD:
        return (yes, "go: the meters can't be read, but the owner said run it now" if yes else
                "hold: the plan's meters can't be read, and helpers started now might be billed", got)
    if level == SPILL:
        return False, "hold: " + why(standing, True), got
    five = float(standing.get("five_hour") or 0)
    after = round(five + got["pct"], 1)
    got.update(five=five, after=after)
    if yes:
        ok = after < 100
        return ok, (f"go on the owner's run it now: the five-hour window would reach about {after:.0f}%" if ok else
                    f"hold: it would take the five-hour window to about {after:.0f}%, past its limit"), got
    if level in (HOLD, STOP):
        return False, "hold: " + why(standing, True), got
    if after > FILL_TO:
        return False, (f"hold: about {got['pct']:.0f}% of a window, and the five-hour window is at {five:.0f}%, so it "
                       f"would reach about {after:.0f}%"), got
    return True, f"go: about {got['pct']:.0f}% of a window; the five-hour window would reach about {after:.0f}%", got


def check(model: str = "", now: float | None = None) -> tuple[bool, str]:
    """Before heavy work starts: (go, why), for the owner."""
    standing = assess(now)
    held = model_waits(model, standing) if model else ""
    if held:
        return False, f"hold: {held}"
    if may_start(standing, now=now):
        if standing["level"] == OK:
            return True, f"go: five-hour window {standing['five_hour'] or 0:.0f}%, week {standing['week'] or 0:.0f}%"
        return True, {OFF: "go: the usage gate is off", UNKNOWN: "go: no current reading, and nothing can be billed",
                      HOLD: "go: the window it was waiting for has started again"}.get(standing["level"], "go")
    return False, "hold: " + why(standing, True)


def meters_words(reading: dict | None, now: float | None = None) -> str:
    """How full each meter is and when it starts again, or "" with no current
    reading. Whether this line may hear it is the caller's to check."""
    now = time.time() if now is None else now
    if not reading or now - float(reading.get("at") or 0) > usage_meters.STALE_S:
        return ""
    return " ".join(f"The {NAMES[k]} is {pct:.0f}% used" + (
        f" and starts again {_clock(resets)}." if resets and resets > now else ".")
        for k, (pct, resets) in _meters(reading, now).items())


def plan_words(line: str | None, now: float | None = None) -> str:
    """How the plan stands, said to the owner. Anyone else hears it's the owner's."""
    if not household.may(line, "usage") or household.tier(line) != household.OWNER:
        return "How much of the plan is used is for the owner to see."
    standing = assess(now)
    if standing["level"] == OFF:
        return "The usage gate is switched off, so nothing is held for the plan."
    if standing["level"] == UNKNOWN:
        return "The plan's meters can't be read right now, but extra usage was off, so nothing can be billed."
    if standing["level"] == UNREAD:
        return "The plan's meters can't be read right now: " + why(standing, True) + "."
    said = f"The five-hour window is at {standing['five_hour'] or 0:.0f}% and the week at {standing['week'] or 0:.0f}%."
    reason = why(standing, True)
    return said + (f" Background work is waiting: {reason}." if reason else "")


def server(line: str | None):
    """The owner's tools for how much is used. lockdown.py keeps them on the
    owner's own line; each checks again."""
    import asyncio

    from claude_agent_sdk import create_sdk_mcp_server, tool

    def reply(text: str) -> dict:
        return {"content": [{"type": "text", "text": text}]}

    @tool("plan_usage", "How full the Claude plan's five-hour window and week are, and whether background work is "
          "waiting for it.", {"type": "object", "properties": {}})
    async def plan_usage(_given):
        return reply(await asyncio.to_thread(plan_words, line))

    days = {"type": "integer", "description": "1 to 90; 7 if left out"}

    @tool("usage_report", "What each line has used lately: asks, background turns and an estimate in dollars at "
          "list prices.", {"type": "object", "properties": {"days": days}})
    async def usage_report(given):
        try:
            days = min(max(int(given.get("days") or 7), 1), 90)
        except (TypeError, ValueError):
            days = 7
        return reply(await asyncio.to_thread(usage_log.report, line, days))

    return create_sdk_mcp_server(name="usage", version="1.0.0", tools=[plan_usage, usage_report])


def main(argv: list[str]) -> int:
    """python -m assistant.usage_gate [status | check [--model NAME]]"""
    import json
    if argv[:1] == ["check"]:
        model = argv[argv.index("--model") + 1] if "--model" in argv[:-1] else ""
        ok, said = check(model)
        print(said)
        return 0 if ok else 3
    standing = assess()
    print(json.dumps({"settings": settings(), **standing}, indent=1, default=str))
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main(sys.argv[1:]))
