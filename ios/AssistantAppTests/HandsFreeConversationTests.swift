// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import XCTest
@testable import AssistantApp

/// What's said to it with nobody touching the phone, and what comes of it.
@MainActor
final class HandsFreeConversationTests: HandsFreeCase {
    func testTheNameAndAQuestion() async {
        await on()
        await asks()
        XCTAssertEqual(tones, [.listening, .sent])
        await until("it's sent") { said.count == 1 }
        let q = said[0].query
        XCTAssertEqual([q["from"], q["locked"], q["ears"], q["sound"]], ["wake", "0", "0", "1"])
        XCTAssertEqual(Double(q["ago"] ?? "") ?? 99, 6.5, accuracy: 1.5)
        // From the name on, and not the two quiet seconds before it.
        XCTAssertEqual(Double(said[0].body.count) / 32_000, 6.4, accuracy: 0.8)
        XCTAssertEqual(hands.log.events.map(\.what), [.woke])
        await until("it's heard") { pieces == [["how hot is it"]] }
        await answered()
        XCTAssertEqual(hands.state, .following)
    }

    func testSaidInOneBreath() async {
        await on()
        hears(0.8, talking: true)
        listener.says = [0.7]
        check.busy = true
        hears(0.4, talking: true)
        await until("it's being checked") { check.asked.count == 1 }
        hears(1, talking: true)
        check.busy = false
        await until("it's checked") { hands.checking == nil && hands.state == .hearing }
        XCTAssertEqual(tones, [])                                           // it'd be in the way
        hears(3.2)
        XCTAssertEqual(hands.state, .answering)
        await until("it's sent") { said.count == 1 }
    }

    func testNotTheName() async {
        await on()
        for (heard, sure) in [("hey jennifer", 0.7), (nil, 0.7), ("", 0.5)] as [(String?, Float)] {
            check.says = heard
            await name(sure)
            XCTAssertEqual(hands.state, .waiting, "\(heard ?? "nothing")")
            hears(2)
        }
        check.says = nil
        await name(0.9)                                                     // surer than most, with nobody to ask
        XCTAssertEqual(hands.state, .hearing)
        XCTAssertEqual(hands.log.events.map(\.what), [.nearly, .nearly, .nearly, .woke])
        XCTAssertEqual(said.count, 0)
    }

    func testTheNameAndThenNothing() async {
        await on()
        await name()
        hears(6.2)
        XCTAssertEqual(hands.state, .waiting)
        XCTAssertEqual(tones, [.listening, .dropped])
        XCTAssertEqual(hands.log.events.map(\.what), [.woke, .wrong])
        XCTAssertEqual(said.count, 0)
    }

    func testALongStoryHasTimeToThink() async {
        await on()
        await name()
        hears(11, talking: true)
        hears(4)
        XCTAssertEqual(hands.state, .hearing)
        hears(3, talking: true)
        hears(5.2)
        XCTAssertEqual(hands.state, .answering)
    }

    func testANoisyRoomDoesntGoOnForever() async {
        await on()
        await name()
        hears(HandsFreeController.most + 1, talking: true)
        XCTAssertEqual(hands.state, .answering)
        await until("it's sent") { said.count == 1 }
        XCTAssertLessThan(said[0].body.count, 300 * 32_000)
    }

    func testTheAnswerInTheRoomIsntTakenForThem() async {
        await on()
        await asks()
        await until("it's asked") { said.count == 1 }
        TalkingMac.more("POST /talk", [Sent.j(["said": "Warm.", "n": 1]), Sent.j(["sound": 1, "rate": 24_000]), Sent.s(48_000)])
        await until("it's being heard") { player.isSounding }
        listener.says = [0.9]
        hears(2, talking: true)
        XCTAssertEqual(check.asked.count, 1)
        XCTAssertEqual(hands.state, .answering)
        TalkingMac.more("POST /talk", [Sent.j(["done": "answered"])], ends: true)
        await until("it's all here") { !talk.isOn }
        sounds.last?.onEnd?(true)
        hears(0.6)
        XCTAssertEqual(hands.state, .following)
        hears(0.4, talking: true)                                           // the last of it, off the walls
        XCTAssertEqual(hands.state, .following)
    }

