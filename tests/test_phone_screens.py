# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What a phone draws: the document that's up, pictures, panels, the first
screen, what the assistant may do to its screen, and where a diagram's boxes
go. The phone, its app, Claude and the picture search are stand-ins."""
import asyncio
import itertools
import json
import random
import time
import unittest
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests import test_phone_door as door_tests
from tests.test_jobs import add
from tests.test_morning import HOME, NOW as NEWS_NOW, MorningCase
from tests.test_phone_door import ME, APhone
from tests.test_phone_turns import PhoneCase
from tests.test_screen import BRIEFING, LIST, saved
from tests.test_walls import OWNER

from assistant import (
    app_versions, browse_gate, canvas, canvas_draw, cards, dashboards, deferred, desk, devices, household as hh, json_state, lockdown,
    main, messages, phone_browser, phone_door, phone_home, phone_screens, phone_turns, pictures, reminders, screen_queue,
    screen_text, screen_tools, ui_control, usage_meters, weather_here)

BOUND = "sam.owner"
CAN = list(app_versions.CAN)
APP = {"version": "1.0", "build": 3, "can": CAN}


class Phoned(door_tests.DoorCase):
    """A phone that's in, and the real door with the screens behind it."""

    def setUp(self):
        self.screens = phone_screens.Screens()
        self.routes = phone_door.ROUTES + self.screens.routes()
        super().setUp()
        self.patch(phone_turns, "log", self.logged.append)
        self.patch(phone_home, "log", self.logged.append)
        self.patch(usage_meters, "fresh", lambda now=None: None)
        self.device = next(p for p in devices.every() if p.id == self.phone.id)

    def get(self, path, status=200, phone=None):
        got = self.ask("GET", path, b"", phone)
        self.assertEqual(got[0], status, path)
        return json.loads(got[2])

    def post(self, path, what, status=200, phone=None):
        got = self.ask("POST", path, json.dumps(what).encode(), phone)
        self.assertEqual(got[0], status, (path, what))
        return json.loads(got[2])

    def off_the_menu(self, item):
        d = json_state.read(hh.path(), {})
        d["lines"][OWNER]["on"].remove(item)
        hh.save(d)


# ---- a document ---------------------------------------------------------------------------------------

