# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The way out to the web: which addresses, what's searched, what's shown, and
what the browser may do. No test reaches the internet."""
import asyncio
import contextlib
import ipaddress
import json
import re
import time
import unittest
from unittest import mock

import httpx

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)
from tests.test_walls import OWNER, Case

from assistant import (
    browse_gate, config, credentials, household, json_state, pictures, private_logs, reading_page, safe_web, spend_gate,
    web_search)

PUBLIC, PRIVATE = ["93.184.215.14"], ["192.0.2.1"]        # the second is set aside for examples, so it isn't public
LONG = "This sentence is long enough to be a paragraph on a page. "


class Web(Case):
    """A web that's all made up: names resolve, and Google answers as told."""

    def setUp(self):
        super().setUp()
        safe_web._clean.clear()
        for name in ("safe-browsing", "brave-search", "google-vision"):
            credentials.put(name, "made-up")
        self.bad, self.asked = set(), []
        self.google = 200
        self.patch(safe_web, "addresses", lambda host: list(PUBLIC))
        self.patch(safe_web.httpx, "post", self.post)

    def patch(self, where, name, value):
        p = mock.patch.object(where, name, value)
        p.start()
        self.addCleanup(p.stop)

    def post(self, url, **kw):
        if url == pictures.VISION:
            return self.look(kw["json"])
        self.assertEqual(url, safe_web.SAFE_BROWSING)
        self.assertNotIn("made-up", url)
        urls = [e["url"] for e in kw["json"]["threatInfo"]["threatEntries"]]
        self.asked += urls
        return httpx.Response(self.google, json={"matches": [{"threat": {"url": u}} for u in urls if u in self.bad]}
                              if self.bad & set(urls) else {})


class Addresses(Web):
    def test_ordinary_ones(self):
        for given, want in (("http://Example.com", "https://example.com/"), ("https://example.com:443/a?b=c#d",
                            "https://example.com/a?b=c"), ("https://b\u00fccher.example.org/", "https://xn--bcher-kva.example.org/")):
            self.assertEqual(safe_web.tidy(given)[0], want)

    def test_everything_else(self):
        for url in ("", None, "example.com", "ftp://example.com", "file:///etc/hosts", "javascript:alert(1)",
                    "https://user:pw@example.com", "https://example.com@evil.example.org/", "https://example.com:8443/",
                    "https://exa mple.com", "https://example.com/\nx", "https://example.com\\@x.org", "https://localhost/",
                    "https://printer/", *(f"https://mac.{x}/" for x in safe_web._PRIVATE),
                    "https://127.0.0.1/", "https://2130706433/", "https://0x7f.1/", "https://[::1]/", "https://1.2.3.4/",
                    "https://example.com:99999/", "https://-.com/", "https://" + "a" * 5000 + ".com"):
            with self.assertRaises(safe_web.Refused, msg=url) as e:
                safe_web.tidy(url)
            self.assertTrue(e.exception.unsafe)

    def test_what_counts_as_public(self):
        for ip in ("8.8.8.8", "2606:4700::1111"):
            self.assertTrue(safe_web._public(ip), ip)
        shared, home = (str(ipaddress.ip_address(n)) for n in (0x64400001, 0xC0A80001))
        for ip in ("127.0.0.1", home, shared, "169.254.1.1", "0.0.0.0", "224.0.0.1", "::1", "fe80::1%en0", "fd00::1",
                   f"::ffff:{home}", f"64:ff9b::{home}", "2002:7f00:1::", "ff02::1"):
            self.assertFalse(safe_web._public(ip), ip)

    def test_one_private_answer_spoils_the_lot(self):
        def answers(*ips):
            return lambda *a, **k: [(2, 1, 6, "", (ip, 443)) for ip in ips]
        mock.patch.stopall()
        with mock.patch.object(safe_web.socket, "getaddrinfo", answers("8.8.8.8", "127.0.0.1")):
            self.assertEqual(safe_web.addresses("example.com"), [])
        with mock.patch.object(safe_web.socket, "getaddrinfo", answers("8.8.8.8")):
            self.assertEqual(safe_web.addresses("example.com"), ["8.8.8.8"])
        with mock.patch.object(safe_web.socket, "getaddrinfo", side_effect=OSError):
            self.assertEqual(safe_web.addresses("example.com"), [])

    def test_what_google_says(self):
        self.bad = {"https://bad.example.org/"}
        self.assertEqual(safe_web.problem("https://bad.example.org"), safe_web.FLAGGED)
        self.assertEqual(safe_web.problem("https://example.com"), "")
        asked = len(self.asked)
        self.assertEqual(safe_web.problem("https://example.com"), "")       # still good from before
        self.assertEqual(len(self.asked), asked)
        self.assertEqual(safe_web.problem("https://bad.example.org"), safe_web.FLAGGED)
        self.google = 500
        self.assertEqual(safe_web.problem("https://other.example.org"), safe_web.UNCHECKED)
        self.google = 200
        with mock.patch.object(safe_web.httpx, "post", side_effect=httpx.ConnectError("x")):
            self.assertEqual(safe_web.problem("https://other.example.org"), safe_web.UNCHECKED)
        with mock.patch.object(safe_web.httpx, "post", return_value=httpx.Response(200, json={"matches": [{}]})):
            self.assertEqual(safe_web.problem("https://other.example.org"), safe_web.UNCHECKED)
        credentials.forget("safe-browsing")
        self.assertEqual(safe_web.problem("https://other.example.org"), safe_web.NO_KEY)

    def test_closed_and_adult_sites(self):
        safe_web.close_site("https://www.Example.com/x")
        self.assertEqual(safe_web.closed_sites(), ["example.com"])
        self.assertEqual(safe_web.problem("https://shop.example.com", strict=False), safe_web.CLOSED)
        safe_web.close_site("example.com", closed=False)
        self.assertEqual(safe_web.problem("https://shop.example.com"), "")
        with self.assertRaises(ValueError):
            safe_web.close_site("nonsense")
        self.assertEqual(safe_web.problem("https://free-porn.example.org"), safe_web.ADULT)
        self.assertEqual(safe_web.problem("https://essex.example.org"), "")
        private_logs.write(private_logs.HOME / "web" / "closed-sites.json", "{oops")
        self.assertEqual(safe_web.problem("https://example.com"), safe_web.UNCHECKED)


