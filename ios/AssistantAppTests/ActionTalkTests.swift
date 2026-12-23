// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import ActivityKit
import XCTest
@testable import AssistantApp

/// The cards of one kind, with iOS made up.
@MainActor
final class MadeUpCards<About: ActivityAttributes & SendableMetatype> where About.ContentState: Equatable {
    struct Closed: Error {}
    var allowed = true
    var fails = false
    var up: [(id: String, about: About, state: About.ContentState)] = []
    var states: [About.ContentState] = []
    var rang: [String] = []
    var ended: [(state: About.ContentState?, stays: TimeInterval)] = []
    var address: ((String) -> Void)?
    private var n = 0

    var cards: Cards<About> {
        Cards(allowed: { self.allowed },
              start: { about, state, _, _ in
                  if self.fails { throw Closed() }
                  self.n += 1
                  self.up.append(("card\(self.n)", about, state))
                  self.states.append(state)
                  return "card\(self.n)"
              },
              listen: { _, push in self.address = push },
              change: { id, state, _, rings in
                  guard self.up.contains(where: { $0.id == id }) else { return }
                  self.states.append(state)
                  if let rings { self.rang.append(rings.1) }
              },
              end: { id, state, stays in
                  self.up.removeAll { $0.id == id }
                  self.ended.append((state, stays))
              },
              all: { self.up.map { .init(id: $0.id, about: $0.about) } })
    }
}

@MainActor
final class ActionTalkTests: TalkCase {
    private var cards = MadeUpCards<TalkActivity>()
    private var action: ActionTalk!
    private var tones: [TalkTone] = []
    private var phases: [TalkActivity.Phase] { cards.states.map(\.phase) }

    override func setUp() async throws {
        try await super.setUp()
        (cards, tones) = (MadeUpCards(), [])
        action = ActionTalk(settings: settings, talk: talk, microphone: mic, cards: cards.cards, tone: { [unowned self] in tones.append($0) },
                            now: { [unowned self] in clock }, sleep: { [unowned self] s in
                                clock += s
                                try? await Task.sleep(nanoseconds: 2_000_000)
                            })
        TalkingMac.does["POST /talk"] = { _ in .begins([Sent.j(["heard": "how hot is it"])]) }
    }

    override func tearDown() async throws {
        await action.cameBack()
        action.watching?.cancel()
        action = nil
        try await super.tearDown()
    }

    private func press() async throws {
        clock += 1
        try await action.press()
    }

    /// Once it's been asked: the card says it's being worked on a moment before that.
    private func answers() async {
        await until("it's asked") { !TalkingMac.all("POST /talk").isEmpty }
        TalkingMac.more("POST /talk", [Sent.j(["said": "Warm.", "n": 1]), Sent.j(["done": "answered"])], ends: true)
    }

    func testOnePressToTalkAndOneToSend() async throws {
        mic.spoken = 1
        try await press()
        XCTAssertEqual(talk.mic, .open)
        XCTAssertTrue(mic.under)                                    // the app isn't on the screen
        XCTAssertEqual(cards.up.map(\.about.assistant), ["Juniper"])
        try await action.press()                                    // the same press again
        XCTAssertEqual(talk.mic, .open)
        try await press()
        XCTAssertEqual(talk.mic, .shut)
        await until("it's being worked on") { phases.last == .working }
        await answers()
        await until("it says it's there") { phases.last == .ready }
        XCTAssertEqual(cards.rang, ["Your answer's ready"])
        await until("the card stays a while by itself") { cards.ended.last?.stays == ActionTalk.stays }
        XCTAssertEqual(tones, [.listening, .sent])
        XCTAssertEqual(TalkingMac.all("POST /talk").count, 1)
    }

    func testLeavingTheAppDoesntCutItOff() async throws {
        mic.spoken = 1
        talk.cameBack()
        try await press()
        XCTAssertFalse(mic.under)
        talk.wentAway()
        XCTAssertEqual(talk.mic, .open)
        await action.cameBack()
        XCTAssertEqual(cards.up.count, 1)                           // iOS wants it there while the app listens
        try await press()
        await until("it's sent") { TalkingMac.all("POST /talk").count == 1 }
        await action.cameBack()
        XCTAssertTrue(cards.up.isEmpty)
    }

    func testAYesIsAnAnswerAndNotAFailure() async throws {
        TalkingMac.does["POST /say"] = { _ in .begins([Sent.j(["ask": ["id": "q1", "text": "Can I send it?", "seconds": 300], "n": 1])]) }
        TalkingMac.does["POST /talk"] = { _ in SurfaceCase.gives(["ok": true, "heard": "yes"]) }
        talk.cameBack()
        talk.draft = "send it"
        talk.send()
        await until("it asks") { talk.asking != nil }
        mic.spoken = 1
        try await press()
        try await press()
        await until("the answer is sent") { TalkingMac.all("POST /talk").count == 1 }
        await until("the card goes") { cards.up.isEmpty }
        XCTAssertEqual(tones, [.listening, .sent])
        XCTAssertFalse(cards.ended.contains { $0.state?.phase == .failed })
    }

