# backtalk: talk to your Claude Code agent out loud.
# Copyright (C) 2026 Jared Rhodenizer
# Changes: Copyright (C) 2026 Project Maintainers
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published
# by the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program. If not, see <https://www.gnu.org/licenses/>.
#
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# The original author's notice is above (his-notice-kept: moved from backtalk/config.py).
# Changed 2026-12-19: the settings live in the assistant's own owner-only
# folder, a wrong value falls back by itself, who's who moved to household.py,
# and what the Mac-only copy doesn't have is gone.
"""Settings: settings.json in the assistant's own folder, over the defaults here.

How the machinery runs is in here: the voice, the microphone, the model. Who
lives here and what each of them may do isn't: that's household.py, and nothing
in this file can widen it.

The assistant's character isn't here either. That's the CLAUDE.md in its notes
folder. All this adds is how to talk when the words are going to be heard.
"""
import fcntl
import hashlib
import json
import os
import shutil
from pathlib import Path

from assistant import json_state, private_logs

REPO = Path(__file__).resolve().parent.parent
HOME = private_logs.HOME
# Where Claude Code's own installer and Homebrew put it: not every Terminal looks there.
TOOLS_ARE_IN = f"{Path.home()}/.local/bin:/opt/homebrew/bin:/usr/local/bin"
# The orb, the app orb_build.py makes on this Mac. Its file name stays the
# same whatever the assistant is called; a second assistant here has its own.
ORB_APP = Path.home() / "Applications" / (
    f"Assistant-{hashlib.sha256(str(HOME).encode()).hexdigest()[:8]}.app" if os.environ.get("ASSISTANT_HOME")
    else "Assistant.app")


def label(kind: str = "main") -> str:
    """What macOS knows one of the assistant's own programs by ("main", "orb",
    "watchdog"). A second assistant on the same Mac (its own ASSISTANT_HOME)
    gets names of its own, so neither watch restarts the other's."""
    base = f"local.assistant.{kind}"
    if os.environ.get("ASSISTANT_HOME"):
        base += "." + hashlib.sha256(str(HOME).encode()).hexdigest()[:8]
    return base


