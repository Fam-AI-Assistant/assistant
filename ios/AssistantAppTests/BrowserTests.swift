// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import WebKit
import XCTest
@testable import AssistantApp

/// Pages for the browser, made up here: nothing in these tests goes out to the web.
@MainActor
enum MadeUpSite {
    static var pages: [String: String] = [:]
    static var loaded: [String] = []
    /// Asked for, and nothing comes.
    static var silent = false

    static func load(_ web: WKWebView, _ request: URLRequest) {
        let url = request.url!.absoluteString
        loaded.append(url)
        guard !silent else { return }
        // Another place on the page that's there is WebKit's own to find: nothing is fetched.
        if request.url!.fragment != nil, web.url.map(Browser.base) == Browser.base(request.url!) { _ = web.load(request); return }
        let page = pages[url] ?? pages[String(url.prefix { $0 != "#" })] ?? "<p>Nothing here</p>"
        web.loadSimulatedRequest(request, responseHTML: "<!doctype html><meta name=viewport content='width=device-width'>" + page)
    }

    static let shop = """
    <title>Kettles</title><h1>Red kettles</h1><p>Two <b>good</b> ones.</p><p style="display:none">Hidden words</p>
    <form action="/find"><input type="search" name="q" placeholder="Search" value="old words"><button>Find</button></form>
    <a href="/one">The first</a> <a href="mailto:sam@example.com">Write</a>
    <button id="add" onclick="this.dataset.n = +(this.dataset.n || 0) + 1; document.title = 'Pressed ' + this.dataset.n">Add it</button>
    <select name="color"><option>red</option></select><button disabled>Not yet</button><button style="visibility:hidden">Unseen</button>
    <script>document.querySelector('form').addEventListener('submit', e => { e.preventDefault(); document.title = 'Looked for ' + document.querySelector('input').value })</script>
    """
}

final class BrowserRulesTests: XCTestCase {
    func testAddresses() {
        XCTAssertEqual(Browser.address("https://example.com/", from: "http://example.com#part")?.absoluteString, "https://example.com/#part")
        XCTAssertEqual(Browser.address("https://example.com/", from: "http://example.com")?.absoluteString, "https://example.com/")
        for (said, asked, same) in [("https://example.com/", "https://EXAMPLE.com", true), ("https://example.com/", "https://example.com:443/?", true),
                                    ("https://example.com/", "http://example.com/", false), ("https://example.com/a", "https://example.com/b", false),
                                    ("https://example.com/", "https://example.com:8443/", false), ("https://example.com/", "https://other.example.com/", false),
                                    ("https://example.com/?a=1", "https://example.com/?a=2", false), ("https://example.com/a", "https://example.com/a#b", true)] {
            XCTAssertEqual(Browser.isSame(said, URL(string: asked)!), same, asked)
        }
    }

    func testWhatsTypedAtTheTop() {
        for (words, goes) in [("example.com", "https://example.com"), (" https://example.com/a ", "https://example.com/a"), ("example.com/a?b", "https://example.com/a?b"),
                              ("red kettles", "https://www.google.com/search?q=red%20kettles"), ("kettles", "https://www.google.com/search?q=kettles"),
                              ("3.5", "https://www.google.com/search?q=3.5"), ("c++ & a.b", "https://www.google.com/search?q=c%2B%2B%20%26%20a.b")] {
            XCTAssertEqual(Browser.typed(words), goes)
        }
        XCTAssertNil(Browser.typed("  "))
    }
}

/// The browser by itself. The Mac's part says yes to all but what's in `no`.
@MainActor
final class BrowserSessionTests: XCTestCase {
    private var session: BrowserSession!
    private var window: UIWindow!
    private var asked: [String] = []
    private var no: [String: Browser.Verdict] = [:]
    private var turns: [String: String] = [:]
    private var slow = ""

