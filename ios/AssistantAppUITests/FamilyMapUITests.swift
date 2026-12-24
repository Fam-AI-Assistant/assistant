// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import XCTest

/// The page that asks, the map, and stopping. Everybody here is in the middle of an ocean.
final class FamilyMapUITests: ScreenCase {
    private static func how(shares: Bool, kind: String = "yes", _ more: [String: Any] = [:]) -> [String: Any] {
        let all: [String: Any] = ["do": "go", "card": ["kind": kind, "me": "me-mark", "size": "where", "days": 0, "names": [
            ["id": "alex", "name": "Alex", "child": false, "mark": "a"], ["id": "kim", "name": "Kim", "child": true, "mark": "k"]]] as [String: Any],
         "ask": !shares, "shares": shares, "looks": shares, "other": "", "ticked": shares ? ["alex"] : [String](), "again": [String](), "more": false,
         "remind": 0, "until": 0, "phones": [[String: Any]](), "children": [[String: Any]](), "news": 0, "owner": "Sam", "helpline": "", "filevault": true]
        return all.merging(more) { $1 }
    }

    private static func map() -> [String: Any] {
        let now = Date().timeIntervalSince1970
        return ["do": "go", "news": 0,
                "people": [["id": "sam", "name": "Sam", "me": true, "dot": NSNull()],
                           ["id": "alex", "name": "Alex", "me": false, "dot": [
                               "lat": -30.5, "lon": -120.25, "acc": 42, "precise": true, "at": now - 300, "since": now - 3600, "heard": now - 300,
                               "battery": 64, "charging": false, "low": false, "place": "The raft", "old": false] as [String: Any]],
                           ["id": "kim", "name": "Kim", "me": false, "dot": NSNull()]],
                "places": [["id": "p1", "name": "The raft", "lat": -30.5, "lon": -120.25, "radius": 150, "mine": true]]]
    }

    private func shared(_ more: [String: Any] = [:], text: String? = nil) throws -> XCUIApplication {
        let app = try open(["POST /map how": FamilyMapUITests.how(shares: true, more), "POST /map look": FamilyMapUITests.map()], text: text)
        app.any("screens").tap()
        let it = app.buttons["The family map"]
        XCTAssertTrue(it.waitForExistence(timeout: 10))
        it.tap()
        XCTAssertTrue(app.any("mapList").waitForExistence(timeout: 10))
        return app
    }

    private func reach(_ app: XCUIApplication, _ id: String, by it: XCUIElement? = nil) {
        for _ in 0..<12 where !(app.any(id).exists && app.any(id).isHittable) { (it ?? app).swipeUp() }
        XCTAssertTrue(app.any(id).isHittable, id)
    }

    func testNothingIsTickedAndNotNowPutsItAway() throws {
        let app = try open(["POST /map how": FamilyMapUITests.how(shares: false)])
        XCTAssertTrue(app.any("tick-alex").waitForExistence(timeout: 10))
        for id in ["tick-alex", "tick-kim"] { XCTAssertFalse(app.any(id).isSelected, id) }
        app.any("tick-alex").tap()
        XCTAssertTrue(app.any("tick-alex").isSelected)
        keep(app, "asking")
        reach(app, "madeTo")
        reach(app, "shareNotNow")
        app.any("shareNotNow").tap()
        XCTAssertTrue(app.any("shareNotNow").waitForNonExistence(timeout: 5))
        XCTAssertTrue(app.any("home").isHittable)
    }

    func testTheQuestionCanBeReadAndAnsweredInLargeText() throws {
        let app = try open(["POST /map how": FamilyMapUITests.how(shares: false)], text: "UICTContentSizeCategoryAccessibilityXL")
        reach(app, "tick-alex")
        reach(app, "shareYes")
        keep(app, "asking in large text")
        reach(app, "shareNotNow")
    }

    func testAChildIsToldNotAsked() throws {
        let app = try open(["POST /map how": FamilyMapUITests.how(shares: false, kind: "child")])
        XCTAssertTrue(app.any("childWords").waitForExistence(timeout: 10))
        XCTAssertFalse(app.any("shareYes").exists)
        keep(app, "a child's")
        reach(app, "grown")
        reach(app, "childOK")
    }

    func testAChildWhoseOKCantBeTakenIsntKeptFromTheApp() throws {
        let app = try open(["POST /map how": FamilyMapUITests.how(shares: false, kind: "child"), "POST /map yes": ["do": "no", "why": "another phone"]])
        XCTAssertTrue(app.any("childOK").waitForExistence(timeout: 10))
        XCTAssertFalse(app.any("childClose").exists)
        app.any("childOK").tap()
        XCTAssertTrue(app.any("childClose").waitForExistence(timeout: 10))
        app.any("childClose").tap()
        XCTAssertTrue(app.any("childOK").waitForNonExistence(timeout: 5))
        XCTAssertTrue(app.any("home").isHittable)
    }

