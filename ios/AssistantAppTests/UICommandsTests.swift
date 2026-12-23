// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import XCTest
@testable import AssistantApp

@MainActor
final class UICommandsTests: SurfaceCase {
    private func run(_ commands: [[String: Any]]) async {
        surface.wentAway()
        hands(commands)
        surface.cameBack()
    }

    func testEachIsDoneOnceWhateverItsHanded() async {
        var pages = 0
        TalkingMac.does["GET /panel"] = { _ in
            pages += 1
            return SurfaceCase.gives(Rows.panel("news"))
        }
        await run([["id": "c1", "do": "show", "what": "news"]])
        await until("it's up") { said == ["c1 ok"] }
        surface.putAway()
        let was = pages
        await run([["id": "c1", "do": "show", "what": "news"], ["id": "c2", "do": "close"]])
        await until("it says the same") { said == ["c1 ok", "c1 ok", "c2 ok"] }
        XCTAssertEqual(pages, was)
        XCTAssertNil(surface.top)
    }

    func testTheAppsOwnScreensOpenAndClose() async {
        TalkingMac.does["GET /documents"] = { _ in
            SurfaceCase.gives(["documents": [["id": Paper.id, "title": "Camping", "kind": "document", "by": "desk", "when": "7:02 AM", "asks": 0, "up": false]]])
        }
        TalkingMac.does["GET /panel"] = { asked in SurfaceCase.gives(Rows.panel(asked.query["which"]!)) }
        await run([["id": "c1", "do": "show", "what": "documents"], ["id": "c2", "do": "show", "what": "jobs"]])
        await until("they're up") { said == ["c1 ok", "c2 ok"] }
        XCTAssertEqual(surface.layers.map(\.what), ["documents", "jobs"])
        await run([["id": "c3", "do": "close", "what": "jobs"]])
        await until("it's away") { said.last == "c3 ok" }
        XCTAssertEqual(surface.layers.map(\.what), ["documents"])
        await run([["id": "c4", "do": "show", "what": "conversation"]])
        await until("they're all away") { said.last == "c4 ok" }
        XCTAssertNil(surface.top)
    }

    func testWhatItCantDoItSays() async {
        await run([["id": "c1", "do": "show", "what": "messages"], ["id": "c2", "do": "browser", "act": "open", "url": "https://example.com"],
                   ["id": "c3", "do": "show", "what": "jobs"], ["id": "c4", "do": "show", "what": "document", "document": Paper.id],
                   ["id": "c5", "do": "dance"]])
        await until("it says so") { said == ["c1 not_here", "c2 not_here", "c3 not_here", "c4 gone", "c5 not_here"] }
        XCTAssertNil(surface.top)
    }

    func testAnotherDocumentWentUpMeanwhile() async {
        let other = String(repeating: "b", count: 32)
        TalkingMac.does["GET /document"] = { _ in SurfaceCase.gives(Paper.up(id: other, title: "Another")) }
        await run([["id": "c1", "do": "show", "what": "document", "document": Paper.id]])
        await until("it says so") { said == ["c1 gone"] }
        XCTAssertEqual(surface.top?.title, "Another")
    }

    func testOneThatCantBeFetchedIsLeftForTheMacToHandOverAgain() async {
        TalkingMac.does["GET /panel"] = { _ in .drops([]) }
        await run([["id": "c1", "do": "show", "what": "news"]])
        await until("it tried") { !TalkingMac.all("GET /panel").isEmpty }
        try? await Task.sleep(nanoseconds: 80_000_000)
        XCTAssertEqual(said, [])
        TalkingMac.does["GET /panel"] = { _ in SurfaceCase.gives(Rows.panel("news")) }
        await run([["id": "c1", "do": "show", "what": "news"]])
        await until("it's done") { said == ["c1 ok"] }
    }

    func testNothingIsSaidToBeUpThatNobodyCanSee() async {
        blind = true
        TalkingMac.does["GET /panel"] = { _ in SurfaceCase.gives(Rows.panel("news")) }
        await run([["id": "c1", "do": "show", "what": "news"]])
        await until("it gives up") { !said.isEmpty }
        XCTAssertEqual(said, ["c1 trouble"])
    }

    func testOnlySoManyAreRemembered() {
        var done = DoneCommands()
        for n in 0..<100 { done.add("c\(n)", .done) }
        XCTAssertNil(done["c35"])
        XCTAssertEqual(done["c36"], .done)
        XCTAssertEqual(done["c99"], .done)
    }
}
