# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setup's extras: the premium voice, the weather's town, what to follow, the
alert email with its test, and the morning recap. Nothing here goes out to the
internet, sends an email or makes a sound: every service is a stand-in."""
import hashlib
import io
import json
import shutil
import smtplib
import ssl
import time
import unittest
import zipfile
from datetime import datetime
from pathlib import Path
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests.test_setup import FAKE_KEY
from tests.test_setup_questions import Flow

import httpx
import numpy as np

from assistant import (
    alerts, config, credentials, dash_scores, dashboards, downloads, hooks, household as hh, looks, models, morning_recap, mouth,
    orb_controls, place_lookup, premium_voice, private_logs, setup, setup_engine as engine, setup_extras, setup_record,
    setup_steps, setup_window as sw, voice_samples, weather_here)

ADDRESS = "sam@gmail.example.com"


def reply(code=200, **data):
    return httpx.Response(code, json=data, request=httpx.Request("GET", "https://example.com"))


def place(name, region, country="United States", code="US", lat=40.123, lon=-80.456, county="", kind="PPL"):
    return {"name": name, "admin1": region, "admin2": county, "country": country, "country_code": code, "latitude": lat,
            "longitude": lon, "feature_code": kind}


SPRINGFIELDS = [place("Springfield", "Missouri", county="Greene"), place("Springfield", "Illinois", county="Sangamon"),
                place("Springfield Airport", "Illinois", kind="AIRP")]


class Extras(Flow):
    """Somebody who has come as far as the extras."""

    def setUp(self):
        super().setUp()
        self.run_it(self.up_to("weather")[0], keys=["", "", ""])

    def patch(self, *a, **k):
        p = mock.patch.object(*a, **k)
        self.addCleanup(p.stop)
        return p.start()

    def told(self, s):
        """All the assistant can know of what's being asked."""
        return json.dumps(sw._for_the_assistant("asking", s.step.name, s.question))


# ---- where a town is ----------------------------------------------------------------------------------

class Places(unittest.TestCase):
    def find(self, typed, *rows):
        with mock.patch.object(httpx, "get", side_effect=[reply(results=r) for r in rows]) as asked:
            got, self.missed = place_lookup.find(typed)
        self.sent = [c.kwargs["params"]["name"] for c in asked.call_args_list]
        return [(p.name, p.region) for p in got]

    def test_the_state_puts_the_right_one_first_and_isnt_sent(self):
        self.assertEqual(self.find("Springfield", SPRINGFIELDS), [("Springfield", "Missouri"), ("Springfield", "Illinois")])
        for typed in ("Springfield, IL", "Springfield, illinois", "Springfield, Illinois, USA"):
            self.assertEqual(self.find(typed, SPRINGFIELDS), [("Springfield", "Illinois")], typed)
            self.assertEqual(self.sent, ["Springfield"])
        self.assertEqual(self.find("Springfield IL", [], SPRINGFIELDS), [("Springfield", "Illinois")])
        two = [place("Fargo", "North Dakota"), place("Fargo", "Oklahoma")]
        self.assertEqual(self.find("Fargo, ND", two), [("Fargo", "North Dakota")])
        self.assertEqual(self.find("Fargo North Dakota", [], [], two), [("Fargo", "North Dakota")])
        self.assertEqual((self.find("Fargo Nowhere", [], two), self.missed), ([], ""))
        self.assertEqual(self.find("12345-6789", SPRINGFIELDS)[0], ("Springfield", "Missouri"))
        self.assertEqual(self.sent, ["12345"])                              # the last four say which street
        self.assertEqual(self.find("Nowhere", []), [])

    def test_only_a_town_and_its_middle_come_back(self):
        with mock.patch.object(httpx, "get", return_value=reply(results=[
                place("São <b>Paulo</b>", "São Paulo", "Brazil", "BR", -23.547, -46.636), place("x", "y", lat=True),
                place("far", "off", lat=400), "nonsense"])):
            got, _ = place_lookup.find("Sao Paulo")
        self.assertEqual([(p.called, p.lat, p.lon, p.code) for p in got], [("Sao Paulo, Sao Paulo", -23.55, -46.64, "BR")])

    def test_a_region_however_its_written(self):
        many = [place("Neustadt", "Hesse", "Germany", "DE", lat=n) for n in range(1, 10)] + [
            place("Neustadt", "Baden-W\u00fcrttemberg", "Germany", "DE")]
        for typed in ("Neustadt, Baden-W\u00fcrttemberg", "Neustadt, baden wurttemberg", "Neustadt, Baden"):
            self.assertEqual((self.find(typed, many), self.missed), ([("Neustadt", "Baden-Wurttemberg")], ""), typed)
        self.assertEqual((len(self.find("Neustadt, Bavaria", many)), self.missed), (place_lookup.MOST, "Bavaria"))
        two = [place("London", "England", "United Kingdom", "GB"), place("London", "Ontario", "Canada", "CA")]
        self.assertEqual(self.find("London, ON", two), [("London", "Ontario")])
        self.assertEqual(self.find("London, UK", two), [("London", "England")])

    def test_every_letter_is_kept(self):
        for typed, plain in (("\u0141\u00f3d\u017a", "Lodz"), ("Troms\u00f8", "Tromso"), ("Diyarbak\u0131r", "Diyarbakir"),
                             ("Gie\u00dfen", "Giessen"), ("M\u00fcnchen", "Munchen")):
            self.assertEqual(place_lookup._plain(typed), plain)

    def test_no_answer(self):
        page = httpx.Response(200, text="<html>", request=httpx.Request("GET", "https://example.com"))
        for bad in (httpx.ConnectError("no"), reply(500), page):
            with mock.patch.object(httpx, "get", side_effect=[bad]), self.assertRaises(place_lookup.NoAnswer):
                place_lookup.find("Springfield")

    def test_a_street_address_is_told_from_a_town(self):
        for typed in ("5 Main Street", "5 Main St, Springfield", "5b Main Road", "Main Street 5", "5 N Main St", "5 E 4th St, Springfield",
                      "5 W. Elm Street", "5 St James Road", "5 4th St", "5 Rd"):
            self.assertTrue(place_lookup.a_street(typed), typed)
        for typed in ("Springfield", "Springfield, IL", "12345", "12345-6789", "SW1A 1AA", "K1A 0B1", "St. Louis", "1012 AB", "110 00", "100-0001"):
            self.assertFalse(place_lookup.a_street(typed), typed)