class ADocument(Phoned):
    def test_whats_up_is_drawn_then_known_to_be(self):
        self.assertEqual(self.get("/document"), {"up": False})
        rec = saved()
        canvas.put_up(OWNER, rec["id"], 1)
        got = self.get("/document")
        self.assertEqual((got["title"], got["version"], [b["type"] for b in got["blocks"]]),
                         ("Packing list", 1, ["heading", "checklist", "heading", "bullets"]))
        self.assertIn("not yet drawn", screen_text.front(OWNER))
        self.assertEqual(self.get(f"/document?have={got['go']}"), {"up": True, "key": got["key"], "go": got["go"], "same": True})
        self.assertEqual(self.post("/document", {"how": "drawn", "key": got["key"], "go": got["go"]}), {"ok": True})
        self.assertRegex(screen_text.front(OWNER), r"drawn \d")

    def test_only_the_very_drawing_counts(self):
        rec = saved()
        canvas.put_up(OWNER, rec["id"], 1)
        old = self.get("/document")
        self.post("/document", {"how": "drawn", "key": old["key"], "go": "0" * 24}, 409)
        canvas.put_up(OWNER, saved({**LIST, "title": "Another"})["id"], 1)
        self.post("/document", {"how": "drawn", "key": old["key"], "go": old["go"]}, 409)
        self.assertEqual(self.post("/document", {"how": "closed", "key": old["key"]}), {"ok": False})
        self.assertIsNotNone(canvas.on_screen(OWNER))                      # what they put away was the one before
        now = self.get("/document")
        self.assertEqual(self.post("/document", {"how": "closed", "key": now["key"]}), {"ok": True})
        self.assertEqual(self.get("/document"), {"up": False})

    def test_a_new_version_comes_up_and_the_figures_in_the_drawing_are_kept(self):
        figures = ["Sunny, 61 degrees"]
        cards.register("weather", lambda card, line, now: {"text": figures[0], "as_of": now})
        self.addCleanup(cards.unregister, "weather")
        doc = {"title": "Trip", "blocks": [{"type": "card", "panel": "weather"}]}
        rec = saved(doc)
        canvas.put_up(OWNER, rec["id"], 1)
        got = self.get("/document")
        self.post("/document", {"how": "drawn", "key": got["key"], "go": got["go"]})
        figures[0] = "Rain, 50 degrees"
        said = screen_text.read(rec, OWNER, sent=canvas.on_screen(OWNER)[1], drew=canvas.drawn(OWNER, rec["id"])).text
        self.assertIn("The screen shows (drawn", said)
        self.assertIn("Sunny, 61 degrees", said)
        self.assertNotIn("same", self.get(f"/document?have={got['go']}"))
        saved({**doc, "title": "The trip"}, update=rec["id"])
        newer = self.get("/document")
        self.assertEqual((newer["title"], newer["version"]), ("The trip", 2))
        self.assertEqual(canvas.on_screen(OWNER)[1]["version"], 2)

    def test_the_saved_ones_and_opening_one(self):
        a, b = saved(), saved({**LIST, "title": "Second", "asks": ["Which day?"]})
        self.assertEqual([(d["title"], d["asks"], d["up"]) for d in self.get("/documents")["documents"]],
                         [("Second", 1, False), ("Packing list", 0, False)])
        got = self.post("/document", {"how": "open", "id": a["id"]})
        self.assertEqual((got["id"], got["title"]), (a["id"], "Packing list"))
        self.assertEqual([d["up"] for d in self.get("/documents")["documents"]], [False, True])
        self.post("/document", {"how": "open", "id": "f" * 32}, 404)
        self.assertEqual(self.post("/document", {"how": "open", "id": b["id"]})["asks"], ["Which day?"])

    def test_nobody_elses(self):
        theirs = saved(line="alex-phone")
        canvas.put_up("alex-phone", theirs["id"], 1)
        self.assertEqual((self.get("/document"), self.get("/documents")), ({"up": False}, {"documents": []}))
        self.post("/document", {"how": "open", "id": theirs["id"]}, 404)

    def test_what_makes_no_sense(self):
        for odd in ({}, {"how": "drawn"}, {"how": "closed", "key": "x"}, {"how": "eat"}, {"how": ["drawn"]}):
            self.post("/document", odd, 400)
        self.get("/document?have=xyz", 400)
        self.get("/document?what=1", 400)
        self.post("/document", {"how": "open", "id": 5}, 404)

    def test_off_the_menu_theyre_gone(self):
        self.off_the_menu("documents")
        for path in ("/document", "/documents"):
            self.assertEqual(self.get(path, 404), phone_door.NOTHING)

    def test_nobody_put_it_away_for_a_day(self):
        canvas.put_up(OWNER, saved()["id"], 1)
        self.screens.tidy()
        self.assertIsNotNone(canvas.on_screen(OWNER))
        self.screens.tidy(time.time() + phone_screens.KEPT_S + 60)
        self.assertIsNone(canvas.on_screen(OWNER))


# ---- pictures -------------------------------------------------------------------------------------------

class Pictures(Phoned):
    def shown(self, line=OWNER):
        return [pictures._keep(line, b"\xff\xd8 a picture", 640, 480, "A red kettle", "example.com")]

    def test_theyre_there_until_put_away(self):
        self.assertEqual(self.get("/pictures"), {"up": False})
        them = self.shown()
        key = pictures.put_up(OWNER, them, "red kettles", BOUND)
        got = self.get("/pictures")
        self.assertEqual((got["key"], got["words"], got["shown"][0]["title"]), (key, "red kettles", "A red kettle"))
        status, headers, body = self.ask("GET", f"/picture?id={them[0]['id']}")
        self.assertEqual((status, body), (200, b"\xff\xd8 a picture"))
        self.assertEqual(headers["Cache-Control"], "no-store")
        took = []
        self.assertIn("A red kettle (example.com)", screen_tools.read_screen(OWNER, {"document": "pictures"}, took.append))
        self.assertTrue(took)                                              # a website wrote that
        self.assertIn("pictures sent to their phone: 1", screen_text.front(OWNER))
        self.assertNotIn("kettle", screen_text.front(OWNER))
        self.assertEqual(self.post("/pictures", {"key": "0" * 12}), {"ok": False})
        self.assertEqual(self.post("/pictures", {"key": key}), {"ok": True})
        self.assertEqual(self.get("/pictures"), {"up": False})

    def test_only_this_persons_and_only_real_ids(self):
        theirs = self.shown("alex-phone")[0]["id"]
        for odd in (theirs, "../../household", "", "0" * 32):
            self.get(f"/picture?id={odd}", 404)
        self.off_the_menu("web_search")
        self.get("/pictures", 404)

    def test_they_come_down_after_a_day(self):
        pictures.put_up(OWNER, self.shown(), "red kettles", BOUND, now=time.time() - pictures.UP_S - 5)
        self.assertEqual(self.get("/pictures"), {"up": False})


# ---- panels and the first screen ----------------------------------------------------------------------------

