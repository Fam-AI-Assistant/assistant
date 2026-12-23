// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import XCTest
@testable import AssistantApp

/// iOS's list of what's still to ring, made up. Nothing here ever makes a sound.
@MainActor
final class MadeUpRinger {
    var allowed = true
    var waiting: [String: String] = [:]
    var after: [String: TimeInterval] = [:]
    var set = 0
    var tookDown: [String] = []

    var ringer: Ringer {
        Ringer(allowed: { await MainActor.run { self.allowed } }, waiting: { await MainActor.run { self.waiting } },
               ring: { one, after in
                   await MainActor.run {
                       (self.waiting[one.key], self.after[one.key]) = (one.words, after)
                       self.set += 1
                       return true
                   }
               },
               cancel: { keys in await MainActor.run { self.waiting = self.waiting.filter { !(keys?.contains($0.key) ?? true) } } },
               take: { self.tookDown += $0 })
    }
}

@MainActor
final class FreeAlertsTests: SurfaceCase {
    private let start = 1_800_000_000.0
    private var clock = 1_800_000_000.0
    private var phone: MadeUpRinger!
    private var notices: MadeUpNotices!
    private var free: FreeAlerts!
    private var push: PushManager!
    private var saved: UserDefaults!
    private var inbox: Inbox { surface.inbox }

    override func setUp() async throws {
        try await super.setUp()
        saved = UserDefaults(suiteName: "free alerts")
        saved.removePersistentDomain(forName: "free alerts")
        (clock, phone, notices) = (start, MadeUpRinger(), MadeUpNotices())
        for what in ["POST /shown", "POST /seen", "POST /holding"] { TalkingMac.does[what] = { _ in SurfaceCase.gives(["ok": true]) } }
        push = PushManager(settings: settings, inbox: inbox, notices: notices.notices, register: {})
        open()
    }

    private func open(end: AppPapers.End? = nil) {
        free = FreeAlerts(settings: settings, inbox: inbox, ringer: phone.ringer, saved: saved, end: end,
                          now: { [unowned self] in Date(timeIntervalSince1970: clock) },
                          sleep: { s in try? await Task.sleep(nanoseconds: UInt64(min(s, 0.02) * 1e9)) })
        free.isShowing = { [push] in push!.isShowing }
    }

    private func key(_ after: Double) -> String { "0000000a-\(Int(start + after))" }
    private func reminder(_ after: Double, _ text: String = "Bins") -> [String: Any] {
        ["key": key(after), "at": Int(start + after), "title": "", "text": text, "kind": "personal", "urgent": false]
    }
    private func message(_ n: Int, _ after: Double, read: Bool = false) -> [String: Any] {
        ["id": String(format: "%012d", n), "at": start + after, "title": "Reminder", "body": "Bins", "read": read, "new": !read, "reminder": key(after)]
    }
    private func feed(_ reminders: [[String: Any]]?) throws -> BridgeClient.Feed { try feed([], reminders) }
    private func feed(_ messages: [[String: Any]], _ reminders: [[String: Any]]?) throws -> BridgeClient.Feed {
        var said: [String: Any] = ["mark": "m", "messages": messages]
        said["reminders"] = reminders
        return try JSONDecoder().decode(BridgeClient.Feed.self, from: JSONSerialization.data(withJSONObject: said))
    }
    private var holding: [[String]] { TalkingMac.all("POST /holding").compactMap { $0.said["reminders"] as? [String] } }
    private func told(_ what: String, _ of: String) -> [[String]] { TalkingMac.all(what).compactMap { $0.said[of] as? [String] } }
    private func aMoment() async throws { try await Task.sleep(nanoseconds: 100_000_000) }

