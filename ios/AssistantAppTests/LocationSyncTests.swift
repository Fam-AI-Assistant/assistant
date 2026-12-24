// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import XCTest
@testable import AssistantApp

/// iOS's side of where the phone is, made up. Every spot is in the middle of an ocean.
@MainActor
final class Adrift: Whereabouts {
    var access = LocationAccess.notAsked
    var isPrecise = true
    var onFix: ((Fix) -> Void)?, onMove: (() -> Void)?, onLooked: (() -> Void)?, onAccess: (() -> Void)?
    var did: [String] = []
    var watched: [WatchedPlace] = []
    var here: Fix?

    func ask() { did.append("ask") }
    func watch(_ places: [WatchedPlace]) { did.append("watch"); watched = places }
    func look() {
        did.append("look")
        if let here { onFix?(here) }
        onLooked?()
    }
    func gps(_ on: Bool) { did.append(on ? "gps on" : "gps off") }
    func stop() { did.append("stop") }
    func says(_ now: LocationAccess) { access = now; onAccess?() }
}

/// The motion chip, made up.
@MainActor
final class Chip: MotionChip {
    var access = ChipAccess.on
    var says: Riding?
    var asked = 0, looked = 0
    private(set) var heard: ((Riding) -> Void)?

    func ask(_ answered: @escaping () -> Void) {
        asked += 1
        access = .on
        answered()
    }
    func newest() async -> Riding? { looked += 1; return says }
    func follow(_ heard: ((Riding) -> Void)?) { self.heard = heard }
}

/// A phone, and a made-up Mac with a family map.
@MainActor
class MapPhoneCase: SurfaceCase {
    var spot = Adrift(), chip = Chip()
    var power = PhonePower(battery: 64, charging: false, low: true)
    var isUp = true
    var location: LocationSync!
    var clock = Date(timeIntervalSince1970: 1_798_000_000)
    var rings: [Date?] = []
    var asked: [String] = []
    var proof = LocationSync.Proof.yes
    /// What's on this phone, however often the app is opened.
    var kept = SharingKept()
    var locked = false
    /// What the Mac says to each thing.
    var mac: [String: ([String: Any]) -> TalkingMac.Does] = [:]

    override func setUp() async throws {
        try await super.setUp()
        (spot, rings, asked, proof, kept, locked, clock) = (Adrift(), [], [], .yes, SharingKept(), false, Date(timeIntervalSince1970: 1_798_000_000))
        (chip, power, isUp) = (Chip(), PhonePower(battery: 64, charging: false, low: true), true)
        mac = ["how": { _ in MapPhoneCase.how() }]
        TalkingMac.does["POST /map"] = { [weak self] a in self?.mac[a.said["do"] as? String ?? ""]?(a.said) ?? MapPhoneCase.go }
        open()
    }

    override func tearDown() async throws {
        location.offers = nil                 // it may still be asking
        location = nil
        try await super.tearDown()
    }

    func open() {
        location = LocationSync(settings: settings, spot: spot, chip: chip,
                                store: .init(read: { [unowned self] in locked ? .cantTell : kept == SharingKept() ? .nothing : .kept(kept) }, write: { [unowned self] in kept = $0 }),
                                reminder: SharingReminder { [unowned self] in rings.append($0) }, prove: { [unowned self] in asked.append($0); return proof },
                                power: { [unowned self] in power }, now: { [unowned self] in clock }, isUp: { [unowned self] in isUp },
                                sleep: { _ in try? await Task.sleep(nanoseconds: 1_000_000) })
        location.offers = { [unowned self] in if surface.mapOffered != $0 { surface.mapOffered = $0 } }
    }

