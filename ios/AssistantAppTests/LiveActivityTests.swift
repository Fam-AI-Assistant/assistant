// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import ActivityKit
import SwiftUI
import XCTest
@testable import AssistantApp

@MainActor
final class LiveActivityTests: SurfaceCase {
    private var made = MadeUpCards<JobActivity>()

    override func setUp() async throws {
        try await super.setUp()
        made = MadeUpCards()
        TalkingMac.does["POST /card"] = { _ in SurfaceCase.gives(["ok": true]) }
    }

    private func me(push: Bool) async {
        TalkingMac.does["GET /me"] = { _ in SurfaceCase.gives(["assistant": "Juniper", "person": "Sam", "name": "p", "menu": [:], "push": push]) }
        await settings.look()
    }

    func testAJobsCardIsOnlyThereWhenTheMacCanKeepItRight() async throws {
        let jobs = JobCards(settings: settings, cards: made.cards)
        let tents = BridgeClient.Feed.Working(id: "j1", name: "Tents", since: 1_800_000_000, more: 1)
        await jobs.took(tents)
        await me(push: false)
        await jobs.took(tents)
        XCTAssertTrue(made.up.isEmpty)
        await me(push: true)
        await jobs.took(tents)
        await jobs.took(tents)
        XCTAssertEqual(made.up.map(\.about.job), ["j1"])
        XCTAssertEqual(made.states.map { $0.words(stale: false) }, ["Working on it, and 1 more"])
        made.address?("ab01")
        await until("the Mac knows where") { TalkingMac.all("POST /card").first?.said as? [String: String] == ["job": "j1", "address": "ab01"] }
        await jobs.took(.init(id: "j2", name: "Stoves", since: 1_800_000_100, more: nil))
        XCTAssertEqual(made.up.map(\.about.job), ["j2"])
        await jobs.took(nil)
        XCTAssertTrue(made.up.isEmpty)
    }

    func testACardIsntTakenDownBeforeItsKnownWhetherTheMacCanPush() async throws {
        let tents = BridgeClient.Feed.Working(id: "j1", name: "Tents", since: 1_800_000_000, more: nil)
        _ = try made.cards.start(JobActivity(assistant: "Juniper", job: "j1"), .init(name: "Tents", state: "running", since: 1_800_000_000), 900, true)
        TalkingMac.does["POST /card"] = { _ in .answers(503, Data("{}".utf8)) }
        let jobs = JobCards(settings: settings, cards: made.cards, sleep: { _ in try? await Task.sleep(nanoseconds: 2_000_000) })
        await jobs.took(tents)                                      // before /me has answered
        XCTAssertEqual(made.up.count, 1)
        await me(push: true)
        await until("one from before is listened to") { made.address != nil }
        XCTAssertEqual(made.up.count, 1)
        made.address?("ab01")
        await until("it's tried again") { TalkingMac.all("POST /card").count > 1 }
        TalkingMac.does["POST /card"] = { _ in SurfaceCase.gives(["ok": true]) }
        try await Task.sleep(nanoseconds: 60_000_000)
        let times = TalkingMac.all("POST /card").count
        try await Task.sleep(nanoseconds: 60_000_000)
        XCTAssertEqual(TalkingMac.all("POST /card").count, times)
        XCTAssertTrue(settings.forget())
        await until("nothing of it stays") { made.up.isEmpty }
        withExtendedLifetime(jobs) {}
    }

    func testWhatTheMacPushesIsRead() throws {
        let said = #"{"name": "Tents", "state": "done", "since": 1800000000, "more": 0, "ended": 1800000600}"#
        let state = try JSONDecoder().decode(JobActivity.ContentState.self, from: Data(said.utf8))
        XCTAssertEqual(state.began, Date(timeIntervalSince1970: 1_800_000_000))
        XCTAssertTrue(state.isOver)
        XCTAssertEqual(state.words(stale: true), "Finished. Tap to hear about it.")
        XCTAssertEqual(JobActivity.ContentState(name: "Tents", state: "in a way it doesn't know", since: 0).words(stale: false), "Open the app for how it went")
        XCTAssertEqual(JobActivity.ContentState(name: "Tents", state: "running", since: 0).words(stale: true), "Open the app for how it's going")
    }

    func testAFinishedJobsClockStops() {
        for (state, over) in ["running": false, "waiting": false, "paused": false, "done": true, "blocked": true, "failed": true, "cancelled": true] {
            XCTAssertEqual(JobActivity.ContentState(name: "Tents", state: state, since: 0).isOver, over, state)
        }
    }

    func testTheTalkCardNeverGoesOnSayingItsWorking() {
        for phase in TalkActivity.Phase.allCases {
            let state = TalkActivity.ContentState(phase: phase, since: Date())
            XCTAssertEqual(state.words(stale: true).title == "Open the app", !phase.isOver, phase.rawValue)
            XCTAssertNotNil(SmallOrb.colors[phase.mood])
        }
    }

    func testTheSmallOrbHasTheOrbsColors() {
        for (name, color) in SmallOrb.colors {
            let look = OrbLook.all[OrbMood(rawValue: name)!]!
            XCTAssertEqual(color.map { Float($0) }, [look.color.x, look.color.y, look.color.z], name)
        }
    }

    func testWhereATapLands() {
        for link in CardLink.allCases { XCTAssertEqual(CardLink(link.url), link) }
        for other in ["assistant-card:settings", "https://example.com/jobs", "assistant:jobs"] { XCTAssertNil(CardLink(URL(string: other)!)) }
        XCTAssertNil(Bundle.main.object(forInfoDictionaryKey: "CFBundleURLTypes"))          // so no web page can open them
    }

    /// iOS cuts off a card that's taller than 160 points.
    func testTheCardsFit() {
        let long = "A job with a name that goes on for longer than anybody would want it to"
        let all: [AnyView] = TalkActivity.Phase.allCases.map { AnyView(TalkCard(assistant: "Juniper", state: .init(phase: $0, since: Date()), stale: false)) }
            + [AnyView(JobCard(assistant: "Juniper", state: .init(name: long, state: "paused", since: 0, more: 12), stale: false))]
        for size in [DynamicTypeSize.large, .accessibility3] {
            for card in all {
                let height = UIHostingController(rootView: card.dynamicTypeSize(size)).sizeThatFits(in: CGSize(width: 360, height: 1000)).height
                XCTAssertLessThanOrEqual(height, 160)
                XCTAssertGreaterThan(height, 40)
            }
        }
    }
}
