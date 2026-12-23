# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Alerts still on their way to the owner, or to another adult's own email,
so one hiccup never loses one.

An email that has to go is written down here first, then sent, and it's only
crossed off once the mail server has taken it. Until then it's tried again: a
minute later, then less and less often, at least once an hour. Two programs do
that, the assistant's upkeep checks and the separate watch for dead lines, so
it goes on while the assistant itself is down. Whoever is sending one holds it
for a few minutes, so they don't both send it. If one is cut off just as the
server took it, it does go twice, with the same message id, which most mail
apps show once.

"Told" means the mail server took it, or Apple took a push of it (alerts.py
then takes it off here), or it was on the Mac's screen and somebody opened it.
Saved in a list never counts. So with no alert email, an alert waits here too:
it's shown again until it has been on the screen, and once more the next day if
nobody opened it. Turn alert email off, and alerts that were waiting for it do
the same.

One that's sent late says when it's from. A newer alert about the same thing
(its tag) takes the place of one still waiting, and good news takes it off
(withdraw). A security alert is never replaced. An alert is given up after a
week, a reminder after a day, and that's said on the Mac.

Emails that keep failing for a quarter of an hour are said on the Mac's screen
and in the phone's Messages, once, and again when they're getting through. The
self-check says so for as long as it lasts.

One to another adult is kept with who it's for, never the address, which is
looked up as it's sent (alerts.address_of). Once they've no proved address
any more, or aren't an adult here, it's dropped. Taking the place of an older
one about the same thing goes by who it's for too.

It sits with what's only true of this Mac (the "upkeep" folder), which no
backup has: a restored Mac doesn't send last month's alerts.
"""
from __future__ import annotations

import contextlib
import fcntl
import os
import secrets
import time

from assistant import alerts, apns, household, json_state, messages, packets, private_logs
from assistant.vlog import log

EMAIL, MAC = "email", "mac"
AGAIN_S = (60, 60, 120, 300, 600, 1800)       # after each try that failed; from then on, every hour
HOUR_S, DAY_S = 3600, 86400
GOOD_S = 7 * DAY_S                            # an alert this old is given up
MINE_S = 300                                  # how long whoever is sending one has it to themselves
AHEAD_S = 60                                  # a hold this much longer than that was written by a wrong clock
LATE_S = 600                                  # sent this much later, it says when it's from
TELL_AFTER_S = 900                            # failing this long is said on the Mac
PASS_S = 45                                   # a pass starts no more after this
MOST = 200
REFUSED_TRIES = 6                             # one the server has turned down this often is said on the Mac
OFF_S = HOUR_S                                # email off this long, and what was waiting for it goes to the Mac
TAG = "alert-email"


def path():
    return private_logs.HOME / "upkeep" / "outbox.json"


def _state_path():
    return private_logs.HOME / "upkeep" / "outbox-state.json"


@contextlib.contextmanager
def _held():
    folder = private_logs.owner_only(path().parent)
    with open(os.open(folder / "outbox.lock", os.O_RDWR | os.O_CREAT, 0o600), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield path()


def everything() -> list[dict]:
    """What's waiting. json_state.Unreadable if the list can't be read."""
    with _held() as f:
        return json_state.load_list(f)


# ---- writing one down ---------------------------------------------------------------------------------

def _add(entry: dict, tag: str, security: bool, now: float) -> str | None:
    entry = {"id": secrets.token_hex(6), "at": now, "tag": tag, "security": bool(security), "tries": 0, "why": "",
             **entry}
    try:
        with _held() as f:
            items = json_state.load_list(f)
            if tag:
                items = [e for e in items if e.get("tag") != tag or e.get("security") or e.get("to") != entry.get("to")]
            if len(items) >= MOST:
                drop = next((e for e in items if not e.get("security")), items[0])
                items = [e for e in items if e is not drop]
                log("[outbox] too many are waiting, so the oldest was dropped")
            json_state.save_list(f, [*items, entry])
        return entry["id"]
    except (OSError, ValueError, TypeError) as e:
        log(f"[outbox] an alert couldn't be written down ({type(e).__name__})")
        return None


def put(subject: str, body: str, *, tag: str = "", security: bool = False, good_for_s: float = GOOD_S,
        now: float | None = None, to: str = "") -> str | None:
    """Writes an email down, held for whoever is writing it: try_now sends it.
    `to` is another adult's id; the owner's own has none.
    Its id, or None if it couldn't be written down."""
    now = time.time() if now is None else now
    return _add({"way": EMAIL, "subject": subject, "body": body, "stamp": alerts.stamp(now), "until": now + good_for_s,
                 "next": now, "held": now + MINE_S, **({"to": to} if to else {})}, tag, security, now)


