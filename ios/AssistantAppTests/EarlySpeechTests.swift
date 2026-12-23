// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import XCTest
@testable import AssistantApp

/// An answer is heard as soon as its first bit is here, by whoever asked, and
/// not by the room.
@MainActor
final class EarlySpeechTests: TalkCase {
    private let begun = [Sent.j(["heard": "hello"]), Sent.j(["said": "Hi.", "n": 1]), Sent.j(["sound": 1, "rate": 24000]), Sent.s(9600)]

    func testItsHeardBeforeTheRestIsMade() async {
        TalkingMac.does["POST /talk"] = { _ in .begins(self.begun) }
        talk.cameBack()
        await speak()
        await until("it's heard") { player.state == .playing }
        XCTAssertTrue(talk.isOn)
        XCTAssertFalse(player.clip(talk.newest).ended)
        TalkingMac.more("POST /talk", [Sent.s(9600), Sent.j(["done": "answered"])], ends: true)
        await until("it's all there") { player.clip(talk.newest).ended }
        XCTAssertEqual(player.clip(talk.newest).pcm.count, 19_200)
        XCTAssertEqual(sounds.count, 1)
        XCTAssertEqual(player.state, .playing)
    }

    /// The real thing, with sound that's all zeros and turned down besides.
    func testARealOneStartsWithAFifthOfASecond() async {
        SoundStream.volume = 0
        defer { SoundStream.volume = 1 }
        let clip = SoundClip(), stream = SoundStream(clip)
        var ended: Bool?
        stream.onEnd = { ended = $0 }
        stream.start()
        clip.rate(24_000)
        clip.add(Data(count: 4_800))
        try? await Task.sleep(nanoseconds: 400_000_000)
        XCTAssertEqual(stream.heard, 0)
        clip.add(Data(count: 9_600))
        await until("it's heard") { stream.heard == 14_400 }
        XCTAssertNil(ended)                                                 // more may come
        clip.add(Data(count: 4_800))
        clip.end()
        await until("it's over") { ended == true }
    }

    func testWithTheAppPutAwayItWaitsForThem() async {
        TalkingMac.does["POST /talk"] = { _ in .begins([]) }
        talk.cameBack()
        await speak()
        await until("it's sent") { !TalkingMac.all("POST /talk").isEmpty }
        talk.wentAway()
        TalkingMac.more("POST /talk", begun)
        await until("it's here") { talk.left != nil }
        XCTAssertEqual(sounds.count, 0)
        clock += 60
        talk.cameBack()
        XCTAssertEqual(player.message, talk.newest)
        XCTAssertNil(talk.left)
    }

    func testAskedWithHeadphonesInItsNeverForTheRoom() async {
        TalkingMac.does["POST /talk"] = { _ in .begins([]) }
        inEars = true
        talk.cameBack()
        await speak()
        await until("it's sent") { !TalkingMac.all("POST /talk").isEmpty }
        inEars = false                                                      // the earbuds are back in their case
        TalkingMac.more("POST /talk", begun)
        await until("it's left") { talk.left != nil }
        XCTAssertEqual(sounds.count, 0)
        talk.cameBack()
        XCTAssertEqual(sounds.count, 0)
    }

    func testWhetherItMayBeHeard() {
        func step(_ onScreen: Bool, talking: Bool = false, asked: Bool, now: Bool, _ waited: TimeInterval = 0) -> AnswerHold.Step {
            AnswerHold.step(onScreen: onScreen, talking: talking, askedInEars: asked, inEars: now, waited: waited)
        }
        XCTAssertEqual(step(true, asked: false, now: false), .play)
        XCTAssertEqual(step(false, asked: false, now: false), .leave)
        XCTAssertEqual(step(false, asked: true, now: true), .play)
        XCTAssertEqual(step(true, asked: true, now: false), .wait)
        XCTAssertEqual(step(true, asked: true, now: false, 3), .leave)
        XCTAssertEqual(step(true, talking: true, asked: true, now: true), .leave)
        XCTAssertTrue(EarSpeaker.wanted(onItsWay: true, inEars: true, playing: false))
        XCTAssertFalse(EarSpeaker.wanted(onItsWay: true, inEars: false, playing: false))
        XCTAssertFalse(EarSpeaker.wanted(onItsWay: false, inEars: true, playing: false))
    }

    func testMutedNothingIsPlayed() async {
        TalkingMac.does["POST /talk"] = { _ in .begins(self.begun) }
        talk.cameBack()
        talk.toggleSound()
        await speak()
        await until("it's here") { player.knows(talk.newest) }
        XCTAssertEqual(TalkingMac.all("POST /talk")[0].query["sound"], "0")
        XCTAssertEqual(sounds.count, 0)
        XCTAssertEqual(TalkingMac.all("POST /say").count, 0)                 // it was never muted at the Mac
    }
}
