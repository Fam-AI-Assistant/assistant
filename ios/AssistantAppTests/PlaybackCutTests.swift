// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import XCTest
@testable import AssistantApp

/// The sound stops when it should, and only then.
@MainActor
final class PlaybackCutTests: TalkCase {
    private func hearing(_ id: String = "a") {
        player.clip(id).rate(24_000)
        player.clip(id).add(Data(count: 48_000))
        XCTAssertTrue(player.play(id))
    }

    func testACallPausesItAndItGoesOn() {
        hearing()
        events.send(.taken)
        XCTAssertEqual(player.state, .paused)
        events.send(.givenBack(goOn: true))
        XCTAssertEqual(player.state, .playing)
        XCTAssertEqual(sounds[0].did, ["start", "pause", "resume"])
        events.send(.taken)
        events.send(.givenBack(goOn: false))
        XCTAssertEqual(player.state, .idle)
        events.send(.givenBack(goOn: true))
        XCTAssertEqual(player.state, .idle)
    }

    func testHeadphonesComingOutEndIt() {
        hearing()
        events.send(.headphonesGone)
        XCTAssertEqual(player.state, .idle)
        XCTAssertNil(player.message)
        XCTAssertEqual(sounds[0].did.last, "stop")
    }

    func testANewSoundSystemStartsItAgain() {
        events.send(.reset)
        hearing()
        events.send(.reset)
        XCTAssertEqual(sounds[0].did, ["start", "restart"])
        XCTAssertEqual(player.state, .playing)
    }

    func testOnlyTheOneThatsOnCanEndIt() {
        hearing("a")
        let first = sounds[0].onEnd
        hearing("b")
        first?(true)
        XCTAssertEqual(player.message, "b")
        sounds[1].onEnd?(true)
        XCTAssertEqual(player.state, .idle)
    }

    func testTalkingOrTypingEndsIt() async {
        hearing()
        talk.openMic()
        XCTAssertEqual(player.state, .idle)
        await until("the microphone opens") { talk.mic == .open }
        talk.dropMic()
        XCTAssertFalse(mic.isOpen)
        hearing()
        type("something else")
        XCTAssertEqual(player.state, .idle)
    }

    func testStoppingTellsTheMac() async {
        TalkingMac.does["POST /say"] = { _ in .begins([Sent.j(["heard": "a long one"])]) }
        TalkingMac.does["POST /stop"] = { _ in
            TalkingMac.more("POST /say", [Sent.j(["done": "stopped"])], ends: true)
            return .answers(200, Data(#"{"ok": true}"#.utf8))
        }
        type("a long one")
        await until("it's on") { talk.turns.first?.state == .working }
        talk.stop()
        await until("it's over") { !talk.isOn }
        XCTAssertEqual(TalkingMac.all("POST /stop").map { $0.said["id"] as? String }, [talk.newest])
    }

    func testStoppingSticksWithTheMacOutOfReach() async {
        TalkingMac.does["POST /talk"] = { _ in .begins([Sent.j(["heard": "a long one"])]) }
        TalkingMac.does["POST /stop"] = { _ in .drops([]) }
        talk.cameBack()
        await speak()
        await until("it's on") { talk.turns.first?.state == .working }
        let id = talk.newest
        talk.stop()
        await until("it's over here") { !talk.isOn && !talk.isBusy }
        TalkingMac.more("POST /talk", [Sent.j(["sound": 1, "rate": 24000]), Sent.s(9600)])
        TalkingMac.does["POST /stop"] = { _ in .answers(200, Data(#"{"ok": true}"#.utf8)) }
        talk.wentAway()
        talk.cameBack()
        await until("the Mac is told") { TalkingMac.all("POST /stop").count == 2 }
        XCTAssertEqual(TalkingMac.all("POST /stop").last?.said["id"] as? String, id)
        XCTAssertEqual(sounds.count, 0)
        XCTAssertEqual(TalkingMac.all("GET /reply").count, 0)
    }

    func testThePhonesOwnVoiceStopsWithTheHeadphonesToo() {
        talk.listen("old", nil, "Private.", at: clock)
        XCTAssertEqual(voice.said, ["Private."])
        events.send(.givenBack(goOn: true))
        XCTAssertEqual(voice.stops, 0)
        events.send(.headphonesGone)
        XCTAssertEqual(voice.stops, 1)
        XCTAssertNil(talk.reading)
    }

    func testMutedAtTheMacItsMutedHere() async {
        TalkingMac.does["POST /say"] = { _ in
            .ends([Sent.j(["heard": "mute yourself"]), Sent.j(["muted": true]), Sent.j(["said": "Muted.", "n": 1]), Sent.j(["done": "answered"])])
        }
        hearing()
        type("mute yourself")
        await until("it's muted") { !talk.wantsSound }
        await until("it's over") { !talk.isOn }
        talk.toggleSound()
        await until("the Mac is told") { TalkingMac.all("POST /say").count == 2 }
        XCTAssertEqual(TalkingMac.all("POST /say")[1].said["text"] as? String, "Unmute yourself.")
    }

    /// The real thing, with sound that's all zeros and turned down besides.
    func testARealOnePausesAndGoesOnFromThere() async throws {
        SoundStream.volume = 0
        defer { SoundStream.volume = 1 }
        let clip = SoundClip(), stream = SoundStream(clip)
        var ended: Bool?
        stream.onEnd = { ended = $0 }
        clip.rate(24_000)
        clip.add(Data(count: 48_000 * 2))
        clip.end()
        stream.start()
        await until("some of it is heard") { stream.heard > 0 }
        stream.pause()
        let at = stream.heard
        try await Task.sleep(nanoseconds: 700_000_000)
        XCTAssertEqual(stream.heard, at)
        stream.resume()
        await until("more of it is heard") { stream.heard > at }
        stream.restart()
        await until("it's over") { ended != nil }
        XCTAssertEqual(ended, true)
        XCTAssertEqual(stream.heard, clip.pcm.count)
    }
}
