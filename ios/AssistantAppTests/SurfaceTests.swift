// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import Combine
import XCTest
@testable import AssistantApp

/// What's up, against a made-up Mac, with something in place of the views: they
/// say what's there as soon as it's put up, unless `blind`.
@MainActor
class SurfaceCase: XCTestCase {
    var surface: Surface!
    var settings: SettingsStore!
    var blind = false
    /// How long it meant to wait, each time.
    var naps: [Double] = []
    private var watch: AnyCancellable?

    override func setUp() async throws {
        TalkingMac.start()
        (blind, naps) = (false, [])
        TalkingMac.does["GET /screen"] = { _ in .begins([]) }
        TalkingMac.does["GET /document"] = { _ in SurfaceCase.gives(["up": false]) }
        TalkingMac.does["GET /home"] = { _ in SurfaceCase.gives(["mark": "none", "tiles": []]) }
        for what in ["POST /screen", "POST /showing", "POST /document", "POST /app"] { TalkingMac.does[what] = { _ in SurfaceCase.gives(["ok": true, "blocks": []]) } }
        let key = PhoneKey(point: Data(count: 65), saved: Data([7]), sign: { _ in Data([1]) })
        let c = URLSessionConfiguration.ephemeral
        c.protocolClasses = [TalkingMac.self]
        let session = URLSession(configuration: c)
        var data: Data? = try JSONEncoder().encode(Held(pairing: Pairing(host: "home-mac.made-up.ts.net", port: 443, key: key.saved, assistant: "Juniper")))
        settings = SettingsStore(kept: .init(ready: { true }, read: { data.map(KeychainHelper.Found.item) ?? .nothing },
                                             write: { data = $0; return true }, delete: { data = nil; return true }),
                                 client: { BridgeClient(host: $0.host, port: $0.port, key: key, session: session) })
        surface = Surface(settings: settings, sleep: { [weak self] s in self?.naps.append(s); try? await Task.sleep(nanoseconds: UInt64(min(s, 0.02) * 1e9)) },
                          load: { MadeUpSite.load($0, $1) })
        var last: String?
        watch = surface.$layers.receive(on: DispatchQueue.main).sink { [weak self] layers in
            MainActor.assumeIsolated {
                guard let self, !self.blind else { return }
                if let mark = layers.last?.mark { self.surface.drew(mark) } else if let last { self.surface.tookDown(last) }
                last = layers.last?.mark
            }
        }
    }

    override func tearDown() async throws {
        surface.wentAway()
        (watch, surface) = (nil, nil)
        try await Task.sleep(nanoseconds: 30_000_000)                       // what was on its way isn't the next test's
    }

    static func gives(_ what: [String: Any]) -> TalkingMac.Does { .answers(200, try! JSONSerialization.data(withJSONObject: what)) }

    /// The Mac hands these over, once, and then has nothing more.
    func hands(_ commands: [[String: Any]]) {
        var left = commands
        TalkingMac.does["GET /screen"] = { _ in
            guard !left.isEmpty else { return .begins([]) }
            defer { left = [] }
            return SurfaceCase.gives(["do": left])
        }
    }

    func until(_ what: String = "", _ yes: () -> Bool, file: StaticString = #filePath, line: UInt = #line) async {
        for _ in 0..<400 where !yes() { try? await Task.sleep(nanoseconds: 10_000_000) }
        XCTAssertTrue(yes(), "never happened: \(what), \(TalkingMac.asked.map(\.what))", file: file, line: line)
    }

    /// What was said of each command: its id, and why not.
    var said: [String] { TalkingMac.all("POST /screen").map { "\($0.said["id"]!) \($0.said["ok"] as! Bool ? "ok" : $0.said["why"] as! String)" } }
    var closed: [String] { TalkingMac.all("POST /document").filter { $0.said["how"] as? String == "closed" }.compactMap { $0.said["key"] as? String } }
    var drawn: [String] { TalkingMac.all("POST /document").filter { $0.said["how"] as? String == "drawn" }.compactMap { $0.said["go"] as? String } }
    var showing: [String] { TalkingMac.all("POST /showing").compactMap { $0.said["what"] as? String } }
}

