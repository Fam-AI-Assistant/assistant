// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import UIKit
import UserNotifications

/// Putting a notification up and taking it down. Tests hand in their own.
struct Notices {
    var mayAsk: () async -> Bool
    var ask: () async -> Bool
    var allowed: () async -> Bool
    /// Whether iOS took it.
    var put: (_ about: TappedPush, _ title: String, _ text: String) async -> Bool
    /// Takes down those about these, whoever put them up. Nil: every one there is.
    var take: ([TappedPush]?) -> Void
    /// What those that are up are about, whoever put them up.
    var there: () async -> [TappedPush]

    static let live = Notices(
        mayAsk: { await UNUserNotificationCenter.current().notificationSettings().authorizationStatus == .notDetermined },
        ask: { (try? await UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound])) ?? false },
        allowed: { [.authorized, .provisional, .ephemeral].contains(await UNUserNotificationCenter.current().notificationSettings().authorizationStatus) },
        put: { about, title, text in
            let what = UNMutableNotificationContent()
            (what.title, what.body, what.sound, what.userInfo) = (title, text, .default, about.info)
            return (try? await UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: about.name, content: what, trigger: nil))) != nil
        },
        take: { gone in
            guard let gone else { return UNUserNotificationCenter.current().removeAllDeliveredNotifications() }
            // By what each is about: one the Mac pushed has a name of Apple's.
            UNUserNotificationCenter.current().getDeliveredNotifications { up in
                let names = up.map(\.request).filter { r in TappedPush(r.content.userInfo).map(gone.contains) ?? false }.map(\.identifier)
                if !names.isEmpty { UNUserNotificationCenter.current().removeDeliveredNotifications(withIdentifiers: names) }
            }
        },
        there: { await UNUserNotificationCenter.current().deliveredNotifications().compactMap { TappedPush($0.request.content.userInfo) } })
}

/// Everything about notifications: asking to show them, putting up what's new,
/// taking down what has been read, and where a tap goes.
///
/// With the app open, what's new comes over /feed. With it closed, an app made
/// with a free Apple account can't be reached: it rings reminders by itself
/// (FreeAlerts.swift), and the Mac's email is what tells them the rest. With a
/// paid one the Mac can push once it has Apple's key, and says so ("push" in
/// /me): only then does this phone ask Apple for an address and give it to the
/// Mac. Apple takes a push for a phone that shows none, so with notifications
/// off the Mac is given no address, and emails instead.
@MainActor
final class PushManager: NSObject, ObservableObject {
    /// More than this at once is one notification that says how many.
    static let most = 3

    /// Nil until it's known.
    @Published private(set) var allowed: Bool?

    private let settings: SettingsStore
    private let inbox: Inbox
    private let notices: Notices
    private let register: @MainActor () -> Void
    /// Where a tap goes.
    var open: ((TappedPush) -> Void)?
    /// The list itself is on the screen.
    var isUp: () -> Bool = { false }
    /// Nothing may make a sound now: they're talking.
    var hush: () -> Bool = { false }
    private var up: Set<String> = []
    /// When each was put up here: the Mac's push about the same thing may be a moment behind.
    private var putAt: [String: Date] = [:]
    /// Read, and taken down. Some may have been up since before iOS last closed the app.
    private var down: Set<String> = []
    private var whose: Data?
    private var showing: Task<Void, Never>?
    private var asked = false
    private var address: Data?
    private var gave: (address: Data, to: Data)?

    init(settings: SettingsStore, inbox: Inbox, notices: Notices = .live,
         register: @escaping @MainActor () -> Void = { UIApplication.shared.registerForRemoteNotifications() }) {
        self.settings = settings
        self.inbox = inbox
        self.notices = notices
        self.register = register
        whose = settings.pairing?.key
        super.init()
        inbox.came.append { [weak self] in self?.look() }
    }

    /// The app is on the screen and the Mac has answered.
    func cameBack() async {
        guard settings.me != nil, settings.mayAsk else { return }
        if !asked, await notices.mayAsk() {
            asked = true
            _ = await notices.ask()
        }
        allowed = await notices.allowed()
        if settings.me?.push == true {
            gave = nil                                                // said again: the Mac may have had no luck with it, or dropped it
            if allowed == true { register() } else { got(Data()) }
        }
        look()
    }

    /// Puts up what's new, and takes down what's read. One at a time, so nothing goes up twice.
    func look() {
        if whose != inbox.whose {
            // Not known yet isn't another one: nothing of theirs is up from before the phone was unlocked.
            if whose != nil { notices.take(nil) }
            (whose, up, down, putAt) = (inbox.whose, [], [], [:])
        }
        let read = Set(inbox.messages.filter(\.read).map(\.id))
        let gone = up.subtracting(inbox.unread.map(\.id)).union(read.subtracting(down))
        if !gone.isEmpty {
            notices.take(gone.map { .message($0) })
            up.subtract(gone)
        }
        down = read
        guard showing == nil, !inbox.news.isEmpty else { return }
        showing = Task {
            while case let news = inbox.news, !news.isEmpty {
                guard await show(news) else { break }
            }
            showing = nil
        }
    }