def follow(title: str, text: str, *, shown: bool, entry: str | None, tag: str = "", security: bool = False,
           now: float | None = None) -> bool:
    """An alert with no email to carry it: it's shown again until it has been
    on the screen, and once more the next day if nobody opened it."""
    now = time.time() if now is None else now
    return _add({"way": MAC, "title": title, "text": text, "entry": entry, "shown": shown, "until": now + GOOD_S,
                 "next": now + (DAY_S if shown else AGAIN_S[0]), "held": 0}, tag, security, now) is not None


def on_the_mac_too(eid: str, title: str, text: str, *, shown: bool, entry: str | None) -> None:
    """What the Mac's shared screen says of an alert whose email is kept, in case email is turned off meanwhile."""
    with contextlib.suppress(OSError):
        _change(eid, lambda e: e.update(mac={"title": title, "text": text, "shown": shown, "entry": entry}))


def drop(eid: str) -> None:
    """This one has been told another way, so its email needn't go."""
    with contextlib.suppress(OSError):
        _change(eid, lambda _: False)


def withdraw(tag: str, to: str | None = None) -> None:
    """It's over, so what's still waiting about it needn't go: anybody's, or
    only the one `to` them ("" is the owner)."""
    try:
        with _held() as f:
            items = json_state.load_list(f)
            left = [e for e in items if e.get("tag") != tag or e.get("security") or to is not None and (e.get("to") or "") != to]
            if tag and len(left) != len(items):
                json_state.save_list(f, left)
    except OSError as e:
        log(f"[outbox] one that's over couldn't be taken off ({type(e).__name__})")


def again(now: float | None = None) -> None:
    """The email settings were just proved, so what's waiting is tried at the next pass."""
    _went(time.time() if now is None else now)
    with contextlib.suppress(OSError):
        with _held() as f:
            items = json_state.load_list(f)
            for e in items:
                if e.get("way") == EMAIL:
                    e["next"] = 0
            json_state.save_list(f, items)


# ---- how the emails have been going ---------------------------------------------------------------------

def _all_state() -> dict:
    """What's below, and "off": when email alerts were first seen turned off,
    and "refused": when the owner last heard that some were turned down."""
    got = json_state.read(_state_path(), {})
    return got if isinstance(got, dict) else {}


def _state() -> dict:
    """{"since", "why", "told"} while they're failing, or nothing."""
    got = _all_state()
    return {k: got.get(k) for k in ("since", "why", "told")} if isinstance(got.get("since"), (int, float)) else {}


def _save_state(**now) -> None:
    with contextlib.suppress(OSError):
        json_state.write(_state_path(), {k: v for k, v in {**_all_state(), **now}.items() if v is not None})


def _clock(ts: float, now: float) -> str:
    day = "" if now - ts < DAY_S / 2 else "%A at "
    return time.strftime(day + "%-I:%M %p", time.localtime(ts))


def _on_the_screen(title: str, text: str, tag: str = "") -> None:
    """Never by email, and never through alerts.owner: this is about the emails."""
    alerts.on_the_mac(title, text, tag=tag, packet=_packet(text))
    _in_messages(alerts.owners_phone_lines(), title, text, tag)


def _in_messages(lines: list[str], title: str, text: str, tag: str) -> None:
    for line in lines:
        saved = messages.record(line, title, text, tag=tag, packet=_packet(text))
        if line != household.MAC:
            apns.message(line, saved, title, text)


def _packet(text: str) -> dict:
    return packets.make(text, origin="code", sender="alert emails", source="the emails that carry alerts")


def _tell_how_it_goes(now: float) -> None:
    st = _state()
    if not st or st["told"]:
        return
    if not any(e.get("way") == EMAIL for e in everything()):
        _save_state(since=None, why=None)     # what hadn't gone needn't any more, so nobody need hear of it
    elif now - st["since"] >= TELL_AFTER_S:
        _save_state(told=now)                 # first: never twice
        _on_the_screen("Alert emails aren't getting through",
                       f"No alert email has gone since {_clock(st['since'], now)}: "
                       f"{st.get('why') or 'it is not clear why'}. They're kept and tried again until they go. If it "
                       "lasts, open alert email in setup and send a test.", TAG)


def _went(now: float) -> None:
    st = _state()
    if st:
        _save_state(since=None, why=None, told=None)
        if st["told"]:
            text = "Alert emails are going out again. Any that were waiting are on their way."
            _in_messages([household.MAC, *alerts.owners_phone_lines()], "Alert emails are getting through again", text, TAG)


