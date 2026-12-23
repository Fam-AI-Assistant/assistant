# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The wake name: "Hey" and the assistant's own name, for talking to it hands-free.

Two things on the phone decide together (wakes):

  the listener    a small model made for this one name (tools/wake_name). It
                  hears everything and says how sure it is. By itself it either
                  misses too much, or wakes to names that sound like it
  the second      Apple's own speech recognition, on the phone, writes down the
  check           two seconds before that. If the name is in there, the
                  listener needn't be very sure. If it's another name that
                  begins the same ("Hey Martha" for Myrtle), it doesn't wake.
                  If it's neither, which is mostly a TV talking over it, the
                  listener has to be surer

It can't be left to the second check alone: it wrote the name down only about
half the time it was said, three times in four in a quiet room. Apple's also
spells a name its own way ("Murtle" for Myrtle), so close() goes by how a word
sounds. It has to be the same sounds, not nearly the same: that's what tells
Merle from Myrtle. How all of this was measured is in tools/wake_name/README.md.
The phone's app does the same in Swift; tests/test_wake_name.py has the pairs
both are held to.

Also here: what's worth knowing about a name before it's settled on (advice),
and the listener that was made, in the assistant's own folder:

  wake/listener-*.onnx   the model, with the start of its checksum in its name
  wake/listener.json     {"name", "sha256", "made", "heard", "false_an_hour",
                         "on"}: which model it is and whose, how it did in its
                         makers' own test, and whether the owner wants it

    python -m assistant.wake_name            how it stands
    python -m assistant.wake_name NAME       what's worth knowing about that name
"""
from __future__ import annotations

import re
import sys
import time
import unicodedata
from pathlib import Path
from typing import Iterable

from assistant import config, downloads, household, json_state, private_logs

HEY = "hey"
HEYS = ("hey", "hay", "a", "hi", "he")          # how a "hey" gets written down
# How sure the listener has to be, from 0 to 1.
LOOSE = 0.3                                   # when the second check heard the name
SURE = 0.6                                    # when it heard neither the name nor one like it
ALONE = 0.8                                   # when there's no second check to ask
LISTENS_S = 2.0                               # how much the second check hears, up to a moment after the listener fired
AFTER_S = 0.24
# How many of its makers' own test clips it has to catch, at the usual 0.5. "Hey Myrtle", which did well enough with
# the second check, caught 88. One name's worth of evidence, so it's a guide.
HEARD_LEAST = 0.80
APP_PART = "ios/AssistantApp/WakeWord.swift"  # the app's half. Until it's here, there's nothing a listener could do


def app_here() -> bool:
    """Whether this version's iPhone app can listen for a name."""
    return (config.REPO / APP_PART).is_file()


def phrase(name: str) -> str:
    """What's said to wake it: "hey juniper"."""
    return " ".join([HEY, *words(name)])


# ---- whether it was the name ------------------------------------------------------------------------

def words(text: str) -> list[str]:
    """Its words, in plain small letters: no accents, no marks, and "O'Neil" as one word."""
    plain = unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()
    return re.findall(r"[a-z]+", re.sub(r"['\u2019.]", "", plain))


# Spellings that sound the same, one after the other. What's left stands for a sound, in capitals.
_SOUNDS = tuple((re.compile(a), b) for a, b in (
    (r"^(?:kn|gn|pn)", "n"), (r"^wr", "r"), (r"^ps", "s"), (r"^x", "s"), (r"^wh", "w"), (r"mb$", "m"),
    (r"tch|sch|sh|ch|dg|j|g(?=[eiy])", "J"), (r"ph", "F"), (r"gh", ""), (r"th", "0"), (r"c(?=[eiy])", "S"), (r"x", "KS"),
    (r"[ckqg]", "K"), (r"[sz]", "S"), (r"[fv]", "F"), (r"[bp]", "P"), (r"[dt]", "T"), (r"^h", "H"), (r"h", ""),
    (r"^y", "Y"), (r"w(?![aeiouy])", ""), (r"^[aeiouy]+", "A"), (r"[aeiouy]", "")))


