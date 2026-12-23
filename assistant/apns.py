# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pushes: what comes up on the owner's iPhone while its app is closed.

Only with a paid Apple account. The owner makes a key with Apple, and this Mac
talks straight to Apple with it, with no other company in between. The key is
the saved secret "apple-push", and which key and whose it is are in the
settings ("apple_push"). The app's own id is the one tools/build_app.py made it
with. With a free account there's none of this, and nothing waits for it: the
phone rings the reminders it was handed and an email carries the rest
(phone_feed.py, alert_outbox.py).

"Taken" means Apple said yes to that one push. Only then has it been told to
the phone, and an alert Apple didn't take is emailed (alerts.py). Taken isn't
seen: a phone that's off gets only the last one when it's on again. So:

  * a phone counts (can_push) only once Apple has taken a push for it, and
    while every phone on that line does. One in a drawer isn't told for one
    in a pocket
  * the app gives its address only while iOS lets it show notifications, and
    takes it back when they're switched off (phone_feed.py, POST /push)
  * an address Apple says is gone is dropped, and the app gives a new one
  * a security alert is emailed too: whoever has the phone may be the trouble

Apple can read a push, and anybody can read a locked phone lying on a table.
So one says what the Mac's own shared screen may say, and never the words of a
personal reminder, what a job found, or what's in the morning recap.

Apple has two servers. An app put on from Xcode is reached through the test
one, and each phone says which its app is for.

    python -m assistant.apns                    how it stands
    python -m assistant.apns key <the file>     saves the key Apple gave you
    python -m assistant.apns off                takes it off this Mac again
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from assistant import config, credentials, devices, household, json_state, presence, private_logs, secret_shapes, setup_record
from assistant.vlog import log

SECRET, SIGNED = "apple-push", "apple-push-signed"
TEST, LIVE = "api.sandbox.push.apple.com", "api.push.apple.com"
WAIT_S = 10
SIGNED_GOOD_S = 40 * 60                       # Apple wants a new one within the hour, and not one for every push
TROUBLE_S = 600                               # after this, what Apple had against the key is tried again
KEPT_S = 86400                                # how long Apple goes on trying a phone that's off
TITLE_MAX, TEXT_MAX = 80, 300
CARD = "liveactivity"
GONE = ("BadDeviceToken", "DeviceTokenNotForTopic", "Unregistered", "ExpiredToken")
ADDRESS = re.compile(r"(?:[0-9a-f]{2}){16,256}")
KEY_ID = re.compile(r"[A-Z0-9]{10}")
FILE = re.compile(r"AuthKey_([A-Z0-9]{10})(?: ?\(\d+\)|-\d+)?\.p8")
WHERE = "developer.apple.com/account/resources/authkeys/list"
_APP = re.compile(r"[A-Za-z0-9.-]{3,155}")
_FILE_MOST = 10_000
_lock = threading.Lock()


class NoKey(Exception):
    """Why that key isn't kept, in words for the owner."""


@dataclass(frozen=True)
class Taken:
    """What Apple said to one push. Counts as no unless it took it."""
    ok: bool
    why: str = ""
    gone: bool = False                        # nobody is at that address any more
    key: bool = False                         # it's the key that's wrong, so no push goes

    def __bool__(self) -> bool:
        return self.ok


# ---- the key, and whether there's all it takes --------------------------------------------------------

def _app() -> dict:
    """What tools/build_app.py put on a phone last."""
    got = json_state.read(private_logs.HOME / "app.json", {})
    return got if isinstance(got, dict) and got.get("made") else {}


def _ids() -> tuple[str, str]:
    got = config.load()["apple_push"]
    return got["key_id"], got["team_id"]


def chosen() -> bool:
    """The owner gave it a key, whether or not it works this minute."""
    return bool(_ids()[0])


def problem() -> str:
    """Why nothing can be pushed right now, in words, or ""."""
    key_id, team = _ids()
    if not key_id:
        return "Apple's push isn't set up"
    if not KEY_ID.fullmatch(key_id) or not KEY_ID.fullmatch(team):
        return "the settings for Apple's push have an id that doesn't look right"
    app = _app()
    if not _APP.fullmatch(str(app.get("id") or "")):
        return "the app hasn't been put on a phone yet"
    if app.get("free"):
        return "the app on the phone was made with a free Apple account, which can't be pushed to"
    if app.get("team") != team:
        return "the app was made with another Apple account than the push key is from"
    try:
        return "" if credentials.get(SECRET) else "the push key hasn't been saved"
    except (OSError, ValueError) as e:
        return f"the push key can't be used ({type(e).__name__})"


def ready() -> bool:
    return not problem()


