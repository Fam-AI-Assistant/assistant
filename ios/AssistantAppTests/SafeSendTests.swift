// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import XCTest
@testable import AssistantApp

@MainActor
final class SafeSendTests: XCTestCase {
    private enum Does {
        case frames([Frame], drops: Bool)
        case fails(DoorError)
    }

    /// What was asked of the Mac, in order: "post", or "from N".
    private var asked: [String] = []
    private var got: [Frame] = []
    private var clock = Date()
    private var newest = true

    private let hi: [Frame] = [.heard("hello"), .said("Hi."), .said("There."), .done(.answered)]

    private func run(_ script: [Does], posted: Bool = false, said: TimeInterval = 0, then after: Does = .fails(.noAnswer)) async -> SafeSend.Over {
        var script = script
        (asked, got) = ([], [])
        func next(_ what: String, _ each: SafeSend.Each) throws {
            asked.append(what)
            switch script.isEmpty ? after : script.removeFirst() {
            case .fails(let e): throw e
            case .frames(let frames, let drops):
                frames.forEach(each)
                if drops { throw DoorError.noAnswer }
            }
        }
        let safe = SafeSend(post: { try next("post", $0) }, rest: { try next("from \($0)", $1) }, isNewest: { self.newest },
                            now: { self.clock }, sleep: { self.clock += $0 })
        return await safe.run(said: clock - said, posted: posted) { self.got.append($0) }
    }

    func testItGoesOnceWhenNothingIsWrong() async {
        let how = await run([.frames(hi, drops: false)])
        XCTAssertEqual(how, .ended(.answered))
        XCTAssertEqual(asked, ["post"])
        XCTAssertEqual(got, hi)
    }

    func testAnAnswerThatBreaksOffGoesOnWhereItWas() async {
        let how = await run([.frames([hi[0], .still, hi[1]], drops: true), .fails(.noAnswer), .frames(Array(hi[2...]), drops: false)])
        XCTAssertEqual(how, .ended(.answered))
        XCTAssertEqual(asked, ["post", "from 2", "from 2"])                  // a "still here" isn't counted
        XCTAssertEqual(got, hi)
    }

    func testOneThatNeverGotThereIsSentAgain() async {
        let how = await run([.fails(.noAnswer), .fails(.notHere), .frames(hi, drops: false)])
        XCTAssertEqual(how, .ended(.answered))
        XCTAssertEqual(asked, ["post", "from 0", "post"])
        XCTAssertEqual(got, hi)
    }

    func testSentFromTheStartAgainNothingIsSaidTwice() async {
        let how = await run([.fails(.went(wrong: 503)), .frames([hi[0], hi[1]], drops: true), .frames(Array(hi[2...]), drops: false)])
        XCTAssertEqual(how, .ended(.answered))
        XCTAssertEqual(asked, ["post", "post", "from 2"])
        XCTAssertEqual(got, hi)
    }

    func testAnOldOneIsNeverSentByItself() async {
        newest = false
        var how = await run([.fails(.noAnswer), .fails(.notHere)])
        XCTAssertEqual(how, .notSent(nil))
        XCTAssertEqual(asked, ["post", "from 0"])
        newest = true
        how = await run([.fails(.notHere)], posted: true, said: 3600)        // from before the app was closed
        XCTAssertEqual(how, .notSent(nil))
        XCTAssertEqual(asked, ["from 0"])
        how = await run([.frames(hi, drops: false)], posted: true, said: 3600)
        XCTAssertEqual(how, .ended(.answered))
        XCTAssertEqual(got, hi)
    }

    func testOneThatCameToNothingIsntSentAgain() async {
        let how = await run([.frames([.heard("")], drops: true), .fails(.notHere)])
        XCTAssertEqual(how, .ended(.nothing))
        XCTAssertEqual(asked, ["post", "from 1"])
    }

    func testItGivesUpInTheEndAndSaysHowFarItGot() async {
        let began = clock
        var how = await run([])
        XCTAssertEqual(how, .notSent(.noAnswer))
        XCTAssertEqual(clock.timeIntervalSince(began), SafeSend.patience, accuracy: 20)
        how = await run([.frames([hi[0]], drops: true)])
        XCTAssertEqual(how, .lostTouch)
        XCTAssertFalse(asked.dropFirst().contains("post"))
    }

    func testARefusalIsntTriedAgain() async {
        for why in [DoorError.notPaired, .anotherLogin, .clock, .trouble, .went(wrong: 413), .went(wrong: 400)] {
            let how = await run([.fails(why)])
            XCTAssertEqual(how, .refused(why))
            XCTAssertEqual(asked, ["post"])
        }
    }

    func testWhatsWaitingIsStillThereNextTime() throws {
        let f = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: f) }
        let store = PendingStore(file: f), now = Date()
        store.put(Pending(id: "a", at: now, words: "hello"))
        store.put(Pending(id: "b", at: now, seconds: 4, spoken: 3, sound: true, why: .cutOff))
        store.put(Pending(id: "old", at: now - 4 * 86_400, words: "long ago"))
        store.put(Pending(id: "a", at: now, words: "hello there"))
        let again = PendingStore(file: f)
        XCTAssertEqual(again.all.map(\.id), ["a", "b"])
        XCTAssertEqual(again["a"]?.words, "hello there")
        XCTAssertEqual(again["b"]?.why, .cutOff)
        again.drop("a")
        XCTAssertEqual(PendingStore(file: f).all.map(\.id), ["b"])
    }

    func testRecordingsNobodyWantsAnyMoreGo() throws {
        let f = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: f, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: f) }
        let kept = KeptSpeech(folder: f)
        XCTAssertTrue(kept.save(Data([1, 2]), "a"))
        XCTAssertTrue(kept.save(Data([3, 4]), "b"))
        kept.tidy(keeping: ["b"])
        XCTAssertNil(kept.read("a"))
        XCTAssertEqual(kept.read("b"), Data([3, 4]))
        kept.drop("b")
        XCTAssertNil(kept.read("b"))
        XCTAssertFalse(KeptSpeech(folder: nil).save(Data([1, 2]), "a"))
    }
}
