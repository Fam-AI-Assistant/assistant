// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import BackgroundTasks
import UIKit
import UserNotifications

/// What came with the app when it was put on: Apple's papers for it. An app from Apple's store has none.
enum AppPapers {
    static var data: Data? { Bundle.main.url(forResource: "embedded", withExtension: "mobileprovision").flatMap { try? Data(contentsOf: $0) } }

    /// When iOS stops opening this app, and whether that's a free account's week.
    struct End: Equatable {
        let at: Date
        let week: Bool
    }

    static let end = end(data)

    /// The papers are signed around a plain list, which is all that's read here.
    static func end(_ papers: Data?) -> End? {
        guard let papers, let from = papers.range(of: Data("<?xml".utf8)),
              let to = papers.range(of: Data("</plist>".utf8), in: from.lowerBound..<papers.endIndex),
              let said = try? PropertyListSerialization.propertyList(from: papers[from.lowerBound..<to.upperBound], format: nil) as? [String: Any],
              let at = said["ExpirationDate"] as? Date else { return nil }
        let made = said["CreationDate"] as? Date
        return End(at: at, week: made.map { at.timeIntervalSince($0) < 8 * 86_400 } ?? false)
    }
}

/// iOS's own list of notifications that are still to come up. Tests hand in their own.
struct Ringer {
    var allowed: () async -> Bool
    /// Those waiting to ring: each one's key, and its words as they'd be shown.
    var waiting: () async -> [String: String]
    /// Whether iOS took it. One with the same key takes the place of the last.
    var ring: (_ one: Coming, _ after: TimeInterval) async -> Bool
    /// They don't ring after all. Nil: none of them.
    var cancel: ([String]?) async -> Void
    /// Takes down those that have rung.
    var take: ([String]) -> Void

    static let live = Ringer(
        allowed: Notices.live.allowed,
        waiting: {
            let all = await UNUserNotificationCenter.current().pendingNotificationRequests()
            return Dictionary(all.compactMap { r in key(r).map { ($0, Coming.words(r.content.title, r.content.body)) } }, uniquingKeysWith: { $1 })
        },
        ring: { one, after in
            let what = UNMutableNotificationContent(), about = TappedPush.reminder(one.key)
            (what.title, what.body, what.sound, what.userInfo) = (one.called, one.text, .default, about.info)
            let when = UNTimeIntervalNotificationTrigger(timeInterval: after, repeats: false)
            return (try? await UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: about.name, content: what, trigger: when))) != nil
        },
        cancel: { keys in
            let center = UNUserNotificationCenter.current()
            let all = await center.pendingNotificationRequests()
            center.removePendingNotificationRequests(withIdentifiers: all.filter { r in key(r).map { keys?.contains($0) ?? true } ?? false }.map(\.identifier))
        },
        take: { UNUserNotificationCenter.current().removeDeliveredNotifications(withIdentifiers: $0.map { TappedPush.reminder($0).name }) })

    private static func key(_ r: UNNotificationRequest) -> String? {
        if case .reminder(let key) = TappedPush(r.content.userInfo) { return key } else { return nil }
    }
}

extension Coming {
    var called: String { title.isEmpty ? "Reminder" : title }
    var words: String { Coming.words(called, text) }
    static func words(_ title: String, _ text: String) -> String { "\(title)\n\(text)" }
}

/// What reaches them with the app closed and no push from Apple, which an app
/// made with a free Apple account can't have:
///
///   reminders   the Mac hands over what's coming up in the next week, and the
///               phone rings each one itself, with no signal needed. The Mac is
///               told which ones it holds (POST /holding), and emails the rest
///   a check     iOS lets a closed app look now and then: when it likes, maybe
///               hours apart, and never once the app has been swiped away. So
///               nothing counts on it
///   the date    a free account's app runs out after a week. The Mac is told
///               when, and reminds them the day before
///
/// With a paid account it's all the same, but for the date.
@MainActor
final class FreeAlerts {
    /// How soon iOS is asked for the next check. It decides.
    static let soonest: TimeInterval = 30 * 60
    /// The Mac's clock may be a little ahead of this one.
    static let apart: TimeInterval = 120
    /// How long one that has rung is remembered.
    static let kept: TimeInterval = 8 * 86_400
    /// How long a check may take. iOS gives about half a minute.
    static let checkMost: TimeInterval = 20
    static var checkName: String { "\(Bundle.main.bundleIdentifier ?? "assistant").check" }

    private let settings: SettingsStore
    private let inbox: Inbox
    private let ringer: Ringer
    private let saved: UserDefaults
    private let ends: Int
    private let now: () -> Date
    private let sleep: (Double) async -> Void
    /// Whether what's new is still being put up.
    var isShowing: () -> Bool = { false }
    /// What else a check is good for.
    var alsoWakes: () async -> Void = {}
    private var waking = false

    /// Each one this phone holds or has rung, and when.
    private var times: [String: Double]
    /// The last the Mac heard. Nil: it has to be told again, changed or not.
    private var told: [String]?
    private var takenDown: Set<String> = []
    private var whose: Data?
    private var running: Task<Void, Never>?
    private var again = false