class Weather(Extras):
    def setUp(self):
        super().setUp()
        self.find = self.patch(place_lookup, "_ask", return_value=SPRINGFIELDS)
        self.fetched = self.patch(weather_here, "refresh", return_value={"ok": True})
        self.patch(morning_recap, "_weather_line", return_value="It's 40 degrees at home.")

    def test_a_town_picked_from_two(self):
        s = self.session("weather")
        with self.assertRaises(engine.DoesntFit) as no:
            s.answer("5 Main Street, Springfield")
        self.assertIn("doesn't need your address", str(no.exception))
        self.find.assert_not_called()
        s.answer("Springfield")
        self.assertEqual(len(s.question.picks), 3)
        for private in ("Illinois", "Missouri", "Greene"):
            self.assertNotIn(private, self.told(s))
        self.assertIsNone(weather_here.home())
        s.answer("2")
        self.assertEqual(s.question.keep, "f")
        s.answer("")
        self.assertIsNone(s.question)
        self.assertEqual(config.load()["weather"], {"place": "Springfield, Illinois", "lat": 40.12, "lon": -80.46, "units": "f",
                                                    "contact": ""})
        self.fetched.assert_called_once_with(force=True)
        self.assertIn("It's 40 degrees at home.", self.said)
        self.assertEqual(setup_extras.weather_now({}), "Springfield, Illinois")
        s.close()
        self.through("weather", "", "celsius")                               # only what it's told in
        self.assertEqual((config.load()["weather"]["place"], config.load()["weather"]["units"]), ("Springfield, Illinois", "c"))
        self.through("weather", "", "")
        self.assertEqual(config.load()["weather"]["units"], "c")
        self.through("weather", "none")
        self.assertIsNone(weather_here.home())

    def test_not_found_not_reached_and_none_of_these(self):
        s = self.session("weather")
        self.find.side_effect = place_lookup.NoAnswer("x")
        s.answer("Springfield")
        self.assertIn("couldn't be reached", s.question.about[0])
        self.find.side_effect, self.find.return_value = None, []
        s.answer("Sprngfeld")
        self.assertIn("Sprngfeld", s.question.about[0])
        self.assertNotIn("Sprngfeld", self.told(s))
        self.find.return_value = [place("Paris", "Ile-de-France", "France", "FR")]
        s.answer("Paris")
        s.answer("none of these")
        self.assertEqual(s.question.key, "weather")
        s.answer("Paris")
        s.answer("paris, ile-de-france")
        self.assertEqual(s.question.keep, "c")
        s.answer("")
        self.assertIsNone(s.question)
        self.assertEqual(config.load()["weather"]["units"], "c")


# ---- the premium voice ----------------------------------------------------------------------------------

VOICES = [{"voice_id": "premade00001", "name": "Rachel", "category": "premade", "labels": {"gender": "female", "accent": "American"}},
          {"voice_id": "mine00000001", "name": "Uncle Bob Jr.", "category": "cloned", "labels": None},
          {"voice_id": "mine00000002", "name": "Rachel", "category": "generated"}, {"voice_id": "../../etc", "name": "odd"}]


