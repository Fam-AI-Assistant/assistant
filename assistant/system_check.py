# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Check myself: what's wrong, in plain words, and where to look.

Two ways in:
  * At the Mac: `python -m assistant.system_check` runs every check and says
    what needs doing first, then what's fine. The owner's own Claude Code
    starts here when something breaks.
  * The owner's own lines get one tool, system_check, with a fixed menu
    (ITEMS). Nothing in it is ever a path, a command or a name the model
    makes up, and nothing in it reads anyone's words: no conversation, no
    Messages, no notes, no log, and none of the status pages' own words.
    Every answer says how old its reading is.

It only looks. Nothing here restarts, changes or sends anything, except the
command line's test-alert, which sends one alert through every way that's on
so the owner can see each one arrive.
"""
from __future__ import annotations

import os
import plistlib
import shutil
import sys
import time

from assistant import (
    alerts, backups, choices, config, credentials, drive_watch, gev_globe, ha_events, heartbeat, home_assistant, home_basics,
    house_rules, household, install_steps, line_walls_check, line_watchdog, orb_controls, phone_door, phone_feed, private_logs, signin_expiry,
    tailscale_watch, traffic, vendor_status)

ITEMS = ("everything", "running", "orb", "signin", "services", "disk", "install", "setup", "alerts",
         "backups", "privacy", "walls")
DISK = "/System/Volumes/Data"
WALLS_SHUT = "the check on who can reach what found a problem, so some of it is shut until that's mended"
LOW_GB, DANGER_GB = 20.0, 8.0
KEYS = {"brave-search": "web search", "safe-browsing": "checking what web search finds (without it, nothing is shown)"}


def _free_gb() -> float | None:
    for where in (DISK, "/"):
        try:
            return shutil.disk_usage(where).free / 1e9
        except OSError:
            continue
    return None


# ---- each check: (problems, fine) --------------------------------------------------------------

def _door() -> list[str]:
    """Why the owner's phone can't reach the assistant, while it's switched on, and what will soon stop it."""
    why = phone_door.state().get("why") if config.load()["phone"]["on"] else ""
    how = tailscale_watch.how(why).rstrip(".") if why else ""
    return ([f"the phone can't reach the assistant: {why}" + (f". {how}" if how else "")] if why else []) + tailscale_watch.problems()


def running(now: float | None = None) -> tuple[list[str], list[str]]:
    if heartbeat.state(heartbeat.PROGRAM, now) == heartbeat.NOT_STARTED:
        return [], ["The assistant hasn't been started on this Mac yet, so there's nothing running to check."]
    probs = [*heartbeat.problems(now), *_door()]
    if probs and not heartbeat.program_running(now):
        probs += [s for s in line_watchdog.status_lines(now) if not s.startswith("Nothing wrong")]
    return probs, ([] if probs else ["Everything that should be running is running."])


def orb(now: float | None = None) -> tuple[list[str], list[str]]:
    """The orb, and whether it was muted there. A quiet voice that nobody
    remembers muting looks like a broken one."""
    fine = ["It's muted, so nothing is said out loud (the orb's Mute button turns that off)."
            ] if orb_controls.was_muted() else []
    app = config.ORB_APP
    if not app.exists():
        probs = []
        if _started_by_the_orb():
            probs = ["the orb was taken off this Mac, and the assistant starts through it, so it won't start at the "
                     "next login. Running .venv/bin/python -m assistant.main agents install puts that right"]
        return probs, [*fine, "The orb isn't built on this Mac, so alerts show as the Mac's own notifications."]
    if orb_controls.up(now):
        return [], ["The orb is up.", *fine]
    return [], [f"The orb isn't open, so alerts show as the Mac's own notifications. To open it: {app.name}, in the "
                "Applications folder in your home folder.", *fine]


def _started_by_the_orb() -> bool:
    from assistant import main
    try:
        plist = plistlib.loads((main.AGENTS / f"{line_watchdog.label('main')}.plist").read_bytes())
        return str(config.ORB_APP) + "/" in str(plist["ProgramArguments"][0])
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return False


def signin(now: float | None = None) -> tuple[list[str], list[str]]:
    why = signin_expiry.problem(now)
    lines = signin_expiry.status_lines(now)
    return ([why + ". " + signin_expiry.FIX] if why else []), ([] if why else lines)