    func testKeepingSomebodyInAHouseThatSharesMoreShowsTheWholeCard() throws {
        let app = try shared(["ticked": [String](), "again": ["alex"], "more": true])
        reach(app, "mapSharing", by: app.any("mapList"))
        app.any("mapSharing").tap()
        XCTAssertTrue(app.buttons["Keep sharing"].waitForExistence(timeout: 10))
        app.buttons["Keep sharing"].tap()
        XCTAssertTrue(app.any("tick-alex").waitForExistence(timeout: 5))
        XCTAssertTrue(app.any("tick-alex").isSelected)
        XCTAssertFalse(app.any("tick-kim").isSelected)
    }

    func testAPlaceHalfWrittenIsThereAfterLeavingTheApp() throws {
        let app = try shared()
        reach(app, "mapAdd", by: app.any("mapList"))
        app.any("mapAdd").tap()
        XCTAssertTrue(app.any("placeName").waitForExistence(timeout: 10))
        app.any("placeName").tap()
        app.any("placeName").typeText("The dock")
        XCUIDevice.shared.press(.home)
        XCTAssertTrue(app.wait(for: .runningBackground, timeout: 10) || app.state == .runningBackgroundSuspended)
        app.activate()
        XCTAssertTrue(app.any("placeName").waitForExistence(timeout: 10))
        XCTAssertEqual(app.any("placeName").value as? String, "The dock")
    }

    func testEverybodyIsListedUnderTheMap() throws {
        let app = try shared()
        XCTAssertTrue(app.any("person-alex").label.contains("At The raft"), app.any("person-alex").label)
        XCTAssertTrue(app.any("person-kim").label.contains("Not on your map"), app.any("person-kim").label)
        assertInReach(app, ["surfaceTitle", "putAway", "person-alex", "talk"])
        keep(app, "the map")
        app.any("putAway").tap()
        XCTAssertTrue(app.any("home").waitForExistence(timeout: 5))
        XCTAssertFalse(app.any("mapList").exists)
    }

    func testTheMapInLargeText() throws {
        let app = try shared(text: "UICTContentSizeCategoryAccessibilityXL")
        assertInReach(app, ["putAway", "talk"])
        keep(app, "the map in large text")
        reach(app, "person-alex", by: app.any("mapList"))
        reach(app, "mapSharing", by: app.any("mapList"))
    }

    func testDrivesAreListedAndOneIsOnAMap() throws {
        let now = Date().timeIntervalSince1970
        let card: [String: Any] = ["kind": "yes", "me": "me-mark", "size": "drives", "days": 7, "names": [["id": "alex", "name": "Alex", "child": false, "mark": "a"]]]
        var map = FamilyMapUITests.map(), people = map["people"] as! [[String: Any]]
        let line: [[Double]] = (0..<20).map { (n: Int) -> [Double] in [-30.5 - Double(n) * 0.004, -120.25 + Double(n % 5) * 0.003] }
        let going: [String: Any] = ["at": now - 5, "heard": now - 5, "place": "", "speed": 20.0, "car": true, "line": line]
        people[1]["dot"] = (people[1]["dot"] as! [String: Any]).merging(going) { $1 }
        map["people"] = people
        let drive: [String: Any] = ["id": "1798000000", "began": now - 7200, "ended": now - 5700, "metres": 16_000, "top": 27]
        let whole: [String: Any] = drive.merging(["line": line] as [String: Any]) { $1 }
        let says: [String: [String: Any]] = ["POST /map how": FamilyMapUITests.how(shares: true, ["card": card]), "POST /map look": map,
                                             "POST /map drives": ["do": "go", "drives": [drive]], "POST /map drive": ["do": "go", "drive": whole]]
        let app = try open(says)
        app.any("screens").tap()
        XCTAssertTrue(app.buttons["The family map"].waitForExistence(timeout: 10))
        app.buttons["The family map"].tap()
        XCTAssertTrue(app.any("person-alex").waitForExistence(timeout: 10))
        XCTAssertTrue(app.any("person-alex").label.contains("In a car, going"), app.any("person-alex").label)
        keep(app, "a drive under way")
        reach(app, "mapDrives", by: app.any("mapList"))
        app.any("mapDrives").tap()
        XCTAssertTrue(app.any("drive-1798000000").waitForExistence(timeout: 10))
        keep(app, "the drives")
        app.any("drive-1798000000").tap()
        XCTAssertTrue(app.any("driveNumbers").waitForExistence(timeout: 10))
        XCTAssertTrue(app.any("driveNumbers").label.contains("in 25 minutes"), app.any("driveNumbers").label)
        Thread.sleep(forTimeInterval: 2)
        keep(app, "one drive")
    }

    func testStoppingIsOnItsPage() throws {
        let app = try shared()
        reach(app, "mapSharing", by: app.any("mapList"))
        app.any("mapSharing").tap()
        XCTAssertTrue(app.any("stop-alex").waitForExistence(timeout: 10))
        keep(app, "stopping")
        reach(app, "stopAll")
        app.any("stopAll").tap()
        XCTAssertTrue(app.any("stop-alex").waitForNonExistence(timeout: 5))
        XCTAssertFalse(app.any("mapList").exists)
    }

    func testWithTheMapOffTheresNothingOfIt() throws {
        let app = try open()
        app.any("screens").tap()
        XCTAssertFalse(app.buttons["The family map"].waitForExistence(timeout: 2))
    }
}
