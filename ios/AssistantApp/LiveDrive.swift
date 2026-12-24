// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import CoreLocation
import CoreMotion

/// How the phone's motion chip says it's going.
enum Riding: Equatable { case car, foot, bike, still }

/// Whether this app may ask the chip. `none`: the device hasn't got one.
enum ChipAccess: Equatable { case notAsked, off, on, none }

/// What the motion chip knows. Tests hand in their own.
@MainActor
protocol MotionChip: AnyObject {
    var access: ChipAccess { get }
    /// iOS's own question. Never before somebody said yes to sharing drives.
    func ask(_ answered: @escaping () -> Void)
    /// What it was last sure of. Nil: nothing.
    func newest() async -> Riding?
    /// Each change from now on, while the app is awake. Nil: no more of them.
    func follow(_ heard: ((Riding) -> Void)?)
}

/// Apple's. How the phone is going is all that's asked of it: no steps, and nothing of it is kept.
@MainActor
final class ApplesMotion: MotionChip {
    /// It tells of changes only, so somebody an hour on the road was last heard of an hour ago.
    static let back: TimeInterval = 3 * 3600

    /// Made the first time it's needed: a phone that shares no drives never has one.
    private lazy var chip = CMMotionActivityManager()

    var access: ChipAccess {
        guard CMMotionActivityManager.isActivityAvailable() else { return .none }
        switch CMMotionActivityManager.authorizationStatus() {
        case .notDetermined: return .notAsked
        case .authorized: return .on
        default: return .off
        }
    }

    func ask(_ answered: @escaping () -> Void) {
        chip.queryActivityStarting(from: Date(timeIntervalSinceNow: -60), to: Date(), to: .main) { _, _ in answered() }
    }

    func newest() async -> Riding? {
        await withCheckedContinuation { back in
            chip.queryActivityStarting(from: Date(timeIntervalSinceNow: -ApplesMotion.back), to: Date(), to: .main) { all, _ in
                back.resume(returning: ApplesMotion.newest((all ?? []).map { (ApplesMotion.riding($0), $0.startDate) }, now: Date()))
            }
        }
    }

    func follow(_ heard: ((Riding) -> Void)?) {
        guard let heard else { return chip.stopActivityUpdates() }
        chip.startActivityUpdates(to: .main) { a in if let a, let now = ApplesMotion.riding(a) { heard(now) } }
    }

    /// The last it was sure of. A car it has been unsure about for five minutes since is one they may have left long ago.
    nonisolated static func newest(_ all: [(how: Riding?, at: Date)], now: Date) -> Riding? {
        guard let i = all.lastIndex(where: { $0.how != nil }) else { return nil }
        if all[i].how == .car, i + 1 < all.count, now.timeIntervalSince(all[i + 1].at) > LiveDrive.parked { return nil }
        return all[i].how
    }

    nonisolated private static func riding(_ a: CMMotionActivity) -> Riding? {
        riding(car: a.automotive, bike: a.cycling, foot: a.walking || a.running, still: a.stationary, sure: a.confidence != .low)
    }

    /// A car at a red light is both in a car and standing still. Nil: it can't tell.
    nonisolated static func riding(car: Bool, bike: Bool, foot: Bool, still: Bool, sure: Bool) -> Riding? {
        guard sure else { return nil }
        return car ? .car : bike ? .bike : foot ? .foot : still ? .still : nil
    }
}

/// What a low battery does to it. Charging, it's never low; Low Power Mode counts as 20 percent.
extension PhonePower {
    enum Saves { case nothing, some, gps }

    var saves: Saves {
        if charging { return .nothing }
        if let battery, battery <= 15 { return .gps }
        return low || battery.map { $0 <= 20 } == true ? .some : .nothing
    }

    /// How far apart it says it has moved, once GPS is out of the question. Coming to a place, or leaving one, is always said.
    var apart: TimeInterval {
        guard !charging, let battery, battery <= 15 else { return 0 }
        return (battery <= 5 ? 30 : battery <= 10 ? 20 : 15) * 60
    }
}

/// GPS, only while the phone's motion chip says it's in a car.
///
/// iOS wakes the app when the phone has moved half a kilometer or has left a
/// place. The chip is asked then, so the first stretch of a drive is missed. With
/// GPS on, the app stays awake and hears the chip's changes itself. It's off again
/// a minute after they're on foot, five minutes after the car is gone some other
/// way, when nothing has moved in ten, or when the battery is at 15 percent.
@MainActor
final class LiveDrive {
    /// How far apart its points are, and how far apart they're sent. The Mac keeps none closer than this.
    static let every: TimeInterval = 10, sends: TimeInterval = 30
    /// The same with a low battery. There, two speeds back each other up within a minute.
    static let everyLow: TimeInterval = 30, sendsLow: TimeInterval = 120
    /// Out of the car this long, and it's over: walking, and any other way.
    nonisolated static let onFoot: TimeInterval = 60, parked: TimeInterval = 300
    /// This long without getting anywhere, whatever the chip says.
    static let stuck: TimeInterval = 600, stuckMeters = 100.0
    /// In meters a second. Nobody walks this fast, so the chip is late or wrong.
    static let fast = 7.0
    /// The chip can be a while behind, so after a move it's asked more than once.
    static let tries = 3, between = 5.0

