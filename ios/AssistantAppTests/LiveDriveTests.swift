// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import CoreLocation
import MapKit
import XCTest
@testable import AssistantApp

/// GPS, and when it's on. Every drive here is in the middle of an ocean.
@MainActor
final class LiveDriveTests: MapPhoneCase {
    private static let card: [String: Any] = ["kind": "yes", "me": "me-mark", "size": "drives", "days": 7,
                                              "names": [["id": "alex", "name": "Alex", "child": false, "mark": "alex-mark"]]]
    private var size = "drives"
    private var lon = -120.25

    override func tearDown() async throws {
        await quiet()                         // or what's still on its way is heard by the next one
        try await super.tearDown()
    }

    /// A yes that said drives, in a house that shares them.
    private func shareDrives(_ access: LocationAccess = .always) async {
        power = PhonePower(battery: 64, charging: false, low: false)
        mac["how"] = { _ in MapPhoneCase.how(["card": LiveDriveTests.card]) }
        mac["yes"] = { _ in MapPhoneCase.how(shares: true, ["card": LiveDriveTests.card]) }
        mac["report"] = { [unowned self] _ in .answers(200, Data(#"{"do": "go", "places": [], "size": "\#(size)"}"#.utf8)) }
        await location.refresh()
        let took = await location.agree(["alex"])
        XCTAssertTrue(took)
        mac["how"] = mac["yes"]
        spot.here = at(1)
        clock += 2
        spot.says(access)
        await until("the Mac has said what it keeps") { !all("report").isEmpty && kept.drives != nil || size != "drives" || access != .always }
        await quiet()
    }

    /// iOS wakes the app for a move, and the chip says they're in a car.
    private func setOff() async {
        chip.says = .car
        clock += 600
        spot.here = at()
        spot.onMove?()
        await until("GPS is on") { spot.did.last == "gps on" }
        await quiet()
    }

    /// This much later, this fast, and that far along.
    private func goes(_ seconds: Double = 10, _ speed: Double? = 20) {
        clock += seconds
        lon += seconds * (speed ?? 0) / 95_000
        spot.onFix?(Fix(at: clock, lat: -30.5, lon: lon, acc: 5, speed: speed))
    }

    private var points: [[String: Any]] { all("report").flatMap { $0["points"] as? [[String: Any]] ?? [] } }
    private var gps: [String] { spot.did.filter { $0.hasPrefix("gps") } }

    // MARK: when it's on

    func testInACarGPSIsOnAndSaysHowFast() async throws {
        await shareDrives()
        XCTAssertEqual(gps, [])
        await setOff()
        XCTAssertTrue(location.driving)
        goes(10, 20.26)
        await until("it's said") { points.last?["speed"] != nil }
        XCTAssertEqual(try XCTUnwrap(points.last?["speed"] as? Double), 20.3, accuracy: 0.001)
        XCTAssertEqual(points.last?["car"] as? Bool, true)
        XCTAssertEqual(points.last?["acc"] as? Double, 5)
        let first = points.first { $0["lat"] != nil }
        XCTAssertNil(first?["speed"])                                       // nothing of the kind before
        XCTAssertNil(first?["car"])
    }

    func testOnlyWhatEveryPartOfItAllows() async {
        await shareDrives()
        await setOff()
        location.stop()
        XCTAssertEqual(gps, ["gps on", "gps off"])                          // at once, signal or not
        XCTAssertNil(chip.heard)
        let had = spot.did.count
        goes()
        XCTAssertEqual(spot.did.count, had)
        XCTAssertEqual(location.kept.points, [])
    }

    func testNoGPSForAYesThatWasOnlyToADot() async {
        chip.says = .car
        await share()                                                       // a card that says "where"
        kept.drives = true
        kept.yes = SharingYes(kind: "yes", me: "m", with: [:], share: true, phones: [], size: "where", days: 0, again: false, at: 1)
        open()
        location.start()
        await moves()
        XCTAssertEqual(gps, [])
        XCTAssertEqual(chip.looked, 0)
    }

    func testNoGPSWhileTheMacKeepsNoDrives() async {
        (size, chip.says) = ("where", .car)
        await shareDrives()
        await moves()
        XCTAssertEqual(gps, [])
        XCTAssertEqual(chip.looked, 0)
    }

    func testNoGPSWithoutAlwaysOrPreciseOrTheChip() async {
        await shareDrives()
        chip.says = .car
        for what in ["always", "precise", "chip"] {
            (spot.access, spot.isPrecise, chip.access) = (what == "always" ? .whileOpen : .always, what != "precise", what == "chip" ? .off : .on)
            await moves()
            XCTAssertEqual(gps, [], what)
        }
    }

    func testOnFootOrOnABikeOrNotSureThereIsNone() async {
        await shareDrives()
        for how: Riding? in [.foot, .bike, .still, nil] {
            chip.says = how
            await moves()
        }
        XCTAssertEqual(gps, [])
        XCTAssertGreaterThanOrEqual(chip.looked, 4 * LiveDrive.tries)       // the chip can be a while behind
    }

    private func moves() async {
        clock += 600
        spot.here = at()
        spot.onMove?()
        await quiet()
    }

    func testTheHouseStopsSharingDrivesAndSoDoesThePhone() async {
        await shareDrives()
        await setOff()
        size = "where"
        goes()
        await until("GPS is off") { gps.last == "gps off" }
        XCTAssertNil(kept.drives)
        XCTAssertFalse(location.driving)
        XCTAssertTrue(kept.on)                                              // the dot stays
    }

    func testAlwaysTakenAwayOnTheRoadEndsIt() async {
        await shareDrives()
        await setOff()
        spot.says(.whileOpen)
        XCTAssertEqual(gps.last, "gps off")
    }

    func testClosedByIOSOnTheRoadItGoesOn() async {
        await shareDrives()
        chip.says = .car
        open()
        location.start()
        await until("GPS is on") { gps == ["gps on"] }
    }

    // MARK: when it's over

    func testWalkingEndsItAfterAMinuteAndTheDotLeavesTheCar() async throws {
        await shareDrives()
        await setOff()
        goes()
        chip.heard?(.foot)
        goes(30, 1)
        XCTAssertEqual(gps, ["gps on"])
        clock += 31
        spot.here = at()
        await until("GPS is off") { gps.last == "gps off" }
        await until("one more look is in") { points.last?["lat"] != nil && points.last?["speed"] == nil }
        XCTAssertNil(points.last?["car"])
        XCTAssertNil(chip.heard)
    }

    func testAtARedLightAndInAShopItIsntTheSame() async {
        await shareDrives()
        await setOff()
        goes()
        chip.heard?(.still)
        for _ in 0..<12 { goes(10, 0) }
        XCTAssertEqual(gps, ["gps on"])                                     // two minutes of standing
        XCTAssertEqual(location.kept.points.last?.car ?? points.last?["car"] as? Bool, false)
        for _ in 0..<20 { goes(10, 0) }
        XCTAssertEqual(gps, ["gps on", "gps off"])
    }

    func testAChipThatsWrongAboutACarGoingFastIsntBelieved() async {
        await shareDrives()
        await setOff()
        chip.heard?(.still)
        for _ in 0..<60 { goes(10, 20) }
        XCTAssertEqual(gps, ["gps on"])
        chip.heard?(.bike)
        XCTAssertEqual(gps, ["gps on", "gps off"])
    }

    func testGoingNowhereForTenMinutesEndsItWhateverTheChipSays() async {
        await shareDrives()
        await setOff()
        goes()
        for _ in 0..<59 { goes(10, 0) }
        XCTAssertEqual(gps, ["gps on"])
        for _ in 0..<3 { goes(10, 0) }
        XCTAssertEqual(gps, ["gps on", "gps off"])
    }

    func testInAGarageWithNoGPSAtAllItStillEnds() async {
        await shareDrives()
        await setOff()
        clock += LiveDrive.stuck + 1
        await until("GPS is off") { gps.last == "gps off" }
    }

    // MARK: how much is said

    func testAPointEveryTenSecondsAndAReportEveryThirty() async {
        await shareDrives()
        await setOff()
        let had = all("report").count
        for _ in 0..<60 {
            goes(1)
            if Int(clock.timeIntervalSince1970) % 10 == 0 { await quiet() }
        }
        await quiet()
        XCTAssertLessThanOrEqual(all("report").count - had, 3)
        XCTAssertGreaterThanOrEqual(all("report").count - had, 2)
        let fast = points.filter { $0["speed"] != nil }.compactMap { $0["at"] as? Double } + location.kept.points.filter { $0.speed != nil }.map(\.at)
        XCTAssertGreaterThanOrEqual(fast.count, 5)
        for (a, b) in zip(fast, fast.dropFirst()) { XCTAssertGreaterThanOrEqual(b - a, LiveDrive.every) }
    }

    func testAsTheBatteryRunsDownItSaysLess() async {
        await shareDrives()
        await setOff()
        power = PhonePower(battery: 20, charging: false, low: false)
        goes()
        await quiet()
        let had = points.count + location.kept.points.count
        for _ in 0..<6 { goes(10) }
        await quiet()
        XCTAssertEqual(points.count + location.kept.points.count - had, 2)           // half a minute apart
        XCTAssertEqual(gps, ["gps on"])
        power = PhonePower(battery: 15, charging: false, low: false)
        goes()
        XCTAssertEqual(gps, ["gps on", "gps off"])
        await quiet()
        let looked = chip.looked
        await moves()
        XCTAssertEqual(gps, ["gps on", "gps off"])
        XCTAssertEqual(chip.looked, looked)
        power = PhonePower(battery: 15, charging: true, low: true)
        await moves()
        XCTAssertEqual(gps, ["gps on", "gps off", "gps on"])                // plugged in, it's as ever
    }

    func testTheStepsOfALowBattery() {
        for (battery, charging, low, saves, apart) in [(64, false, false, PhonePower.Saves.nothing, 0.0), (64, false, true, .some, 0), (21, false, false, .nothing, 0),
                                                       (20, false, false, .some, 0), (16, false, true, .some, 0), (15, false, false, .gps, 900), (10, false, false, .gps, 1200),
                                                       (5, false, false, .gps, 1800), (5, true, true, .nothing, 0)] {
            let p = PhonePower(battery: battery, charging: charging, low: low)
            XCTAssertEqual(p.saves, saves, "\(battery)")
            XCTAssertEqual(p.apart, apart, "\(battery)")
        }
        XCTAssertEqual(PhonePower(battery: nil, charging: false, low: false).saves, .nothing)
    }

    func testWithHardlyAnyLeftAMoveWaitsButAPlacesEdgeDoesnt() async {
        await shareDrives()
        power = PhonePower(battery: 9, charging: false, low: true)
        spot.here = nil
        goes(1800, nil)
        await quiet()
        let had = all("report").count
        goes(600, nil)
        await quiet()
        XCTAssertEqual(all("report").count, had)
        XCTAssertEqual(location.kept.points.count, 1)
        clock += 60
        spot.here = at()
        spot.onMove?()
        await until("it's said") { all("report").count > had }
        XCTAssertEqual(all("report")[had...].flatMap { $0["points"] as? [[String: Any]] ?? [] }.count, 2)          // and what waited, with it
    }

    func testAnHourWithNoSignalGoesInMoreThanOneReport() async {
        await shareDrives()
        await setOff()
        mac["report"] = { _ in .drops([]) }
        for _ in 0..<360 { goes(10) }
        await quiet()
        XCTAssertGreaterThanOrEqual(location.kept.points.count, 355)
        let had = all("report").count
        mac["report"] = { _ in .answers(200, Data(#"{"do": "go", "places": [], "size": "drives"}"#.utf8)) }
        goes(30)
        await until("it's all there") { location.kept.points.isEmpty }
        let sizes = all("report")[had...].map { ($0["points"] as? [Any])?.count ?? 0 }
        XCTAssertGreaterThanOrEqual(sizes.count, 2)
        XCTAssertLessThanOrEqual(sizes.max() ?? 0, LocationSync.most)
    }

    // MARK: iOS's question about motion

    func testMotionIsAskedAboutOnlyOnceItIsOfAnyUse() async {
        chip.access = .notAsked
        await location.refresh()
        XCTAssertEqual(chip.asked, 0)
        await shareDrives(.whileOpen)
        XCTAssertEqual(chip.asked, 0)
        isUp = false
        clock += 60
        spot.says(.always)
        await until("the Mac has said what it keeps") { kept.drives == true }
        XCTAssertEqual(chip.asked, 0)                                       // never from a pocket
        isUp = true
        await location.cameBack()
        XCTAssertEqual(chip.asked, 1)
        XCTAssertEqual(location.motion, .on)
    }

    func testInAHouseThatSharesOnlyDotsItsNeverAskedAbout() async {
        chip.access = .notAsked
        await share()
        await location.cameBack()
        await quiet()
        XCTAssertEqual(chip.asked, 0)
    }

    func testWhatTheChipSays() {
        XCTAssertEqual(ApplesMotion.riding(car: true, bike: false, foot: false, still: true, sure: true), .car)           // at a red light
        XCTAssertEqual(ApplesMotion.riding(car: false, bike: false, foot: true, still: false, sure: true), .foot)
        XCTAssertEqual(ApplesMotion.riding(car: false, bike: true, foot: false, still: false, sure: true), .bike)
        XCTAssertEqual(ApplesMotion.riding(car: false, bike: false, foot: false, still: true, sure: true), .still)
        XCTAssertNil(ApplesMotion.riding(car: false, bike: false, foot: false, still: false, sure: true))
        XCTAssertNil(ApplesMotion.riding(car: true, bike: false, foot: false, still: false, sure: false))
    }

    func testWhatWasKeptBeforeThereWereDrivesIsStillRead() throws {
        let was = try JSONDecoder().decode(SharingKept.self, from: JSONEncoder().encode(SharingKept()))
        XCTAssertNil(was.drives)
        let said = String(decoding: try JSONEncoder().encode(MapPoint(at: 1, battery: 5, charging: false, low: false)), as: UTF8.self)
        XCTAssertFalse(said.contains("speed") || said.contains("car\""), said)
    }

    func testACarItHasntBeenSureOfForAWhileIsntOne() {
        let now = Date(timeIntervalSince1970: 1_798_000_000)
        XCTAssertEqual(ApplesMotion.newest([(.foot, now - 4000), (.car, now - 3600)], now: now), .car)                         // it tells of changes only
        XCTAssertEqual(ApplesMotion.newest([(.car, now - 3600), (nil, now - 60)], now: now), .car)
        XCTAssertNil(ApplesMotion.newest([(.car, now - 3600), (nil, now - 3000), (nil, now - 60)], now: now))
        XCTAssertEqual(ApplesMotion.newest([(.car, now - 3600), (.foot, now - 3000), (nil, now - 2900)], now: now), .foot)
        XCTAssertNil(ApplesMotion.newest([(nil, now)], now: now))
        XCTAssertNil(ApplesMotion.newest([], now: now))
    }

    func testAYesToOnlyADotEndsWhatWasThereForDrives() async {
        chip.access = .notAsked
        await shareDrives(.whileOpen)
        await until("the Mac has said what it keeps") { kept.drives == true }
        mac["how"] = { _ in MapPhoneCase.how(shares: true) }                // the house shares only dots now
        mac["yes"] = mac["how"]
        mac["report"] = nil                                                 // and the Mac hasn't said so yet
        await location.refresh()
        spot.access = .always
        clock += 60
        let took = await location.agree(["alex"])
        XCTAssertTrue(took)
        await quiet()
        XCTAssertFalse(location.sharesDrives)
        XCTAssertEqual(chip.asked, 0)
    }

    func testAPhoneTheMacDoesntKnowAnyMoreUsesNoGPS() async {
        await shareDrives()
        await setOff()
        mac["report"] = { _ in .answers(401, Data(#"{"error": "not paired"}"#.utf8)) }
        goes(30)
        await until("GPS is off") { gps.last == "gps off" }
        XCTAssertNotNil(location.kept.refused)
        await moves()
        XCTAssertEqual(gps, ["gps on", "gps off"])
    }

    /// The last look of a drive is asked for by a fix from GPS, which isn't what it finds.
    func testALookIsntOverBecauseOfWhatItWasAskedFor() {
        let real = ApplesWhereabouts(), here = CLLocation(latitude: -30.5, longitude: -120.25)
        var looked = 0
        real.onLooked = { looked += 1 }
        real.onFix = { _ in real.look() }
        real.locationManager(CLLocationManager(), didUpdateLocations: [here])
        XCTAssertEqual(looked, 0)
        real.onFix = nil
        real.locationManager(CLLocationManager(), didUpdateLocations: [here])
        XCTAssertEqual(looked, 1)
        real.locationManager(CLLocationManager(), didUpdateLocations: [here])
        XCTAssertEqual(looked, 1)
    }

    func testAMoveThatNeverGotThereHoldsNothingBack() async {
        await shareDrives()
        power = PhonePower(battery: 5, charging: false, low: true)
        mac["report"] = { _ in .drops([]) }
        goes(3600, nil)
        await quiet()
        await until("it has given up for now") { all("report").count >= 4 }
        mac["report"] = { _ in .answers(200, Data(#"{"do": "go", "places": [], "size": "drives"}"#.utf8)) }
        goes(300, nil)
        await until("both are there") { location.kept.points.isEmpty }
    }

    // MARK: past drives

    func testAnAnswerNobodyWaitsForSaysNothing() async {
        await shareDrives()
        mac["drives"] = { _ in .drops([]) }
        let asks = Task { () -> MapDrives? in await location.tell(MapAsk(what: "drives", who: "alex")) }
        asks.cancel()
        _ = await asks.value
        XCTAssertNil(location.note)
        let got: MapDrives? = await location.tell(MapAsk(what: "drives", who: "alex"))
        XCTAssertNil(got)
        XCTAssertNotNil(location.note)
    }

    func testADriveFromAnotherDayHasItsDate() {
        let now = Date(), week = 7 * 86_400.0, t = now.timeIntervalSince1970
        let two = [t - week, t - 2 * week].map { DriveWords.when(MapDrive(id: "d", began: $0, ended: $0 + 600, metres: 1, top: 1), now: now) }
        XCTAssertNotEqual(two[0], two[1])
        XCTAssertTrue(two[0].contains(Date(timeIntervalSince1970: t - week).formatted(.dateTime.day())), two[0])
    }

    func testADriveIsToldInNumbers() throws {
        let us = Locale(identifier: "en_US"), other = Locale(identifier: "de_DE")
        let d = MapDrive(id: "d", began: 1_798_000_000, ended: 1_798_001_500, metres: 16_093.44, top: 29.0576)
        let words = DriveWords.numbers(d, us)
        XCTAssertTrue(words.contains("10 mi"), words)
        XCTAssertTrue(words.contains("in 25 minutes. The fastest was 65"), words)
        XCTAssertTrue(DriveWords.numbers(d, other).contains("16"), DriveWords.numbers(d, other))
        XCTAssertTrue(DriveWords.speed(29.0576, other).hasPrefix("105"), DriveWords.speed(29.0576, other))
        XCTAssertFalse(DriveWords.numbers(MapDrive(id: "d", began: 0, ended: 30, metres: 500, top: 0), us).contains("fastest"))
        XCTAssertTrue(DriveWords.numbers(MapDrive(id: "d", began: 0, ended: 30, metres: 500, top: 0), us).contains("in 1 minute."))
        XCTAssertTrue(DrivesPage.about(7).contains("7 days"))
        XCTAssertFalse(DrivesPage.about(0).contains(" 0 "))
    }

    func testPastDrivesAreAskedForWhileSomethingElseIsBusy() async throws {
        await shareDrives()
        mac["drives"] = { _ in .answers(200, Data(#"{"do": "go", "drives": [{"id": "d1", "began": 1, "ended": 2, "metres": 3.5, "top": 4}]}"#.utf8)) }
        mac["drive"] = { _ in .answers(200, Data(#"{"do": "go", "drive": null}"#.utf8)) }
        let got: MapDrives? = await location.tell(MapAsk(what: "drives", who: "alex"))
        XCTAssertEqual(got?.drives.map(\.id), ["d1"])
        XCTAssertEqual(all("drives").first?["who"] as? String, "alex")
        let one: OneDrive? = await location.tell(MapAsk(what: "drive", who: "alex", drive: "d1"))
        XCTAssertNotNil(one)
        XCTAssertNil(one?.drive)
        XCTAssertEqual(all("drive").first?["drive"] as? String, "d1")
    }

    func testALineIsOnlyOfPlacesThereAre() {
        XCTAssertEqual(LineOnMap.spots([[-30, -120], [1], [200, 0], [-30, -119]]).map(\.longitude), [-120, -119])
        let line = MKPolyline(coordinates: LineOnMap.spots([[-30, -120], [-30, -119]]), count: 2)
        XCTAssertTrue(LineOnMap.drawn(line) is MKPolylineRenderer)
    }
}
