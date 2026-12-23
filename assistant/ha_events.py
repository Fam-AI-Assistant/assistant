# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The watch on the house: what Home Assistant says by itself, as it happens.

One connection is kept open to it, and only listened to. It's for:

  alarms      A smoke, carbon monoxide, gas or water sensor going off, or the
              house's own alarm. The owner and every other adult here are told every
              way they have, with a sound whatever the hour, and it's said on the
              speaker the owner picked (home_speaker.py). Never on a child's
              phone. Nobody outside the house is told, and it's no replacement
              for a smoke alarm or a monitoring service: a Mac that's off or a
              dead network says nothing. It begins once the owner has answered
              in setup, where they may leave some out. If their answers can't
              be read, they're told rather than not.
  silence     One of those not answering for ten minutes. It's never taken for
              "all clear".
  the lists   Something added, moved or labelled there: they're read again
              (home_assistant.lists_changed), before anything is worked.
  the owner   Where their own phone is and whether they're busy, from the
              sensors they picked (device_picture.py).
  away        Home Assistant not answering for five minutes: the owner hears
              once, and a quiet note says when it's back. A restart is shorter
              than that and says nothing. A sign-in it turned down is told at
              once.

It connects again by itself, a little later each time, up to five minutes. An
alarm that started meanwhile and is still going is told then. Nothing here
works anything in the house, whatever is heard: there's no code for it here.

One alarm is one alert, however long it goes on. The same sensor going off
again within ten minutes of stopping counts as the same one. What's been told
is kept (home/alarms.json), so a restart of the assistant doesn't tell it
twice; one that nothing could take is tried again every minute.
"""
from __future__ import annotations

import asyncio
import contextlib
import copy
import threading
import time
from datetime import datetime

from assistant import (
    alerts, device_picture as picture, heartbeat, home_assistant as ha, home_speaker, house_rules, household, json_state, packets,
    private_logs, protected_devices as pd)
from assistant.vlog import log

SAYS = {"smoke": "says there's smoke", "carbon_monoxide": "says there's carbon monoxide", "gas": "says there's gas",
        "moisture": "says there's water"}
PANEL = "alarm"
TITLES = {"smoke": "Smoke in the house", "carbon_monoxide": "Carbon monoxide in the house", "gas": "Gas in the house",
          "moisture": "Water in the house", PANEL: "The house's alarm is going off"}
NO_WORD = ("", "unavailable", "unknown", "gone")      # it isn't saying anything, which is never "all clear"

ROUND_S, HEAR_S, LOOK_S = 2, 1, 5             # how often it's gone through, how long each listen is, and how often what to listen for is looked at again
SAME_S = 10 * 60                              # going off again this soon is the same alarm
TRY_AGAIN_S, GIVE_UP_S = 60, 24 * 3600
SILENT_S, UNKNOWN_S = 10 * 60, 24 * 3600      # a sensor that only speaks when something happens is "unknown" until then
AWAY_S, ROUND_MOST_S = 5 * 60, 10             # so a Mac that was asleep doesn't count the night
ASK_S, LOST_S = 30, 75                        # quiet this long, it's asked if it's there; and this long, it isn't
AGAIN_S, AGAIN_MOST_S = 5, 300
STUCK_S = 120
SENSORS_TAG, AWAY_TAG = "house-sensors", "house-away"
NEWS = tuple(f"{what}_registry_updated" for what in ("entity", "device", "area", "floor", "label"))
TOO_OLD = "This Home Assistant is too old to say when something happens, so nothing going off there can be told. Updating it fixes that."


def alarms_in(lists: dict, known: dict | None = None) -> dict[str, tuple[str, str]]:
    """{which: (its name, what it warns of)}: everything here that could go off.
    `known` is what was watched before: one that says less about itself just
    now is still what it was. A group is left to what's in it."""
    things = lists.get("things") if isinstance(lists.get("things"), dict) else {}
    out = {}
    for eid, t in things.items():
        if t.get("disabled") or not pd.ID.fullmatch(eid):
            continue
        what = PANEL if eid.startswith("alarm_control_panel.") else str(t.get("kind") or "") if eid.startswith("binary_sensor.") else ""
        if not what and eid.startswith("binary_sensor.") and (was := (known or {}).get(eid)):
            what = was[1]
        if what == PANEL or what in SAYS:
            out[eid] = str(t.get("name") or "a sensor"), what
    return {eid: had for eid, had in out.items() if not (within := things[eid].get("members")) or not set(within) <= set(out)}