    func testTalkingOverAnAnswerInTheirEars() async {
        worn = true
        await on()
        await asks()
        await until("it's asked") { said.count == 1 }
        TalkingMac.more("POST /talk", [Sent.j(["said": "Warm.", "n": 1]), Sent.j(["sound": 1, "rate": 24_000]), Sent.s(48_000)])
        await until("it's being heard") { player.isSounding }
        await name()
        XCTAssertEqual(hands.state, .hearing)
        XCTAssertFalse(player.isSounding)
    }

    func testMoreWithoutTheName() async {
        await on()
        await asks()
        await answered()
        hears(5)
        hears(1.5, talking: true)
        XCTAssertEqual(hands.state, .hearing)
        hears(3.2)
        await until("it's sent") { said.count == 2 }
        XCTAssertEqual(said[1].query["from"], "follow")
        XCTAssertEqual(Double(said[1].body.count) / 32_000, 5.1, accuracy: 0.8)       // from just before they began
        await until("it's under way") { talk.isOn }
        // It wasn't meant for it: nothing of it is shown, and the window's still open.
        TalkingMac.more("POST /talk", [Sent.j(["done": "nothing"])], ends: true)
        await until("it's over") { !talk.isOn }
        XCTAssertEqual(talk.turns.map(\.id), [said[0].query["id"]!])
        XCTAssertEqual(talk.newest, said[0].query["id"]!)
        hears(1)
        XCTAssertEqual(hands.state, .following)
        hears(60)
        XCTAssertEqual(hands.state, .waiting)
        hears(1.5, talking: true)
        XCTAssertEqual(hands.state, .waiting)
    }

    func testABumpIsntTalking() async {
        await on()
        await asks()
        await answered()
        hears(1)
        hears(0.1, talking: true)
        hears(2)
        XCTAssertEqual(hands.state, .following)
    }

    func testTheNameCountsWhileItWorks() async {
        await on()
        await asks()
        await until("it's asked") { said.count == 1 }
        await asks()
        await until("that's asked too") { said.count == 2 }
        XCTAssertNotEqual(said[0].query["id"], said[1].query["id"])
    }

    func testAFollowUpKeepsItsBeginning() async {
        await on()
        await asks()
        await answered()
        hears(4)
        hears(4, talking: true)
        check.says = "hey remind me"
        listener.says = [0.4]                                               // something like the name, halfway through
        hears(0.4, talking: true)
        await until("it's checked") { check.asked.count == 2 && hands.checking == nil }
        XCTAssertEqual(hands.state, .hearing)
        hears(2, talking: true)
        hears(3.2)
        await until("it's sent") { said.count == 2 }
        XCTAssertGreaterThan(Double(said[1].body.count) / 32_000, 9)
    }

    func testAnAnswerWaitsForThemToFinish() async {
        await on()
        await asks()
        await until("it's asked") { said.count == 1 }
        await name()
        hears(1, talking: true)
        TalkingMac.more("POST /talk", [Sent.j(["said": "Warm.", "n": 1]), Sent.j(["sound": 1, "rate": 24_000]), Sent.s(48_000)])
        await until("it's there") { player.knows(said[0].query["id"]!) }
        try? await Task.sleep(nanoseconds: 50_000_000)
        XCTAssertFalse(player.isSounding)
        hears(4, talking: true)
        XCTAssertEqual(hands.state, .hearing)
        hears(3.2)
        await until("all of it is sent") { said.count == 2 }
        XCTAssertGreaterThan(Double(said[1].body.count) / 32_000, 8)
        XCTAssertEqual(sounds.count, 0)
    }

