// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import AVFoundation
import XCTest
@testable import AssistantApp

@MainActor
final class MadeUpRoom: RoomMic {
    var ear: WakeEar?
    var opened = 0, closed = 0
    var headset = false
    var works = true
    var changed: (() -> Void)?

    func open(into ear: WakeEar, headset: Bool, changed: @escaping () -> Void) throws {
        guard works else { throw MicTrouble.wontOpen }
        opened += 1
        (self.ear, self.headset, self.changed) = (ear, headset, changed)
    }
    func close() {
        closed += 1
        ear = nil
    }
}

final class MadeUpCheck: SecondCheck {
    var says: String? = "Hey Juniper"
    var asked: [(count: Int, hint: String)] = []
    /// It takes its time.
    var busy = false
    func words(in sound: [Int16], hint: String) async -> String? {
        asked.append((sound.count, hint))
        while busy { try? await Task.sleep(nanoseconds: 1_000_000) }
        return says
    }
}

/// Hands-free with everything around it made up: the room is silence and a hum,
/// and the clock goes by as much as was "heard".
@MainActor
class HandsFreeCase: TalkCase {
    var hands: HandsFreeController!
    var room = MadeUpRoom()
    var listener = MadeUpListener()
    var check = MadeUpCheck()
    var made = MadeUpCards<HandsFreeActivity>()
    var tones: [TalkTone] = []
    var told: [String] = []
    var unlocked = true, passcode = true, micAllowed = true, speechAllowed = true, worn = false
    var ours: [String: Any] = ["minutes": 10, "follow_up_s": 60, "locked": "questions", "aloud": true, "ears": false, "listener": "l1"]

