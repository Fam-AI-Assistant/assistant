// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import SwiftUI
import XCTest
@testable import AssistantApp

/// A document as the Mac sends one, with every kind of block in it.
enum Paper {
    static let id = String(repeating: "a", count: 32)

    static let picture: [String: Any] = [
        "width": 360, "height": 160, "also": ["Oven leads to Table (later)"],
        "bands": [["title": "First", "x": 12, "y": 12]],
        "boxes": [["x": 12, "y": 34, "w": 150, "h": 54, "lines": ["Mix"], "note": ["ten minutes"], "tone": "key"],
                  ["x": 12, "y": 110, "w": 150, "h": 38, "lines": ["Bake"], "note": [String](), "tone": "plain"]],
        "arrows": [["points": [[87, 88], [87, 110]], "label": "then", "x": 87, "y": 100]]]

    static let blocks: [[String: Any]] = [
        ["type": "heading", "text": "Saturday"],
        ["type": "paragraph", "text": "Bring *all* of [this](x)."],
        ["type": "bullets", "items": ["Tent", "Lamp"]],
        ["type": "steps", "items": ["Pack", "Go"]],
        ["type": "numbered", "items": [["name": "Sam", "text": "drives"], ["name": "", "text": "nobody else"]]],
        ["type": "checklist", "items": [["text": "Tickets", "done": true], ["text": "Water", "done": false]]],
        ["type": "table", "header": ["What", "Who"], "rows": [["Food", "Alex"], ["Fuel", ""]]],
        ["type": "card", "panel": "weather", "key": "week", "label": "The week", "text": "Sat, sunny; Sun, rain", "when": "From 7:02 AM", "old": "", "none": false],
        ["type": "diagram", "narrow": picture, "wide": picture, "words": ["Mix leads to Bake (then)"]],
        ["type": "section", "title": "Later", "blocks": [["type": "paragraph", "text": "Home by six."]]],
    ]

    static func up(go: String = "g1", key: String? = nil, id: String = id, title: String = "Camping", version: Int = 1,
                   blocks: [[String: Any]] = blocks, asks: [String] = []) -> [String: Any] {
        ["up": true, "key": key ?? "\(id):\(version):5.0", "go": go, "id": id, "version": version, "kind": "document", "title": title,
         "source": "your notes", "when": "Updated 7:02 AM", "blocks": blocks, "asks": asks]
    }

    static func page(_ what: [String: Any]) throws -> CanvasPage {
        try JSONDecoder().decode(CanvasPage.self, from: JSONSerialization.data(withJSONObject: what))
    }
}

@MainActor
final class CanvasTests: XCTestCase {
    func testEveryKindOfBlockIsRead() throws {
        let page = try Paper.page(Paper.up(asks: ["Which car?"]))
        XCTAssertEqual(page.blocks.count, CanvasBlock.kinds.count)
        XCTAssertTrue(page.isWhole)
        XCTAssertEqual(page.foot, "From your notes. Updated 7:02 AM")
        XCTAssertEqual(page.asks, ["Which car?"])
        XCTAssertEqual(page.blocks[4], .numbered([.init(name: "Sam", text: "drives", done: nil), .init(name: "", text: "nobody else", done: nil)]))
        guard case .card(let card) = page.blocks[7], case .diagram(let d) = page.blocks[8] else { return XCTFail("\(page.blocks)") }
        XCTAssertEqual(card.lines, ["Sat, sunny", "Sun, rain"])
        XCTAssertEqual(d.narrow.arrows[0].way, [CGPoint(x: 87, y: 88), CGPoint(x: 87, y: 110)])
    }

    func testABlockItDoesntKnowIsNeverCalledDrawn() throws {
        let odd: [String: Any] = ["type": "hologram", "text": "?"]
        XCTAssertFalse(try Paper.page(Paper.up(blocks: [["type": "paragraph", "text": "Hi"], odd])).isWhole)
        XCTAssertFalse(try Paper.page(Paper.up(blocks: [["type": "section", "title": "", "blocks": [odd]]])).isWhole)
    }

