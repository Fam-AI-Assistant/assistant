# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Asking where somebody is: who gets an answer, in what words, and that nothing
but that one phone ever has it. Then "stop sharing my location". The house is
made up, everybody is in the middle of an ocean, and nothing is ever played."""
import asyncio
import json
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests import test_main
from tests.test_brain import Claude, done, words
from tests.test_location import EVERYBODY, FAR, HERE, HOUR, MapCase
from tests.test_phone_turns import A_SECOND, PhoneCase, Talker, said, told

import claude_agent_sdk
import numpy as np

from assistant import (
    config, console, devices, household as hh, json_state, location, location_sharing as sharing, location_tool as tool, locked_brain, lockdown,
    mouth, phone_replies, phone_screens, phone_turns, private_logs, screen_queue, ui_control)

RAFT = "The old raft"                         # the saved place, in words nothing else here uses
NAME = {who: f"{who.title()} Example" for who in EVERYBODY}
DONT_HAVE = "I don't have a location for {}."


def local(y, mo, d, h, mi):
    return time.mktime((y, mo, d, h, mi, 0, 0, 0, -1))


class SinceWhen(unittest.TestCase):
    def test_only_as_much_as_it_takes(self):
        now = local(2026, 3, 18, 15, 30)      # a Wednesday
        for then, says in (((2026, 3, 18, 8, 5), "8:05"), ((2026, 3, 18, 0, 10), "12:10 this morning"), ((2026, 3, 17, 18, 40), "6:40 last night"),
                           ((2026, 3, 17, 9, 0), "9:00 yesterday morning"), ((2026, 3, 17, 14, 0), "2:00 yesterday afternoon"),
                           ((2026, 3, 15, 18, 0), "6:00 PM on Sunday"), ((2026, 3, 4, 7, 15), "7:15 AM on March 4")):
            self.assertEqual(tool.since(local(*then), now), says)
        self.assertEqual(tool.since(local(2026, 3, 17, 23, 50), local(2026, 3, 18, 0, 20)), "11:50 last night")
        self.assertEqual(tool.since(local(2026, 3, 7, 22, 0), local(2026, 3, 8, 23, 0)), "10:00 last night")      # the clocks moved between


class Asks(MapCase):
    """location_tool.ask by itself, with the phone's screen and the voice stood in for."""

    def setUp(self):
        super().setUp()
        self.told, self.there, self.queue = [], True, screen_queue.Queue()

    def placed(self):
        """Everybody who can sees everybody they can, and all of them have been at one saved place for an hour."""
        self.all_on(children={"robin": {"on": True, "also": ["kim", "drew"], "may_look": True}, "drew": {"on": True}})
        location.add_place(self.phone("sam"), RAFT, *HERE, 150, self.at)
        for who in ("sam", "alex", "kim", "robin", "drew"):
            self.is_at(who)
        self.began, self.at = self.at, self.at + HOUR

    def can(self, who, *what):
        devices.note(self.phones[who].id, app={"version": "1.0", "build": 1, "can": list(what)})

    def screen(self, who, line=""):
        return ui_control.OnPhone(line or f"{who}-phone", self.queue, lambda: self.phone(who), lambda: ("", ""), lambda: "m")

    def ask(self, who, whom, text=None, line="", unlocked=True, tell=True, phone=True, **more):
        def here(says, kept, aloud):
            self.told.append((says, kept, aloud))
            return self.there
        self.told.clear()
        return tool.ask(line or f"{who}-phone", whom, f"where's {whom}?" if text is None else text, self.screen(who, line) if phone else None,
                        here if tell else None, unlocked, self.at, **more)

    def opened(self, who):
        return [(c["do"], c.get("what")) for c in self.queue.hand_over(self.phone(who))]

    # ---- who gets one

    def test_every_pair(self):
        self.placed()
        seen, since = self.seen(), tool.since(self.began, self.at)
        for who in EVERYBODY:
            for whom in EVERYBODY[:-1]:
                text = "where am I" if who == whom else None
                got = self.ask(who, "me" if who == whom else NAME[whom], text)
                if who in ("drew", "jo"):     # one may not look, the other is a guest: it isn't on their line at all
                    self.assertEqual((got, self.told), (tool.NOT_HERE, []), (who, whom))
                    continue
                self.assertEqual(got, tool.ANSWERED, (who, whom))
                name = "you" if who == whom else NAME[whom]
                there = f"{'You have' if who == whom else f'{name} has'} been at {RAFT} since {since}."
                self.assertEqual(self.told[0][0], there if whom in seen[who] else DONT_HAVE.format(name), (who, whom))
        self.assertEqual(seen["sam"], {"sam", "alex", "kim", "robin", "drew"})        # so it did tell some, and not others
        self.assertNotIn("drew", seen["alex"])

    def test_the_same_words_whatever_the_reason(self):
        self.turn_on(offered=["alex"])        # Kim was never offered it
        self.says("sam", "alex")
        self.says("alex")                     # on it, but not with Sam
        self.is_at("alex")
        got = {}
        for why, whom in (("not with them", "Alex"), ("not on it", "Kim"), ("a child who hasn't been told", "Drew")):
            self.assertEqual(self.ask("sam", whom), tool.ANSWERED, why)
            got[why] = self.told[0][0].replace(NAME[whom.lower()], "them")
        self.says("alex", "sam")
        self.is_at("alex")
        self.ask("sam", "Alex")
        self.assertIn("isn't at a saved place", self.told[0][0])            # so it was their pick that kept it
        self.at += 10 * 24 * HOUR             # and somebody whose phone has said nothing in days
        self.assertEqual(self.ask("sam", "Alex"), tool.ANSWERED)
        got["days ago"] = self.told[0][0].replace(NAME["alex"], "them")
        self.assertEqual(set(got.values()), {DONT_HAVE.format("them")}, got)

    def test_somewhere_that_isnt_a_saved_place(self):
        self.placed()
        for more, says in (({}, "Alex Example isn't at a saved place."), ({"acc": location.VAGUE_M + 500}, "I only have a rough area for Alex Example."),
                           ({"precise": False}, "I only have a rough area for Alex Example.")):
            self.at += 60
            self.is_at("alex", FAR, **more)
            self.ask("sam", "Alex")
            self.assertEqual(self.told[0][0], says)
        self.at += 60
        self.is_at("alex", FAR)
        heard, self.at = self.at, self.at + 2 * HOUR
        self.ask("sam", "Alex")
        self.assertEqual(self.told[0][0], f"Alex Example wasn't at a saved place at {tool.since(heard, self.at)}, the last I heard.")
        self.ask("alex", "me", "where am I")
        self.assertEqual(self.told[0], (f"You weren't at a saved place at {tool.since(heard, self.at)}, the last I heard.", "[where they were]", True))

    def test_the_saved_places_cant_be_read(self):
        self.placed()
        with mock.patch.object(location, "places", side_effect=json_state.Unreadable("x")):
            self.assertEqual(self.ask("sam", "Alex"), tool.ANSWERED)
        self.assertIn("can't be read", self.told[0][0])
        self.assertNotIn(RAFT, self.told[0][0])

    # ---- in their own words, on their own phone, now

    def test_only_who_they_named_in_a_question_about_it(self):
        self.placed()
        for whom, text, why in (
                ("Alex", "", tool.NOBODY_ASKED), ("Alex", "read me my mail", tool.NOBODY_ASKED), ("", "where's Alex", tool.NOBODY_ASKED),
                ("Robin", "where's Alex", tool.NO_NAME), ("me", "where's Alex", tool.NO_NAME), ("everybody", "where's Alex", tool.NO_NAME),
                (None, "where's Alex", tool.NOBODY_ASKED), ({"a": 1}, "where's Alex", tool.NO_NAME), ("lex", "where's Alex", tool.NO_NAME)):
            self.assertEqual((self.ask("sam", whom, text), self.told), (why, []), (whom, text))
        for whom, text in (("Alex", "where\u2019s alex"), ("alex", "is Alex home yet?"), ("Alex", "how far is Alex"), ("Alex", "and Alex?"),
                           ("Alex?", "Has Alex left work"), ("me", "where am i"), ("everybody", "where's everybody"),
                           ("Alex Example", "where is alex example")):
            self.assertEqual(self.ask("sam", whom, text), tool.ANSWERED, (whom, text))
            self.assertEqual(len(self.told), 1)

    def test_a_name_two_people_have(self):
        self.change(lambda d: d["people"]["kim"].update(name="Alex Sample"))
        self.placed()
        self.assertEqual((self.ask("sam", "Alex"), self.told), (tool.WHICH, []))
        self.assertEqual(self.ask("sam", "Alex Sample"), tool.ANSWERED)
        self.assertIn("Alex Sample", self.told[0][0])
        self.assertEqual(self.ask("sam", "Alex", "where's Alex Example"), tool.ANSWERED)
        self.assertIn("Alex Example", self.told[0][0])

    def test_a_name_said_in_full_is_that_one(self):
        self.change(lambda d: (d["people"]["kim"].update(name="Alex Sample"), d["people"]["sam"].update(name="Alex")))
        self.placed()
        for whom, text, says in (("Alex Sample", "where are Alex Sample and Alex Example", "Alex Sample has"),
                                 ("Alex Example", "where are Alex Sample and Alex Example", "Alex Example has"),
                                 ("Alex Sample", "where's Alex Sample", "Alex Sample has"),       # not somebody who's only "Alex"
                                 ("Alex", "where's Alex Sample", "Alex Sample has"),
                                 ("Alex", "where are Alex and Alex Sample", "Alex has")):
            self.assertEqual(self.ask("robin", whom, text), tool.ANSWERED, (whom, text))
            self.assertTrue(self.told[0][0].startswith((says, DONT_HAVE.format(says.removesuffix(" has"))[:-1])), (whom, text, self.told))
        self.assertEqual(self.ask("robin", "Alex", "where are Alex Sample and Alex Example"), tool.WHICH)

    def test_the_name_alone_does_only_when_they_were_asked_for_it(self):
        self.placed()
        for text in ("Alex", "Alex Example.", "I mean Alex", "no, Alex please"):
            whom = "Alex Example" if "Example" in text else "Alex"
            self.assertEqual(self.ask("sam", whom, text), tool.NOBODY_ASKED, text)
            self.assertEqual(self.ask("sam", whom, text, said_back=True), tool.ANSWERED, text)
        self.assertEqual(self.ask("sam", "Alex", "read me what Alex sent", said_back=True), tool.NOBODY_ASKED)
        self.assertEqual(self.ask("sam", "Alex", "is Alex on the way?"), tool.ANSWERED)

    def test_nobody_by_that_name_and_a_guest_are_the_same(self):
        self.placed()
        for whom in ("Morgan", "Jo"):
            self.assertEqual(self.ask("sam", whom), tool.ANSWERED)
            self.assertEqual(self.told, [(tool.NOBODY, "[where somebody was]", True)])

    def test_nothing_but_a_live_turn_on_an_unlocked_phone_of_theirs(self):
        self.placed()
        for why, more in ((tool.LOCKED, {"unlocked": False}), (tool.NO_TURN, {"tell": False}), (tool.NO_TURN, {"phone": False}),
                          (tool.NOT_HERE, {"line": "mac"}), (tool.NOT_HERE, {"line": "jo-phone"}), (tool.NOT_HERE, {"line": "nobody"}),
                          (tool.NO_TURN, {"line": "alex-phone"})):      # Alex's line, with Sam's phone in hand
            self.assertEqual((self.ask("sam", "Alex", **more), self.told), (why, []), more)
        self.there = False                    # they had moved on by the time it was found
        self.can("sam", "map")
        self.assertEqual((self.ask("sam", "Alex"), self.opened("sam")), (tool.NO_TURN, []))

    def test_another_of_their_phones_that_it_isnt_on(self):
        self.placed()
        old, new = self.phones["sam"], self.another("sam")
        self.phones["sam"] = new
        self.can("sam", "map")
        self.assertEqual(self.ask("sam", "Alex"), tool.ANSWERED)
        self.assertEqual((self.told, self.opened("sam")), ([(tool.NOT_THIS_PHONE, "[the family map]", True)], []))
        self.phones["sam"] = old
        self.ask("sam", "Alex")
        self.assertIn(RAFT, self.told[0][0])

    def test_when_it_cant_be_read_nothing_is_told(self):
        self.placed()
        for broken in (mock.patch.object(sharing.Now, "looks", side_effect=OSError), mock.patch.object(location, "dot", side_effect=json_state.Unreadable("x")),
                       mock.patch.object(sharing, "_said_by", side_effect=OSError)):
            with mock.patch.object(tool.lockdown, "refused", return_value=""), broken:
                self.assertEqual((self.ask("sam", "Alex"), self.told), (tool.TROUBLE, []))

    # ---- the map with it

    def test_the_map_opens_whether_or_not_there_was_a_place(self):
        self.placed()
        self.assertEqual((self.ask("sam", "Alex"), self.opened("sam")), (tool.ANSWERED, []))      # its app can't show one
        self.ask("sam", "everybody")
        self.assertIn("can't open on this phone yet", self.told[0][0])
        for who in ("sam", "alex"):
            self.can(who, "map")
        for who, whom, says in (("sam", "Alex", RAFT), ("alex", "Drew", "I don't have"), ("sam", "everybody", tool.HERES_THE_MAP)):
            self.assertEqual(self.ask(who, whom), tool.ANSWERED)
            self.assertIn(says, self.told[0][0])
            self.assertEqual(self.opened(who), [("show", "map")], whom)
        self.is_at("alex", FAR)
        self.ask("sam", "Alex")
        self.assertEqual(self.told[0][0], f"Alex Example isn't at a saved place. {tool.HERES_THE_MAP}")
        self.assertNotIn("map", ui_control.PLACES)                          # the conversation has no way to open it itself

    def test_while_the_mac_is_always_listening_its_not_said(self):
        self.placed()
        self.assertEqual(config.CFG["mic_mode"], config.load()["mic_mode"])
        self.assertFalse(tool.overheard())
        self.ask("sam", "Alex")
        self.assertIs(self.told[0][2], True)
        with mock.patch.dict(config.CFG, {"mic_mode": "open"}):             # changed since, and not started again yet
            self.ask("sam", "Alex")
            self.assertIs(self.told[0][2], False)
        config.change(mic_mode="open")                                      # the other way round
        self.assertTrue(tool.overheard())
        private_logs.write(private_logs.HOME / "settings.json", "{")        # nobody can say which it is
        self.assertTrue(tool.overheard())

    # ---- whose line has it

    def test_off_there_is_nothing_of_it_anywhere(self):
        for who in EVERYBODY:
            line = f"{who}-phone"
            self.assertFalse(hh.may(line, hh.THE_MAP), who)
            self.assertEqual((tool.about(line), tool.servers(line, None, None, None, None)), ("", {}), who)
            self.assertTrue(lockdown.refused(line, tool.TOOL), who)
        self.assertEqual(tool.about(hh.MAC), "")

    def test_on_its_only_whoever_said_yes(self):
        self.turn_on()
        for who in EVERYBODY:
            self.assertEqual(tool.servers(f"{who}-phone", None, None, None, None), {}, who)
        self.assertIn(tool.NOT_AT_THE_MAC, tool.about(hh.MAC))
        self.assertEqual(tool.about("jo-phone"), "")
        self.assertIn("isn't on for this line", tool.about("alex-phone"))
        self.assertIn("in setup", tool.about("sam-phone"))
        self.assertNotIn("owner", tool.about("drew-phone"))
        self.says("alex", "sam")
        self.assertEqual(list(tool.servers("alex-phone", None, None, None, None)), ["map"])
        self.assertIn("call where_is", tool.about("alex-phone"))
        self.assertTrue(lockdown.refused("alex-phone", tool.TOOL, job=True))        # never a job's
        for who in ("sam", "robin", "drew", "jo"):
            self.assertTrue(lockdown.refused(f"{who}-phone", tool.TOOL), who)
        self.assertTrue(lockdown.refused(hh.MAC, tool.TOOL))

    # ---- stopping

    def test_stopping_is_for_everybody_and_deletes_what_was_kept(self):
        self.placed()
        self.assertTrue(sharing.kept("alex").exists())
        self.assertEqual(tool.stop(self.phone("alex")), tool.STOPPED)
        self.assertFalse(sharing.kept("alex").exists())
        self.assertFalse(any("alex" in them for them in self.seen().values()))
        self.ask("sam", "Alex")
        self.assertEqual(self.told[0][0], DONT_HAVE.format(NAME["alex"]))
        self.assertEqual(tool.stop(self.phone("alex")), tool.STOPPED)       # again is no trouble

    def test_a_childs_isnt_theirs_to_stop(self):
        self.assertEqual(tool.stop(self.phone("robin")), tool.NOT_SHARED)
        self.placed()
        self.assertEqual(tool.stop(self.phone("robin")), tool.A_CHILDS)
        self.assertTrue(self.now().shares("robin"))

    def test_it_never_says_it_stopped_when_it_didnt(self):
        self.placed()
        with mock.patch.object(sharing, "_keep", side_effect=OSError):
            self.assertEqual(tool.stop(self.phone("alex")), tool.CANT_STOP)
        self.assertEqual(tool.stop(mock.Mock(id="x", person="nobody")), tool.CANT_STOP)
        self.assertTrue(self.now().shares("alex"))