    func testAnAnswerIsHeardAfterAllWhenItWasNothing() async {
        await on()
        await asks()
        await until("it's asked") { said.count == 1 }
        await name()
        TalkingMac.more("POST /talk", [Sent.j(["said": "Warm.", "n": 1]), Sent.j(["sound": 1, "rate": 24_000]), Sent.s(48_000)])
        await until("it's there") { player.knows(said[0].query["id"]!) }
        hears(6.5)
        XCTAssertNotEqual(hands.state, .hearing)
        await until("now it's heard") { player.isSounding }
    }

    func testWhatsSaidWithTheButtonIsntHeardTwice() async {
        await on()
        await asks()
        await answered()
        XCTAssertEqual(hands.state, .following)
        talk.openMic()
        await until("it's open") { talk.mic == .open }
        XCTAssertEqual(hands.state, .waiting)
        hears(2, talking: true)
        talk.closeMic()
        hears(5)
        await until("the button's is sent") { said.count == 2 }
        XCTAssertNil(said[1].query["from"])
        XCTAssertEqual(hands.state, .waiting)
    }

    func testItsOwnTonesArentTalking() async {
        await on()
        await name()
        XCTAssertEqual(tones, [.listening])
        hears(0.3, talking: true)                                           // the tone itself
        hears(6)
        XCTAssertEqual(tones, [.listening, .dropped])
        XCTAssertEqual(hands.state, .waiting)
        XCTAssertEqual(said.count, 0)
    }

    func testPlainAnswersToALockedPhoneAreUsingItToo() async {
        TalkingMac.does["POST /talk"] = { _ in .ends([Sent.j(["said": "Blue.", "n": 1]), Sent.j(["done": "answered"])]) }
        await on()
        lock()
        for n in 1...3 {
            clock += 0.9 * 3600
            hears(2)
            await asks()
            await until("answered") { said.count == n && !talk.isOn }
            hears(1)
        }
        XCTAssertEqual(hands.state, .waiting)
    }

    func testWhatHasNoRoomOnThePhoneCanStillBeSentAgain() async throws {
        TalkingMac.does["POST /talk"] = { _ in .drops([]) }
        await on()
        try FileManager.default.removeItem(at: folder)
        try Data().write(to: folder)                                        // nothing can be saved in there now
        await asks()
        await until("it gave up") { !talk.isOn }
        XCTAssertEqual(talk.turns.count, 1)
        TalkingMac.does["POST /talk"] = { _ in .begins([Sent.j(["heard": "how hot is it"])]) }
        let before = said.count
        talk.sendAgain(talk.turns[0].id)
        await until("it's there") { said.count > before && pieces == [["how hot is it"]] }
        XCTAssertGreaterThan(said.last?.body.count ?? 0, 32_000)
    }

    // MARK: locked

    func testAQuestionSurvivesALockedPhone() async {
        await on()
        await asks()
        await until("it's asked") { said.count == 1 }
        TalkingMac.more("POST /talk", [Sent.j(["ask": ["id": "q1", "text": "Send it?", "seconds": 300], "n": 1])])
        await until("it asks") { talk.asking != nil }
        TalkingMac.does["POST /talk"] = { _ in .answers(409, Data("{}".utf8)) }        // no conversation is open to a locked phone
        lock()
        await asks()
        await until("the Mac wouldn't") { said.count == 2 && talk.asking?.sent == false }
        XCTAssertEqual(talk.asking?.question.id, "q1")
        await until("the card says so") { made.states.last?.phase == .unlock }
        hears(3)
        XCTAssertEqual(hands.state, .answering)                             // and doesn't listen for a yes it can't take
        unlocked = true
        hands.isBack()
        hears(2)
        await asks()
        await until("the Mac has no such question") { talk.asking == nil }  // to an unlocked phone that's what it means
    }

    func testLockedIsToldTruthfully() async {
        await on()
        await name()
        hears(1, talking: true)
        lock()                                                              // halfway through
        hears(1, talking: true)
        hears(3.2)
        await until("it's sent") { said.count == 1 }
        XCTAssertEqual(said[0].query["locked"], "1")
    }