class TheirVoices(unittest.TestCase):
    def ask(self, answer):
        with mock.patch.object(httpx, "get", side_effect=[answer]) as asked:
            try:
                return premium_voice.voices(FAKE_KEY)
            finally:
                self.assertEqual(asked.call_args.kwargs["headers"], {"xi-api-key": FAKE_KEY})
                self.assertFalse(asked.call_args.kwargs["follow_redirects"])       # the key goes nowhere else

    def test_their_own_first(self):
        got = self.ask(reply(voices=VOICES))
        self.assertEqual([(v.id, v.name, v.says) for v in got], [
            ("mine00000001", "Uncle Bob Jr.", "yours"), ("mine00000002", "Rachel", "yours"),
            ("premade00001", "Rachel", "female, american")])

    def test_more_than_a_page_of_them(self):
        def page(url, params, **_):
            n = int(params.get("next_page_token", 0))
            rows = [{"voice_id": f"voice{n:05}{i:05}", "name": f"V{n}-{i}", "category": "cloned" if n else "premade"} for i in range(100)]
            return reply(voices=rows, has_more=True, next_page_token=str(n + 1))
        with mock.patch.object(httpx, "get", side_effect=page) as asked:
            got = premium_voice.voices(FAKE_KEY)
        self.assertEqual((asked.call_count, len(got), got[0].name), (premium_voice.PAGES, premium_voice.MOST, "V1-0"))

    def test_what_went_wrong_in_words(self):
        for answer, words in (
                (reply(401, detail={"status": "invalid_api_key"}), "doesn't know that key"),
                (reply(401, detail={"status": "missing_permissions"}), "isn't allowed"), (reply(401, detail="x"), "doesn't know"),
                (reply(500), "error (500)"), (httpx.ConnectError("no"), "couldn't be reached"), (reply(voices=[]), "no voice"),
                (reply(voices="x"), "doesn't understand")):
            with self.assertRaises(premium_voice.NoVoices) as no:
                self.ask(answer)
            self.assertIn(words, str(no.exception))

    def test_hearing_one(self):
        with mock.patch.object(orb_controls, "was_muted", return_value=False) as muted, \
                mock.patch.object(voice_samples, "to_the_speaker") as out, \
                mock.patch.object(mouth, "stream_elevenlabs", return_value=iter([np.ones(3, np.int16)] * 2)) as made:
            premium_voice.play("mine00000001", FAKE_KEY, "Hi.")
            self.assertEqual((made.call_args.args[0], made.call_args.args[1], made.call_args.args[3]), ("Hi.", FAKE_KEY, "mine00000001"))
            self.assertEqual((len(out.call_args.args[0]), out.call_args.args[2]), (6, mouth.EL_RATE))
            for code, words in ((401, "allowance"), (402, "plan"), (403, "plan"), (500, "500")):
                r = reply(code)
                made.side_effect = httpx.HTTPStatusError("x", request=r.request, response=r)
                with self.assertRaisesRegex(engine.Problem, words):
                    premium_voice.play("mine00000001", FAKE_KEY, "Hi.")
            muted.return_value, made.side_effect = True, AssertionError
            with self.assertRaisesRegex(engine.Problem, "muted"):
                premium_voice.play("mine00000001", FAKE_KEY, "Hi.")


