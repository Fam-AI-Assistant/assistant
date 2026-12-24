// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import Combine
import MapKit
import XCTest
@testable import AssistantApp

@MainActor
final class FamilyMapTests: MapPhoneCase {
    private let page: [String: Any] = [
        "do": "go", "news": 2,
        "people": [["id": "sam", "name": "Sam", "me": true, "dot": NSNull()],
                   ["id": "alex", "name": "Alex Doe", "me": false, "dot": [
                       "lat": -30.5, "lon": -120.25, "acc": 42.0, "precise": true, "at": 1000, "since": 900, "heard": 1100, "battery": 64, "charging": false, "low": NSNull(),
                       "place": "The raft", "old": false] as [String: Any]]],
        "places": [["id": "p1", "name": "The raft", "lat": -30.5, "lon": -120.25, "radius": 150, "mine": true]]]

    private func dot(place: String = "", since: Double = 0, heard: Double, old: Bool = false, acc: Double = 42, lon: Double = -120) -> MapPage.Dot {
        MapPage.Dot(lat: -30, lon: lon, acc: acc, precise: true, at: heard, since: since, heard: heard, battery: 64, charging: true, low: false, place: place, old: old)
    }

    // MARK: on the screen

    func testItsInTheMenuOnlyWhileItMayBeSeen() async {
        await location.refresh()
        XCTAssertFalse(surface.mapOffered)
        await share()
        XCTAssertTrue(surface.mapOffered)
        mac["look"] = { [page] _ in SurfaceCase.gives(page) }
        surface.cameBack()
        surface.openMap()
        await until("it's up") { surface.top?.what == "map" }
        guard case .map(let got)? = surface.top else { return XCTFail("it isn't") }
        XCTAssertEqual(got.people.map(\.name), ["Sam", "Alex Doe"])
        XCTAssertNil(got.people[0].dot)
        XCTAssertEqual(got.people[1].dot?.battery, 64)
        XCTAssertEqual(got.places.map(\.mine), [true])
        XCTAssertEqual(all("look").first?["open"] as? Bool, true)
        location.stop()
        XCTAssertNil(surface.top)                                           // gone with the stop, signal or not
        XCTAssertFalse(surface.mapOffered)
    }

    func testLeavingTheAppNothingOfItStays() async {
        await share()
        mac["look"] = { [page] _ in SurfaceCase.gives(page) }
        surface.cameBack()
        surface.openMap()
        await until("it's up") { surface.top?.what == "map" }
        surface.wentAway()
        XCTAssertEqual(surface.layers, [.map(.blank)])
        surface.cameBack()
        await until("it's asked for again") { surface.top != .map(.blank) }
        surface.wentAway()
        mac["look"] = { _ in MapPhoneCase.stop }
        surface.cameBack()
        await until("it isn't theirs any more") { surface.top == nil }
    }

