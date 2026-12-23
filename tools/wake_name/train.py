# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Makes the small model that listens for "Hey" and the assistant's own name.

  .venv/bin/python tools/wake_name/train.py          make it
  .venv/bin/python tools/wake_name/train.py check    what it needs that isn't here yet; makes nothing

Setup's wake name step runs this too, and the card beside the orb shows how
far it is (assistant/install_steps.py). It goes on from where it stopped, but
for the learning, which is all or nothing. What it does, each in the assistant's own folder and nowhere else:

  1. Brings the tools: LiveKit WakeWord and what it needs, each package at the
     version and checksum in requirements.txt here, in a Python of its own.
  2. Has LiveKit's voices say the phrase, phrases that sound like it, and
     everyday sentences. That's the only thing that leaves this Mac: the
     phrase, with the owner's own LiveKit key.
  3. Trains the model on this Mac, for an hour or more, and keeps the Mac
     awake meanwhile.
  4. Tries it on voices it never heard, and keeps it with how it did
     (assistant/wake_name.py).

Then the tools and the noise it learned against, about 13 GB, are deleted. The
voices are kept, so making the same name again costs nothing.
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import shutil
import signal
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from assistant import credentials, downloads, household, install_steps, json_state, private_logs, setup_record, wake_name  # noqa: E402

HERE = Path(__file__).resolve().parent
TOOLS, VOICES, LEARNING, TRYING = install_steps.WAKE_STEPS
KEYS = {"LIVEKIT_URL": "livekit-url", "LIVEKIT_API_KEY": "livekit-key", "LIVEKIT_API_SECRET": "livekit-secret"}
# Two of the tools tell their makers they're being used, unless they're told not to: Microsoft's ONNX Runtime, and Hugging Face's downloads.
QUIET = {"ORT_DISABLE_TELEMETRY": "1", "HF_HUB_DISABLE_TELEMETRY": "1"}
ROOM_GB = 16                                  # the tools, the noise and the voices, and what it asks to have free
MEMORY_GB = 16
SAYS = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")   # colors

# What went wrong, by what its makers' program says of it. The first that fits. The first two only where LiveKit is asked.
KEY = "LiveKit doesn't take that key. Look at the three values in your project's settings at cloud.livekit.io, and give them again."
SPENT = "Your LiveKit account's free allowance is used up. It starts again next month. What was made so far is kept."
CANT_SAY = "It can't work out how that name is said, so it can't be made to listen for it. Another spelling may do."
LIVEKITS = (
    (r"(?<![/\d])(?:401|403)(?![/\d])|[Uu]nauthori[sz]ed|invalid (?:token|api key)", KEY),
    (r"(?<![/\d])(?:429|402)(?![/\d])|[Qq]uota|allowance|limit exceeded", SPENT))
MEANS = (
    (r"GB free in your home", "There isn't enough room on this Mac. It needs about 16 GB while it works, and gives nearly all of it back."),
    (r"No space left", "This Mac ran out of room. It needs about 16 GB while it works, and gives nearly all of it back."),
    (r"no pronunciation for|not ARPAbet", CANT_SAY),
    (r"[Cc](?:annot|ould not|ouldn't) (?:connect|resolve)|[Cc]onnection ?(?:reset|refused|aborted|error|timed out|closed)|ConnectError|"
     r"[Tt]imed out|TimeoutError|NameResolution|nodename nor servname|[Nn]etwork is (?:unreachable|down)|[Dd][Nn][Ss] error|"
     r"error sending request|[Ff]ailed to (?:fetch|download)", "The internet went away. Check it, then try again."),
)
# Its makers' program ends with advice that names every cause there could be, whichever it was. And one line for each try that failed.
ADVICE = re.compile(r"(?:A\s+401\s+means|Check\s+LIVEKIT_URL)\b.*", re.S)
TROUBLE = re.compile(r"fail|refus|error|exception|cannot|could not|no space|GB free|pronunciation|ARPAbet", re.I)


# What LiveKit says of each clip once the allowance is gone. Its makers' program asks for all the others anyway, three times each.
GONE = re.compile(r"quota exhausted|MaxGatewayCredits")


class NotMade(Exception):
    """Why there's no new listener, in words for the owner."""


def _spent(line: str) -> None:
    """Told each line while LiveKit is asked: stops at the first that says there's nothing left."""
    if GONE.search(line):
        raise NotMade(SPENT)


def _folder() -> Path:
    return private_logs.HOME / "wake-making"