def services(now: float | None = None) -> tuple[list[str], list[str]]:
    probs = [p + "; it isn't ours to fix, and it clears by itself" for p in vendor_status.problems(now)]
    return probs, ([] if probs else vendor_status.status_lines(now))


def disk(now: float | None = None) -> tuple[list[str], list[str]]:
    free = _free_gb()
    if free is None:
        return ["the Mac's free space couldn't be read"], []
    said = f"{free:.0f} gigabytes free (looked at just now)"
    if free < DANGER_GB:
        return [f"the Mac is almost out of space, {said}: below {DANGER_GB:.0f} the assistant's records and notes "
                "stop saving. Clearing old downloads and the Trash is the quickest help"], []
    if free < LOW_GB:
        return [f"the Mac is getting low on space, {said}"], []
    return [], [f"The Mac has {said}."]


def install(now: float | None = None) -> tuple[list[str], list[str]]:
    probs = install_steps.problems()
    return probs, [] if probs else ["It's being installed or repaired just now." if install_steps.installing() else
                                    "Everything the install brings is here."]


def setup(now: float | None = None) -> tuple[list[str], list[str]]:
    cfg = config.load()
    probs = [f"a setting needs fixing: {p}" for p in cfg.get("problems") or []]
    house = household.load()
    if house.problem:
        probs.append(f"the household file can't be used ({house.problem}), so nobody is treated as the owner until "
                     "it's mended")
    if not cfg.get("cli_path") or not os.path.exists(cfg["cli_path"]):
        probs.append("Claude Code isn't installed where the settings say")
    notes = cfg.get("agent_dir") or ""
    if not os.path.isdir(notes):
        probs.append("the notes folder isn't there")
    elif not os.path.isfile(os.path.join(notes, "CLAUDE.md")):
        probs.append("the notes folder has no CLAUDE.md, so the assistant doesn't know who it is")
    keys = dict(KEYS, **({"google-vision": "checking pictures (with no key and the check on, no pictures show)"}
                         if cfg.get("picture_check") else {}))
    for name, what in keys.items():
        try:
            if not credentials.get(name):
                probs.append(f"the key for {what} hasn't been saved")
        except (OSError, ValueError) as e:
            probs.append(f"the key for {what} can't be used ({type(e).__name__})")
    if choices.problem():
        probs.append(f"the owner's choices file can't be used ({choices.problem()}), so every choice is our "
                     "recommendation until the owner answers again (.venv/bin/python -m assistant.choices, typed at the Mac)")
    fine = [] if probs else ["The settings, the household file, Claude Code, the notes folder and the keys are all "
                             "in place."]
    if not house.problem:                     # a safe state either way, so it's said, never a problem
        fine.append("How this Mac is used: " + (
            "answered by the owner (.venv/bin/python -m assistant.mac_use show says what's open)." if household.mac_answered()
            else "not answered yet, so nothing private to the owner is open at the Mac (the owner answers with "
                 ".venv/bin/python -m assistant.mac_use, typed at the Mac)."))
        from assistant import setup_people    # here, so that nothing else has the owner's questions through this file
        fine.append("What can be looked up at the Mac: " + (
            "answered by the owner, and shown with the rest." if setup_people.answered(household.MAC) else
            "not answered yet, so it's filtered, with no daily number, and logged for 90 days (.venv/bin/python -m assistant.mac_use)."))
        others = [p for p in house.people.values() if p.tier != household.OWNER]
        if left := sum(not setup_people.answered(p.id) for p in others):
            fine.append(f"What the others here may have: not answered yet for {left} of {len(others)}, so nothing private is open to them "
                        "(./setup.sh open each person).")
        elif others:
            fine.append("What the others here may have: answered by the owner (./setup.sh open each person changes it).")
    at = home_assistant.state()               # it isn't asked anything: only whether the owner has something to do
    if at == home_assistant.NEEDS_SIGN_IN:
        probs.append("Home Assistant turned down the assistant's sign-in, so the house can't be worked until the owner signs in "
                     "again (./setup.sh open Home Assistant)")
    else:
        fine.append("Home Assistant: " + ("not connected." if at == home_assistant.OFF else "signed in."))
    if away := ha_events.trouble():
        probs.append(away)
    if ha_events.unanswered():
        probs.append("the house has a smoke, gas or water sensor or an alarm, and the owner hasn't said whether to be told when one goes off, so "
                     "they aren't (./setup.sh open Home Assistant)")
    if at != home_assistant.OFF and house_rules.read().damaged:
        probs.append("the owner's answers about who may do what in the house can't be read, so all of it is closed until they answer again "
                     "(./setup.sh open Home Assistant)")
    elif at != home_assistant.OFF and (left := home_basics.unanswered()):
        fine.append(f"The owner hasn't answered everything about who may do what in the house on {len(left)} of the places it can be asked "
                    "for, so what's not answered is closed there (./setup.sh open Home Assistant).")
    probs += drive_watch.problems()
    from assistant import location_sharing    # only whether it can be read: never who's on it
    if location_sharing.house().problem:
        probs.append(f"{location_sharing.UNREADABLE[0].lower()}{location_sharing.UNREADABLE[1:]}")
    if traffic.on():
        fine.append("Traffic: on" + (", and your calendar is watched for when to leave." if traffic.settings()["calendar"] else "."))
    if gev_globe.on():
        wrong = gev_globe.problem()
        (probs if wrong else fine).append(f"The globe is switched on, but it can't start. {wrong}" if wrong
                                          else "The globe: on. It starts when it's asked for.")
    return probs, fine