    func testTheMacPutsItUpAndIsToldTheTruth() async {
        surface.cameBack()
        await until("it has looked") { !TalkingMac.all("GET /screen").isEmpty }
        let not = TalkingMac.Does.answers(200, Data(#"{"do": "not_now"}"#.utf8))
        for (id, say, how) in [("c1", SurfaceCase.gives(page), "c1 ok"), ("c2", MapPhoneCase.stop, "c2 not_here"), ("c3", not, "c3 trouble")] {
            mac["look"] = { _ in say }
            await surface.take(ScreenCommand(id: id, act: "show", what: "map", document: nil), settings.makeClient()!)
            XCTAssertEqual(said.last, how)
        }
    }

    func testTheMacIsToldThisAppHasIt() { XCTAssertTrue(Surface.can.contains("map")) }

    // MARK: the words

    func testHowFreshItIsIsAlwaysSaid() {
        let now = Date(timeIntervalSince1970: 1_798_000_000), t = now.timeIntervalSince1970
        XCTAssertEqual(DotWords.line(nil, me: false), "Not on your map")            // the same whatever the reason
        XCTAssertTrue(DotWords.line(dot(place: "The raft", since: t - 3000, heard: t - 10), me: false, now: now).hasPrefix("At The raft since "))
        XCTAssertTrue(DotWords.line(dot(since: t - 3000, heard: t - 10), me: false, now: now).hasSuffix("Heard from just now."))
        XCTAssertEqual(DotWords.line(dot(since: t - 320, heard: t - 300), me: false, now: now), "Not at a saved place. Heard from 5 minutes ago.")
        XCTAssertEqual(DotWords.line(dot(since: t - 3000, heard: t - 2400, old: true), me: false, now: now),
                       "In one spot since \(DotWords.time(t - 3000, now: now)). Last heard from 40 minutes ago, so this may be out of date.")
        XCTAssertTrue(DotWords.fresh(dot(heard: t - 90_000), now: now).contains(DotWords.time(t - 90_000, now: now)))
        XCTAssertNotEqual(DotWords.time(t - 90_000, now: now), DotWords.time(t - 90_000, now: now - 90_000))        // with the day, once it isn't today's
        XCTAssertEqual(DotWords.battery(dot(heard: t)), "Battery 64%, charging")
        XCTAssertEqual(DotWords.initials("Alex van Doe"), "AV")
    }

    func testInACarItSaysHowFastAndNoMore() {
        let now = Date(timeIntervalSince1970: 1_798_000_000), t = now.timeIntervalSince1970
        var d = dot(since: t - 10, heard: t - 10)
        (d.car, d.speed) = (true, 20)
        XCTAssertTrue(d.isDriving)
        XCTAssertEqual(DotWords.line(d, me: false, now: now), "In a car, going \(DriveWords.speed(20)). Heard from just now.")
        d.speed = nil
        XCTAssertEqual(DotWords.line(d, me: false, now: now), "In a car. Heard from just now.")
        (d.speed, d.car) = (20, false)
        XCTAssertFalse(DotWords.line(d, me: false, now: now).contains("car"))
        var old = dot(since: t - 3000, heard: t - 2400, old: true)
        old.car = true
        XCTAssertFalse(old.isDriving)
        XCTAssertFalse(DotWords.line(old, me: false, now: now).contains("In a car"))
    }

    func testWhileSomebodyIsInACarTheMapIsAskedForMoreOften() async {
        await share()
        var driving = page
        var people = page["people"] as! [[String: Any]]
        people[1]["dot"] = (people[1]["dot"] as! [String: Any]).merging(["speed": 20.5, "car": true, "line": [[-30.5, -120.25], [-30.6, -120.25]]] as [String: Any]) { $1 }
        driving["people"] = people
        mac["look"] = { _ in SurfaceCase.gives(driving) }
        surface.cameBack()
        surface.openMap()
        await until("it's up") { surface.top?.what == "map" && surface.top != .map(.blank) }
        guard case .map(let got)? = surface.top else { return XCTFail("it isn't") }
        XCTAssertEqual(got.people[1].dot?.line?.count, 2)
        XCTAssertTrue(got.people[1].dot?.isDriving == true)
        await until("sooner than a minute") { naps.contains(Surface.freshOnTheRoad) }
    }

    func testEverybodyIsInTheFirstView() {
        let two = MapPage(people: [.init(id: "a", name: "A", me: true, dot: dot(heard: 1, lon: -120)), .init(id: "b", name: "B", me: false, dot: dot(heard: 1, lon: -119)),
                                   .init(id: "c", name: "C", me: false, dot: nil)], places: [], news: 0)
        let all = DotsOnMap.all(two)
        for lon in [-120.0, -119.0] { XCTAssertTrue(all.contains(MKMapPoint(CLLocationCoordinate2D(latitude: -30, longitude: lon)))) }
        let one = DotsOnMap.all(MapPage(people: [two.people[0]], places: [], news: 0))
        XCTAssertEqual(one.width / MKMapPointsPerMeterAtLatitude(-30), 1000, accuracy: 1)
        XCTAssertEqual(DotsOnMap.all(MapPage(people: [two.people[2]], places: [], news: 0)).width, MKMapRect.world.width)
    }

    // MARK: places and alerts

    func testAddingAPlaceAndANo() async {
        await share()
        var took: MapNothing? = await location.change(MapAsk(what: "add_place", name: "The raft", lat: -30, lon: -120, radius: 150))
        XCTAssertNotNil(took)
        XCTAssertEqual(all("add_place").first?["radius"] as? Int, 150)
        mac["add_place"] = { _ in MapPhoneCase.no("same name") }
        took = await location.change(MapAsk(what: "add_place", name: "The raft", lat: -30, lon: -120, radius: 150))
        XCTAssertNil(took)
        XCTAssertEqual(location.note, "There's a place with that name already.")
    }

    func testBackWithNoMacItSaysWhyTheMapIsEmpty() async {
        await share()
        mac["look"] = { [unowned self] _ in SurfaceCase.gives(page) }
        surface.cameBack()
        surface.openMap()
        await until("it's up") { surface.top?.what == "map" && surface.top != .map(.blank) }
        surface.wentAway()
        XCTAssertEqual(surface.top, .map(.blank))
        mac["look"] = { _ in .drops([]) }
        surface.cameBack()
        surface.askAgain()
        await until("it says why") { surface.mapTrouble == DoorError.noAnswer.words }
        mac["look"] = { [unowned self] _ in SurfaceCase.gives(page) }
        surface.askAgain()
        await until("it's there again") { surface.top != .map(.blank) }
        XCTAssertNil(surface.mapTrouble)
    }

    private func alerts(_ state: String) -> TalkingMac.Does {
        SurfaceCase.gives(["do": "go", "mine": [[String: Any]](), "can": [[String: Any]](), "me": "me-mark", "news": [["id": "n1", "at": 5.0, "text": "Alex got to The raft.", "new": true]],
                           "of_me": [["id": "r1", "name": "Alex", "place": "The raft", "when": "came", "state": state, "mark": "r1-mark"]]])
    }

    func testAYesToAnAlertIsSignedAndANoIsOwed() async throws {
        await share()
        mac["alerts"] = { [unowned self] _ in alerts("waiting") }
        mac["yes_alert"] = { [unowned self] _ in alerts("on") }
        let got: MapAlerts? = await location.change(MapAsk(what: "alerts")), all = try XCTUnwrap(got)
        XCTAssertTrue(all.of_me[0].waits)
        XCTAssertEqual(all.of_me[0].do_, "get to The raft")
        proof = .no
        var now = await location.agree(to: all.of_me[0], all.me)
        XCTAssertNil(now)
        XCTAssertEqual(self.all("yes_alert").count, 0)
        proof = .yes
        now = await location.agree(to: all.of_me[0], all.me)
        XCTAssertTrue(now?.of_me[0].on == true)
        let sent = try XCTUnwrap(self.all("yes_alert").first), words = try XCTUnwrap(sent["said"] as? String)
        let said = try XCTUnwrap(try JSONSerialization.jsonObject(with: Data(words.utf8)) as? [String: Any])
        XCTAssertEqual(Set(said.keys), ["alert", "me", "at"])
        XCTAssertEqual([said["alert"] as? String, said["me"] as? String, sent["alert"] as? String], ["r1-mark", "me-mark", "r1"])
        mac["end_alert"] = { _ in .drops([]) }
        location.endAlert("r1")
        await quiet()
        XCTAssertEqual(kept.owes.map(\.what), ["end_alert"])
        await location.read(["n1"])
        XCTAssertEqual(self.all("seen").count, 0)                           // nothing overtakes it
        mac["end_alert"] = { _ in MapPhoneCase.go }
        await location.read(["n1"])
        XCTAssertEqual(self.all("seen").first?["news"] as? [String], ["n1"])
    }
}

/// Answers with where somebody is in them.
@MainActor
final class PrivateAnswerTests: TalkCase {
    private let place = "Alex is at the raft."
    private var over = 0

    private func says(_ frames: [Data]) { TalkingMac.does["POST /say"] = { _ in .ends(frames) } }
    private var answer: [Data] {
        [Sent.j(["heard": "where's Alex"]), Sent.j(["said": place, "n": 1, "private": true]), Sent.j(["sound": 1, "rate": 24000]), Sent.s(48_000), Sent.j(["done": "answered"])]
    }

    override func setUp() async throws {
        try await super.setUp()
        over = 0
        talk.wasPrivate = { [unowned self] in over += 1 }
        TalkingMac.does["GET /thread"] = { [weak self] _ in
            let id = self?.talk?.newest ?? ""
            return TalkCase.page([TalkCase.row(1, "where's Alex", me: true, id), TalkCase.row(2, "I told you where Alex is.", id)])
        }
    }

    func testTheFramesSaySo() throws {
        XCTAssertEqual(try Sent.read(Sent.j(["heard": "stop sharing", "private": true]) + Sent.j(["said": "Done.", "n": 1, "private": true])),
                       [.heardPrivately("stop sharing"), .saidPrivately("Done.")])
    }

    func testItsShownAndThenWhatTheMacKeepsIsInItsPlace() async {
        says(answer)
        var shown = false                                                   // two minutes are a moment here, so nothing looks for it: it's told
        let watching = talk.$turns.sink { [place] in if $0.last?.pieces.last?.words == place { shown = true } }
        defer { watching.cancel() }
        talk.cameBack()
        type("where's Alex")
        await until("it's there") { shown }
        await until("it's over") { over == 1 }
        await until("it goes") { talk.turns.isEmpty }                       // after its two minutes, which run fast here
        XCTAssertEqual(talk.rows.map(\.entry.text), ["where's Alex", "I told you where Alex is."])
        XCTAssertFalse(player.has(talk.newest))
        XCTAssertFalse(player.knows(talk.newest))
        // Hearing the row again never asks the Mac for what was said.
        TalkingMac.asked = []
        let row = talk.rows[1]
        talk.listen(row.id, row.entry.message, row.entry.text, at: clock)
        XCTAssertEqual(voice.said, ["I told you where Alex is."])
        XCTAssertEqual(TalkingMac.all("GET /reply").count, 0)
        talk.hush()
    }

    func testLeavingTheAppItsGoneAtOnce() async {
        TalkingMac.does["POST /say"] = { _ in .begins(Array(self.answer.dropLast())) }
        talk.cameBack()
        type("where's Alex")
        await until("it's there") { pieces.last?.last == place }
        XCTAssertEqual(talk.lastWords, place)
        talk.wentAway()
        XCTAssertFalse(pieces.joined().contains(place))
        TalkingMac.more("POST /say", [Sent.j(["done": "answered"])], ends: true)
        await until("it's over") { over == 1 }
        XCTAssertFalse(pieces.joined().contains(place))
    }

    func testAnAnswerThatBrokeOffGoesToo() async {
        says(Array(answer.dropLast()) + [Sent.j(["done": "lost"])])
        var shown = false
        let watching = talk.$turns.sink { [place] in if $0.last?.pieces.last?.words == place { shown = true } }
        defer { watching.cancel() }
        talk.cameBack()
        type("where's Alex")
        await until("it's there") { shown }
        await until("only the question is left, to send again") { pieces == [["where's Alex"]] }
    }

    func testWordsHeardPrivatelyAreNotKeptOnThePhone() async throws {
        TalkingMac.does["POST /talk"] = { _ in .begins([Sent.j(["heard": "stop sharing with Alex", "private": true]), Sent.j(["said": "Done.", "n": 1, "private": true])]) }
        talk.cameBack()
        await speak()
        await until("it's there") { pieces.last == ["stop sharing with Alex", "Done."] }
        let kept = try String(contentsOf: folder.appendingPathComponent("waiting.json"), encoding: .utf8)
        XCTAssertFalse(kept.contains("Alex"))
        TalkingMac.more("POST /talk", [Sent.j(["done": "answered"])], ends: true)
        await until("sharing is looked at again") { over == 1 }
    }

    func testSiriNeverSaysIt() async {
        let siri = SiriAsk(settings: settings, talk: talk, push: PushManager(settings: settings, inbox: Inbox(settings: settings), notices: MadeUpNotices().notices, register: {}))
        TalkingMac.does["GET /me"] = { _ in SurfaceCase.gives(["assistant": "Juniper", "person": "Sam", "name": "Sam's test phone", "menu": [:]]) }
        says(answer)
        let got = await siri.ask("where's Alex")
        XCTAssertEqual(got, .over("That's only shown in the app. Open it to see."))
    }
}