def _whom(entries: list[dict]) -> str:
    """Who these are for, in words for the owner."""
    folk = household.load().people
    names = dict.fromkeys("you" if not e.get("to") else folk[e["to"]].name.split()[0] if e["to"] in folk else "somebody" for e in entries)
    return " and ".join(names)


def _turned_down(why: str, now: float, e: dict) -> None:
    """The server answers, and won't take one however often it's tried. Said once a day at most."""
    if now - float(_all_state().get("refused") or 0) < DAY_S:
        return
    _save_state(refused=now)
    _on_the_screen("An alert email keeps being turned down",
                   f"Your mail service answers, but {why.removeprefix('the mail service ')}. It's kept and tried again. "
                   + (f"It's one to {_whom([e])}, so their address may have changed." if e.get("to") else
                      "The alert itself is in the Mac's alert panel."))


# ---- sending -----------------------------------------------------------------------------------------------

def _words(e: dict, now: float) -> str:
    body = str(e.get("body") or "")
    at = float(e["at"])
    if now - at < LATE_S:
        return body
    when = time.strftime("%A at %-I:%M %p", time.localtime(at))
    return f"(This is from {when}. It couldn't be sent until now.)\n\n{body}"


def _change(eid: str, change) -> None:
    """change(entry) alters it; False from it takes it off."""
    with _held() as f:
        items = json_state.load_list(f)
        left = [e for e in items if e.get("id") != eid or change(e) is not False]
        json_state.save_list(f, left)


def _email(e: dict, now: float) -> tuple[bool, bool | None]:
    """(it was taken, trying the others is worth it, or None: one more will tell)"""
    where = {}
    if e.get("to"):
        house = household.load()
        where = {"to": alerts.address_of(e["to"], house)}
        if not where["to"]:                   # while the household file, or the proved addresses, can't be read, nobody can tell
            keep = bool(house.problem or alerts.addresses_problem())
            _change(e["id"], lambda it: it.update(held=0, next=now + AGAIN_S[0]) or keep)
            return False, True
    got = alerts._send_email(e["subject"], _words(e, now), stamp=e.get("stamp"), **where)
    if got:
        with _held() as f:                    # and whatever else the server wouldn't take goes at the next pass
            left = [it for it in json_state.load_list(f) if it.get("id") != e["id"]]
            json_state.save_list(f, [{**it, "next": 0} if it.get("way") == EMAIL else it for it in left])
        _went(now)
        return True, True
    why, only_this = getattr(got, "why", "the mail service wouldn't take it"), getattr(got, "only_this", False)

    n = int(e.get("tries") or 0) + 1
    _change(e["id"], lambda it: it.update(tries=n, why=why, held=0,
                                          next=now + (AGAIN_S[n - 1] if n <= len(AGAIN_S) else HOUR_S)))
    if e.get("to") and getattr(got, "just_now", False):
        return False, True                    # their mailbox may only be full: the owner's own show whether it's all of them
    if not only_this:
        _save_state(since=_state().get("since") or now, why=why)
    elif n >= REFUSED_TRIES:
        _turned_down(why, now, e)
    return False, None if getattr(got, "just_now", False) else only_this


def try_now(eid: str, now: float | None = None) -> bool:
    """Sends the one just written down. False: it's kept, and tried again."""
    now = time.time() if now is None else now
    try:
        e = next((e for e in everything() if e.get("id") == eid), None)
        return e is not None and _email(e, now)[0]
    except Exception as x:
        log(f"[outbox] an email went wrong this time ({type(x).__name__}); it's tried again")
        return False


def _show(e: dict, now: float) -> None:
    entry = e.get("entry")
    opened = messages.is_read(household.MAC, entry) if entry else False
    if opened:
        _change(e["id"], lambda _: False)
        return
    was = bool(e.get("shown"))
    title = e["title"] + (" (from yesterday)" if was else "")
    shown = alerts.notify(title, e["text"], entry=entry, tag=e.get("tag") or "", security=bool(e.get("security")))

    def then(it: dict):
        if shown and was:
            return False                      # that was the second time
        n = it["tries"] = 0 if shown else int(it.get("tries") or 0) + 1
        it.update(shown=was or shown, held=0,
                  next=now + (DAY_S if shown else AGAIN_S[n - 1] if n <= len(AGAIN_S) else HOUR_S))
        return True
    _change(e["id"], then)


def _due(e: dict, now: float) -> bool:
    # A "next" further off than one ever is was written before the clock was put right.
    nxt, held = float(e.get("next") or 0), float(e.get("held") or 0)
    return (nxt <= now or nxt > now + DAY_S + HOUR_S) and (held <= now or held > now + MINE_S + AHEAD_S)


