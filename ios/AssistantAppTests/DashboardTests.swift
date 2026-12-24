// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import XCTest
@testable import AssistantApp

/// A panel as the Mac sends one.
enum Rows {
    static func panel(_ which: String = "markets", title: String = "Markets", rows: [[String: Any]] = [["name": "Index", "text": "5,000, up 1%", "move": "up"]],
                      none: String = "") -> [String: Any] {
        ["panel": which, "title": title, "when": "From 7:02 AM", "old": "", "none": none, "note": "Market data only, not advice.",
         "sections": rows.isEmpty ? [] : [["title": "Indexes", "rows": rows]]]
    }
}

@MainActor
final class DashboardTests: SurfaceCase {
    func testEveryShapeOfRowIsRead() throws {
        let rows: [[String: Any]] = [["name": "Index", "text": "up", "move": "up"], ["name": "The Paper", "text": "News", "when": "6:10 AM"],
                                     ["name": "This week", "text": "41% used", "full": 0.41]]
        let page = try JSONDecoder().decode(PanelPage.self, from: JSONSerialization.data(withJSONObject: Rows.panel(rows: rows)))
        XCTAssertEqual(page.sections[0].rows, [.init(name: "Index", text: "up", when: nil, move: "up", full: nil),
                                               .init(name: "The Paper", text: "News", when: "6:10 AM", move: nil, full: nil),
                                               .init(name: "This week", text: "41% used", when: nil, move: nil, full: 0.41)])
        let none = try JSONDecoder().decode(PanelPage.self, from: JSONSerialization.data(withJSONObject: Rows.panel(rows: [], none: "Nothing has come in yet.")))
        XCTAssertTrue(none.sections.isEmpty)
    }

    func testOneIsOpenedByHandAndFoldsItsParts() async {
        TalkingMac.does["GET /panel"] = { asked in SurfaceCase.gives(Rows.panel(asked.query["which"]!, title: "Scores")) }
        surface.open(.scores)
        XCTAssertEqual(surface.opening, "scores")
        await until("it's up") { surface.top?.what == "scores" }
        XCTAssertNil(surface.opening)
        XCTAssertEqual(surface.top?.title, "Scores")
        surface.fold("scores Indexes")
        XCTAssertEqual(surface.folded, ["scores Indexes"])
        surface.fold("scores Indexes")
        XCTAssertEqual(surface.folded, [])
    }

    func testTheLastOneTappedIsTheOneThatComes() async {
        TalkingMac.does["GET /panel"] = { asked in asked.query["which"] == "news" ? .begins([]) : SurfaceCase.gives(Rows.panel(asked.query["which"]!)) }
        surface.open(.news)
        surface.open(.weather)
        await until("it's up") { surface.top?.what == "weather" }
        TalkingMac.more("GET /panel", [], ends: true)
        try? await Task.sleep(nanoseconds: 50_000_000)
        XCTAssertEqual(surface.layers.map(\.what), ["weather"])
    }

    func testWhyOneDidntCome() async {
        surface.open(.jobs)                                                  // 404: not on this phone's menu
        await until("it says so") { surface.note == DoorError.notHere.words }
        TalkingMac.does["POST /document"] = nil                              // 404: it's gone
        surface.openDocument(Paper.id)
        await until("it says so") { surface.note == "That document isn't kept any more." }
        TalkingMac.does["GET /panel"] = { _ in .drops([]) }
        surface.open(.scores)
        await until("it says so") { settings.trouble == .noAnswer }
        XCTAssertNil(surface.opening)
        XCTAssertNil(surface.note)
    }

    func testOnlyWhatsOnTheMenuIsOffered() async {
        XCTAssertFalse(surface.hasDocuments)
        XCTAssertEqual(surface.panels, [.weather, .scores, .news, .markets])
        TalkingMac.does["GET /me"] = { _ in
            SurfaceCase.gives(["assistant": "Juniper", "person": "Sam", "name": "phone", "menu": ["documents": true, "usage": true, "jobs": false]])
        }
        await settings.look()
        XCTAssertTrue(surface.hasDocuments)
        XCTAssertEqual(surface.panels, [.weather, .scores, .news, .markets, .plan])
        XCTAssertEqual(TalkingMac.all("POST /app").last?.said["can"] as? [String], ["documents", "panels", "pictures", "browser", "map"])
    }
}