    func testWhatsComingRingsHereAndTheMacIsTold() async throws {
        inbox.took(try feed([reminder(600), reminder(1200, "Stove")]))
        await until("both are held") { holding.last == [key(600), key(1200)] }
        XCTAssertEqual(phone.after[key(600)], 600)
        XCTAssertEqual(phone.waiting[key(1200)], "Reminder\nStove")
        inbox.took(try feed([reminder(600), reminder(1200, "Stove")]))
        try await aMoment()
        XCTAssertEqual([phone.set, holding.count], [2, 1])                                  // nothing changed, so nothing's said
        inbox.took(try feed([reminder(1200, "The stove")]))
        await until("one is off, one has other words") { phone.waiting == [key(1200): "Reminder\nThe stove"] }
        await until("and that's told") { holding.last == [key(1200)] }
        inbox.took(try feed(nil))                                                           // the Mac couldn't read them
        try await aMoment()
        XCTAssertEqual(phone.waiting.count, 1)
        XCTAssertFalse(free.rang(key(1200)))
    }

    func testOneWhoseTimeHasJustGoneByIsntRungAgainOrTakenOn() async throws {
        inbox.took(try feed([reminder(600)]))
        await until("it's held") { holding.last == [key(600)] }
        clock = start + 600
        phone.waiting = [:]                                                                 // it rang
        inbox.took(try feed([message(1, 600)], [reminder(600), reminder(599.5)]))
        await until("it isn't held any more") { holding.last == [] }
        XCTAssertEqual(phone.set, 1)
        XCTAssertTrue(free.rang(key(600)))
        await until("its message counts as shown") { told("POST /shown", "messages") == [["000000000001"]] }
        XCTAssertTrue(notices.up.isEmpty)
        XCTAssertEqual(inbox.unread.count, 1)                                               // until they open it
    }

    func testItsMessageMayComeBeforeItRings() async throws {
        inbox.took(try feed([reminder(600)]))
        await until("it's held") { holding.last == [key(600)] }
        clock = start + 590                                                                 // the Mac's clock is ahead
        inbox.took(try feed([message(1, 600)], [reminder(600)]))
        try await aMoment()
        XCTAssertTrue(notices.up.isEmpty)
        XCTAssertEqual(phone.waiting.count, 1)
    }

    func testOneItNeverHadIsNews() async throws {
        inbox.took(try feed([message(1, -5)], []))
        await until("it comes up") { notices.up.map(\.title) == ["Reminder"] }
    }

    func testItsRememberedOverAStart() async throws {
        inbox.took(try feed([reminder(600)]))
        await until("it's held") { !holding.isEmpty }
        clock = start + 700
        phone.waiting = [:]
        open()
        XCTAssertTrue(free.rang(key(600)))
        clock += 9 * 86_400
        inbox.took(try feed([]))
        await until("not for ever") { !free.rang(key(600)) }
    }

    func testNotAllowedNothingIsHeld() async throws {
        phone.allowed = false
        inbox.took(try feed([reminder(600)]))
        await until("the Mac hears that, and emails it") { holding.last == [] }
        XCTAssertEqual(phone.set, 0)
        phone.allowed = true
        free.woke()
        await until("allowed again") { holding.last == [key(600)] }
        phone.allowed = false
        free.woke()
        await until("and off") { holding.last == [] && phone.waiting.isEmpty }
        XCTAssertFalse(free.rang(key(600)))
    }

    func testTheMacHearsEachTimeItWakesAndWhenTheAppRunsOut() async throws {
        open(end: AppPapers.End(at: Date(timeIntervalSince1970: start + 500_000), week: true))
        phone.waiting = [key(600): "Reminder\nBins"]                                        // from before the app was closed
        free.woke()
        await until("said before anything has come") { holding == [[key(600)]] }
        free.woke()
        await until("and each time") { holding.count == 2 }
        XCTAssertEqual(TalkingMac.all("POST /holding").map { $0.said["ends"] as? Int }, [1_800_500_000, 1_800_500_000])
        XCTAssertEqual(phone.waiting.count, 1)
    }