class PremiumVoice(Extras):
    def setUp(self):
        super().setUp()
        self.voices = self.patch(httpx, "get", side_effect=lambda *a, **k: reply(voices=VOICES))
        self.ffmpeg = self.patch(models, "bring_ffmpeg")

    def now(self):
        el = config.load()["elevenlabs"]
        return el["enabled"], el["voice_id"], el["voice_note"]

    def test_from_the_key_to_the_voice(self):
        s = self.session("premium voice")
        s.answer("yes")
        self.assertNotIn("web search", self.told(s))
        s.answer(FAKE_KEY)
        self.ffmpeg.assert_called_once()
        self.assertEqual([p.words()[0] for p in s.question.picks], ["Uncle Bob Jr", "Rachel", "Rachel (2)", "look again"])
        self.assertNotIn("Rachel", self.told(s))
        self.assertEqual((self.now()[0], credentials.get("elevenlabs")), (False, ""))        # nothing until it's picked
        with mock.patch.object(premium_voice, "play") as play:
            s.question.play("mine00000002", None)
        self.assertEqual(play.call_args.args[:2], ("mine00000002", FAKE_KEY))
        self.assertIn("Juniper", play.call_args.args[2])
        s.answer("look again")
        s.answer("uncle bob jr.")
        self.assertIsNone(s.question)
        self.assertEqual(self.now(), (True, "mine00000001", "Uncle Bob Jr."))
        self.assertEqual(credentials.get("elevenlabs"), FAKE_KEY)
        self.assertIn(("key", "ElevenLabs key"), [(e["kind"], e["name"]) for e in setup_record.added()])
        self.assertNotIn(FAKE_KEY, " ".join(self.said))
        s.close()
        self.through("premium voice", "", "", "")                             # Return all the way keeps it
        self.assertEqual(self.now(), (True, "mine00000001", "Uncle Bob Jr."))
        self.through("premium voice", "no", "yes")
        self.assertEqual((self.now()[0], credentials.get("elevenlabs")), (False, ""))

    def test_a_key_they_dont_know_and_no_key(self):
        self.voices.side_effect = [reply(401, detail={"status": "invalid_api_key"}), reply(voices=VOICES)]
        s = self.session("premium voice")
        s.answer("yes")
        s.answer(FAKE_KEY)
        self.assertIn("doesn't know that key", s.question.about[0])
        s.answer("")
        self.assertIsNone(s.question)
        self.assertEqual((s.left, self.now()[0], credentials.get("elevenlabs")), (["premium voice"], False, ""))
        self.ffmpeg.assert_not_called()

    def test_ffmpeg_not_coming_changes_nothing(self):
        self.ffmpeg.side_effect = downloads.Failed("ffmpeg couldn't be downloaded")
        s = self.through("premium voice", "yes", FAKE_KEY)
        self.assertEqual((s.left, self.now()[0], credentials.get("elevenlabs")), (["premium voice"], False, ""))
        self.assertIn("ffmpeg couldn't be downloaded. Nothing is changed.", self.said)

    def test_offline_with_the_saved_key_keeps_it_on(self):
        credentials.put("elevenlabs", FAKE_KEY)
        config.apply(elevenlabs={"enabled": True, "voice_id": "mine00000001", "voice_note": "Bob"})
        self.voices.side_effect = httpx.ConnectError("no")
        s = self.through("premium voice", "", "")
        self.assertEqual((s.left, self.now()), ([], (True, "mine00000001", "Bob")))

    def test_one_thats_gone_from_the_account_can_stay(self):
        credentials.put("elevenlabs", FAKE_KEY)
        config.apply(elevenlabs={"enabled": True, "voice_id": "gone00000001", "voice_note": "Old one"})
        self.through("premium voice", "", "", "")
        self.assertEqual(self.now(), (True, "gone00000001", "Old one"))

    def test_the_program_starts_again_for_it(self):
        before = setup_steps.at_start()
        config.apply(elevenlabs={"enabled": True})
        self.assertNotEqual(setup_steps.at_start(), before)

    def test_typed_the_list_has_numbers(self):
        with mock.patch.object(premium_voice, "voices", return_value=[premium_voice.Voice("mine00000001", "Bob", "")]):
            code, said = self.run_it(["yes", "1"], keys=[FAKE_KEY], argv=["open", "premium voice"])
        self.assertEqual(code, 0, said)
        self.assertIn(" 1. Bob", said)
        self.assertNotIn(FAKE_KEY, said)
        self.assertEqual(self.now()[1], "mine00000001")


class Ffmpeg(unittest.TestCase):
    """The one setup brings for it: a pinned file out of a pinned package."""

    def setUp(self):
        self.addCleanup(shutil.rmtree, models.FOLDER, ignore_errors=True)
        self.inside = b"a made up program"
        package = io.BytesIO()
        with zipfile.ZipFile(package, "w") as z:
            z.writestr(models.FFMPEG_INSIDE, self.inside)
        p = mock.patch.object(downloads, "fetch",
                              side_effect=lambda url, want, to, most: private_logs.write_bytes(to, package.getvalue()))
        self.fetch = p.start()
        self.addCleanup(p.stop)

    def bring(self, **how):
        with mock.patch.object(models, "FFMPEG_SHA256", hashlib.sha256(self.inside).hexdigest()):
            return models.bring_ffmpeg(say=lambda _: None, **how)

    def test_it_comes_once_and_only_its_owner_may_run_it(self):
        here = self.bring()
        self.assertEqual((here.read_bytes(), here.stat().st_mode & 0o777), (self.inside, 0o700))
        self.assertEqual([p.name for p in here.parent.iterdir() if not p.name.startswith(".")], ["ffmpeg"])
        self.bring()
        self.bring(check=True)
        self.assertEqual(self.fetch.call_count, 1)
        here.write_bytes(b"something else")
        self.assertEqual(self.bring(check=True).read_bytes(), self.inside)
        with mock.patch.object(models, "ffmpeg", return_value=here):
            models.clear_old()                                                # an update leaves it be
        self.assertTrue(here.exists())

    def test_the_wrong_one_is_never_kept(self):
        with self.assertRaisesRegex(downloads.Failed, "ffmpeg wasn't the file"):
            models.bring_ffmpeg(say=lambda _: None)
        self.assertFalse(models.ffmpeg().exists())
        self.assertRegex(models.FFMPEG_PACKAGE + models.FFMPEG_SHA256, r"^[0-9a-f]{128}$")

    def test_its_only_missed_when_its_used(self):
        self.addCleanup(config.change, elevenlabs={"enabled": False})
        with mock.patch.object(downloads, "fetch", side_effect=lambda url, want, to, most: private_logs.write(to, "x")), \
                mock.patch.object(models, "bring_ffmpeg") as bring, mock.patch("builtins.print"):
            models.main([])
            bring.assert_not_called()
            self.assertFalse(models.missing())
            config.change(elevenlabs={"enabled": True})
            self.assertTrue(models.missing())
            models.main([])
            bring.assert_called_once()


