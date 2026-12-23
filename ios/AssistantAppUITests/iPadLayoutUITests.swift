// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import XCTest

/// On an iPad with room for both, what's up is beside the conversation. Skipped on an iPhone.
final class iPadLayoutUITests: ScreenCase {
    override func setUpWithError() throws { try XCTSkipUnless(isPad, "for an iPad") }

    func testBesideTheConversationEachWayItsHeld() throws {
        let app = try open()
        for way in [UIDeviceOrientation.landscapeLeft, .portrait] {
            XCUIDevice.shared.orientation = way
            XCTAssertTrue(app.any("home").waitForExistence(timeout: 5))
            let wide = app.windows.firstMatch.frame.width >= 800
            XCTAssertTrue(app.any("orb").waitForExistence(timeout: 5))
            if wide {
                assertApart(app.any("home"), app.any("message"))
                assertApart(app.any("home"), app.any("talk"))
                XCTAssertGreaterThan(app.any("home").frame.minX, app.any("talk").frame.maxX)
            }
            assertInReach(app, ["message", "talk", "goHome", "openSettings"])
            keep(app, wide ? "side by side" : "one over the other")
        }
    }

    func testADocumentIsBesideItToo() throws {
        let app = try open()
        XCUIDevice.shared.orientation = .landscapeLeft
        app.any("tile-document").tap()
        XCTAssertTrue(app.any("document").waitForExistence(timeout: 10))
        assertInReach(app, ["surfaceTitle", "putAway", "message", "talk"])
        XCTAssertGreaterThan(app.any("document").frame.minX, app.any("talk").frame.maxX)
        app.type("what's for supper")
        app.buttons["send"].tap()
        XCTAssertTrue(app.any("document").exists)                           // the answer comes beside it
        keep(app, "a document beside the conversation")
    }
}