def sounds(word: str) -> str:
    """The word by its sounds, vowels left out but for one it starts with: "myrtle" and "murdle" are both MRTL."""
    for looks, sound in _SOUNDS:
        word = looks.sub(sound, word)
    return re.sub(r"(.)\1+", r"\1", word.upper())


def _apart(a: str, b: str) -> int:
    """How many letters would have to change to make one the other."""
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        last, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            last, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, last + (x != y))
    return row[-1]


def same(heard: str, name: str) -> bool:
    """Whether these two, each in plain letters with nothing between, could be the same name written down twice."""
    if heard == name:
        return True
    key = sounds(name)
    if sounds(heard) != key:
        return False
    # Few sounds say little ("Mia", "me" and "my" are all M), so the letters have to be nearer then.
    heard, name = heard.replace("x", "ks"), name.replace("x", "ks")
    return _apart(heard, name) <= (max(len(heard), len(name)) // 2 if len(key) > 2 else 1)


def close(heard: str, name: str) -> bool:
    """The second check: whether the name is anywhere in what was heard, by its
    sound. A recognizer may run words together or split one, so neighbours are
    tried as one word too."""
    said, wanted = words(heard), words(name)
    if not wanted:
        return False
    one = "".join(wanted)
    return any(same("".join(said[i:i + n]), one) for n in range(1, len(wanted) + 2) for i in range(len(said) - n + 1))


def another(heard: str, name: str) -> bool:
    """Whether what was heard is "hey" and another name that begins the same, by its first two sounds."""
    said, wanted = words(heard), words(name)
    if not wanted or close(heard, name):
        return False
    begins = sounds("".join(wanted))[:2]
    return any(a in HEYS and sounds(b)[:2] == begins for a, b in zip(said, said[1:]))


def wakes(sure: float, heard: str | None, name: str) -> bool:
    """Whether to wake: how sure the listener is, and what the second check wrote down (None: it couldn't be asked)."""
    if heard is None:
        return sure >= ALONE
    if close(heard, name):
        return sure >= LOOSE
    return sure >= SURE and not another(heard, name)


# ---- a name, before it's settled on --------------------------------------------------------------------

# Said to something else in the room, or so often that it would be heard all day.
TAKEN = {"siri": "Siri", "alexa": "Alexa", "google": "Google", "cortana": "Cortana", "bixby": "Bixby", "echo": "Alexa"}
EVERYDAY = frozenset("""
    baby boy buddy bud car cat check computer cool dad daddy darling day dear dog doc door everybody everyone friend girl
    good guys hello help here hey hi home honey house jack kid kids kitchen lady light lights listen look love man mama
    may mom mommy mister money music name nana no now okay one papa pal phone play please pop sis sir son stop sugar
    sweetie sweetheart team thanks that there this time today tv wait what yes you your
""".split())


def syllables(word: str) -> int:
    """About how many: runs of vowels, without a silent e at the end."""
    return max(1, len(re.findall(r"[aeiouy]+", re.sub(r"(?<=[^aeiouyl])e$", "", word))))


def advice(name: str, others: Iterable[str] = ()) -> list[str]:
    """Why this could be a poor name to wake it with, a sentence each. Nothing,
    if there's no reason. `others`: what the people at home are called. It
    never says who, since the assistant may be reading what setup shows."""
    said = words(name)
    if not said or any(ch.isdigit() for ch in name):
        return ["It needs to be a name made of letters, or nothing can be made to listen for it."]
    one, out = "".join(said), []
    if one in TAKEN:
        out.append(f"{TAKEN[one]} answers to that already.")
    elif len(said) == 1 and one in EVERYDAY:
        out.append("It's a word people say all day, so it would wake when nobody meant it.")
    if sum(syllables(w) for w in said) < 2 or len(one) < 4:
        out.append("It's short, so there's little to know it by. Two or three syllables are safer.")
    if any(close(other, name) or _near(one, w) for other in others for w in words(other)):
        out.append("It sounds like somebody at home, so calling them could wake it.")
    return out


def _near(name: str, other: str) -> bool:
    """Close enough to be taken for each other across a room: one sound apart, or none."""
    a, b = sounds(name), sounds(other)
    return min(len(a), len(b)) > 2 and _apart(a, b) < 2


# ---- the listener that was made ---------------------------------------------------------------------------

def folder() -> Path:
    return private_logs.HOME / "wake"


def listener() -> Path:
    """The model the record is about."""
    return folder() / f"listener-{str(record().get('sha256') or 'none')[:12]}.onnx"


def record() -> dict:
    got = json_state.read(folder() / "listener.json", {})
    return got if isinstance(got, dict) else {}


def keep(model: Path, name: str, heard: float, false_an_hour: float) -> dict:
    """Puts a listener that was just made in its place. The record says which one counts, so until that's written
    it's the one before, whatever happens; that one goes only then."""
    private_logs.owner_only(folder())
    got = {"name": name, "sha256": downloads.sha256(model), "made": round(time.time()), "heard": round(float(heard), 3),
           "false_an_hour": round(float(false_an_hour), 2), "on": True}
    model.chmod(0o600)
    model.replace(folder() / f"listener-{got['sha256'][:12]}.onnx")
    json_state.write(folder() / "listener.json", got)
    for old in set(folder().glob("listener-*.onnx")) - {listener()}:
        old.unlink(missing_ok=True)
    return got


def turn(on: bool) -> None:
    """Whether the owner wants the one that was made. Off, the app gets none the next time it's put on the phone."""
    if record():
        json_state.write(folder() / "listener.json", {**record(), "on": on})


def on() -> bool:
    return record().get("on") is True


def unsure(name: str) -> bool:
    """Whether one was made for this very name, and it isn't heard surely enough."""
    got = record()
    heard = got.get("heard")
    return bool(got) and words(str(got.get("name") or "")) == words(name) and not (isinstance(heard, (int, float)) and heard >= HEARD_LEAST)


def why_not(name: str = "") -> str:
    """What stands in the way of waking to this name (the assistant's own, if
    none is given), or "" if nothing does."""
    name, got = name or household.assistant_name(), record()
    if not got or not listener().is_file():
        return "nothing has been made to listen for it yet"
    if words(str(got.get("name") or "")) != words(name):
        return f"what was made listens for {got.get('name')}, and the name is {name} now"
    if downloads.sha256(listener()) != got.get("sha256"):
        return "its file isn't the one that was made, so it has to be made again"
    if unsure(name):
        return "that name isn't heard surely enough. Another one may be"
    return ""


def for_the_app() -> Path | None:
    """The listener to put in the phone's app, or None if there's none it should have."""
    return listener() if on() and not why_not() else None


def how_it_did() -> str:
    """In words for the owner. Its makers' own test is kinder than a kitchen, so it says whose test it was."""
    got = record()
    return (f"In its makers' own test it caught {round(100 * got.get('heard', 0))} in 100 of the times \u201cHey {got.get('name')}\u201d "
            "was said. Your own rooms are the real test.")


def main(argv: list[str]) -> int:
    if argv and argv[0].startswith("-"):
        print(__doc__.split("\n\n")[-1])
        return 2
    if argv:
        home = household.load()
        others = [] if home.problem else [c for p in home.people.values() for c in p.called]
        print("\n".join(advice(" ".join(argv), others)) or "Nothing against it.")
        return 0
    why = why_not()
    print(f"Not ready: {why}." if why else f"{'Ready to go in' if on() else 'Made, but turned off, so it stays out of'} the phone's app. "
          f"{how_it_did()}")
    return 1 if why else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