    init(settings: SettingsStore, inbox: Inbox, ringer: Ringer = .live, saved: UserDefaults = .standard, end: AppPapers.End? = AppPapers.end,
         now: @escaping () -> Date = { Date() },
         sleep: @escaping (Double) async -> Void = { try? await Task.sleep(nanoseconds: UInt64($0 * 1e9)) }) {
        (self.settings, self.inbox, self.ringer, self.saved, self.now, self.sleep) = (settings, inbox, ringer, saved, now, sleep)
        ends = end.map { Int($0.at.timeIntervalSince1970) } ?? 0
        times = saved.dictionary(forKey: "ringing") as? [String: Double] ?? [:]
        whose = settings.pairing?.key
        inbox.rang = { [weak self] in self?.rang($0) ?? false }
        inbox.came.append { [weak self] in self?.look() }
    }

    /// This phone rang that one itself, or is about to.
    func rang(_ key: String) -> Bool { times[key].map { $0 <= now().timeIntervalSince1970 + FreeAlerts.apart } ?? false }

    /// The app is on the screen again, or iOS has woken it. The Mac counts a
    /// phone's word for three days, so it's given again each time.
    func woke() {
        told = nil
        look()
    }

    /// Makes what rings match the list. One at a time, and once more if something came meanwhile.
    func look() {
        again = true
        guard running == nil else { return }
        running = Task {
            while again {
                again = false
                await match()
            }
            running = nil
        }
    }

    private func match() async {
        if whose != inbox.whose {
            // Not known yet isn't another one (PushManager.look).
            let had = whose != nil
            (whose, told, takenDown) = (inbox.whose, nil, [])
            if had {
                keep([:])
                await ringer.cancel(nil)
            }
        }
        guard let mine = whose else { return }
        let allowed = await ringer.allowed(), at = now().timeIntervalSince1970
        var holds = await ringer.waiting()
        if !allowed || inbox.knowsComing {
            let coming = allowed ? inbox.coming : []
            // One whose time is just coming is left to ring.
            let gone = Set(holds.keys).subtracting(coming.map(\.key))
            if !gone.isEmpty { await ringer.cancel(Array(gone)) }
            for r in coming where r.at > at + 1 && holds[r.key] != r.words { _ = await ringer.ring(r, r.at - at) }
            holds = await ringer.waiting()
            guard mine == inbox.whose else { return again = true }
            var next = times.filter { ($0.value <= at || holds[$0.key] != nil) && $0.value > at - FreeAlerts.kept }
            for r in coming where holds[r.key] != nil { next[r.key] = r.at }
            keep(next)
            inbox.rangHere()
        }
        let read = Set(inbox.messages.filter(\.read).compactMap(\.reminder)).subtracting(takenDown)
        if !read.isEmpty {
            ringer.take(Array(read))
            takenDown.formUnion(read)
        }
        await tell(holds.keys.sorted(), mine)
    }

    private func keep(_ next: [String: Double]) {
        guard next != times else { return }
        times = next
        saved.set(next, forKey: "ringing")
    }

    private func tell(_ holds: [String], _ mine: Data) async {
        for n in 1...4 {
            guard told != holds, !again, mine == inbox.whose, settings.mayAsk, let client = settings.makeClient() else { return }
            do {
                try await client.holding(holds, ends: ends)
                if mine == inbox.whose, !again { told = holds }       // woken meanwhile: it hears that too
                return
            } catch let e as DoorError {
                if e == .notPaired { return settings.saw(e) }
                guard e == .noAnswer || e == .went(wrong: 503) else { return }      // said again the next time the app wakes
            } catch { return }
            await sleep(pow(2, Double(n)))
        }
    }

    // MARK: looking with the app closed

    /// Before launching ends, or iOS won't have it.
    func register() {
        BGTaskScheduler.shared.register(forTaskWithIdentifier: FreeAlerts.checkName, using: .main) { task in
            MainActor.assumeIsolated {
                self.settings.load()          // iOS may have started the app for this alone, before the phone was unlocked
                self.plan()
                let check = Task { task.setTaskCompleted(success: await self.check()) }
                task.expirationHandler = { check.cancel() }
            }
        }
        NotificationCenter.default.addObserver(forName: UIApplication.didEnterBackgroundNotification, object: nil, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated { self?.plan() }
        }
    }

    private func plan() {
        guard settings.mayAsk else { return }
        let next = BGAppRefreshTaskRequest(identifier: FreeAlerts.checkName)
        next.earliestBeginDate = now().addingTimeInterval(FreeAlerts.soonest)
        try? BGTaskScheduler.shared.submit(next)
    }

    /// Asks once what's new, puts it up, and says what's held. Whether the Mac answered.
    func check() async -> Bool {
        settings.load()
        waking = true
        Task {
            await alsoWakes()
            waking = false
        }
        guard settings.mayAsk, let client = settings.makeClient() else { return false }
        do {
            try await inbox.refresh(client)
            settings.saw(nil)
        } catch {
            if error as? DoorError == .notPaired { settings.saw(.notPaired) }
            return false
        }
        woke()
        var waited = 0.0
        while running != nil || waking || isShowing() || inbox.isTelling, waited < FreeAlerts.checkMost, !Task.isCancelled {
            await sleep(0.2)
            waited += 0.2
        }
        return true
    }
}

extension BridgeClient {
    /// POST /holding: every reminder this phone rings by itself, and when the app runs out (0: it doesn't).
    func holding(_ keys: [String], ends: Int) async throws {
        struct Said: Encodable { let reminders: [String], ends: Int }
        _ = try await ask("POST", "/holding", body: try JSONEncoder().encode(Said(reminders: keys, ends: ends)))
    }
}
