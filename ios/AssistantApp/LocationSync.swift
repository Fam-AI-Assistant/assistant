// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import CoreLocation
import UIKit
import UserNotifications

/// How far iOS lets this app know where the phone is.
enum LocationAccess: Equatable { case notAsked, off, whileOpen, always }

/// Where the phone was, and when.
struct Fix: Equatable {
    var at: Date
    let lat, lon: Double
    /// How far off it may be, in meters.
    let acc: Double
    /// In meters a second. Nil: it wasn't measured.
    var speed: Double?
}

/// A saved place, as the Mac says it to a phone that watches for it. It has no name here.
struct WatchedPlace: Codable, Equatable {
    let id: String
    let lat, lon, radius: Double
}

/// What iOS knows of where the phone is. Tests hand in their own.
@MainActor
protocol Whereabouts: AnyObject {
    var access: LocationAccess { get }
    /// "Precise Location" is on for this app.
    var isPrecise: Bool { get }
    var onFix: ((Fix) -> Void)? { get set }
    /// It came somewhere, or left: worth a look.
    var onMove: (() -> Void)? { get set }
    /// One look is over, whether or not anything came of it.
    var onLooked: (() -> Void)? { get set }
    var onAccess: (() -> Void)? { get set }
    /// iOS's own questions. Never before somebody said yes here.
    func ask()
    func watch(_ places: [WatchedPlace])
    /// Where it is now, once.
    func look()
    /// Where it is all the time, by GPS (LiveDrive.swift).
    func gps(_ on: Bool)
    func stop()
}

/// Apple's. The cheap signals, and GPS only on a drive that's shared: iOS wakes the app when the phone has moved
/// about half a kilometer, has come to or left somewhere it stays, or crosses
/// the edge of a saved place. In between, nothing runs.
@MainActor
final class ApplesWhereabouts: NSObject, Whereabouts, CLLocationManagerDelegate {
    /// As small as iOS tells the edge of a place with any luck.
    static let least = 100.0
    private static let mark = "place-"

    var onFix: ((Fix) -> Void)?
    var onMove: (() -> Void)?
    var onLooked: (() -> Void)?
    var onAccess: (() -> Void)?
    /// Made the first time it's needed: a phone that isn't on the map never has one.
    private lazy var manager: CLLocationManager = {
        let m = CLLocationManager()
        m.desiredAccuracy = kCLLocationAccuracyHundredMeters      // Wi-Fi and cell towers, not GPS
        m.delegate = self
        return m
    }()
    private var asking = false
    /// A look was asked for, and iOS hasn't answered.
    private var isLooking = false

    var access: LocationAccess {
        switch manager.authorizationStatus {
        case .notDetermined: return .notAsked
        case .authorizedAlways: return .always
        case .authorizedWhenInUse: return .whileOpen
        default: return .off
        }
    }

    var isPrecise: Bool { manager.accuracyAuthorization == .fullAccuracy }

    /// "While Using" first, and once that's given, "Always": iOS asks no other way.
    func ask() {
        switch manager.authorizationStatus {
        case .notDetermined:
            asking = true
            manager.requestWhenInUseAuthorization()
        case .authorizedWhenInUse: manager.requestAlwaysAuthorization()      // iOS asks this once, ever
        default: break
        }
    }

    func watch(_ places: [WatchedPlace]) {
        manager.allowsBackgroundLocationUpdates = true            // for the one look after iOS wakes it
        manager.startMonitoringSignificantLocationChanges()
        manager.startMonitoringVisits()
        let want = Dictionary(places.map { (ApplesWhereabouts.mark + $0.id, $0) }, uniquingKeysWith: { $1 })
        for old in manager.monitoredRegions where old.identifier.hasPrefix(ApplesWhereabouts.mark) {
            if let p = want[old.identifier], let c = old as? CLCircularRegion, c.center.latitude == p.lat, c.center.longitude == p.lon,
               c.radius == max(p.radius, ApplesWhereabouts.least) { continue }
            manager.stopMonitoring(for: old)
        }
        guard CLLocationManager.isMonitoringAvailable(for: CLCircularRegion.self) else { return }
        let have = Set(manager.monitoredRegions.map(\.identifier))
        for (name, p) in want where !have.contains(name) {
            let edge = CLCircularRegion(center: .init(latitude: p.lat, longitude: p.lon), radius: max(p.radius, ApplesWhereabouts.least), identifier: name)
            (edge.notifyOnEntry, edge.notifyOnExit) = (true, true)
            manager.startMonitoring(for: edge)
        }
    }

    func look() {
        isLooking = true
        manager.requestLocation()
    }

    func gps(_ on: Bool) {
        manager.activityType = on ? .automotiveNavigation : .other
        manager.desiredAccuracy = on ? kCLLocationAccuracyBest : kCLLocationAccuracyHundredMeters
        manager.pausesLocationUpdatesAutomatically = !on          // iOS wouldn't start them again by itself. LiveDrive ends them
        if on { manager.startUpdatingLocation() } else { manager.stopUpdatingLocation() }
    }