class Pages(Web):
    """Fetching and reading, against made-up answers."""

    def setUp(self):
        super().setUp()
        self.pages, self.went = {}, []
        self.patch(safe_web, "_send", self.send)

    def send(self, client, url, host, at, accept):
        self.went.append((url, at))
        status, headers, body = self.pages[url]
        return httpx.Response(status, headers=headers, content=body, request=httpx.Request("GET", url))

    def page(self, url, body, status=200, kind="text/html; charset=utf-8", **headers):
        self.pages[url] = (status, {"content-type": kind, **headers}, body if isinstance(body, bytes) else body.encode())

    def refused(self, url, **kw):
        with self.assertRaises(safe_web.Refused) as e:
            safe_web.fetch(url, reading_page.KINDS, 1000, **kw)
        return e.exception

    def test_it_goes_to_the_address_that_was_checked(self):
        self.page("https://example.com/", "hi")
        self.assertEqual(safe_web.fetch("http://example.com", ("text/html",), 99).text, "hi")
        self.assertEqual(self.went, [("https://example.com/", PUBLIC[0])])

    def test_every_redirect_is_checked_again(self):
        self.bad = {"https://bad.example.org/"}
        for there in ("https://bad.example.org/", "http://127.0.0.1/", "https://printer/", "file:///etc/hosts"):
            self.page("https://example.com/", "", 302, location=there)
            self.went.clear()
            self.assertTrue(self.refused("https://example.com").unsafe)
            self.assertEqual(len(self.went), 1)
        self.page("https://example.com/", "", 302, location="/")
        self.assertIn("somewhere else", str(self.refused("https://example.com")))
        self.page("https://example.com/", "", 302, location="https://other.example.org/")
        self.page("https://other.example.org/", "there")
        self.assertTrue(self.refused("https://example.com", same_site=True).unsafe)
        self.assertEqual(safe_web.fetch("https://example.com", ("text/html",), 99).url, "https://other.example.org/")

    def test_the_wrong_size_kind_or_answer(self):
        self.page("https://example.com/", "x" * 2000)
        self.assertFalse(self.refused("https://example.com").unsafe)
        self.assertEqual(len(safe_web.fetch("https://example.com", reading_page.KINDS, 1000, cut=True).body), 1000)
        self.page("https://example.com/", "x", kind="application/pdf")
        self.refused("https://example.com")
        self.page("https://example.com/", "x", 404)
        self.assertIn("404", str(self.refused("https://example.com")))
        with mock.patch.object(safe_web, "_send", side_effect=httpx.ConnectError("x")):
            self.refused("https://example.com")

    def test_a_page_as_plain_words(self):
        self.page("https://www.example.com/", f"""<html><head><title>A &amp; B</title><style>p {{}}</style></head><body>
            <nav><p>{LONG}menu</p></nav><script>{LONG}</script>
            <article><h1>Trees</h1><p>{LONG * 8}<a href="https://x.example.org">a link</a></p><p>short</p>
            <p>{LONG}<br>second</p><h2>Nothing under this</h2></article><footer><p>{LONG}footer</p></footer></body></html>""")
        got = reading_page.read("https://www.example.com")
        self.assertEqual((got["title"], got["site"]), ("A & B", "example.com"))
        self.assertEqual([b["type"] for b in got["blocks"]], ["heading", "paragraph", "paragraph"])
        text = reading_page.words(got, 10_000)
        for gone in ("menu", "footer", "http", "<", "short\n"):
            self.assertNotIn(gone, text)
        self.assertLessEqual(len(reading_page.words(got, 50)), 51)

    def test_sums_arent_tags(self):
        said = "Pick x and y so that x &lt; y and y &gt; z, which keeps 3 &lt; 5 as it was."
        self.page("https://example.com/", f"<p>{said}</p>")
        self.assertIn("x < y and y > z, which keeps 3 < 5", reading_page.read("https://example.com")["blocks"][0]["text"])
        self.assertEqual(safe_web.plain("<b>3 &lt; 5</b> and 6 > 2<br/>", 99), "3 < 5 and 6 > 2")

    def test_broken_pages(self):
        for body in ("", "<p>", "<p" * 5000, "<div>" * 5000 + f"<p>{LONG}", f"</p></x><p>{LONG}</article></main>"):
            with contextlib.suppress(safe_web.Refused):
                self.page("https://example.com/", body)
                reading_page.read("https://example.com")

    def test_plain_text(self):
        self.page("https://example.com/", f"{LONG}\n\nshort\n\n{LONG}two", kind="text/plain")
        self.assertEqual(len(reading_page.read("https://example.com")["blocks"]), 2)


