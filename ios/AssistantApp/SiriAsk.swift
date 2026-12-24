// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import Foundation

/// A question asked through Siri, Shortcuts or Spotlight, with the app closed.
/// It's a message like any other: it's in the conversation, and what this line
/// may do is up to the Mac.
@MainActor
struct SiriAsk {
    enum Said: Equatable {
        /// The answer. Siri then listens for the next question.
        case answer(String)
        /// Nothing more to say here.
        case over(String)
    }

    /// iOS gives a question from Siri about half a minute in all.
    static let waits: TimeInterval = 18
    static let reaches: TimeInterval = 4
    /// As much of an answer as Siri reads out.
    nonisolated static let most = 700
    static let next = "Anything else?"

    let settings: SettingsStore
    let talk: Conversation
    let push: PushManager

    func ask(_ words: String) async -> Said {
        settings.load()
        guard settings.pairing != nil else { return .over(settings.waiting ? ContentView.locked : "This phone isn't added to your Mac yet. Open the app first.") }
        guard talk.asking == nil else { return .over("It asked you something first. Open the app to answer.") }
        guard talk.mic == .shut else { return .over("You're already talking to it.") }
        guard let client = settings.makeClient() else { return .over(DoorError.trouble.words) }
        // Found out first: a question that can't get there is said so at once, and isn't left behind.
        do { _ = try await client.me(within: SiriAsk.reaches) } catch {
            let why = error as? DoorError ?? .noAnswer
            settings.saw(why)
            return .over(why.words)
        }
        settings.saw(nil)
        let tells = await push.canTell()
        let how = await talk.ask(words, within: SiriAsk.waits) { [push, talk] id, how in
            guard !talk.onScreen else { return }                 // it's right there
            Task { _ = await push.answered(id, how) }
        }
        switch how {
        case .answer(let words): return .answer(SiriAsk.short(words))
        case .question(let words): return .over("It needs a yes or no first: \(words) Open the app to answer.")
        case .inside: return .over("That's only shown in the app. Open it to see.")
        case .later: return .over(tells ? "Still working on it. You'll get a notification when it's done." : "Still working on it. The answer will be in the app.")
        case .no: return .over("That didn't work out. Open the app to see it.")
        }
    }

    /// Whole sentences, up to as much as anybody wants read to them.
    nonisolated static func short(_ words: String, most: Int = SiriAsk.most) -> String {
        let words = words.trimmingCharacters(in: .whitespacesAndNewlines)
        guard words.count > most else { return words }
        var kept = ""
        words.enumerateSubstrings(in: words.startIndex..., options: .bySentences) { sentence, _, _, stop in
            if let sentence, (kept + sentence).count <= most { kept += sentence } else { stop = true }
        }
        if kept.isEmpty { kept = String(words.prefix(most)).components(separatedBy: " ").dropLast().joined(separator: " ") + "\u{2026}" }
        return kept.trimmingCharacters(in: .whitespaces) + " The rest is in the app."
    }

    nonisolated private static let noes: Set<String> = [
        "no", "nope", "nah", "nothing", "nothing else", "that's all", "that's it", "that is all", "i'm good", "i'm done", "all set", "done",
        "stop", "cancel", "never mind", "nevermind", "not right now", "bye", "goodbye"]

    /// Whether that was all they said to "Anything else?". "No, add milk" is a question of its own.
    nonisolated static func isNo(_ words: String) -> Bool {
        var all = words.lowercased().replacingOccurrences(of: "\u{2019}", with: "'")
            .components(separatedBy: CharacterSet.letters.union(CharacterSet(charactersIn: "'")).inverted).filter { !$0.isEmpty }
        if all.suffix(2) == ["thank", "you"] { all.removeLast(2) } else if all.count > 1, all.last == "thanks" { all.removeLast() }
        return noes.contains(all.joined(separator: " "))
    }
}