    func testTheAppsOwnXIsNeverMind() async throws {
        mic.spoken = 1
        try await press()
        talk.dropMic()
        await until("the card goes") { cards.up.isEmpty }
        XCTAssertEqual(cards.ended.last?.state?.phase, .nothing)
        XCTAssertEqual(cards.ended.last?.stays, 0)
        XCTAssertEqual(tones, [.listening])
    }

    func testPressedAgainBeforeItWasOpen() async throws {
        mic.slow = 60_000_000
        async let first: () = press()
        await until("it's opening") { talk.mic == .opening }
        try await press()
        try await first
        XCTAssertEqual(talk.mic, .shut)
        XCTAssertTrue(cards.up.isEmpty)
        XCTAssertEqual(tones, [.dropped])
        XCTAssertEqual(TalkingMac.all("POST /talk").count, 0)
        mic.slow = 0
        try await press()                                           // and the next is a first one again
        XCTAssertEqual(talk.mic, .open)
    }

    func testARoomThatsNeverQuietIsntSent() async throws {
        mic.spoken = 1
        let began = clock.addingTimeInterval(1)
        try await press()
        let music = Task { while !Task.isCancelled { mic.spoken += 0.2; try? await Task.sleep(nanoseconds: 1_000_000) } }
        await until("it stops listening") { talk.mic == .shut }
        music.cancel()
        XCTAssertGreaterThanOrEqual(clock.timeIntervalSince(began), ActionTalk.most)
        await until("it says where that is") { cards.ended.last?.state?.phase == .failed }
        XCTAssertEqual(TalkingMac.all("POST /talk").count, 0)
        XCTAssertEqual(talk.stuck?.state, .waits(.cutOff))
    }

    func testALongOneKeepsItsCardRight() async throws {
        mic.spoken = 1
        try await press()
        try await press()
        await until("it's told again and again") { phases.filter { $0 == .working }.count >= 4 }
        XCTAssertEqual(cards.rang, [])
        await answers()
        await until("it says it's there") { phases.last == .ready }
    }

    func testNobodySaysAnything() async throws {
        try await press()
        await until("it gives up") { cards.up.isEmpty }
        XCTAssertEqual(cards.ended.last?.state?.phase, .nothing)
        XCTAssertEqual(talk.mic, .shut)
        XCTAssertEqual(tones, [.listening, .dropped])
        XCTAssertEqual(TalkingMac.all("POST /talk").count, 0)
    }

    func testTheSecondPressNeverComes() async throws {
        mic.spoken = 2
        try await press()
        let began = clock
        await until("it sends by itself") { talk.mic == .shut }
        XCTAssertGreaterThanOrEqual(clock.timeIntervalSince(began), ActionTalk.quiet)
        await until("it gets there") { TalkingMac.all("POST /talk").count == 1 }
    }

    func testNeverMindAndACall() async throws {
        mic.spoken = 1
        try await press()
        await action.neverMind()
        XCTAssertEqual(talk.mic, .shut)
        XCTAssertTrue(cards.up.isEmpty)
        try await press()
        mic.onEnd?(false)                                           // a call
        await until("it says so") { cards.ended.last?.state?.phase == .failed }
        XCTAssertEqual(talk.stuck?.state, .waits(.cutOff))
        XCTAssertEqual(TalkingMac.all("POST /talk").count, 0)
    }

    func testAQuestionIsForTheApp() async throws {
        mic.spoken = 1
        try await press()
        try await press()
        await until("it's there") { TalkingMac.all("POST /talk").count == 1 }
        TalkingMac.more("POST /talk", [Sent.j(["ask": ["id": "q1", "text": "Can I send it?", "seconds": 300], "n": 1])])
        await until("it rings for them") { cards.rang == ["It needs a yes or no"] }
        await assertPress(.asksFirst)
        XCTAssertEqual(talk.mic, .shut)
    }

    func testWhyItWont() async throws {
        mic.isAllowed = false
        await assertPress(.notAskedYet)
        mic.isAllowed = true
        cards.allowed = false
        await assertPress(.noCards)
        (cards.allowed, cards.fails) = (true, true)
        await assertPress(.noCards)
        cards.fails = false
        mic.trouble = .wontOpen
        await assertPress(.mic(MicTrouble.wontOpen.words))
        XCTAssertTrue(cards.up.isEmpty)
        XCTAssertTrue(settings.forget())
        await assertPress(.notAdded)
    }

    private func assertPress(_ why: ActionTrouble, line: UInt = #line) async {
        do {
            try await press()
            XCTFail("it opened", line: line)
        } catch { XCTAssertEqual(error as? ActionTrouble, why, line: line) }
    }

    func testTheTonesAreShortAndSoft() {
        for tone in [TalkTone.listening, .sent, .dropped] {
            XCTAssertLessThan(tone.samples.count, 24_000 / 3)
            XCTAssertLessThanOrEqual(tone.samples.map(abs).max()!, 0.3)
            XCTAssertEqual(tone.samples.first!, 0)
        }
    }
}