    override func setUp() async throws {
        (MadeUpSite.pages, MadeUpSite.loaded, asked, no, turns) = (["https://example.com/": MadeUpSite.shop], [], [], [:], [:])
        session = BrowserSession(rules: nil, load: { MadeUpSite.load($0, $1) }) { [weak self] url, kind, driver in
            self?.asked.append("\(kind.rawValue) \(driver.rawValue) \(url)")
            let plain = String(url.prefix { $0 != "#" })
            if plain == self?.slow { try? await Task.sleep(nanoseconds: 8_000_000_000) }
            return self?.no[plain] ?? Browser.Verdict(ok: true, url: self?.turns[plain] ?? plain)
        }
        window = UIWindow(frame: CGRect(x: 0, y: 0, width: 390, height: 600))
        window.addSubview(session.web)
        window.isHidden = false
    }

    override func tearDown() async throws {
        session.end()
        window.isHidden = true
        (session, window) = (nil, nil)
    }

    private func does(_ step: String, _ more: (inout ScreenCommand) -> Void = { _ in }) async -> Browser.Answer {
        var c = ScreenCommand(id: "c", act: "browser", what: nil, document: nil)
        c.step = step
        more(&c)
        return await session.does(c)
    }

    private func open(_ url: String = "https://example.com/") async throws -> [String: Any] {
        let got = await does("open") { $0.url = url }
        XCTAssertNil(got.why)
        return try XCTUnwrap(got.page)
    }

    private func control(_ page: [String: Any], _ name: String) throws -> [String: Any] {
        try XCTUnwrap((page["controls"] as? [[String: Any]])?.first { $0["name"] as? String == name }, name)
    }

    func testAPageIsReadAsTheMacWantsIt() async throws {
        let page = try await open()
        XCTAssertEqual(asked, ["page assistant https://example.com/"])
        XCTAssertEqual(page["url"] as? String, "https://example.com/")
        XCTAssertEqual(page["title"] as? String, "Kettles")
        XCTAssertEqual(page["asks_secrets"] as? Bool, false)
        XCTAssertEqual(page["more"] as? Bool, false)
        let text = try XCTUnwrap(page["text"] as? String)
        XCTAssertTrue(text.hasPrefix("Red kettles\nTwo good ones."), text)
        XCTAssertFalse(text.contains("Hidden"))
        let controls = try XCTUnwrap(page["controls"] as? [[String: Any]])
        XCTAssertEqual(controls.map { "\($0["n"]!) \($0["kind"]!) \($0["name"]!)" }, ["1 box Search", "2 button Find", "3 link The first", "4 button Write", "5 button Add it", "6 choice color"])
        XCTAssertFalse(controls.contains { "\($0)".contains("old words") })          // what's in a box stays here
        XCTAssertEqual(controls[1]["form_action"] as? String, "https://example.com/find")
        XCTAssertEqual(controls[1]["form"] as? Int, 1)
        XCTAssertEqual(controls[2]["href"] as? String, "https://example.com/one")
        XCTAssertEqual([controls[0]["type"] as? String, controls[0]["id"] as? String, controls[2]["role"] as? String], ["search", "q", "link"])
        XCTAssertFalse(session.helping)
        XCTAssertEqual(session.site, "example.com")
    }

    func testAButtonIsPressedOnceAndOnlyOnThePageItWasSeenOn() async throws {
        var page = try await open(), it = try control(page, "Add it")
        let pointed = await does("point") { $0.mark = page["mark"] as? String; $0.n = it["n"] as? Int }
        XCTAssertNil(pointed.why)
        let other = await does("point") { $0.mark = page["mark"] as? String; $0.n = 2 }
        XCTAssertNil(other.why, "pointing leaves the page as it was looked at")
        let old = page["mark"] as? String
        let looked = await does("look")
        page = try XCTUnwrap(looked.page)
        it = try control(page, "Add it")
        let stale = await does("press") { $0.mark = old; $0.n = it["n"] as? Int }
        XCTAssertEqual(stale.why, "moved")
        let pressed = await does("press") { $0.mark = page["mark"] as? String; $0.n = it["n"] as? Int }
        XCTAssertNil(pressed.why)
        XCTAssertEqual(pressed.page?["title"] as? String, "Pressed 1")
        let again = await does("press") { $0.mark = page["mark"] as? String; $0.n = it["n"] as? Int }
        XCTAssertEqual(again.why, "moved")
        page = try XCTUnwrap(pressed.page)
        _ = try await session.web.evaluateJavaScript("document.getElementById('add').textContent = 'Buy it now'; 1")
        let renamed = await does("press") { $0.mark = page["mark"] as? String; $0.n = it["n"] as? Int }
        XCTAssertEqual(renamed.why, "moved")
        _ = try await session.web.evaluateJavaScript("document.getElementById('add').remove(); 1")
        let gone = await does("press") { $0.mark = page["mark"] as? String; $0.n = it["n"] as? Int }
        XCTAssertEqual(gone.why, "gone")
        let title = try await session.web.evaluateJavaScript("document.title") as? String
        XCTAssertEqual(title, "Pressed 1")
    }

