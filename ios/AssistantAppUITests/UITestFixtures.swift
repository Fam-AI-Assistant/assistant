// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import XCTest

/// The app, opened for real in the simulator, with a Mac that's made up
/// (MadeUpMac.swift) and everything it says. Run with the AssistantAppScreens
/// scheme, or tools/release_app.sh. Nothing here makes a sound or leaves this Mac.
class ScreenCase: XCTestCase {
    static let paper = String(repeating: "a", count: 32)

    override func setUp() {
        continueAfterFailure = false
        XCUIDevice.shared.orientation = .portrait
    }

    override func tearDown() { XCUIDevice.shared.orientation = .portrait }

    /// Opens it, with these answers besides the usual ones.
    @discardableResult
    func open(_ more: [String: Any] = [:], text: String? = nil) throws -> XCUIApplication {
        let app = XCUIApplication()
        let all = ScreenCase.usual.merging(more) { $1 }
        app.launchEnvironment["MADE_UP_MAC"] = String(decoding: try JSONSerialization.data(withJSONObject: all), as: UTF8.self)
        app.launchArguments += ["-sound", "NO"]
        if let text { app.launchArguments += ["-UIPreferredContentSizeCategoryName", text] }
        app.launch()
        XCTAssertTrue(app.buttons["goHome"].waitForExistence(timeout: 30))
        return app
    }

    static let menu: [String: Bool] = ["mail": true, "calendar": true, "notes": true, "jobs": true, "documents": true, "briefing": true, "web_search": true,
                                       "browser": true, "usage": true, "other_services": false, "paid": false]
    static let usual: [String: Any] = [
        "GET /me": ["assistant": "Juniper", "person": "Sam", "name": "Sam's test phone", "menu": menu],
        "GET /thread": ["entries": [], "more": false],
        "GET /home": ["mark": "h", "tiles": [
            ["kind": "document", "title": "Camping", "text": "Updated 7:02 AM", "open": ["what": "document", "id": paper]],
            ["kind": "weather", "title": "Sunny, 74", "text": "Rain on Sunday", "open": ["what": "weather"]],
            ["kind": "reminder", "title": "Bins out", "text": "At 7 PM", "open": ["what": "messages"]]]],
        "GET /document": ["up": false],
        "GET /documents": ["documents": []],
        "GET /panel": ["panel": "weather", "title": "Weather", "when": "Now", "old": "", "none": "", "note": "", "sections": [
            ["title": "This week", "rows": [["name": "Saturday", "text": "Sunny, 74"], ["name": "Sunday", "text": "Rain"]]]]],
        "POST /document": document,
        "POST /say": ["frames": [["heard": "what's for supper"], ["said": "Chili, by your plan.", "n": 1], ["done": "answered"]]],
    ]

    static let picture: [String: Any] = [
        "width": 360, "height": 160, "also": [String](), "bands": [[String: Any]](),
        "boxes": [["x": 12, "y": 34, "w": 150, "h": 54, "lines": ["Pack"], "note": ["the night before"], "tone": "key"],
                  ["x": 12, "y": 110, "w": 150, "h": 38, "lines": ["Go"], "note": [String](), "tone": "plain"]],
        "arrows": [["points": [[87, 88], [87, 110]], "label": "then", "x": 87, "y": 100]]]
    static let document: [String: Any] = [
        "up": true, "key": "\(paper):1:5.0", "go": "g1", "id": paper, "version": 1, "kind": "document", "title": "Camping", "source": "your notes",
        "when": "Updated 7:02 AM", "asks": [String](), "blocks": [
            ["type": "heading", "text": "Saturday"],
            ["type": "checklist", "items": [["text": "Tickets", "done": true], ["text": "Water", "done": false]]],
            ["type": "table", "header": ["What", "Who", "By when", "From where"],
             "rows": [["Food for everybody", "Alex", "Friday evening", "The shop by the lake"], ["Fuel", "Sam", "Saturday morning", "On the way"]]],
            ["type": "diagram", "narrow": picture, "wide": picture, "words": ["Pack leads to Go (then)"]],
            ["type": "section", "title": "Later", "blocks": [["type": "paragraph", "text": "Home by six."]]]]]

    // MARK: looking

    /// All of it can be seen and touched.
    func assertInReach(_ app: XCUIApplication, _ ids: [String], file: StaticString = #filePath, line: UInt = #line) {
        let window = app.windows.firstMatch.frame
        for id in ids {
            let it = app.any(id)
            XCTAssertTrue(it.waitForExistence(timeout: 10), "\(id) isn't there", file: file, line: line)
            XCTAssertTrue(window.insetBy(dx: -1, dy: -1).contains(it.frame), "\(id) is off the screen: \(it.frame) in \(window)", file: file, line: line)
            XCTAssertTrue(it.isHittable, "\(id) is covered", file: file, line: line)
        }
    }

    func assertApart(_ one: XCUIElement, _ other: XCUIElement, file: StaticString = #filePath, line: UInt = #line) {
        let over = one.frame.intersection(other.frame)
        XCTAssertTrue(over.isNull || over.width < 1 || over.height < 1, "\(one.frame) and \(other.frame) are over each other", file: file, line: line)
    }

    func keep(_ app: XCUIApplication, _ name: String) {
        let shot = XCTAttachment(screenshot: app.screenshot())
        (shot.name, shot.lifetime) = (name, .deleteOnSuccess)
        add(shot)
    }

    var isPad: Bool { UIDevice.current.userInterfaceIdiom == .pad }
}

extension XCUIApplication {
    func any(_ id: String) -> XCUIElement { descendants(matching: .any).matching(identifier: id).firstMatch }

    func type(_ words: String) {
        any("message").tap()
        any("message").typeText(words)
    }
}