    override func setUp() async throws {
        try await super.setUp()
        (room, listener, check, made, tones, told) = (MadeUpRoom(), MadeUpListener(), MadeUpCheck(), MadeUpCards(), [], [])
        (unlocked, passcode, micAllowed, speechAllowed, worn) = (true, true, true, true, false)
        make()
        for what in ["POST /handsfree", "POST /wake"] { TalkingMac.does[what] = { _ in .answers(200, Data(#"{"ok": true, "left_s": 600}"#.utf8)) } }
        TalkingMac.does["POST /held"] = { _ in .answers(200, Data(#"{"words": ""}"#.utf8)) }
        TalkingMac.does["POST /talk"] = { _ in .begins([Sent.j(["heard": "how hot is it"])]) }
        await me()
        talk.cameBack()
    }

    func make(file: WakeFile? = WakeFile(name: "Juniper", id: "l1")) {
        let phone = PhoneState(unlocked: { [unowned self] in unlocked }, hasPasscode: { [unowned self] in passcode },
                               allowed: { [unowned self] in (micAllowed, speechAllowed) }, inOwnEars: { [unowned self] in worn },
                               tone: { [unowned self] in tones.append($0) }, tell: { [unowned self] in told.append($0) })
        hands = HandsFreeController(settings: settings, talk: talk, mic: room, phone: phone, file: file, listener: { [unowned self] in listener }, check: check,
                                    cards: made.cards, events: events, now: { [unowned self] in clock }, sleep: { s in
                                        // The ticks are the test's own.
                                        try? await Task.sleep(nanoseconds: s == HandsFreeController.tick ? 60_000_000_000 : 1_000_000)
                                    })
    }

    override func tearDown() async throws {
        hands.stop()
        await until("the card's gone") { made.up.isEmpty }
        hands = nil
        try await super.tearDown()
    }

    func me() async {
        TalkingMac.does["GET /me"] = { [ours] _ in
            .answers(200, try! JSONSerialization.data(withJSONObject: ["assistant": "Juniper", "person": "Sam", "name": "p", "menu": ["hands_free": true], "hands_free": ours]))
        }
        await settings.look()
    }

    func on() async {
        await hands.start()
        XCTAssertEqual(hands.state, .waiting)
        hears(2)
    }

    /// So many seconds of the room, or of somebody talking.
    func hears(_ seconds: Double, talking: Bool = false, loud: Int16? = nil) {
        for _ in 0..<Int((seconds * 10).rounded()) {
            clock += 0.1
            room.ear?.add([Int16](repeating: loud ?? (talking ? 4000 : 20), count: 1600))
            room.ear?.settle()
            hands.look(at: clock)
        }
    }

    /// "Hey Juniper", and the second check.
    func name(_ sure: Float = 0.7) async {
        let before = check.asked.count
        hears(0.8, talking: true)
        listener.says = [sure]
        hears(0.4)
        await until("it's checked") { check.asked.count > before && hands.checking == nil }
    }

    func asks(_ seconds: Double = 2) async {
        await name()
        XCTAssertEqual(hands.state, .hearing)
        hears(seconds, talking: true)
        hears(3.2)
        XCTAssertEqual(hands.state, .answering)
    }

    var said: [TalkingMac.Asked] { TalkingMac.all("POST /talk") }

    func answered(_ frames: [[String: Any]] = [["said": "Warm.", "n": 1], ["done": "answered"]]) async {
        await until("it's asked") { !said.isEmpty }
        TalkingMac.more("POST /talk", frames.map(Sent.j), ends: true)
        await until("it's over") { !talk.isOn }
        hears(1)
    }

    func lock() {
        unlocked = false
        hands.wentAway()
        talk.wentAway()
    }
}

/// When the microphone is open, when it isn't, and what's told of it.
@MainActor
final class HandsFreeListeningTests: HandsFreeCase {
    func testItsSwitchedOnByHandAndSaysSo() async {
        XCTAssertEqual(hands.state, .off)
        XCTAssertEqual(room.opened, 0)
        await on()
        XCTAssertEqual(room.opened, 1)
        XCTAssertEqual(made.states, [.init(phase: .listening)])
        await until("the Mac knows") { !TalkingMac.all("POST /handsfree").isEmpty }
        let told = TalkingMac.all("POST /handsfree")[0].said
        XCTAssertNotNil(told["id"] as? String)
        XCTAssertEqual(told["ago"] as? Double ?? 99, 0, accuracy: 3)
        hands.stop()
        XCTAssertEqual(hands.state, .off)
        XCTAssertNil(room.ear)
        await until("the card's gone") { made.up.isEmpty }
        await until("the Mac knows that too") { TalkingMac.all("POST /handsfree").last?.said["off"] as? Bool == true }
    }

    func testTheSameTurningOnIsToldAgain() async {
        var fails = 2
        TalkingMac.does["POST /handsfree"] = { _ in
            fails -= 1
            return fails >= 0 ? .drops([]) : .answers(200, Data(#"{"ok": true, "left_s": 600}"#.utf8))
        }
        await on()
        await until("it got there") { fails < 0 }
        XCTAssertEqual(Set(TalkingMac.all("POST /handsfree").compactMap { $0.said["id"] as? String }).count, 1)
    }

    func testWhatKeepsItOff() async {
        func no(_ part: String, line: UInt = #line) async {
            await hands.start()
            XCTAssertEqual(hands.state, .off, line: line)
            XCTAssertTrue(hands.note?.contains(part) == true, "\(hands.note ?? "nothing") hasn't \(part)", line: line)
            XCTAssertEqual(room.opened, 0, line: line)
        }
        passcode = false
        await no("passcode")
        (passcode, micAllowed) = (true, false)
        await no("microphone")
        micAllowed = true
        ours["listener"] = "l2"
        await me()
        await no("changed at the Mac")
        ours["listener"] = "l1"
        await me()
        room.works = false
        await no(String(MicTrouble.wontOpen.words.prefix(12)))
        room.works = true
        unlocked = false
        await hands.start()
        XCTAssertEqual(room.opened, 0)
        unlocked = true
        make(file: nil)
        await no("nothing in it that listens")
    }

    func testTakenOffTheMenuOrAnotherMac() async {
        await on()
        TalkingMac.does["GET /me"] = { _ in .answers(200, Data(#"{"assistant": "Juniper", "person": "Sam", "name": "p", "menu": {"hands_free": false}}"#.utf8)) }
        await settings.look()
        XCTAssertEqual(hands.state, .off)
        XCTAssertFalse(hands.isOffered)
        XCTAssertNil(room.ear)
        await me()
        await on()
        settings.forget()
        XCTAssertEqual(hands.state, .off)
        XCTAssertNil(room.ear)
    }

    func testTwoHoursWithNothingSaid() async {
        await on()
        clock += HandsFreeController.unused - 10
        hears(1)
        XCTAssertEqual(hands.state, .waiting)
        clock += 10
        hears(0.2)
        XCTAssertEqual(hands.state, .off)
        XCTAssertTrue(hands.note?.contains("two hours") == true)
    }

    func testACallTakesItAndGivesItBack() async {
        await on()
        lock()
        events.send(.taken)
        await until("the card says so") { made.states.last?.phase == .paused }
        clock += 600                                                        // a long one
        hands.look(at: clock)
        XCTAssertEqual(room.opened, 1)
        XCTAssertEqual(hands.state, .waiting)
        events.send(.givenBack(goOn: true))
        XCTAssertEqual(room.opened, 2)
        XCTAssertEqual(hands.state, .waiting)
        await until("and that it's back") { made.states.last?.phase == .listening }
        // iOS doesn't always say a call is over. The card's button asks.
        events.send(.taken)
        await hands.resume(proved: true)
        XCTAssertEqual(room.opened, 3)
    }

    func testItCantBeHadBackWithThePhoneLocked() async {
        await on()
        lock()
        events.send(.taken)
        room.works = false
        events.send(.givenBack(goOn: true))
        XCTAssertEqual(hands.state, .stopped)
        await until("they're told") { told.count == 1 && made.states.last?.phase == .stopped }
        await hands.resume()                                                // not on a locked phone, by itself
        XCTAssertEqual(hands.state, .stopped)
        room.works = true
        await hands.resume(proved: true)                                    // the card, after Face ID
        XCTAssertEqual(hands.state, .waiting)
        await until("the card says so") { made.states.last?.phase == .listening }
    }

    func testADeadMicrophoneIsOpenedAgain() async {
        await on()
        clock += 6                                                          // not even a quiet room's sound
        hands.look(at: clock)
        XCTAssertEqual(room.opened, 2)
        hears(6)
        XCTAssertEqual(room.opened, 2)
        room.changed?()                                                     // headphones, say
        XCTAssertEqual(room.opened, 3)
        room.changed?()                                                     // which opening it brought about itself
        XCTAssertEqual(room.opened, 3)
    }

    func testTheTalkButtonGoesFirst() async {
        await on()
        hears(1, talking: true)
        talk.openMic()
        XCTAssertEqual(hands.log.events.map(\.what), [.missed])
        await until("it's open") { talk.mic == .open }
        clock += 8
        hands.look(at: clock)
        XCTAssertEqual(room.opened, 1)                                      // it isn't fought over
        listener.says = [0.9]
        hears(0.6)
        XCTAssertEqual(check.asked.count, 0)
        clock += 5
        talk.dropMic()
        hands.look(at: clock)
        XCTAssertEqual(room.opened, 2)
        XCTAssertEqual(hands.state, .waiting)
    }

    func testItWaitsForTheButtonBeforeOpeningAgain() async {
        await on()
        talk.openMic()
        await until("it's open") { talk.mic == .open }
        clock += 2
        room.changed?()                                                     // the button's own microphone brought it about
        events.send(.headphonesGone)
        XCTAssertEqual(room.opened, 1)
        talk.dropMic()
        hears(0.1)
        XCTAssertEqual(room.opened, 2)
    }

    func testAPhoneTheMacTookOffStopsListening() async {
        await on()
        settings.saw(.notPaired)
        XCTAssertEqual(hands.state, .off)
        XCTAssertNil(room.ear)
    }

    func testNeverOnLongerThanItsCard() async {
        await on()
        for _ in 0..<8 {
            clock += 3500
            hears(1)
            talk.openMic()                                                  // it's being used
            await until("it's open") { talk.mic == .open }
            talk.dropMic()
        }
        XCTAssertEqual(hands.state, .off)
        await until("they're told") { told.count == 1 }
    }

    func testTheCardsButtonsAfterTheAppWasClosed() async {
        func left(_ phase: HandsFreeActivity.Phase, since: Date) {
            _ = try? made.cards.start(HandsFreeActivity(assistant: "Juniper", since: since), .init(phase: phase), 1, false)
        }
        unlocked = false
        left(.paused, since: clock)
        await hands.resume(proved: true)
        XCTAssertEqual(hands.state, .waiting)
        await until("the same card says so") { made.states.last?.phase == .listening && made.up.count == 1 }
        hands.stop()
        await until("it's gone") { made.up.isEmpty }
        left(.listening, since: clock)
        await hands.stopFromCard()
        XCTAssertTrue(made.up.isEmpty)
        left(.paused, since: clock - 8 * 3600)                              // iOS is about to take it down
        await hands.resume(proved: true)
        XCTAssertEqual(hands.state, .off)
        XCTAssertTrue(made.up.isEmpty)
        XCTAssertEqual(told.count, 1)
        await hands.resume(proved: true)                                    // with no card there's nothing to go on with
        XCTAssertEqual(hands.state, .off)
    }

    func testAnOldAnswerDoesntBringBackWhatWasDealtWith() async {
        TalkingMac.does["POST /held"] = { _ in .answers(200, Data(#"{"words": "send the tent list"}"#.utf8)) }
        hands.cameBack()
        await until("it's shown") { hands.held != nil }
        hands.cameBack()                                                    // asked once more, and answered as before
        hands.dropHeld()
        await until("both are answered") { TalkingMac.all("POST /held").count >= 3 }
        try? await Task.sleep(nanoseconds: 50_000_000)
        XCTAssertNil(hands.held)
    }

    func testAMicrophoneThatWontOpenIsLetGo() async {
        room.works = false
        await hands.start()
        XCTAssertEqual(hands.state, .off)
        XCTAssertEqual(room.closed, 1)
    }

    func testWhatBrokeIsSaid() async {
        await on()
        listener.says = [nil]
        hears(0.3)
        await until("it's off") { hands.state == .off }
        XCTAssertTrue(hands.note?.contains("stopped working") == true)
    }

    func testHowItWentIsOnlyNumbers() async throws {
        await on()
        check.says = "hey jennifer said something private"
        await name(0.5)
        XCTAssertEqual(hands.state, .waiting)
        hands.cameBack()
        await until("the Mac has it") { !TalkingMac.all("POST /wake").isEmpty }
        let sent = try XCTUnwrap(TalkingMac.all("POST /wake").first)
        XCTAssertFalse(String(decoding: sent.body, as: UTF8.self).contains("private"))
        let one = try XCTUnwrap((sent.said["events"] as? [[String: Any]])?.first)
        XCTAssertEqual(Set(one.keys), ["at", "what", "sure", "check", "locked"])
        XCTAssertEqual(one["what"] as? String, "nearly")
        await until("it isn't kept") { hands.log.events.isEmpty }
    }

    func testTheLogKeepsWhatTheMacDidntTake() async {
        let log = WakeTestLog()
        for n in 0..<150 { log.add(.init(at: Double(n), what: .nearly, sure: 0.5, check: "other", locked: false)) }
        XCTAssertEqual(log.events.count, WakeTestLog.most)
        TalkingMac.does["POST /wake"] = { _ in .drops([]) }
        await log.send(settings.makeClient())
        XCTAssertEqual(log.events.count, WakeTestLog.most)
        TalkingMac.does["POST /wake"] = { _ in .answers(400, Data("{}".utf8)) }        // it never will
        await log.send(settings.makeClient())
        XCTAssertEqual(log.events.count, 0)
    }

    func testLeftoverCardsAreTakenDown() async {
        _ = try? made.cards.start(HandsFreeActivity(assistant: "Juniper"), .init(phase: .listening), 1, false)
        hands.cameBack()
        await until("it's gone") { made.up.isEmpty }
    }

    func testOnlyAirPodsInTheEarsCount() {
        let pods = (AVAudioSession.Port.bluetoothHFP, "Sam's AirPods Pro"), car = (AVAudioSession.Port.bluetoothHFP, "Car")
        XCTAssertTrue(SoundSession.areEars(ins: [pods], outs: [pods]))
        XCTAssertFalse(SoundSession.areEars(ins: [(.builtInMic, "iPhone Microphone")], outs: [pods]))
        XCTAssertFalse(SoundSession.areEars(ins: [car], outs: [car]))
        XCTAssertFalse(SoundSession.areEars(ins: [], outs: []))
        XCTAssertFalse(SoundSession.areEars(ins: [(.headsetMic, "AirPods")], outs: [(.headphones, "AirPods")]))
    }

    func testTheCardNeverSaysWhatWasSaid() {
        for phase in HandsFreeActivity.Phase.allCases {
            XCTAssertFalse(phase.words("Juniper").title.isEmpty)
            XCTAssertNotNil(SmallOrb.colors[phase.mood])
        }
        XCTAssertEqual(HandsFreeActivity.Phase.allCases.filter(\.isOpen), [.listening, .unlock])
    }
}
