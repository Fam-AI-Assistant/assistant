# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The watch for dead lines: it notices when the assistant stops, and brings it back.

Every line is inside the one program, so a program that's stopped or stuck
is every line dead at once. This runs on its own once a minute (its own
LaunchAgent, which setup installs beside the program's), so it still works
when the program doesn't. Each pass:

  * The program's own beat (heartbeat.py). Stale while macOS still has the
    program loaded means it's stuck or dead: it's restarted, by its
    LaunchAgent's name and nothing else, never by looking for a process.
  * A loop inside a running program that has stopped (the reminder runner,
    say): the program is restarted too, but only once nothing would be cut
    off (line_quiet.py). Until then it waits, and if it's still waiting
    after half an hour the owner hears why.

  * The phone's door, while it's switched on and says it's open: it's asked
    whether it's there (phone_door.py's /alive). No answer on two passes in a
    row counts the same as a loop that has stopped.

A program that was only just started isn't judged: it gets two minutes to
come up. After a restart it gets a minute and a half before it's judged
again, and it's restarted three times an hour at most. Each restart is one
line in the house's timeline. The owner hears (alerts.py) only when
restarting didn't bring it back: once for each time it goes down, and once
more when it's back.

The orb (orb/main.js) is looked at too. It has a beat of its own, and one
that's running but has stopped beating is started again the same way, on the
second pass in a row that finds it so. One that was quit is left alone, and
macOS itself starts again one that crashed.

Each pass ends by trying again the alerts that haven't gone yet
(alert_outbox.py), so they go even while the assistant itself is down.

Nothing is judged on the first pass after the Mac was asleep: every beat is
old then, and they're renewed within half a minute.

A program macOS doesn't have loaded at all was stopped on purpose, or isn't
set up yet: it's left alone and nobody is told. So is one that has never
beaten here: there's nothing yet to judge it by.

    python -m assistant.line_watchdog            one pass (what macOS runs)
    python -m assistant.line_watchdog status     what it last saw