DEFAULTS = {
    # The notes folder. The CLAUDE.md there says who the assistant is, and
    # every conversation runs from there, so it's the same one everywhere.
    "agent_dir": "~/Assistant",
    # The everyday model and the one for harder work. Full names on purpose: a
    # short one like "sonnet" can quietly mean an older model. The quick one is
    # most of what makes a spoken answer feel quick.
    "model": "claude-sonnet-5-5",
    "deep_model": "claude-opus-5-5",
    # "" leaves the model's own; or low, medium, high, max.
    "effort": "",
    # Which Claude Code to run. "" is the one this Mac's owner installed and
    # signed in to, which keeps itself up to date. There's no fallback to the
    # one packed inside the SDK: it falls behind, and fails on new models
    # without saying why.
    "cli_path": "",
    # "ask": it says what it wants to do and waits for a yes. Anything else
    # said is a no, and so is silence. "bypassPermissions": it goes ahead. The
    # walls in household.py hold either way.
    "permission_mode": "ask",
    # Which skills a conversation is told about: null for all, [] for none, or
    # a list. Their descriptions can name things you'd rather not have on a
    # shared screen. It decides what's mentioned, not what can be reached.
    "visible_skills": None,
    # "ptt": the microphone is open only while the talk key is held, so the
    # room and its own voice can't set it off. "open": always listening. A
    # video or another person can set that off, and headphones help.
    "mic_mode": "ptt",
    # The talk key: a name like "home", "f13" or "right_option", or one letter.
    "ptt_key": "home",
    # Which microphone, by name; "" is the Mac's own choice. Naming one stops a
    # headset that connects for sound from taking over the microphone too. A
    # name rather than a number: the numbers move whenever something connects.
    "mic_device": "",
    # Listening, on this Mac: tiny.en, base.en, small.en or medium.en. Those,
    # and every American and British voice below, are checked as they download
    # (models.py). Anything else you name here comes as its maker has it today.
    "stt_model": "small.en",
    # Speaking, on this Mac. The first letter of the voice is its accent (a
    # American, b British). Speed 1.0 is its own pace; 0.7 to 1.5 sounds fine.
    "voice": "bm_lewis",
    "speed": 1.0,
    # A better voice from ElevenLabs, on your own paid account: the words it
    # speaks go to them. Its key is the saved secret "elevenlabs", and setup
    # brings ffmpeg, which it needs (models.py). If it fails, the voice on this
    # Mac takes over.
    "elevenlabs": {
        "enabled": False,
        "voice_id": "",
        "voice_note": "",                     # for you: an id means nothing six months on
        "model": "eleven_flash_v2_5",
        # Their samples are polished and the raw sound isn't. This brings it
        # closer: a little presence and chest, evened out, never clipping.
        # atempo is the pace.
        "master": ("atempo=1.12,highpass=f=70,"
                   "equalizer=f=3200:t=q:w=1.2:g=3.5,"
                   "equalizer=f=140:t=q:w=1:g=1.5,"
                   "acompressor=threshold=-18dB:ratio=2.5:attack=8:"
                   "release=120:makeup=4dB,alimiter=limit=0.95"),
    },
    # Web searches Brave gives your key free each month. Near the end of them
    # searching stops until the owner says yes to paying for more.
    "free_searches": 1000,
    # Google looks at each picture from the web before it's shown, on your own
    # key. With this on and no key, no pictures are shown at all. Off, the
    # search's own strict filter and the other checks are all there is.
    "picture_check": True,
    # Played while it thinks, so a long pause never sounds like a dead line.
    # "" for silence.
    "thinking_sound": "",
    # Said at the start and the end; {name} and {key} are filled in. "" says
    # nothing.
    "greeting": "{name} here. Hold {key} and talk to me.",
    "greeting_open_mic": "{name} here. I'm listening.",
    "signoff": "Bye for now.",
    # One more line of how-to-talk, for something that only matters aloud.
    "discipline_append": "",
    # Pick the last conversation back up at the next start. If it can't, it
    # starts fresh and the log says so.
    "resume_last_session": False,
    # Let the Mac say and show how much of the Claude plan is used: the usage
    # report, and the meters beside the orb and in its menu. Off, nothing is
    # collected for it: others can see that screen.
    "show_usage": False,
    # A page in this Mac's own browser to type into the same conversation.
    "text_chat": {"enabled": True, "port": 8795},
    # The owner's iPhone (phone_door.py). Setup's phone step switches it on. The
    # port is only inside this Mac; address_port is the one Tailscale carries to
    # it, chosen when the door first opens and kept, because the phone knows it.
    # address_to is the port here it was last pointed at. The door sets both.
    "phone": {"on": False, "port": 8797, "address_port": 0, "address_to": 0},
    # Talking to that phone without touching it (handsfree.py), once "hands_free"
    # is on in its menu. "minutes": how long a conversation stays open after the
    # last answer, the phone locked or not; 0 for none. "follow_up_s": how long
    # it listens after an answer without its name being said; 0 for never.
    # "locked": what a locked phone may do outside a conversation, "nothing",
    # "questions" (plain ones, nothing of yours) or "everything". "aloud":
    # whether it answers aloud while locked, with no headphones in. "ears":
    # whether headphones in the ears count as the phone being unlocked. Setup's
    # phone step asks all but the second. They hold at once.
    "hands_free": {"minutes": 10, "follow_up_s": 60, "locked": "questions", "aloud": True, "ears": False},
    # Pushes to that phone, with a paid Apple account only (apns.py): which key
    # of the owner's, and their team, both from Apple. The key itself is the
    # saved secret "apple-push", never here. Setup's phone step fills these in.
    "apple_push": {"key_id": "", "team_id": ""},
    # Background work waits when the plan runs low (usage_gate.py): past
    # hold_at percent of the five-hour window it waits for the window to start
    # again; past stop_at of either the window or the week, nothing in the
    # background starts. Conversations are never held. Only the owner should
    # turn it off.
    "usage_gate": {"on": True, "hold_at": 75.0, "stop_at": 90.0},
    # A long conversation is summed up (Claude Code's /compact) once it's this
    # many tokens and the line has been quiet for a few minutes; long ones
    # answer slowly.
    "compaction": {"on": True, "at": 120000},
    # Open each line's conversation a little after it starts, so the first
    # question doesn't wait for it. That costs nothing.
    "warm_up": True,
    # Keep the prompt cache warm with a one-word hidden turn now and then after
    # someone has talked, so a reply after a pause isn't slower. Each one uses a
    # little of the plan, so it starts off.
    "keep_cache_warm": False,
    # How many days each line's conversation is kept.
    "transcript_days": 90,
    # Alerts by email, from the owner's own mail account to itself (alerts.py):
    # the address, its mail server for sending and the port (587, or 465), and
    # the sign-in name if it isn't the address. Its password is the saved secret
    # "alert-email", never here. They count once a test email has arrived.
    "alert_email": {"address": "", "server": "", "port": 587, "user": ""},
    # Home, for the weather: what to call it, and where it is to two decimals
    # (about half a mile), which is all the weather services are ever sent.
    # Both at 0 means it isn't set. "units" is "f" or "c". The National
    # Weather Service asks programs for a contact: an email address here goes
    # with each request to it, or "" sends none.
    "weather": {"place": "", "lat": 0.0, "lon": 0.0, "units": "f", "contact": ""},
    # The morning (morning_recap.py): at "at" each day the owner gets a short
    # recap of the night on their own lines, and by email while no phone can
    # be pushed to and "email" is on; the briefing is saved on each of their
    # lines that has it switched on. "priorities_note" is a note in the notes
    # folder whose top-level list the briefing shows, or "" for none. Off
    # until setup turns it on.
    "morning": {"on": False, "at": "07:00", "email": True, "priorities_note": ""},
    # What the scores, news and markets cards follow: teams as league:id
    # (python -m assistant.dashboards find nfl <name> gives the id), news
    # topics (top, world, business, tech, science) and stock tickers.
    "follow": {"teams": [], "topics": ["top", "world"], "tickers": []},
    # The house (home_assistant.py): whether Home Assistant is connected, and
    # the one light the owner picked, by Home Assistant's own name for it. Where
    # it is and the sign-in are the saved secret "home-assistant", never here,
    # so changing a setting can't send the sign-in anywhere else. Setup's Home
    # Assistant step fills these in.
    "home_assistant": {"on": False, "light": ""},
    # Traffic (traffic.py): how long a drive takes, and reminders to leave on
    # time. "calendar" is whether the owner's own calendar is watched for them,
    # and "over_min" how long a drive in it has to be to get one. "early_min" is
    # how many minutes there are to spare. The TomTom key and where home is are
    # saved secrets, never here. Off until setup turns it on.
    "traffic": {"on": False, "calendar": False, "over_min": 20, "early_min": 10},
    # The globe (gev_globe.py): God's Eye View, which the owner puts on the Mac
    # themselves, in "folder", or "" for the usual one. "port" is its page's,
    # and the one after it is God's Eye View's own. "others" is whether other
    # people's own lines may use it too, and "node" is the Node setup found.
    # Off until setup has tried it.
    "globe": {"on": False, "folder": "", "port": 8871, "others": False, "node": ""},
    # Backups, once a day (backups.py): to a drive, known by the id in a small
    # file on it, and to a private GitHub repository, known by GitHub's own
    # number for it. Setup fills these in once the first one has worked. The
    # drive's password is the saved secret "backup-drive", never here.
    "backups": {"drive": {"on": False, "id": "", "name": ""}, "github": {"on": False, "repo": "", "number": 0}},
}
CHOICES = {
    "permission_mode": ("ask", "bypassPermissions"),
    "mic_mode": ("ptt", "open"),
    "effort": ("", "low", "medium", "high", "max"),
    "weather.units": ("f", "c"),
    "hands_free.locked": ("nothing", "questions", "everything"),
}
LIMITS = {"speed": (0.5, 2.0), "text_chat.port": (1024, 65535), "phone.port": (1024, 65535),
          "phone.address_port": (0, 65535), "phone.address_to": (0, 65535), "free_searches": (0, 1_000_000),
          "usage_gate.hold_at": (10, 100), "usage_gate.stop_at": (10, 100), "compaction.at": (20_000, 1_000_000),
          "transcript_days": (1, 3650), "alert_email.port": (1, 65535), "weather.lat": (-90, 90),
          "weather.lon": (-180, 180), "hands_free.minutes": (0, 120), "hands_free.follow_up_s": (0, 300),
          "traffic.over_min": (0, 120), "traffic.early_min": (0, 60),
          "globe.port": (1024, 65534)}