def _load(words: str):
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.serialization import load_pem_private_key
    try:
        key = load_pem_private_key(words.encode("ascii"), password=None)
    except Exception:                         # whatever it says may have some of the key in it
        raise NoKey("That file isn't a key from Apple.") from None
    if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
        raise NoKey("That's a key, but not the kind Apple's push uses.")
    return key


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _sign(words: str, key_id: str, team: str, now: float) -> str:
    """The signed note that goes with each push and says it's from this owner (a JWT, with ES256)."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
    said = ".".join(_b64(json.dumps(part, separators=(",", ":")).encode())
                    for part in ({"alg": "ES256", "kid": key_id}, {"iss": team, "iat": int(now)}))
    r, s = decode_dss_signature(_load(words).sign(said.encode(), ec.ECDSA(hashes.SHA256())))
    return f"{said}.{_b64(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"


def _signed(now: float, refused: str = "") -> str:
    """The note, made again only when it's old: Apple turns away a Mac that
    makes one for every push. It's kept in a file because two programs push
    (the assistant, and the watch for dead lines). `refused` is one Apple said
    had run out, so that one isn't used again."""
    key_id, team = _ids()
    words = credentials.get(SECRET)
    whose = hashlib.sha256(f"{key_id}|{team}|{words}".encode()).hexdigest()[:16]
    with _lock, devices.held("push"):
        try:
            was, at, note = (credentials.get(SIGNED).split(" ") + ["", "", ""])[:3]
            if was == whose and note and note != refused and 0 <= now - int(at) < SIGNED_GOOD_S:
                return note
        except (OSError, ValueError):
            pass
        note = _sign(words, key_id, team, now)
        credentials.put(SIGNED, f"{whose} {int(now)} {note}")
        return note


def keep(words: str, key_id: str, team: str) -> None:
    """Saves the owner's key. NoKey if it isn't one."""
    if not KEY_ID.fullmatch(key_id) or not KEY_ID.fullmatch(team):
        raise NoKey("The key's id, or your team's, isn't ten letters and digits.")
    _load(words)
    credentials.put(SECRET, words)
    credentials.forget(SIGNED)
    config.change(apple_push={"key_id": key_id, "team_id": team})
    _said("")
    setup_record.note("key", "Apple push key", "Lets this Mac push to the app on your iPhone. You made it at developer.apple.com, "
                                               "and can take it back there too.")


def forget() -> None:
    config.change(apple_push={"key_id": "", "team_id": ""})
    credentials.forget(SECRET)
    credentials.forget(SIGNED)
    _said("")
    setup_record.gone("key", "Apple push key")


def newest(folder: Path) -> Path | None:
    """The key file Apple gave them last, if there's one in this folder."""
    try:
        there = [(f.stat().st_mtime, f) for f in folder.iterdir() if FILE.fullmatch(f.name) and f.is_file()]
    except OSError:                           # macOS may not let it look in there
        return None
    return max(there)[1] if there else None


def keep_file(file: Path) -> None:
    """Saves the key in this file. Its id is in the file's name, and the team is
    the one the app was made with. NoKey says what's wrong."""
    named = FILE.fullmatch(file.name)
    if not named:
        raise NoKey("Apple names the file AuthKey_, then the key's ten letters and digits, then .p8. Leave its name as it was.")
    app = _app()
    if not app or app.get("free"):
        raise NoKey("Put the app on your phone with your paid Apple account first. The key goes with that one.")
    try:
        with open(file, "rb") as f:
            raw = f.read(_FILE_MOST + 1)
        words = raw.decode("ascii")
    except OSError as e:
        raise NoKey(f"That file can't be opened ({type(e).__name__}).") from None
    except ValueError:
        raise NoKey("That file isn't a key from Apple.") from None
    if len(raw) > _FILE_MOST:
        raise NoKey("That file isn't a key from Apple.")
    keep(words, named.group(1), str(app.get("team") or ""))


def _known(now: float | None = None) -> Taken:
    """Whether Apple knows the key: a push to an address nobody has."""
    got = post("0" * 64, True, {"aps": {"alert": "x"}}, now=now)
    return Taken(True) if got.gone else got


def take_file(file: Path) -> str:
    """keep_file, then a try with Apple. "" if it works, or why not. A key that
    worked isn't lost to one Apple turns down: Apple gives each only once."""
    was = (credentials.get(SECRET), *_ids()) if ready() and not _trouble() else None
    keep_file(file)
    got = _known()
    if got.key and was and was[0] != credentials.get(SECRET):
        keep(*was)
        return f"{got.why}. The one from before is still in use"
    return got.why


# ---- how it has been going ------------------------------------------------------------------------------

def _state_path() -> Path:
    return devices.folder() / "push.json"


def _trouble(lately: float | None = None) -> str:
    """What Apple has against the key, since the last push it took. `lately`:
    only if it said so in the ten minutes before then."""
    got = json_state.read(_state_path(), {})
    if not isinstance(got, dict) or lately is not None and not 0 <= lately - devices.number(got.get("at")) < TROUBLE_S:
        return ""
    return str(got.get("why") or "")