    func testAMacThatDoesntAnswerIsToldAgain() async throws {
        TalkingMac.does["POST /holding"] = { _ in .answers(503, Data("{}".utf8)) }
        inbox.took(try feed([reminder(600)]))
        await until("it's tried again") { holding.count == 4 }
        try await aMoment()
        XCTAssertEqual(holding.count, 4)                                                    // and then waits
        TalkingMac.does["POST /holding"] = { _ in .answers(401, Data("{}".utf8)) }
        free.woke()
        await until("it doesn't know this phone") { settings.trouble == .notPaired }
        let times = holding.count
        free.woke()
        try await aMoment()
        XCTAssertEqual(holding.count, times)
    }

    func testAnotherMacsRemindersDontRing() async throws {
        inbox.took(try feed([reminder(600)]))
        await until("it's held") { !holding.isEmpty }
        XCTAssertTrue(settings.forget())
        await until("nothing rings") { phone.waiting.isEmpty }
        clock = start + 700
        XCTAssertFalse(free.rang(key(600)))
    }

    func testATapOnOneIsTheirWordAndLandsOnItsMessage() async throws {
        XCTAssertEqual(TappedPush(["reminder": key(600)]), .reminder(key(600)))
        XCTAssertNil(inbox.message(about: key(600)))
        inbox.openedReminder(key(600))
        await until("the Mac hears, with no message yet") { told("POST /seen", "reminders") == [[key(600)]] }
        inbox.took(try feed([message(1, 600)], []))
        XCTAssertEqual(inbox.message(about: key(600)), "000000000001")
        inbox.openedReminder(key(600))
        inbox.took(try feed([message(1, 600, read: true)], []))
        await until("opened, it's taken down") { phone.tookDown == [key(600)] }
    }

    func testTheCheckWithTheAppClosed() async throws {
        let news: [String: Any] = ["mark": "m", "messages": [["id": "000000000002", "at": start, "title": "The porch door", "body": "Open.", "read": false, "new": true]],
                                   "reminders": [reminder(600)]]
        TalkingMac.does["GET /feed"] = { _ in SurfaceCase.gives(news) }
        let got = await free.check()
        XCTAssertTrue(got)
        XCTAssertEqual(TalkingMac.all("GET /feed").map { $0.query["wait"] }, ["0"])
        XCTAssertEqual(notices.up.map(\.title), ["The porch door"])                         // all of it is over when it says so
        XCTAssertEqual(holding, [[key(600)]])
        XCTAssertEqual(told("POST /shown", "messages"), [["000000000002"]])
        TalkingMac.does["GET /feed"] = { _ in .drops([]) }
        let again = await free.check()
        XCTAssertFalse(again)
        XCTAssertNil(settings.trouble)                                                      // nobody's looking, so nothing's shown
        TalkingMac.does["GET /feed"] = { _ in .answers(401, Data("{}".utf8)) }
        _ = await free.check()
        let times = TalkingMac.all("GET /feed").count
        _ = await free.check()
        XCTAssertEqual(TalkingMac.all("GET /feed").count, times)                            // told once is enough
    }

    func testWhenItRunsOutIsReadFromItsPapers() throws {
        func papers(_ days: Double) throws -> Data {
            let made = Date(timeIntervalSince1970: start)
            let list = try PropertyListSerialization.data(fromPropertyList: ["CreationDate": made, "ExpirationDate": made.addingTimeInterval(days * 86_400)],
                                                          format: .xml, options: 0)
            return Data([0x30, 0x82, 0xFF]) + list + Data([0x00, 0xA0])
        }
        XCTAssertEqual(AppPapers.end(try papers(7)), .init(at: Date(timeIntervalSince1970: start + 7 * 86_400), week: true))
        XCTAssertEqual(AppPapers.end(try papers(365))?.week, false)
        for wrong in [nil, Data(), Data("<?xml".utf8), Data("</plist><?xml".utf8), Data("<?xml ></plist>".utf8)] { XCTAssertNil(AppPapers.end(wrong)) }
    }

    func testItsCheckIsTheOneIOSWasToldOf() {
        XCTAssertEqual(Bundle.main.object(forInfoDictionaryKey: "BGTaskSchedulerPermittedIdentifiers") as? [String], [FreeAlerts.checkName])
    }
}