    func testWordsGoInABoxAndAreSentButNeverInAPrivateOne() async throws {
        let page = try await open(), box = try control(page, "Search")
        let typed = await does("type") { $0.mark = page["mark"] as? String; $0.n = box["n"] as? Int; $0.text = "blue \"kettles\"" }
        XCTAssertNil(typed.why)
        XCTAssertEqual(typed.page?["title"] as? String, "Looked for blue \"kettles\"")
        MadeUpSite.pages["https://example.com/in"] = "<input name=user aria-label=Name><input type=password aria-label=Secret><button onclick=\"document.title='in'\">Go on</button>"
        let door = try await open("https://example.com/in")
        XCTAssertEqual(door["asks_secrets"] as? Bool, true)
        let secret = try control(door, "Secret"), go = try control(door, "Go on")
        let never = await does("type") { $0.mark = door["mark"] as? String; $0.n = secret["n"] as? Int; $0.text = "x" }
        XCTAssertEqual(never.why, "gone")
        let nor = await does("press") { $0.mark = door["mark"] as? String; $0.n = go["n"] as? Int }
        XCTAssertEqual(nor.why, "moved")
        let title = try await session.web.evaluateJavaScript("document.title") as? String
        XCTAssertEqual(title, "")
    }

    func testWhatAsksForSomethingPrivate() async throws {
        for (html, asks) in [("<input autocomplete='cc-number'>", true), ("<input name=cardNumber>", true), ("<input placeholder='Verification code'>", true),
                             ("<input type=password style='display:none'>", false), ("<input name=q><input name=zipcode>", false),
                             ("<iframe src='about:blank' srcdoc='<input type=password>' width=200 height=80></iframe>", true),
                             ("<div id=h></div><script>h.attachShadow({mode:'open'}).innerHTML='<input type=password>'</script>", true)] {
            MadeUpSite.pages["https://example.com/p"] = html
            let page = try await open("https://example.com/p")
            XCTAssertEqual(page["asks_secrets"] as? Bool, asks, html)
        }
    }

    func testScrolledDownItReadsFromThere() async throws {
        MadeUpSite.pages["https://example.com/long"] = (0..<200).map { "<p>Line \($0).</p>" }.joined()
        let top = try await open("https://example.com/long")
        XCTAssertTrue((top["text"] as! String).hasPrefix("Line 0."))
        let down = await does("scroll") { $0.way = "down" }
        XCTAssertFalse((down.page?["text"] as! String).contains("Line 0."))
        XCTAssertNotEqual(down.page?["mark"] as? String, top["mark"] as? String)
        let end = await does("scroll") { $0.way = "bottom" }
        XCTAssertTrue((end.page?["text"] as! String).contains("Line 199."))
        XCTAssertFalse((end.page?["text"] as! String).contains("Line 100."))
        MadeUpSite.pages["https://example.com/huge"] = "<p>" + String(repeating: "word \u{1F600} ", count: 4000)
        let huge = try await open("https://example.com/huge")
        XCTAssertEqual(huge["more"] as? Bool, true)
        XCTAssertLessThanOrEqual((huge["text"] as! String).utf16.count, 8000)
        XCTAssertTrue(JSONSerialization.isValidJSONObject(huge))
    }

