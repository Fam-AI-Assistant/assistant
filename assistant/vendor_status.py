# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Knowing when a service the assistant leans on is down on its own side.

When Anthropic, Google or GitHub has an outage, things here fail in ways that
look like our own fault. This reads their public status pages (SERVICES
below), so the owner hears once that it's theirs, not ours, and a job that
fails because of it says so instead of sounding like a bug.

  * The upkeep checks (upkeep.py) call `run` every minute; each page is read
    only when it's due (every five or ten minutes). A page that can't be
    read is never taken to mean the trouble is over.
  * A new outage on a part we use is told to the owner once (alerts.py), and
    when it's over a quiet line takes its place in the Mac's alert panel and
    the owner's Messages, with no notification and no email. One that starts
    and ends inside the night's quiet hours is never told at all; one still
    going when they end is told then.
  * `explained(error)` is for a background job that just failed: if the
    failure looks like it came from Claude's side and Anthropic's page said
    it was having trouble at the last reading, it gives a few words saying
    so. It reads nothing new.

What a status page says is somebody else's words. Only its fixed fields are
read, and none of its words leave this module: the owner hears the
service's name, what of ours it touches and when it started, all in the
program's own words. The command line's status shows an incident's own
title, cleaned and cut short, for whoever's at the Mac.

    python -m assistant.vendor_status            what's known now (no network)
    python -m assistant.vendor_status check      read every page now, telling nobody
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import sys
import time
from datetime import datetime, timezone

from assistant import (
    alert_outbox, alerts, config, flight_recorder, household, json_state, messages, packets, private_logs)
from assistant.vlog import log

EVERY_S = 300
FRESH_S = 180                                 # live() reads a page again if what's kept is older
KEEP_ENDED_S = 7 * 86400
WAIT_S = 10
SURE_AFTER_S = 240                            # a page-wide "something's wrong" must still be there this much later
UA = "assistant-status-check/1.0"
TITLE_MAX = 120

# The outside services in the chain. `uses` is said to the owner; `tell`
# False means the house timeline only. `when` names a setting that has to be
# on for the service to matter here.
SERVICES: dict[str, dict] = {
    "anthropic": {
        "name": "Anthropic", "kind": "statuspage",
        "url": "https://status.claude.com/api/v2/summary.json",
        "components": ("claude.ai", "Claude API (api.anthropic.com)", "Claude Code"),
        # an incident only about a part nobody here uses, unless it also names one we do
        "ignore": r"Microsoft|Outlook|SharePoint|OneDrive|\bTeams\b|Slack|Cowork|Government|Bedrock|Vertex|"
                  r"Foundry|Console",
        "keep": r"Claude Code|claude\.ai|Claude API|api\.anthropic|all connectors|Gmail|Google|log ?in|"
                r"sign[- ]?in|authenticat",
        "uses": "every conversation and background job, and the mail and calendar connectors",
        "tell": True,
    },
    "google": {
        "name": "Google", "kind": "google_workspace", "every_s": 600,
        "url": "https://www.google.com/appsstatus/dashboard/incidents.json",
        "products": ("Gmail", "Google Calendar"),
        "uses": "reading mail and the calendar",
        "tell": True,
    },
    "github": {
        "name": "GitHub", "kind": "statuspage",
        "url": "https://www.githubstatus.com/api/v2/summary.json",
        "components": ("Git Operations",),
        "uses": "the suggested backup to your own GitHub",
        "tell": False,
    },
    "elevenlabs": {
        "name": "ElevenLabs", "kind": "statuspage", "when": "elevenlabs",
        "url": "https://status.elevenlabs.io/api/v2/summary.json",
        "uses": "the better voice (the Mac's own voice takes over)",
        "tell": True,
    },
}
# What a failed Claude Code run says when the trouble may be on Anthropic's side.
_CLAUDE_SIDE = re.compile(r"\bservice\b|stopped partway|API Error|overloaded|Internal server error|\b50[0-4]\b|"
                          r"\b529\b|timed? ?out|connection", re.I)
_UNSEEN = re.compile(r"[\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]")


# ---- what's kept ----------------------------------------------------------------------------------

def _folder():
    return private_logs.owner_only(private_logs.HOME / "upkeep")


def _path():
    return private_logs.HOME / "upkeep" / "vendor_status.json"


def load() -> dict:
    got = json_state.read(_path(), {})
    if not isinstance(got, dict):
        got = {}
    for k in ("services", "told"):
        if not isinstance(got.get(k), dict):
            got[k] = {}
    return got