def _cant_read(rules: house_rules.Rules) -> bool:
    """Their answers are there and can't be made out, or the whole household file can't. Then they're told, rather than not."""
    return rules.damaged or bool(household.load().problem)


def watched(rules: house_rules.Rules, lists: dict, known: dict | None = None) -> dict[str, tuple[str, str]]:
    """Those the owner is told about. All of them when their answers can't be read."""
    if _cant_read(rules):
        return alarms_in(lists, known)
    if not rules.alarms or not rules.alarms["on"]:
        return {}
    return {eid: had for eid, had in alarms_in(lists, known).items() if eid not in rules.alarms.get("left", [])}


def unanswered() -> bool:
    """Whether there's something here that could go off, and the owner hasn't said if they want to hear."""
    rules = house_rules.read()
    return ha.state() != ha.OFF and rules.alarms is None and not _cant_read(rules) and bool(alarms_in(ha.saved_lists()))


def _goes_off(eid: str, state: str) -> bool:
    return state == ("triggered" if eid.startswith("alarm_control_panel.") else "on")


def _clock(at: float, now: float) -> str:
    return f"{datetime.fromtimestamp(at):{'%-I:%M %p' if now - at < 12 * 3600 else '%A at %-I:%M %p'}}"


def _and(names: list[str]) -> str:
    return " and ".join(x for x in (", ".join(names[:-1]), *names[-1:]) if x)


# ---- what's kept -------------------------------------------------------------------------------------------------

def _file(name: str):
    return private_logs.HOME / "home" / f"{name}.json"


_unsaved: dict = {}      # {file: what should be in it}, while it can't be saved: a full disk must not tell the same thing every two seconds


def _kept(name: str) -> dict:
    if (file := _file(name)) in _unsaved:
        return copy.deepcopy(_unsaved[file])
    got = json_state.read(file, {})
    return got if isinstance(got, dict) else {}


def _rows(got) -> dict:
    return {k: v for k, v in got.items() if isinstance(v, dict)} if isinstance(got, dict) else {}


def _keep(name: str, what: dict) -> None:
    file = _file(name)
    try:
        if what:
            json_state.write(file, what)
        else:
            file.unlink(missing_ok=True)
        _unsaved.pop(file, None)
    except OSError as e:
        if file not in _unsaved:
            log(f"[house] what was told about the house wasn't saved ({type(e).__name__})")
        _unsaved[file] = copy.deepcopy(what)


def trouble(now: float | None = None) -> str:
    """For the self-check: since when Home Assistant hasn't answered, in words, or "". Only once that's been told."""
    now, kept = time.time() if now is None else now, _kept("away")
    why, since = kept.get("told"), kept.get("since")
    if ha.state() != ha.READY or not isinstance(why, str) or not isinstance(since, (int, float)):
        return ""
    if why != "away":
        return why.rstrip(".")
    return f"Home Assistant hasn't answered since {_clock(since, now)}, so nothing in the house can be worked or heard from"


# ---- listening -------------------------------------------------------------------------------------------------