class ThePhrase(unittest.TestCase):
    def test_what_it_is_and_what_it_isnt(self):
        for text in ("stop sharing my location", "Stop sharing my location.", "Juniper, stop sharing my location", "stop sharing where I am",
                     "stop sharing my location with everyone", "turn off location sharing", "turn my location sharing off", "stop location sharing"):
            self.assertEqual(console.match(text, "Juniper"), console.UNSHARE, text)
        for text in ("don't stop sharing my location", "stop sharing my location with Alex", "stop sharing Alex's location", "start sharing my location",
                     "share my location", "what happens if I stop sharing my location", "should I stop sharing my location"):
            self.assertNotEqual(console.match(text, "Juniper"), console.UNSHARE, text)


# ---- through the real door --------------------------------------------------------------------------------------

class TheMap(MapCase):
    """The house of six, for a test that has a house of its own already."""

    def runTest(self):
        pass


class Talking(PhoneCase):
    def setUp(self):
        super().setUp()
        self.map = m = TheMap()
        m.setUp()
        self.addCleanup(m.doCleanups)
        self.phone = m.phones["sam"]
        m.at = int(time.time()) - HOUR
        m.all_on()
        location.add_place(m.phone("sam"), RAFT, *HERE, 150, m.at)
        for who in ("sam", "alex", "kim", "robin", "drew"):
            m.is_at(who)
        self.got, self.voices = [], []
        self.patch(claude_agent_sdk, "create_sdk_mcp_server", lambda **kw: kw["tools"])
        self.patch(phone_turns, "_make_private_sound", self.sound("this Mac"))
        self.patch(phone_turns, "_make_sound", self.sound("the usual"))

    async def open(self):
        await super().open()
        self.phones.screens = phone_screens.Screens()                     # so a turn knows the phone in their hand

    def sound(self, whose):
        def make(text, stopped):
            self.voices.append((whose, text))
            return iter([(24000, np.ones(8, np.int16))])
        return make

    def where_is(self, who):
        """What Claude does in the middle of an answer: it calls the tool, and gets its words back."""
        async def call():
            where_is, _ = Talker.made[-1].options.mcp_servers["map"]
            self.got.append((await where_is.handler({"who": who}))["content"][0]["text"])
        return call

    def script(self, *who, after=()):
        Claude.script = [[*[self.where_is(w) for w in who], *after, done()]]

    def hands_free(self):
        self.map.change(lambda d: d["lines"]["sam-phone"]["on"].append("hands_free"))

    async def talk(self, text, locked=0, source="wake", sound=1, phone=None):
        self.patch(phone_turns, "_words_in", lambda clip: text)
        status, raw = await self.post(f"/talk?id={uuid.uuid4()}&sound={sound}&from={source}&locked={locked}", A_SECOND, phone)
        self.assertEqual(status, 200)
        return told(raw)

    async def nowhere(self, *what, but=()):
        """None of these words in a file, a log, or anything Claude was given but its own instructions."""
        await self.until(lambda: not self.phones.replies._saving and phone_replies.working() == 0)
        given = json.dumps([c.said for c in Talker.made]) + "\n".join(map(str, self.logged + self.got))
        for word in what:
            self.assertNotIn(word, given)
            for home in (private_logs.HOME, self.notes, self.map.notes, Path(self.claude_home)):
                for f in home.rglob("*"):
                    if f.is_file() and not any(f.is_relative_to(b) for b in but):
                        self.assertNotIn(word.encode(), f.read_bytes(), f.name)

    # ---- asking

    async def test_an_answer_and_that_nothing_else_has_it(self):
        self.script("Alex")
        m = str(uuid.uuid4())
        got = await self.say("where's Alex?", sound=True, message=m)
        self.assertEqual(got[0], {"heard": "where's Alex?"})
        self.assertTrue(got[1]["said"].startswith(f"{NAME['alex']} has been at {RAFT} since "), got)
        self.assertEqual((got[1]["n"], got[1]["private"], got[-1]), (1, True, {"done": "answered"}))
        self.assertEqual((self.got, [v for v, _ in self.voices]), ([tool.ANSWERED], ["this Mac"]))
        self.assertEqual(self.kept(), [(False, "where's Alex?"), (True, "[where Alex Example was]")])
        self.assertNotIn(RAFT, str([c.options.system_prompt for c in Talker.made]))
        self.assertEqual(self.kept("alex-phone"), [])                      # they aren't told they were looked up
        await self.nowhere(RAFT, "has been at", but=[sharing.folder()])
        self.assertEqual(await self.say("where's Alex?", sound=True, message=m), got)       # lost its signal: fetched again, for a moment
        self.patch(phone_replies, "PRIVATE_S", 0)
        self.phones.replies.touch()
        await self.until(lambda: not self.phones.replies.live())
        self.assertEqual(told((await self.get(f"/reply?id={m}"))[2]), [{"done": "gone"}])

    async def test_more_said_around_it(self):
        """The usual words keep the usual voice; the whole answer is still written down nowhere."""
        self.script("Alex", "me", after=[words("You asked about lunch too. ")])
        got = await self.say("where's Alex, where am I, and what's for lunch", sound=True)
        self.assertEqual([f.get("private", False) for f in got if isinstance(f, dict) and "said" in f], [True, True, False])
        self.assertEqual(sorted(v for v, _ in self.voices), ["the usual", "this Mac", "this Mac"])
        self.assertEqual(self.kept()[-1], (True, "[where Alex Example was] [where they were] You asked about lunch too."))
        await self.nowhere(RAFT, but=[sharing.folder()])

    async def test_say_that_again_has_none_of_it(self):
        Claude.script = [[words("It's sunny. "), done()]]
        await self.say("what's it like out")
        self.script("Alex")
        await self.say("where's Alex")
        Claude.script = [[words("Ask me again and I'll look. "), done()]]
        self.assertEqual(said(await self.say("say that again")), ["Ask me again and I'll look."])
        self.script("Alex", after=[words("Anything else? ")])
        await self.say("where's Alex")
        self.assertEqual(said(await self.say("say that again")), ["Anything else?"])

    async def test_the_mac_listening_means_shown_and_not_said(self):
        with mock.patch.object(tool, "overheard", return_value=True):
            self.script("Alex")
            got = await self.say("where's Alex?", sound=True)
        self.assertIn(RAFT, said(got)[0])
        self.assertIn({"silent": 1}, got)
        self.assertEqual(self.voices, [])

    async def test_muted_its_only_words(self):
        await self.say("mute yourself")
        self.voices.clear()
        self.script("Alex")
        self.assertIn(RAFT, said(await self.say("where's Alex?", sound=True))[0])
        self.assertEqual(self.voices, [])

    async def test_what_a_page_said_isnt_the_person_asking(self):
        for text in ("read me that page", "what's the weather"):
            self.script("Alex")
            got = await self.say(text)
            self.assertEqual(self.got.pop(), tool.NOBODY_ASKED)
            self.assertNotIn(RAFT, json.dumps(got))

    async def test_a_locked_phone_by_every_way_there_is(self):
        self.hands_free()
        self.patch(locked_brain, "answer", mock.AsyncMock(return_value=""))
        self.assertEqual(said(await self.talk("where's Alex", locked=1)), [locked_brain.NEEDS_IT])      # no conversation open: it has no tools at all
        self.assertEqual((await self.post("/handsfree", {"id": str(uuid.uuid4()), "ago": 0}))[0], 200)
        for settings in ({}, {"locked": "everything", "ears": True}):       # what the owner lets a locked phone do isn't this
            config.change(hands_free=settings)
            self.script("Alex")
            got = await self.talk("where's Alex", locked=1)
            self.assertEqual(self.got.pop(), tool.LOCKED, settings)
            self.assertNotIn(RAFT, json.dumps(got))
        self.script("Alex")
        self.assertIn(RAFT, said(await self.talk("where's Alex", locked=0))[0])

    async def test_a_phone_that_locked_while_a_question_waited(self):
        """The turn began unlocked, and what it asked was answered hands-free from a phone that's locked."""
        self.hands_free()
        config.change(hands_free={"locked": "everything", "ears": True})     # so it isn't that the house counts it as locked
        self.assertEqual((await self.post("/handsfree", {"id": str(uuid.uuid4()), "ago": 0}))[0], 200)

        async def asks():
            await self.line.ask_person("Can I add that?")
        Claude.script = [[asks, self.where_is("Alex"), done()]]
        _, task = self.later("add dinner, and where's Alex?")
        await self.until(lambda: self.phones.lines and self.line.waiting_answer)
        self.patch(phone_turns, "_words_in", lambda clip: "Hey Juniper, yes")
        status, _ = await self.post(f"/talk?answers={self.line.asking['id']}&from=wake&locked=1", A_SECOND)
        self.assertEqual(status, 200)
        got = await task
        self.assertEqual(self.got, [tool.LOCKED])
        self.assertNotIn(RAFT, json.dumps(got))

    async def test_which_one_and_then_just_the_name(self):
        self.map.change(lambda d: d["people"]["kim"].update(name="Alex Sample"))
        self.script("Alex")
        await self.say("where's Alex?")
        for _ in range(2):                    # the second time nobody had asked them
            self.script("Alex Example")
            await self.say("Alex Example")
        self.assertEqual(self.got, [tool.WHICH, tool.ANSWERED, tool.NOBODY_ASKED])

    async def test_moved_on_before_it_was_found(self):
        real, loop = tool.ask, asyncio.get_running_loop()
        asked, go = asyncio.Event(), asyncio.Event()

        def slow(*a, **k):
            loop.call_soon_threadsafe(asked.set)
            asyncio.run_coroutine_threadsafe(go.wait(), loop).result(5)
            self.got.append(real(*a, **k))
            return self.got[-1]
        with mock.patch.object(tool, "ask", slow):
            self.script("Alex")
            _, first = self.later("where's Alex")
            await asyncio.wait_for(asked.wait(), 5)
            Claude.script = [[words("It's sunny. "), done()]]
            second = await self.say("what's it like out")
            go.set()
            first = await first
            await self.until(lambda: self.got)
        self.assertEqual((said(first), said(second), self.got), ([], ["It's sunny."], [tool.NO_TURN]))

    async def test_whose_line_has_the_tool(self):
        for who, has in (("alex", True), ("robin", True), ("drew", False), ("jo", False)):
            await self.say("hello", phone=self.map.phones[who])
            self.assertEqual("map" in Talker.made[-1].options.mcp_servers, has, who)
        made = len(Talker.made)
        await self.say("stop sharing my location", phone=self.map.phones["alex"])
        self.assertEqual(len(Talker.made), made)                           # no model heard it
        await self.say("hello again", phone=self.map.phones["alex"])
        self.assertNotIn("map", Talker.made[-1].options.mcp_servers)        # and the conversation hasn't got it any more

    # ---- "stop sharing my location"

    async def test_stopping_is_done_here_and_kept_nowhere(self):
        got = await self.say("Stop sharing my location", sound=True)
        self.assertEqual(got[0], {"heard": "Stop sharing my location", "private": True})
        self.assertEqual((got[1], got[-1]), ({"said": tool.STOPPED, "n": 1, "private": True}, {"done": "answered"}))
        self.assertEqual([v for v, _ in self.voices], ["this Mac"])
        self.assertEqual((self.kept(), Talker.made), ([], []))
        self.assertFalse(sharing.Now().shares("sam"))
        await self.nowhere("sharing my location", "sharing your location")

    async def test_stopping_leaves_an_answer_going(self):
        message, task = await self.hanging()
        self.assertEqual(said(await self.say("stop sharing my location")), [tool.STOPPED])
        self.assertTrue(self.line.busy)
        await self.post("/stop", {"id": message})
        await task

    async def test_stopping_while_a_question_waits(self):
        got = []

        async def ask():
            got.append(await self.line.ask_person("Can I add that?"))
        Claude.script = [[ask, words("All right. "), done()]]
        _, task = self.later("add lunch on Friday")
        await self.until(lambda: self.phones.lines and self.line.waiting_answer)
        self.assertEqual(said(await self.say("stop sharing my location")), [tool.STOPPED])
        self.assertTrue(self.line.waiting_answer)                          # in a message of its own, the question goes on waiting
        self.map.at = int(time.time())
        self.map.says("sam", "alex")
        self.assertTrue(sharing.Now().shares("sam"))
        status, _ = await self.post("/answer", {"question": self.line.asking["id"], "words": "stop sharing my location"})
        self.assertEqual(status, 200)
        self.assertIn(tool.STOPPED, said(await task))
        self.assertFalse(sharing.Now().shares("sam"))
        self.assertEqual(got, [""])                                        # to what was asked, that's a no
        await self.nowhere("sharing my location", "sharing your location")

    async def test_stopping_works_on_a_locked_phone(self):
        self.hands_free()
        self.patch(locked_brain, "answer", mock.AsyncMock(side_effect=AssertionError))
        with mock.patch.object(phone_turns.line_walls_check, "closed", return_value=True):       # and on a line that's been shut
            self.assertEqual(said(await self.talk("Hey Juniper, stop sharing my location", locked=1)), [tool.STOPPED])
        self.assertFalse(sharing.Now().shares("sam"))
        self.assertEqual(Talker.made, [])

    async def test_a_child_is_told_who_can(self):
        self.assertEqual(said(await self.say("stop sharing my location", phone=self.map.phones["robin"])), [tool.A_CHILDS])
        self.assertTrue(sharing.Now().shares("robin"))


class AtTheMac(test_main.LineCase):
    async def test_asked_to_stop_it_there(self):
        await self.line.heard("stop sharing my location", typed=True)
        self.assertEqual((self.said(), self.line.desk.asked, self.mouth.said), ([], [], [("aside", tool.NOT_AT_THE_MAC)]))


class TheVoice(unittest.TestCase):
    def test_what_is_private_never_goes_to_the_paid_one(self):
        with mock.patch.object(mouth, "_elevenlabs_key", return_value="test-token"), \
                mock.patch.object(mouth, "stream_elevenlabs", return_value=[np.ones(8, np.int16)]) as there, \
                mock.patch.object(mouth, "stream_kokoro", return_value=[np.ones(8, np.int16)]):
            for private, rate in ((True, mouth.KOKORO_RATE), (False, mouth.EL_RATE)):
                self.assertEqual([r for r, _ in mouth.synth_stream("They're here.", phone=True, private=private)], [rate])
            self.assertEqual(there.call_count, 1)
            with mock.patch.object(mouth, "synth_stream") as made:
                phone_turns._make_private_sound("They're here.", None)
            self.assertIs(made.call_args.kwargs["private"], True)


if __name__ == "__main__":
    unittest.main()
