# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""How much of the Claude plan is used: the plan's own meters, exactly.

Claude Code can say, for the account it's signed in with, how full the
five-hour window and the week are, when each starts again, any model's own
weekly meter, and whether extra usage (billed by the month) is switched on.
This asks it from a Claude Code of its own that never gets a message, so a
reading costs nothing and can't get in the way of a conversation.

That question isn't part of Claude Code's published interface, so an update
can change or remove it. Every failure here is quiet: a reading just gets
old, and an old one is never passed off as current. usage_gate.py decides
what to do when there's no reading.

The meters cover the whole account: every line, the owner's own Claude app
and anything else signed in to it. So they're the owner's alone to see.

Kept in usage/ in the assistant's own folder:
  meters.json    the last good reading, {"at", "five_hour", "week", ...}
  meters.jsonl   the readings of the last few weeks, for sizing work
  trouble.json   since when it hasn't been possible to read them
"""
from __future__ import annotations

import asyncio
import contextlib
import fcntl
import os
import time
from datetime import datetime

from assistant import json_state, private_logs
from assistant.vlog import log

STALE_S = 15 * 60                             # older than this, a reading isn't current
FRESH_S = 3 * 60                              # newer than this, nobody needs another
RETRY_S = 60                                  # after a failed try, the next waits this long
SHOWN_RETRY_S = 5 * 60                        # ...and longer when it's only for the screen
KEPT_DAYS = 21
ASK_S = 45


def folder():
    return private_logs.HOME / "usage"


def _pct(value) -> float | None:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return max(0.0, min(v, 100.0)) if v == v else None


def _when(value) -> float | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        return float(value) if isinstance(value, (int, float)) else datetime.fromisoformat(str(value)).timestamp()
    except (TypeError, ValueError, OverflowError):
        return None


def parse(raw, now: float | None = None) -> dict | None:
    """The numbers in one answer, or None if it has no meters in it:
    {"at", "plan", "five_hour": {"pct", "resets"}, "week": {...},
     "models": [{"model", "pct", "resets"}], "extra_on", "extra": {"used", "cap", "currency"}}."""
    if not isinstance(raw, dict):
        return None
    limits = raw.get("rate_limits") if isinstance(raw.get("rate_limits"), dict) else {}
    out: dict = {"at": round(time.time() if now is None else now, 1)}
    plan = raw.get("subscription_type")
    if isinstance(plan, str) and plan.strip():
        out["plan"] = plan.strip().lower()[:20]
    for key, window in (("five_hour", "five_hour"), ("week", "seven_day")):
        w = limits.get(window) if isinstance(limits.get(window), dict) else {}
        pct = _pct(w.get("utilization_precise", w.get("utilization")))
        if pct is not None:
            out[key] = {"pct": pct, "resets": _when(w.get("resets_at"))}
    for item in limits.get("limits") or []:
        if isinstance(item, dict) and item.get("kind") == "weekly_scoped":
            name = str(item.get("scope_key") or "").strip().lower()[:24]
            pct = _pct(item.get("percent_precise", item.get("percent")))
            if name and pct is not None:
                out.setdefault("models", []).append({"model": name, "pct": pct, "resets": _when(item.get("resets_at"))})
    extra = limits.get("extra_usage") if isinstance(limits.get("extra_usage"), dict) else {}
    if isinstance(extra.get("is_enabled"), bool):          # off only when it says so outright
        out["extra_on"] = extra["is_enabled"]
    if extra.get("is_enabled") is True:
        with contextlib.suppress(TypeError, ValueError):
            places = int(2 if extra.get("decimal_places") is None else extra["decimal_places"])
            cap = extra.get("monthly_limit")
            out["extra"] = {"used": round(float(extra.get("used_credits") or 0) / 10 ** places, 2),
                            "cap": None if cap is None else round(float(cap) / 10 ** places, 2),
                            "currency": str(extra.get("currency") or "USD")[:3]}
    if "five_hour" not in out and "week" not in out:
        return None
    return out


async def _ask() -> dict:
    """One answer from a Claude Code of our own. Nothing is said to any model."""
    from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient

    from assistant import brain
    from assistant.config import CFG
    if not CFG["cli_path"] or not os.path.exists(CFG["cli_path"]):
        raise RuntimeError("Claude Code isn't installed where the settings say")
    for name in brain.NOT_THE_PLAN:
        os.environ.pop(name, None)
    client = ClaudeSDKClient(ClaudeAgentOptions(
        cli_path=CFG["cli_path"], cwd=str(folder()), tools=[], setting_sources=[], strict_mcp_config=True,
        env=brain.ENV | {"ENABLE_CLAUDEAI_MCP_SERVERS": "false"}))
    await asyncio.wait_for(client.connect(), ASK_S)
    try:
        # Not wrapped by the SDK: see the top of this file.
        return await asyncio.wait_for(client._query._send_control_request({"subtype": "get_usage"}, ASK_S), ASK_S)
    finally:
        with contextlib.suppress(Exception):
            await asyncio.wait_for(client.disconnect(), 10)


def latest(now: float | None = None) -> dict | None:
    """The last good reading, with "age_s" and "stale", or None."""
    got = json_state.read(folder() / "meters.json", None)
    if not isinstance(got, dict) or not isinstance(got.get("at"), (int, float)):
        return None
    got["age_s"] = round(max(0.0, (time.time() if now is None else now) - got["at"]))
    got["stale"] = got["age_s"] > STALE_S
    return got


def trouble() -> dict:
    """{"since", "tried"} while it can't be read, else {}."""
    got = json_state.read(folder() / "trouble.json", {})
    return got if isinstance(got, dict) and isinstance(got.get("since"), (int, float)) else {}