def _said(why: str) -> None:
    if not why and not _trouble():
        return
    try:
        private_logs.owner_only(devices.folder())
        json_state.write(_state_path(), {"why": why, "at": int(time.time())})
    except OSError as e:
        log(f"[push] how it's going couldn't be written down ({type(e).__name__})")


# ---- one push ---------------------------------------------------------------------------------------------

_REASONS = {
    "InvalidProviderToken": "Apple doesn't know the push key, or it was taken back",
    "ExpiredProviderToken": "Apple says what this Mac signs is out of date, so its clock may be wrong",
    "BadEnvironmentKeyIdInToken": "the push key is only for Apple's other server. Make one for Sandbox & Production",
    "TopicDisallowed": "the push key isn't allowed to push to this app",
}


def _client():
    import httpx
    return httpx.Client(http2=True, timeout=WAIT_S, trust_env=False, follow_redirects=False)


def _ask(client, address: str, test: bool, says: bytes, headers: dict) -> tuple[int, str]:
    """(what Apple answered, its reason in one word)"""
    got = client.post(f"https://{TEST if test else LIVE}/3/device/{address}", content=says, headers=headers)
    try:
        reason = got.json().get("reason") if got.status_code != 200 else ""
    except (ValueError, AttributeError):
        reason = ""
    return got.status_code, reason if isinstance(reason, str) and re.fullmatch(r"[A-Za-z]{1,60}", reason) else ""


def post(address: str, test: bool, says: dict, *, kind: str = "alert", priority: int = 10, name: str = "",
         good_for_s: float = KEPT_S, now: float | None = None) -> Taken:
    """One push to one address. `name`: a newer one with the same takes its place. Never raises."""
    now = time.time() if now is None else now
    try:
        why = problem()
        if why:
            return Taken(False, why)
        if not ADDRESS.fullmatch(address or ""):
            return Taken(False, "that isn't an address of Apple's", gone=True)
        headers = {"apns-topic": _app()["id"] + (".push-type.liveactivity" if kind == CARD else ""), "apns-push-type": kind,
                   "apns-priority": str(priority), "apns-expiration": str(int(now + good_for_s))}
        if name:
            headers["apns-collapse-id"] = name[:64]
        body = json.dumps(says, ensure_ascii=False, separators=(",", ":")).encode()
        note = _signed(now)
        with _client() as client:
            status, reason = _ask(client, address, test, body, {**headers, "authorization": f"bearer {note}"})
            if reason == "ExpiredProviderToken":
                status, reason = _ask(client, address, test, body, {**headers, "authorization": f"bearer {_signed(now, note)}"})
    except Exception as e:                    # never what it says: that can have the address or the note in it
        log(f"[push] one didn't go ({type(e).__name__})")
        return Taken(False, "Apple couldn't be reached")
    if status == 200:
        _said("")
        return Taken(True)
    if status == 410 or reason in GONE:       # it looks at the key first, so the key is fine
        _said("")
        return Taken(False, "Apple says the app isn't at that address any more", gone=True)
    log(f"[push] Apple didn't take one ({status} {reason or 'with no reason'})")
    if status == 403 or reason in _REASONS:
        why = _REASONS.get(reason, "Apple turned the push key down")
        _said(why)
        return Taken(False, why, key=True)
    return Taken(False, "Apple didn't take it")


# ---- the phones on a line -----------------------------------------------------------------------------------

def _phones(line: str) -> list[devices.Phone]:
    try:
        return [p for p in devices.every() if p.line == line and devices.standing(p.id)[1]]
    except devices.Damaged:
        return []


def address(phone: devices.Phone) -> dict:
    """{"address", "test", "ok": Apple has taken one for it}, or nothing."""
    got = devices.notes(phone.id).get("push")
    return got if isinstance(got, dict) and ADDRESS.fullmatch(str(got.get("address") or "")) else {}


def can_push(line: str | None) -> bool:
    """Whether something for this line can be left to a push: every phone on it
    takes them, and nothing is wrong with the key. What was wrong may have been
    this Mac's clock, so after a while it's tried again."""
    phones = _phones(line) if line else []
    return bool(phones) and all(address(p).get("ok") is True for p in phones) and ready() and not _trouble(time.time())


def _is(notes: dict, where: str) -> bool:
    got = notes.get("push")
    return isinstance(got, dict) and got.get("address") == where


def dropped(phone: devices.Phone, where: str) -> None:
    """Apple says nobody is there. Unless the app gave another one meanwhile, it's forgotten."""
    devices.alter(phone.id, lambda notes: notes.pop("push", None) if _is(notes, where) else None)


def _took(phone: devices.Phone, where: str) -> None:
    devices.alter(phone.id, lambda notes: notes["push"].update(ok=True) if _is(notes, where) else None)