def reaching(now: float | None = None) -> tuple[list[str], list[str]]:
    probs = [*alerts.problems(), *phone_feed.problems(now)]
    return probs, ([] if probs else ["Email alerts: " + (alerts.email_problem() or "on") + "."])


def backed_up(now: float | None = None) -> tuple[list[str], list[str]]:
    if not backups.on():
        return [], ["Backups are off, so what it knows is on this Mac only (./setup.sh open backups turns them on)."]
    return backups.problems(now), backups.describe(now)


def privacy(now: float | None = None) -> tuple[list[str], list[str]]:
    home = private_logs.HOME
    if not home.exists():
        return [], ["The assistant's own folder hasn't been made yet."]
    if not private_logs.is_private(home):
        return ["the assistant's own folder can be opened by other accounts on this Mac. Running "
                ".venv/bin/python -m assistant.system_check tighten closes it"], []
    window = home / "orb" / "window"          # in folders in here the orb's browser keeps its things, with modes of its own
    opened = [p for p in private_logs.open_entries(home) if window not in p.parent.parents]
    if opened:
        return [f"{len(opened)} thing{'s' if len(opened) != 1 else ''} inside the assistant's own folder can be "
                "opened by other accounts on this Mac. Running .venv/bin/python -m assistant.system_check tighten closes "
                "them"], []
    return [], ["Only this Mac account can open the assistant's own folder."]


