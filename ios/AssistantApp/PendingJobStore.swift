// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import Foundation

/// A message that isn't over: on its way, being answered, or stopped somewhere
/// and waiting for its owner to say what to do with it.
struct Pending: Codable, Equatable, Identifiable {
    /// Why it's waiting for them. Nothing here is ever sent again by itself.
    enum Why: String, Codable {
        /// The Mac doesn't have it, as far as anybody knows.
        case notSent
        /// The microphone was taken, or the app was put away, in the middle.
        case cutOff
        /// The Mac couldn't make out any words.
        case noWords
        /// The Mac had it and stopped in the middle. Part of it may be done.
        case lost
        case tooLong

        var words: String {
            switch self {
            case .notSent: return "This didn't get to your Mac, as far as this phone knows."
            case .cutOff: return "You were cut off, so this wasn't sent."
            case .noWords: return "No words could be made out."
            case .lost: return "Your Mac didn't finish this, or can't say. Part of it may have been done."
            case .tooLong: return "This is too long to send at once."
            }
        }

        /// Whether the Mac may have started on it, so that sending it again is a new message.
        var isNew: Bool { self == .lost }
    }

    let id: String
    let at: Date
    /// Nil until the Mac has made out what was said.
    var words: String?
    var seconds = 0.0
    /// How much of that was talking.
    var spoken = 0.0
    /// Whether the answer is to be heard.
    var sound = false
    /// Asked with headphones in.
    var inEars = false
    /// Not a message: it asks what background jobs have finished.
    var tells = false
    /// It has a photo with it (KeptSpeech).
    var photo: Bool?
    var why: Why?
}

/// All of those, in a file, so closing the app loses none of them.
@MainActor
final class PendingStore {
    static let kept: TimeInterval = 3 * 86_400
    /// The Mac knows a message by its id for a day. Past this, the same id could do it twice.
    static let sameId: TimeInterval = 20 * 3600

    private(set) var all: [Pending] = []
    /// It's there and can't be read yet: the phone hasn't been unlocked since it
    /// started. Nobody knows what's in it, so nothing is tidied or written over.
    private(set) var waiting = false
    private let file: URL?

    static let live = PendingStore(file: OwnFolder.make("messages")?.appendingPathComponent("waiting.json"))

    init(file: URL?, now: Date = Date()) {
        self.file = file
        load(now: now)
    }

    func load(now: Date = Date()) {
        waiting = false
        guard let file, FileManager.default.fileExists(atPath: file.path) else { return }
        guard let data = try? Data(contentsOf: file) else {
            waiting = true
            return
        }
        let got = (try? JSONDecoder().decode([Pending].self, from: data)) ?? []
        all = got.filter { p in now.timeIntervalSince(p.at) < PendingStore.kept && self[p.id] == nil } + all
    }

    subscript(id: String) -> Pending? { all.first { $0.id == id } }

    func put(_ p: Pending) {
        if let i = all.firstIndex(where: { $0.id == p.id }) { all[i] = p } else { all.append(p) }
        save()
    }

    func drop(_ id: String) {
        all.removeAll { $0.id == id }
        save()
    }

    func empty() {
        all = []
        save()
    }

    private func save() {
        guard !waiting else { return }
        if let file, let data = try? JSONEncoder().encode(all) { _ = OwnFolder.write(data, to: file) }
    }
}
