// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import XCTest

/// Typing, a yes or no, and the way to a photo.
final class ChatAndShowMeUITests: ScreenCase {
    func testWhatsTypedIsAnswered() throws {
        let app = try open()
        app.buttons["goHome"].tap()
        XCTAssertFalse(app.buttons["send"].isEnabled)
        app.type("what's for supper")
        XCTAssertTrue(app.buttons["send"].isEnabled)
        app.buttons["send"].tap()
        XCTAssertTrue(app.staticTexts["Chili, by your plan."].waitForExistence(timeout: 10) || app.any("Chili, by your plan.").exists)
        XCTAssertFalse(app.buttons["send"].isEnabled)
        keep(app, "an answer")
    }

    func testAQuestionHasBothAnswersInReachInLargeTextToo() throws {
        for text in [nil, "UICTContentSizeCategoryAccessibilityXL"] {
            let ask: [String: Any] = ["id": "0a1b2c3d", "text": "Can I use Gmail to send a message to alex@example.com, about supper on Saturday?", "seconds": 300]
            // Its answer has begun and isn't over: the last piece is only that.
            let app = try open(["POST /say": ["frames": [["heard": "ask alex"], ["ask": ask, "n": 1]]], "GET /reply": ["frames": [["ask": ask, "n": 1]]]], text: text)
            app.buttons["goHome"].tap()
            app.type("ask alex")
            app.buttons["send"].tap()
            assertInReach(app, ["question", "answerNo", "answerYes"])
            assertApart(app.any("answerNo"), app.any("answerYes"))
            assertApart(app.any("question"), app.any("answerYes"))
            keep(app, "a question")
            app.terminate()
        }
    }

    func testHandsFreeAndWhatWaitedForUnlocking() throws {
        let me: [String: Any] = ["assistant": "Juniper", "person": "Sam", "name": "Sam's test phone", "menu": ScreenCase.menu.merging(["hands_free": true]) { $1 },
                                 "hands_free": ["minutes": 10, "follow_up_s": 60, "locked": "questions", "aloud": true, "ears": false, "listener": ""] as [String: Any]]
        for text in [nil, "UICTContentSizeCategoryAccessibilityXL"] {
            let app = try open(["GET /me": me, "POST /held": ["words": "send the tent list to Alex"], "POST /say": ["frames": [["said": "Sent.", "n": 1], ["done": "answered"]]]], text: text)
            app.buttons["goHome"].tap()
            assertInReach(app, ["heldWords", "dropHeld", "sendHeld", "handsFree", "talk"])
            assertApart(app.any("dropHeld"), app.any("sendHeld"))
            assertApart(app.any("handsFree"), app.any("talk"))
            app.any("handsFree").tap()                                       // this build has no listener in it, and says so
            XCTAssertTrue(app.any("handsFreeNote").waitForExistence(timeout: 5))
            keep(app, "what waited")
            app.any("sendHeld").tap()
            XCTAssertTrue(app.staticTexts["Sent."].waitForExistence(timeout: 10) || app.any("Sent.").exists)
            XCTAssertFalse(app.any("heldWords").exists)
            app.terminate()
        }
    }

    func testAPhotoIsOnePressAway() throws {
        let app = try open()
        assertInReach(app, ["showMe", "message", "talk"])
        app.any("showMe").tap()
        XCTAssertTrue(app.buttons["Choose a photo"].waitForExistence(timeout: 5))
        keep(app, "the ways to a photo")
    }

    func testTheKeyboardCoversNothingTheyNeed() throws {
        let app = try open()
        app.buttons["goHome"].tap()
        app.type("hello")
        let keys = app.keyboards.firstMatch
        guard keys.waitForExistence(timeout: 3) else { throw XCTSkip("the simulator is set to use the Mac's own keyboard") }
        assertApart(app.any("message"), keys)
        assertApart(app.buttons["send"], keys)
    }
}
