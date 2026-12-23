// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import XCTest

/// Documents and panels, opened by a tap.
final class CanvasUITests: ScreenCase {
    func testADocumentOpensScrollsAndGoesAway() throws {
        let app = try open()
        app.any("tile-document").tap()
        XCTAssertTrue(app.any("document").waitForExistence(timeout: 10))
        assertInReach(app, ["surfaceTitle", "putAway", "message", "talk"])
        assertApart(app.any("document"), app.any("message"))
        XCTAssertTrue(app.staticTexts["Saturday"].exists)
        keep(app, "a document")
        let last = app.staticTexts["Home by six."]
        for _ in 0..<6 where !(last.exists && last.isHittable) { app.any("document").swipeUp() }
        XCTAssertTrue(last.isHittable)
        app.any("putAway").tap()
        XCTAssertTrue(app.any("home").waitForExistence(timeout: 5))
        XCTAssertFalse(app.any("document").exists)
    }

    func testAPanelOpensAndItsPartsFold() throws {
        let app = try open()
        app.any("tile-weather").tap()
        XCTAssertTrue(app.any("panel").waitForExistence(timeout: 10))
        let row = app.any("panel").descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS 'Saturday'")).firstMatch
        XCTAssertTrue(row.exists)
        app.any("panel").buttons.matching(NSPredicate(format: "label CONTAINS 'This week'")).firstMatch.tap()
        XCTAssertTrue(row.waitForNonExistence(timeout: 5))
        app.any("putAway").tap()
        XCTAssertTrue(app.any("home").waitForExistence(timeout: 5))
    }

    func testMoreThanFitsInLargeTextIsStillAllThere() throws {
        let app = try open(text: "UICTContentSizeCategoryAccessibilityXL")
        for _ in 0..<4 where !app.any("tile-document").isHittable { app.any("home").swipeUp() }
        app.any("tile-document").tap()
        XCTAssertTrue(app.any("document").waitForExistence(timeout: 10))
        assertInReach(app, ["putAway", "talk"])
        keep(app, "a document in large text")
    }
}
