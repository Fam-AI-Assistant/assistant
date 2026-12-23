// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import UserNotifications
import XCTest
@testable import AssistantApp

/// Notifications, with iOS made up: what's up is kept here.
@MainActor
final class MadeUpNotices {
    var up: [(about: TappedPush, title: String, text: String)] = []
    var allowed = true
    var undecided = false
    var asked = 0

    var notices: Notices {
        Notices(mayAsk: { await MainActor.run { self.undecided } },
                ask: { await MainActor.run { self.asked += 1; self.undecided = false; return self.allowed } },
                allowed: { await MainActor.run { self.allowed && !self.undecided } },
                put: { about, title, text in await MainActor.run { self.up.append((about, title, text)); return true } },
                take: { gone in self.up.removeAll { gone?.contains($0.about) ?? true } },
                there: { await MainActor.run { self.up.map(\.about) } })
    }
}

@MainActor
final class TappedPushTests: SurfaceCase {
    private var phone: MadeUpNotices!
    private var push: PushManager!
    private var registered = 0
    private var inbox: Inbox { surface.inbox }

    override func setUp() async throws {
        try await super.setUp()
        (phone, registered) = (MadeUpNotices(), 0)
        push = PushManager(settings: settings, inbox: inbox, notices: phone.notices, register: { [unowned self] in registered += 1 })
        push.isUp = { [unowned self] in surface.top?.what == "messages" }
        for what in ["POST /shown", "POST /seen", "POST /push"] { TalkingMac.does[what] = { _ in SurfaceCase.gives(["ok": true]) } }
        me()
    }

    private func me(push: Bool? = nil) {
        TalkingMac.does["GET /me"] = { _ in
            var said: [String: Any] = ["assistant": "Juniper", "person": "Sam", "name": "Sam's test phone", "menu": ["jobs": true]]
            said["push"] = push
            return SurfaceCase.gives(said)
        }
    }

    private func note(_ n: Int, _ title: String = "The kettle", read: Bool = false, new: Bool = true, alert: Bool = false, mac: Bool = false) -> [String: Any] {
        var m: [String: Any] = ["id": String(format: "%012d", n), "at": 1_800_000_000 + n, "title": title, "body": "It has boiled.", "read": read]
        if new { m["new"] = true }
        if alert { m["alert"] = true }
        if mac { m["only_at_the_mac"] = true }
        return m
    }

    private func feed(_ messages: [[String: Any]], reminders: [[String: Any]]? = []) throws -> BridgeClient.Feed {
        var said: [String: Any] = ["mark": "m", "messages": messages]
        said["reminders"] = reminders
        return try JSONDecoder().decode(BridgeClient.Feed.self, from: JSONSerialization.data(withJSONObject: said))
    }

    private func told(_ what: String) -> [[String]] { TalkingMac.all(what).compactMap { $0.said["messages"] as? [String] } }

    func testWhatANotificationIsAbout() {
        for about in [TappedPush.message("00000000000a"), .answer("7c9e6679-7425-40de-944b-e07fc1f90ae7"), .job("j1")] { XCTAssertEqual(TappedPush(about.info), about) }
        for wrong: [AnyHashable: Any] in [[:], ["message": 5], ["message": ""], ["job": "../x"], ["answer": String(repeating: "a", count: 65)], ["aps": ["alert": "hello"]]] {
            XCTAssertNil(TappedPush(wrong))
        }
        XCTAssertEqual(TappedPush.job("j1").name, "job-j1")
    }

    func testWhatsNewComesUpOnceAndTheMacIsTold() async throws {
        inbox.took(try feed([note(2, "Stoves"), note(1), note(0, "Old", new: false)]))
        await until("they're up") { phone.up.map(\.title) == ["The kettle", "Stoves"] }
        await until("it's told") { told("POST /shown") == [["000000000001", "000000000002"]] }
        inbox.took(try feed([note(2, "Stoves"), note(1), note(0, "Old", new: false)]))      // from before it heard
        inbox.took(try feed([note(2, "Stoves"), note(1, read: true), note(0, "Old", new: false)]))
        await until("one read elsewhere goes") { phone.up.map(\.title) == ["Stoves"] }
        inbox.took(try feed((3...9).map { note($0, "Tent \($0)") }.reversed()))
        await until("many are one") { phone.up.last?.title == "7 new messages" }
        XCTAssertEqual(phone.up.last?.text, "Tent 9")
        await until("all of them told") { told("POST /shown").last?.count == 7 }
        XCTAssertEqual(TalkingMac.all("POST /seen").count, 0)                               // only a tap says that
    }