    func stop() {
        gps(false)
        manager.stopMonitoringSignificantLocationChanges()
        manager.stopMonitoringVisits()
        manager.monitoredRegions.filter { $0.identifier.hasPrefix(ApplesWhereabouts.mark) }.forEach { manager.stopMonitoring(for: $0) }
        manager.allowsBackgroundLocationUpdates = false
    }

    // iOS calls these on the thread the manager was made on, which is the main one.

    nonisolated func locationManager(_: CLLocationManager, didUpdateLocations got: [CLLocation]) {
        MainActor.assumeIsolated {
            let answers = isLooking           // one asked for because of these isn't answered by them
            if answers { isLooking = false }
            for l in got where l.horizontalAccuracy >= 0 {
                onFix?(Fix(at: l.timestamp, lat: l.coordinate.latitude, lon: l.coordinate.longitude, acc: l.horizontalAccuracy,
                           speed: l.speed >= 0 ? l.speed : nil))
            }
            if answers { onLooked?() }
        }
    }

    nonisolated func locationManager(_: CLLocationManager, didFailWithError _: Error) {
        MainActor.assumeIsolated {
            guard isLooking else { return }
            isLooking = false
            onLooked?()
        }
    }

    nonisolated func locationManager(_: CLLocationManager, didVisit v: CLVisit) {
        MainActor.assumeIsolated {
            if v.departureDate == .distantFuture, v.horizontalAccuracy >= 0 {
                onFix?(Fix(at: v.arrivalDate == .distantPast ? Date() : v.arrivalDate, lat: v.coordinate.latitude, lon: v.coordinate.longitude,
                           acc: v.horizontalAccuracy))
            }
            onMove?()
        }
    }

    nonisolated func locationManager(_: CLLocationManager, didEnterRegion _: CLRegion) { MainActor.assumeIsolated { onMove?() } }
    nonisolated func locationManager(_: CLLocationManager, didExitRegion _: CLRegion) { MainActor.assumeIsolated { onMove?() } }

    nonisolated func locationManagerDidChangeAuthorization(_: CLLocationManager) {
        MainActor.assumeIsolated {
            if asking, access == .whileOpen {
                asking = false
                manager.requestAlwaysAuthorization()
            }
            onAccess?()
        }
    }
}

// MARK: - what the two say to each other (assistant/phone_location.py)

/// What the Mac made of something about the map.
enum MapSaid<T> {
    case go(T)
    /// It isn't on here: everything's dropped.
    case stop
    /// Something there can't be used just now.
    case notNow
    case no(String)
}

/// One thing said to the Mac. Only what's given goes with it.
struct MapAsk: Codable, Equatable {
    let what: String
    var said: String?, signature: String?
    var who: String?, forget: Bool?, child: String?
    var points: [MapPoint]?
    var open: Bool?
    var name: String?, lat: Double?, lon: Double?, radius: Int?, place: String?
    var about: String?, when: String?, alert: String?, news: [String]?
    var drive: String?

    private enum CodingKeys: String, CodingKey { case what = "do", said, signature, who, forget, child, points, open, name, lat, lon, radius, place, about, when, alert, news, drive }
}

/// Where this phone was, or with no spot in it, that it's still there.
struct MapPoint: Codable, Equatable {
    var at: Double
    var lat: Double?, lon: Double?, acc: Double?, precise: Bool?
    var battery: Int?
    var charging, low: Bool
    /// Only on a drive that's shared: how fast, in meters a second, and whether it's in the car just then.
    var speed: Double?, car: Bool?
}

private struct MapHead: Decodable {
    let what: String
    let why: String?

    private enum CodingKeys: String, CodingKey { case what = "do", why }
}

/// {"do": "go"} and no more.
struct MapNothing: Decodable {}

/// What to show about sharing on this phone (_how, there).
struct SharingNow: Decodable, Equatable {
    struct Card: Decodable, Equatable {
        struct Name: Decodable, Equatable, Identifiable {
            let id, name: String
            let child: Bool
            let mark: String
        }
        let kind, me, size: String
        let days: Int
        let names: [Name]

        var isChilds: Bool { kind == "child" }
        var drives: Bool { size == "drives" }
    }
    struct Phone: Decodable, Equatable, Identifiable {
        let id, name: String
        let looks: Bool
    }
    struct Child: Decodable, Equatable, Identifiable { let id, name: String }

    let card: Card
    var ask, shares, looks: Bool
    var other: String
    var ticked, again: [String]
    var more: Bool
    var remind, until: Double
    var phones: [Phone]
    var children: [Child]
    var news: Int
    let owner, helpline: String
    let filevault: Bool?

    func name(_ id: String) -> String { card.names.first { $0.id == id }?.name ?? "Somebody" }
}

/// What a yes signs, letter for letter (assistant/location_sharing.py).
struct SharingYes: Codable, Equatable {
    static let signs = "assistant-location-1\n"

    var kind, me: String
    var with: [String: String]
    var share: Bool
    var phones: [String]
    var size: String
    var days: Int
    var again: Bool
    var at: Int
}