    func testUnlockedAgainStillCountsAsLocked() async {
        await on()
        await name()
        hears(1, talking: true)
        lock()
        unlocked = true
        hands.isBack()
        hears(1, talking: true)
        hears(3.2)
        await until("it's sent") { said.count == 1 }
        XCTAssertEqual(said[0].query["locked"], "1")
    }

    func testTheNameSaidBeforeUnlockingCountsAsLocked() async {
        await on()
        lock()
        hears(5)
        hears(0.8, talking: true)
        unlocked = true
        hands.isBack()                                                      // after "Hey", and before it woke
        listener.says = [0.7]
        hears(0.4)
        await until("it woke") { hands.state == .hearing }
        hears(1, talking: true)
        hears(3.2)
        await until("it's sent") { said.count == 1 }
        XCTAssertEqual(said[0].query["locked"], "1")
        TalkingMac.more("POST /talk", [Sent.j(["done": "answered"])], ends: true)
        await until("it's over") { !talk.isOn }
        hears(4)
        await asks()                                                        // and from the first word unlocked
        await until("that's sent") { said.count == 2 }
        XCTAssertEqual(said[1].query["locked"], "0")
    }

    func testALoudAnswerDoesntMakeItHardOfHearing() async {
        await on()
        await asks()
        await until("it's asked") { said.count == 1 }
        TalkingMac.more("POST /talk", [Sent.j(["said": "Warm.", "n": 1]), Sent.j(["sound": 1, "rate": 24_000]), Sent.s(48_000)])
        await until("it's being heard") { player.isSounding }
        hears(12, loud: 9000)
        TalkingMac.more("POST /talk", [Sent.j(["done": "answered"])], ends: true)
        await until("it's all here") { !talk.isOn }
        sounds.last?.onEnd?(true)
        hears(1.5)
        XCTAssertEqual(hands.state, .following)
        hears(1, loud: 400)                                                 // somebody across the room
        XCTAssertEqual(hands.state, .hearing)
    }

    func testInAConversationItGoesOnWhileLocked() async {
        await on()
        lock()
        await asks()
        await answered()
        XCTAssertEqual(hands.state, .following)
    }

    func testALockedPhonesPlainAnswerLeavesNothing() async {
        TalkingMac.does["POST /talk"] = { _ in .begins([]) }
        await on()
        lock()
        await asks()
        await answered()
        XCTAssertEqual(talk.turns, [])
        XCTAssertEqual(talk.newest, "")
        XCTAssertEqual(hands.state, .waiting)                               // no conversation, so nothing to go on with
        XCTAssertNil(talk.note)
    }

    func testNothingHeardIsEverKeptOnDisk() async {
        TalkingMac.does["POST /talk"] = { _ in .begins([]) }
        await on()
        await asks()
        await until("it's asked") { said.count == 1 }
        let id = said[0].query["id"]!
        XCTAssertNil(KeptSpeech(folder: folder).read(id))
        XCTAssertNil(PendingStore(file: folder.appendingPathComponent("waiting.json"), now: clock)[id])
    }

    func testItDidntGetThere() async {
        TalkingMac.does["POST /talk"] = { _ in .drops([]) }
        TalkingMac.does["GET /rest"] = { _ in .answers(404, Data("{}".utf8)) }
        await on()
        await asks()
        await until("it gave up") { !talk.isOn }
        XCTAssertEqual(talk.turns.map(\.state), [.waits(.notSent)])         // theirs, unlocked: as anything else they said
        hears(1)
        XCTAssertEqual(hands.state, .waiting)
        talk.throwAway(talk.turns[0].id)
        lock()
        await asks()
        await until("it gave up again") { !talk.isOn }
        XCTAssertEqual(talk.turns, [])                                      // whoever it was: it's said again, or not
        XCTAssertNotNil(talk.note)
    }