class Watch:
    """main starts it, like the other loops. A thread listens, and once() goes through what it heard."""

    def __init__(self, every_s: float = ROUND_S):
        self.every_s = every_s
        self._stop, self._over = asyncio.Event(), threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self.lost_at = 0.0                    # when it was last lost, if it ever was
        self.linked, self.linked_at, self.why = False, 0.0, ""      # why: what the owner is told is wrong, when it isn't just silence
        self.states: dict[str, tuple[str, float]] = {}
        self.happened: list[tuple[str, str, float, bool]] = []      # (which, how it is now, since when, it's how it was found)
        self.turned = time.monotonic()        # when the thread last went round
        self.since = 0.0                      # when it stopped answering, or this program started
        self.awake = 0.0                      # how much of that this Mac was awake for
        self.last = 0.0
        self.known: dict = _rows_of_names(_kept("alarms").get("known"))
        self.tried = 0.0

    def stop(self) -> None:
        self._stop.set()
        self._over.set()

    async def run(self) -> None:
        beaten = 0.0
        while not self._stop.is_set():
            try:
                self._listening()
                await asyncio.to_thread(self.once)
                now = time.monotonic()
                if now - self.turned < STUCK_S and now - beaten >= heartbeat.RUNNERS[heartbeat.HOUSE][1]:
                    await asyncio.to_thread(heartbeat.beat, heartbeat.HOUSE)
                    beaten = now
            except Exception as e:
                log(f"[house] the watch on the house went wrong this time ({type(e).__name__})")
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._stop.wait(), self.every_s)

    def _listening(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._listen, daemon=True, name="house-watch")
            self._thread.start()

    def _to_hear(self) -> tuple:
        """What to listen to, and for what: when any of it changes, it connects again."""
        rules, signed = house_rules.read(), ha.signed_in()
        return ((signed.address, signed.fingerprint, signed.client) if signed else None,
                frozenset(watched(rules, ha.saved_lists(), self.known)), tuple(sorted(rules.you.items())))

    def _listen(self) -> None:
        wait = 0.0
        while not self._over.is_set():
            self.turned, changed = time.monotonic(), False
            if ha.state() != ha.READY:
                self._lost()
                wait = 0.0
                self._over.wait(ROUND_S)
                continue
            heard_from = False
            try:
                with ha.standing() as wire:
                    for _ in self._hear(wire):
                        heard_from = True
                changed = True                # it was left on purpose, to listen for something else
            except ha.Trouble as e:
                self.why = "" if isinstance(e, ha.Away) else str(e)
            except Exception as e:
                self.why = ""
                log(f"[house] listening to Home Assistant went wrong ({type(e).__name__})")
            if changed:
                picture.forget()
                continue
            self._lost()
            wait = AGAIN_S if heard_from else min(AGAIN_MOST_S, wait * 2 or AGAIN_S)
            self._rest(wait)

    def _rest(self, seconds: float) -> None:
        """Less if somebody else gets through to it meanwhile."""
        until, away = time.monotonic() + seconds, ha.away_since()
        while not self._over.is_set() and (now := time.monotonic()) < until:
            self.turned = now
            if away and not ha.away_since() or ha.state() != ha.READY:
                return
            self._over.wait(min(1, until - now))

    def _lost(self) -> None:
        picture.forget()
        with self._lock:
            if self.linked:
                self.lost_at = time.time()
            self.linked = False
            self.states = {}

    def _hear(self, wire):
        """Says each time it's gone round, once it's really connected. Ends when there's something else to listen for."""
        hearing = self._to_hear()
        _where, alarms, you = hearing
        news = {n for what in NEWS if (n := wire.listen_for("subscribe_events", event_type=what))}      # an older one, or one that won't, is read every 15 minutes
        which: dict[str, list[str]] = {}
        for what, eid in you:
            which.setdefault(eid, []).append(what)
        how = 0
        if alarms or which:                   # asked about nothing, it would tell everything
            how = wire.listen_for("subscribe_entities", entity_ids=sorted({*alarms, *which}))
            if not how:
                raise ha.Trouble(TOO_OLD)
        began = quiet = looked = time.monotonic()
        asked, first = False, True
        if not how:
            self._linked({})
            first = False
        while not self._over.is_set():
            got = wire.next(HEAR_S)
            now = self.turned = time.monotonic()
            if got is not None:
                quiet, asked = now, False
            elif now - quiet > LOST_S:
                raise ha._Lost("it went quiet")
            elif now - quiet > ASK_S and not asked:
                wire.still_there()
                asked = True
            if got and got.get("type") == "event" and isinstance(got.get("event"), dict):
                if got.get("id") in news:
                    ha.lists_changed()
                elif how and got.get("id") == how:
                    self._said(got["event"], alarms, which, first)
                    first = False
            if first and now - began > LOST_S:
                raise ha._Lost("it never said how things are")
            if not first:
                yield
            if now - looked > LOOK_S:
                looked = now
                if ha.state() != ha.READY or self._to_hear() != hearing:
                    return

    def _linked(self, states: dict) -> None:
        with self._lock:
            if not self.linked:
                self.linked, self.linked_at = True, time.time()
            self.why = ""
            self.states = states

    def _said(self, event: dict, alarms: frozenset, which: dict, first: bool) -> None:
        """One thing it said about how things are: all of them ("a"), what changed ("c"), what's gone ("r")."""
        now = time.time()
        new, new_states = [], {}

        def time_of(x) -> float:
            return min(float(x), now) if isinstance(x, (int, float)) and x > 0 else now
        rows = [(eid, about) for eid, about in _rows(event.get("a")).items()]
        rows += [(eid, about.get("+")) for eid, about in _rows(event.get("c")).items()]
        rows += [(eid, {"s": "gone"}) for eid in event.get("r") or () if isinstance(eid, str)]
        for eid, about in rows:
            if not isinstance(about, dict):
                continue
            state = str(about["s"]) if about.get("s") is not None else None
            since = time_of(about.get("lc", about.get("lu")))
            for what in which.get(eid, ()):
                picture.heard(what, "unavailable" if state == "gone" else state, time_of(about.get("lu", about.get("lc"))))
            if eid in alarms and state is not None:
                new_states[eid] = state, since
                new.append((eid, state, since, first))
        if first:
            self._linked(new_states)
        with self._lock:
            self.states.update(new_states)
            self.happened = (self.happened + new)[-5000:]

    # ---- telling ------------------------------------------------------------------------------------------------

    def once(self, now: float | None = None) -> None:
        now = time.time() if now is None else now
        with self._lock:
            linked, linked_at, states, happened = self.linked, self.linked_at, dict(self.states), self.happened
            briefly = bool(self.lost_at) and 0 <= linked_at - self.lost_at < SAME_S
            self.happened = []
        if ha.state() == ha.OFF:
            self.since = self.awake = self.last = 0.0
            return
        for name in ("alarms", "away"):
            if _file(name) in _unsaved:
                _keep(name, _kept(name))
        rules = house_rules.read()
        kept = _kept("alarms")
        watching = watched(rules, ha.saved_lists(), self.known)
        st = {"going": _rows(kept.get("going")), "silent": _rows(kept.get("silent")), "known": _rows_of_names(kept.get("known"))}
        before = _copy(st)
        due = self._gone_off(st, happened, watching, briefly, now)
        if st != before:
            _keep("alarms", _filled(st))      # first, so one that's cut off partway is told at the next start
            before = _copy(st)
        if due:
            self._tell(st, due, now)
        self._silent(st, states, watching, linked, linked_at, now)
        if st != before:
            _keep("alarms", _filled(st))
        self.known = st["known"]
        self._away(linked, bool(watching), now)

    @staticmethod
    def _gone_off(st: dict, happened: list, watching: dict, briefly: bool, now: float) -> list[str]:
        """Keeps which ones are going. Those to tell now. One found still going
        is the same alarm if it began when that one did, or it was only out of
        hearing briefly: Home Assistant restarting says everything began just now."""
        going = st["going"]
        for eid, state, since, found in happened:
            if eid not in watching:
                continue
            had = going.get(eid)
            if _goes_off(eid, state):
                same = had and (now - had["off"] < SAME_S if had.get("off") else not found or briefly or since <= had.get("as_of", had["at"]) + SAME_S)
                if same:
                    had.pop("off", None)
                    if since > had["at"] + SAME_S:
                        had["as_of"] = since  # when it says it began, from now on
                else:
                    going[eid] = {"at": since, "name": watching[eid][0], "what": watching[eid][1]}
            elif state not in NO_WORD and had and not had.get("off"):
                had["off"] = now
        for eid, had in list(going.items()):
            over = had.get("off") and now - had["off"] >= SAME_S if had.get("told") else had.get("tried") and now - had["at"] > GIVE_UP_S
            if over or eid not in watching:
                del going[eid]
        return [eid for eid, had in going.items() if not had.get("told") and not 0 <= now - had.get("tried", 0) < TRY_AGAIN_S]

    @staticmethod
    def _tell(st: dict, due: list[str], now: float) -> None:
        going = st["going"]
        aloud = [eid for eid in due if not going[eid].get("said") and not going[eid].get("off")]
        for eid in due:
            going[eid]["tried"] = now
            going[eid]["said"] = True         # before it's said: twice would sound like two alarms
        _keep("alarms", _filled(st))
        if aloud and home_speaker.called():   # by itself: an email can take a while
            said = "Listen, please. " + " ".join(_sentence(going[eid]) for eid in aloud)
            threading.Thread(target=home_speaker.alarm, args=(said,), daemon=True, name="house-speaker").start()
        text = " ".join(_sentence(going[eid], now) for eid in due)
        text += _who_hears()
        whats = {going[eid]["what"] for eid in due}
        title = TITLES[whats.pop()] if len(whats) == 1 else "Alarms in the house"
        if alerts.in_hand(alerts.owner(title, text, security=True, loud=True, kind=household.ALARM, packet=_packet(text))):
            for eid in due:
                going[eid]["told"] = now

    @staticmethod
    def _silent(st: dict, states: dict, watching: dict, linked: bool, linked_at: float, now: float) -> None:
        """One that isn't answering, while Home Assistant is."""
        silent, known = st["silent"], st["known"]
        names = {name for name, _ in watching.values()}
        for eid in [e for e in silent if e not in watching and e not in known]:
            del silent[eid]
        if not linked:
            return
        things = ha.saved_lists().get("things") or {}
        rules = house_rules.read()
        left, off = (rules.alarms or {}).get("left", []), not _cant_read(rules) and not (rules.alarms and rules.alarms["on"])
        for eid in [e for e in known if e not in watching]:
            here = things.get(eid)
            if not things or here and not here.get("disabled") or eid in left or off or known[eid][0] in names:
                known.pop(eid)                # they left it out, or it was only given another number in there
                silent.pop(eid, None)
        for eid, (name, what) in watching.items():
            known[eid] = [name, what]
        for eid, (name, _what) in known.items():
            state, since = states.get(eid, ("gone", now))
            if state not in NO_WORD:
                if not (had := silent.get(eid)) or not had.get("told"):
                    silent.pop(eid, None)
                else:
                    had["back"] = True
                continue
            how = "unknown" if state == "unknown" else "gone"
            had = silent.setdefault(eid, {"since": since})
            if had.get("how", how) != how:    # a day of "unknown" isn't ten minutes of not answering
                had["since"] = since
            had.pop("back", None)
            had["name"], had["how"] = name, how
        due = [eid for eid, had in silent.items() if not had.get("told") and not had.get("back") and not 0 <= now - had.get("tried", 0) < TRY_AGAIN_S
               and (now - had["since"] >= UNKNOWN_S if had["how"] == "unknown" else now - max(had["since"], linked_at) >= SILENT_S)]
        if due:
            for eid in due:
                silent[eid]["tried"] = now
            out = [had["name"] for had in silent.values() if not had.get("back") and (had.get("told") or had.get("tried") == now)]
            text = (f"{_and(sorted(out))} {'has' if len(out) == 1 else 'have'} stopped answering Home Assistant, so "
                    f"{'it' if len(out) == 1 else 'they'} can't say if something is wrong. A battery is the usual reason.")
            if alerts.in_hand(alerts.owner("A sensor isn't answering" if len(out) == 1 else "Some sensors aren't answering", text, tag=SENSORS_TAG,
                                           kind=household.TROUBLE, packet=_packet(text))):
                for eid in due:
                    silent[eid]["told"] = now
        for eid in [e for e, had in silent.items() if had.get("told") and e not in watching]:
            known.pop(eid, None)              # it isn't in Home Assistant any more: that's been told, and once is enough
            silent.pop(eid)
        if silent and all(had.get("back") for had in silent.values()):
            text = f"{_and(sorted(had['name'] for had in silent.values()))} {'is' if len(silent) == 1 else 'are'} answering again."
            alerts.settled("The sensors are answering again", text, tag=SENSORS_TAG, packet=_packet(text))
            silent.clear()

    def _away(self, linked: bool, alarms: bool, now: float) -> None:
        kept = _kept("away")
        if linked:
            if kept.get("told"):
                text = "Home Assistant is answering again, so the house can be worked from here."
                alerts.settled("Home Assistant is answering again", text, tag=AWAY_TAG, packet=_packet(text))
            if kept:
                _keep("away", {})
            self.since = self.awake = self.last = 0.0
            return
        self.awake += min(max(0, now - self.last), ROUND_MOST_S) if self.last else 0
        self.last = now
        self.since = self.since or now
        if not isinstance(kept.get("since"), (int, float)):
            kept = {"since": self.since}
        sign_in = ha.state() == ha.NEEDS_SIGN_IN
        why = ha.SIGN_IN if sign_in else self.why
        if not sign_in and self.awake < AWAY_S or kept.get("told") == (why or "away") or kept.get("told") and not why \
                or 0 <= now - kept.get("tried", 0) < TRY_AGAIN_S:
            return
        text = why or f"Home Assistant hasn't answered since {_clock(kept['since'], now)}. The assistant keeps trying by itself."
        if why != TOO_OLD:
            text += " Until then nothing in the house can be worked or looked at from here, and what's asked for meanwhile isn't done later."
            text += " Nothing going off there can be told either." if alarms else ""
        kept["tried"] = now
        if alerts.in_hand(alerts.owner("Home Assistant needs you" if why else "Home Assistant isn't answering", text, tag=AWAY_TAG,
                                       kind=household.TROUBLE, packet=_packet(text))):
            kept["told"] = why or "away"
        _keep("away", kept)