    func testWhatTheMacPushedIsntPutUpAgain() async throws {
        phone.up = [(.message("000000000001"), "The kettle", "It has boiled.")]              // it came while the app was closed
        inbox.took(try feed([note(2, "Stoves"), note(1)]))
        await until("only the other goes up") { phone.up.map(\.title) == ["The kettle", "Stoves"] }
        await until("both are told") { told("POST /shown") == [["000000000001", "000000000002"]] }
        inbox.took(try feed([note(2, "Stoves", read: true), note(1, read: true)]))
        XCTAssertTrue(phone.up.isEmpty)
    }

    func testAPushWithTheAppOpenIsntSaidTwice() async throws {
        let loud: UNNotificationPresentationOptions = [.banner, .list, .sound]
        XCTAssertEqual(push.shows(.message("000000000001"), pushed: true), loud)            // it got here before the feed
        inbox.took(try feed([note(1)]))
        await until("it's up") { phone.up.count == 1 }
        XCTAssertEqual(push.shows(.message("000000000001"), pushed: true), [])
        XCTAssertEqual(push.shows(.message("000000000001"), pushed: false), loud)           // the app's own
        XCTAssertEqual(push.shows(.job("j1"), pushed: true), [])
        XCTAssertEqual(push.shows(nil, pushed: true), loud)
        push.hush = { true }
        XCTAssertEqual(push.shows(.message("000000000002"), pushed: true), [.banner, .list])
        push.isUp = { true }
        XCTAssertEqual(push.shows(.message("000000000002"), pushed: true), [])
    }

    func testNotificationsOffTheMacIsGivenNoAddress() async throws {
        func given() -> [String] { TalkingMac.all("POST /push").compactMap { $0.said["address"] as? String } }
        me(push: true)
        await settings.look()
        phone.allowed = false
        await push.cameBack()
        await until("it's told there's none") { given() == [""] }
        XCTAssertEqual(registered, 0)
        phone.allowed = true
        await push.cameBack()
        XCTAssertEqual(registered, 1)
        push.got(Data([0xAB, 0x01]))
        await until("and then the address") { given() == ["", "ab01"] }
        phone.allowed = false
        await push.cameBack()
        await until("and none again") { given() == ["", "ab01", ""] }
    }

    func testNotAllowedNothingIsSaidToHaveBeenShown() async throws {
        phone.allowed = false
        inbox.took(try feed([note(1, alert: true)]))
        try await Task.sleep(nanoseconds: 100_000_000)
        XCTAssertTrue(phone.up.isEmpty)
        XCTAssertEqual(told("POST /shown"), [])
        XCTAssertTrue(inbox.needsThem)
        let could = await push.answered("a1", .answer("Warm."))
        XCTAssertFalse(could)
        phone.allowed = true
        inbox.took(try feed([note(1, alert: true)]))
        await until("now it is") { phone.up.count == 1 }
    }

    func testOpeningOneIsTheirWordThatTheyveSeenIt() async throws {
        TalkingMac.does["POST /seen"] = { _ in .answers(503, Data("{}".utf8)) }
        inbox.took(try feed([note(2, alert: true, mac: true), note(1, alert: true)]))
        XCTAssertTrue(inbox.needsThem)
        inbox.opened(["000000000001", "unknown"])
        XCTAssertEqual(inbox.unread.map(\.id), ["000000000002"])
        await until("it's tried, and again with nothing new from the Mac") { told("POST /seen").count > 1 }
        inbox.took(try feed([note(2, alert: true, mac: true), note(1, alert: true)]))       // the Mac hasn't heard
        XCTAssertEqual(inbox.unread.count, 1)
        TalkingMac.does["POST /seen"] = { _ in SurfaceCase.gives(["ok": true]) }
        try await Task.sleep(nanoseconds: 100_000_000)
        let times = told("POST /seen").count
        try await Task.sleep(nanoseconds: 100_000_000)
        XCTAssertEqual(told("POST /seen").count, times)                                     // it got there
        XCTAssertEqual(Set(told("POST /seen")), [["000000000001"]])
        inbox.opened(["000000000002"])
        XCTAssertFalse(inbox.needsThem)
        await until("and the other") { told("POST /seen").last == ["000000000002"] }
        XCTAssertTrue(settings.forget())
        XCTAssertTrue(inbox.messages.isEmpty)
        XCTAssertFalse(inbox.loaded)
    }

    func testWhatWasLeftUpFromBeforeGoesOnceItsRead() async throws {
        phone.up = [(.message("000000000001"), "The kettle", ""), (.message("000000000002"), "Stoves", ""), (.answer("a1"), "Juniper", "")]
        inbox.took(try feed([note(2, "Stoves", new: false), note(1, read: true, new: false)]))
        XCTAssertEqual(phone.up.map(\.about), [.message("000000000002"), .answer("a1")])
        XCTAssertTrue(settings.forget())
        XCTAssertTrue(phone.up.isEmpty)                                                     // nothing of the last owner's stays
    }

