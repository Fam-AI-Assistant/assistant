// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import ActivityKit
import Foundation

/// The card on the lock screen and in the Dynamic Island for something said with
/// the Action Button. iOS wants one there for as long as the microphone is open
/// with the app put away. The app starts and changes it (ActionTalk.swift), and
/// the widgets' half draws it. Never a word of what was said, or of the answer.
struct TalkActivity: ActivityAttributes {
    enum Phase: String, Codable, CaseIterable {
        case listening, working, asks, speaking, ready, nothing, failed

        /// Nothing more happens by itself.
        var isOver: Bool { ![.listening, .working, .asks, .speaking].contains(self) }
        var counts: Bool { self == .listening || self == .working }

        var title: String {
            switch self {
            case .listening: return "Listening"
            case .working: return "Working on it"
            case .asks: return "It needs a yes or no"
            case .speaking: return "Answering"
            case .ready: return "Your answer's ready"
            case .nothing: return "Nothing was sent"
            case .failed: return "That didn't go through"
            }
        }

        func text(inEars: Bool) -> String {
            switch self {
            case .listening: return "Press again to send."
            case .working: return inEars ? "You'll hear it." : "This says when it's ready."
            case .asks: return "Open the app to answer."
            case .speaking: return "In your headphones."
            case .ready: return "Tap to see it."
            case .nothing: return "No talking was heard."
            case .failed: return "Open the app to see why."
            }
        }

        /// The orb's look for it, by its name in OrbMood.
        var mood: String {
            switch self {
            case .listening: return "listening"
            case .working: return "thinking"
            case .speaking: return "speaking"
            case .asks, .failed: return "alert"
            case .ready, .nothing: return "idle"
            }
        }
    }

    struct ContentState: Codable, Hashable {
        var phase: Phase
        /// When this part began: its clock counts from here.
        var since: Date
        var inEars = false
    }

    let assistant: String

    /// iOS stops an app that's put away soon after, and then nobody tells the
    /// card how it went. Past this it says so itself.
    static let sure: TimeInterval = 90
}

extension TalkActivity.ContentState {
    /// Its two lines. `stale`: nobody has said anything new in a while.
    func words(stale: Bool) -> (title: String, text: String) {
        if stale, !phase.isOver { return ("Open the app", "How it went is there.") }
        return (phase.title, phase.text(inEars: inEars))
    }
}