class Panels(Phoned):
    def test_every_place_the_assistant_can_open_has_something_behind_it(self):
        with mock.patch.object(usage_meters, "latest", return_value=None):
            for which in ("weather", "scores", "news", "markets", "plan", "jobs"):
                got = self.get(f"/panel?which={which}")
                self.assertEqual((got["panel"], set(got)), (which, {"panel", "title", "when", "old", "none", "note", "sections"}))
                self.assertTrue(got["none"], which)                          # nothing has come in, and it says so
        self.assertEqual({k for k, v in ui_control.PLACES.items() if v[2] == "panels"}, {*screen_tools.PANELS})
        self.get("/panel?which=secrets", 404)

    def test_what_the_owner_follows_goes_to_another_adult_with_the_briefing(self):
        hh.answer("alex", on=["documents"])
        alexs = door_tests.APhone("Alex's phone", door_tests.ALEXS).paired("alex-phone")
        self.patch(phone_home, "_first_row", lambda which, now: [{"kind": which, "title": which, "text": "x", "open": {"what": which}}])
        glass = ui_control.OnPhone("alex-phone", self.screens.queue, lambda: next(p for p in devices.every() if p.id == alexs.id),
                                   lambda: ("", ""), lambda: "")
        for given in (False, True):
            if given:
                hh.answer("alex", on=["documents", "briefing"])
            for which in ("scores", "news", "markets"):
                self.get(f"/panel?which={which}", 200 if given else 404, phone=alexs)
                filled = cards.fill({"panel": which}, "alex-phone").get("unavailable")
                self.assertEqual(filled == dashboards.NOT_HERE["unavailable"], not given, which)
                self.assertEqual("isn't on this line" in glass.why_not("show", {"what": which}), not given, which)
            self.get("/panel?which=weather", phone=alexs)
            tiles = {t["kind"] for t in self.get("/home", phone=alexs)["tiles"]}
            self.assertEqual(("weather" in tiles, "scores" in tiles), (True, given))
            self.get("/panel?which=news")                                  # the owner's own, either way
            self.assertTrue(all(hh.sees_followed(line) for line in (OWNER, hh.MAC)))
        self.assertFalse(hh.sees_followed(None))

    def test_the_plan_and_jobs_only_with_their_items(self):
        self.off_the_menu("usage")
        self.off_the_menu("jobs")
        self.get("/panel?which=plan", 404)
        self.get("/panel?which=jobs", 404)
        for which in ("plan", "jobs"):
            self.assertEqual(screen_tools.read_screen(OWNER, {"document": which}), "That isn't shown here.")

    def test_the_plans_meters(self):
        now = time.time()
        read = {"at": now - 60, "five_hour": {"pct": 41, "resets": now + 60}, "week": {"pct": 20, "resets": now + 900},
                "age_s": 60, "stale": False}
        with mock.patch.object(usage_meters, "latest", return_value=read):
            rows = self.get("/panel?which=plan")["sections"][0]["rows"]
        self.assertEqual([(r["name"], r["full"]) for r in rows], [("Five-hour window", 0.41), ("Week", 0.2)])
        self.assertIn("41% used, starts again", rows[0]["text"])

    def test_the_jobs(self):
        add()
        got = self.get("/panel?which=jobs")["sections"][0]["rows"]
        self.assertEqual(got[0]["name"], "Gutter quotes")
        self.assertIn("Waiting its turn", got[0]["text"])
        self.assertIn("Gutter quotes: Waiting", screen_tools.read_screen(OWNER, {"document": "jobs"}))
        self.assertEqual(deferred.jobs("alex-phone"), [])