# How to talk. The medium only, never the character.
DISCIPLINE = (
    "VOICE SESSION (your reply is spoken aloud through a TTS engine, "
    "not displayed): you are SPEAKING, in your own voice and "
    "personality; your instructions say who you are. The TTS engine "
    "PERFORMS your punctuation, so write like a performance, never "
    "like a memo: contractions always, punchy conversational "
    "sentences, and if a line could open a quarterly report, rewrite "
    "it like you're telling a friend. Keep replies to a few short "
    "sentences; go longer only when the question genuinely needs it. "
    "No markdown, no lists, no code blocks, no emoji, no URLs. Say "
    "numbers the way a human says them out loud, never raw figures "
    "or symbols. Never speak a file path: say the file, not its "
    "address. The same for web addresses and long ids: name the "
    "thing. Skip any startup sequence and any welcome line; just "
    "answer what was said."
)

def _merged(defaults: dict, user: dict, problems: list, at: str = "") -> dict:
    """The defaults with the user's values over them. One that's the wrong kind
    keeps its default and is named in `problems`; it never spoils the rest."""
    out = json.loads(json.dumps(defaults))
    for k, v in user.items():
        if k not in defaults:
            problems.append(f"{at}{k} isn't a setting")
            continue
        was = defaults[k]
        if isinstance(was, dict):
            if isinstance(v, dict):
                out[k] = _merged(was, v, problems, f"{at}{k}.")
                continue
            ok = False
        elif was is None:                     # visible_skills
            ok = v is None or isinstance(v, list) and all(isinstance(s, str) for s in v)
        elif isinstance(was, bool) or isinstance(v, bool):
            ok = isinstance(was, bool) and isinstance(v, bool)
        elif isinstance(was, list):           # what the cards follow: a few short words each
            ok = isinstance(v, list) and len(v) <= 40 and all(isinstance(x, str) and len(x) <= 40 for x in v)
        elif isinstance(was, float):
            ok = isinstance(v, (int, float))
        else:
            ok = isinstance(v, type(was))
        if ok and at + k in LIMITS:
            ok = LIMITS[at + k][0] <= v <= LIMITS[at + k][1]
        if not ok or at + k in CHOICES and v not in CHOICES[at + k]:
            problems.append(f"{at}{k} has a value that doesn't fit")
            continue
        out[k] = v
    return out