extension BridgeClient {
    /// POST /map: everything about the family map is on this one, so nothing on the way shows what was asked.
    func map<T: Decodable & Sendable>(_ said: MapAsk) async throws -> MapSaid<T> {
        let data = try await ask("POST", "/map", body: try JSONEncoder().encode(said))
        let head: MapHead = try read(data)
        switch head.what {
        case "go": return .go(try read(data))
        case "stop": return .stop
        case "not_now": return .notNow
        case "no": return .no(head.why ?? "")
        default: throw DoorError.trouble
        }
    }

    /// These words, signed by this phone.
    func signed(_ words: String) throws -> String {
        do { return try key.sign(Data(words.utf8)).base64EncodedString() } catch { throw DoorError.trouble }
    }
}

// MARK: - what's kept on this phone

/// Kept so that a phone iOS wakes in a pocket knows what to do, and so that a
/// stop with no signal still gets there. In no backup.
struct SharingKept: Codable, Equatable {
    /// This phone says where it is.
    var on = false
    /// What the Mac hasn't had yet.
    var points: [MapPoint] = []
    var places: [WatchedPlace] = []
    /// Stops and noes the Mac hasn't heard. They go before anything else.
    var owes: [MapAsk] = []
    /// The last yes, as it was signed here.
    var yes: SharingYes?
    /// The one before it, while it isn't known whether the Mac ever got the last.
    var before: SharingYes?
    /// The newest spot there's been, by its time.
    var last = 0.0
    /// The Mac keeps this phone's drives: the house shares them, and so did the yes.
    var drives: Bool?
    /// The Mac has heard that iOS's own switch is off.
    var saidLost = false
    /// When the Mac first said it doesn't know this phone.
    var refused: Date?

    struct Store {
        var read: () -> Found
        var write: (SharingKept) -> Void

        enum Found { case kept(SharingKept), nothing, cantTell }

        static func at(_ file: URL?) -> Store {
            Store(read: {
                guard let file, FileManager.default.fileExists(atPath: file.path) else { return .nothing }
                guard let data = try? Data(contentsOf: file) else { return .cantTell }       // not unlocked since it started
                return (try? JSONDecoder().decode(SharingKept.self, from: data)).map(Found.kept) ?? .nothing
            }, write: { kept in
                guard let file else { return }
                if kept == SharingKept() { try? FileManager.default.removeItem(at: file) } else if let data = try? JSONEncoder().encode(kept) { _ = OwnFolder.write(data, to: file) }
            })
        }

        static let live = at(OwnFolder.make("map")?.appendingPathComponent("sharing.json"))
    }
}

/// The phone's own reminder to look at who can see it.
struct SharingReminder {
    /// Rings then, or with nil, not at all.
    var set: (Date?) -> Void

    static let title = "Check your sharing settings"
    static let live = SharingReminder { at in
        let center = UNUserNotificationCenter.current(), about = TappedPush.sharing
        guard let at, at.timeIntervalSinceNow > 1 else { return center.removePendingNotificationRequests(withIdentifiers: [about.name]) }
        let what = UNMutableNotificationContent()
        (what.title, what.sound, what.userInfo) = (title, .default, about.info)
        center.add(UNNotificationRequest(identifier: about.name, content: what,
                                         trigger: UNTimeIntervalNotificationTrigger(timeInterval: at.timeIntervalSinceNow, repeats: false)))
    }
}

/// How the phone's battery is.
struct PhonePower: Equatable {
    /// In percent. Nil: iOS doesn't say.
    var battery: Int?
    var charging = false
    var low = false

    static var now: PhonePower {
        let phone = UIDevice.current
        phone.isBatteryMonitoringEnabled = true
        return PhonePower(battery: phone.batteryLevel < 0 ? nil : Int((phone.batteryLevel * 100).rounded()),
                          charging: phone.batteryState == .charging || phone.batteryState == .full, low: ProcessInfo.processInfo.isLowPowerModeEnabled)
    }
}

// MARK: - the whole of it

/// Whether this phone says where it is, and to whom; saying it; and stopping.
///
/// Nothing is asked of iOS, and nothing is watched, until somebody has said yes
/// on this phone (LocationYes.swift) and the Mac has taken it. A stop holds here
/// the moment it's pressed, signal or not: what wasn't sent is gone, the
/// watching ends, GPS too, and the Mac is told before it hears anything else.
@MainActor
final class LocationSync: ObservableObject {
    enum Sheet: String, Identifiable { case card, sharing; var id: String { rawValue } }
    /// What's over the map, of its own.
    enum MapSheet: String, Identifiable { case alerts, places, add, drives; var id: String { rawValue } }
    /// What came of asking for Face ID or the passcode.
    enum Proof { case yes, no, noPasscode }

    /// As many as go in one report, as many as wait here (some five hours on the road), and for how long. The Mac takes nothing older.
    static let most = 200
    static let waitMost = 2000
    static let oldest: TimeInterval = 86_400
    /// A "still here" on top of another this soon says nothing.
    static let apart: TimeInterval = 60
    /// How long iOS is asked to leave the app awake for one look.
    static let lookMost = 15.0