    func testAnOlderListDoesntHideANewAlert() async throws {
        TalkingMac.does["GET /feed"] = { _ in .begins([]) }
        let slow = Task { try await inbox.refresh(settings.makeClient()!) }
        await until("it's asked") { !TalkingMac.all("GET /feed").isEmpty }
        inbox.took(try feed([note(1, alert: true)]))
        TalkingMac.more("GET /feed", [Data(#"{"mark": "m", "messages": [], "reminders": []}"#.utf8)], ends: true)
        _ = try await slow.value
        XCTAssertTrue(inbox.needsThem)
    }

    func testRemindersStayWhenTheMacCantReadThem() throws {
        let r: [String: Any] = ["key": "0000000a-1800000000", "at": 1_800_000_000, "title": "", "text": "Bins", "kind": "personal", "urgent": false]
        inbox.took(try feed([], reminders: [r]))
        XCTAssertEqual(inbox.coming.map(\.text), ["Bins"])
        inbox.took(try feed([], reminders: nil))
        XCTAssertEqual(inbox.coming.count, 1)
        inbox.took(try feed([], reminders: []))
        XCTAssertEqual(inbox.coming, [])
    }

    func testTheScreenOfThem() async throws {
        TalkingMac.does["GET /feed"] = { [note = note(1)] asked in
            asked.query["wait"] == "0" ? SurfaceCase.gives(["mark": "m", "messages": [note], "reminders": []]) : .begins([])
        }
        surface.openMessages(at: "000000000001")
        await until("it's up") { surface.top?.what == "messages" }
        XCTAssertEqual(inbox.at, "000000000001")
        XCTAssertTrue(inbox.messages.contains { $0.id == inbox.at })                        // it was there before anybody looked for it
        await until("up there is shown, with no notification") { told("POST /shown") == [["000000000001"]] }
        XCTAssertTrue(phone.up.isEmpty)
        surface.putAway()
        TalkingMac.does["GET /feed"] = { _ in .drops([]) }
        surface.openMessages()                                                              // no signal: what's here is still here
        await until("it's up again") { surface.top?.what == "messages" }
        surface.go(home: true)
        TalkingMac.does["GET /feed"] = { _ in SurfaceCase.gives(["mark": "m", "messages": [], "reminders": []]) }
        hands([["id": "c1", "do": "show", "what": "messages"]])
        surface.cameBack()
        await until("the assistant can put it up") { said == ["c1 ok"] }
        await until("and the Mac knows") { showing.last == "messages" }
    }

    func testOneThisPhoneRangOpensAtItsMessageOnceTheListIsHere() async throws {
        var about = note(1)
        about["reminder"] = "0000000a-1800000000"
        TalkingMac.does["GET /feed"] = { [about] asked in
            asked.query["wait"] == "0" ? SurfaceCase.gives(["mark": "m", "messages": [about], "reminders": []]) : .begins([])
        }
        XCTAssertTrue(inbox.messages.isEmpty)                                               // the app was closed when it rang
        surface.openMessages(reminder: "0000000a-1800000000")
        await until("it's up") { surface.top?.what == "messages" }
        XCTAssertEqual(inbox.at, "000000000001")
    }

    func testItAsksOnceAndOnlyAMacThatCanPushGetsAnAddress() async throws {
        phone.undecided = true
        await push.cameBack()
        XCTAssertEqual(phone.asked, 0)                                                      // the Mac hasn't answered yet
        await settings.look()
        await push.cameBack()
        await push.cameBack()
        XCTAssertEqual([phone.asked, registered], [1, 0])
        XCTAssertEqual(push.allowed, true)
        push.got(Data([0xAB, 0x01]))
        me(push: true)
        await settings.look()
        await push.cameBack()
        XCTAssertEqual(registered, 1)
        push.got(Data([0xAB, 0x01]))
        push.got(Data([0xAB, 0x01]))
        await until("the Mac has it") { TalkingMac.all("POST /push").count == 1 }
        XCTAssertEqual(TalkingMac.all("POST /push")[0].said["address"] as? String, "ab01")
        await push.cameBack()
        push.got(Data([0xAB, 0x01]))
        await until("it's said again each time the app is opened") { TalkingMac.all("POST /push").count == 2 }
        XCTAssertFalse(PushManager.isTest(nil))
        XCTAssertTrue(PushManager.isTest(Data("..<key>aps-environment</key>\n\t<string>development</string>..".utf8)))
        XCTAssertFalse(PushManager.isTest(Data("<key>aps-environment</key><string>production</string><key>get-task-allow</key>".utf8)))
    }
}
