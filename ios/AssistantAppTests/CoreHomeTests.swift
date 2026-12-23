// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import XCTest
@testable import AssistantApp

@MainActor
final class CoreHomeTests: SurfaceCase {
    private let tiles: [[String: Any]] = [
        ["kind": "up", "title": "Camping", "text": "Up now, updated 7:02 AM", "open": ["what": "document", "id": Paper.id]],
        ["kind": "messages", "title": "2 new messages", "text": "The kettle", "open": ["what": "messages"]],
        ["kind": "jobs", "title": "1 background job", "text": "Tents is running", "open": ["what": "jobs"]],
        ["kind": "word of the day", "title": "Something newer", "text": ""]]

    func testItsTilesComeAndOpenWhatTheySay() async {
        TalkingMac.does["GET /home"] = { [tiles] asked in SurfaceCase.gives(asked.query["have"] == "m1" ? ["mark": "m1", "same": true] : ["mark": "m1", "tiles": tiles]) }
        TalkingMac.does["GET /panel"] = { asked in SurfaceCase.gives(Rows.panel(asked.query["which"]!)) }
        surface.cameBack()
        await until("they're there") { surface.glance?.tiles.count == 4 }
        await until("it's only asked what's new") { TalkingMac.all("GET /home").last?.query["have"] == "m1" }
        XCTAssertEqual(surface.glance?.tiles.count, 4)
        XCTAssertEqual(surface.glance?.tiles.map(surface.opens), [true, false, true, false])        // no screen of its own yet, no tap
        surface.open(surface.glance!.tiles[2])
        await until("it's open") { surface.top?.what == "jobs" }
        TalkingMac.does["POST /document"] = { asked in SurfaceCase.gives(asked.said["how"] as? String == "open" ? Paper.up() : ["ok": true]) }
        TalkingMac.does["GET /document"] = { _ in SurfaceCase.gives(Paper.up()) }
        surface.open(surface.glance!.tiles[0])
        await until("so is this") { surface.top?.what == "document" }
        surface.open(surface.glance!.tiles[1])
        XCTAssertNil(surface.opening)
    }

    func testHomeOrTheConversationIsUnderWhatsUp() async {
        TalkingMac.does["GET /panel"] = { asked in SurfaceCase.gives(Rows.panel(asked.query["which"]!)) }
        surface.cameBack()
        await until("it opens at home") { showing.last == "home" }
        surface.go(home: false)
        await until("the conversation") { showing.last == "conversation" }
        surface.open(.news)
        await until("it's up") { surface.top?.what == "news" }
        let was = surface.byHand
        surface.go(home: true)
        XCTAssertNil(surface.top)
        XCTAssertGreaterThan(surface.byHand, was)
        await until("home again") { showing.last == "home" }
        surface.wentAway()
        hands([["id": "c1", "do": "show", "what": "conversation"]])
        surface.cameBack()
        await until("the assistant can too") { said == ["c1 ok"] }
        XCTAssertFalse(surface.atHome)
        surface.wentAway()
        hands([["id": "c2", "do": "show", "what": "home"]])
        surface.cameBack()
        await until("and back") { said.last == "c2 ok" }
        XCTAssertTrue(surface.atHome)
        XCTAssertTrue(settings.forget())
        XCTAssertNil(surface.glance)
    }

    func testTheOrbLeavesRoomForTheTiles() {
        XCTAssertEqual(CoreHome.orb(in: CGSize(width: 390, height: 520)), 286, accuracy: 1)
        XCTAssertEqual(CoreHome.orb(in: CGSize(width: 700, height: 1000)), 380)
        XCTAssertEqual(CoreHome.orb(in: CGSize(width: 390, height: 100)), 90)
    }

    func testJobsAreSortedAndThePlansNumbersReadLarge() throws {
        func page(_ rows: [[String: Any]]) throws -> PanelPage { try JSONDecoder().decode(PanelPage.self, from: JSONSerialization.data(withJSONObject: Rows.panel(rows: rows))) }
        let jobs = try page([["name": "Tents", "text": "Running now", "state": "running"], ["name": "Stoves", "text": "Finished", "state": "done"],
                             ["name": "Maps", "text": "Waiting its turn", "state": "waiting"], ["name": "Ropes", "text": "In a way this app doesn't know"]])
        XCTAssertEqual(JobDetailView.parts(jobs).map { [$0.title] + $0.rows.map(\.name) }, [["Still going", "Tents", "Maps"], ["Ended", "Stoves", "Ropes"]])
        XCTAssertEqual(JobDetailView.parts(try page([])), [])
        for (text, number, rest) in [("41% used, starts again Friday at 9:00 AM", "41%", "used, starts again Friday at 9:00 AM"), ("100% used", "100%", "used"), ("Unknown", "", "Unknown")] {
            let said = UsageDashboard.parts(text)
            XCTAssertEqual([said.number, said.rest], [number, rest])
        }
    }
}