def _uv() -> Path:
    """The one install.sh brought, at its checksum."""
    there = sorted((REPO / ".tools").glob("uv-*/uv"))
    if not there:
        raise NotMade("The program that brings Python packages isn't here. ./start.sh brings it back.")
    return there[-1]


def _surroundings(keys: bool = False) -> dict:
    """What the tools run with. Their home is our own folder, so all they
    download and make lands in there. The key only goes to what talks to LiveKit."""
    home = _folder()
    env = {"HOME": str(home), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LANG": "en_US.UTF-8", "TMPDIR": str(home / "tmp"),
           "UV_CACHE_DIR": str(home / "uv"), "UV_NO_CONFIG": "1", "UV_PYTHON_DOWNLOADS": "never", "PYTHONUNBUFFERED": "1",
           "NO_COLOR": "1", "COLUMNS": "200", **QUIET}
    if keys:
        env |= {name: credentials.get(saved) for name, saved in KEYS.items()}
    return env


def _run(args: list, log: Path, keys: bool = False, say=None) -> str:
    """Runs one, writing down what it says. `say`: told each line. NotMade if it didn't work."""
    lines = []
    with open(os.open(log, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as out:
        try:
            child = subprocess.Popen([str(a) for a in args], cwd=_folder(), env=_surroundings(keys), stdin=subprocess.DEVNULL,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
        except OSError as e:
            raise NotMade(f"{Path(args[0]).name} couldn't be run ({type(e).__name__}).") from None
        try:
            for line in child.stdout:         # a progress bar's own \r counts as a new line here
                line = SAYS.sub("", line).rstrip()
                if line:
                    out.write(line + "\n")
                    out.flush()
                    lines.append(line)
                    if say:
                        say(line)
        finally:                              # stopped partway: it goes too
            if child.poll() is None:
                child.terminate()
                with contextlib.suppress(subprocess.TimeoutExpired):
                    child.wait(10)
                child.kill()
            child.wait()
            child.stdout.close()
    said = "\n".join(lines)
    if child.returncode:
        raise NotMade(why(said, log, keys))
    return said


def why(said: str, log: Path, livekit: bool = False) -> str:
    """`livekit`: whether this was the part that asks LiveKit for its voices."""
    end = "\n".join(line for line in ADVICE.sub("", said[-8000:]).splitlines() if TROUBLE.search(line))
    for looks, means in (*(LIVEKITS if livekit else ()), *MEANS):
        if re.search(looks, end):
            return means
    return f"It didn't work. All of what was said is in {log}"


# ---- what has to be here first ------------------------------------------------------------------------

def ready() -> str:
    """The assistant's name, if all it needs is here. NotMade says what isn't."""
    home = household.load()
    if home.problem:
        raise NotMade("The assistant has no name yet. Setup gives it one.")
    name = household.assistant_name()
    if not wake_name.words(name) or any(c.isdigit() for c in name):
        raise NotMade(wake_name.advice(name)[0])
    _uv()
    memory = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30
    if memory < MEMORY_GB - 1:
        raise NotMade(f"This Mac has {memory:.0f} GB of memory, and making one has only been tried with {MEMORY_GB}.")
    if [k for k in KEYS.values() if not _saved(k)]:
        raise NotMade("LiveKit's key isn't saved here yet. Setup's wake name step asks for it.")
    there = private_logs.owner_only(_folder())
    free = shutil.disk_usage(there).free / 1e9
    if free < ROOM_GB and not (there / ".venv" / "ready").exists():
        raise NotMade(f"It needs about {ROOM_GB} GB of room while it works, and this Mac has {free:.0f} free. It gives nearly all of it back.")
    return name


def _saved(name: str) -> str:
    try:
        return credentials.get(name)
    except OSError:
        return ""


# ---- how a name is said ---------------------------------------------------------------------------------

# The assistant's own voice works out how any name is said, in its makers' signs. These are the ones LiveKit's take.
_VOWELS = {"\u0251": "AA", "\u00e6": "AE", "\u028c": "AH", "\u0259": "AH", "\u1d4a": "AH", "\u0254": "AO", "W": "AW", "I": "AY",
           "\u025b": "EH", "\u025c": "ER", "A": "EY", "\u026a": "IH", "\u1d7b": "IH", "i": "IY", "O": "OW", "Y": "OY", "\u028a": "UH",
           "u": "UW"}
_OTHERS = {"b": "B", "\u02a7": "CH", "d": "D", "\u00f0": "DH", "\u027e": "T", "T": "T", "f": "F", "\u0261": "G", "h": "HH", "\u02a4": "JH",
           "k": "K", "l": "L", "m": "M", "n": "N", "\u014b": "NG", "p": "P", "\u0279": "R", "s": "S", "\u0283": "SH", "t": "T", "\u03b8": "TH",
           "v": "V", "w": "W", "j": "Y", "z": "Z", "\u0292": "ZH", "\u0294": "T"}


def arpabet(signs: str) -> str:
    """Those signs in ARPAbet, "Z AO1 R K", or "" if there's one it doesn't know."""
    out, stress = [], "0"
    for sign in re.sub("\u0259\u0279(?![%s])" % "".join(_VOWELS), "\u025c", signs):      # the end of "butter"
        if sign in "\u02c8\u02cc":
            stress = "1" if sign == "\u02c8" else "2"
        elif sign in _VOWELS:
            out.append(_VOWELS[sign] + stress)
            stress = "0"
        elif sign == "\u0279" and out and out[-1][:2] == "ER":
            continue                          # it's in there already
        elif sign in _OTHERS:
            out.append(_OTHERS[sign])
        else:
            return ""
    vowels = [n for n, x in enumerate(out) if x[-1].isdigit()]
    if vowels and not any(out[n][-1] == "1" for n in vowels):          # a word has to be stressed somewhere
        out[vowels[0]] = out[vowels[0]][:-1] + "1"
    return " ".join(out) if vowels else ""


def said_as(word: str) -> str:
    """How the assistant's own American voice says this word."""
    from assistant import mouth
    return arpabet(mouth.warm("af_heart").g2p(word)[0].strip())


ASKS = ("import json, sys; from livekit_wakeword_bench.scaffold import guess_pronunciations as g; "
        "got, none = g(sys.argv[1]); print(json.dumps([list(got), none]))")


# ---- making it ----------------------------------------------------------------------------------------------

def _tools(say) -> Path:
    """Their own Python, with every package checked."""
    at = _folder() / ".venv"
    mark = downloads.sha256(HERE / "requirements.txt")
    if (at / "ready").exists() and (at / "ready").read_text() == mark:
        return at / "bin"
    shutil.rmtree(at, ignore_errors=True)
    say("Bringing the tools, about 1.5 GB...")
    log = _folder() / "tools.log"
    _run([_uv(), "venv", "--quiet", "--python", Path(sys.base_prefix) / "bin" / "python3", at], log)
    _run([_uv(), "pip", "sync", "--quiet", "--python", at / "bin" / "python", "--require-hashes", "--only-binary", ":all:",
          HERE / "requirements.txt"], log)
    (at / "ready").write_text(mark)
    shutil.rmtree(_folder() / "uv", ignore_errors=True)
    return at / "bin"


def _settings(name: str, bin_: Path) -> Path:
    """config.yaml with the phrase in it, and how to say any word its makers' dictionary doesn't have."""
    said = wake_name.phrase(name)
    text = (HERE / "config.yaml").read_text(encoding="utf-8").replace('wakeword: ""', f"wakeword: {json.dumps(said)}")
    # Words its makers put together from others ("Persephone": perse and phone) come out wrong as often as not, so those too.
    guessed, missing = json.loads(_run([bin_ / "python", "-c", ASKS, said], _folder() / "name.log").splitlines()[-1])
    how = {w: said_as(w) for w in (*guessed, *missing)}
    if not all(how[w] for w in missing):
        raise NotMade(CANT_SAY)
    how = {w: p for w, p in how.items() if p}
    if how:
        text += "pronunciations:\n" + "".join(f"  {json.dumps(w)}: {json.dumps(p)}\n" for w, p in how.items())
    at = _folder() / "name.yaml"
    private_logs.write(at, text)
    return at


def make(say=print, step=lambda name: None) -> dict:
    """All of it, or what's left of it. What was kept (wake_name.keep), or {} if the one from before is better."""
    with _alone():
        name = ready()
        (_folder() / "tmp").mkdir(exist_ok=True)
        setup_record.note("folder", "the wake name", f"{wake_name.folder()}: what listens for it. {_folder()}: the voices it was made from; "
                          "that one can be deleted")
        step(TOOLS)
        bin_ = _tools(say)
        settings = _settings(name, bin_)
        awake = ["/usr/bin/caffeinate", "-i", bin_ / "livekit-wakeword"]
        step(VOICES)
        say(f"LiveKit's voices are saying \u201cHey {name}\u201d, about 2,800 clips in all. That takes about 10 minutes, and as much "
            "again the first time, for the noise it learns against.")
        try:
            _run([*awake, "setup", "--config", settings, "--eval"], _folder() / "voices.log", keys=True, say=_spent)
        except NotMade as e:
            if str(e) == SPENT:               # it may be weeks until it goes on
                _put_away()
            raise
        step(LEARNING)
        model, mark = _folder() / f"{wake_name.phrase(name).replace(' ', '_')}.onnx", _folder() / "learned.json"
        if not _learned(model, mark, settings):          # it can't stop halfway through this and go on
            say("Learning the name. That takes an hour or more, and you can use the Mac meanwhile.")
            _run([*awake, "train", "--config", settings], _folder() / "learning.log")
            if not model.is_file():
                raise NotMade(why("", _folder() / "learning.log"))
            json_state.write(mark, _learned_from(model, settings))
        step(TRYING)
        say("Trying it on voices it has never heard...")
        did = _run([*awake, "eval", "--config", settings, "--json"], _folder() / "trying.log")
        heard, false = scored(did)
        if wake_name.words(household.assistant_name()) != wake_name.words(name):
            raise NotMade("The assistant got another name meanwhile. Start it again for that one.")
        better = heard >= wake_name.HEARD_LEAST or wake_name.why_not()
        got = wake_name.keep(model, name, heard, false) if better else {}
        model.unlink(missing_ok=True)
        mark.unlink(missing_ok=True)
        _put_away()
        return got


def _learned_from(model: Path, settings: Path) -> dict:
    return {"model": downloads.sha256(model), "settings": downloads.sha256(settings)}


def _learned(model: Path, mark: Path, settings: Path) -> bool:
    """Whether the last time got through the learning, with these same settings, and stopped only after it."""
    return model.is_file() and json_state.read(mark, None) == _learned_from(model, settings)


def scored(said: str) -> tuple[float, float]:
    """How it did in its makers' own test, at the usual 0.5: how many it caught, and how often it fired for nothing."""
    try:
        got = json.loads(said[said.index("\n{\n") if "\n{\n" in said else said.index("{"):said.rindex("}") + 1])["at_threshold"]
        return float(got["recall"]), float(got["fpph"])
    except (ValueError, KeyError, TypeError):
        raise NotMade(f"It was made, but how well it does couldn't be read. What was said is in {_folder() / 'trying.log'}") from None


# What stays of .cache, in what the tools take for their home and where they run: what LiveKit's voices said. The rest is noise
# and room sound it learned against, and its makers' own models, which anybody can bring again.
STAYS = {".cache": {"lkwb", "livekit-wakeword"}, ".cache/lkwb": {"tts"}, ".cache/livekit-wakeword": {"datasets", "lkwb"},
         ".cache/livekit-wakeword/lkwb": {"tts"}}


def _put_away() -> None:
    """The big things go. The voices, which cost some of the owner's allowance, stay."""
    for there in (".venv", "uv", "tmp"):
        shutil.rmtree(_folder() / there, ignore_errors=True)
    for there, stays in STAYS.items():
        for at in (_folder() / there).glob("*"):
            if at.is_dir() and not at.is_symlink() and at.name not in stays:
                shutil.rmtree(at, ignore_errors=True)
    private_logs.tighten(_folder())


@contextlib.contextmanager
def _alone():
    with open(os.open(private_logs.owner_only(_folder()) / "making.lock", os.O_RDWR | os.O_CREAT, 0o600), "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise NotMade("One is being made already.") from None
        yield


def main(argv: list[str]) -> int:
    if argv not in ([], ["check"]):
        print(__doc__.split("\n\n")[1])
        return 2

    def say(words: str) -> None:
        print(words, flush=True)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))      # what it runs is stopped with it
    try:
        if argv:
            say(f"All here, for \u201cHey {ready()}\u201d.")
            return 0
        if not make(say, lambda name: say(f"== {name}")):
            say("The new one isn't heard as surely as the one from before, so that one stays.")
            return 0
        why_ = wake_name.why_not()
        say(f"It was made, but {why_}." if why_ else f"It's made. {wake_name.how_it_did()}")
    except NotMade as e:
        say(str(e))
        return 1
    return 0


if __name__ == "__main__":
    os.nice(10)                               # talking to the assistant comes first
    sys.exit(main(sys.argv[1:]))
