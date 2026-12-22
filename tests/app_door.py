# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The Mac's real door, for the iPhone app's own tests to knock on.

The app's tests run in Xcode's simulator, mostly against a made-up Mac. This is
the other half: the door as it really is, with a made-up household, on a port
macOS picks, in a temporary folder that's gone afterwards. In one Terminal
window, from the assistant's folder:

    .venv/bin/python -m tests.app_door

It prints two settings. With those in front of xcodebuild's own words, the
app's DoorTests do the whole thing for real: scan, wait, get in, ask, leave.
Without them they're skipped. Each start is good for one run.
"""
import json
import time

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests import test_phone_door, test_phone_pair

from assistant import devices, phone_door, phone_screens, tailnet

HOST = "home-mac.made-up.ts.net"


class AMac(test_phone_pair.PairCase):
    routes = phone_door.ROUTES + phone_screens.Screens().routes()

    def runTest(self):
        """Never run as a test: it waits for the app."""

    def open(self):
        door = phone_door.Server(0, tailnet.Me(HOST, test_phone_door.LOGIN), self.routes)
        self.addCleanup(door.close)
        return door

    def ready(self, **changed):
        super().ready(name=HOST, **changed)


def main() -> None:
    mac = AMac()
    mac.setUp()
    try:
        window = mac.window()
        print(f"TEST_RUNNER_DOOR={mac.door.server_port} TEST_RUNNER_SCAN='{window.says}'", flush=True)
        while (asking := window.phone()) is None:
            time.sleep(0.2)
        time.sleep(2)                         # so the app sees the four digits first
        name, digits = asking
        same = name == digits                 # the test names the phone after the digits on its screen
        print(window.answer(same, digits), json.dumps({"name": name, "digits": digits}), flush=True)
        while same and devices.every():
            time.sleep(0.2)
        print("The phone took itself off." if same else "The digits weren't the same.", flush=True)
        time.sleep(3)                         # for the last few questions
    except KeyboardInterrupt:
        pass
    finally:
        mac.doCleanups()


if __name__ == "__main__":
    main()