    func testWhatWaitsForUnlocking() async {
        await on()
        lock()
        await asks()
        TalkingMac.does["POST /held"] = { asked in .answers(200, Data(#"{"words": "\#(asked.said["forget"] as? Bool == true ? "" : "send the tent list")"}"#.utf8)) }
        await answered([["unlock": true], ["done": "answered"]])
        await until("the card says so") { made.states.last?.phase == .unlock }
        XCTAssertNil(hands.held)
        XCTAssertEqual(TalkingMac.all("POST /held").count, 0)
        unlocked = true
        hands.cameBack()
        await until("it's shown") { hands.held == "send the tent list" }
        await until("the card's as it was") { made.states.last?.phase == .listening }
        TalkingMac.does["POST /say"] = { _ in .begins([]) }
        talk.draft = "half a thought"
        hands.sendHeld()
        await until("it's sent") { TalkingMac.all("POST /say").last?.said["text"] as? String == "send the tent list" }
        await until("and forgotten") { TalkingMac.all("POST /held").last?.said["forget"] as? Bool == true }
        XCTAssertEqual(talk.draft, "half a thought")
        XCTAssertNil(hands.held)
    }

    func testCancellingWhatWaited() async {
        TalkingMac.does["POST /held"] = { _ in .answers(200, Data(#"{"words": "send the tent list"}"#.utf8)) }
        hands.cameBack()
        await until("it's shown") { hands.held != nil }
        hands.dropHeld()
        XCTAssertNil(hands.held)
        await until("the Mac forgets it") { TalkingMac.all("POST /held").last?.said["forget"] as? Bool == true }
        XCTAssertEqual(TalkingMac.all("POST /say").count, 0)
    }

    // MARK: "stop listening", and questions

    func testStopListening() async {
        await on()
        await asks()
        await until("it's asked") { said.count == 1 }
        TalkingMac.more("POST /talk", [Sent.j(["hands_free": "off"])])
        await until("it's off") { hands.state == .off }
        XCTAssertNil(room.ear)
    }

    func testPauseListening() async {
        await on()
        await asks()
        await until("it's asked") { said.count == 1 }
        TalkingMac.more("POST /talk", [Sent.j(["hands_free": "paused"])])
        await until("it's paused") { hands.state == .paused && made.states.last?.phase == .paused }
        XCTAssertNil(room.ear)
        await hands.resume()
        XCTAssertEqual(hands.state, .waiting)
        XCTAssertNotNil(room.ear)
        lock()
        await asks()
        await until("it's asked") { said.count == 2 }
    }

    func testAYesWithoutTheName() async {
        await on()
        await asks()
        await until("it's asked") { said.count == 1 }
        TalkingMac.more("POST /talk", [Sent.j(["said": "Shall I send it?", "n": 1]),
                                       Sent.j(["ask": ["id": "q1", "text": "Send the list?", "seconds": 300], "n": 2])])
        await until("it asks") { talk.asking != nil }
        TalkingMac.does["POST /talk"] = { _ in .answers(200, Data(#"{"ok": true, "heard": "yes"}"#.utf8)) }
        hears(1.5)
        XCTAssertEqual(hands.state, .following)
        hears(0.5, talking: true)
        hears(3.2)
        await until("it's answered") { said.count == 2 }
        XCTAssertEqual([said[1].query["answers"], said[1].query["from"], said[1].query["locked"]], ["q1", "follow", "0"])
        await until("the question's gone") { talk.asking == nil }
    }

    func testAQuestionDoesntListenForever() async {
        ours["follow_up_s"] = 0
        await me()
        await on()
        await asks()
        await until("it's asked") { said.count == 1 }
        TalkingMac.more("POST /talk", [Sent.j(["ask": ["id": "q1", "text": "Send it?", "seconds": 300], "n": 2])])
        await until("it asks") { talk.asking != nil }
        hears(1.5)
        XCTAssertEqual(hands.state, .following)
        hears(16)
        XCTAssertEqual(hands.state, .answering)
        hears(2, talking: true)
        XCTAssertEqual(hands.state, .answering)
    }
}