class FirstScreen(Phoned):
    def kinds(self):
        return [t["kind"] for t in self.get("/home")["tiles"]]

    def test_a_quiet_house_has_an_empty_one(self):
        with mock.patch.object(usage_meters, "latest", return_value=None):
            got = self.get("/home")
            self.assertEqual(got["tiles"], [])
            self.assertEqual(self.get(f"/home?have={got['mark']}"), {"mark": got["mark"], "same": True})

    def test_what_matters_in_order(self):
        asking = saved({**LIST, "asks": ["Which day?"]})
        brief = saved(BRIEFING, kind="briefing", by="program")
        up = saved({**LIST, "title": "Up now"})
        canvas.put_up(OWNER, up["id"], 1)
        messages.record(OWNER, "A message", "Its body")
        add()
        soon = time.time() + 1800
        with mock.patch.object(reminders, "coming", return_value=[{"at": soon, "title": "Bins out", "text": "x", "key": "k"}]), \
                mock.patch.object(usage_meters, "latest", return_value={"at": time.time(), "age_s": 1, "stale": False,
                                                                        "week": {"pct": 20, "resets": None}}):
            tiles = self.get("/home")["tiles"]
        self.assertEqual([t["kind"] for t in tiles], ["up", "questions", "briefing", "messages", "reminder", "jobs", "plan"])
        self.assertEqual([t["open"].get("id") for t in tiles[:3]], [up["id"], asking["id"], brief["id"]])
        self.assertEqual(tiles[1]["text"], "1 question waiting for your answer")
        self.assertEqual((tiles[4]["title"], tiles[5]["text"]), ("Bins out", "1 waiting"))
        for t in tiles:
            self.assertIn(t["open"]["what"], {**ui_control.PLACES, "document": 1})

    def test_only_what_the_menu_has_and_one_bad_file_costs_one_tile(self):
        canvas.put_up(OWNER, saved()["id"], 1)
        messages.record(OWNER, "A message", "Its body")
        with mock.patch.object(usage_meters, "latest", return_value=None):
            self.assertEqual(self.kinds(), ["up", "messages"])
            with mock.patch.object(phone_home, "_messages", side_effect=OSError):
                self.assertEqual(self.kinds(), ["up"])
            self.off_the_menu("documents")
            self.assertEqual(self.kinds(), ["messages"])

    def test_when_something_is(self):
        noon = time.mktime((2026, 12, 21, 12, 0, 0, 0, 0, -1))
        for hours, says in ((3, "3:00 PM"), (24, "tomorrow at 12:00 PM"), (72, "Thursday at 12:00 PM")):
            self.assertEqual(phone_home._day_clock(noon + hours * 3600, noon), says)


class FilledPanels(MorningCase):
    """The panels from made-up feeds, as the phone's rows and as the assistant reads them."""

    def test_rows_and_words_are_the_same(self):
        self.fetching()
        self.settings(weather=HOME, follow={"teams": ["nfl:101"], "topics": ["tech"], "tickers": ["EXMP"]})
        weather_here.refresh(NEWS_NOW)
        for panel in ("weather", "scores", "news", "markets"):
            with self.subTest(panel):
                if panel != "weather":
                    dashboards.refresh(panel, NEWS_NOW)
                got = dashboards.page(panel, NEWS_NOW)
                said = dashboards.words(got)
                self.assertIn(got["title"], said)
                self.assertTrue(got["sections"], got)
                for row in (r for s in got["sections"] for r in s["rows"]):
                    self.assertTrue(row["name"] and row["text"], row)
                    self.assertIn(f"{row['name']}: {row['text']}", said)
                    self.assertNotIn("http", row["text"])
        with self.assertRaises(ValueError):
            dashboards.page("secrets")

    def test_headlines_are_somebody_elses_words(self):
        took = []
        screen_tools.read_screen(OWNER, {"document": "news"}, took.append)
        self.assertEqual(took, ["the news"])
        screen_tools.read_screen(OWNER, {"document": "scores"}, took.append)
        self.assertEqual(len(took), 1)


# ---- what a phone is to do, on its way ------------------------------------------------------------------------

class OnItsWay(Phoned):
    def queued(self, do="show", what=None, **kw):
        return self.screens.queue.put(self.device, do, what or {"what": "weather"}, **kw)

    def test_fetched_done_and_answered(self):
        self.assertEqual(self.get("/screen?wait=0"), {"do": []})
        c = self.queued()
        self.assertEqual(self.get("/screen"), {"do": [{"id": c.id, "do": "show", "what": "weather"}]})
        self.assertEqual(self.post("/screen", {"id": c.id, "ok": True}), {"ok": True})
        self.assertEqual(c.answer.result(0), {"ok": True, "why": ""})
        self.assertEqual(self.post("/screen", {"id": c.id, "ok": False}), {"ok": False})        # only the first word counts

    def test_one_that_waits_hears_at_once(self):
        with mock.patch.object(screen_queue, "HOLD_S", 5):
            import threading
            began, timer = time.monotonic(), threading.Timer(0.2, self.queued)
            timer.start()
            self.assertEqual(len(self.get("/screen")["do"]), 1)
            self.assertLess(time.monotonic() - began, 3)

    def test_what_makes_no_sense(self):
        for odd in ({}, {"id": "x", "ok": True}, {"id": "0" * 16, "ok": "yes"}, {"id": "0" * 16, "ok": True, "page": "x"}):
            self.post("/screen", odd, 400)
        self.get("/screen?wait=2", 400)
        self.post("/showing", {"what": "somebody's secrets"}, 400)

    def test_what_it_has_open(self):
        self.post("/showing", {"what": "browser"})
        self.assertEqual(self.screens.queue.showing(self.device.id), {"what": "browser"})

    def test_one_phones_isnt_anothers(self):
        self.queued()
        other = APhone("Another").paired()
        self.assertEqual(self.get("/screen?wait=0", phone=other), {"do": []})
        self.assertEqual(len(self.get("/screen?wait=0")["do"]), 1)