    /// What to show about sharing. Nil: the map isn't on here, or it isn't known.
    @Published private(set) var how: SharingNow? { didSet { offers?(how?.looks == true) } }
    @Published private(set) var access = LocationAccess.notAsked
    @Published private(set) var isPrecise = true
    @Published private(set) var motion = ChipAccess.notAsked
    /// GPS is on, for a drive.
    @Published private(set) var driving = false
    @Published private(set) var busy = false
    /// Why something here didn't work.
    @Published var note: String?
    @Published var sheet: Sheet?
    @Published var mapSheet: MapSheet?

    /// Whether this phone may show the map, each time that's heard.
    var offers: ((Bool) -> Void)?
    /// Nothing else is up, so the card may be.
    var isClear: () -> Bool = { true }

    let settings: SettingsStore
    private let spot: Whereabouts
    private let chip: MotionChip
    private var drive: LiveDrive!
    private let isUp: () -> Bool
    private let store: SharingKept.Store
    private let reminder: SharingReminder
    private let prove: (String) async -> Proof
    private let power: () -> PhonePower
    private let now: () -> Date
    private let sleep: (Double) async -> Void
    @Published private(set) var kept = SharingKept()
    /// The file's there and can't be read yet.
    private var waiting = false
    private var whose: Data?
    private var sending: Task<Void, Never>?
    private var settling: Task<Void, Error>?
    private var again = false
    /// Goes up with every stop, so an answer from before one is dropped.
    private var round = 0
    private var looking: Task<Void, Never>?
    private var looks = 0
    /// When the Mac last had a spot from here, and when one from a drive last went.
    private var told: Date?, toldDrive: Date?
    private var offered = false
    private var awake = UIBackgroundTaskIdentifier.invalid
    private var watch: Any?

    init(settings: SettingsStore, spot: Whereabouts, chip: MotionChip? = nil, store: SharingKept.Store = .live, reminder: SharingReminder = .live,
         prove: @escaping (String) async -> Proof = Unlocking.prove, power: @escaping () -> PhonePower = { MainActor.assumeIsolated { PhonePower.now } },
         now: @escaping () -> Date = { Date() },
         isUp: @escaping () -> Bool = { MainActor.assumeIsolated { UIApplication.shared.applicationState != .background } },
         sleep: @escaping (Double) async -> Void = { try? await Task.sleep(nanoseconds: UInt64($0 * 1e9)) }) {
        (self.settings, self.spot, self.store, self.reminder, self.prove, self.power, self.now, self.sleep) = (settings, spot, store, reminder, prove, power, now, sleep)
        (self.chip, self.isUp) = (chip ?? ApplesMotion(), isUp)
        whose = settings.pairing?.key
        drive = LiveDrive(chip: self.chip, gps: { [weak spot] in spot?.gps($0) }, may: { [weak self] in self?.mayDrive == true }, power: power, now: now, sleep: sleep)
        drive.changed = { [weak self] in self?.driving = $0 }
        drive.over = { [weak self] in self?.look() }
        spot.onFix = { [weak self] in self?.came($0) }
        spot.onMove = { [weak self] in
            self?.look()
            self?.isItADrive(LiveDrive.tries)
        }
        spot.onLooked = { [weak self] in self?.looks += 1 }
        spot.onAccess = { [weak self] in self?.accessChanged() }
        watch = settings.$held.sink { [weak self] held in MainActor.assumeIsolated { self?.pairedAs(held.pairing?.key) } }
    }

    // MARK: starting

    /// As the app starts, which may be iOS waking it in a pocket: before launching ends, or what it was woken for is lost.
    func start() {
        load()
        guard kept.on else { return }
        (access, isPrecise) = (spot.access, spot.isPrecise)
        spot.watch(kept.places)
        isItADrive(LiveDrive.tries)           // iOS may have closed it on the road
    }

    private func load() {
        guard kept == SharingKept() else { return }
        switch store.read() {
        case .cantTell: waiting = true
        case .nothing: waiting = false
        case .kept(let was):
            let late = waiting                // it started before the phone was first unlocked, and watches nothing yet
            (waiting, kept) = (false, was)
            if late, kept.on {
                (access, isPrecise) = (spot.access, spot.isPrecise)
                spot.watch(kept.places)
                isItADrive(LiveDrive.tries)
            }
        }
    }

    private func save() { if !waiting { store.write(kept) } }

    /// Another Mac, or none any more: nothing said to the last one goes on.
    private func pairedAs(_ key: Data?) {
        guard key != whose else { return }
        let had = whose != nil
        whose = key
        guard had else { return }             // it couldn't be read until now
        load()
        waiting = false
        drop()
        kept = SharingKept()
        save()
        (sheet, mapSheet, note, offered) = (nil, nil, nil, false)
    }

    /// Everything about where this phone is, gone from it, and nothing watched. What the Mac has yet to hear stays.
    private func drop() {
        round += 1
        let owes = kept.owes
        drive.stop()
        (told, toldDrive) = (nil, nil)
        if kept.on || kept.yes != nil { spot.stop() }
        looking?.cancel()
        kept = SharingKept()
        kept.owes = owes
        save()
        reminder.set(nil)
        how = nil
        letSleep()
    }

    // MARK: the app is opened

    /// On the screen, and the Mac has answered.
    func cameBack() async {
        load()
        guard !waiting else { return }
        await refresh()
        guard kept.on else { return }
        if access == .notAsked { spot.ask() }
        askChip()
        stillHere()
        look()
        isItADrive()
    }