@contextlib.contextmanager
def _held():
    with open(os.open(_folder() / "vendor_status.lock", os.O_RDWR | os.O_CREAT, 0o600), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        st = load()
        yield st
        json_state.write(_path(), st)


def wanted(key: str, cfg: dict | None = None) -> bool:
    """Whether this service matters on this Mac."""
    when = SERVICES[key].get("when")
    if not when:
        return True
    got = (cfg if cfg is not None else config.load()).get(when)
    return bool(got.get("enabled")) if isinstance(got, dict) else bool(got)


# ---- reading the pages ------------------------------------------------------------------------

def _fetch(url: str) -> str:
    import httpx
    r = httpx.get(url, timeout=WAIT_S, follow_redirects=False, headers={"User-Agent": UA})
    r.raise_for_status()
    return r.text


def clean(text, most: int = TITLE_MAX) -> str:
    """A status page's own words, made safe to show at the Mac's command line."""
    s = re.sub(r"[*_`#<>\[\]]", "", _UNSEEN.sub(" ", str(text or "")))
    s = " ".join(s.split())
    return s if len(s) <= most else s[:most - 3].rstrip() + "..."


def _when(value) -> float | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(timezone.utc).timestamp()
    except (TypeError, ValueError):
        return None


def _part_ok(svc: dict, name: str) -> bool:
    return name in svc["components"] if svc.get("components") else True


def _about_us(svc: dict, title: str) -> bool:
    ignore, keep = svc.get("ignore"), svc.get("keep")
    return not (ignore and re.search(ignore, title, re.I) and not (keep and re.search(keep, title, re.I)))


def parse(key: str, raw: str) -> list[dict]:
    """The live incidents on one page that touch what we use:
    [{"id", "title", "started", "whole_page"}]. Raises on a page that isn't
    the shape expected, which is read as "don't know", never as "fine"."""
    svc = SERVICES[key]
    data = json.loads(raw)
    out = []
    if svc["kind"] == "google_workspace":
        if not isinstance(data, list):
            raise ValueError("not a list of incidents")
        for inc in data:
            if not isinstance(inc, dict) or inc.get("end"):
                continue
            products = [p.get("title") for p in inc.get("affected_products") or [] if isinstance(p, dict)]
            hit = [p for p in products if p in svc["products"]]
            if hit:
                first = (str(inc.get("external_desc") or "").replace("**Summary:**", "").strip().splitlines()
                         or [""])[0]
                out.append({"id": str(inc.get("id") or "incident")[:60], "title": clean(first or ", ".join(hit)),
                            "started": _when(inc.get("begin")), "whole_page": False})
        return out
    if not isinstance(data, dict) or ("status" not in data and "components" not in data):
        raise ValueError("not a status page")
    if isinstance(data.get("incidents"), list):
        for inc in data["incidents"]:
            if not isinstance(inc, dict) or str(inc.get("status")) in ("resolved", "postmortem", "completed"):
                continue
            if str(inc.get("impact")) == "none":
                continue
            title = str(inc.get("name") or "")
            parts = [str(c.get("name") or "") for c in inc.get("components") or [] if isinstance(c, dict)]
            if parts and not any(_part_ok(svc, n) for n in parts):
                continue
            if not _about_us(svc, title):
                continue
            out.append({"id": str(inc.get("id") or "incident")[:60], "title": clean(title),
                        "started": _when(inc.get("created_at")), "whole_page": False,
                        "status": str(inc.get("status") or "")[:20]})
        if out:
            return out
    # no incident about us (or no list at all): the parts we use, or the page's own word
    parts = [c for c in data.get("components") or [] if isinstance(c, dict) and not c.get("group")]
    bad = [str(c.get("name") or "") for c in parts if c.get("status") not in ("operational", "under_maintenance")
           and _part_ok(svc, str(c.get("name") or ""))]
    if bad and svc.get("components"):
        out.append({"id": "parts", "title": clean(", ".join(bad) + " affected"), "started": None, "whole_page": True})
    elif not svc.get("components") and str((data.get("status") or {}).get("indicator")) not in ("none", "", "None",
                                                                                                "maintenance"):
        out.append({"id": "page", "title": clean((data.get("status") or {}).get("description")), "started": None,
                    "whole_page": True})
    return out


def poll(now: float | None = None, *, fetch=None, force: bool = False, only: str | None = None) -> dict:
    """Reads each page that's due and keeps what's live."""
    now = time.time() if now is None else now
    fetch = fetch or _fetch
    kept = load()["services"]
    cfg = config.load()
    got = {}
    for key in ([only] if only else list(SERVICES)):
        svc = SERVICES[key]
        if not wanted(key, cfg):
            continue
        last = (kept.get(key) or {}).get("checked") or 0
        if not force and now - float(last) < svc.get("every_s", EVERY_S) - 30:
            continue
        try:
            found = parse(key, fetch(svc["url"]))
            got[key] = {"checked": now, "read": True, "read_at": now, "live": found, "fails": 0}
        except Exception as e:
            old = kept.get(key) or {}
            got[key] = {"checked": now, "read": False, "why": type(e).__name__, "read_at": old.get("read_at"),
                        "live": old.get("live") or [], "fails": int(old.get("fails") or 0) + 1}
    if not got:
        return load()
    with _held() as st:
        for key, rec in got.items():
            seen = {i.get("id"): i.get("seen") for i in (st["services"].get(key) or {}).get("live") or []}
            for i in rec["live"]:
                i["seen"] = seen.get(i["id"]) or i.get("seen") or now
            st["services"][key] = rec
        return json.loads(json.dumps(st))


def live(key: str = "anthropic", *, now: float | None = None, fetch=None, read_again: bool = True) -> list[dict]:
    """The service's live incidents that touch us, reading its page again
    first if what's kept is old."""
    now = time.time() if now is None else now
    rec = load()["services"].get(key) or {}
    if read_again and now - float(rec.get("checked") or 0) > FRESH_S:
        rec = poll(now, fetch=fetch, force=True, only=key)["services"].get(key) or {}
    return list(rec.get("live") or []) if _recent(rec, now) else []


def _recent(rec: dict, now: float) -> bool:
    """Whether what's kept for a page came from a reading that worked lately.
    One that can't be read keeps its last incidents, so an outage is never
    taken to be over, but after a while they're no longer said to be going on."""
    return now - float(rec.get("read_at") or 0) <= 3 * EVERY_S


# ---- telling the owner -------------------------------------------------------------------------

def _tag(ikey: str) -> str:
    return "vendor:" + re.sub(r"[^a-z0-9:._-]", "-", ikey.lower())[:72]


def _clock(ts) -> str:
    return datetime.fromtimestamp(float(ts)).strftime("%-I:%M %p")


def outage_words(key: str, inc: dict) -> tuple[str, str]:
    svc = SERVICES[key]
    since = f" since about {_clock(inc['started'])}" if inc.get("started") else ""
    return (f"{svc['name']} is having trouble",
            f"{svc['name']} says it's having trouble on its side{since}, not ours. It affects {svc['uses']}, so "
            "those may fail or be slow until it's fixed. Nothing for you to do; there'll be a note when it's over.")


def over_words(key: str, began: float, now: float) -> tuple[str, str]:
    svc = SERVICES[key]
    hours = max(0.0, (now - began) / 3600)
    took = f"about {max(1, round(hours * 60))} minutes" if hours < 1.5 else f"about {round(hours)} hours"
    return f"{svc['name']} is working again", f"{svc['name']}'s trouble is over, after {took}."


def _quiet_note(title: str, text: str, tag: str) -> bool:
    """The all-clear: saved where the outage was, in its place, with no
    notification and no email. News of the outage that's still on its way
    needn't go any more."""
    alert_outbox.withdraw(tag)
    pkt = packets.make(text, origin="code", sender="status check", source="the services' own status pages")
    ok = bool(messages.record(household.MAC, title, text, tag=tag, packet=pkt))
    for line in (*alerts.owners_phone_lines(), *alerts.also_told(tag)):
        ok = bool(messages.record(line, title, text, tag=tag, packet=pkt)) and ok
    return ok


def run(now: float | None = None, *, fetch=None) -> dict:
    """One pass: read what's due, tell new outages once, and quietly note the
    ones that ended. What it did, for the log."""
    now = time.time() if now is None else now
    st = poll(now, fetch=fetch)
    did = {"told": [], "over": [], "unread": []}
    quiet = household.is_quiet(datetime.fromtimestamp(now))
    for key, rec in st["services"].items():
        if key not in SERVICES:
            continue
        if not rec.get("read"):
            did["unread"].append(key)
        for inc in rec.get("live") or []:
            ikey = f"{key}:{inc['id']}"
            if ikey in st["told"] and not st["told"][ikey].get("over"):
                continue                      # an ended one under the same name (a page-wide one) is news again
            if inc.get("status") == "monitoring":
                continue                      # first seen with the fix already in: no news
            if inc.get("whole_page") and now - float(inc.get("seen") or now) < SURE_AFTER_S:
                continue                      # a page-wide blip has to last
            if not SERVICES[key]["tell"]:
                with _held() as s:
                    s["told"][ikey] = {"service": key, "seen": inc.get("seen") or now, "said": False}
                flight_recorder.record(None, f"{SERVICES[key]['name']} outage", f"it affects {SERVICES[key]['uses']}")
                continue
            if quiet:
                continue                      # it waits for the morning, and goes only if it's still on
            title, text = outage_words(key, inc)
            went = alerts.owner(title, text, tag=_tag(ikey), kind=household.TROUBLE, packet=packets.make(
                text, origin="code", sender="status check", source="the services' own status pages"))
            said = alerts.in_hand(went)
            if said:
                with _held() as s:
                    s["told"][ikey] = {"service": key, "seen": inc.get("seen") or now, "said": True,
                                       "started": inc.get("started")}
                did["told"].append(ikey)
            flight_recorder.record(None, f"{SERVICES[key]['name']} outage", "the owner was told" if said else
                                   "the owner wasn't reached yet; it tries again next time", alert=not said)
    st = load()
    for ikey, t in list(st["told"].items()):
        key = t.get("service")
        rec = st["services"].get(key) or {}
        if t.get("over") or not rec.get("read") or any(f"{key}:{i['id']}" == ikey for i in rec.get("live") or []):
            continue
        if t.get("said"):
            title, text = over_words(key, float(t.get("started") or t.get("seen") or now), now)
            if not _quiet_note(title, text, _tag(ikey)):
                continue
        with _held() as s:
            if ikey in s["told"]:
                s["told"][ikey]["over"] = now
        did["over"].append(ikey)
        flight_recorder.record(None, f"{SERVICES.get(key, {}).get('name', 'A service')} outage over")
    if any(v.get("over") and now - float(v["over"]) >= KEEP_ENDED_S for v in st["told"].values()):
        with _held() as s:
            s["told"] = {k: v for k, v in s["told"].items()
                         if not v.get("over") or now - float(v["over"]) < KEEP_ENDED_S}
    return did


# ---- for a job that failed ---------------------------------------------------------------------

def explained(error, *, now: float | None = None) -> str:
    """A few words for a job that failed, if Anthropic's own page said it was
    having trouble at its last reading (the upkeep checks read it every five
    minutes; nothing is fetched here) and the failure looks like it came from
    there; else "". Never raises."""
    try:
        if not _CLAUDE_SIDE.search(str(error or "")):
            return ""
        if not live("anthropic", now=now, read_again=False):
            return ""
        return "Anthropic says it's having trouble on its side right now, which is very likely why."
    except Exception as e:
        log(f"[status] couldn't check Anthropic's page ({type(e).__name__})")
        return ""


# ---- reading it back ------------------------------------------------------------------------------

def problems(now: float | None = None) -> list[str]:
    """Outages going on now, in the program's own words, for the self-check
    and the recap."""
    now = time.time() if now is None else now
    out = []
    for key, rec in load()["services"].items():
        if key in SERVICES and rec.get("live") and _recent(rec, now):
            out.append(f"{SERVICES[key]['name']} says it's having trouble on its side")
    return out


def status_lines(now: float | None = None, titles: bool = False) -> list[str]:
    """One line per service. Titles (somebody else's words) only for the Mac's
    command line, never for the assistant."""
    now = time.time() if now is None else now
    st = load()
    cfg = config.load()
    out = []
    for key, svc in SERVICES.items():
        if not wanted(key, cfg):
            continue
        rec = st["services"].get(key)
        if not rec:
            out.append(f"{svc['name']}: not looked at yet.")
            continue
        age = max(0, int((now - float(rec.get("checked") or 0)) / 60))
        found = rec.get("live") or []
        word = "having trouble on its side" if found else "fine"
        if found and titles:
            word += " (" + "; ".join(clean(i.get("title")) for i in found) + ")"
        if not rec.get("read"):
            word += f"; its page couldn't be read the last {rec.get('fails') or 1} time(s)"
        out.append(f"{svc['name']}: {word} (looked at {age} minutes ago).")
    return out


def main(argv: list[str]) -> int:
    if argv == ["check"]:
        poll(force=True)
    elif argv:
        print("usage: .venv/bin/python -m assistant.vendor_status [check]")
        return 2
    print("\n".join(status_lines(titles=True)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
