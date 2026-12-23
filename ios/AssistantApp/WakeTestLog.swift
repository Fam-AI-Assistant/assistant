// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import Foundation

/// How well the name works in their own rooms: how often it woke, nearly woke,
/// was wrong or was missed. A few numbers each and never a word, kept in memory
/// until the Mac has them (assistant/wake_word.py reads them out).
@MainActor
final class WakeTestLog {
    struct Event: Encodable, Equatable {
        enum What: String, Encodable { case woke, nearly, wrong, missed }
        let at: Double
        let what: What
        /// How sure the listener was, 0 to 1.
        let sure: Double
        /// What the second check heard (WakeName.check).
        let check: String
        let locked: Bool
    }

    /// As many as the Mac takes at once.
    static let most = 100
    /// This many are worth a request of their own.
    static let enough = 20

    private(set) var events: [Event] = []
    private var sending = false

    func add(_ e: Event) {
        events.append(e)
        if events.count > WakeTestLog.most { events.removeFirst(events.count - WakeTestLog.most) }
    }

    /// Hands them over. What the Mac didn't take waits for the next time, unless it never will.
    func send(_ client: BridgeClient?) async {
        guard let client, !events.isEmpty, !sending else { return }
        sending = true
        defer { sending = false }
        let these = events
        do { try await client.woke(these) } catch {
            guard case .went(wrong: 400)? = error as? DoorError else { return }
        }
        // Some more may have come meanwhile, and pushed the oldest of these out.
        if let last = these.last, let i = events.lastIndex(of: last) { events.removeFirst(i + 1) }
    }
}
