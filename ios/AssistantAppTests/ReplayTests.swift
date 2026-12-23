// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import XCTest
@testable import AssistantApp

/// Hearing an answer again, or one that was never said.
@MainActor
final class ReplayTests: TalkCase {
    private func has(_ id: String) {
        player.clip(id).rate(24_000)
        player.clip(id).add(Data(count: 48_000))
        player.clip(id).end()
    }

    func testTheLastFewAreKeptOnThePhone() {
        for n in 0..<12 { has("m\(n)") }
        XCTAssertFalse(player.has("m3"))
        XCTAssertTrue(player.has("m4"))
        talk.listen("row", "m11", "Sunny.", at: clock)
        XCTAssertEqual(player.message, "m11")
        XCTAssertEqual(talk.look("row", "m11"), .playing)
        XCTAssertEqual(TalkingMac.asked.count, 0)
        talk.listen("row", "m11", "Sunny.", at: clock)                      // the same button stops it
        XCTAssertEqual(player.state, .idle)
        player.clip("half").rate(24_000)
        player.clip("half").add(Data(count: 48_000))
        player.clip("half").end(whole: false)
        XCTAssertFalse(player.has("half"))
    }

    func testOtherwiseTheMacIsAskedForIt() async {
        TalkingMac.does["GET /reply"] = { _ in
            .begins([Sent.j(["heard": "hi"]), Sent.j(["said": "Sunny.", "n": 1]), Sent.j(["sound": 1, "rate": 24000]), Sent.s(9600)])
        }
        talk.listen("row", "m1", "Sunny.", at: clock)
        XCTAssertEqual(talk.look("row", "m1"), .getting)
        await until("it's heard") { player.message == "m1" }
        XCTAssertEqual(TalkingMac.all("GET /reply").map(\.query), [["id": "m1", "from": "0"]])
        TalkingMac.more("GET /reply", [Sent.j(["done": "answered"])], ends: true)
        await until("all of it is here") { player.has("m1") }
        XCTAssertEqual(voice.said, [])
    }

    func testAndIfItHasNoneThePhoneReadsIt() async {
        TalkingMac.does["GET /reply"] = { _ in .ends([Sent.j(["heard": "hi"]), Sent.j(["said": "Sunny.", "n": 1]), Sent.j(["done": "answered"])]) }
        talk.listen("typed", "m1", "Sunny.", at: clock)
        await until("it's read") { voice.said == ["Sunny."] }
        XCTAssertEqual(talk.look("typed", "m1"), .playing)
        talk.listen("typed", "m1", "Sunny.", at: clock)
        XCTAssertEqual(voice.stops, 1)
        TalkingMac.does["GET /reply"] = nil
        talk.listen("gone", "m2", "Rainy.", at: clock)
        await until("it's read") { voice.said == ["Sunny.", "Rainy."] }
        let n = TalkingMac.asked.count
        talk.listen("old", "m3", "Snow.", at: clock - 2 * 86_400)
        XCTAssertEqual(voice.said.last, "Snow.")
        voice.onEnd?()
        XCTAssertEqual(talk.look("old", "m3"), .idle)
        XCTAssertEqual(TalkingMac.asked.count, n)
    }
}