def walls(now: float | None = None) -> tuple[list[str], list[str]]:
    """The newest wall check. It never says whose line or what was found: this can be read out at the Mac."""
    got = line_walls_check.standing(now)
    if household.load().problem:
        return [], []                         # setup's own item says so
    if got is None:
        return [], ["Who can reach what hasn't been checked since something changed. The assistant does that by itself while it's running."]
    if got["ok"]:
        hours = int(max(0.0, (time.time() if now is None else now) - got["at"]) // 3600)
        return [], ["Every line has only what the owner gave it, checked " + (f"{hours} hour{'s' if hours != 1 else ''} ago."
                                                                             if hours else "within the hour.")]
    return [WALLS_SHUT + ". Running .venv/bin/python -m assistant.line_walls_check at the Mac says what it found"], []


CHECKS = {"running": running, "orb": orb, "signin": signin, "services": services, "disk": disk,
          "install": install, "setup": setup, "alerts": reaching, "backups": backed_up,
          "privacy": privacy, "walls": walls}


def everything(now: float | None = None) -> tuple[list[str], list[str]]:
    probs, fine = [], []
    for name, fn in CHECKS.items():
        try:
            p, f = fn(now)
        except Exception as e:
            p, f = [f"the {name} check couldn't run ({type(e).__name__})"], []
        probs += p
        fine += f
    return probs, fine


def _said(probs: list[str], fine: list[str]) -> str:
    out = []
    if probs:
        out.append("Needs doing:")
        out += [f"- {p[0].upper()}{p[1:]}{'' if p.endswith('.') else '.'}" for p in probs]
    if fine:
        out.append("Fine:" if probs else "All fine:")
        out += [f"- {f}" for f in fine]
    return "\n".join(out)


def run(item: str = "everything", now: float | None = None) -> str:
    """One menu item's plain answer. Never raises."""
    item = str(item or "").strip().lower()
    if item not in ITEMS:
        return "The self-check's menu is: " + ", ".join(ITEMS) + ". Nothing else."
    try:
        return _said(*(everything(now) if item == "everything" else CHECKS[item](now)))
    except Exception as e:
        return f"That check couldn't run just now ({type(e).__name__})."


def recap_problems(now: float | None = None) -> list[str]:
    """The few things the morning recap should mention, in a few words each."""
    out = [*heartbeat.problems(now), *_door()]
    why = signin_expiry.problem(now)
    if why:
        out.append(why)
    out += vendor_status.problems(now)
    if not (line_walls_check.standing(now) or {"ok": True})["ok"]:
        out.append(WALLS_SHUT)
    free = _free_gb()
    if free is not None and free < LOW_GB:
        out.append(f"the Mac has only {free:.0f} gigabytes free")
    return out + backups.problems(now)


# ---- the tool ---------------------------------------------------------------------------------------

def _reply(text: str) -> dict:
    return {"content": [{"type": "text", "text": text}]}


def tool_answer(line: str | None, given: dict) -> str:
    from assistant import lockdown
    if lockdown.refused(line, "mcp__upkeep__system_check"):
        return "The self-check isn't on this line."
    return run(str((given or {}).get("item") or "everything"))


def servers(line: str | None) -> dict:
    """This line's tools by their name in lockdown.SERVERS."""
    if not household.may(line, "upkeep"):
        return {}
    import asyncio

    from claude_agent_sdk import create_sdk_mcp_server, tool

    @tool("system_check", "Check whether the assistant itself is working: everything, or one of running (its own "
          "parts), orb (whether it's open, and whether the voice is muted), signin (when the Claude sign-in runs "
          "out), services (outages at Anthropic, Google and the rest), disk, install (whether all of it is here), "
          "setup, alerts (whether the owner can be reached), backups (how the last ones went), privacy or walls (whether each line "
          "has only what the owner gave it). It only looks.", {
              "type": "object", "properties": {"item": {"type": "string", "enum": list(ITEMS)}}})
    async def check_tool(given):
        return _reply(await asyncio.to_thread(tool_answer, line, given or {}))
    return {"upkeep": create_sdk_mcp_server(name="upkeep", version="1.0.0", tools=[check_tool])}


# ---- at the Mac ---------------------------------------------------------------------------------------

def main(argv: list[str]) -> int:
    """python -m assistant.system_check [item] | tighten | test-alert"""
    if argv == ["tighten"]:
        n = private_logs.tighten(private_logs.HOME)
        print(f"Closed {n} thing{'s' if n != 1 else ''} to other accounts on this Mac.")
        return 0
    if argv == ["test-alert"]:
        went = alerts.owner("A test alert", "This is a test of every way the assistant reaches its owner. If you "
                            "can read it, this way works.")
        print("the Mac's screen: " + ("shown" if went["mac"] else "NOT SHOWN"))
        print("your phone's Messages: " + ("no phone yet" if went["phone"] is None else
                                           "saved, and the app shows it while it's open" if went["phone"] else "NOT SAVED"))
        print("a push to your phone: " + ("not set up" if went["push"] is None else "Apple took it" if went["push"] else "DIDN'T GO"))
        print("email: " + ("not needed, since the push went" if went["push"] else "not on" if went["email"] is None else
                           "sent" if went["email"] else "DIDN'T GO, and it's tried again until it does" if went["kept"] else "DIDN'T GO"))
        return 0
    item = argv[0] if argv else "everything"
    if len(argv) > 1 or item not in ITEMS:
        print("usage: .venv/bin/python -m assistant.system_check [" + " | ".join(ITEMS) + "] | tighten | test-alert")
        return 2
    try:
        probs, fine = everything() if item == "everything" else CHECKS[item]()
    except Exception as e:
        probs, fine = [f"that check couldn't run ({type(e).__name__})"], []
    print(_said(probs, fine))
    return 1 if probs else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