    func testANoIsANo() async throws {
        no["https://bad.example.com/"] = Browser.Verdict(why: "it's on a list of unsafe sites")
        let got = await does("open") { $0.url = "https://bad.example.com/" }
        XCTAssertEqual(got.why, "blocked")
        XCTAssertEqual(MadeUpSite.loaded, [])
        XCTAssertEqual(session.note, "That stays closed: it's on a list of unsafe sites.")
        let none = await does("look")
        XCTAssertEqual(none.why, "closed")
        MadeUpSite.pages["https://example.com/away"] = "<p>Here<script>setTimeout(() => location.href = 'https://bad.example.com/', 50)</script>"
        let away = await does("open") { $0.url = "https://example.com/away" }
        XCTAssertEqual(away.why, "blocked")
        XCTAssertEqual(MadeUpSite.loaded, ["https://example.com/away"])
        XCTAssertEqual(session.site, "example.com")
        var shut: String?
        session.shuts = { shut = $0 }
        no["https://example.com/off"] = Browser.Verdict(why: "the browser is off on this line", close: true)
        _ = await does("open") { $0.url = "https://example.com/off" }
        XCTAssertEqual(shut, "the browser is off on this line")
    }

    func testALinkElsewhereIsLoadedFromHereAndAWindowIsThisOne() async throws {
        MadeUpSite.pages["https://example.com/links"] = "<a href='https://other.example.com/a'>Away</a> <a href='https://third.example.com/' target=_blank>New window</a> <a href='mailto:sam@example.com'>Write</a>"
        MadeUpSite.pages["https://other.example.com/a"] = "<title>Other</title><p>There"
        var page = try await open("https://example.com/links")
        let away = try control(page, "Away")["n"] as? Int
        let there = await does("press") { $0.mark = page["mark"] as? String; $0.n = away }
        XCTAssertEqual(there.page?["title"] as? String, "Other")
        XCTAssertEqual(MadeUpSite.loaded.last, "https://other.example.com/a")
        page = try await open("https://example.com/links")
        let new = try control(page, "New window")["n"] as? Int
        let window = await does("press") { $0.mark = page["mark"] as? String; $0.n = new }
        XCTAssertEqual(window.page?["url"] as? String, "https://third.example.com/")
        XCTAssertTrue(asked.contains("window assistant https://third.example.com/"))
        page = try await open("https://example.com/links")
        let write = try control(page, "Write")["n"] as? Int
        let mail = await does("press") { $0.mark = page["mark"] as? String; $0.n = write }
        XCTAssertNil(mail.why)                                               // it was pressed, and went nowhere
        XCTAssertEqual(mail.page?["url"] as? String, "https://example.com/links")
        XCTAssertNotNil(session.note)
    }

    func testTheMacsTidierAddressIsTheOneThatOpens() async throws {
        turns["http://example.com/b"] = "https://example.com/b"
        MadeUpSite.pages["https://example.com/b"] = "<title>B</title>"
        let page = try await open("http://example.com/b#part")
        XCTAssertEqual(page["url"] as? String, "https://example.com/b#part")
        XCTAssertEqual(MadeUpSite.loaded, ["https://example.com/b#part"])
        // Where a page may go by itself, by the same rules.
        turns["http://example.com/c"] = "https://example.com/c"
        let tidied = await session.mayGo(URL(string: "http://example.com/c")!, isGet: true, tapped: false)
        XCTAssertFalse(tidied)
        XCTAssertEqual(MadeUpSite.loaded.last, "https://example.com/c")
        let sent = await session.mayGo(URL(string: "http://example.com/c")!, isGet: false, tapped: false)
        XCTAssertFalse(sent)
        XCTAssertEqual(session.note, "That page wasn't safe to send anything to, so nothing was sent.")
        let app = await session.mayGo(URL(string: "tel:5550100")!, isGet: true, tapped: true)
        XCTAssertFalse(app)
    }

    func testFramesAreAskedAboutOneByOne() async throws {
        _ = try await open()
        asked = []
        no["https://ads.example.com/"] = Browser.Verdict(why: "no")
        for (url, may) in [("about:srcdoc", true), ("blob:https://example.com/1", true), ("https://maps.example.com/", true), ("https://maps.example.com/", true),
                           ("https://ads.example.com/", false), ("http://maps.example.com/", false), ("itms-apps://x", false)] {
            let got = await session.mayFrame(URL(string: url)!)
            XCTAssertEqual(got, may, url)
        }
        XCTAssertEqual(asked, ["frame person https://maps.example.com/", "frame person https://ads.example.com/"])
    }