# ---- what to follow ---------------------------------------------------------------------------------------

class Follow(Extras):
    def setUp(self):
        super().setUp()
        every = ("Capital Foxes", "Capital Cats", "Ohio Bears")
        self.teams = self.patch(dashboards, "find_team", side_effect=lambda league, words: [
            {"id": str(n), "name": name, "follow": f"{league}:{n}"} for n, name in enumerate(every, 1)
            if words.lower() in name.lower()])
        self.unknown = self.patch(setup_extras, "_unknown", return_value=[])
        self.refresh = self.patch(dashboards, "refresh", return_value={"ok": 3, "failed": 0})

    def test_all_three(self):
        s = self.session("what to follow")
        self.assertNotIn("start over", [p.words()[0] for p in s.question.picks])
        for a in ("nfl", "ohio", "nba", "capital"):
            s.answer(a)
        self.assertNotIn("Capital", self.told(s))
        s.answer("capital cats")
        self.assertIn("Ohio Bears, Capital Cats", s.question.about[0])
        self.assertNotIn("Ohio", self.told(s))
        for a in ("mlb", "", "that's all", "Tech and world news", "aapl, $msft brk-b"):
            s.answer(a)
        self.assertIsNone(s.question)
        self.assertEqual(config.load()["follow"], {"teams": ["nfl:3", "nba:2"], "topics": ["tech", "world"],
                                                   "tickers": ["AAPL", "MSFT", "BRK.B"]})
        self.unknown.assert_called_once_with(["AAPL", "MSFT", "BRK.B"])
        self.refresh.assert_called_once_with("scores")
        self.assertEqual(setup_extras.follow_now({}), "2 teams, 2 news topics, 3 stocks")

    def test_nothing_is_saved_until_the_end_and_return_keeps_it_all(self):
        config.apply(follow={"teams": ["nfl:3"], "topics": ["science"], "tickers": ["AAPL"]})
        self.through("what to follow", "", "", "")
        self.assertEqual(config.load()["follow"], {"teams": ["nfl:3"], "topics": ["science"], "tickers": ["AAPL"]})
        self.unknown.assert_not_called()
        self.refresh.assert_not_called()
        s = self.session("what to follow")
        for a in ("start over", "", "none"):
            s.answer(a)
        self.assertEqual(config.load()["follow"]["teams"], ["nfl:3"])
        s.answer("none")
        self.assertEqual(config.load()["follow"], {"teams": [], "topics": [], "tickers": []})

    def test_one_by_itself(self):
        config.apply(follow={"teams": ["nfl:3"]})
        self.assertEqual(self.run_it(["AAPL"], argv=["open", "stocks"])[0], 0)
        self.assertEqual((config.load()["follow"]["teams"], config.load()["follow"]["tickers"]), (["nfl:3"], ["AAPL"]))

    def test_what_isnt_there(self):
        s = self.session("what to follow")
        s.answer("nfl")
        s.answer("zebras")
        self.assertIn("no NFL team with", s.question.about[0])
        for a in ("nfl", "capital", "none of these"):
            s.answer(a)
        self.assertNotIn("start over", [p.words()[0] for p in s.question.picks])
        self.teams.side_effect = httpx.ConnectError("no")
        s.answer("nfl")
        s.answer("ohio")
        self.assertIn("couldn't be reached", s.question.about[0])
        s.answer("")
        with self.assertRaises(engine.DoesntFit):
            s.answer("gossip")
        s.answer("")
        for bad in ("waytoolong", "a/b", ", ".join(f"A{n}" for n in range(21))):
            with self.assertRaises(engine.DoesntFit):
                s.answer(bad)
        self.unknown.return_value = ["ZZZZ"]
        s.answer("AAPL, ZZZZ")
        self.assertIn("ZZZZ", s.question.about[0])
        self.assertNotIn("ZZZZ", self.told(s))
        self.unknown.side_effect = httpx.ConnectError("no")
        s.answer("AAPL")
        self.assertIsNone(s.question)
        self.assertEqual(config.load()["follow"]["tickers"], ["AAPL"])

    def test_more_saved_than_it_can_follow_still_stays_on_return(self):
        many = [f"A{n}" for n in range(25)]
        config.apply(follow={"tickers": many})
        self.assertEqual(self.run_it([""], argv=["open", "stocks"])[0], 0)
        self.assertEqual(config.load()["follow"]["tickers"], many)

    def test_no_more_than_it_can_follow(self):
        config.apply(follow={"teams": [f"nfl:{n}" for n in range(1, dash_scores.MOST + 1)]})
        s = self.session("what to follow")
        self.assertEqual([p.value for p in s.question.picks], ["over", "done"])


