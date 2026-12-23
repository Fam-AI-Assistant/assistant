// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import AVFoundation
import XCTest
@testable import AssistantApp

/// An answer's pieces, as the Mac puts them (assistant/phone_replies.py).
enum Sent {
    static func j(_ what: [String: Any]) -> Data { one("J", try! JSONSerialization.data(withJSONObject: what)) }
    /// Sound of nothing at all: these tests run on somebody's Mac.
    static func s(_ bytes: Int) -> Data { one("S", Data(count: bytes)) }
    static let still = one(".", Data())

    static func one(_ kind: Character, _ what: Data) -> Data {
        var n = UInt32(what.count).bigEndian
        return Data([kind.asciiValue!]) + withUnsafeBytes(of: &n) { Data($0) } + what
    }

    static func read(_ all: Data) throws -> [Frame] {
        var reader = FrameReader()
        return try all.compactMap { try reader.take($0) }
    }
}

@MainActor
final class StreamingAudioTests: XCTestCase {
    func testEachPieceIsReadForWhatItIs() throws {
        let ask: [String: Any] = ["id": "0a1b2c3d", "text": "Can I turn on the lamp?", "seconds": 300]
        let all = [Sent.j(["heard": "hello"]), Sent.still, Sent.j(["said": "Hi.", "n": 1]), Sent.j(["sound": 1, "rate": 24000]), Sent.s(4),
                   Sent.s(0), Sent.j(["silent": 1]), Sent.j(["ask": ask, "n": 2]), Sent.j(["settled": "0a1b2c3d"]), Sent.j(["muted": true]),
                   Sent.j(["something": "new"]), Sent.j(["done": "answered"])].reduce(Data(), +)
        XCTAssertEqual(try Sent.read(all), [
            .heard("hello"), .still, .said("Hi."), .sound(rate: 24000), .pcm(Data(count: 4)), .pcm(Data()), .silent,
            .ask(Question(id: "0a1b2c3d", text: "Can I turn on the lamp?", seconds: 300)), .settled("0a1b2c3d"), .muted(true), .unknown,
            .done(.answered)])
        XCTAssertEqual(try Sent.read(Sent.j(["done": "a new way"])), [.done(.trouble)])
        XCTAssertEqual(try Sent.read(Sent.j(["sound": 1, "rate": 0])), [.unknown])
    }

    func testWhatIsntAnAnswerIsntReadAsOne() {
        for bad in [Data("<html>".utf8), Data([0x53, 0x7F, 0, 0, 0]), Sent.one("S", Data(count: 3)), Sent.one("J", Data("[1]".utf8))] {
            XCTAssertThrowsError(try Sent.read(bad))
        }
    }

    func testAnotherVoicesRateIsChangedToTheFirst() {
        let clip = SoundClip()
        clip.add(Data(count: 100))                                          // before anybody said how fast
        XCTAssertEqual(clip.pcm.count, 0)
        clip.rate(24_000)
        clip.add(Data(count: 48_000))
        clip.rate(48_000)
        for _ in 0..<10 { clip.add(Data(count: 9_600)) }
        clip.rate(24_000)
        clip.add(Data(count: 48_000))
        XCTAssertEqual(clip.seconds, 3, accuracy: 0.001)
        clip.end()
        clip.add(Data(count: 48_000))
        XCTAssertEqual(clip.seconds, 3, accuracy: 0.001)

        var slower = RateChange(from: 16_000, to: 24_000)
        let ramp = (0..<1600).map { Int16($0 * 10) }
        let out = slower.change(Array(ramp[..<700])) + slower.change([]) + slower.change(Array(ramp[700...]))
        XCTAssertEqual(out.count, 2399, accuracy: 2)
        for (i, v) in out.enumerated() { XCTAssertEqual(Double(v), Double(i) * 10 * 2 / 3, accuracy: 1.01) }
    }

    func testWhatsSaidIsMadeWhatTheMacWants() throws {
        for (rate, channels) in [(48_000.0, 2), (44_100, 1), (16_000, 1), (8_000, 1)] {
            let format = try XCTUnwrap(AVAudioFormat(standardFormatWithSampleRate: rate, channels: AVAudioChannelCount(channels)))
            let change = ToClip(), heard = ClipBuffer()
            for _ in 0..<20 {
                let buffer = try XCTUnwrap(AVAudioPCMBuffer(pcmFormat: format, frameCapacity: AVAudioFrameCount(rate / 10)))
                buffer.frameLength = buffer.frameCapacity
                for c in 0..<channels { for i in 0..<Int(buffer.frameLength) { buffer.floatChannelData![c][i] = i % 40 < 20 ? 0.1 : -0.1 } }
                heard.add(change.change(buffer))
            }
            let clip = heard.now.clip
            XCTAssertEqual(clip.seconds, 2, accuracy: 0.05, "\(rate)")
            XCTAssertEqual(clip.spoken, 2, accuracy: 0.1, "\(rate)")
            XCTAssertEqual(clip.pcm.count % 2, 0)
        }
        let quiet = ClipBuffer()
        quiet.add([Int16](repeating: 20, count: 16_000))
        XCTAssertEqual(quiet.now.clip.seconds, 1)
        XCTAssertEqual(quiet.now.clip.spoken, 0)
    }

    func testTheTalkButton() {
        var press = TalkPress()
        let t = Date()
        XCTAssertEqual(press.down(listening: false, now: t), .open)                              // held
        XCTAssertEqual(press.up(now: t + 2), .send)
        XCTAssertEqual(press.down(listening: false, now: t), .open)                              // tapped, and tapped again
        XCTAssertEqual(press.up(now: t + 0.2), .nothing)
        XCTAssertEqual(press.down(listening: true, now: t + 5), .nothing)
        XCTAssertEqual(press.up(now: t + 5.1), .send)
        XCTAssertEqual(press.down(listening: false, now: t), .open)                              // iOS took it away: still listening
        XCTAssertEqual(press.down(listening: true, now: t + 9), .nothing)
        XCTAssertEqual(press.up(now: t + 9.1), .send)
    }
}