    /// iOS let the closed app look in.
    func woke() async {
        load()
        guard !waiting, kept.on || !kept.owes.isEmpty else { return }
        stillHere()
        isItADrive()
        send()
        await sending?.value
    }

    /// The Mac answers again: what it hasn't heard goes now.
    func answers() { if !kept.owes.isEmpty || !kept.points.isEmpty { send() } }

    /// Asks the Mac how sharing stands here.
    func refresh() async {
        guard settings.mayAsk, let client = settings.makeClient() else { return }
        do {
            try await settle()
            let mine = round
            let said: MapSaid<SharingNow> = try await client.map(MapAsk(what: "how"))
            guard mine == round else { return }
            took(said)
        } catch { heard(error) }
    }

    private func took(_ said: MapSaid<SharingNow>) {
        kept.refused = nil
        switch said {
        case .stop: drop()
        case .notNow, .no: how = nil          // nothing's shown, and nothing's lost
        case .go(let new):
            how = new
            if new.shares, !new.more { kept.before = nil }        // the last yes is the one that stands
            if new.shares != kept.on {
                if new.shares {               // the Mac had the yes, and its answer never got here
                    kept.on = true
                    spot.watch(kept.places)
                } else {
                    let still = new
                    drop()                    // stopped at the Mac, or from another phone
                    how = still
                }
            }
            save()
            if new.remind == 0 { reminder.set(nil) } else if new.remind > now().timeIntervalSince1970 { reminder.set(Date(timeIntervalSince1970: new.remind)) }
            if kept.on { accessChanged() }
            if new.ask, new.other.isEmpty, !offered, sheet == nil, isClear() {
                offered = true                // once each time the app is opened, until it's answered
                sheet = .card
            }
        }
    }

    /// What it says when the Mac didn't answer as it should.
    private func heard(_ e: Error) {
        switch e as? DoorError {
        case .notPaired:
            settings.saw(.notPaired)
            // A Mac that can't read who lives there says this too, so it's believed once it has stood a day.
            if let first = kept.refused {
                if now().timeIntervalSince(first) >= SettingsStore.quiet { kept.owes = []; drop() }
            } else {
                kept.refused = now()
                save()
            }
        case .notHere: kept.owes = []; drop() // no map there at all
        default: break
        }
    }

    /// A new start for the card: it may be offered again the next time the app is opened.
    func wentAway() { offered = false }

    // MARK: saying yes

    /// A grown-up's yes to these, or `share` false: only looking. True once the Mac has it.
    func agree(_ ids: Set<String>, share: Bool = true, phones: Set<String>? = nil) async -> Bool {
        guard let how, !how.card.isChilds, !busy else { return false }
        busy = true
        defer { busy = false }
        note = nil
        guard await proves(share ? "Say yes to sharing where you are" : "Say yes to looking at the map") else { return false }
        let with = Dictionary(uniqueKeysWithValues: how.card.names.filter { share && ids.contains($0.id) }.map { ($0.id, $0.mark) })
        return await sign(SharingYes(kind: "yes", me: how.card.me, with: with, share: share,
                                     phones: (phones ?? Set(how.phones.filter(\.looks).map(\.id))).sorted(),
                                     size: how.card.size, days: how.card.days, again: false, at: 0))
    }

    /// Face ID or the passcode, for `why`. A phone with neither can't say yes.
    private func proves(_ why: String) async -> Bool {
        switch await prove(why) {
        case .yes: return true
        case .no: return false
        case .noPasscode:
            note = "Set a passcode on this phone first, in iOS's Settings. Without one, anybody holding it could say this for you."
            return false
        }
    }

    /// The reminder's day has come, and the page it's about hasn't been opened.
    var remindIsDue: Bool { how.map { $0.shares && $0.remind > 0 && $0.remind <= now().timeIntervalSince1970 } ?? false }

    /// A child's card has been shown, and this is their OK.
    func shown() async -> Bool {
        guard let card = how?.card, card.isChilds, !busy else { return false }
        busy = true
        defer { busy = false }
        note = nil
        return await sign(SharingYes(kind: "child", me: card.me, with: Dictionary(uniqueKeysWithValues: card.names.map { ($0.id, $0.mark) }), share: true,
                                     phones: [], size: card.size, days: card.days, again: false, at: 0))
    }

    /// They've opened the page the phone reminds them of, so sharing goes on for
    /// another month, as it was or less. Not while there's somebody to ask about.
    func lookedAtIt() async {
        guard let how, how.shares, how.remind > 0, how.remind <= now().timeIntervalSince1970, how.again.isEmpty, var yes = kept.yes, !busy else { return }
        busy = true
        defer { busy = false }
        if how.more, let before = kept.before { (yes.size, yes.days) = (before.size, before.days) }        // the Mac never got the last one
        if how.card.size != "drives" { (yes.size, yes.days) = (how.card.size, 0) }
        yes.days = min(yes.days, how.card.days)
        (yes.again, yes.with) = (true, yes.with.filter { how.ticked.contains($0.key) })
        yes.phones = yes.phones.filter { id in how.phones.contains { $0.id == id && $0.looks } }
        _ = await sign(yes)
    }