def _saved() -> dict:
    """What's in the file. Raises ValueError with the reason if it's no use."""
    path = HOME / "settings.json"
    try:
        if not path.exists():
            return {}
        private = private_logs.is_private(path)
        user = json_state.strict(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as e:
        raise ValueError(f"settings.json can't be read ({type(e).__name__})") from None
    if not private:
        raise ValueError("other accounts on this Mac can open settings.json")
    if not isinstance(user, dict):
        raise ValueError("settings.json isn't a list of settings")
    return user


ALL_DEFAULTS = "so every setting is its default"


def load() -> dict:
    """The settings as they stand. Never raises; what was wrong is under
    "problems", for the log and the self-check."""
    problems = []
    try:
        user = _saved()
    except ValueError as e:
        user = {}
        problems.append(f"{e}, {ALL_DEFAULTS}")
    cfg = _merged(DEFAULTS, user, problems)
    cfg["problems"] = problems
    for k in ("agent_dir", "cli_path", "thinking_sound"):
        if "\0" in cfg[k]:
            problems.append(f"{k} has a value that doesn't fit")
            cfg[k] = DEFAULTS[k]
        cfg[k] = os.path.expanduser(cfg[k])
    cfg["cli_path"] = cfg["cli_path"] or shutil.which("claude") or shutil.which("claude", path=TOOLS_ARE_IN) or ""
    sound = cfg["thinking_sound"]
    cfg["thinking_sound"] = str(REPO / sound) if sound and not os.path.isabs(sound) else sound
    return cfg


def change(**values) -> None:
    """Saves these settings and leaves the rest of the file alone. ValueError if
    one doesn't fit, or if the file is already damaged: writing over it would
    lose whatever else was in it."""
    private_logs.owner_only(HOME)
    with open(os.open(HOME / "settings.lock", os.O_RDWR | os.O_CREAT, 0o600), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)      # setup may be saving one at the same moment
        user = _saved()
        for k, v in values.items():           # one ElevenLabs setting leaves the others be
            both = isinstance(v, dict) and isinstance(user.get(k), dict)
            user[k] = {**user[k], **v} if both else v
        problems = []
        _merged(DEFAULTS, values, problems)
        if problems:
            raise ValueError("; ".join(problems))
        private_logs.write(HOME / "settings.json", json.dumps(user, indent=1, ensure_ascii=False) + "\n")


def apply(**values) -> None:
    """change(), and the rest of this run sees it."""
    change(**values)
    again()


def again() -> None:
    """Reads the settings into CFG again. The program itself never does: it
    reads them once, when it starts."""
    now = load()
    CFG.clear()
    CFG.update(now)


CFG = load()