class TheQueue(door_tests.Case):
    def setUp(self):
        super().setUp()
        self.at = 1000.0
        self.queue = screen_queue.Queue(lambda: self.at)
        APhone().paired()
        self.phone = devices.every()[0]

    def test_one_that_acts_is_handed_over_once_ever(self):
        c = self.queue.put(self.phone, "browser", {"act": "press"}, once=True)
        self.assertEqual(len(self.queue.hand_over(self.phone)), 1)
        for _ in range(5):
            self.at += 3
            self.assertEqual(self.queue.hand_over(self.phone), [])
        self.at += 60
        self.queue.hand_over(self.phone)
        self.assertFalse(c.answer.done())     # whoever sent it is still waiting for its word, and takes it back themselves
        self.queue.take_back(c)
        self.assertEqual(c.answer.result(0), {"ok": False, "why": "no_answer"})      # nobody knows
        late = self.queue.put(self.phone, "browser", {"act": "press"}, once=True)
        self.at += screen_queue.ACT_S + 1
        self.assertEqual(self.queue.hand_over(self.phone), [])
        self.assertIsNone(late.answer.result(0))                                     # it never had that one

    def test_one_that_shows_comes_again_until_it_has_it(self):
        self.queue.put(self.phone, "show", {"what": "news"})
        first = self.queue.hand_over(self.phone)
        self.assertEqual(self.queue.hand_over(self.phone), [])
        self.at += screen_queue.AGAIN_S
        self.assertEqual(self.queue.hand_over(self.phone), first)                    # the same id, so it's done once

    def test_the_newest_of_a_kind_and_a_few_at_most(self):
        old = self.queue.put(self.phone, "show", {"what": "news"})
        self.queue.put(self.phone, "show", {"what": "scores"})
        self.assertIsNone(old.answer.result(0))
        for n in range(9):
            self.queue.put(self.phone, "browser", {"act": "look", "n": n}, once=True)
        got = self.queue.hand_over(self.phone)
        self.assertEqual([g.get("n") for g in got], [4, 5, 6, 7, 8])

    def test_the_next_person_gets_nothing_of_the_last(self):
        c = self.queue.put(self.phone, "show", {"what": "news"})
        alex = devices.Phone(**{**self.phone.__dict__, "person": "alex", "tier": "adult"})
        self.assertEqual(self.queue.hand_over(alex), [])
        self.assertIsNone(c.answer.result(0))
        self.assertFalse(self.queue.answered(alex, c.id, {"ok": True}))


# ---- what the app says it is ------------------------------------------------------------------------------------

class PutAway(Phoned):
    def test_a_look_at_a_document_never_brings_back_one_put_away(self):
        rec = saved(LIST)
        canvas.put_up(OWNER, rec["id"], 1)
        was = canvas.on_screen(OWNER)
        canvas.take_down(OWNER)
        self.assertFalse(canvas.put_up(OWNER, rec["id"], 2, at=was[1]["at"]))
        self.assertIsNone(canvas.on_screen(OWNER))
        phone = next(p for p in devices.every() if p.id == self.device.id)
        with mock.patch.object(canvas, "on_screen", side_effect=[({**was[0], "version": 2}, was[1]), None]):
            self.assertEqual(self.screens._up(phone), {"up": False})


class TheApp(Phoned):
    def test_a_whole_page_full_of_long_links_gets_through(self):
        phone = next(p for p in devices.every() if p.id == self.device.id)
        c = self.screens.queue.put(phone, "browser", {"act": "look"}, once=True)
        self.assertEqual(self.screens.queue.hand_over(phone)[0]["id"], c.id)
        page = {"mark": "m", "url": "https://shop.example.com/", "text": "word " * 1600, "controls": [
            {"n": n, "kind": "link", "text": "t" * 200, "name": "n" * 200, "title": "u" * 200,
             "href": "https://shop.example.com/?" + "x" * 1970} for n in range(80)]}
        self.assertEqual(self.post("/screen", {"id": c.id, "ok": True, "page": page}), {"ok": True})
        self.assertEqual(len(phone_browser.shaped(c.answer.result(0)["page"])["controls"]), 80)

    def test_it_says_what_it_can_draw(self):
        self.assertFalse(app_versions.can(self.device.id, "documents"))
        got = self.post("/app", {**APP, "can": ["documents", "fly"]})
        self.assertEqual(set(got["blocks"]), {*canvas.BLOCK_TYPES, canvas.SECTION})
        self.assertTrue(app_versions.can(self.device.id, "documents"))
        self.assertFalse(app_versions.can(self.device.id, "fly"))
        self.assertEqual(app_versions.words(self.device.id), "app 1.0 (3)")
        for odd in ({}, {**APP, "version": "new"}, {**APP, "build": True}, {**APP, "build": 0}, {**APP, "can": "all"}):
            self.post("/app", odd, 400)

    def test_an_app_that_just_opened_has_no_page_open(self):
        browse_gate.page_read(OWNER, self.device.id)
        self.post("/app", APP)
        self.assertFalse(browse_gate.reading(OWNER))
        browse_gate.page_read(OWNER, "another phone")
        self.post("/app", APP)
        self.assertTrue(browse_gate.reading(OWNER))