"""
from __future__ import annotations

import contextlib
import os
import re
import signal
import subprocess
import sys
import time

from assistant import (
    alert_outbox, alerts, config, flight_recorder, heartbeat, household, json_state, line_quiet, orb_controls, packets,
    private_logs)
from assistant.config import ORB_APP, label
from assistant.vlog import log

LAUNCHCTL = "/bin/launchctl"                  # by full path: nothing earlier on the PATH stands in for it
PS = "/bin/ps"
GRACE_S = 120
ORB_STALE_S = 90                              # it beats every ten seconds (orb/main.js)
SETTLE_S = 90
MOST_RESTARTS = 3                             # an hour
WAIT_TO_TELL_S = 30 * 60                      # a stopped loop waiting on a busy program, before the owner hears
RETRY_TELL_S = 30 * 60                        # an alert that reached nobody is tried again this much later
SLEPT_S = 180                                 # it looks once a minute, so a gap like this is the Mac asleep
TAG, ORB_TAG = "watchdog", "watchdog-orb"


def _state_path():
    return private_logs.HOME / "upkeep" / "watchdog.json"


def _orb_path():
    return private_logs.HOME / "upkeep" / "watchdog-orb.json"


def _door_path():
    return private_logs.HOME / "upkeep" / "watchdog-door.json"


def load_state(path=None) -> dict:
    got = json_state.read(path or _state_path(), {})
    return got if isinstance(got, dict) else {}


def _this_hour(st: dict, now: float) -> list[float]:
    was = st.get("restarts")
    return [float(r) for r in (was if isinstance(was, list) else []) if isinstance(r, (int, float)) and now - r < 3600]


def _run(args: list[str], timeout: float = 15) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


_PID = re.compile(r"^\s*pid = (\d+)\s*$", re.M)


def loaded(name: str) -> tuple[bool, int | None]:
    """(macOS has it loaded, its process id if it's running)."""
    got = _run([LAUNCHCTL, "print", f"gui/{os.getuid()}/{name}"])
    if got is None or got.returncode != 0:
        return False, None
    m = _PID.search(got.stdout or "")
    return True, int(m.group(1)) if m else None


def age_s(pid: int | None) -> float | None:
    """How long that process has been running, or None."""
    if not pid:
        return None
    got = _run([PS, "-o", "etime=", "-p", str(int(pid))], timeout=5)
    text = (got.stdout or "").strip() if got and got.returncode == 0 else ""
    m = re.fullmatch(r"(?:(\d+)-)?(?:(\d+):)?(\d+):(\d+)", text)
    if not m:
        return None
    days, hours, mins, secs = (int(x or 0) for x in m.groups())
    return float(((days * 24 + hours) * 60 + mins) * 60 + secs)


def restart(name: str) -> bool:
    got = _run([LAUNCHCTL, "kickstart", "-k", f"gui/{os.getuid()}/{name}"], timeout=30)
    return bool(got and got.returncode == 0)


def orb_opened_by_hand() -> int | None:
    """The process id of an orb somebody opened themselves, from the
    Applications folder say. macOS doesn't count that one as the service, so
    nothing asked of the service reaches it."""
    beat = orb_controls.beat()
    if beat is None or beat["pid"] == loaded(label("orb"))[1]:
        return None
    got = _run([PS, "-o", "comm=", "-p", str(beat["pid"])], timeout=5)
    ours = got and got.returncode == 0 and (got.stdout or "").strip() == str(ORB_APP / "Contents/MacOS/Assistant")
    return beat["pid"] if ours else None


def end_orb(pid: int, sleep=time.sleep, kill=os.kill) -> None:
    """Asks that one to quit, and ends it if it can't."""
    with contextlib.suppress(OSError):        # it's gone
        kill(pid, signal.SIGTERM)
        for _ in range(20):
            sleep(0.25)
            kill(pid, 0)
        kill(pid, signal.SIGKILL)


def _packet(what: str) -> dict:
    return packets.make(what, origin="code", sender="line watchdog", source="the watch for dead lines")


def _tell(title: str, text: str, tag: str = TAG) -> bool:
    went = alerts.owner(title, text, tag=tag, kind=household.TROUBLE, packet=_packet(text))
    return alerts.in_hand(went)


def check(now: float | None = None) -> str:
    """One pass. What it did, in a few words, for the log."""
    now = time.time() if now is None else now
    before = heartbeat.last(heartbeat.WATCHDOG)
    heartbeat.beat(heartbeat.WATCHDOG, now)
    slept = before is not None and now - before > SLEPT_S
    try:
        did = _check_program(now, slept)
        try:
            orb = _check_orb(now, slept)
        except Exception as e:                # the orb is never why the assistant isn't watched
            orb = f"the orb couldn't be looked at ({type(e).__name__})"
        return f"{did}; {orb}" if orb else did
    finally:                                  # whatever went wrong, and last: a mail server that doesn't answer is slow
        alert_outbox.flush(now)


def _door_silent() -> bool:
    """The phone's door says it's open and hasn't answered for two passes."""
    from assistant import phone_door
    phone, was = config.load()["phone"], load_state(_door_path()).get("missed")
    was = was if isinstance(was, int) else 0
    silent = bool(phone["on"] and phone_door.state().get("open") and not phone_door.alive(phone["port"]))
    missed = was + 1 if silent else 0
    if missed != was:
        json_state.write(_door_path(), {"missed": missed})
    return missed > 1


def _check_program(now: float, slept: bool) -> str:
    st = load_state()
    name = label("main")
    is_loaded, pid = loaded(name)
    if not is_loaded:
        if st:
            json_state.write(_state_path(), {})
        return "the assistant isn't set up to run here, so there's nothing to watch"
    if heartbeat.last(heartbeat.PROGRAM) is None:
        return "the assistant has never gone round here yet, so nothing is judged"
    started = age_s(pid)
    if started is not None and started < GRACE_S:
        return "it was only just started"
    if slept:
        return "the Mac was asleep, so nothing is judged until the next look"
    restarts = st["restarts"] = _this_hour(st, now)
    if heartbeat.program_running(now):
        stopped = heartbeat.stopped_inside(now)
        try:
            stopped = stopped or ([heartbeat.PHONE] if _door_silent() else [])
        except Exception as e:                # what else has stopped is still judged
            log(f"[watchdog] the phone's door couldn't be asked ({type(e).__name__})")
        if not stopped:
            return _healthy(st, now)
        st.setdefault("down_since", now)
        st["why"] = f"{heartbeat.RUNNERS[stopped[0]][0]} stopped"
        busy = line_quiet.busy_reasons(now)
        if busy:
            if now - float(st["down_since"]) >= WAIT_TO_TELL_S:
                _alert_once(st, now, "Something inside the assistant stopped",
                            f"{heartbeat.RUNNERS[stopped[0]][0].capitalize()} stopped, and restarting the assistant "
                            "would cut off something that's still going, so it's waiting until that's done. "
                            "Everything else still works.")
            json_state.write(_state_path(), st)
            return f"{st['why']}, waiting for a quiet moment to restart"
    else:
        st.setdefault("down_since", now)
        st["why"] = "it stopped answering"
    if restarts and now - restarts[-1] < SETTLE_S:
        json_state.write(_state_path(), st)
        return "waiting for the last restart to settle"
    if restarts:
        _alert_once(st, now, "The assistant is down",
                    f"The assistant {st['why']}, and restarting it didn't bring it back. It keeps trying by itself.")
    if len(restarts) >= MOST_RESTARTS:
        json_state.write(_state_path(), st)
        return "restarted three times this hour already"
    done = restart(name)
    restarts.append(now)
    json_state.write(_state_path(), st)
    flight_recorder.record(None, "restarted", f"the watch for dead lines restarted it: {st['why']}"
                           + ("" if done else " (the restart didn't go through)"), alert=not done)
    log(f"[watchdog] {st['why']}; restart " + ("sent" if done else "FAILED"))
    return f"{st['why']}; restarted" if done else f"{st['why']}; the restart didn't go through"


def _check_orb(now: float, slept: bool) -> str:
    """The same for the orb: "" when there's nothing to say about it."""
    st = load_state(_orb_path())
    name = label("orb")
    is_loaded, pid = loaded(name)
    beat = orb_controls.beat()
    by_hand = None
    if is_loaded and not pid:
        pid = by_hand = orb_opened_by_hand()
    if not pid or beat is None or heartbeat.last(heartbeat.WATCHDOG) != round(now, 1):
        # Not set up, or quit; or it has never beaten; or nothing can be saved here, its beat included.
        if st and not pid:
            json_state.write(_orb_path(), {})
        return ""
    started = age_s(pid)
    if slept or (started is not None and started < GRACE_S):
        return ""
    if abs(now - beat["at"]) <= ORB_STALE_S:
        if st:
            if st.get("alerted"):
                _tell("The orb is back", "The orb on the Mac's screen is working again.", ORB_TAG)
            json_state.write(_orb_path(), {"restarts": r} if (r := _this_hour(st, now)) else {})
        return "the orb is back" if st.get("missed") else ""
    st["missed"] = int(st.get("missed") or 0) + 1
    restarts = st["restarts"] = _this_hour(st, now)
    did = "the orb missed its beat"
    if st["missed"] > 1 and not (restarts and now - restarts[-1] < SETTLE_S):
        if restarts:
            _alert_once(st, now, "The orb is stuck", "The orb on the Mac's screen stopped working, and starting it "
                        "again didn't help. It keeps trying by itself. The assistant still works: the talk key and "
                        "the typing page do what they did.", ORB_TAG)
        if len(restarts) < MOST_RESTARTS:
            if by_hand:
                end_orb(by_hand)
            done = restart(name)
            restarts.append(now)
            log("[watchdog] the orb stopped answering; restart " + ("sent" if done else "FAILED"))
            did = "the orb stopped answering; " + ("restarted" if done else "the restart didn't go through")
    json_state.write(_orb_path(), st)
    return did


def _alert_once(st: dict, now: float, title: str, text: str, tag: str = TAG) -> None:
    if st.get("alerted") or now - float(st.get("alert_tried") or 0) < RETRY_TELL_S:
        return
    if _tell(title, text, tag):
        st["alerted"] = now
    else:
        st["alert_tried"] = now
    flight_recorder.record(None, "down", text, alert=True)


def _healthy(st: dict, now: float) -> str:
    if st.get("down_since"):
        mins = max(1, round((now - float(st["down_since"])) / 60))
        flight_recorder.record(None, "back", f"answering again after about {mins} minutes")
        if st.get("alerted"):
            _tell("The assistant is back", "The assistant is running and answering again.")
        json_state.write(_state_path(), {"restarts": st.get("restarts", [])} if st.get("restarts") else {})
        return "it's back"
    return "all's well"


def status_lines(now: float | None = None) -> list[str]:
    now = time.time() if now is None else now
    st = load_state()
    out = []
    if st.get("down_since"):
        out.append(f"Down since {time.strftime('%-I:%M %p', time.localtime(float(st['down_since'])))}: "
                   f"{st.get('why') or 'not answering'}." + (" The owner has been told." if st.get("alerted") else ""))
    n = len([r for r in st.get("restarts", []) if isinstance(r, (int, float)) and now - r < 3600])
    if n:
        out.append(f"Restarted {n} time{'s' if n != 1 else ''} in the last hour.")
    return out or ["Nothing wrong seen on its last look."]


def main(argv: list[str]) -> int:
    if argv[:1] == ["status"]:
        print("\n".join(status_lines()))
        return 0
    if argv:
        print("usage: .venv/bin/python -m assistant.line_watchdog [status]")
        return 2
    try:
        print(check())
    except Exception as e:                    # the watch itself never dies on a bad pass
        log(f"[watchdog] the pass went wrong ({type(e).__name__})")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