@MainActor
final class SurfaceTests: SurfaceCase {
    private func answers(_ page: [String: Any]) {
        TalkingMac.does["GET /document"] = { asked in
            asked.query["have"] == page["go"] as? String ? SurfaceCase.gives(["up": true, "key": page["key"]!, "go": page["go"]!, "same": true]) : SurfaceCase.gives(page)
        }
    }

    func testADocumentIsDrawnAndTheMacIsToldOnce() async {
        surface.cameBack()
        await until("it has looked") { !TalkingMac.all("GET /screen").isEmpty }
        answers(Paper.up())
        surface.wentAway()
        hands([["id": "c1", "do": "show", "what": "document", "document": Paper.id, "version": 1]])
        surface.cameBack()
        await until("it's done") { said == ["c1 ok"] }
        XCTAssertEqual(surface.top?.title, "Camping")
        XCTAssertEqual(drawn, ["g1"])
        let order = TalkingMac.asked.map(\.what)
        XCTAssertLessThan(order.firstIndex(of: "POST /document")!, order.firstIndex(of: "POST /screen")!)
        await until("it's asked for again") { TalkingMac.all("GET /document").filter { $0.query["have"] == "g1" }.count > 2 }
        XCTAssertEqual(drawn, ["g1"])
        await until("it says what's open") { showing.last == "document" }
    }

    func testAChangedOneIsDrawnAgainAndOneTakenDownGoes() async {
        answers(Paper.up())
        surface.cameBack()                                                  // up when the app was closed, and up again
        await until("it's up") { drawn == ["g1"] }
        answers(Paper.up(go: "g2", title: "Camping again", version: 2))
        await until("the new one's up") { drawn == ["g1", "g2"] }
        XCTAssertEqual(surface.top?.title, "Camping again")
        XCTAssertEqual(surface.layers.count, 1)
        TalkingMac.does["GET /document"] = { _ in SurfaceCase.gives(["up": false]) }
        await until("it's gone") { surface.layers.isEmpty }
        XCTAssertEqual(closed, [])                                          // the Mac's doing, not theirs
        await until("it says so") { showing.last == "home" }
    }

    func testPutAwayByHandItsUnderWhatWasThereBefore() async {
        answers(Paper.up())
        TalkingMac.does["GET /panel"] = { _ in SurfaceCase.gives(Rows.panel("weather")) }
        surface.cameBack()
        await until("it's up") { surface.top?.what == "document" }
        surface.open(.weather)
        await until("it's up") { surface.top?.what == "weather" }
        XCTAssertEqual(surface.layers.map(\.what), ["document", "weather"])
        surface.putAway()
        XCTAssertEqual(surface.top?.what, "document")
        XCTAssertEqual(closed, [])
        surface.putAway()
        XCTAssertNil(surface.top)
        await until("the Mac hears") { closed == ["\(Paper.id):1:5.0"] }
    }

    func testPutAwayWithNoSignalTheMacHearsLater() async {
        answers(Paper.up())
        surface.cameBack()
        await until("it's up") { drawn == ["g1"] }
        TalkingMac.does["POST /document"] = { _ in .drops([]) }
        surface.putAway()
        await until("it tried") { closed.count == 1 }
        TalkingMac.does["POST /document"] = { _ in SurfaceCase.gives(["ok": true]) }
        surface.wentAway()
        hands([["id": "c1", "do": "close"]])
        surface.cameBack()
        await until("it says it again") { closed.count == 2 }
        XCTAssertNil(surface.top)
    }

