// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import XCTest

/// An iPhone on its side: the app stays upright, and nothing of what's half done is lost. Skipped on an iPad.
final class iPhoneLandscapeUITests: ScreenCase {
    override func setUpWithError() throws { try XCTSkipIf(isPad, "for an iPhone") }

    func testItStaysUpright() throws {
        let app = try open()
        app.buttons["goHome"].tap()
        app.type("half a mess")
        for way in [UIDeviceOrientation.landscapeLeft, .landscapeRight] {
            XCUIDevice.shared.orientation = way
            let window = app.windows.firstMatch.frame
            XCTAssertGreaterThan(window.height, window.width)
            XCTAssertEqual(app.any("message").value as? String, "half a mess")
            assertInReach(app, ["message", "send", "goHome", "openSettings"])
        }
    }
}