    func testAPageNeverLearnsWhereItIs() async throws {
        MadeUpSite.pages["https://example.com/place"] = "<script>navigator.geolocation.getCurrentPosition(() => document.title = 'told', e => document.title = 'no ' + e.code)</script>"
        let page = try await open("https://example.com/place")
        XCTAssertEqual(page["title"] as? String, "no 1")
        let kept = session.web.configuration.websiteDataStore.isPersistent
        XCTAssertFalse(kept)
    }

    func testAnotherPlaceOnTheSamePage() async throws {
        MadeUpSite.pages["https://example.com/long"] = "<p id=top>Top</p><div style='height:3000px'></div><p id=end>The end</p>"
        _ = try await open("https://example.com/long")
        let end = try await open("https://example.com/long#end")
        XCTAssertEqual(end["url"] as? String, "https://example.com/long#end")
        XCTAssertFalse((end["text"] as! String).contains("Top"))
        _ = try await session.web.evaluateJavaScript("history.pushState(null, '', '/next'); 1")
        let next = await does("look")
        XCTAssertEqual(next.page?["url"] as? String, "https://example.com/next")
        MadeUpSite.pages["https://example.com/b"] = "<title>B</title>"
        let b = try await open("https://example.com/b")
        XCTAssertEqual(b["title"] as? String, "B")
    }

    func testOneThatNeverCameIsAskedForAgain() async throws {
        _ = try await open()
        MadeUpSite.pages["https://example.com/late"] = "<title>Late</title>"
        MadeUpSite.silent = true
        defer { MadeUpSite.silent = false }
        await session.go("https://example.com/late", by: .person)
        session.webView(session.web, didFailProvisionalNavigation: nil, withError: URLError(.networkConnectionLost))
        XCTAssertEqual(session.note, "That page didn't load.")
        MadeUpSite.silent = false
        session.reload()
        for _ in 0..<200 where session.web.title != "Late" { try await Task.sleep(nanoseconds: 20_000_000) }
        XCTAssertEqual(session.web.title, "Late")
        MadeUpSite.silent = true
        await session.go("https://example.com/", by: .person)
        session.stop()
        MadeUpSite.silent = false
        session.reload()
        for _ in 0..<200 where session.web.title != "Kettles" { try await Task.sleep(nanoseconds: 20_000_000) }
        XCTAssertEqual(session.web.title, "Kettles")
    }

    func testALookDoesntWaitForAPageThatNeverEnds() async throws {
        _ = try await open()
        slow = "https://example.com/slow"
        let asking = Task { await session.go("https://example.com/slow", by: .person) }
        try await Task.sleep(nanoseconds: 100_000_000)
        let began = Date()
        let got = await does("look")
        XCTAssertNil(got.why)
        XCTAssertLessThan(Date().timeIntervalSince(began), 6)
        session.stop()
        _ = await asking.value
        XCTAssertFalse(MadeUpSite.loaded.contains("https://example.com/slow"))
    }

    func testAPressNobodyHeardOfIsntCalledDone() async throws {
        MadeUpSite.pages["https://example.com/stuck"] = "<button onclick='const t = Date.now(); while (Date.now() - t < 7000);'>Go</button>"
        let page = try await open("https://example.com/stuck")
        let got = await does("press") { $0.mark = page["mark"] as? String; $0.n = 1 }
        XCTAssertEqual(got.why, "no_answer")
    }

    func testAPagesOwnBoxIsTheirsToAnswer() async throws {
        MadeUpSite.pages["https://example.com/sure"] = "<button id=b onclick=\"document.title = 'said ' + confirm('Remove this?')\">Remove</button>"
        let page = try await open("https://example.com/sure")
        let pressed = await does("press") { $0.mark = page["mark"] as? String; $0.n = 1 }
        XCTAssertEqual(pressed.page?["title"] as? String, "said false")
        XCTAssertNil(session.question)
        _ = try await session.web.evaluateJavaScript("setTimeout(() => b.click(), 0); 1")
        for _ in 0..<200 where session.question == nil { try await Task.sleep(nanoseconds: 10_000_000) }
        XCTAssertEqual(session.question?.words, "Remove this?")
        XCTAssertEqual(session.question?.isAsked, true)
        let busy = await does("look")
        XCTAssertEqual(busy.why, "busy")
        session.answer(true)
        for _ in 0..<200 where session.web.title != "said true" { try await Task.sleep(nanoseconds: 10_000_000) }
        XCTAssertEqual(session.web.title, "said true")
        _ = try await session.web.evaluateJavaScript("setTimeout(() => b.click(), 0); 1")
        for _ in 0..<200 where session.question == nil { try await Task.sleep(nanoseconds: 10_000_000) }
        session.end()                                                        // every one gets its answer, or WebKit stops the app
        XCTAssertNil(session.question)
    }