class LookedUp(unittest.TestCase):
    def test_the_names_and_the_prices_it_goes_by(self):
        with mock.patch.object(dashboards, "kept", return_value={"got": {"team:nfl:3": {"full": "Ohio Bears"}, "team:nba:1": "x"}}):
            self.assertEqual(setup_extras.team_names(["nfl:3", "nba:1", "mlb:9"]), ["Ohio Bears", "a team in NBA", "a team in MLB"])
        row = {"code": 0, "symbol": "AAPL", "last": "1.0", "change": "0", "change_pct": "0%", "last_time": "2026-12-21"}
        with mock.patch.object(dashboards, "_fetch", return_value={"FormattedQuoteResult": {"FormattedQuote": [
                row, {"code": 1, "symbol": "ZZZZ"}]}}):
            self.assertEqual(setup_extras._unknown(["AAPL", "ZZZZ"]), ["ZZZZ"])


# ---- the alert email --------------------------------------------------------------------------------------

class AlertEmail(Extras):
    def setUp(self):
        super().setUp()
        gmail = alerts.PROVIDERS[0]
        self.patch(alerts, "PROVIDERS", (alerts.Provider(gmail.name, ("gmail.example.com",), gmail.server, gmail.port, gmail.how),))
        self.patch(alerts, "NO_PASSWORDS", ("outlook.example.com",))
        self.box = self.patch(alerts.smtplib, "SMTP")
        self.conn = self.box.return_value
        self.conn.__enter__.return_value = self.conn

    def saved(self):
        e = config.load()["alert_email"]
        return e["address"], e["server"], e["port"], e["user"]

    def test_gmail_from_the_address_to_on(self):
        s = self.session("alert email")
        s.answer(ADDRESS)
        self.assertIn("Gmail", s.question.about[0])
        self.assertIn("2-Step", s.question.about[0])
        self.assertNotIn(ADDRESS, self.told(s))
        s.answer("test test test test")                                      # Google shows it in fours
        self.conn.login.assert_called_once_with(ADDRESS, "testtesttesttest")
        self.assertEqual(self.box.call_args.args[:2], ("smtp.gmail.com", 587))
        self.assertEqual(s.question.key, "alert email.arrived")
        self.assertFalse(alerts.email_ready())                                # sent isn't arrived
        s.answer("send another")
        self.assertEqual(self.conn.send_message.call_count, 2)
        s.answer("yes")
        self.assertIsNone(s.question)
        self.assertTrue(alerts.email_ready())
        self.assertEqual((self.saved(), credentials.get(alerts.SECRET)), ((ADDRESS, "smtp.gmail.com", 587, ""), "testtesttesttest"))
        self.assertEqual(setup_extras.email_now({}), "on")
        s.close()
        for f in private_logs.HOME.rglob("*"):
            if f.is_file() and f.name != alerts.SECRET:
                self.assertNotIn("testtesttesttest", f.read_text(errors="replace"), f)
        self.through("alert email", "", "")                                   # Return keeps it
        self.assertTrue(alerts.email_ready())
        self.through("alert email", ADDRESS, "yes", "test-token", "")         # a new password is a new test
        self.assertFalse(alerts.email_ready())
        self.through("alert email", "yes")                                    # it only asks what's left
        self.assertTrue(alerts.email_ready())
        self.through("alert email", "none")
        self.assertEqual((self.saved(), credentials.get(alerts.SECRET)), (("", "", 587, ""), ""))

    def test_a_password_that_doesnt_work_saves_nothing(self):
        self.conn.login.side_effect = smtplib.SMTPAuthenticationError(535, b"no")
        s = self.session("alert email")
        s.answer(ADDRESS)
        s.answer("test-token")
        self.assertIn("app password", s.question.about[0])
        self.assertEqual((s.question.key, s.question.keep), ("alert email", ADDRESS))
        s.answer("")
        s.answer("")                                                          # no password: later
        self.assertIsNone(s.question)
        self.assertEqual((s.left, self.saved()[0], credentials.get(alerts.SECRET)), (["alert email"], "", ""))

    def test_return_never_goes_round_for_ever(self):
        self.through("alert email", ADDRESS, "test-token", "not yet")
        self.conn.login.side_effect = smtplib.SMTPAuthenticationError(535, b"no")
        self.conn.login.reset_mock()
        s = self.session("alert email")
        for a in ("change something", "", "", ""):
            s.answer(a)
        self.assertIn("leaves this for later", s.question.keep_says)
        s.answer("")
        self.assertIsNone(s.question)
        self.assertEqual((s.left, self.conn.login.call_count, self.saved()[0]), (["alert email"], 1, ADDRESS))
        for address in ("sam@outlook.example.com", "sam@localhost"):          # saved some other way
            config.apply(alert_email={"address": address, "server": "smtp.example.com"})
            alerts._state_file().unlink(missing_ok=True)
            self.through("alert email", "")

    def test_a_new_password_that_fails_leaves_the_old_one_working(self):
        self.through("alert email", ADDRESS, "test-token", "yes")
        self.conn.login.side_effect = smtplib.SMTPAuthenticationError(535, b"no")
        s = self.session("alert email")
        for a in (ADDRESS, "yes", "another-one", ADDRESS, "no"):
            self.assertNotIn("works already", self.told(s))
            s.answer(a)
        self.assertIsNone(s.question)
        self.assertEqual((s.left, credentials.get(alerts.SECRET), alerts.email_ready()), ([], "test-token", True))

    def test_not_arrived_is_left_for_later_and_can_be_changed(self):
        s = self.through("alert email", ADDRESS, "test-token", "not yet")
        self.assertEqual(s.left, ["alert email"])
        self.assertEqual(setup_extras.email_now({}), "waiting to hear the test arrived")
        s = self.session("alert email")
        self.assertEqual(s.question.key, "alert email.arrived")
        s.answer("change something")
        self.assertEqual(s.question.keep, ADDRESS)
        s.answer("")
        self.assertIn("saved", s.question.keep_says)
        s.answer("")
        self.assertEqual(s.question.key, "alert email.arrived")

    def test_another_mail_service_and_microsofts(self):
        s = self.session("alert email")
        s.answer("sam@outlook.example.com")
        self.assertIn("Microsoft", s.question.about[0])
        for a in ("sam@example.com", "none"):
            s.answer(a)
        self.assertEqual(s.question.key, "alert email")
        s.answer("sam@example.com")
        with self.assertRaises(engine.DoesntFit):
            s.answer("not a server")
        s.answer("smtp.example.com")
        with self.assertRaises(engine.DoesntFit):
            s.answer("99999")
        with mock.patch.object(alerts.smtplib, "SMTP_SSL", return_value=self.conn) as safe:
            for a in ("465", "sam", "two words"):
                s.answer(a)
        self.assertEqual(safe.call_args.args[:2], ("smtp.example.com", 465))
        self.conn.login.assert_called_once_with("sam", "two words")
        self.assertEqual(self.saved(), ("sam@example.com", "smtp.example.com", 465, "sam"))

    def test_each_thing_that_goes_wrong_in_words(self):
        new = {"address": ADDRESS, "server": "smtp.example.com", "port": 587, "user": ""}
        for bad, words in ((ssl.SSLError("x"), "safely"), (smtplib.SMTPServerDisconnected("x"), "hung up"),
                           (OSError("x"), "couldn't be reached"), (smtplib.SMTPSenderRefused(550, b"x", "y"), "wouldn't send"),
                           (smtplib.SMTPNotSupportedError("x"), "wouldn't send")):
            self.conn.starttls.side_effect = bad
            self.assertIn(words, alerts.try_email(new, "test-token"))
        self.conn.login.assert_not_called()                                   # never signed in to without encryption
        self.assertFalse(alerts.tested())


