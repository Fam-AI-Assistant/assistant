// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import XCTest
@testable import AssistantApp

@MainActor
final class PicturesTests: SurfaceCase {
    private let one = String(repeating: "a", count: 24), two = String(repeating: "b", count: 24)
    private let jpeg = UIGraphicsImageRenderer(size: CGSize(width: 30, height: 20)).image { $0.fill(CGRect(x: 0, y: 0, width: 30, height: 20)) }.jpegData(compressionQuality: 0.5)!

    private func up(_ key: String = "k1") -> [String: Any] {
        ["up": true, "key": key, "words": "red kettles", "when": "7:02 AM", "shown": [
            ["id": one, "title": "A kettle", "site": "example.com", "width": 30, "height": 20], ["id": two, "title": "", "site": "example.com", "width": 30, "height": 20]]]
    }

    private func shows(_ c: String = "c1", key: String = "k1") {
        surface.wentAway()
        hands([["id": c, "do": "show", "what": "pictures", "key": key]])
        surface.cameBack()
    }

    func testTheyreUpOnceEveryOneIsHere() async throws {
        TalkingMac.does["GET /pictures"] = { [up] _ in SurfaceCase.gives(up("k1")) }
        TalkingMac.does["POST /pictures"] = { _ in SurfaceCase.gives(["ok": true]) }
        TalkingMac.does["GET /picture"] = { [jpeg, one] asked in asked.query["id"] == one ? .answers(200, jpeg) : .begins([]) }
        shows()
        await until("both are asked for") { TalkingMac.all("GET /picture").count == 2 }
        try await Task.sleep(nanoseconds: 60_000_000)
        XCTAssertNil(surface.top)
        XCTAssertEqual(said, [])
        TalkingMac.more("GET /picture", [jpeg], ends: true)
        await until("they're up") { said == ["c1 ok"] }
        guard case .pictures(let set)? = surface.top else { return XCTFail("nothing's up") }
        XCTAssertEqual(surface.top?.title, "Red kettles")
        XCTAssertEqual(set.shown.map(\.words), ["A kettle\nexample.com", "example.com"])
        XCTAssertEqual(set.small.count, 2)
        XCTAssertTrue(TalkingMac.all("GET /picture").allSatisfy { $0.query["small"] == "1" })
        surface.putAway()
        await until("the Mac hears") { TalkingMac.all("POST /pictures").map { $0.said["key"] as? String } == ["k1"] }
    }

    func testOneTheMacLetGoIsLeftOut() async {
        TalkingMac.does["GET /pictures"] = { [up] _ in SurfaceCase.gives(up("k1")) }
        TalkingMac.does["GET /picture"] = { [jpeg, one] asked in asked.query["id"] == one ? .answers(200, jpeg) : .answers(404, Data("{}".utf8)) }
        shows()
        await until("the other's up") { said == ["c1 ok"] }
        guard case .pictures(let set)? = surface.top else { return XCTFail("nothing's up") }
        XCTAssertEqual(set.shown.map(\.id), [one])
        TalkingMac.does["GET /pictures"] = { _ in SurfaceCase.gives(["up": false]) }
        await until("they go when the Mac puts them away") { surface.top == nil }
        XCTAssertTrue(TalkingMac.all("POST /pictures").isEmpty)
    }

    func testNothingIsSaidToBeUpThatIsnt() async {
        TalkingMac.does["GET /pictures"] = { [up] _ in SurfaceCase.gives(up("k2")) }
        TalkingMac.does["GET /picture"] = { _ in .answers(200, Data("not a picture".utf8)) }
        shows()
        await until("it couldn't") { said == ["c1 trouble"] }
        XCTAssertNil(surface.top)
        TalkingMac.does["GET /picture"] = { [jpeg] _ in .answers(200, jpeg) }
        shows("c2")
        await until("others went up meanwhile") { said.last == "c2 gone" }
        XCTAssertEqual(surface.top?.what, "pictures")
        TalkingMac.does["GET /pictures"] = { _ in SurfaceCase.gives(["up": false]) }
        await until("they're away") { surface.top == nil }
        shows("c3")
        await until("there are none") { said.last == "c3 gone" }
        surface.openPictures()
        await until("it says so") { surface.note?.hasPrefix("No pictures are up") == true }
    }
}