def history(days: float = 14, now: float | None = None) -> list[dict]:
    since = (time.time() if now is None else now) - days * 86400
    return [r for r in json_state.read_log(folder() / "meters.jsonl") if r["at"] >= since]


def read_now(now: float | None = None) -> dict | None:
    """Takes a reading and keeps it. Blocking, up to about a minute and a
    half; never from inside a running event loop. None, with nothing kept
    but the time it failed, if it can't."""
    now = time.time() if now is None else now
    try:
        reading = parse(asyncio.run(_ask()), now)
    except Exception as e:
        log(f"[usage] the plan meters didn't answer ({type(e).__name__})")
        reading = None
    try:
        if reading is None:
            was = trouble()
            json_state.write(folder() / "trouble.json", {"since": was.get("since", now), "tried": now})
            return None
        json_state.write(folder() / "meters.json", reading)
        json_state.append_log(folder() / "meters.jsonl", reading, KEPT_DAYS)
        (folder() / "trouble.json").unlink(missing_ok=True)
        show(reading)
    except OSError as e:
        log(f"[usage] a reading wasn't kept ({type(e).__name__})")
    return reading


def show(reading: dict) -> None:
    """On the Mac's screen too, only if the owner switched that on."""
    from assistant import signals
    from assistant.config import CFG
    if CFG["show_usage"]:
        for key, window in (("five_hour", "five_hour"), ("week", "seven_day")):
            m = reading.get(key) or {}
            if m.get("pct") is not None:
                signals.set_plan_use(window, m["pct"] / 100, m.get("resets"), reading.get("at"))


def keep_shown(most_s: float, shown_at: float | None = None, now: float | None = None) -> float | None:
    """Keeps the screen's meters no older than `most_s`, reading them again if
    they are. `shown_at` is when the reading it shows was taken; the one it
    shows now comes back. Blocking."""
    now = time.time() if now is None else now
    have = latest(now)
    if (not have or have["age_s"] > most_s) and now - float(trouble().get("tried") or 0) >= SHOWN_RETRY_S:
        have = fresh(now) or have
    if not have:
        return shown_at
    if have["at"] != shown_at:
        show(have)
    return have["at"]


def fresh(now: float | None = None) -> dict | None:
    """The newest reading, taking one first if the last is more than a few
    minutes old and a try isn't already going or just failed. Blocking.
    One try at a time, across every program on this Mac."""
    now = time.time() if now is None else now
    have = latest(now)
    if have and have["age_s"] < FRESH_S:
        return have
    try:
        private_logs.owner_only(folder())
        fd = os.open(folder() / "meters.lock", os.O_RDWR | os.O_CREAT, 0o600)
    except OSError:
        return have
    with open(fd, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)      # someone else's try: wait for it, then use it
        have = latest(time.time())
        if have and have["age_s"] < FRESH_S:
            return have
        if time.time() - float(trouble().get("tried") or 0) < RETRY_S:
            return have
        return read_now() or latest()


def main(argv: list[str]) -> int:
    """python -m assistant.usage_meters [read]: the last reading, or a new one."""
    import json
    if argv[:1] == ["read"]:
        got = read_now()
        print(json.dumps(got, indent=1) if got else "The plan meters didn't answer.")
        return 0 if got else 1
    print(json.dumps(latest(), indent=1))
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main(sys.argv[1:]))