    /// Whether they were shown.
    private func show(_ news: [Message]) async -> Bool {
        if !isUp() {
            guard await notices.allowed() else { return false }       // the first screen says so all the same
            let there = await notices.there()                         // the Mac pushed it while the app was closed
            up.formUnion(news.map(\.id).filter { there.contains(.message($0)) })
            let news = news.filter { !there.contains(.message($0.id)) }
            if news.count > PushManager.most {
                guard await notices.put(.message(news[0].id), "\(news.count) new messages", news[0].title) else { return false }
                up.insert(news[0].id)
                for m in news { putAt[m.id] = Date() }
            } else {
                for m in news.reversed() {
                    guard await notices.put(.message(m.id), m.title.isEmpty ? settings.assistant : m.title, m.body) else { return false }
                    up.insert(m.id)
                    putAt[m.id] = Date()
                }
            }
        }
        inbox.shown(news.map(\.id))
        return true
    }

    /// What came of something they asked from outside the app. Not what it says: the phone may be lying on a table.
    func answered(_ id: String, _ how: Conversation.Outside) async -> Bool {
        guard await notices.allowed() else { return false }
        let words: String
        switch how {
        case .answer, .inside: words = "Your answer's ready."
        case .question: words = "It needs a yes or no from you."
        case .later, .no: words = "Open the app to see how it went."
        }
        return await notices.put(.answer(id), settings.assistant, words)
    }

    /// Whether what's new is still being put up.
    var isShowing: Bool { showing != nil }

    func canTell() async -> Bool { await notices.allowed() }

    // MARK: pushes, with a paid Apple account

    /// How one that comes while the app is open is shown. A push about what's
    /// already in front of them isn't: the app said it first, or is about to.
    func shows(_ about: TappedPush?, pushed: Bool) -> UNNotificationPresentationOptions {
        if pushed {
            switch about {
            case .job: return []                                      // the conversation tells them
            case .message(let id):
                if isUp() { return [] }
                // A reminder that comes again, minutes later, is meant to be heard again.
                if let at = putAt[id], Date().timeIntervalSince(at) < 60 { return [] }
            default: break
            }
        }
        return hush() ? [.banner, .list] : [.banner, .list, .sound]
    }

    /// Apple's address for this app on this phone. Empty: none, for now.
    func got(_ address: Data) {
        self.address = address
        give()
    }

    private func give() {
        guard let address, let whose = settings.pairing?.key, settings.me?.push == true, settings.mayAsk, let client = settings.makeClient(),
              gave?.address != address || gave?.to != whose else { return }
        gave = (address, whose)
        Task {
            do { try await client.pushesTo(address, test: PushManager.isTest(AppPapers.data)) } catch {
                if gave?.address == address { gave = nil }            // given again the next time the app is opened
            }
        }
    }

    /// Whether Apple's test server is the one that reaches this copy. One put on
    /// from Xcode says so in its papers, and one from Apple's store has none.
    static func isTest(_ profile: Data?) -> Bool {
        guard let profile, let key = profile.range(of: Data("<key>aps-environment</key>".utf8)) else { return false }
        return profile[key.upperBound...].prefix(80).range(of: Data("development".utf8)) != nil
    }
}

// The kind with a completion handler on purpose: iOS calls the other kind back
// off the main thread, which has crashed apps.
extension PushManager: UNUserNotificationCenterDelegate {
    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                            withCompletionHandler done: @escaping (UNNotificationPresentationOptions) -> Void) {
        let about = TappedPush(notification.request.content.userInfo), pushed = notification.request.trigger is UNPushNotificationTrigger
        DispatchQueue.main.async { MainActor.assumeIsolated { done(self.shows(about, pushed: pushed)) } }
    }

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                            withCompletionHandler done: @escaping () -> Void) {
        let tapped = response.actionIdentifier == UNNotificationDefaultActionIdentifier
        let about = tapped ? TappedPush(response.notification.request.content.userInfo) : nil
        DispatchQueue.main.async {
            MainActor.assumeIsolated {
                if let about { self.open?(about) }
                done()
            }
        }
    }
}

/// Only for what iOS tells an app no other way.
final class AppDelegate: NSObject, UIApplicationDelegate {
    func application(_ application: UIApplication, didFinishLaunchingWithOptions options: [UIApplication.LaunchOptionsKey: Any]?) -> Bool {
        UNUserNotificationCenter.current().delegate = Parts.shared.push       // before launching ends, or a tap that opened the app is lost
        Parts.shared.free.register()
        Parts.shared.location.start()         // before launching ends too: iOS may have started the app because the phone moved
        return true
    }

    func application(_ application: UIApplication, didRegisterForRemoteNotificationsWithDeviceToken address: Data) {
        Parts.shared.push.got(address)
    }
}

extension BridgeClient {
    /// POST /push: where Apple takes a push for this phone, or nothing when it shows none. Only asked of a Mac that says it can push.
    func pushesTo(_ address: Data, test: Bool) async throws {
        struct Said: Encodable { let address: String, test: Bool }
        let said = Said(address: address.map { String(format: "%02x", $0) }.joined(), test: test)
        _ = try await ask("POST", "/push", body: try JSONEncoder().encode(said))
    }

    /// POST /card: where a push for this job's card goes.
    func card(_ job: String, _ address: String) async throws {
        _ = try await ask("POST", "/card", body: try JSONEncoder().encode(["job": job, "address": address]))
    }
}
