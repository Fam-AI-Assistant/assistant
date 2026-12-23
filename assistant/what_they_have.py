# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What's here already: this Mac, and whether there's a Home Assistant at home.

Setup looks before it asks. The Mac says for itself what it is and whether it
stays awake, which is what matters most: the assistant works only while its Mac
does. Home Assistant tells its own network it's there, so it's listened for,
only after the owner says to: macOS may ask whether the orb may find things on
the network. Nothing is sent to it, and nothing leaves the house.

    python -m assistant.what_they_have      what this Mac is
"""
from __future__ import annotations

import os
import pwd
import re
import subprocess
import sys
from dataclasses import dataclass

DNS_SD, PMSET, SYSCTL = "/usr/bin/dns-sd", "/usr/bin/pmset", "/usr/sbin/sysctl"
LISTEN_S = 5.0
COMFORTABLE_GB = 16


@dataclass(frozen=True)
class Mac:
    laptop: bool
    stays_awake: bool | None                  # plugged in, with nobody using it. None: it didn't say
    memory_gb: int                            # 0: it didn't say

    def words(self) -> str:
        what = "a MacBook" if self.laptop else "a Mac that sits on a desk"
        return f"This is {what}" + (f", with {self.memory_gb} GB of memory." if self.memory_gb else ".")


def _said(args: list[str], wait_s: float = 10) -> str:
    try:
        return subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=wait_s).stdout
    except (OSError, subprocess.SubprocessError, ValueError):
        return ""


def mac() -> Mac:
    laptop = "InternalBattery" in _said([PMSET, "-g", "batt"])
    # The settings for when it's plugged in: "sleep 0" is never.
    plugged = _said([PMSET, "-g", "custom"]).partition("AC Power:")[2].partition("Battery Power:")[0]
    sleep = re.search(r"^\s*sleep\s+(\d+)", plugged, re.M)
    memory = _said([SYSCTL, "-n", "hw.memsize"]).strip()
    return Mac(laptop, int(sleep.group(1)) == 0 if sleep else None,
               round(int(memory) / 2 ** 30) if memory.isdigit() else 0)


def how_to_stay_awake(laptop: bool) -> str:
    """Where that's switched on, in macOS 15's own words."""
    if laptop:
        return ("System Settings, Battery, Options: turn on \"Prevent automatic sleeping on power adapter when the display "
                "is off\". Keep it plugged in, with its lid open.")
    return "System Settings, Energy: turn on \"Prevent automatic sleeping when the display is off\"."


def other_accounts() -> bool:
    """Whether anybody else has an account on this Mac (macOS's own don't count)."""
    return any(p.pw_uid > 500 and p.pw_uid != os.getuid() and not p.pw_name.startswith("_")
               and not p.pw_shell.endswith(("/false", "/nologin")) for p in pwd.getpwall())


def _listened(args: list[str], wait_s: float) -> str:
    """What dns-sd heard in that time. It goes on listening until it's ended,
    so running out of time is how it always goes."""
    try:
        subprocess.run([DNS_SD, *args], stdin=subprocess.DEVNULL, capture_output=True, timeout=wait_s)
        return ""
    except subprocess.TimeoutExpired as e:
        return (e.stdout or b"").decode("utf-8", "replace")
    except (OSError, ValueError):
        return ""


def _their_name(wait_s: float) -> str:
    found = re.search(r"\sAdd\s.*_home-assistant\._tcp\.\s+(\S.*)$", _listened(["-B", "_home-assistant._tcp", "local."], wait_s), re.M)
    return found.group(1).strip() if found else ""


def home_assistant(wait_s: float = LISTEN_S) -> str:
    """The name of a Home Assistant on this network, or "" if none was heard."""
    return "".join(c for c in _their_name(wait_s) if c.isprintable()).strip()[:60]


def home_assistant_address(wait_s: float = LISTEN_S) -> str:
    """Where the one that was heard says it is, or "". Anything on the network
    could say so, so the owner confirms it before it's used (setup_home.py)."""
    name = _their_name(wait_s)
    said = _listened(["-L", name, "_home-assistant._tcp", "local."], wait_s) if name else ""
    own = re.search(r"\binternal_url=(https?://[^\s\"\\]{1,200})", said)
    at = re.search(r"can be reached at (\S{1,200}?)\.?:(\d{1,5})\b", said)
    return own.group(1) if own else f"{at.group(1)}:{at.group(2)}" if at else ""


if __name__ == "__main__":
    here = mac()
    print(here.words() + {True: " It stays awake.", False: " It's set to go to sleep.", None: ""}[here.stays_awake])
    sys.exit(0)