    private func sign(_ yes: SharingYes) async -> Bool {
        guard let client = settings.makeClient() else { note = DoorError.trouble.words; return false }
        let mine = round, was = kept.yes, before = kept.before
        var yes = yes
        do {
            try await settle()                // a stop from before this mustn't come after it
            guard mine == round else {        // nor one from just now before it
                note = LocationSync.words("too old")
                return false
            }
            yes.at = Int(now().timeIntervalSince1970)
            let words = String(decoding: try JSONEncoder().encode(yes), as: UTF8.self)
            (kept.yes, kept.before) = (yes, before ?? was)
            save()
            let said: MapSaid<SharingNow> = try await client.map(MapAsk(what: "yes", said: words, signature: try client.signed(SharingYes.signs + words)))
            guard mine == round else { return false }       // stopped meanwhile, and that's what holds
            switch said {
            case .go(let new):
                round += 1                    // whatever was asked before it is out of date
                kept.before = nil
                let began = !kept.on && new.shares
                if yes.size != "drives" { kept.drives = nil }       // less than before, whatever the Mac said last
                if began { (kept.on, kept.points, kept.last) = (true, [], Double(yes.at)) }
                took(.go(new))
                if began {
                    spot.watch(kept.places)
                    if spot.access == .notAsked || spot.access == .whileOpen { spot.ask() }
                }
                if new.shares { look() }      // nothing from before the yes counts
                return true
            case .no(let why):
                (kept.yes, kept.before) = (was, before)
                save()
                note = LocationSync.words(why)
                await refresh()
            case .stop:
                took(.stop)
                note = "The family map isn't on for this phone any more."
            case .notNow:
                (kept.yes, kept.before) = (was, before)
                save()
                note = "Your Mac can't take that just now. Try again in a while."
            }
        } catch {
            if mine == round, error as? DoorError != .noAnswer {
                (kept.yes, kept.before) = (was, before)
                save()
            }
            heard(error)
            note = (error as? DoorError ?? .trouble) == .noAnswer
                ? "Your Mac didn't answer. If it got your yes all the same, that shows here the next time this app is opened." : (error as? DoorError ?? .trouble).words
        }
        return false
    }

    /// The Mac's plain word or two, as a sentence.
    static func words(_ why: String) -> String {
        switch why {
        case "changed": return "This changed while you were reading it. Look at it again."
        case "too old": return "That didn't count, because of a stop or a \u{201C}not now\u{201D} just before it. Press it again."
        case "another phone": return "Your sharing is on another phone of yours. Stop it there first."
        case "not signed": return "Your Mac couldn't tell that this came from this phone. Check that both clocks are right, and try again."
        case "not offered": return "That isn't offered on this phone any more."
        case "not yours": return "That isn't yours to change."
        case "full": return "There's no room for more. Take one off first."
        case "same name": return "There's a place with that name already."
        default: return "Your Mac didn't take that."
        }
    }

    // MARK: places and alerts (FamilyMap.swift)

    /// One thing asked or changed there, after whatever the Mac hasn't heard. Nil: it wasn't taken, and `note` says why.
    func change<T: Decodable & Sendable>(_ what: MapAsk) async -> T? {
        guard !busy else { return nil }
        busy = true
        defer { busy = false }
        return await tell(what)
    }

    /// The same, for something that's only looked at.
    func tell<T: Decodable & Sendable>(_ what: MapAsk) async -> T? {
        guard let client = settings.makeClient() else { return nil }
        note = nil
        do {
            try await settle()
            let said: MapSaid<T> = try await client.map(what)
            kept.refused = nil
            switch said {
            case .go(let got): return got
            case .stop: drop()
            case .notNow: note = "Your Mac can't do that just now. Try again in a while."
            case .no(let why): note = LocationSync.words(why)
            }
        } catch {
            guard !Task.isCancelled else { return nil }          // the page it was for has gone
            heard(error)
            note = (error as? DoorError ?? .trouble).words
        }
        return nil
    }

    /// A grown-up's yes to somebody being told when they get somewhere.
    func agree(to alert: MapAlerts.Row, _ me: String) async -> MapAlerts? {
        guard let mark = alert.mark, !busy, let client = settings.makeClient() else { return nil }
        note = nil
        guard await proves("Say yes to \(alert.name) being told") else { return nil }
        guard let data = try? JSONEncoder().encode(AlertYes(alert: mark, me: me, at: Int(now().timeIntervalSince1970))),
              let signature = try? client.signed(AlertYes.signs + String(decoding: data, as: UTF8.self)) else {
            note = DoorError.trouble.words
            return nil
        }
        return await change(MapAsk(what: "yes_alert", said: String(decoding: data, as: UTF8.self), signature: signature, alert: alert.id))
    }

    /// They've seen what they were told.
    func read(_ news: [String]) async {
        guard !news.isEmpty else { return }
        let took: MapNothing? = await change(MapAsk(what: "seen", news: news))
        if took != nil { how?.news = 0 }
    }

    // MARK: stopping

