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
photo, have a document and pictures put up, have the assistant open a page and
press something on it, hear of an alert and clear it, ask as Siri does, talk
hands-free with the phone locked and not, share where it is and stop, leave.
Without them they're skipped. Each start is good for one run.

Claude, the voice and the listening are stand-ins. The sound is all zeros, since
the simulator plays through the Mac it runs on. The page is made up inside the
app's test, and its address is the only one that's let through here: nothing
looks at the real web.
"""
import asyncio
import base64
import json
import time
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests import test_jobs, test_phone_door, test_phone_pair, test_reminders
from tests.test_brain import Claude, done, words

import numpy as np

from assistant import (
    alerts, brain, canvas, config, devices, household, json_state, location_sharing, locked_brain, main as program, messages, phone_browser,
    phone_door, phone_feed, phone_location, phone_screens, phone_turns, pictures, private_logs, reminders, safe_web, screen_tools, tailnet,
    usage_meters)

HOST = "home-mac.made-up.ts.net"
QUESTION = "Can I turn on the porch lamp?"
A_LIST = {"title": "Camping", "source": "the list on the fridge", "blocks": [
    {"type": "heading", "text": "Bring"}, {"type": "checklist", "items": [{"text": "Tent", "done": True}, {"text": "Stove"}]},
    {"type": "table", "header": ["Who", "What"], "rows": [["Sam", "Water"], ["Alex", "Food"]]}]}
IN_THE_BROWSER = {
    "example.com": {"action": "open", "address": "example.com"}, "where do I add": {"action": "point", "item": "Add it"},
    "yes": {"action": "press", "item": "Add it"}, "close it": {"action": "close"}}
TELL_THE_OWNER = alerts.owner                 # PairCase puts its own in the way of it
# What a clip this many bytes long says. Any other asks about the weather.
CLIPS = {32000: "yes", 36000: "Hey Juniper, send it to Alex", 40000: "Hey Juniper, stop listening"}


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
        elif "kettles" in text:
            line = self.line()
            them = [pictures._keep(line.line, Juniper.seen, 60, 40, title, "example.com") for title in ("A red kettle", "Another")]
            yield words("They're " + await phone_screens.pictures_on(line.desk.phone)["show"](them, "red kettles") + ". ")
        elif "messages" in text:
            did = await self.line().desk.phone.ask("show", {"what": "messages"})
            yield words("They're up. " if did and did["ok"] else f"They aren't up: {did}. ")
        elif doing := next((given for said, given in IN_THE_BROWSER.items() if said in text), None):
            self.browser = getattr(self, "browser", None) or phone_browser.Browser(self.line().desk.phone)
            yield words((await self.browser.do(doing)).partition("\n")[0] + " ")
        elif not isinstance(content, str):
            seen = Juniper.seen = base64.b64decode(content[0]["source"]["data"])      # and shown back to them as a kettle
            yield words(f"I see a {content[0]['source']['media_type']} of {len(seen)} bytes. ")
        else:
            yield words(f"You asked: {text}. ")
        yield done()


class AMac(test_phone_pair.PairCase, test_jobs.DeskCase):
    def open(self):
        screens = phone_screens.Screens()
        self.phones = phone_turns.Phones(program.conversation_tools, self.wake, screens)
        self.routes = phone_door.ROUTES + self.phones.routes() + phone_feed.routes() + screens.routes() + phone_browser.routes() + phone_location.routes()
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
        self.patch(phone_turns, "_words_in", lambda clip: CLIPS.get(len(clip), "what's the weather"))
        self.patch(locked_brain, "answer", AMac.plain)
        self.patch(usage_meters, "read_now", lambda now=None: None)      # there's no Claude here to ask
        self.patch(safe_web, "problem", lambda url, strict=True: "" if safe_web.site(url) == "example.com" else "it isn't the made-up page")
        for name, says in (("TMUTIL", ""), ("FDESETUP", "true")):       # Time Machine and FileVault are this Mac's own business
            tool = private_logs.HOME / f"stand-in-{name.lower()}"
            tool.write_text(f'#!/bin/sh\necho "{says}"\n')
            tool.chmod(0o755)
            self.patch(location_sharing, name, str(tool))
        stop = asyncio.Event()
        running = asyncio.ensure_future(self.phones.run(stop))
        try:
            await asyncio.to_thread(self.let_in)
        finally:
            stop.set()
            await running

    @staticmethod
    async def plain(line, text):
        return "" if "send" in text else "Blue."      # nothing: it takes an unlocked phone

    def something_happens(self, line):
        house = json.loads(json.dumps(household.raw()))
        house["lines"][line]["on"].append("hands_free")
        household.save(house)
        location_sharing.answer(on=True, size=location_sharing.DRIVES, days=7)
        with mock.patch.object(alerts, "notify", test_reminders.Shown()), mock.patch.object(alerts, "_send_email"):
            TELL_THE_OWNER("The porch door", "It was left open.", security=True)
            TELL_THE_OWNER("Another phone tried", "It was refused.", security=True, only_at_the_mac=True)
        json_state.write(reminders._heartbeat(), {"at": time.time()})
        print(reminders.add(line, ["sam"], "Bins out", "in 2 hours", scope="personal")["said"], flush=True)

    def let_in(self):
        window = self.window()
        print(f"TEST_RUNNER_DOOR={self.door.server_port} TEST_RUNNER_SCAN='{window.says}'", flush=True)
        while (asking := window.phone()) is None:
            time.sleep(0.2)
        time.sleep(2)                         # so the app sees the four digits first
        name, digits = asking
        same = name == digits                 # the test names the phone after the digits on its screen
        print(window.answer(same, digits), json.dumps({"name": name, "digits": digits}), flush=True)
        if same:
            self.something_happens(devices.every()[0].line)
        while same and devices.every():
            time.sleep(0.2)
        print("At the Mac, not cleared yet:", ", ".join(m["title"] for m in messages.waiting_for_owner()) or "nothing", flush=True)
        print("The phone took itself off." if same else "The digits weren't the same.", flush=True)
        time.sleep(3)                         # for the last few questions


if __name__ == "__main__":
    try:
        AMac("mac").debug()
    except KeyboardInterrupt:
        pass