# ---- the conversation and the phone's screen -------------------------------------------------------------------------

class InATurn(PhoneCase):
    """The whole way: the phone says something, the assistant uses its tools, and the phone does it."""

    async def open(self):
        self.stopping = asyncio.Event()
        self.screens = phone_screens.Screens()
        self.phones = phone_turns.Phones(main.conversation_tools, self.wake, self.screens)
        self.running = asyncio.ensure_future(self.phones.run(self.stopping))
        await asyncio.sleep(0)
        self.door = phone_door.Server(0, ME, phone_door.ROUTES + self.phones.routes() + self.screens.routes()
                                      + phone_browser.routes())

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.patch(ui_control, "SHOW_WAIT_S", 0.3)
        await self.say("hi")
        self.device = self.line.phone
        devices.note(self.device.id, app={"version": "1.0", "build": 3, "can": CAN})

    @property
    def glass(self):
        return self.line.desk.phone

    async def does_it(self, ok=True):
        """The app takes one and says how it went."""
        while True:
            got = self.screens.queue.hand_over(self.device)
            if got:
                self.screens.queue.answered(self.device, got[0]["id"], {"ok": ok, "why": ""})
                return got[0]
            await asyncio.sleep(0.01)

    def turn(self, words="show me"):
        return lambda: (words, "")

    async def show(self, **kw):
        return await asyncio.to_thread(screen_tools.show_document, OWNER, self.turn(), dict(LIST), self.glass, **kw)

    async def test_the_phones_line_has_a_phones_tools(self):
        self.assertLessEqual({"phone", "browser", "pictures", "documents", "screen"}, set(self.line.desk.brain._servers))
        self.assertEqual(set(main.conversation_tools(hh.MAC)) & {"phone", "browser"}, set())
        self.assertIsNone(self.line.desk.phone.queue.showing(self.device.id).get("what"))
        told = desk.instruction(OWNER)
        for bit in ("show_document", "show_on_phone", "the browser tool", "point at it, ask them"):
            self.assertIn(bit, told)
        self.assertNotIn("show_on_phone", desk.instruction(hh.MAC))

    async def test_a_document_goes_to_the_phone_in_their_hand(self):
        app = asyncio.ensure_future(self.does_it())
        said = await self.show()
        self.assertIn("The document: up on their phone.", said)
        rec = canvas.on_screen(OWNER)[0]
        got = await app
        self.assertEqual((got["do"], got["what"], got["document"]), ("show", "document", rec["id"]))

    async def test_on_its_way_isnt_up(self):
        self.assertIn("on its way to their phone, which hasn't said it's up", await self.show())
        self.assertIsNotNone(canvas.on_screen(OWNER))
        self.assertEqual(len(self.screens.queue.hand_over(self.device)), 1)          # and still there for it

    async def test_an_app_that_cant_isnt_sent_any(self):
        for app, says in (({"version": "1.0", "build": 2, "can": ["panels"]}, "can't show documents yet"), ({}, "hasn't said what it can show")):
            devices.note(self.device.id, app=app)
            said = await self.show()
            self.assertIn("not up anywhere", said)
            self.assertIn(says, said)
            self.assertIsNone(canvas.on_screen(OWNER))
        self.assertEqual(self.screens.queue.hand_over(self.device), [])

    async def test_putting_it_away_and_changing_it_only_reach_an_open_one(self):
        rec = saved({**LIST, "asks": ["Pack the tent?"]})
        canvas.put_up(OWNER, rec["id"], 1)
        given = {"document": rec["id"], "questions": [1], "answer": "yes", "version": 1}
        await asyncio.to_thread(screen_tools.settle_questions, OWNER, self.turn("yes"), given, self.glass)
        self.assertEqual(self.screens.queue.hand_over(self.device), [])              # they're somewhere else in the app
        self.assertEqual(canvas.on_screen(OWNER)[1]["version"], 2)
        self.screens.queue.shows(self.device, {"what": "document"})
        await asyncio.to_thread(screen_tools.take_down, OWNER, self.turn("take that down"), self.glass)
        got = self.screens.queue.hand_over(self.device)
        self.assertEqual([(g["do"], g["what"]) for g in got], [("close", "document")])

    async def test_put_away_before_it_came_up_it_never_does(self):
        await self.show()                                                            # on its way, never handed over
        said = await asyncio.to_thread(screen_tools.take_down, OWNER, self.turn("never mind"), self.glass)
        self.assertIn("Taken off", said)
        self.assertEqual(self.screens.queue.hand_over(self.device), [])
        await self.show()
        self.assertEqual(len(self.screens.queue.hand_over(self.device)), 1)          # the phone may have it, and hasn't said
        await asyncio.to_thread(screen_tools.take_down, OWNER, self.turn("close it"), self.glass)
        self.assertEqual([g["do"] for g in self.screens.queue.hand_over(self.device)], ["close"])
        self.screens.queue.now = lambda: time.monotonic() + screen_queue.AGAIN_S + 1
        self.assertNotIn("show", [g["do"] for g in self.screens.queue.hand_over(self.device)])

    async def test_the_apps_own_screens(self):
        tools = self.tools(lambda: ui_control.server(self.glass))
        guard = self.line.desk.brain.guard
        guard.begin("")
        self.assertIn("Not done", await tools("show_on_phone", what="weather"))
        guard.begin("show me the weather")
        app = asyncio.ensure_future(self.does_it())
        self.assertIn("The weather: up on their phone", await tools("show_on_phone", what="weather"))
        self.assertEqual((await app)["what"], "weather")
        self.assertIn("no screen by that name", await tools("show_on_phone", what="settings"))
        self.assertIn("hasn't said what it has open", await tools("phone_screen"))
        self.screens.queue.shows(self.device, {"what": "scores"})
        self.assertIn("the scores open", await tools("phone_screen"))
        self.assertIn("Their phone last said it has the scores open.", await asyncio.to_thread(self.line.desk._front, "hello", False))
        d = json_state.read(hh.path(), {})
        d["lines"][OWNER]["on"].remove("usage")
        hh.save(d)
        self.assertIn("isn't on this line", await tools("show_on_phone", what="plan"))

    def tools(self, make):
        """The tools of a server, called the way Claude would."""
        with mock.patch("claude_agent_sdk.create_sdk_mcp_server", side_effect=lambda **kw: kw["tools"]):
            them = {t.name: t for t in make()}

        async def call(name, **given):
            return (await them[name].handler(given))["content"][0]["text"]
        return call

    async def test_pictures_show_on_the_phone(self):
        on = phone_screens.pictures_on(self.glass)
        them = [pictures._keep(OWNER, b"\xff\xd8", 10, 10, "A kettle", "example.com")]
        self.assertEqual(on["why_not"](), "")
        app = asyncio.ensure_future(self.does_it())
        self.assertEqual(await on["show"](them, "kettles"), "up on their phone")
        self.assertEqual((await app)["key"], pictures.up(OWNER)["key"])
        with mock.patch.object(phone_screens, "PICTURES_WAIT_S", 0.05):
            self.assertIn("on their way", await on["show"](them, "kettles"))
        devices.note(self.device.id, app={"version": "1.0", "build": 2, "can": []})
        self.assertIn("can't show pictures yet", on["why_not"]())

    async def test_nobody_else_gets_the_browser(self):
        for tool in ("mcp__phone__show_on_phone", "mcp__browser__browser"):
            self.assertEqual(lockdown.refused(OWNER, tool), "")
            self.assertTrue(lockdown.refused("nobody", tool))
        for line in (hh.MAC, "alex-phone", "robin-tablet", "jo-phone"):
            self.assertTrue(lockdown.refused(line, "mcp__browser__browser"), line)