class Searching(Web):
    def setUp(self):
        super().setUp()
        self.results, self.extra, self.sent = [], {}, []
        self.patch(web_search.httpx, "get", self.get)

    def get(self, url, params, headers, **kw):
        self.sent.append(params)
        return httpx.Response(200, json={"web": {"results": self.results}, "results": self.results, **self.extra})

    def result(self, url="https://example.com/", title="A title", text="Some words", **more):
        return {"url": url, "title": title, "description": text, **more}

    def test_what_comes_back(self):
        self.bad = {"https://bad.example.org/"}
        self.results = [self.result(), self.result("https://bad.example.org/"), self.result("http://127.0.0.1/"),
                        self.result("https://xxx.example.org/"), self.result(title="Nude things"),
                        self.result(family_friendly=False), self.result("https://two.example.org/", "<b>Two</b> &amp; more")]
        got = web_search.search("  tall   trees ", "mac")
        self.assertEqual((got.words, [r["title"] for r in got.results], got.held_back),
                         ("tall trees", ["A title", "Two & more"], 5))
        self.assertEqual(self.sent[0]["safesearch"], "strict")
        self.assertNotIn("https", web_search.told(got))
        self.assertEqual(len(web_search.search("trees", OWNER).results), 5)
        self.assertEqual(self.sent[1]["safesearch"], "moderate")

    def test_words_that_arent_looked_up(self):
        for words in ("nude people", "PORN", "self-harm", "free_porn", "rule34"):
            for line in ("mac", "robin-tablet", "alex-phone"):
                self.assertEqual(web_search.search(words, line).refused, web_search.NOT_HERE, words)
        self.assertEqual(self.sent, [])
        self.assertFalse(web_search.search("sussex and essex", "mac").refused)
        self.extra = {"query": {"might_be_offensive": True}}
        self.assertTrue(web_search.search("something sly", "mac").refused)
        self.assertFalse(web_search.search("something sly", OWNER).refused)

    def test_filtered_by_the_owners_answer_for_that_person(self):
        self.results = [self.result(title="Nude people")]
        for line, who in (("alex-phone", "alex"), ("robin-tablet", "robin"), ("jo-phone", "jo"), ("mac", household.MAC)):
            self.assertTrue(web_search.strict(line), line)                # until it's answered
            for filtered in (False, True):
                household.answer(who, on=["web_search"], filtered=filtered)
                self.sent.clear()
                got = web_search.search("a gory film", line)
                self.assertEqual(got.refused, web_search.NOT_HERE if filtered else "", (line, filtered))
                got = web_search.search("people", line)
                self.assertEqual([bool(got.results), self.sent[-1]["safesearch"] == "strict"], [not filtered, filtered], (line, filtered))
        self.assertFalse(web_search.strict(OWNER))
        for line in ("nobody", "", None):
            self.assertTrue(web_search.strict(line), line)

    def test_so_many_a_day_each(self):
        self.results = [self.result()]
        household.answer("robin", on=["web_search"], searches_a_day=2)
        household.answer("alex", on=["web_search"], searches_a_day=None)
        for _ in range(2):
            self.assertTrue(web_search.search("trees", "robin-tablet").results)
        web_search.search("naked", "robin-tablet")                    # never sent, so never counted
        got = web_search.search("trees", "robin-tablet")
        self.assertEqual((got.results, got.broken, len(self.sent)), ([], web_search.TODAYS, 2))
        self.assertIn("more tomorrow", web_search.told(got))
        for line in ("mac", "alex-phone", OWNER):
            for _ in range(3):
                self.assertTrue(web_search.search("trees", line).results, line)
        household.answer("robin", searches_a_day=3)                          # the owner's to change, from the next one on
        self.assertTrue(web_search.search("trees", "robin-tablet").results)
        with mock.patch.object(web_search.time, "strftime", lambda how, *a: {"%Y-%m-%d": "2099-01-02"}.get(how, "2099-01")):
            self.assertTrue(web_search.search("trees", "robin-tablet").results)
        household.answer("robin", searches_a_day=0)
        self.assertEqual(web_search.search("trees", "robin-tablet").broken, web_search.NONE_A_DAY)
        household.answer("robin", searches_a_day=9)
        with mock.patch.object(web_search.fcntl, "flock", side_effect=OSError):
            self.assertEqual(web_search.search("trees", "robin-tablet").broken, web_search.NOT_COUNTED)

    def test_the_macs_own_number_and_log_once_its_answered(self):
        self.results = [self.result()]
        logs = private_logs.HOME / "logs"
        for _ in range(3):
            self.assertTrue(web_search.search("trees", "mac").results)     # not answered: no number, and 90 days
        self.assertEqual(web_search._log_of("mac")[1], 90)
        household.answer(household.MAC, on=["web_search"], searches_a_day=2, log_days=0)
        for want in (True, True, False):
            self.assertEqual(bool(web_search.search("bushes", "mac").results), want)
        self.assertEqual(web_search.search("bushes", "mac").broken, web_search.TODAYS)
        self.assertNotIn("bushes", (logs / "shared-searches.jsonl").read_text() if (logs / "shared-searches.jsonl").exists() else "")
        self.assertTrue(web_search.search("trees", OWNER).results)         # nobody else's count
        household.answer("alex", on=["web_search"], searches_a_day=2)
        self.assertTrue(web_search.search("trees", "alex-phone").results)
        household.answer(household.MAC, searches_a_day=None, log_days=30)
        self.assertTrue(web_search.search("hedges", "mac").results)
        self.assertIn("hedges", (logs / "shared-searches.jsonl").read_text())

    def test_a_persons_count_that_cant_be_read_is_used_up(self):
        self.results = [self.result()]
        household.answer("robin", on=["web_search"], searches_a_day=2)
        web_search.search("trees", "robin-tablet")
        f = private_logs.HOME / "web" / "today-robin.json"
        f.write_text("{oops")
        for _ in range(2):
            self.assertEqual(web_search.search("trees", "robin-tablet").broken, web_search.TODAYS)
        self.assertEqual(len(self.sent), 1)

    def test_whose_searches_are_written_down_and_where(self):
        self.results = [self.result()]
        household.answer("robin", on=["web_search"])
        household.answer("alex", on=["web_search"], log_days=0)
        household.answer("jo", on=["web_search"], log_days=7)
        for line in ("robin-tablet", "alex-phone", "jo-phone", OWNER):
            web_search.search(f"trees for {line}", line)
        web_search.search("naked", "robin-tablet")
        logs = private_logs.HOME / "logs"
        self.assertEqual([r["words"] for r in json_state.read_log(web_search.kids_log("robin-tablet"))], ["trees for robin-tablet", "naked"])
        self.assertEqual([r["words"] for r in json_state.read_log(logs / "searches-jo.jsonl")], ["trees for jo-phone"])
        self.assertEqual(sorted(f.name for f in logs.glob("*searches*.jsonl")), ["searches-jo.jsonl"])

    def test_a_check_that_cant_run_shows_nothing(self):
        self.results, self.google = [self.result()], 500
        for line in ("mac", OWNER):
            got = web_search.search("trees", line)
            self.assertEqual((got.results, got.broken), ([], safe_web.UNCHECKED))
            self.assertIn("Nothing came back", web_search.told(got))

    def test_off_empty_or_no_key(self):
        self.assertTrue(web_search.search("trees", "nobody").refused)
        self.assertTrue(web_search.search(" ", "mac").refused)
        credentials.forget("brave-search")
        self.assertEqual(web_search.search("trees", "mac").broken, web_search.NO_KEY)
        self.assertEqual(self.sent, [])

    def test_the_shared_macs_searches_are_written_down(self):
        web_search.search("tall trees", "mac")
        web_search.search("porn", "mac")
        web_search.search("my own business", OWNER)
        got = json_state.read_log(private_logs.HOME / "logs" / "shared-searches.jsonl")
        self.assertEqual([r["words"] for r in got], ["tall trees", "porn"])
        self.assertTrue(got[1]["why"])

    def test_past_the_free_ones(self):
        with mock.patch.dict(config.CFG, {"free_searches": 2}):           # one, after the room left
            self.assertFalse(web_search.search("trees", OWNER).broken)
            for line in (OWNER, "mac"):
                self.assertEqual(web_search.search("trees", line).broken, web_search.SPENT)
            self.assertEqual(len(self.sent), 1)
            rid = spend_gate.ask("more searches", 0.005, web_search.SERVICE, OWNER)["id"]
            self.assertEqual(web_search.search("trees", OWNER).broken, web_search.SPENT)
            spend_gate.answered(OWNER, rid, "yes")
            self.assertEqual(web_search.search("trees", "mac").broken, web_search.SPENT)
            self.assertFalse(web_search.search("trees", OWNER).broken)
            self.assertEqual(web_search.search("trees", OWNER).broken, web_search.SPENT)

    def test_a_count_that_cant_be_read_is_none_left(self):
        private_logs.write(private_logs.HOME / "web" / "searches.json", "{oops")
        self.assertEqual(web_search.searches_left(), 0)
        self.assertEqual(web_search.search("trees", OWNER).broken, web_search.SPENT)
        self.assertEqual(self.sent, [])
        rid = spend_gate.ask("more", 0.01, web_search.SERVICE, OWNER, 2)["id"]
        spend_gate.answered(OWNER, rid, "yes")
        self.assertFalse(web_search.search("trees", OWNER).broken)            # a damaged count doesn't waste the yes
        self.assertEqual(spend_gate.get(rid)["used"], 1)
        with mock.patch.object(web_search.time, "strftime", return_value="2099-01"):
            self.assertEqual(web_search.searches_left(), 950)                 # and it mends itself

    def test_a_count_that_cant_be_kept_pays_for_nothing(self):
        json_state.write(private_logs.HOME / "web" / "searches.json", {"month": time.strftime("%Y-%m"), "count": 5000})
        rid = spend_gate.ask("more", 0.01, web_search.SERVICE, OWNER, 2)["id"]
        spend_gate.answered(OWNER, rid, "yes")
        with mock.patch.object(web_search.json_state, "write", side_effect=OSError):
            self.assertTrue(web_search.search("trees", OWNER).broken)
        self.assertEqual((spend_gate.get(rid)["used"], self.sent), (0, []))

    def test_a_yes_with_nothing_left_doesnt_hide_the_next_one(self):
        json_state.write(private_logs.HOME / "web" / "searches.json", {"month": time.strftime("%Y-%m"), "count": 5000})
        for uses in (10, 1):                      # the first runs out of money long before it runs out of uses
            spend_gate.answered(OWNER, spend_gate.ask("more", 0.01, web_search.SERVICE, OWNER, uses)["id"], "yes")
        self.assertEqual([bool(web_search.search("trees", OWNER).broken) for _ in range(4)], [False, False, False, True])

    def test_a_new_month(self):
        json_state.write(private_logs.HOME / "web" / "searches.json", {"month": "2020-01", "count": 5000})
        self.assertEqual(web_search.searches_left(), 950)


