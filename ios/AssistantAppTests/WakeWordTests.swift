// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import XCTest
@testable import AssistantApp

/// Says what the test tells it to, a piece at a time.
final class MadeUpListener: WakeListening {
    struct Broken: Error {}
    var says: [Float?] = []
    var heard = 0
    var resets = 0

    func hear(_ chunk: [Int16]) throws -> Float {
        heard += 1
        guard !says.isEmpty else { return 0 }
        guard let next = says.removeFirst() else { throw Broken() }
        return next
    }
    func reset() { resets += 1 }
}

final class WakeWordTests: XCTestCase {
    // MARK: whether it was the name: the same pairs as tests/test_wake_name.py

    private struct Pairs: Decodable { let yes, no: [String] }

    private func pairs() throws -> [String: Pairs] {
        let at = try XCTUnwrap(Bundle(for: WakeWordTests.self).url(forResource: "wake-names", withExtension: "json"))
        return try JSONDecoder().decode([String: Pairs].self, from: Data(contentsOf: at))
    }

    func testTheSameNamesAsAtTheMac() throws {
        for (name, it) in try pairs() {
            for said in it.yes {
                XCTAssertTrue(WakeName.close(said, name), "\(said) is \(name)")
                XCTAssertFalse(WakeName.another(said, name), "\(said) is \(name)")
            }
            for said in it.no { XCTAssertFalse(WakeName.close(said, name), "\(said) isn't \(name)") }
        }
        XCTAssertFalse(WakeName.close("anything", ""))
        XCTAssertTrue(WakeName.close("Hey Zoe", "Zo\u{EB}"))
        XCTAssertTrue(WakeName.close("hey oneil", "O'Neil"))
        XCTAssertTrue(WakeName.close("hey o\u{2019}neil", "O'Neil"))
        XCTAssertFalse(WakeName.another("hey you", ""))
    }

    func testBothTogether() {
        let table: [(Float, String?, Bool)] = [
            (0.31, "Hey Myrtle", true), (0.29, "Hey Myrtle", false), (0.61, "", true), (0.59, "", false), (0.61, "It is impossible", true),
            (0.61, "Hey Google", true), (0.99, "Hey Martha", false), (0.99, "Hey Merle", false), (0.99, "a marvel", false),
            (0.99, "Martha said so", true), (0.79, nil, false), (0.81, nil, true)]
        for (how, heard, wakes) in table { XCTAssertEqual(WakeName.wakes(how, heard, "Myrtle"), wakes, "\(how) \(heard ?? "nobody")") }
        XCTAssertEqual(["Hey Murtle", "Hey Martha", "Good morning", nil].map { WakeName.check($0, "Myrtle") }, ["name", "like it", "other", "none"])
    }

    // MARK: the ear

    private var fired: [WakeEar.Fired] = []
    private var broke = 0

    private func ear(_ says: [Float?]) -> (WakeEar, MadeUpListener) {
        let l = MadeUpListener()
        l.says = says
        return (WakeEar(l, fired: { [unowned self] in fired.append($0) }, broke: { [unowned self] in broke += 1 }), l)
    }

    /// Pieces of 80 thousandths of a second, each with its own number for its samples.
    private func add(_ ear: WakeEar, _ pieces: Int, from: Int = 0) {
        for n in 0..<pieces { ear.add([Int16](repeating: Int16(from + n + 1), count: WakeEar.chunk)) }
        ear.settle()
        RunLoop.main.run(until: Date().addingTimeInterval(0.02))
    }

    func testItFiresAMomentLaterAtTheSurestItGot() {
        let (e, _) = ear([0.1, 0.35, 0.5, 0.9, 0.4, 0.2])
        e.listen(true)
        add(e, 4)
        XCTAssertTrue(fired.isEmpty)
        add(e, 2, from: 4)
        XCTAssertEqual(fired.map(\.sure), [0.9])
        XCTAssertEqual(fired.first?.sound.count, 5 * WakeEar.chunk)       // all there was by then
        XCTAssertEqual(fired.first?.from, 0)
    }