# ---- a diagram ----------------------------------------------------------------------------------------------------

class Diagrams(unittest.TestCase):
    def check(self, **b):
        return canvas.check({"title": "x", "blocks": [{"type": "diagram", **b}]})["blocks"][0]

    def test_whats_kept_and_what_isnt(self):
        got = self.check(layers=[{"title": "Top", "boxes": ["One", {"label": "Two", "note": "https://example.com/x here", "x": 5, "tone": "key"}]},
                                 {"boxes": [{"label": "Three"}]}],
                         links=[{"from": "one", "to": "THREE", "label": "then"}, {"from": "One", "to": "Three"}])
        self.assertEqual(got, {"type": "diagram", "layers": [
            {"title": "Top", "boxes": [{"label": "One"}, {"label": "Two", "note": "here", "tone": "key"}]},
            {"title": "", "boxes": [{"label": "Three"}]}], "links": [{"from": "One", "to": "Three", "label": "then"}]})

    def test_refused_with_why(self):
        two = [{"boxes": ["A", "B"]}]
        for b, why in (({}, "1 to 6 layers"), ({"layers": [{"boxes": []}]}, "1 to 6 boxes"), ({"layers": [{"boxes": ["A", "a"]}]}, "both called"),
                       ({"layers": [{"boxes": [{"label": ""}]}]}, "needs a label"), ({"layers": [{"boxes": [{"label": "A", "tone": "pink"}]}]}, "tone"),
                       ({"layers": two, "links": [{"from": "A", "to": "C"}]}, "one box's label"),
                       ({"layers": two, "links": [{"from": "A", "to": "a"}]}, "one box's label"),
                       ({"layers": [{"boxes": [f"{n}{m}" for m in range(6)]} for n in range(5)]}, "24 boxes")):
            with self.assertRaises(canvas.Refused, msg=str(b)) as e:
                self.check(**b)
            self.assertIn(why, str(e.exception))

    def test_the_layouts_promises(self):
        """Made-up diagrams of every shape: nothing outside, nothing over anything, no two arrows on each other."""
        dice = random.Random(7)
        words = "go stop kettle calendar reminders background conversation supercalifragilisticexpialidocious notes x".split()
        for n in range(300):
            names, layers = itertools.count(), []
            for _ in range(dice.randint(1, 6)):
                layers.append({"title": " ".join(dice.sample(words, dice.randint(0, 3)))[:40], "boxes": [
                    {"label": f"{next(names)} " + " ".join(dice.choices(words, k=dice.randint(1, 3)))[:36],
                     **({"note": " ".join(dice.choices(words, k=6))[:80]} if dice.random() < 0.4 else {})}
                    for _ in range(dice.randint(1, 4))]})
            every = [b["label"] for la in layers for b in la["boxes"]]
            links = [{"from": a, "to": b, "label": dice.choice(["", "then", "a longer label here"])}
                     for a, b in (dice.sample(every, 2) for _ in range(dice.randint(0, 12)))] if len(every) > 1 else []
            d = self.check(layers=layers, links=links)
            for width in (canvas_draw.NARROW, canvas_draw.WIDE):
                with self.subTest(n=n, width=width):
                    self.sound(d, canvas_draw.layout(d, width))

    def sound(self, d, got):
        boxes = got["boxes"]
        self.assertEqual(len(boxes), sum(len(la["boxes"]) for la in d["layers"]))
        self.assertEqual(len(got["arrows"]) + len(got["also"]), len(d.get("links") or []))
        for b in boxes:
            self.assertTrue(0 <= b["x"] and b["x"] + b["w"] <= got["width"] and 0 <= b["y"] and b["y"] + b["h"] <= got["height"])
            self.assertLessEqual(18 * len(b["lines"]) + 16 * len(b["note"]), b["h"])
            self.assertTrue(all(len(x) * 7.6 <= b["w"] - 19 for x in b["lines"]), b)
        for a, b in itertools.combinations(boxes, 2):
            self.assertTrue(a["x"] + a["w"] <= b["x"] or b["x"] + b["w"] <= a["x"] or a["y"] + a["h"] <= b["y"] or b["y"] + b["h"] <= a["y"])
        flat, up = [], []
        for i, a in enumerate(got["arrows"]):
            (x1, y1), (x2, y2) = a["points"][0], a["points"][-1]
            ends = [[b for b in boxes if b["x"] <= x <= b["x"] + b["w"] and y in (b["y"], b["y"] + b["h"])] for x, y in ((x1, y1), (x2, y2))]
            self.assertTrue(all(len(e) == 1 for e in ends), a)              # each end is on one box's edge
            for (xa, ya), (xb, yb) in itertools.pairwise(a["points"]):
                self.assertTrue(xa == xb or ya == yb)
                for b in boxes:                                            # and nothing on the way runs through one
                    self.assertFalse(max(xa, xb) > b["x"] and min(xa, xb) < b["x"] + b["w"] and max(ya, yb) > b["y"] + 1
                                     and min(ya, yb) < b["y"] + b["h"] - 1, (a, b))
                (up if xa == xb else flat).append((i, xa if xa == xb else ya, *sorted((ya, yb) if xa == xb else (xa, xb))))
            half = len(a["label"]) * 6.7 / 2
            self.assertTrue(a["x"] - half >= 0 and a["x"] + half <= got["width"], a)
        for them in (flat, up):
            for (i, at, lo, hi), (j, bt, lo2, hi2) in itertools.combinations(them, 2):
                self.assertFalse(i != j and at == bt and lo < hi2 and lo2 < hi, (at, lo, hi, lo2, hi2))


if __name__ == "__main__":
    unittest.main()
