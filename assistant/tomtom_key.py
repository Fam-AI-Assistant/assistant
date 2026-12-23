# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The owner's own TomTom key, for traffic: reading it, counting what's asked
with it, and telling the owner when it stops working.

It's the saved secret "tomtom" (credentials.py), put there by setup once
TomTom has answered with it. There's no other place it's looked for.

Every answer TomTom gives (traffic.py) comes past here. A key that's turned
down is told to the owner at once. Being over the limit is told only when it's
still so five minutes later, since a short burst can be that too. Then once a
week while it lasts, and a quiet note takes the alert's place when it works
again. While traffic is on and nothing has been asked for a day, one short
drive is, so a dead key is found before a morning it was needed.

TomTom's free allowance is counted by the month, and its page doesn't say what
happens past it. So no more is asked in one day than keeps a month under it.
"""
from __future__ import annotations

import contextlib
import fcntl
import os
import time

from assistant import alert_outbox, alerts, credentials, household, json_state, packets, private_logs

SECRET, TAG = "tomtom", "traffic-key"
MOST_A_DAY = {"route": 600, "place": 75}      # 20,000 and 2,500 a month are free (read 2026-12-23)
STILL_S = 300
TELL_AGAIN_S = 7 * 86400
LOOK_EVERY_S, LOOK_AGAIN_S = 86400, 3600      # after a good answer, and while something's wrong
MISSING, REFUSED, LIMIT = "missing", "refused", "limit"
SAYS = {
    MISSING: "There's no TomTom key saved, so nothing can be asked about traffic. To add one: ./setup.sh open traffic",
    REFUSED: "TomTom turned down your key, so nothing can be asked about traffic. Look at the key at my.tomtom.com, then: "
             "./setup.sh open traffic",
    LIMIT: "TomTom says your key is over its limit, so nothing can be asked about traffic until that passes. Your use is at "
           "my.tomtom.com.",
}
KEPT = " A reminder to leave still goes off, by the last drive time it had."


class NoKey(Exception):
    """There's no key that can be used."""


class Enough(Exception):
    """No more is asked today. The key may be fine."""


def folder():
    return private_logs.owner_only(private_logs.HOME / "traffic")


def _path():
    return private_logs.HOME / "traffic" / "key.json"


@contextlib.contextmanager
def _held():
    """What's known about the key, to change. Saved at the end."""
    with open(os.open(folder() / "key.lock", os.O_RDWR | os.O_CREAT, 0o600), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        st = _state()
        yield st
        json_state.write(_path(), st)


def _state() -> dict:
    got = json_state.read(_path(), {})
    return got if isinstance(got, dict) else {}


def _at(st: dict, name: str) -> float:
    got = st.get(name)
    return float(got) if isinstance(got, (int, float)) and not isinstance(got, bool) else 0.0


def get() -> str:
    """The key. NoKey if there's none, or none that's safe to use."""
    try:
        got = credentials.get(SECRET)
    except (OSError, ValueError):
        got = ""
    if not got:
        raise NoKey("there's no TomTom key")
    return got


def spend(what: str, now: float | None = None) -> None:
    """One more is about to be asked. Enough when that's all for today."""
    day = time.strftime("%Y-%m-%d", time.localtime(time.time() if now is None else now))
    with _held() as st:
        used = st.get("used") if isinstance(st.get("used"), dict) and st["used"].get("day") == day else {"day": day}
        n = int(_at(used, what))
        if n >= MOST_A_DAY[what]:
            raise Enough
        st["used"] = {**used, what: n + 1}


def kind_of(status: int, body: str = "") -> str:
    """What's wrong with the key, by TomTom's answer, or "" when it isn't the key."""
    if status == 429:
        return LIMIT
    if status not in (401, 403):
        return ""
    said = str(body or "").lower()
    return LIMIT if status == 403 and any(w in said for w in ("limit", "qps", "quota")) else REFUSED


def answered(now: float | None = None) -> None:
    """TomTom answered with the key: whatever was wrong is over."""
    now = time.time() if now is None else now
    st = _state()
    if not st.get("wrong") and 0 <= now - _at(st, "good") < 600:
        return                                # nothing new to write down
    with _held() as st:
        told = st.get("wrong") and _at(st, "told")
        st["good"] = round(now)
        for k in ("wrong", "since", "told"):
            st.pop(k, None)
    if told:
        text = "TomTom is answering again, so drive times have live traffic in them."
        alerts.settled("Traffic is working again", text, tag=TAG, packet=_packet(text))


def went_wrong(kind: str, now: float | None = None) -> None:
    """The key was turned down, is over its limit, or isn't there. Tells the
    owner when it's time to."""
    now = time.time() if now is None else now
    with _held() as st:
        if st.get("wrong") != kind:
            st.update(wrong=kind, since=round(now))
            st.pop("told", None)
        due = now - _at(st, "since") >= (STILL_S if kind == LIMIT else 0)
        if not due or _at(st, "told") and now - _at(st, "told") < TELL_AGAIN_S:
            return
        st["told"] = round(now)               # before it goes: two asking at once would tell it twice
    text = SAYS[kind] + KEPT
    if not alerts.in_hand(alerts.owner("Traffic has stopped working", text, tag=TAG, kind=household.TROUBLE, packet=_packet(text))):
        with _held() as st:
            st.pop("told", None)


def _packet(text: str) -> dict:
    return packets.make(text, origin="code", sender="traffic", source="the traffic check")


def problem() -> str:
    """For the self-check: what's wrong with it now, or ""."""
    try:
        get()
    except NoKey:
        return SAYS[MISSING]
    return SAYS.get(str(_state().get("wrong") or ""), "")


def due(now: float | None = None) -> bool:
    """Whether it's time to see if the key still works."""
    now, st = time.time() if now is None else now, _state()
    wait = LOOK_AGAIN_S if st.get("wrong") else LOOK_EVERY_S
    return not (0 <= now - max(_at(st, "good"), _at(st, "looked")) < wait)


def looked(now: float | None = None) -> None:
    with _held() as st:
        st["looked"] = round(time.time() if now is None else now)


def fresh() -> None:
    """A new key was saved, or it was taken off: nothing from before is about it."""
    with _held() as st:
        for k in ("wrong", "since", "told", "good", "looked"):
            st.pop(k, None)
    alert_outbox.withdraw(TAG)
