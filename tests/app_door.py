# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The Mac's real door, for the iPhone app's own tests to knock on.

The app's tests run in Xcode's simulator, mostly against a made-up Mac. This is
the other half: the door as it really is, with a made-up household, on a port
macOS picks, in a temporary folder that's gone afterwards. In one Terminal
window, from the assistant's folder:

    .venv/bin/python -m tests.app_door

It prints two settings. With those in front of xcodebuild's own words, the
app's DoorTests do the whole thing for real: scan, wait, get in, talk, show it a
photo, have a document put up, leave.
Without them they're skipped. Each start is good for one run.

Claude, the voice and the listening are stand-ins. The sound is all zeros, since
the simulator plays through the Mac it runs on.
"""
import asyncio
import base64
import json
import time

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests import test_jobs, test_phone_door, test_phone_pair
from tests.test_brain import Claude, done, words

import numpy as np

from assistant import (
    brain, canvas, config, devices, main as program, phone_door, phone_feed, phone_screens, phone_turns, screen_tools, tailnet,
    usage_meters)

HOST = "home-mac.made-up.ts.net"
QUESTION = "Can I turn on the porch lamp?"
A_LIST = {"title": "Camping", "source": "the list on the fridge", "blocks": [
    {"type": "heading", "text": "Bring"}, {"type": "checklist", "items": [{"text": "Tent", "done": True}, {"text": "Stove"}]},
    {"type": "table", "header": ["Who", "What"], "rows": [["Sam", "Water"], ["Alex", "Food"]]}]}
AN_ANSWER = 32000                             # a clip this long says yes, and any other asks about the weather


class Juniper(Claude):
    """Answers with what it was told, asks before it touches the lamp, and
    takes its time over a long one."""
    line = None

    async def receive_response(self):
        content = self.said[-1]["message"]["content"]
        text = (content if isinstance(content, str) else content[-1]["text"]).splitlines()[-1]   # what was said before is in front
        if "lamp" in text:
            answer = await self.line().ask_person(QUESTION)
            yield words(f"You said {answer or 'nothing'}. ")
        elif "long" in text:
            for n in range(1, 7):
                yield words(f"This is part {n}. ")
                await asyncio.sleep(0.3)
        elif "list" in text:
            line = self.line()
            page = canvas.save(line.line, canvas.check(A_LIST))
            yield words((await asyncio.to_thread(screen_tools._send, line.line, page, line.desk.phone)) + " ")
        elif not isinstance(content, str):
            seen = base64.b64decode(content[0]["source"]["data"])
            yield words(f"I see a {content[0]['source']['media_type']} of {len(seen)} bytes. ")
        else:
            yield words(f"You asked: {text}. ")
        yield done()


class AMac(test_phone_pair.PairCase, test_jobs.DeskCase):
    def open(self):
        screens = phone_screens.Screens()
        self.phones = phone_turns.Phones(program.conversation_tools, self.wake, screens)
        self.routes = phone_door.ROUTES + self.phones.routes() + phone_feed.routes() + screens.routes()
        door = phone_door.Server(0, tailnet.Me(HOST, test_phone_door.LOGIN), self.routes)
        self.addCleanup(door.close)
        return door

    def ready(self, **changed):
        super().ready(name=HOST, **changed)


    async def mac(self):
        """Not one of the suite's tests: it waits for the app."""
        self.patch(brain, "ClaudeSDKClient", Juniper)
        config.CFG["cli_path"] = __file__     # any file there is: getting the phone ready read the settings afresh
        self.patch(Juniper, "line", lambda _: next(iter(self.phones.lines.values())))
        self.patch(phone_turns, "_make_sound", lambda text, stopped: iter([(24000, np.zeros(12000, np.int16))]))
        self.patch(phone_turns, "_words_in", lambda clip: "yes" if len(clip) == AN_ANSWER else "what's the weather")
        self.patch(usage_meters, "read_now", lambda now=None: None)      # there's no Claude here to ask
        stop = asyncio.Event()
        running = asyncio.ensure_future(self.phones.run(stop))
        try:
            await asyncio.to_thread(self.let_in)
        finally:
            stop.set()
            await running

    def let_in(self):
        window = self.window()
        print(f"TEST_RUNNER_DOOR={self.door.server_port} TEST_RUNNER_SCAN='{window.says}'", flush=True)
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


if __name__ == "__main__":
    try:
        AMac("mac").debug()
    except KeyboardInterrupt:
        pass