def _take(ways: set[str], now: float, done: set[str]) -> dict | None:
    """The oldest that's due and that nobody is sending, held for us."""
    with _held() as f:
        items = json_state.load_list(f)
        e = next((e for e in items if e.get("way") in ways and e["id"] not in done and _due(e, now)), None)
        if e is not None:
            e["held"] = now + MINE_S
            json_state.save_list(f, items)
        return dict(e) if e else None


def _put_off(tried: str, now: float) -> None:
    """The mail server isn't taking any, so the rest wait as long as the one that was tried."""
    with _held() as f:
        items = json_state.load_list(f)
        until = next((float(e["next"]) for e in items if e.get("id") == tried), now + AGAIN_S[0])
        for e in items:
            if e.get("way") == EMAIL and _due(e, now):
                e["next"] = until
        json_state.save_list(f, items)


def _to_the_mac(now: float) -> None:
    """Email alerts are off, so what was waiting for one goes to the Mac's
    screen instead: only what that screen may say, and not within the hour, in
    case it's only being changed."""
    off = _all_state().get("off")
    if off is None:
        _save_state(off=now)
    elif now - float(off) >= OFF_S:
        with _held() as f:
            items = json_state.load_list(f)
            moved = [e for e in items if e.get("way") == EMAIL and e.get("mac")]
            for e in moved:
                mac = e.pop("mac")
                e.update(mac, way=MAC, tries=0, held=0, next=now + DAY_S if mac["shown"] else now)
            if moved:
                json_state.save_list(f, items)


def _give_up(now: float) -> None:
    with _held() as f:
        items = json_state.load_list(f)
        old = [e for e in items if float(e.get("until") or 0) <= now and float(e.get("held") or 0) <= now]
        if old:
            json_state.save_list(f, [e for e in items if e not in old])
    n = sum(e.get("way") == EMAIL for e in old)
    if n:
        log(f"[outbox] {n} email(s) given up")
        whom = _whom([e for e in old if e.get("way") == EMAIL])
        what = f"1 email to {whom}, an alert or a reminder," if n == 1 else f"{n} emails to {whom}, alerts or reminders,"
        _on_the_screen(f"Some emails to {whom} never went" if n != 1 else f"An email to {whom} never went",
                       f"{what} couldn't be sent for so long that {'it was' if n == 1 else 'they were'} given up. The "
                       "self-check says what's wrong with alert email.")


def flush(now: float | None = None) -> dict:
    """One pass over what's waiting. {"sent": how many went}. Never raises."""
    now, sent, done, asked_twice = time.time() if now is None else now, 0, set(), False
    began = time.monotonic()
    try:
        if not path().exists() and not _state():
            return {"sent": 0}                # nothing was ever written down here
        _give_up(now)
        ways = {EMAIL, MAC}
        if not alerts.email_chosen():
            ways = {MAC}
            if _state():                      # it's off, so how the emails were going is over too
                _save_state(since=None, why=None, told=None)
            _to_the_mac(now)
        elif _all_state().get("off") is not None:
            _save_state(off=None)
        while time.monotonic() - began < PASS_S:
            # by the clock as it is, not as the pass began: the other program may have taken one since
            e = _take(ways, now + time.monotonic() - began, done)
            if e is None:
                break
            done.add(e["id"])
            if e["way"] == MAC:
                _show(e, now)
                continue
            went, others = _email(e, now)
            sent += went
            if others is None and not asked_twice:
                asked_twice = True            # "not now" may be about that one alone
            elif not others:
                _put_off(e["id"], now)
                ways = {MAC}
        _tell_how_it_goes(now)
    except Exception as x:
        log(f"[outbox] the pass went wrong ({type(x).__name__})")
    return {"sent": sent}


# ---- for the self-check --------------------------------------------------------------------------------------

def problems(now: float | None = None) -> list[str]:
    now = time.time() if now is None else now
    try:
        waiting = [e for e in everything() if e.get("way") == EMAIL and e.get("tries")] if path().exists() else []
    except OSError:
        return ["the list of alerts still to send can't be read, so each one is only tried once"]
    st, n = _state(), len(waiting)
    kept = f"{n} waiting, tried again until they go" if n else "none is waiting now"
    if st:
        return [f"no alert email has gone since {_clock(st['since'], now)} ({st.get('why') or 'not clear why'}); {kept}"]
    return [f"{n} email{'s' if n != 1 else ''} to {_whom(waiting)} couldn't be sent yet ({waiting[-1].get('why')})"] if n else []