    func testWhatTheMacCouldntTakeInIsSaidAgainOnceItAnswers() async {
        answers(Paper.up())
        for what in ["POST /document", "POST /showing"] { TalkingMac.does[what] = { _ in .answers(503, Data("{}".utf8)) } }
        TalkingMac.does["GET /screen"] = { _ in SurfaceCase.gives(["do": []]) }
        surface.cameBack()
        await until("it goes on saying so") { drawn.count > 2 && showing.count > 2 }
        for what in ["POST /document", "POST /showing"] { TalkingMac.does[what] = { _ in SurfaceCase.gives(["ok": true]) } }
        try? await Task.sleep(nanoseconds: 100_000_000)
        let n = [drawn.count, showing.count]
        XCTAssertEqual(showing.last, "document")
        try? await Task.sleep(nanoseconds: 100_000_000)
        XCTAssertEqual([drawn.count, showing.count], n)                     // and once it's heard, that's that
        TalkingMac.does["POST /document"] = { _ in .answers(503, Data("{}".utf8)) }
        surface.putAway()
        await until("it goes on saying that too") { closed.count > 2 }
        TalkingMac.does["POST /document"] = { _ in .answers(409, Data("{}".utf8)) }
        try? await Task.sleep(nanoseconds: 100_000_000)
        let m = closed.count
        try? await Task.sleep(nanoseconds: 100_000_000)
        XCTAssertEqual(closed.count, m)                                     // a no is an answer
    }

    func testAMacThatForgotWhatItSentIsToldAgain() async {
        answers(Paper.up())
        TalkingMac.does["POST /document"] = { _ in
            TalkingMac.all("POST /document").count == 1 ? .answers(409, Data("{}".utf8)) : SurfaceCase.gives(["ok": true])
        }
        surface.cameBack()
        await until("it's told again") { drawn == ["g1", "g1"] }
        XCTAssertEqual(TalkingMac.all("GET /document").map { $0.query["have"] ?? "" }.prefix(2), ["", "g1"])
    }

    func testNothingIsCalledDrawnWhileSomethingsOverIt() async {
        surface.cameBack()
        await until("it has looked") { !TalkingMac.all("GET /screen").isEmpty }
        surface.cover = "settings"
        await until("it says so") { showing.last == "settings" }
        let asked = TalkingMac.all("GET /screen").count
        TalkingMac.does["POST /document"] = { asked in SurfaceCase.gives(asked.said["how"] as? String == "open" ? Paper.up() : ["ok": true]) }
        answers(Paper.up())
        surface.openDocument(Paper.id)
        await until("it's up") { surface.top != nil }
        try? await Task.sleep(nanoseconds: 80_000_000)
        XCTAssertEqual(drawn, [])
        XCTAssertEqual(TalkingMac.all("GET /screen").count, asked)
        surface.cover = nil
        await until("now it is") { drawn == ["g1"] }
        await until("and it asks again") { TalkingMac.all("GET /screen").count > asked }
    }

    func testOneWithAPartItCantDrawIsShownButNotCalledDrawn() async {
        surface.cameBack()
        await until("it has looked") { !TalkingMac.all("GET /screen").isEmpty }
        answers(Paper.up(blocks: [["type": "paragraph", "text": "Hi"], ["type": "hologram"]]))
        surface.wentAway()
        hands([["id": "c1", "do": "show", "what": "document", "document": Paper.id]])
        surface.cameBack()
        await until("it says so") { said == ["c1 part"] }
        XCTAssertEqual(surface.top?.what, "document")
        XCTAssertEqual(drawn, [])
    }

    func testNothingStaysOnceItsAnotherMacs() async {
        answers(Paper.up())
        surface.cameBack()
        await until("it's up") { surface.top != nil }
        XCTAssertTrue(settings.forget())
        XCTAssertTrue(surface.layers.isEmpty)
        try? await Task.sleep(nanoseconds: 50_000_000)                      // what was on its way still gets there
        let n = TalkingMac.asked.count
        try? await Task.sleep(nanoseconds: 100_000_000)
        XCTAssertEqual(TalkingMac.asked.count, n)
    }

    func testAPhoneTheMacDoesntKnowStopsAskingByItself() async {
        for what in ["GET /screen", "GET /document", "POST /showing"] { TalkingMac.does[what] = { _ in .answers(401, Data("{}".utf8)) } }
        surface.cameBack()
        await until("it's told") { settings.trouble == .notPaired }
        try? await Task.sleep(nanoseconds: 150_000_000)
        let n = TalkingMac.asked.count
        for _ in 0..<5 { surface.cameBack() }
        try? await Task.sleep(nanoseconds: 150_000_000)
        XCTAssertEqual(TalkingMac.asked.count, n)
        XCTAssertLessThanOrEqual(n, 4)                                      // the door alerts the owner at five
    }
}