    func testTheSecondCheckHearsTwoSeconds() {
        let (e, _) = ear([Float?](repeating: 0, count: 40) + [0.7, 0.7, 0.7, 0.7])
        e.listen(true)
        add(e, 44)
        XCTAssertEqual(fired.first?.sound.count, WakeEar.checks)
        XCTAssertEqual(fired.first?.sound.last, 44)
        XCTAssertEqual(fired.first?.from, 41 * WakeEar.chunk - WakeEar.phrase)
    }

    func testNotAgainInTheSameBreathUnlessItsSurer() {
        let (e, _) = ear([0.4, 0.4, 0.4, 0.4, 0.45, 0.45, 0.7, 0.6, 0.6, 0.6, 0.1, 0.4, 0.4, 0.4, 0.4])
        e.listen(true)
        add(e, 15)
        XCTAssertEqual(fired.map(\.sure), [0.4, 0.7, 0.4])
    }

    func testNothingCountsWhileItIsntAskedTo() {
        let (e, l) = ear([Float?](repeating: 0.9, count: 6) + [0, 0.9, 0.9, 0.9, 0.9])
        add(e, 6)
        XCTAssertTrue(fired.isEmpty)
        XCTAssertEqual(l.heard, 6)                                        // but it's never cold
        e.listen(true)
        add(e, 5)
        XCTAssertEqual(fired.count, 1)
    }

    func testOnlyAFewSecondsAreHeld() {
        let (e, _) = ear([])
        add(e, 200)
        XCTAssertEqual(e.end, 200 * WakeEar.chunk)
        e.keep(from: 0)                                                   // gone by now
        XCTAssertLessThanOrEqual(e.kept().count, WakeEar.holds + 5 * WakeEar.chunk)
        e.keep(from: 199 * WakeEar.chunk)
        add(e, 100, from: 200)
        XCTAssertEqual(e.kept().count, 101 * WakeEar.chunk)               // all of it, however long
        XCTAssertEqual(e.kept().first, 200)
        e.letGo()
        XCTAssertEqual(e.kept(), [])
    }

    func testTheMicrophoneOpenedAgainStartsAfresh() {
        let (e, l) = ear([])
        add(e, 10)
        e.reopened()
        add(e, 1)
        XCTAssertEqual(l.resets, 1)
        XCTAssertEqual(e.end, 11 * WakeEar.chunk)
        e.keep(from: 0)
        XCTAssertEqual(e.kept().count, WakeEar.chunk)
    }

    func testAListenerThatBreaksSaysSoOnce() {
        let (e, _) = ear([0, nil, 0.9])
        e.listen(true)
        add(e, 5)
        XCTAssertEqual(broke, 1)
        XCTAssertTrue(fired.isEmpty)
    }

    #if canImport(onnxruntime)
    /// In a build with a listener in it (tools/release_app.sh, or by hand). WAKE_SAID: a file of somebody saying the
    /// name, WAKE_NOT: of something else. Both 16,000 samples a second, 16 bits, no header.
    func testTheRealListener() throws {
        let l = try OnnxListener(try XCTUnwrap(WakeFile.model))
        XCTAssertNotNil(WakeFile.own)
        func most(_ pcm: [Int16]) throws -> Float {
            l.reset()
            let padded = [Int16](repeating: 0, count: 16_000) + pcm + [Int16](repeating: 0, count: 16_000)
            return try stride(from: 0, to: padded.count - WakeEar.chunk, by: WakeEar.chunk).map { try l.hear(Array(padded[$0..<$0 + WakeEar.chunk])) }.max() ?? 0
        }
        XCTAssertLessThan(try most([Int16](repeating: 0, count: 32_000)), 0.1)
        for (key, wakes) in [("WAKE_SAID", true), ("WAKE_NOT", false)] {
            guard let at = ProcessInfo.processInfo.environment[key] else { continue }
            let pcm = try Data(contentsOf: URL(fileURLWithPath: at)).withUnsafeBytes { Array($0.bindMemory(to: Int16.self)) }
            let how = try most(pcm), again = try most(pcm)
            print("LISTENER", key, how)
            XCTAssertEqual(how, again, accuracy: 0.0001)                  // it forgot the first time
            XCTAssertEqual(how >= WakeName.loose, wakes, "\(key) \(how)")
        }
    }
    #endif
}
