// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import Foundation

/// One line of the conversation, as the Mac keeps it (GET /thread).
struct Entry: Codable, Equatable {
    let at: Double
    let from_assistant: Bool
    let text: String
    let device: String?
    let kind: String?
    /// Which message it belongs to.
    let message: String?
}

struct ThreadPage: Codable, Equatable {
    let entries: [Entry]
    let more: Bool
}

/// A message that's under way on this phone, or one that stopped.
struct Turn: Equatable, Identifiable {
    struct Piece: Equatable {
        let mine: Bool
        let words: String
    }
    enum State: Equatable {
        case sending
        /// The Mac has it.
        case working
        case over(Ending)
        case waits(Pending.Why)
    }

    let id: String
    let at: Date
    var pieces: [Piece]
    var spoken: Bool
    /// Asking what's finished, which shows nothing until there's something to tell.
    var tells = false
    var photo = false
    /// It says where somebody is, so it's on this screen for a while and kept nowhere.
    var isPrivate = false
    var state = State.sending

    var isOn: Bool { state == .sending || state == .working }
    var shows: Bool { !tells || pieces.contains { !$0.mine } }
}

/// The conversation this phone is in, a page at a time. The Mac has it: the app
/// keeps none of it once it's closed.
struct ConversationThread: Equatable {
    struct Row: Equatable, Identifiable {
        let id: String
        let entry: Entry
    }

    private(set) var entries: [Entry] = []
    /// There's more before what's here.
    private(set) var more = false
    private(set) var loaded = false

    /// The newest page. What was here before it stays, unless more was said
    /// since than fits a page: then there'd be a hole nobody could see.
    mutating func newest(_ page: ThreadPage) {
        loaded = true
        if let first = page.entries.first, let last = entries.last, first.at <= last.at {
            entries = entries.filter { $0.at < first.at } + page.entries
        } else {
            (entries, more) = (page.entries, page.more)
        }
    }

    /// The page before the first one here.
    mutating func older(_ page: ThreadPage) {
        let first = entries.first?.at ?? .infinity
        entries = page.entries.filter { $0.at < first } + entries
        more = page.more && !page.entries.isEmpty
    }

    func has(_ message: String) -> Bool { entries.contains { $0.message == message } }

    /// Without what a message still on the screen is showing itself.
    func rows(besides turns: [Turn]) -> [Row] {
        let shown = Set(turns.map(\.id))
        var same: [Double: Int] = [:]
        return entries.compactMap { e in
            same[e.at, default: 0] += 1
            if let m = e.message, shown.contains(m) { return nil }
            return Row(id: "\(e.at)-\(same[e.at]!)", entry: e)
        }
    }

    /// The Mac's own mark on an answer somebody stopped.
    static let cutOff = " [cut off]"
}
