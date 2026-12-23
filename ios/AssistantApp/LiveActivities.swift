// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import ActivityKit
import Combine
import Foundation

/// The cards of one kind that iOS has up for this app. Tests hand in their own.
@MainActor
struct Cards<About: ActivityAttributes & SendableMetatype> {
    struct Up {
        let id: String
        let about: About
    }

    var allowed: () -> Bool
    /// `pushed`: the Mac will push the changes. Gives its id.
    var start: (_ about: About, _ state: About.ContentState, _ sure: TimeInterval, _ pushed: Bool) throws -> String
    /// Told where a push to change it goes, each time that's new.
    var listen: (_ id: String, _ push: @escaping (String) -> Void) -> Void
    /// `rings`: a title and a line, for a change they should notice.
    var change: (_ id: String, _ state: About.ContentState, _ sure: TimeInterval, _ rings: (String, String)?) async -> Void
    /// It stays on the lock screen this long yet.
    var end: (_ id: String, _ state: About.ContentState?, _ stays: TimeInterval) async -> Void
    var all: () -> [Up]

    static var live: Cards {
        func find(_ id: String) -> Activity<About>? { Activity<About>.activities.first { $0.id == id } }
        func what(_ state: About.ContentState, _ sure: TimeInterval) -> ActivityContent<About.ContentState> {
            ActivityContent(state: state, staleDate: Date().addingTimeInterval(sure))
        }
        return Cards(
            allowed: { ActivityAuthorizationInfo().areActivitiesEnabled },
            start: { about, state, sure, pushed in
                try Activity.request(attributes: about, content: what(state, sure), pushType: pushed ? .token : nil).id
            },
            listen: { id, push in
                guard let card = find(id) else { return }
                Task { for await address in card.pushTokenUpdates { push(address.map { String(format: "%02x", $0) }.joined()) } }
            },
            change: { id, state, sure, rings in
                await find(id)?.update(what(state, sure), alertConfiguration: rings.map {
                    AlertConfiguration(title: "\($0.0)", body: "\($0.1)", sound: .default)
                })
            },
            end: { id, state, stays in
                await find(id)?.end(state.map { what($0, 4 * 3600) }, dismissalPolicy: stays > 0 ? .after(Date().addingTimeInterval(stays)) : .immediate)
            },
            all: { Activity<About>.activities.filter { $0.activityState == .active || $0.activityState == .stale }.map { Up(id: $0.id, about: $0.attributes) } })
    }
}

/// The card for a background job. The Mac moves it along by pushes while the app
/// is closed, so without those there's none: it would only stand there saying
/// something old. iOS lets an app start one only while it's open.
@MainActor
final class JobCards {
    static let sure: TimeInterval = 15 * 60

    private let settings: SettingsStore
    private let cards: Cards<JobActivity>
    private let sleep: (Double) async -> Void
    private var said: BridgeClient.Feed.Working?
    private var heard = false
    private var listening: Set<String> = []
    private var whose: Data?
    private var watch: [AnyCancellable] = []

    init(settings: SettingsStore, cards: Cards<JobActivity>? = nil,
         sleep: @escaping (Double) async -> Void = { try? await Task.sleep(nanoseconds: UInt64($0 * 1e9)) }) {
        self.settings = settings
        self.cards = cards ?? .live
        self.sleep = sleep
        whose = settings.pairing?.key
        watch = [settings.$held.sink { [weak self] held in MainActor.assumeIsolated { self?.pairedAs(held.pairing?.key) } },
                 settings.$me.receive(on: DispatchQueue.main).sink { [weak self] _ in Task { @MainActor in await self?.settle() } }]
    }

    /// Another Mac, or none any more: no name of its jobs stays on the lock screen.
    private func pairedAs(_ key: Data?) {
        guard key != whose else { return }
        let known = whose != nil
        (whose, said, heard) = (key, nil, false)
        guard known else { return }           // it only couldn't be read until now
        Task { for up in cards.all() { await cards.end(up.id, nil, 0) } }
    }

    /// What's running now, each time the Mac says.
    func took(_ job: BridgeClient.Feed.Working?) async {
        (said, heard) = (job, true)
        await settle()
    }

    private func settle() async {
        guard heard, let me = settings.me else { return }       // whether it can push isn't known yet
        for up in cards.all() where me.push != true || up.about.job != said?.id { await cards.end(up.id, nil, 0) }
        // Looked at again after the waiting: the Mac may have said something else meanwhile.
        guard settings.me?.push == true, let job = said else { return }
        if !cards.all().contains(where: { $0.about.job == job.id }), cards.allowed() {
            let state = JobActivity.ContentState(name: job.name, state: "running", since: job.since, more: job.more ?? 0)
            _ = try? cards.start(JobActivity(assistant: settings.assistant, job: job.id), state, JobCards.sure, true)
        }
        // Also one from before iOS last closed the app.
        for up in cards.all() where listening.insert(up.id).inserted {
            cards.listen(up.id) { [weak self] address in Task { @MainActor in await self?.give(up, address) } }
        }
    }

    /// Without this the Mac can't say on the card that the job is over, so it's tried until it's there.
    private func give(_ card: Cards<JobActivity>.Up, _ address: String) async {
        let mine = whose
        for failures in 1...8 {
            guard mine == whose, cards.all().contains(where: { $0.id == card.id }), let client = settings.makeClient() else { return }
            if (try? await client.card(card.about.job, address)) != nil { return }
            await sleep(min(60, pow(2, Double(failures))))
        }
    }
}