    /// With everybody, at once. `forget`: what's kept is deleted now, else it runs out by itself, seen by nobody.
    func stop(forget: Bool = true) {
        owe(MapAsk(what: "end", forget: forget))
        let still = how
        drop()
        // Shown as it is now, whatever the Mac has heard.
        how = still.map { (h: SharingNow) in
            var h = h
            (h.ask, h.shares, h.looks, h.other, h.ticked, h.again, h.remind, h.until, h.phones, h.children, h.news) = (false, false, false, "", [], [], 0, 0, [], [], 0)
            return h
        }
        send()
    }

    /// With one person. Nothing more goes to the Mac before this has.
    func stop(with who: String) {
        owe(MapAsk(what: "end", who: who))
        kept.yes?.with[who] = nil
        kept.before?.with[who] = nil
        save()
        round += 1
        how?.ticked.removeAll { $0 == who }
        how?.again.removeAll { $0 == who }
        send()
    }

    func notNow() {
        owe(MapAsk(what: "not_now"))
        round += 1
        how?.ask = false
        send()
    }

    /// "I'm 18 or older".
    func grown() {
        owe(MapAsk(what: "grown"))
        drop()
        sheet = nil
        send()
    }

    func stopChild(_ id: String) {
        owe(MapAsk(what: "end_child", child: id))
        round += 1
        how?.children.removeAll { $0.id == id }
        send()
    }

    func endAlert(_ id: String) {
        owe(MapAsk(what: "end_alert", alert: id))
        send()
    }

    private func owe(_ what: MapAsk) {
        load()
        kept.owes.removeAll { $0 == what || what.what == "end" && what.who == nil && $0.what == "end" }
        kept.owes.append(what)
        save()
    }

    // MARK: where it is

    private func came(_ fix: Fix) {
        load()
        guard kept.on, !waiting else { return }
        var fix = fix
        let t = now()
        if fix.at > t { fix.at = t }
        // iOS hands over the last one it knew first. One from before the yes, or older than what the Mac has, is no news.
        guard fix.at.timeIntervalSince1970 > kept.last else { return drive.on ? () : stillHere() }
        var going: (speed: Double?, car: Bool)?
        if drive.on {
            going = drive.took(fix)
            guard going != nil else { return }
        }
        kept.last = fix.at.timeIntervalSince1970
        var p = point(fix.at)
        (p.lat, p.lon, p.acc, p.precise) = (fix.lat, fix.lon, min(fix.acc.rounded(), 100_000), spot.isPrecise)
        if let going {
            (p.speed, p.car) = (going.speed.map { ($0 * 10).rounded() / 10 }, going.car)
            let due = toldDrive.map { t.timeIntervalSince($0) >= drive.sendsEvery } ?? true
            add(p, written: due)              // the file isn't written every ten seconds
            guard due else { return }
            toldDrive = t
            return send()
        }
        add(p)
        // With hardly any battery left, a move by itself waits for the next one. A look is for a place's edge, or the app being open.
        if looking == nil, let told, t.timeIntervalSince(told) < power().apart { return }
        send()
        if looking == nil { isItADrive(LiveDrive.tries) }
    }

    // MARK: drives (LiveDrive.swift)

    /// Their own yes said drives, and the house still shares them.
    var sharesDrives: Bool { kept.on && kept.drives == true && kept.yes?.size == "drives" }

    /// GPS may be used: that, the Mac still knows this phone, and iOS lets this app see both.
    private var mayDrive: Bool {
        sharesDrives && !waiting && settings.mayAsk && kept.refused == nil && spot.access == .always && spot.isPrecise && chip.access == .on
    }

    private func isItADrive(_ tries: Int = 1) {
        guard mayDrive, !drive.on, !drive.isAsking else { return }
        toldDrive = nil
        stayAwake()
        drive.ask(tries) { [weak self] in self?.letSleep() }
    }

    /// iOS's question about motion, once its others are answered. With less than Always and Precise there's no GPS, and nothing to ask.
    private func askChip() {
        motion = chip.access
        guard sharesDrives, spot.access == .always, spot.isPrecise, motion == .notAsked, isUp() else { return }
        chip.ask { [weak self] in
            guard let self else { return }
            motion = chip.access
            isItADrive()
        }
    }

    /// The Mac says how much of this phone it keeps.
    private func keeps(_ size: String) {
        guard (size == "drives") != (kept.drives == true) else { return }
        kept.drives = size == "drives" ? true : nil
        askChip()
        if kept.drives == true { isItADrive() } else { drive.check() }
    }

    /// With no position in it. A phone at a desk all day has nothing else to say.
    /// Only where iOS would have told of a move: with less than Always, it may be miles off.
    private func stillHere() {
        guard kept.on, spot.access == .always else { return }
        let t = now()
        if let last = kept.points.last, t.timeIntervalSince1970 - last.at < LocationSync.apart { return send() }
        add(point(t))
        send()
    }

    private func point(_ at: Date) -> MapPoint {
        let p = power()
        return MapPoint(at: at.timeIntervalSince1970, battery: p.battery, charging: p.charging, low: p.low)
    }

    private func add(_ p: MapPoint, written: Bool = true) {
        let from = now().timeIntervalSince1970 - LocationSync.oldest
        kept.points = (kept.points.filter { $0.at > from } + [p]).suffix(LocationSync.waitMost)
        if written { save() }
    }