    func testShutItDoesNothingMore() async {
        session.end()
        let got = await does("open") { $0.url = "https://example.com/" }
        XCTAssertEqual(got.why, "closed")
        let may = await session.mayGo(URL(string: "https://example.com/")!, isGet: true, tapped: false)
        XCTAssertFalse(may)
        XCTAssertEqual(asked, [])
    }
}

/// The browser as part of the app, against the made-up Mac.
@MainActor
final class BrowserTests: SurfaceCase {
    override func setUp() async throws {
        try await super.setUp()
        (MadeUpSite.pages, MadeUpSite.loaded) = (["https://example.com/": MadeUpSite.shop], [])
        TalkingMac.does["GET /browser/blocking"] = { asked in
            SurfaceCase.gives(asked.query["have"] == "r1" ? ["mark": "r1", "same": true] : ["mark": "r1", "rules": [["trigger": ["url-filter": "^ftp:"], "action": ["type": "block"]]]])
        }
        TalkingMac.does["POST /browser/check"] = { asked in SurfaceCase.gives(["ok": true, "url": asked.said["url"]!, "site": "example.com", "why": "", "close": false]) }
        TalkingMac.does["POST /browser/closed"] = { _ in SurfaceCase.gives(["ok": true]) }
    }

    private func run(_ commands: [[String: Any]]) {
        surface.wentAway()
        hands(commands)
        surface.cameBack()
    }

    private var page: [String: Any]? { TalkingMac.all("POST /screen").last?.said["page"] as? [String: Any] }

    func testTheAssistantOpensReadsAndCloses() async {
        run([["id": "b1", "do": "browser", "act": "open", "url": "https://example.com/"]])
        await until("it's open") { said == ["b1 ok"] }
        XCTAssertEqual(page?["title"] as? String, "Kettles")
        XCTAssertEqual(surface.top?.what, "browser")
        let order = TalkingMac.asked.map(\.what)
        XCTAssertLessThan(order.firstIndex(of: "GET /browser/blocking")!, order.firstIndex(of: "POST /browser/check")!)
        await until("it says what's open") { showing.last == "browser" }
        let opened = TalkingMac.all("POST /app").count
        TalkingMac.does["GET /me"] = { _ in SurfaceCase.gives(["assistant": "Juniper", "person": "Sam", "name": "phone", "menu": ["browser": true]]) }
        await settings.look()                                                // back in the app: the Mac would take that for no page
        XCTAssertEqual(TalkingMac.all("POST /app").count, opened)
        run([["id": "b2", "do": "browser", "act": "look"], ["id": "b2", "do": "browser", "act": "look"]])
        await until("it's read again, once") { said == ["b1 ok", "b2 ok"] }
        run([["id": "b3", "do": "browser", "act": "close"], ["id": "b4", "do": "browser", "act": "look"]])
        await until("it's shut") { said.suffix(2) == ["b3 ok", "b4 closed"] }
        XCTAssertNil(surface.top)
        await until("the Mac hears") { TalkingMac.all("POST /browser/closed").count == 1 }
        await settings.look()
        XCTAssertEqual(TalkingMac.all("POST /app").count, opened + 1)
        run([["id": "b5", "do": "browser", "act": "open", "url": "https://example.com/"]])
        await until("and again, with the rules it had") { said.last == "b5 ok" }
        XCTAssertEqual(TalkingMac.all("GET /browser/blocking").last?.query["have"], "r1")
    }