    func testOnlySomeCardsAreSeveralLines() throws {
        func lines(_ panel: String, _ key: String, none: Bool = false) -> Int {
            CanvasCard(panel: panel, key: key, label: "", text: "one; two", when: "", old: "", none: none).lines.count
        }
        XCTAssertEqual([lines("news", ""), lines("weather", "week"), lines("weather", ""), lines("scores", ""), lines("news", "", none: true)],
                       [2, 2, 1, 1, 1])
    }

    func testTheMacsThreeAnswersAboutADocument() throws {
        func read(_ what: [String: Any]) throws -> BridgeClient.DocumentNow {
            try JSONDecoder().decode(BridgeClient.DocumentNow.self, from: JSONSerialization.data(withJSONObject: what))
        }
        XCTAssertEqual(try read(["up": false]), .nothing)
        XCTAssertEqual(try read(["up": true, "key": "k", "go": "g", "same": true]), .same)
        XCTAssertEqual(try read(Paper.up()), .page(try Paper.page(Paper.up())))
    }

    func testATablesColumnsShareTheRoom() {
        XCTAssertEqual(CanvasTable.widths(least: [50, 50], like: [60, 90], room: 200), [85, 115])      // room for all, and the rest shared
        XCTAssertEqual(CanvasTable.widths(least: [50, 50], like: [50, 300], room: 200), [50, 150])     // the long one gets what's left
        XCTAssertEqual(CanvasTable.widths(least: [50, 50], like: [100, 300], room: 160).reduce(0, +), 160, accuracy: 0.01)
        XCTAssertEqual(CanvasTable.widths(least: [], like: [], room: 160), [])
        let small = CanvasTable.least(header: ["What", "Who"], rows: [["Extraordinary things", "Al"]], size: .large)
        XCTAssertGreaterThan(small[0], small[1])
        XCTAssertGreaterThan(CanvasTable.least(header: ["What"], rows: [], size: .accessibility3)[0], CanvasTable.least(header: ["What"], rows: [], size: .large)[0])
        XCTAssertEqual(CanvasTable.at(["one"], 1), "")
    }

    func testATableThatDoesntFitIsAListInstead() {
        func height(_ width: CGFloat) -> CGFloat {
            let words = ["Extraordinary", "Circumstances", "Notwithstanding", "Considerations"]
            return UIHostingController(rootView: CanvasTable(header: words, rows: [words, words])).sizeThatFits(in: CGSize(width: width, height: .infinity)).height
        }
        XCTAssertGreaterThan(height(240), height(700) * 2)
    }

    func testWordsSitInsideTheirBox() throws {
        guard case .diagram(let d) = try Paper.page(Paper.up()).blocks[8] else { return XCTFail("no diagram") }
        let b = d.narrow.boxes[0], at = b.places
        XCTAssertEqual(at.lines, [CGPoint(x: 87, y: 53)])
        XCTAssertEqual(at.note, [CGPoint(x: 87, y: 70)])
        XCTAssertGreaterThan(at.lines[0].y - 9, b.y)
        XCTAssertLessThan(at.note[0].y + 8, b.y + b.h)
    }

    func testWhatASavedOneSaysAboutItself() {
        func about(_ kind: String, _ by: String, _ asks: Int, _ up: Bool) -> String {
            SavedDocument(id: "", title: "", kind: kind, by: by, when: "7:02 AM", asks: asks, up: up).about
        }
        XCTAssertEqual(about("document", "desk", 0, false), "7:02 AM")
        XCTAssertEqual(about("document", "job", 1, true), "Made by a background job, 7:02 AM, 1 question for you, Up now")
        XCTAssertEqual(about("briefing", "program", 2, false), "Morning briefing, 7:02 AM, 2 questions for you")
    }
}