# ---- the morning recap ------------------------------------------------------------------------------------

class Recap(Extras):
    def setUp(self):
        super().setUp()
        self.email = self.patch(alerts, "email_ready", return_value=False)
        self.lines = self.patch(setup_extras.morning_briefing, "lines", return_value=[])

    def morning(self):
        m = config.load()["morning"]
        return m["on"], m["at"], m["email"], m["priorities_note"]

    def test_with_no_way_to_reach_them_its_off(self):
        config.apply(morning={"on": True})
        s = self.through("morning recap")
        self.assertEqual((s.finished, self.morning()[0]), (["morning recap"], False))
        self.assertIn("no way for a morning recap", self.said[0])

    def test_by_email_alone(self):
        self.email.return_value = True
        s = self.session("morning recap")
        s.answer("yes")
        with self.assertRaises(engine.DoesntFit):
            s.answer("7")
        with self.assertRaisesRegex(engine.DoesntFit, "quiet hours"):
            s.answer("11 pm")
        s.answer("6:30 am")
        self.assertIsNone(s.question)
        self.assertEqual(self.morning(), (True, "06:30", True, ""))
        self.assertIn("It waits for quiet hours to end.", self.said[-1])
        self.assertEqual(setup_extras.recap_now({}), "at 6:30 AM")
        s.close()
        self.through("morning recap", "", "")
        self.assertEqual(self.morning(), (True, "06:30", True, ""))
        self.through("morning recap", "no")
        self.assertFalse(self.morning()[0])

    def test_with_the_briefing_at_the_mac_and_their_list(self):
        self.email.return_value, self.lines.return_value = True, [hh.MAC]
        self.patch(hh, "mac_level", return_value=hh.READ)
        (Path(config.CFG["agent_dir"]) / "To do.md").write_text("- Call the plumber\n")
        s = self.session("morning recap")
        for a in ("yes", "8 am", "no"):
            s.answer(a)
        with self.assertRaises(engine.DoesntFit):
            s.answer("Nothing like it")
        s.answer("To do")
        self.assertEqual(self.morning(), (True, "08:00", False, "To do.md"))

    def test_when_the_first_one_comes(self):
        self.email.return_value = True
        day = datetime.now().replace(second=0, microsecond=0)
        for hour, words in ((7, "today at 8:00 AM"), (9, "in a minute or so"), (15, "tomorrow at 8:00 AM")):
            at = day.replace(hour=hour, minute=0).timestamp()
            with mock.patch.object(setup_extras, "time", mock.Mock(wraps=time, time=lambda: at)):
                self.through("morning recap", "yes", "8 am")
            self.assertIn(words, self.said[-1])
        with mock.patch.object(morning_recap, "_state", return_value={"day": day.strftime("%Y-%m-%d")}), \
                mock.patch.object(setup_extras, "time", mock.Mock(wraps=time, time=lambda: day.replace(hour=7).timestamp())):
            self.through("morning recap", "yes", "8 am")                      # today's has gone already
        self.assertIn("tomorrow at 8:00 AM", self.said[-1])

    def test_a_time_somebody_else_put_there(self):
        self.email.return_value = True
        config.apply(morning={"on": True, "at": "9am"})
        self.assertEqual(setup_extras.recap_now({}), "at 9:00 AM")
        self.through("morning recap", "", "")
        self.assertEqual(self.morning()[1], "09:00")
        config.apply(morning={"at": "23:00"})
        s = self.session("morning recap")
        s.answer("")
        self.assertIsNone(s.question.keep)                                    # it's in quiet hours, so one has to be picked

    def test_the_assistant_isnt_told_how_it_would_come(self):
        self.email.return_value = True
        s = self.session("morning recap")
        self.assertIn("by email", s.question.about[0])
        self.assertNotIn("Yours", self.told(s))

    def test_a_new_way_to_reach_them_asks_it_again(self):
        self.run_it(self.up_to("weather")[1])
        self.assertIn("morning recap", setup.progress()["done"])

        def works(*_):
            self.email.return_value = True
            return "Email alerts are on."
        with mock.patch.object(alerts, "try_email", return_value=""), mock.patch.object(alerts, "confirm_email", works):
            s = self.session("alert email")
            for a in ("sam@example.com", "smtp.example.com", "", "", "test-token", "yes"):
                s.answer(a)
        self.assertEqual((s.step.name, s.question.key), ("morning recap", "morning recap"))


