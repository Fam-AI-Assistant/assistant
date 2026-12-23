// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import XCTest
@testable import AssistantApp

@MainActor
final class SiriAskTests: TalkCase {
    private var phone = MadeUpNotices()
    private var siri: SiriAsk { SiriAsk(settings: settings, talk: talk, push: push) }
    private var push: PushManager!

    override func setUp() async throws {
        try await super.setUp()
        phone = MadeUpNotices()
        push = PushManager(settings: settings, inbox: Inbox(settings: settings), notices: phone.notices, register: {})
        TalkingMac.does["GET /me"] = { _ in SurfaceCase.gives(["assistant": "Juniper", "person": "Sam", "name": "Sam's test phone", "menu": [:]]) }
    }

    private func says(_ frames: [[String: Any]]) { TalkingMac.does["POST /say"] = { _ in .ends(frames.map(Sent.j)) } }

    func testAQuestionAndItsAnswer() async {
        says([["heard": "how hot is it"], ["said": "Warm.", "n": 1], ["said": "And dry.", "n": 2], ["done": "answered"]])
        let got = await siri.ask("how hot is it")
        XCTAssertEqual(got, .answer("Warm. And dry."))
        XCTAssertEqual(TalkingMac.all("POST /say").map { $0.said["sound"] as? Bool }, [false])       // Siri says it, not the app
        XCTAssertTrue(phone.up.isEmpty)
    }

    func testAnAnswerThatTakesLongIsToldLater() async {
        TalkingMac.does["POST /say"] = { _ in .begins([Sent.j(["heard": "plan a trip"])]) }
        let got = await siri.ask("plan a trip")
        XCTAssertEqual(got, .over("Still working on it. You'll get a notification when it's done."))
        TalkingMac.more("POST /say", [Sent.j(["said": "It's planned.", "n": 1]), Sent.j(["done": "answered"])], ends: true)
        await until("it's told") { phone.up.count == 1 }
        XCTAssertEqual(phone.up[0].text, "Your answer's ready.")                                     // and not what it is
        XCTAssertEqual(phone.up[0].about, .answer(talk.newest))
    }

    func testWhatWasPromisedIsToldHoweverItGoes() async {
        for (frames, words) in [([Sent.j(["ask": ["id": "q1", "text": "Can I book it?", "seconds": 300], "n": 1])], "It needs a yes or no from you."),
                                ([Sent.j(["done": "trouble"])], "Open the app to see how it went.")] {
            phone.up = []
            TalkingMac.does["POST /say"] = { _ in .begins([Sent.j(["heard": "plan a trip"])]) }
            let got = await siri.ask("plan a trip")
            XCTAssertEqual(got, .over("Still working on it. You'll get a notification when it's done."))
            TalkingMac.more("POST /say", frames, ends: words.hasPrefix("Open"))
            await until("it's told: \(words)") { phone.up.map(\.text) == [words] }
            if talk.asking != nil { TalkingMac.more("POST /say", [Sent.j(["settled": "q1"]), Sent.j(["done": "answered"])], ends: true) }
            await until("it's settled") { talk.asking == nil }
        }
        phone.up = []
        TalkingMac.does["POST /say"] = { _ in .begins([Sent.j(["heard": "plan a trip"])]) }
        _ = await siri.ask("plan another")
        talk.outOfTime()                                                                             // iOS stops the app
        await until("they're told to look") { phone.up.map(\.text) == ["Open the app to see how it went."] }
    }

    func testAYesOrNoIsForTheApp() async {
        TalkingMac.does["POST /say"] = { _ in .begins([Sent.j(["ask": ["id": "q1", "text": "Can I send it?", "seconds": 300], "n": 1])]) }
        let got = await siri.ask("send it")
        XCTAssertEqual(got, .over("It needs a yes or no first: Can I send it? Open the app to answer."))
        XCTAssertNotNil(talk.asking)
        let next = await siri.ask("yes")
        XCTAssertEqual(next, .over("It asked you something first. Open the app to answer."))
        XCTAssertEqual(TalkingMac.all("POST /say").count, 1)
        XCTAssertEqual(TalkingMac.all("POST /answer").count, 0)
    }

    func testWhatCantGetThereIsntLeftBehind() async {
        TalkingMac.does["GET /me"] = { _ in .drops([]) }
        let got = await siri.ask("how hot is it")
        XCTAssertEqual(got, .over(DoorError.noAnswer.words))
        XCTAssertTrue(talk.turns.isEmpty)
        XCTAssertEqual(TalkingMac.all("POST /say").count, 0)
        TalkingMac.does["GET /me"] = { _ in SurfaceCase.gives(["assistant": "Juniper", "person": "Sam", "name": "p", "menu": [:]]) }
        says([["done": "trouble"]])
        let next = await siri.ask("how hot is it")
        XCTAssertEqual(next, .over("That didn't work out. Open the app to see it."))
        XCTAssertTrue(settings.forget())
        let off = await siri.ask("how hot is it")
        XCTAssertEqual(off, .over("This phone isn't added to your Mac yet. Open the app first."))
    }

    func testWhatSiriReadsOutAndWhatEndsIt() {
        XCTAssertEqual(SiriAsk.short(" Warm. "), "Warm.")
        XCTAssertEqual(SiriAsk.short("One is here. Two is here. Three is here.", most: 27), "One is here. Two is here. The rest is in the app.")
        XCTAssertEqual(SiriAsk.short("one two three four", most: 10), "one two\u{2026} The rest is in the app.")
        for no in ["No", "nope.", "No, thank you", "That\u{2019}s all, thanks", "never mind"] { XCTAssertTrue(SiriAsk.isNo(no), no) }
        for more in ["No, add milk", "thanks", "", "nothing works in the kitchen", "stop the timer"] { XCTAssertFalse(SiriAsk.isNo(more), more) }
    }
}
