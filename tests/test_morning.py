# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The morning and the weather: the forecast at home, the scores, news and
markets panels behind the cards, the briefing and the recap. Every feed here
is a made-up answer in the feed's own shape; nothing is fetched."""
import json
import os
import time
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests.test_walls import HOUSE, OWNER, Case

from assistant import (
    alerts, briefing_status, canvas, cards, config, dash_markets, dash_news, dash_scores, dashboards, deferred,
    household as hh, lockdown, messages, morning_briefing, morning_recap, panel_tools, screen_text, weather_here)

NOW = datetime(2031, 3, 4, 7, 5).timestamp()           # a Tuesday morning, before the market opens
HOME = {"place": "Exampleton", "lat": 10.567, "lon": -20.25}


# ---- made-up feed answers -------------------------------------------------------------------------

def nws_points():
    return {"properties": {"forecast": "https://api.weather.gov/gridpoints/XMP/1,2/forecast",
                           "forecastHourly": "https://api.weather.gov/gridpoints/XMP/1,2/forecast/hourly",
                           "relativeLocation": {"properties": {"city": "Testville", "state": "ZZ"}}}}


def nws_forecast():
    day = date.fromtimestamp(NOW)
    periods = []
    for i in range(6):
        d = day + timedelta(days=i // 2)
        periods.append({"name": ["This Morning", "Tonight"][i % 2] if i < 2 else d.strftime("%A"),
                        "isDaytime": i % 2 == 0, "temperature": 66 - i if i % 2 == 0 else 48,
                        "shortForecast": "Partly <i>Cloudy</i>" if i % 2 == 0 else "Chance Rain Showers",
                        "probabilityOfPrecipitation": {"value": 10 if i % 2 == 0 else 40},
                        "startTime": f"{d.isoformat()}T{'06' if i % 2 == 0 else '18'}:00:00-05:00"})
    return {"properties": {"periods": periods}}


def nws_hourly():
    return {"properties": {"periods": [{"temperature": 61, "shortForecast": "Sunny", "isDaytime": True}]}}


def nws(url, params=None):
    if "/points/" in url:
        return nws_points()
    return nws_hourly() if url.endswith("/hourly") else nws_forecast()


def espn_event(eid, away, home, state, start, scores=(None, None), detail="", tv="XTV"):
    def side(team, where, score):
        tid, name = team
        return {"homeAway": where, "team": {"id": tid, "shortDisplayName": name, "displayName": name + " FC",
                                             "abbreviation": name[:3].upper()},
                "score": score, "winner": None if score is None else None, "records": [{"type": "total",
                                                                                        "summary": "7-3"}]}
    a, h = scores
    comps = [side(away, "away", a), side(home, "home", h)]
    if state == "post" and a is not None:
        comps[0]["winner"], comps[1]["winner"] = int(a) > int(h), int(h) > int(a)
    return {"id": eid, "date": datetime.fromtimestamp(start).astimezone().strftime("%Y-%m-%dT%H:%M%z"),
            "competitions": [{"status": {"type": {"state": state, "shortDetail": detail}}, "competitors": comps,
                              "broadcasts": [{"names": [tv]}]}]}


OWLS, LAKE, HARBOR = ("101", "Owls"), ("202", "Lakeside"), ("303", "Harbor City")


def espn(url, params=None):
    if url.endswith("/scoreboard"):
        return {"events": []}
    if url.endswith("/schedule"):
        return {"events": [espn_event("1", LAKE, OWLS, "post", NOW - 14 * 3600, ("17", "24"), "Final")]}
    return {"team": {"id": "101", "shortDisplayName": "Owls", "name": "Owls", "displayName": "Owls FC",
                     "abbreviation": "OWL", "record": {"items": [{"summary": "8-3"}]},
                     "nextEvent": [espn_event("2", OWLS, HARBOR, "pre", NOW + 3 * 86400)]}}


def rss(items, kind="rss"):
    rows = "".join(f"<item><title>{t}</title><pubDate>{datetime.fromtimestamp(at).astimezone():%a, %d %b %Y %H:%M:%S %z}"
                   f"</pubDate><link>https://news.example.com/{i}</link><description>more</description></item>"
                   for i, (t, at) in enumerate(items))
    return f"<?xml version='1.0'?><rss><channel><title>x</title>{rows}</channel></rss>"


def news(url, params=None):
    return rss([(f"Big story from {url.split('/')[2]}", NOW - 600), ("Bridge opens in Testville", NOW - 3600),
                ("Old news", NOW - 9 * 86400)])


def cnbc():
    def q(sym, last, pct, at="2031-03-03T16:00:00.000-0500"):
        return {"symbol": sym, "code": 0, "last": last, "change": "1.00", "change_pct": pct, "last_time": at}
    return {"FormattedQuoteResult": {"FormattedQuote": [
        q(".SPX", "5,000.10", "+0.40%"), q(".DJI", "40,000.00", "-0.20%"), q(".IXIC", "16,000.00", "+1.10%"),
        q(".RUT", "2,100.00", "0.00%"), q("@SP.1", "5,020.25", "+0.31%", "2031-03-04T06:55:00.000-0500"),
        q("@CL.1", "70.10", "-1.30%"), q("EXMP", "12.34", "+5.00%"), q("TSTC", "50.00", "-2.00%"),
        {"symbol": "NOPE", "code": 1}]}}


def markets(url, params=None):
    if "cnbc" in url:
        return cnbc()
    if "coingecko" in url:
        return {"bitcoin": {"usd": 60000.5, "usd_24h_change": 2.5, "last_updated_at": NOW - 60},
                "ethereum": {"usd": 3000.0, "usd_24h_change": -1.0, "last_updated_at": NOW - 60}}
    return ("Date,1 Mo,2 Yr,10 Yr,30 Yr\n03/03/2031,4.0,3.90,4.20,4.40\n02/28/2031,4.0,3.95,4.10,4.40\n")


def every_feed(url, params=None, text=False):
    for host, answer in (("weather.gov", nws), ("espn", espn), ("cnbc", markets), ("coingecko", markets),
                         ("treasury", markets)):
        if host in url:
            return answer(url, params)
    return news(url, params)


class MorningCase(Case):
    def setUp(self):
        super().setUp()
        dashboards._WANTED.clear()

    def settings(self, **values):
        config.change(**values)

    def fetching(self, fake=every_feed):
        p = mock.patch.object(dashboards, "_fetch", side_effect=lambda u, prm, text: fake(u, prm, text))
        w = mock.patch.object(weather_here, "_get", side_effect=lambda u, prm=None: fake(u, prm))
        p.start(), w.start()
        self.addCleanup(p.stop)
        self.addCleanup(w.stop)

    def no_fetching(self):
        def never(*a, **k):
            raise AssertionError("a card went out to the internet")
        p = mock.patch.object(dashboards, "_fetch", side_effect=never)
        w = mock.patch.object(weather_here, "_get", side_effect=never)
        p.start(), w.start()
        self.addCleanup(p.stop)
        self.addCleanup(w.stop)


# ---- the weather ----------------------------------------------------------------------------------

class Weather(MorningCase):
    def test_not_set_means_no_forecast_and_no_fetch(self):
        self.no_fetching()
        self.assertIsNone(weather_here.home())
        self.assertIn("home isn't set", cards.fill({"panel": "weather"}, OWNER, NOW)["unavailable"])
        self.assertIn("isn't set", weather_here.told(NOW))
        with self.assertRaises(weather_here.NotSet):
            weather_here.refresh(NOW)

    def test_only_rounded_numbers_leave_and_the_card_never_fetches(self):
        self.settings(weather=HOME)
        asked = []
        self.fetching(lambda u, prm=None, text=False: asked.append(u) or nws(u, prm))
        self.assertEqual(weather_here.refresh(NOW), {"ok": True})
        self.assertIn("points/10.57,-20.25", asked[0])
        self.assertFalse(any("10.567" in u or "Exampleton" in u for u in asked))
        self.no_fetching()
        got = cards.fill({"panel": "weather", "key": "home"}, OWNER, NOW + 60)
        self.assertTrue(got["text"].startswith("At home: 61 degrees and sunny now."), got["text"])
        self.assertIn("This Morning: high 66, partly cloudy", got["text"])
        self.assertIn("Tonight: low 48, chance rain showers, chance of rain 40 percent", got["text"])
        self.assertNotIn("<b>", got["text"])
        self.assertEqual(got["place"], "Exampleton")
        self.assertFalse(got["stale"])
        self.assertEqual(oct(os.stat(weather_here._path()).st_mode & 0o777), "0o600")

    def test_fresh_isnt_fetched_again_and_a_failure_keeps_the_last_good_one(self):
        self.settings(weather=HOME)
        self.fetching(lambda u, prm=None, text=False: nws(u, prm))
        weather_here.refresh(NOW)
        self.assertEqual(weather_here.refresh(NOW + 60), {"skipped": "it's fresh"})

        def down(u, prm=None, text=False):
            raise OSError("no network")
        self.fetching(down)
        self.assertIn("failed", weather_here.refresh(NOW + weather_here.CACHE_S + 1))
        got = cards.fill({"panel": "weather"}, OWNER, NOW + weather_here.CACHE_S + 2)
        self.assertTrue(got["stale"])
        self.assertIn("couldn't be refreshed", got["stale_note"])
        self.assertIn("61 degrees", got["text"])

    def test_outside_the_weather_service_open_meteo_stands_in(self):
        self.settings(weather=HOME)

        def fake(u, prm=None, text=False):
            if "weather.gov" in u:
                raise OSError("no grid here")
            return {"current": {"temperature_2m": 50.4, "weather_code": 3},
                    "daily": {"time": ["2031-03-04", "2031-03-05"], "weather_code": [61, 0],
                              "temperature_2m_max": [55, 60], "temperature_2m_min": [40, 42],
                              "precipitation_probability_max": [80, 0]}}
        self.fetching(fake)
        weather_here.refresh(NOW)
        text = cards.fill({"panel": "weather"}, OWNER, NOW)["text"]
        self.assertIn("50 degrees and cloudy now", text)
        self.assertIn("Today: high 55, low 40, light rain, chance of rain 80 percent", text)

    def test_celsius_and_the_tool_names_no_place(self):
        self.settings(weather={**HOME, "units": "c"})
        self.fetching(lambda u, prm=None, text=False: nws(u, prm))
        said = weather_here.told(NOW, week=True)
        self.assertIn("16 degrees and sunny now", said)          # 61 F
        self.assertIn("Celsius", said)
        self.assertIn("The days ahead", said)
        for place in ("Exampleton", "Testville"):
            self.assertNotIn(place, said)

    def test_moving_home_drops_the_old_forecast(self):
        self.settings(weather=HOME)
        self.fetching(lambda u, prm=None, text=False: nws(u, prm))
        weather_here.refresh(NOW)
        self.settings(weather={**HOME, "lat": 11.0})
        self.no_fetching()
        self.assertIn("no forecast has come in yet", cards.fill({"panel": "weather"}, OWNER, NOW)["unavailable"])

    def test_settings_that_dont_fit(self):
        for bad in ({"units": "kelvin"}, {"lat": 95.0}, {"lon": "east"}):
            with self.assertRaises(ValueError):
                config.change(weather=bad)
        with self.assertRaises(ValueError):
            config.change(follow={"teams": ["x" * 41]})
        self.assertEqual(weather_here.user_agent({"weather": {"contact": "not an address"}}),
                         "home-assistant-weather (household use)")
        self.assertIn("(help@example.com)", weather_here.user_agent({"weather": {"contact": "help@example.com"}}))


# ---- the panels -------------------------------------------------------------------------------------

class Scores(MorningCase):
    def test_a_team_followed(self):
        self.settings(follow={"teams": ["nfl:101", "bogus", "nfl:101"]})
        self.assertEqual(dashboards.follows("scores"), ["nfl:101"])
        self.fetching()
        self.assertEqual(dashboards.refresh("scores", NOW)["failed"], 0)
        self.no_fetching()
        got = cards.fill({"panel": "scores", "key": "owls"}, OWNER, NOW)
        self.assertIn("Owls (NFL, 8-3): beat Lakeside 24-17 yesterday.", got["text"])
        self.assertIn("Next:", got["text"])
        self.assertIn("at Harbor City, on XTV.", got["text"])
        self.assertIn("isn't a team", cards.fill({"panel": "scores", "key": "Nobody"}, OWNER, NOW)["unavailable"])

    def test_none_followed_and_live_and_upcoming(self):
        self.no_fetching()
        self.assertIn("no team is followed", cards.fill({"panel": "scores"}, OWNER, NOW)["unavailable"])
        live = dash_scores.game(espn_event("3", OWLS, LAKE, "in", NOW - 3600, ("14", "21"), "3rd 5:12"), "nfl")
        c = {"name": "Owls", "league": "nfl", "record": None, "tid": "101", "game": live, "next": None, "last": None}
        self.assertIn("Owls (NFL): trails Lakeside 21-14, 3rd 5:12.", dash_scores.card_text(c, NOW))
        soon = dash_scores.game(espn_event("4", OWLS, LAKE, "pre", NOW + 86400), "nfl")
        self.assertIn("tomorrow", dash_scores.card_text({**c, "game": soon}, NOW))

    def test_read_strictly(self):
        with self.assertRaises(dash_scores.FeedChanged):
            dash_scores.parse("board:nfl", {"events": [{"id": "1"}]})
        with self.assertRaises(dash_scores.FeedChanged):
            dash_scores.parse("board:xfl", {"events": []})
        odd = espn_event("5", ("1", "Owls<script>"), LAKE, "post", NOW, ("999999", "3"))
        g = dash_scores.game(odd, "nfl")
        self.assertEqual(g["teams"][0]["name"], "Owlsscript")
        self.assertIsNone(g["teams"][0]["score"])


class News(MorningCase):
    def test_headlines_by_topic_in_turn_and_no_links(self):
        self.settings(follow={"topics": ["world"]})
        self.fetching()
        dashboards.refresh("news", NOW)
        self.no_fetching()
        got = cards.fill({"panel": "news", "key": "World"}, OWNER, NOW)
        self.assertTrue(got["text"].startswith("World: "), got["text"])
        self.assertNotIn("Old news", got["text"])
        self.assertNotIn("http", got["text"])
        self.assertNotIn("news.example.com", json.dumps(dashboards.kept("news")))
        v = dashboards.view("news", NOW)
        sources = [it["source"] for it in v["sections"][0]["items"]]
        self.assertEqual(set(sources), {"BBC", "NPR", "Wall Street Journal", "Fox News"})   # each its turn
        self.assertEqual(len(v["sections"][0]["items"]), 5)
        titles = [it["title"] for it in v["sections"][0]["items"]]
        self.assertEqual(titles.count("Bridge opens in Testville"), 1)      # the same story from two feeds, once
        self.assertIn("isn't a topic", cards.fill({"panel": "news", "key": "sports"}, OWNER, NOW)["unavailable"])

    def test_read_strictly(self):
        bomb = "<?xml version='1.0'?><!DOCTYPE x [<!ENTITY a 'aaaa'>]><rss><channel></channel></rss>"
        for bad in (bomb, "", "<html><body>not a feed</body></html>", rss([])):
            with self.assertRaises(dash_news.FeedChanged):
                dash_news.parse("npr-news", bad)
        got = dash_news.parse("npr-news", rss([("A <b>bold</b> &amp; \u202emirrored\u200b story", NOW)]))
        self.assertEqual(got[0]["title"], "A bold & mirrored story")
        self.assertEqual(set(got[0]), {"title", "at"})


class Markets(MorningCase):
    def test_before_the_open_an_index_card_is_its_futures(self):
        NOW = datetime(2031, 3, 4, 7, 5, tzinfo=dash_markets.ET).timestamp()   # the market's morning, wherever this Mac is
        self.settings(follow={"tickers": ["EXMP", "TSTC", "NOPE"]})
        self.fetching()
        self.assertEqual(dashboards.refresh("markets", NOW)["failed"], 0)
        self.no_fetching()
        got = cards.fill({"panel": "markets", "key": "S&P 500"}, OWNER, NOW)
        self.assertIn("S&P 500 futures 5,020.25, up 0.31%", got["text"])
        self.assertIn("the S&P 500 at Mon close 5,000.10", got["text"])
        self.assertIn("not advice", got["text"])
        self.assertIn("EXMP 12.34, up 5.00%", cards.fill({"panel": "markets", "key": "exmp"}, OWNER, NOW)["text"])
        self.assertIn("isn't an index", cards.fill({"panel": "markets", "key": "ZZZZ"}, OWNER, NOW)["unavailable"])
        lines = dash_markets.briefing_lines(dashboards.view("markets", NOW), NOW)
        self.assertTrue(any(x.startswith("10-year Treasury 4.20%, +0.10 points") for x in lines), lines)
        self.assertTrue(any("Bitcoin 60,000.50, up 2.50% in a day" in x for x in lines), lines)
        self.assertIn("Watchlist, biggest moves at the last close: EXMP up 5.00%, TSTC down 2.00%", lines)
        opened = NOW + 3 * 3600                                           # 10:05 AM
        self.assertIn("S&P 500 5,000.10", dash_markets.line_for(".SPX", dashboards.view("markets", opened), opened)[0])

    def test_read_strictly(self):
        with self.assertRaises(dash_markets.FeedChanged):
            dash_markets.parse("quotes", {"FormattedQuoteResult": {"FormattedQuote": [
                {"symbol": "A;B", "code": 0, "last": "1", "change": "1", "change_pct": "1%",
                 "last_time": "2031-03-03"}]}})
        with self.assertRaises(dash_markets.FeedChanged):
            dash_markets.parse("crypto", {"bitcoin": {"usd": True, "usd_24h_change": 1, "last_updated_at": 1}})
        with self.assertRaises(dash_markets.FeedChanged):
            dash_markets.num("1e9")


class Panels(MorningCase):
    def test_a_source_that_fails_keeps_its_last_good_copy(self):
        self.settings(follow={"topics": ["tech"]})
        self.fetching()
        dashboards.refresh("news", NOW)
        before = dashboards.kept("news")["got"]

        def half(u, prm=None, text=False):
            if "verge" in u:
                raise OSError("down")
            return every_feed(u, prm, text)
        self.fetching(half)
        out = dashboards.refresh("news", NOW + 1000)
        self.assertEqual(out, {"ok": 1, "failed": 1})
        c = dashboards.kept("news")
        self.assertEqual(c["got"]["verge"], before["verge"])
        self.assertEqual(c["at"]["verge"], NOW)
        self.assertLessEqual(c["next"], NOW + 1000 + dashboards.FAILED_RETRY_S)
        got = cards.fill({"panel": "news", "key": "tech"}, OWNER, NOW + 1001)
        self.assertIn("aren't answering", got["stale_note"])

    def test_fetched_only_while_in_use(self):
        self.settings(weather=HOME, follow={"teams": ["nfl:101"]})
        self.fetching()
        self.assertEqual(dashboards.run_due(NOW), {})                        # nothing on, no card asked
        cards.fill({"panel": "scores"}, OWNER, NOW)
        self.assertEqual(set(dashboards.run_due(NOW)), {"scores"})
        self.settings(morning={"on": True})
        self.assertEqual(set(dashboards.run_due(NOW + 1)), {"news", "markets", "weather"})   # scores isn't due yet
        self.settings(follow={"teams": []})
        dashboards._WANTED.clear()
        self.assertNotIn("scores", dashboards.run_due(NOW + 4000))

    def test_follow_at_the_command_line(self):
        self.assertEqual(dashboards.main(["follow", "tickers", "EXMP,bad one"]), 2)
        self.assertEqual(dashboards.main(["follow", "tickers", "EXMP,TSTC"]), 0)
        self.assertEqual(dashboards.follows("markets"), ["EXMP", "TSTC"])
        self.assertEqual(config.load()["follow"]["topics"], ["top", "world"])   # the rest left alone

    def test_a_kept_copy_that_makes_no_sense_shows_nothing(self):
        self.settings(follow={"teams": ["nfl:101"]})
        dashboards._folder()
        Path(dashboards._path("scores")).write_text(json.dumps({"got": {"team:nfl:101": "junk"}, "at": {}}))
        self.no_fetching()
        self.assertIn("unavailable", cards.fill({"panel": "scores"}, OWNER, NOW))


# ---- the briefing -------------------------------------------------------------------------------------

def everything_kept(case):
    case.settings(weather=HOME, follow={"teams": ["nfl:101"], "topics": ["top"], "tickers": ["EXMP"]})
    case.fetching()
    dashboards.refresh_all(NOW)


class Briefing(MorningCase):
    def test_built_saved_and_marked(self):
        everything_kept(self)
        self.no_fetching()
        rec = morning_briefing.make(OWNER, NOW)
        self.assertEqual((rec["kind"], rec["by"], rec["version"]), ("briefing", "program", 1))
        titles = [b["title"] for b in rec["blocks"]]
        self.assertEqual(titles, ["Weather", "Your teams", "Markets", "Headlines", "This week"])
        self.assertEqual(rec["outside_parts"], list(morning_briefing.OUTSIDE_PARTS))
        cards_in = [x for b in rec["blocks"] for x in b["blocks"] if x["type"] == "card"]
        self.assertEqual([c["panel"] for c in cards_in], ["weather", "weather", "scores", "markets", "markets", "markets"])
        self.assertIsNone(canvas.on_screen(OWNER))                         # saved, not put up
        read = screen_text.read(rec, OWNER, now=NOW)
        self.assertIn("Headlines", read.outside)
        self.assertIn("Owls (NFL, 8-3)", read.text)
        self.assertNotIn("Exampleton", screen_text.front(OWNER, now=NOW))
        self.assertIn("briefing is ready", screen_text.front(OWNER, now=NOW))

    def test_again_the_same_morning_is_the_next_version(self):
        everything_kept(self)
        first = morning_briefing.make(OWNER, NOW, details=[{"type": "paragraph", "text": "A quiet night."}])
        again = morning_briefing.make(OWNER, NOW + 600)
        self.assertEqual((again["id"], again["version"]), (first["id"], 2))
        self.assertEqual(again["blocks"][-1]["title"], "Overnight")
        tomorrow = morning_briefing.make(OWNER, NOW + 86400)
        self.assertNotEqual(tomorrow["id"], first["id"])

    def test_only_the_owners_lines(self):
        self.assertEqual(morning_briefing.lines(), [])                     # nobody would see it: no phone is in yet
        self.with_a_phone()
        for line in ("mac", "alex-phone", "robin-tablet", "jo-phone"):
            with self.assertRaises(ValueError):
                morning_briefing.make(line, NOW)
        self.assertEqual(morning_briefing.lines(), [OWNER])

    def test_nothing_set_up_still_makes_a_short_one(self):
        self.settings(follow={"topics": []})
        self.no_fetching()
        rec = morning_briefing.make(OWNER, NOW)
        self.assertEqual([b["title"] for b in rec["blocks"]], ["This week"])

    def test_this_week_and_your_list(self):
        from assistant import reminders
        everything_kept(self)
        notes = self.notes
        (notes / "Plans").mkdir()
        (notes / "Plans" / "Priorities.md").write_text(
            "# Priorities\n- [ ] Fix the gate latch\n- [x] Done thing\n  - a sub item\n1. Book the "
            + "word " * 30 + "\nNot a list line\n")
        self.settings(morning={"priorities_note": "Plans/Priorities.md"})
        with mock.patch.object(reminders, "upcoming", return_value=[
                {"due": NOW + 3600, "text": "Bins out"}, {"due": NOW + 10 * 86400, "text": "Too far"}]):
            rec = morning_briefing.make(OWNER, NOW)
        week = next(b for b in rec["blocks"] if b["title"] == "This week")["blocks"][0]["items"]
        self.assertEqual(len(week), 1)
        self.assertIn("Today 8:05 AM: Bins out", week[0])
        mine = next(b for b in rec["blocks"] if b["title"] == "Your list")["blocks"]
        self.assertEqual(mine[1]["items"][0], "Fix the gate latch")
        self.assertEqual(len(mine[1]["items"]), 2)
        self.assertTrue(mine[1]["items"][1].endswith("\u2026"))

    def test_the_note_has_to_be_inside_the_notes_folder(self):
        outside = Path(self.notes).parent / f"elsewhere-{os.getpid()}.md"     # two runs at once don't share it
        outside.write_text("- secret\n")
        self.addCleanup(outside.unlink)
        (self.notes / "link.md").symlink_to(outside)
        for name in (f"../{outside.name}", str(outside), "link.md", ".hidden/x.md", "Priorities.json"):
            self.settings(morning={"priorities_note": name})
            self.assertIsNone(briefing_status.list_items(), name)


# ---- the recap ----------------------------------------------------------------------------------------

class Recap(MorningCase):
    def setUp(self):
        super().setUp()
        self.settings(morning={"on": True, "at": "07:00"})

    def test_when_its_due(self):
        at = datetime.fromtimestamp(NOW).replace(hour=7, minute=0).timestamp()
        self.assertFalse(morning_recap.due(at - 60))
        self.assertTrue(morning_recap.due(at + 60))
        self.assertFalse(morning_recap.due(at + morning_recap.LATE_S + 60))
        self.settings(morning={"on": False})
        self.assertFalse(morning_recap.due(at + 60))
        self.settings(morning={"on": True})
        house = json.loads(json.dumps(HOUSE))
        house["quiet"] = {"from": "21:30", "to": "07:30"}
        hh.save(house)
        self.assertFalse(morning_recap.due(at + 60))                     # it waits for quiet hours to end
        self.assertTrue(morning_recap.due(at + 31 * 60))

    def test_sent_once_to_the_owners_lines_with_the_briefing(self):
        self.with_a_phone()
        everything_kept(self)
        job = deferred.add(OWNER, "Compare three gutter quotes", name="Gutter quotes", asked="compare the quotes")
        deferred._set(OWNER, job["id"], state=deferred.FAILED, ended_at=NOW - 3600, needs_you=True)
        messages.record("mac", "Something for the owner", "x", security=True)
        self.no_fetching()
        with mock.patch.object(dashboards, "refresh_all"):
            out = morning_recap.send(NOW)
        self.assertEqual(out, {"briefings": 1, "lines": 1, "push": False, "email": None})
        said = [m for m in messages.all_of(OWNER) if m["title"] == "Morning recap"]
        self.assertEqual(len(said), 1)
        body = said[0]["body"]
        self.assertTrue(body.startswith("Good morning. It's 61 degrees at home and sunny."), body)
        self.assertIn("one background job ended, and one needs you.", body)
        self.assertIn("One security alert is waiting for you at the Mac.", body)
        self.assertIn("briefing is ready", body)
        self.assertNotIn("Compare three", body)                            # never a job's words
        self.assertFalse([m for m in messages.all_of("mac") if m["title"] == "Morning recap"])
        brief = morning_briefing.todays(OWNER, NOW)
        overnight = brief["blocks"][-1]
        self.assertEqual(overnight["title"], "Overnight")
        self.assertIn("Gutter quotes didn't finish, and needs you", json.dumps(overnight))
        self.assertFalse(morning_recap.due(NOW + 60))                      # once a day
        self.assertEqual(morning_recap.gather(NOW + 60)["ended"], [])      # the next one starts from here

    def test_email_only_when_no_phone_and_it_works(self):
        with mock.patch.object(dashboards, "refresh_all"), \
                mock.patch.object(alerts, "email_ready", return_value=True), \
                mock.patch.object(alerts, "email_owner", return_value=True) as sent:
            self.assertTrue(morning_recap.send(NOW)["email"])
            self.assertIn("Good morning", sent.call_args[0][1])
            self.settings(morning={"email": False})
            self.assertIsNone(morning_recap.send(NOW + 86400)["email"])

    def test_a_quiet_night(self):
        got = morning_recap.gather(NOW)
        self.assertEqual(morning_recap.overview(got), "Good morning. Nothing ran overnight. Reminders aren't going "
                                                      "out right now: the reminder runner isn't running.")
        self.assertEqual(morning_recap.details(got), [{"type": "paragraph", "text": "A quiet night."}])


# ---- the tools ----------------------------------------------------------------------------------------

class Tools(MorningCase):
    def test_who_has_which(self):
        for line in ("mac", "alex-phone", "robin-tablet", "jo-phone", OWNER):
            self.assertEqual(lockdown.refused(line, "mcp__weather__weather"), "", line)
        for line in ("mac", "alex-phone", "robin-tablet", "jo-phone", "nobody"):
            self.assertNotEqual(lockdown.refused(line, "mcp__briefing__make_briefing"), "", line)
            self.assertIn("isn't on this line", panel_tools.make_briefing(line, lambda: ("make it", "")))
        self.assertEqual(lockdown.refused(OWNER, "mcp__briefing__make_briefing"), "")
        self.assertIn("mcp__weather", lockdown.denied("nobody"))
        self.assertFalse(lockdown.only_looks("mcp__briefing__make_briefing"))

    def test_making_one_needs_their_words(self):
        everything_kept(self)
        self.assertIn("Not done", panel_tools.make_briefing(OWNER, lambda: ("", "")))
        with mock.patch.object(dashboards, "refresh_all"):
            said = panel_tools.make_briefing(OWNER, lambda: ("make my briefing", ""))
        self.assertIn("not put up", said)
        self.assertIsNotNone(morning_briefing.todays(OWNER))

    def test_the_weather_tool(self):
        self.settings(weather=HOME)
        self.fetching(lambda u, prm=None, text=False: nws(u, prm))
        said = panel_tools.weather("mac", {})
        self.assertIn("The forecast at home", said)
        self.assertNotIn("Exampleton", said)


# ---- what the separate reader found -------------------------------------------------------------------

class ReaderFindings(MorningCase):
    def test_a_failing_weather_service_is_tried_again_after_a_pause_not_every_minute(self):
        self.settings(weather=HOME, morning={"on": True})
        self.fetching(lambda u, prm=None, text=False: nws(u, prm))
        weather_here.refresh(NOW)
        calls = []

        def down(u, prm=None, text=False):
            if "weather.gov" in u or "open-meteo" in u:
                calls.append(u)
            raise OSError("down")
        self.fetching(down)
        later = NOW + weather_here.EVERY_S + 1
        self.assertIn("failed", weather_here.refresh(later))
        n = len(calls)
        for tick in range(1, 4):                                           # the schedule's next few minutes
            dashboards.run_due(later + 60 * tick)
        self.assertEqual(len(calls), n)
        weather_here.refresh(later + weather_here.RETRY_S + 1)
        self.assertGreater(len(calls), n)

    def test_the_contact_goes_only_to_the_weather_service(self):
        self.settings(weather={**HOME, "contact": "help@example.com"})
        seen = {}

        class Answer:
            def raise_for_status(self):
                pass

            def json(self):
                return {}

        def fake_get(url, **kw):
            seen[url] = kw["headers"]["User-Agent"]
            return Answer()
        with mock.patch.object(weather_here.httpx, "get", side_effect=fake_get):
            weather_here._get(weather_here.NWS + "points/1,2")
            weather_here._get(weather_here.OPEN_METEO, {})
        self.assertIn("help@example.com", seen[weather_here.NWS + "points/1,2"])
        self.assertNotIn("help@example.com", seen[weather_here.OPEN_METEO])

    def test_the_recap_never_goes_twice_when_its_email_breaks(self):
        self.with_a_phone()
        with mock.patch.object(dashboards, "refresh_all"), \
                mock.patch.object(alerts, "email_ready", return_value=True), \
                mock.patch.object(alerts, "email_owner", side_effect=OSError("refused")):
            self.settings(morning={"on": True, "at": "07:00"})
            self.assertFalse(morning_recap.send(NOW)["email"])
        self.assertFalse(morning_recap.due(NOW + 60))
        self.assertEqual(len([m for m in messages.all_of(OWNER) if m["title"] == "Morning recap"]), 1)

    def test_one_broken_panel_doesnt_stop_the_others(self):
        self.settings(morning={"on": True}, follow={"teams": ["nfl:101"]})
        self.fetching()
        real = dashboards.refresh

        def broken(panel, now=None):
            if panel == "scores":
                raise OSError("can't write")
            return real(panel, now)
        with mock.patch.object(dashboards, "refresh", side_effect=broken):
            done = dashboards.run_due(NOW)
        self.assertEqual(done["scores"], {"failed": "OSError"})
        self.assertIn("ok", done["news"])
        self.assertIn("ok", done["markets"])

    def test_panels_that_didnt_load_are_tried_again(self):
        import sys
        kept_fillers = dict(cards._BUILT_IN)
        self.addCleanup(lambda: (cards._BUILT_IN.clear(), cards._BUILT_IN.update(kept_fillers)))
        cards._BUILT_IN.clear()
        with mock.patch.dict(sys.modules):
            sys.modules["assistant.dashboards"] = None                     # importing it fails
            self.assertIn("not set up yet", cards.fill({"panel": "markets"}, OWNER, NOW)["text"])
            self.assertIn("not set up yet", cards.fill({"panel": "markets"}, OWNER, NOW)["text"])   # not every card
            del sys.modules["assistant.dashboards"]
            cards._tried_at = time.time() - cards.RETRY_S - 1
            self.assertNotIn("not set up yet", cards.fill({"panel": "markets"}, OWNER, NOW)["text"])

    def test_todays_reminders_from_every_owner_line_and_never_overdue_ones(self):
        from assistant import reminders
        house = json.loads(json.dumps(HOUSE))
        house["lines"]["sam-tablet"] = {"person": "sam", "device": "Sam's tablet", "on": ["briefing"]}
        hh.save(house)
        self.with_a_phone()
        self.with_a_phone("sam-tablet")
        rows = {OWNER: [{"id": "a1", "due": NOW + 3600, "text": "Bins out"}],
                "sam-tablet": [{"id": "a1", "due": NOW + 3600, "text": "Bins out"},
                               {"id": "b2", "due": NOW + 1800, "text": "Call the plumber"},
                               {"id": "c3", "due": NOW - 3 * 86400, "text": "Overdue thing"}]}
        with mock.patch.object(reminders, "upcoming", side_effect=lambda line: rows.get(line, [])):
            got = morning_recap.gather(NOW)
            week = morning_briefing.week_lines("sam-tablet", NOW)
        self.assertEqual([w for _c, w in got["today"]], ["Call the plumber", "Bins out"])
        self.assertFalse(any("Overdue" in w for w in week))

    def test_a_recap_time_in_the_nights_quiet_hours_isnt_sent_in_them(self):
        house = json.loads(json.dumps(HOUSE))
        house["quiet"] = {"from": "22:00", "to": "06:00"}
        hh.save(house)
        self.settings(morning={"on": True, "at": "23:30"})
        late = datetime.fromtimestamp(NOW).replace(hour=23, minute=40).timestamp()
        self.assertIsNone(morning_recap.time_today(late))
        self.assertFalse(morning_recap.due(late))

    def test_the_first_days_of_a_year_use_last_years_yields_too(self):
        jan = datetime(2032, 1, 2, 12, 0, tzinfo=dash_markets.ET)
        self.assertIn("curve_last_year", dash_markets.sources([], jan))
        self.assertNotIn("curve_last_year", dash_markets.sources([], jan.replace(month=2)))
        new = dash_markets.parse("curve", "Date,2 Yr,10 Yr,30 Yr\n01/02/2032,3.9,4.25,4.4\n")
        old = dash_markets.parse("curve_last_year", "Date,2 Yr,10 Yr,30 Yr\n12/31/2031,3.9,4.20,4.4\n"
                                                    "12/30/2031,3.9,4.10,4.4\n")
        self.assertEqual(dash_markets.parse("curve", "Date,2 Yr,10 Yr,30 Yr\n"), {"days": []})
        got = dash_markets.curve({"curve": new, "curve_last_year": old})
        self.assertEqual(got["yields"]["10 Yr"], {"last": 4.25, "change": 0.05})
        self.assertEqual(dash_markets.curve({"curve": new}), {})

    def test_an_unchanged_quote_doesnt_sink_the_feed(self):
        data = cnbc()
        data["FormattedQuoteResult"]["FormattedQuote"][-2].update(change="UNCH", change_pct="UNCH")
        data["FormattedQuoteResult"]["FormattedQuote"].append(
            {"symbol": "ODD", "code": 0, "last": "n/a", "change": "1", "change_pct": "1%", "last_time": "2031-03-03"})
        got = dash_markets.parse("quotes", data)
        self.assertEqual((got["TSTC"]["change"], got["TSTC"]["pct"]), (0.0, 0.0))
        self.assertNotIn("ODD", got)
        self.assertIn(".SPX", got)

    def test_the_notes_properties_and_code_arent_the_list(self):
        (self.notes / "P.md").write_text("---\ntags:\n- work\n- later\n---\n- Real item\n```\n- in code\n```\n"
                                         "- Second item\n")
        self.settings(morning={"priorities_note": "P.md"})
        self.assertEqual(briefing_status.list_items(), ["Real item", "Second item"])

    def test_two_teams_with_the_same_name(self):
        view = {"teams": [{"spec": "cfb:130", "name": "Example State", "words": {"example state"}},
                          {"spec": "mcbb:130", "name": "Example State", "words": {"example state"}}]}
        self.assertEqual(dash_scores.pick(view, "mcbb 130")["spec"], "mcbb:130")
        self.assertEqual(dash_scores.pick(view, "cfb 130")["spec"], "cfb:130")
        self.assertTrue(cards.key_ok("mcbb 130"))

if __name__ == "__main__":
    unittest.main()