    func testNoRulesNoBrowser() async {
        for bad: TalkingMac.Does in [.answers(404, Data("{}".utf8)), SurfaceCase.gives(["mark": "x", "rules": [["trigger": ["url-filter": "("], "action": ["type": "block"]]]])] {
            TalkingMac.does["GET /browser/blocking"] = { _ in bad }
            let n = said.count
            run([["id": "b\(n)", "do": "browser", "act": "open", "url": "https://example.com/"]])
            await until("it couldn't") { said.count == n + 1 }
            XCTAssertEqual(said.last, "b\(n) failed")
        }
        XCTAssertEqual(MadeUpSite.loaded, [])
        XCTAssertNil(surface.top)
        surface.openBrowser()
        await until("it says so") { surface.note != nil }
    }

    func testClosedByHandTheMacIsToldUntilItHears() async {
        surface.cameBack()
        surface.openBrowser(URL(string: "https://example.com/one"))
        await until("it's open") { MadeUpSite.loaded == ["https://example.com/one"] }
        XCTAssertEqual(TalkingMac.all("POST /browser/check").first?.said as? [String: String], ["url": "https://example.com/one", "kind": "link", "driver": "person"])
        TalkingMac.does["POST /browser/closed"] = { _ in .drops([]) }
        surface.putAway()
        XCTAssertNil(surface.top)
        await until("it tried again") { TalkingMac.all("POST /browser/closed").count > 2 }
        // A page opened meanwhile: "closed" mustn't come after it.
        surface.openBrowser(URL(string: "https://example.com/two"))
        await until("it's open") { MadeUpSite.loaded.last == "https://example.com/two" }
        let n = TalkingMac.all("POST /browser/closed").count
        try? await Task.sleep(nanoseconds: 150_000_000)
        XCTAssertEqual(TalkingMac.all("POST /browser/closed").count, n)
    }

    func testItsStillToldWhenOpeningAgainCameToNothing() async {
        surface.cameBack()
        surface.openBrowser()
        await until("it's open") { surface.top?.what == "browser" }
        TalkingMac.does["POST /browser/closed"] = { _ in .drops([]) }
        surface.putAway()
        await until("it tried") { TalkingMac.all("POST /browser/closed").count > 1 }
        TalkingMac.does["GET /browser/blocking"] = { _ in .answers(500, Data("{}".utf8)) }
        surface.openBrowser()
        await until("it says so") { surface.note != nil }
        XCTAssertNil(surface.top)
        TalkingMac.does["POST /browser/closed"] = { _ in SurfaceCase.gives(["ok": true]) }
        let n = TalkingMac.all("POST /browser/closed").count
        await until("it's told") { TalkingMac.all("POST /browser/closed").count == n + 1 }
        try? await Task.sleep(nanoseconds: 150_000_000)
        XCTAssertEqual(TalkingMac.all("POST /browser/closed").count, n + 1)
    }

    func testAnAnswerThatDidntGetThroughIsSaidAgainAndNothingIsDoneTwice() async {
        run([["id": "b1", "do": "browser", "act": "open", "url": "https://example.com/"]])
        await until("it's open") { said == ["b1 ok"] }
        TalkingMac.does["POST /screen"] = { _ in TalkingMac.all("POST /screen").count == 2 ? .drops([]) : SurfaceCase.gives(["ok": true]) }
        let controls = page?["controls"] as? [[String: Any]], n = controls?.first { $0["name"] as? String == "Add it" }?["n"] as? Int
        run([["id": "b2", "do": "browser", "act": "press", "mark": page?["mark"] as? String ?? "", "n": n ?? 0]])
        await until("it's said again") { said == ["b1 ok", "b2 ok", "b2 ok"] }
        XCTAssertEqual(page?["title"] as? String, "Pressed 1")
    }

    func testTheMacShutsItAndAnotherMacEndsIt() async {
        TalkingMac.does["POST /browser/check"] = { asked in
            SurfaceCase.gives(["ok": false, "url": "", "site": "", "why": "the browser is off on this line", "close": true])
        }
        surface.cameBack()
        surface.openBrowser(URL(string: "https://example.com/"))
        await until("it's shut") { surface.note == "The browser is closed: the browser is off on this line." }
        XCTAssertNil(surface.top)
        XCTAssertEqual(MadeUpSite.loaded, [])
        surface.openBrowser()
        await until("it's open") { surface.top?.what == "browser" }
        XCTAssertTrue(settings.hasPage)
        XCTAssertTrue(settings.forget())
        XCTAssertFalse(settings.hasPage)
        XCTAssertNil(surface.top)
    }
}