class Looks(Extras):
    def seen(self, on):
        self.patch(setup_extras.orb_controls, "can_be_seen", return_value=on)

    def test_picked_and_seen_right_away(self):
        self.seen(True)
        s = self.session("looks")
        self.assertEqual(s.question.shown()["keep"], "blue")
        for said, got in (("Make it purple, please", "violet"), ("turquoise", "teal"), ("green", "green")):
            self.assertEqual(s.question.heard(said), got)
        s.answer("green")
        s.answer("bigger")
        self.assertEqual((looks.now()["color"], looks.now()["size"]), (140, 125))      # before they say it's right
        self.assertEqual(s.question.key, "looks.right")
        s.answer("no")
        self.assertEqual(s.question.shown()["keep"], "green")
        s.answer("blue")
        s.answer("usual")
        s.answer("yes")
        self.assertEqual((s.question, looks.now()), (None, looks.USUAL))

    def test_with_no_orb_there_its_just_kept(self):
        self.seen(False)
        self.through("looks", "teal", "")
        self.assertEqual(looks.now()["color"], 175)

    def test_one_of_their_own_from_the_sliders_stays_on_return(self):
        self.seen(True)
        looks.save(color=231, size=93)
        s = self.session("looks")
        self.assertEqual(s.question.shown()["keep"], "the one it has now")
        s.answer("")
        s.answer("")
        self.assertEqual((s.question, looks.now()["color"], looks.now()["size"]), (None, 231, 93))


class ByTheAssistant(unittest.TestCase):
    def test_a_conversation_cant_answer_these_for_them(self):
        for cmd in ("python -m assistant.setup_extras", "python -c 'from assistant import setup_extras'",
                    "python assistant/setup_extras.py"):
            self.assertTrue(hooks._SETUP.search(cmd), cmd)


if __name__ == "__main__":
    unittest.main()