def _cut(text, most: int) -> str:
    s = " ".join(secret_shapes.redact(str(text or "")).split())
    return s if len(s) <= most else s[:most - 3].rstrip() + "..."


def _to(phone: devices.Phone, says: dict, name: str, now: float | None) -> bool:
    at = address(phone)
    if not at:
        return False
    got = post(at["address"], at.get("test") is not False, says, name=name, now=now)
    if got.gone:
        dropped(phone, at["address"])
    elif got and not at.get("ok"):
        _took(phone, at["address"])
    return bool(got)


def shut(line: str | None) -> bool:
    """Whether the daily check has stopped somebody else's line. Then nothing goes to their phone but a house alarm."""
    from assistant import line_walls_check    # here: it tries what nearly every module lets a line do
    return not line_walls_check.only_items(line) and line_walls_check.closed(line)


def tell(line: str | None, title: str, text: str, about: dict | None = None, *, sound: bool | None = None,
         now: float | None = None, house_alarm: bool = False) -> bool:
    """Pushes this to every phone on the line. True only if Apple took it for
    all of them. `about` is where a tap goes: {"message": id}, {"job": id} or
    {"answer": id}. In quiet hours it makes no sound, nor while the owner is
    known to be on a call or in a Focus (presence.py), unless `sound` says so.
    `house_alarm`: smoke, water and the like, which goes even to a line that's
    shut. Never raises."""
    try:
        phones = _phones(line) if line and ready() else []
        if not phones or not house_alarm and shut(line):
            return False
        aps = {"alert": {"title": _cut(title, TITLE_MAX), "body": _cut(text, TEXT_MAX)}}
        if (not household.is_quiet() and not presence.keep_it_down(line)) if sound is None else sound:
            aps["sound"] = "default"
        name = "-".join(f"{k}-{v}" for k, v in (about or {}).items())
        return all([_to(p, {"aps": aps, **(about or {})}, name, now) for p in phones])
    except Exception as e:
        log(f"[push] a push went wrong ({type(e).__name__})")
        return False


def message(line: str | None, mid: str | None, title: str, text: str, **how) -> bool:
    """tell(), about this entry in the line's Messages."""
    return tell(line, title, text, {"message": mid} if mid else None, **how)


def given(phone: devices.Phone, where: str, test: bool) -> None:
    """The app says where Apple takes a push for it, or "" when iOS won't show
    any. A new address has a push of its own at once: only one Apple has taken
    something for counts."""
    fresh = []

    def change(notes: dict) -> None:
        if not where:
            notes.pop("push", None)
        elif not _is(notes, where) or notes["push"].get("test") is not test or not notes["push"].get("ok"):
            notes["push"] = {"address": where, "test": test, "ok": False}
            fresh.append(True)
    devices.alter(phone.id, change)
    if fresh:
        threading.Thread(target=hello, args=(phone,), name="first-push", daemon=True).start()


def hello(phone: devices.Phone) -> bool:
    """The first push to a phone, which shows that they arrive."""
    try:
        return _to(phone, {"aps": {"alert": {"title": household.assistant_name(),
                                             "body": "Alerts can come up here now, with the app closed too."}}}, "hello", None)
    except Exception as e:
        log(f"[push] the first push to a phone went wrong ({type(e).__name__})")
        return False


# ---- for the self-check, and by hand --------------------------------------------------------------------------

def problems() -> list[str]:
    if not chosen():
        return []
    why = problem() or _trouble()
    if why:
        return [f"nothing can be pushed to the phone, so alerts are emailed: {why}"]
    try:
        waiting = [p for p in devices.every() if devices.standing(p.id)[1] and not address(p).get("ok")]
    except devices.Damaged:
        return []                             # said where the phone's door is (system_check.py)
    return ["a phone can't be pushed to yet, so alerts are emailed: open the app on it, with notifications allowed for it in iOS's "
            "Settings"] if waiting else []


def main(argv: list[str]) -> int:
    """At the Mac, by the owner."""
    if argv in ([], ["status"]):
        why = problem() or _trouble()
        print(f"Pushes to your iPhone: {why or 'on'}.")
        for more in problems() if not why else ():
            print("Needs doing: " + more + ".")
        return 0
    if len(argv) == 2 and argv[0] == "key":
        try:
            why = take_file(Path(argv[1]).expanduser())
        except NoKey as e:
            print(e)
            return 1
        print(f"That one doesn't work yet: {why}." if why else
              "Saved, and Apple knows it. Now open the app on your phone, and the first push comes up on it.")
        return 1 if why else 0
    if argv == ["off"]:
        forget()
        print("It's off, and the key is gone from this Mac. To take it back at Apple too: " + WHERE)
        return 0
    print(__doc__.split("\n\n")[-1])
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