    nonisolated static let go = TalkingMac.Does.answers(200, Data(#"{"do": "go"}"#.utf8))
    nonisolated static let stop = TalkingMac.Does.answers(200, Data(#"{"do": "stop"}"#.utf8))
    nonisolated static func no(_ why: String) -> TalkingMac.Does { .answers(200, try! JSONSerialization.data(withJSONObject: ["do": "no", "why": why])) }

    nonisolated static func how(shares: Bool = false, _ more: [String: Any] = [:], kind: String = "yes") -> TalkingMac.Does {
        var all: [String: Any] = [
            "do": "go", "card": ["kind": kind, "me": "me-mark", "size": "where", "days": 0, "names": [
                ["id": "alex", "name": "Alex", "child": false, "mark": "alex-mark"], ["id": "kim", "name": "Kim", "child": false, "mark": "kim-mark"]]] as [String: Any],
            "ask": !shares, "shares": shares, "looks": shares, "other": "", "ticked": shares ? ["alex"] : [], "again": [String](), "more": false, "remind": 0, "until": 0,
            "phones": [[String: Any]](), "children": [[String: Any]](), "news": 0, "owner": "Sam", "helpline": "", "filevault": NSNull()]
        all.merge(more) { $1 }
        return .answers(200, try! JSONSerialization.data(withJSONObject: all))
    }

    func at(_ after: TimeInterval = 0) -> Fix { Fix(at: clock + after, lat: -30.5, lon: -120.25, acc: 42) }

    /// Everything said about the map, in order.
    var told: [[String: Any]] { TalkingMac.all("POST /map").map(\.said) }
    var dids: [String] { told.compactMap { $0["do"] as? String } }
    func all(_ what: String) -> [[String: Any]] { told.filter { $0["do"] as? String == what } }

    /// Sharing with Alex, from here.
    func share() async {
        mac["how"] = { _ in MapPhoneCase.how(shares: true) }
        mac["yes"] = { _ in MapPhoneCase.how(shares: true) }
        await location.refresh()
        if !location.kept.on { XCTFail("it isn't on") }
        spot.access = .always
        spot.onAccess?()
        await quiet()
    }

    /// Whatever was on its way is there.
    func quiet() async { try? await Task.sleep(nanoseconds: 80_000_000) }
}

@MainActor
final class LocationSyncTests: MapPhoneCase {
    // MARK: before a yes

    func testNothingIsAskedOrWatchedBeforeAYes() async {
        location.start()
        await location.cameBack()
        await location.woke()
        XCTAssertEqual(location.sheet, .card)
        XCTAssertEqual(spot.did, [])
        XCTAssertEqual(dids, ["how"])
        XCTAssertEqual(location.how?.ticked, [])
        location.notNow()
        await until("the Mac hears") { dids.contains("not_now") }
        XCTAssertEqual(spot.did, [])
        XCTAssertEqual(kept, SharingKept())
    }

    func testWithTheMapOffThereIsNoSignOfIt() async {
        for say in [MapPhoneCase.stop, .answers(404, Data("{}".utf8)), .answers(200, Data(#"{"do": "not_now"}"#.utf8))] {
            mac["how"] = { _ in say }
            await location.cameBack()
            XCTAssertNil(location.how)
            XCTAssertNil(location.sheet)
            XCTAssertFalse(surface.mapOffered)
            XCTAssertEqual(spot.did, [])
        }
    }

    func testTheCardWaitsWhileSomethingElseIsUp() async {
        location.isClear = { false }
        await location.cameBack()
        XCTAssertNil(location.sheet)
        location.isClear = { true }
        await location.cameBack()
        XCTAssertEqual(location.sheet, .card)
        location.sheet = nil
        await location.cameBack()
        XCTAssertNil(location.sheet)                                        // not twice while the app stays open
        location.wentAway()
        await location.cameBack()
        XCTAssertEqual(location.sheet, .card)
    }

    // MARK: the yes

    func testAYesIsSignedAsTheMacReadsItAndOnlyThenIsIOSAsked() async throws {
        await location.refresh()
        mac["yes"] = { [unowned self] _ in
            XCTAssertEqual(spot.did, [])
            return MapPhoneCase.how(shares: true)
        }
        let took = await location.agree(["alex"])
        XCTAssertTrue(took)
        XCTAssertEqual(asked.count, 1)
        let sent = try XCTUnwrap(all("yes").first), words = try XCTUnwrap(sent["said"] as? String)
        XCTAssertEqual(sent["signature"] as? String, Data([1]).base64EncodedString())
        let said = try XCTUnwrap(try JSONSerialization.jsonObject(with: Data(words.utf8)) as? [String: Any])
        XCTAssertEqual(Set(said.keys), ["kind", "me", "with", "share", "phones", "size", "days", "again", "at"])
        XCTAssertEqual(said["with"] as? [String: String], ["alex": "alex-mark"])
        XCTAssertEqual(said["me"] as? String, "me-mark")
        XCTAssertEqual(said["at"] as? Int, 1_798_000_000)
        XCTAssertEqual(said["again"] as? Bool, false)
        XCTAssertEqual(spot.did, ["watch", "ask"])
        XCTAssertTrue(kept.on)
        XCTAssertTrue(surface.mapOffered)
    }

    func testWithoutAFaceOrAPasscodeNothingIsSent() async {
        await location.refresh()
        proof = .no
        var took = await location.agree(["alex"])
        XCTAssertFalse(took)
        XCTAssertNil(location.note)
        proof = .noPasscode
        took = await location.agree(["alex"])
        XCTAssertFalse(took)
        XCTAssertTrue(location.note?.hasPrefix("Set a passcode") == true)
        XCTAssertEqual(all("yes").count, 0)
        XCTAssertEqual(spot.did, [])
    }

    func testAYesTheMacDoesntTakeChangesNothing() async {
        await location.refresh()
        mac["yes"] = { _ in MapPhoneCase.no("changed") }
        let took = await location.agree(["alex"])
        XCTAssertFalse(took)
        XCTAssertEqual(location.note, LocationSync.words("changed"))
        XCTAssertNil(kept.yes)
        XCTAssertEqual(spot.did, [])
    }

    func testAStopWhileTheYesIsOnItsWayHolds() async {
        await location.refresh()
        mac["yes"] = { [unowned self] _ in
            location.stop()
            return MapPhoneCase.how(shares: true)
        }
        let took = await location.agree(["alex"])
        XCTAssertFalse(took)
        await until("the Mac hears of the stop") { dids.contains("end") }
        XCTAssertFalse(kept.on)
        XCTAssertFalse(spot.did.contains("watch"))
    }

    func testAYesWhoseAnswerWasLostShowsTheNextTime() async {
        await location.refresh()
        mac["yes"] = { _ in .drops([]) }
        let took = await location.agree(["alex"])
        XCTAssertFalse(took)
        XCTAssertEqual(spot.did, [])
        mac["how"] = { _ in MapPhoneCase.how(shares: true) }
        await location.cameBack()
        XCTAssertTrue(kept.on)
        XCTAssertEqual(kept.yes?.with, ["alex": "alex-mark"])
        XCTAssertTrue(spot.did.contains("watch"))
    }

    func testAYesTheMacNeverGotDoesntSpoilTheMonthlyLook() async throws {
        let due = clock.timeIntervalSince1970 - 60
        await location.refresh()
        mac["yes"] = { _ in MapPhoneCase.how(shares: true) }
        _ = await location.agree(["alex"])
        // The house shares more now, and a yes to that is lost on the way.
        let card: [String: Any] = ["kind": "yes", "me": "me-mark", "size": "drives", "days": 30, "names": [["id": "alex", "name": "Alex", "child": false, "mark": "alex-mark"]]]
        mac["how"] = { _ in MapPhoneCase.how(shares: true, ["card": card, "more": true, "remind": due]) }
        await location.refresh()
        mac["yes"] = { _ in .drops([]) }
        let took = await location.agree(["alex"])
        XCTAssertFalse(took)
        XCTAssertEqual(kept.yes?.size, "drives")
        await location.refresh()
        mac["yes"] = { _ in MapPhoneCase.how(shares: true) }
        await location.lookedAtIt()
        let words = try XCTUnwrap(all("yes").last?["said"] as? String)
        let said = try XCTUnwrap(try JSONSerialization.jsonObject(with: Data(words.utf8)) as? [String: Any])
        XCTAssertEqual(said["again"] as? Bool, true)
        XCTAssertEqual(said["size"] as? String, "where")
        XCTAssertEqual(said["days"] as? Int, 0)
        XCTAssertNil(kept.before)
    }

    // MARK: saying where it is

    func testWhereItWasBeforeTheYesIsNeverSaid() async {
        await location.refresh()
        mac["yes"] = { _ in MapPhoneCase.how(shares: true) }
        spot.access = .always
        spot.here = at(-60)
        _ = await location.agree(["alex"])
        await until("it says it's there") { !all("report").isEmpty }
        for p in all("report").flatMap({ $0["points"] as? [[String: Any]] ?? [] }) { XCTAssertNil(p["lat"]) }
        clock += 30
        spot.onFix?(at())
        await until("now it does") { all("report").contains { ($0["points"] as? [[String: Any]])?.contains { $0["lat"] as? Double == -30.5 } == true } }
    }

    func testASpotGoesWithTheBatteryAndBringsThePlacesToWatch() async throws {
        mac["report"] = { _ in SurfaceCase.gives(["do": "go", "size": "where", "places": [["id": "p1", "lat": -31, "lon": -121, "radius": 150]]]) }
        await share()
        clock += 100
        spot.onFix?(at())
        await until("it's watched") { spot.watched.map(\.id) == ["p1"] }
        let p = try XCTUnwrap((all("report").last?["points"] as? [[String: Any]])?.last)
        XCTAssertEqual(p["lat"] as? Double, -30.5)
        XCTAssertEqual(p["acc"] as? Double, 42)
        XCTAssertEqual(p["precise"] as? Bool, true)
        XCTAssertEqual(p["battery"] as? Int, 64)
        XCTAssertEqual(p["low"] as? Bool, true)
        await quiet()
        XCTAssertEqual(kept.points, [])
        let n = spot.did.filter { $0 == "watch" }.count
        mac["report"] = { _ in MapPhoneCase.go }                            // the Mac can't read its places just now
        clock += 100
        spot.onFix?(at())
        await quiet()
        XCTAssertEqual(kept.places.map(\.id), ["p1"])
        XCTAssertEqual(spot.did.filter { $0 == "watch" }.count, n)
    }

    func testWithNoSignalItWaitsHereADayAndGoesInOneGo() async {
        await share()
        mac["report"] = { _ in .drops([]) }
        for _ in 0..<3 {
            clock += 600
            spot.onFix?(at())
            await quiet()
        }
        XCTAssertEqual(kept.points.filter { $0.lat != nil }.count, 3)
        clock += LocationSync.oldest - 700
        mac["report"] = { _ in MapPhoneCase.go }
        spot.onFix?(at())
        await until("they're gone") { kept.points.isEmpty }
        XCTAssertEqual((all("report").last?["points"] as? [[String: Any]])?.filter { $0["lat"] != nil }.count, 3)       // the oldest is past its day
    }

    func testAClosedAppLetInSaysItsStillThereAndNoMore() async {
        await share()
        let looks = spot.did.filter { $0 == "look" }.count
        clock += 3600
        await location.woke()
        let last = (all("report").last?["points"] as? [[String: Any]])?.last
        XCTAssertEqual(last?["at"] as? Double, clock.timeIntervalSince1970)
        XCTAssertNil(last?["lat"])
        XCTAssertEqual(spot.did.filter { $0 == "look" }.count, looks)
    }

    func testAPhoneThatCantTellWhetherItMovedDoesntSayItsStillThere() async {
        await share()
        spot.says(.whileOpen)
        await quiet()
        let reports = all("report").count
        clock += 3600
        await location.woke()
        await location.cameBack()
        await quiet()
        XCTAssertEqual(all("report").count, reports)
    }

    func testWokenInAPocketItKnowsWhatToDo() async {
        kept.on = true
        kept.places = [WatchedPlace(id: "p1", lat: -31, lon: -121, radius: 150)]
        spot.access = .always
        open()
        location.start()
        XCTAssertEqual(spot.did, ["watch"])
        XCTAssertEqual(spot.watched.map(\.id), ["p1"])
        spot.here = at()
        spot.onMove?()
        await until("it's said") { !all("report").isEmpty }
        XCTAssertTrue(dids.allSatisfy { $0 == "report" })
    }

    func testBeforeThePhoneIsUnlockedNothingKeptIsWrittenOver() async {
        kept.on = true
        spot.access = .always
        locked = true
        open()
        location.start()
        XCTAssertEqual(spot.did, [])
        spot.onFix?(at())
        await location.woke()
        XCTAssertTrue(kept.on)
        XCTAssertEqual(dids, [])
        locked = false
        await location.woke()
        XCTAssertEqual(dids, ["report"])
        XCTAssertEqual(spot.did, ["watch"])                                 // which it couldn't as it started
    }

    func testLocationSwitchedOffInIOSIsSaidOnce() async {
        await share()
        spot.says(.off)
        await until("it's said") { dids.contains("lost") }
        spot.says(.off)
        await location.woke()
        XCTAssertEqual(all("lost").count, 1)
        spot.says(.always)
        await quiet()
        spot.says(.off)
        await until("and again after it was on") { all("lost").count == 2 }
    }

    // MARK: stopping

    func testAStopWithNoSignalHoldsHereAndGoesBeforeAnythingElse() async {
        await share()
        mac["report"] = { _ in .drops([]) }
        clock += 600
        spot.onFix?(at())
        await quiet()
        XCTAssertFalse(kept.points.isEmpty)
        mac["end"] = { _ in .drops([]) }
        location.stop()
        XCTAssertEqual(spot.did.last, "stop")
        XCTAssertEqual(kept.points, [])
        XCTAssertFalse(kept.on)
        XCTAssertEqual(location.how?.shares, false)
        XCTAssertFalse(surface.mapOffered)
        XCTAssertEqual(rings.last, .some(nil))
        await quiet()
        // The app was closed meanwhile, and is opened again.
        XCTAssertEqual(kept.owes.map(\.what), ["end"])
        TalkingMac.asked = []
        mac["end"] = { _ in MapPhoneCase.stop }
        mac["how"] = { _ in MapPhoneCase.how() }
        open()
        spot.onFix?(at())
        await location.cameBack()
        XCTAssertEqual(Array(dids.prefix(2)), ["end", "how"])
        XCTAssertEqual(told.first?["forget"] as? Bool, true)
        XCTAssertFalse(dids.contains("report"))
        XCTAssertEqual(kept, SharingKept())
    }

    func testStoppingWithOnePersonGoesFirstToo() async {
        await share()
        kept.yes = nil
        mac["end"] = { _ in .drops([]) }
        location.stop(with: "alex")
        XCTAssertEqual(location.how?.ticked, [])
        await quiet()
        mac["end"] = { _ in MapPhoneCase.go }
        TalkingMac.asked = []
        clock += 600
        spot.onFix?(at())
        await until("it's said") { dids.contains("report") }
        XCTAssertEqual(dids.first, "end")
        XCTAssertEqual(told.first?["who"] as? String, "alex")
        XCTAssertTrue(kept.on)
    }

    func testAStopTheMacDoesntAnswerToIsSaidAgain() async {
        await share()
        for bad in [TalkingMac.Does.answers(503, Data("{}".utf8)), .drops([])] {
            mac["end"] = { _ in bad }
            location.stop()
            await quiet()
            XCTAssertEqual(kept.owes.count, 1)
        }
        mac["end"] = { _ in MapPhoneCase.stop }
        location.answers()
        await until("it's heard") { kept.owes.isEmpty }
    }

    func testAStopTheMacCouldntCarryOutIsStillOwed() async {
        await share()
        mac["end"] = { _ in .answers(200, Data(#"{"do": "not_now"}"#.utf8)) }
        location.stop()
        await quiet()
        XCTAssertEqual(kept.owes.map(\.what), ["end"])
        await location.refresh()                                            // the yes still stands at the Mac, and that isn't believed
        XCTAssertFalse(kept.on)
        mac["end"] = { _ in MapPhoneCase.stop }
        mac["how"] = { _ in MapPhoneCase.how() }
        location.answers()
        await until("it's heard") { kept.owes.isEmpty }
        await quiet()
        XCTAssertFalse(kept.on)
    }

    func testAStopIsSentOnceWhoeverElseIsWaitingForIt() async {
        await share()
        mac["how"] = { _ in MapPhoneCase.how() }
        location.stop()
        async let one: Void = location.refresh()
        async let other: Void = location.refresh()
        _ = await (one, other)
        await quiet()
        XCTAssertEqual(all("end").count, 1)
    }

    func testBeforeTheMacHasSaidAnythingItCanBeStopped() async {
        kept.on = true
        spot.access = .always
        mac = ["how": { _ in .drops([]) }, "end": { _ in .drops([]) }, "report": { _ in .drops([]) }]
        open()
        location.start()
        await location.cameBack()
        XCTAssertNil(location.how)
        XCTAssertTrue(location.kept.on)                                     // what the page goes by
        location.stop()
        XCTAssertFalse(kept.on)
        XCTAssertEqual(kept.points, [])
        XCTAssertEqual(kept.owes.map(\.what), ["end"])
        XCTAssertEqual(spot.did.last, "stop")
    }

    func testAnAnswerFromBeforeAStopWithSomebodyIsDropped() async {
        await share()
        mac["how"] = { [unowned self] _ in
            mac["how"] = { _ in MapPhoneCase.how(shares: true, ["ticked": [String]()]) }
            location.stop(with: "alex")
            return MapPhoneCase.how(shares: true)
        }
        await location.refresh()
        XCTAssertEqual(location.how?.ticked, [])
        await until("it's asked again once that's heard") { all("how").count >= 3 }
        await quiet()
        XCTAssertEqual(location.how?.ticked, [])
    }

    func testStoppedAtTheMacItsStoppedHere() async {
        await share()
        mac["report"] = { _ in MapPhoneCase.stop }
        clock += 600
        spot.onFix?(at())
        await until("it stops") { spot.did.last == "stop" }
        XCTAssertEqual(kept, SharingKept())
        XCTAssertNil(location.how)
    }

    func testAMacThatDoesntKnowThisPhoneIsBelievedAfterADay() async {
        await share()
        mac["report"] = { _ in .answers(401, Data("{}".utf8)) }
        clock += 600
        spot.onFix?(at())
        await quiet()
        XCTAssertTrue(kept.on)                                              // it says that too while it can't read who lives there
        clock += LocationSync.oldest + 60
        // The app's own clock for "asked again in a day" runs by itself.
        kept.refused = clock - LocationSync.oldest - 60
        open()
        settings.saw(nil)
        spot.onFix?(at())
        await until("now it is") { !kept.on }
        XCTAssertEqual(spot.did.last, "stop")
        XCTAssertEqual(kept.points, [])
    }

    func testNothingGoesToAnotherMac() async {
        await share()
        XCTAssertTrue(settings.forget())
        XCTAssertEqual(spot.did.last, "stop")
        XCTAssertEqual(kept, SharingKept())
        XCTAssertNil(location.how)
        XCTAssertNil(location.sheet)
        TalkingMac.asked = []
        spot.onFix?(at())
        await quiet()
        XCTAssertEqual(dids, [])
    }

    // MARK: the reminder

    func testTheReminderRingsThenAndOpeningThePageGoesOnAsItWas() async throws {
        let day = clock + 86_400
        await location.refresh()
        mac["yes"] = { _ in MapPhoneCase.how(shares: true, ["remind": day.timeIntervalSince1970]) }
        _ = await location.agree(["alex", "kim"])
        XCTAssertEqual(rings.last, day)
        await location.lookedAtIt()
        XCTAssertEqual(all("yes").count, 1)                                 // not before its day
        XCTAssertFalse(location.remindIsDue)
        clock = day + 60
        XCTAssertTrue(location.remindIsDue)
        mac["how"] = { _ in MapPhoneCase.how(shares: true, ["remind": day.timeIntervalSince1970]) }
        location.stop(with: "kim")
        await quiet()
        mac["yes"] = { _ in MapPhoneCase.how(shares: true, ["remind": (day + 30 * 86_400).timeIntervalSince1970]) }
        await location.lookedAtIt()
        XCTAssertEqual(asked.count, 1)                                      // no face for this one
        let words = try XCTUnwrap(all("yes").last?["said"] as? String)
        let said = try XCTUnwrap(try JSONSerialization.jsonObject(with: Data(words.utf8)) as? [String: Any])
        XCTAssertEqual(said["again"] as? Bool, true)
        XCTAssertEqual(said["with"] as? [String: String], ["alex": "alex-mark"])       // never more than they'd said
        XCTAssertFalse(location.remindIsDue)
        XCTAssertEqual(rings.last, day + 30 * 86_400)
    }

    func testWithSomebodyToAskAboutTheReminderWaits() async {
        kept.on = true
        kept.yes = SharingYes(kind: "yes", me: "me-mark", with: ["alex": "old"], share: true, phones: [], size: "where", days: 0, again: false, at: 1)
        open()
        mac["how"] = { [unowned self] _ in MapPhoneCase.how(shares: true, ["again": ["alex"], "ticked": [String](), "remind": clock.timeIntervalSince1970 - 5]) }
        await location.refresh()
        await location.lookedAtIt()
        XCTAssertEqual(all("yes").count, 0)
    }

    // MARK: a child

    func testAChildsCardIsOnlyShownAndTheyCanSayTheyreGrown() async throws {
        mac["how"] = { _ in MapPhoneCase.how(kind: "child") }
        mac["yes"] = { _ in MapPhoneCase.how(shares: true, kind: "child") }
        await location.cameBack()
        XCTAssertEqual(location.sheet, .card)
        let wrong = await location.agree(["alex"])
        XCTAssertFalse(wrong)
        let took = await location.shown()
        XCTAssertTrue(took)
        XCTAssertEqual(asked, [])                                           // nobody asks them for a yes
        let words = try XCTUnwrap(all("yes").first?["said"] as? String)
        XCTAssertTrue(words.contains(#""kind":"child""#))
        XCTAssertTrue(kept.on)
        location.grown()
        XCTAssertFalse(kept.on)
        XCTAssertNil(location.how)
        await until("it's said") { dids.last == "grown" }
    }

    // MARK: the words

    func testTheCardsWords() {
        XCTAssertEqual(SharingWords.list(["Sam", "Alex", "Kim"]), "Sam, Alex and Kim")
        XCTAssertEqual(SharingWords.list(["Sam"]), "Sam")
        XCTAssertNil(SharingWords.disk(true, owner: "Sam", mine: false))
        XCTAssertTrue(SharingWords.disk(false, owner: "Sam", mine: false)!.hasPrefix("Sam's Mac's disk isn't locked"))
        XCTAssertEqual(SharingWords.disk(nil, owner: "Sam", mine: true), "Whether your Mac's disk is locked couldn't be told.")
        XCTAssertNil(SharingWords.access(.always, precise: true))
        for (a, p) in [(LocationAccess.off, true), (.notAsked, true), (.whileOpen, true), (.always, false)] { XCTAssertNotNil(SharingWords.access(a, precise: p)) }
    }

    func testWhatsKeptIsAFileOfItsOwnAndGoneWithTheLastOfIt() throws {
        let file = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        let store = SharingKept.Store.at(file)
        guard case .nothing = store.read() else { return XCTFail("there's something") }
        var it = SharingKept()
        it.owes = [MapAsk(what: "end", forget: true)]
        store.write(it)
        guard case .kept(let back) = store.read() else { return XCTFail("it's gone") }
        XCTAssertEqual(back, it)
        store.write(SharingKept())
        XCTAssertFalse(FileManager.default.fileExists(atPath: file.path))
    }
}