    /// GPS is on.
    private(set) var on = false { didSet { if on != oldValue { changed?(on) } } }
    private(set) var isAsking = false
    var changed: ((Bool) -> Void)?
    /// It's over by itself: worth a look, so nobody's dot stays in a car.
    var over: (() -> Void)?

    private let chip: MotionChip
    private let gps: (Bool) -> Void
    /// Whether it may be on at all, now.
    private let may: () -> Bool
    private let power: () -> PhonePower
    private let now: () -> Date
    private let sleep: (Double) async -> Void
    private var riding = Riding.car
    /// When they were last in the car, as far as can be told.
    private var inCar = Date.distantPast
    private var spot: CLLocation?
    private var moved = Date.distantPast
    private var last = Date.distantPast
    private var asking: Task<Void, Never>?
    private var watching: Task<Void, Never>?

    init(chip: MotionChip, gps: @escaping (Bool) -> Void, may: @escaping () -> Bool, power: @escaping () -> PhonePower, now: @escaping () -> Date,
         sleep: @escaping (Double) async -> Void) {
        (self.chip, self.gps, self.may, self.power, self.now, self.sleep) = (chip, gps, may, power, now, sleep)
    }

    private var isAllowed: Bool { may() && power().saves != .gps }
    var sendsEvery: TimeInterval { power().saves == .nothing ? LiveDrive.sends : LiveDrive.sendsLow }

    /// Asks the chip whether this is a drive. `done` once that's known, unless it was being asked already or doesn't matter.
    func ask(_ tries: Int = 1, _ done: @escaping () -> Void = {}) {
        guard !on, !isAsking, isAllowed else { return done() }
        isAsking = true
        asking = Task {
            for n in 1...max(1, tries) {
                let now = await chip.newest()
                guard !Task.isCancelled else { return }
                if now == .car, isAllowed {
                    begin()
                    break
                }
                if n < tries { await sleep(LiveDrive.between) }
                guard !Task.isCancelled else { return }
            }
            isAsking = false
            done()
        }
    }

    private func begin() {
        let t = now()
        (riding, inCar, spot, moved, last) = (.car, t, nil, t, .distantPast)
        on = true
        gps(true)
        chip.follow { [weak self] in self?.heard($0) }
        watching = Task { [weak self] in
            while !Task.isCancelled, let sleep = self?.sleep {       // in a garage GPS may say nothing at all
                await sleep(15)
                guard !Task.isCancelled else { return }
                self?.check()
            }
        }
    }

    private func heard(_ new: Riding) {
        guard on else { return }
        if riding == .car { inCar = now() }   // until this moment
        riding = new
        check()
    }

    /// What to say of where GPS has it now. Nil: nothing, since it's too soon after the last, or it's over.
    func took(_ fix: Fix) -> (speed: Double?, car: Bool)? {
        guard on else { return nil }
        let t = now(), here = CLLocation(latitude: fix.lat, longitude: fix.lon)
        if spot.map({ here.distance(from: $0) > max(LiveDrive.stuckMeters, fix.acc) }) ?? true { (spot, moved) = (here, t) }
        if riding != .bike, let speed = fix.speed, speed >= LiveDrive.fast { inCar = t }
        check()
        guard on, fix.at.timeIntervalSince(last) >= (power().saves == .nothing ? LiveDrive.every : LiveDrive.everyLow) else { return nil }
        last = fix.at
        return (fix.speed, t.timeIntervalSince(inCar) <= LiveDrive.onFoot)
    }

    /// Whether it still is one.
    func check() {
        guard on else { return }
        let t = now()
        if riding == .car { inCar = t }
        let gone = t.timeIntervalSince(inCar) > (riding == .foot ? LiveDrive.onFoot : LiveDrive.parked)
        guard !isAllowed || riding == .bike || gone || t.timeIntervalSince(moved) > LiveDrive.stuck else { return }
        stop()
        over?()
    }

    /// Off, at once and with nothing said.
    func stop() {
        asking?.cancel()
        isAsking = false
        guard on else { return }
        watching?.cancel()
        chip.follow(nil)
        gps(false)
        on = false
    }
}