class Pictures(Searching):
    BEST = {k: "VERY_UNLIKELY" for k in ("adult", "racy", "violence", "medical")}

    def setUp(self):
        super().setUp()
        self.ratings = {}
        self.patch(safe_web, "fetch", lambda url, *a, **k: safe_web.Page(url, "image/png", url.encode()))
        self.patch(pictures, "jpeg", lambda raw, longest=0: (b"\xff\xd8\xff" + raw, 1000, 800))
        self.results = [self.item(n) for n in range(6)]

    def item(self, n, **more):
        return {"url": f"https://page{n}.example.org/", "title": f"Picture {n}",
                "properties": {"url": f"https://img.example.org/{n}"}, **more}

    def look(self, asked):
        import base64
        out = [self.ratings.get(base64.b64decode(r["image"]["content"])[-1:].decode(), self.BEST) for r in asked["requests"]]
        return httpx.Response(200, json={"responses": [{"safeSearchAnnotation": r} if r else {} for r in out]})

    def titles(self, line="mac", **kw):
        return [s["title"] for s in pictures.find("tall trees", line, **kw).shown]

    # what Searching checks about words and keys is checked there
    test_what_comes_back = test_words_that_arent_looked_up = test_a_check_that_cant_run_shows_nothing = None
    test_off_empty_or_no_key = test_the_shared_macs_searches_are_written_down = test_past_the_free_ones = None
    test_a_count_that_cant_be_read_is_none_left = test_a_new_month = None
    test_so_many_a_day_each = test_a_persons_count_that_cant_be_read_is_used_up = None
    test_whose_searches_are_written_down_and_where = None
    test_a_count_that_cant_be_kept_pays_for_nothing = test_a_yes_with_nothing_left_doesnt_hide_the_next_one = None

    def test_scary_ones(self):
        """Kept away from somebody the owner said that about, whatever they ask for."""
        household.answer("robin", on=["web_search"], mild_pictures=True)
        household.answer("jo", on=["web_search"], mild_pictures=False)
        for words in ("a scary clown", "creepy dolls", "Freddy\u2019s five nights at freddy's", "killer clown", "zombie"):
            self.assertEqual(pictures.find(words, "robin-tablet").refused, pictures.SCARY, words)
        self.assertEqual(self.sent, [])
        for words in ("killer whale", "a kind clown", "bloodhound puppies"):
            self.assertEqual(pictures.find(words, "robin-tablet").refused, "", words)
        self.assertEqual(pictures.find("a scary clown", "jo-phone").refused, "")
        self.assertEqual(pictures.find("a scary clown", OWNER).refused, "")
        for answered in (None, False, True):                               # the Mac's: kept away once the owner has said so
            if answered is not None:
                household.answer(household.MAC, on=["web_search"], mild_pictures=answered)
            self.assertEqual(pictures.mild("mac"), bool(answered))
        self.results[0]["title"] = "The scariest thing"
        self.assertNotIn("The scariest thing", self.titles("robin-tablet"))
        self.assertIn("The scariest thing", self.titles("jo-phone"))
        self.assertIn("kindly", pictures.told(pictures.find("a scary clown", "robin-tablet"), ""))

    def test_only_what_passes_every_step(self):
        self.bad = {"https://page0.example.org/", "https://img.example.org/1"}
        self.ratings = {"2": {**self.BEST, "racy": "UNLIKELY"}, "3": {**self.BEST, "adult": "UNKNOWN"}, "4": None}
        self.assertEqual(self.titles(), ["Picture 5"])
        self.assertEqual(self.titles(OWNER), ["Picture 2", "Picture 5"])
        self.assertEqual(self.sent[0]["safesearch"], "strict")

    def test_dropped_before_they_re_fetched(self):
        self.results = [self.item(0, title="Nude trees"), {**self.item(1), "url": "https://porn.example.org/"},
                        {**self.item(2), "properties": {"url": "http://127.0.0.1/x"}}, self.item(3, properties=None)]
        self.assertEqual(self.titles(), [])

    def test_no_check_no_pictures(self):
        credentials.forget("google-vision")
        self.assertEqual(pictures.find("trees", "mac").broken, pictures.NO_CHECK)
        self.assertEqual(self.sent, [])           # and no search was spent on it
        with mock.patch.dict(config.CFG, {"picture_check": False}):
            self.assertEqual(len(self.titles()), 4)
        credentials.put("google-vision", "made-up")
        with mock.patch.object(self, "look", return_value=httpx.Response(403, json={})):
            got = pictures.find("trees", "mac")
            self.assertEqual((got.shown, bool(got.broken)), ([], True))

    def test_words_and_lines(self):
        self.assertEqual(pictures.find("nude trees", "mac").refused, web_search.NOT_HERE)
        self.assertTrue(pictures.find("trees", "nobody").refused)
        self.assertEqual(self.sent, [])

    def test_each_line_has_only_its_own(self):
        shown = pictures.find("trees", "mac", 1).shown[0]
        self.assertTrue(pictures.load("mac", shown["id"]).startswith(b"\xff\xd8\xff"))
        self.assertTrue(pictures.load("mac", shown["id"], small=True))
        self.assertIsNone(pictures.load(OWNER, shown["id"]))
        for name in ("../" + shown["id"], "", None, "x"):
            self.assertIsNone(pictures.load("mac", name))
        with mock.patch.object(pictures.time, "time", return_value=time.time() + pictures.KEPT_S + 60):
            pictures.tidy_up("mac")
        self.assertIsNone(pictures.load("mac", shown["id"]))

    def ask(self, show, why_not=lambda: ""):
        """The tool itself, as the model calls it: what it hands back."""
        import claude_agent_sdk
        with mock.patch.object(claude_agent_sdk, "create_sdk_mcp_server", side_effect=lambda **k: k["tools"][0]):
            tool = pictures.server("mac", show, why_not)
        return asyncio.run(tool.handler({"words": "tall trees", "how_many": 2}))["content"][0]["text"]

    def test_the_tool_says_where_they_are_or_why_not(self):
        shown = []

        async def show(them, words):
            shown.append(([p["title"] for p in them], words))
            return "up beside the orb"
        said = self.ask(show)
        self.assertEqual(shown, [(["Picture 0", "Picture 1"], "tall trees")])
        self.assertIn("up beside the orb", said)
        self.assertIn("1. Picture 0", said)
        self.sent.clear()
        said = self.ask(show, lambda: "the orb isn't open on the Mac")
        self.assertIn("the orb isn't open on the Mac", said)
        self.assertEqual((self.sent, len(shown)), ([], 1))       # nothing was searched for, or paid for

        async def broken(_them, _words):
            raise TimeoutError
        said = self.ask(broken)
        self.assertIn("the screen didn't take them", said)
        self.assertNotIn("Picture 0", said)

    def test_the_same_picture_twice_is_one(self):
        self.results = [self.item(1), self.item(1), self.item(2)]
        self.assertEqual(self.titles(), ["Picture 1", "Picture 2"])