    /// One look, with the app kept awake for it.
    private func look() {
        load()
        guard kept.on, !waiting, access == .always || access == .whileOpen else { return }
        guard looking == nil, !drive.on else { return }       // on a drive GPS says it all
        stayAwake()
        let had = looks
        looking = Task {
            var waited = 0.0
            while looks == had, waited < LocationSync.lookMost, !Task.isCancelled {
                await sleep(0.25)
                waited += 0.25
            }
            looking = nil
            send()
        }
        spot.look()
    }

    private func accessChanged() {
        (access, isPrecise) = (spot.access, spot.isPrecise)
        guard kept.on else { return }
        drive.check()
        askChip()
        if access == .off { if !kept.saidLost { send() } } else if kept.saidLost {
            kept.saidLost = false
            save()
        }
        if access == .always || access == .whileOpen { look() }
    }

    // MARK: getting it there

    /// Sends what's waiting. One at a time, and once more if something came meanwhile.
    private func send() {
        again = true
        stayAwake()
        guard sending == nil else { return }
        sending = Task {
            while again {
                again = false
                await deliver()
            }
            sending = nil
            letSleep()
        }
    }

    private func deliver() async {
        settings.load()
        for n in 0..<(drive.on ? 1 : 4) {     // on a drive there's another in half a minute
            guard settings.pairing != nil, settings.mayAsk || refusedLongAgo, let client = settings.makeClient() else { return }
            do {
                let owed = !kept.owes.isEmpty
                try await settle()
                try await report(client)
                if settings.held.refused != nil { settings.saw(nil) }
                if owed, how != nil { await refresh() }           // as the Mac has it now
                return
            } catch {
                heard(error)
                guard error as? DoorError == .noAnswer || error as? DoorError == .went(wrong: 503) else { return }
            }
            guard !kept.owes.isEmpty || kept.on else { return }
            await sleep(pow(2, Double(n + 1)))
        }
    }

    /// A day after the Mac said it doesn't know this phone, it's asked once more.
    private var refusedLongAgo: Bool { settings.held.refused.map { now().timeIntervalSince($0) >= SettingsStore.quiet } ?? true }

    /// The stops and noes first. Throws while the Mac doesn't answer, so nothing overtakes one.
    /// One at a time, whoever asks: a second copy of a stop could come after a newer yes.
    private func settle() async throws {
        while !kept.owes.isEmpty {
            let on = settling ?? Task {
                defer { settling = nil }
                try await tellOwed()
            }
            settling = on
            try await on.value
        }
    }

    private func tellOwed() async throws {
        let to = whose
        while whose == to, let one = kept.owes.first {
            guard let client = settings.makeClient() else { throw DoorError.trouble }
            do {
                let said: MapSaid<MapNothing> = try await client.map(one)
                if case .notNow = said { throw DoorError.went(wrong: 503) }                   // it couldn't, so it's still owed
            } catch DoorError.went(wrong: 400) {}                                             // never will be taken
            guard whose == to else { return }
            kept.refused = nil
            if let i = kept.owes.firstIndex(of: one) { kept.owes.remove(at: i) }
            save()
        }
    }

    private func report(_ client: BridgeClient) async throws {
        guard kept.on else { return }
        let mine = round
        if spot.access == .off, !kept.saidLost {
            let said: MapSaid<MapNothing> = try await client.map(MapAsk(what: "lost"))
            guard mine == round else { return }
            if case .notNow = said { throw DoorError.went(wrong: 503) }
            kept.saidLost = true
            save()
        }
        while kept.on, mine == round, !kept.points.isEmpty { guard try await report(Array(kept.points.prefix(LocationSync.most)), client) else { return } }
    }

    /// True once the Mac has had these.
    private func report(_ these: [MapPoint], _ client: BridgeClient) async throws -> Bool {
        struct Got: Decodable { let places: [WatchedPlace]?, size: String? }
        let mine = round, said: MapSaid<Got>
        do { said = try await client.map(MapAsk(what: "report", points: these)) } catch DoorError.went(wrong: 400) { said = .no("") }
        guard mine == round else { return false }
        kept.refused = nil
        switch said {
        case .stop:
            drop()
            return false
        case .notNow: return false
        case .no, .go:
            kept.points.removeAll { these.contains($0) }
            if these.contains(where: { $0.lat != nil }) { told = now() }
            if case .go(let got) = said {
                if let places = got.places, places != kept.places {       // not there: they can't be read just now
                    kept.places = places
                    spot.watch(places)
                }
                if let size = got.size { keeps(size) }
            }
            save()
            return true
        }
    }

    // MARK: staying awake

    private func stayAwake() {
        guard awake == .invalid else { return }
        awake = UIApplication.shared.beginBackgroundTask { [weak self] in MainActor.assumeIsolated { self?.letSleep(now: true) } }
    }

    private func letSleep(now: Bool = false) {
        guard awake != .invalid, now || sending == nil && looking == nil && !drive.isAsking else { return }
        UIApplication.shared.endBackgroundTask(awake)
        awake = .invalid
    }
}
