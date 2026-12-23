// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import XCTest

/// The first screen fits whatever it's on, and everything leads somewhere.
final class HomeFitUITests: ScreenCase {
    func testTheOrbAndTheFirstTileAreInSight() throws {
        let app = try open()
        assertInReach(app, ["orb", "tile-document", "message", "talk", "sound", "goHome", "screens", "openSettings"])
        assertApart(app.any("orb"), app.any("tile-document"))
        assertApart(app.any("tile-document"), app.any("message"))
        keep(app, "the first screen")
    }

    func testEveryTileIsReachedInLargeText() throws {
        let app = try open(text: "UICTContentSizeCategoryAccessibilityXL")
        assertInReach(app, ["talk", "goHome", "openSettings"])
        for tile in ["tile-document", "tile-weather", "tile-reminder"] {
            for _ in 0..<6 where !app.any(tile).isHittable { app.any("home").swipeUp() }
            XCTAssertTrue(app.any(tile).isHittable, tile)
        }
        keep(app, "the first screen in large text")
    }

    func testMessagesOpenFromTheirTile() throws {
        let at = Int(Date().timeIntervalSince1970)
        let feed: [String: Any] = ["mark": "m", "messages": [["id": "00000000000a", "at": at, "title": "The porch door", "body": "It was left open.", "read": false, "alert": true]],
                                   "reminders": [["key": "0000000a-\(at + 7200)", "at": at + 7200, "title": "Bins out", "text": "", "kind": "personal", "urgent": false]]]
        let app = try open(["GET /feed": feed])
        for _ in 0..<4 where !app.any("tile-reminder").isHittable { app.any("home").swipeUp() }
        app.any("tile-reminder").tap()
        XCTAssertTrue(app.any("messages").waitForExistence(timeout: 10))
        XCTAssertEqual(app.any("message-00000000000a").value as? String, "Unread")
        app.any("message-00000000000a").tap()
        XCTAssertNotEqual(app.any("message-00000000000a").value as? String, "Unread")
        keep(app, "messages")
    }

    func testSettingsOpenAndSayHowThingsStand() throws {
        let app = try open()
        app.buttons["openSettings"].tap()
        XCTAssertTrue(app.staticTexts["Your Mac is answering"].waitForExistence(timeout: 10))
        for _ in 0..<6 where !(app.any("takeOff").exists && app.any("takeOff").isHittable) { app.swipeUp() }
        XCTAssertTrue(app.any("takeOff").isHittable)
        keep(app, "settings")
        app.buttons["Done"].tap()
        XCTAssertTrue(app.any("home").waitForExistence(timeout: 5))
    }
}