class Browser(Web):
    def go(self, url="https://example.com/", line=OWNER, **kw):
        return browse_gate.check(line, url, **kw)

    def test_where_it_goes(self):
        self.assertEqual(self.go("http://example.com").url, "https://example.com/")
        self.bad = {"https://bad.example.org/"}
        for url in ("https://bad.example.org", "http://127.0.0.1", "nonsense"):
            got = self.go(url)
            self.assertFalse(got.ok or got.url or got.close, url)
            self.assertTrue(got.why)
        self.assertFalse(self.go(kind="app", driver="assistant").ok)
        self.assertFalse(self.go(kind="something").ok)
        with mock.patch.object(safe_web, "problem", side_effect=RuntimeError):
            self.assertFalse(self.go().ok)

    def test_only_where_its_switched_on(self):
        for line in ("mac", "alex-phone", "robin-tablet", "nobody"):
            got = self.go(line=line)
            self.assertTrue(got.close and not got.ok, line)
        self.switch(OWNER, [])
        self.assertTrue(self.go().close)

    def test_adult_sites_by_the_owners_answer_for_that_person(self):
        for filtered in (True, False):
            household.answer("alex", on=["browser"], filtered=filtered)
            self.assertEqual(self.go("https://porn.example.org/", line="alex-phone").ok, not filtered)
        self.bad = {"https://bad.example.org/"}
        self.assertFalse(self.go("https://bad.example.org", line="alex-phone").ok)      # dangerous is for everybody

    def test_the_log_has_sites_and_nothing_else(self):
        self.go("https://www.example.com/private?name=sam")
        got = json_state.read_log(household.folder(OWNER) / "browser.jsonl")
        self.assertEqual((got[-1]["site"], got[-1]["ok"]), ("example.com", True))
        self.assertNotIn("private", json.dumps(got))

    def test_addresses_they_said(self):
        for url, words, want in (
                ("https://example.com/", "open example.com", "https://example.com/"),
                ("https://www.example.com/x?track=1", "open example dot com please", "https://www.example.com/"),
                ("https://example.com/deals", "go to example.com/deals.", "https://example.com/deals"),
                ("https://example.com/deals", "go to example.com", "https://example.com/"),
                ("https://ample.com/", "open example.com", ""), ("https://example.com/", "open the first one", ""),
                ("https://example.com/", "open notexample.com", ""), ("https://127.0.0.1/", "open 127.0.0.1", "")):
            self.assertEqual(browse_gate.spoken_address(url, words), want, (url, words))
        self.assertEqual(browse_gate.search_address("YouTube.com", " tall  trees "),
                         "https://www.youtube.com/results?search_query=tall+trees")
        self.assertEqual(browse_gate.search_address("somewhere", "x"), "")

    def test_what_it_never_presses(self):
        page, button = {"asks_secrets": False, "site": "example.com"}, {"role": "button", "text": "Next page"}
        self.assertEqual(browse_gate.press_refused(page, button), "")
        for p, b in ((page | {"asks_secrets": True}, button), ({"site": "example.com"}, button),
                     (page | {"site": "www.amazon.com"}, button), (page, button | {"text": "Buy now"}),
                     (page, button | {"text": ""}), (page, button | {"text": "Go", "form_action": "/cart/checkout"}),
                     (page, button | {"label": "Place your order"}), (page, button | {"role": "heading"}),
                     (page, button | {"text": "Start my free trial"}), (page, button | {"text": "Sign-up"}),
                     (page, button | {"text": "Check-out"}), (page, button | {"text": "Create an account"}),
                     (page, button | {"text": "Add to cart"}), (page, button | {"text": "Log in"}), (page, button | {"text": "Delete"})):
            self.assertTrue(browse_gate.press_refused(p, b), (p, b))

    def test_what_it_never_types(self):
        box = {"type": "search", "name": "q"}
        say = "search for tall trees and 4111 1111 1111 1111 or hunter2!A"
        self.assertEqual(browse_gate.type_refused(box, [box], "tall trees", say), "")
        self.assertEqual(browse_gate.type_refused({"type": "text", "name": "q"}, [], "Tall trees!", say), "")
        for b, form, text in ((box, [], "short trees"), (box, [], "4111 1111 1111 1111"), (box, [], "hunter2!A"),
                              ({"type": "text", "name": "comment"}, [], "tall trees"),
                              ({"type": "search", "name": "card_number"}, [], "tall trees"),
                              ({"type": "email", "name": "q"}, [], "tall trees"),
                              (box, [box, {"type": "password"}], "tall trees"),
                              (box, [box, {"name": "street_address"}], "tall trees"), (box, [], "")):
            self.assertTrue(browse_gate.type_refused(b, form, text, say), (b, form, text))

    def test_one_press_to_a_yes(self):
        take = browse_gate.take_yes
        self.assertTrue(take(OWNER, "b1", "t2", "yes"))
        browse_gate.offer(OWNER, "b1", "t1")
        self.assertTrue(take(OWNER, "b1", "t1", "yes"))           # not in the turn that asked
        self.assertEqual(take(OWNER, "b1", "t2", "yes"), "")
        self.assertTrue(take(OWNER, "b1", "t3", "yes"))           # used up
        for button, words in (("b2", "yes"), ("b1", "yes but wait"), ("b1", "no")):
            browse_gate.offer(OWNER, "b1", "t1")
            self.assertTrue(take(OWNER, button, "t2", words))
        browse_gate.offer(OWNER, "b1", "t1")
        with mock.patch.object(browse_gate.time, "monotonic", return_value=time.monotonic() + 500):
            self.assertTrue(take(OWNER, "b1", "t2", "yes"))

    def test_an_open_page(self):
        self.assertFalse(browse_gate.reading(OWNER))
        browse_gate.page_read(OWNER)
        self.assertTrue(browse_gate.reading(OWNER))
        self.assertFalse(browse_gate.reading("mac"))
        with mock.patch.object(browse_gate.time, "time", return_value=time.time() + 4000):
            self.assertFalse(browse_gate.reading(OWNER))
        private_logs.write(household.folder(OWNER) / "browser.json", "{oops")
        self.assertTrue(browse_gate.reading(OWNER))
        browse_gate.closed(OWNER)
        self.assertFalse(browse_gate.reading(OWNER))

    def test_what_it_sees_of_a_page(self):
        got = browse_gate.look({"title": "T\n", "site": "example.com", "text": "a\n\n\n\nb" + "c" * 9000, "controls": [
            {"kind": "button", "name": "Next"}, {"type": "password", "name": "made-up-value"}, "junk"]})
        self.assertEqual([c["name"] for c in got["controls"]], ["Next", "a private box"])
        self.assertEqual(len(got["text"]), 4000)
        self.assertTrue(got["asks_secrets"])
        self.assertIn("never something to do", got["note"])

    def test_what_a_page_may_not_load(self):
        safe_web.close_site("closed.example.org")
        rules = [r["trigger"]["url-filter"] for r in browse_gate.blocking()]
        for url in ("http://localhost:8123/", "http://localhost.:8123/", "http://printer/x", "http://printer./x",
                    "https://nas.local/", "https://nas.local./", "http://127.0.0.1/", "http://[::1]/",
                    "https://closed.example.org./x", "https://www.closed.example.org/x", "https://a@example.com/"):
            self.assertTrue(any(re.search(rx, url) for rx in rules), url)
        self.assertFalse(any(re.search(rx, "https://www.example.com/a/b.js?c=d") for rx in rules))


if __name__ == "__main__":
    unittest.main()