def _who_hears() -> str:
    """Who an alarm goes to, said to all of them: nobody should think somebody else, or anybody outside, was told when they weren't."""
    adults, boss = household.hears(household.load(), household.ALARM), household.owner()
    told, left = [], []
    for p in adults:
        (told if alerts.reachable(p.id) else left).append(p.name.split()[0])
    said = f" It's going to {_and([boss.name.split()[0], *told])}, and nobody else has been told." if told and boss else " Nobody else has been told."
    return said + (f" {_and(left)} may not hear it: they've no phone or email here that this can reach by itself. Please tell them."
                   if left else "")


def _sentence(had: dict, now: float | None = None) -> str:
    """"Kitchen smoke says there's smoke, since 2:14 AM." Aloud, without when."""
    name = had["name"]
    said = f"the house's alarm, {name}, is going off" if had["what"] == PANEL else f"{name} {SAYS[had['what']]}"
    when = f", since {_clock(had['at'], now)}" if now is not None else ""
    return f"{said[0].upper()}{said[1:]}{when}{'. It has stopped since' if had.get('off') else ''}."


def _packet(text: str) -> dict:
    return packets.make(text, origin="code", sender="the watch on the house", source="Home Assistant")


def _rows_of_names(got) -> dict:
    return {k: list(v) for k, v in got.items() if isinstance(v, list) and len(v) == 2 and all(isinstance(x, str) for x in v)} \
        if isinstance(got, dict) else {}


def _filled(st: dict) -> dict:
    return {k: v for k, v in st.items() if v}


def _copy(st: dict) -> dict:
    return {k: {e: dict(v) if isinstance(v, dict) else list(v) for e, v in rows.items()} for k, rows in st.items()}
