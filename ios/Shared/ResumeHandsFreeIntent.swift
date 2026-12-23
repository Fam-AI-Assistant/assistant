// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import ActivityKit
import AppIntents
import SwiftUI
import WidgetKit

/// The card on the lock screen while hands-free is on, so that anybody can see
/// it and shut it off. Never a word of what was said, or of the answer. The app
/// starts and changes it (HandsFreeController.swift).
struct HandsFreeActivity: ActivityAttributes {
    enum Phase: String, Codable, CaseIterable {
        case listening, unlock, paused, stopped

        /// The orb's look for it, by its name in OrbMood.
        var mood: String {
            switch self {
            case .listening: return "listening"
            case .unlock: return "alert"
            case .paused, .stopped: return "idle"
            }
        }

        /// Whether the microphone is open.
        var isOpen: Bool { self == .listening || self == .unlock }

        func words(_ assistant: String) -> (title: String, text: String) {
            switch self {
            case .listening: return ("Hands-free is on", "Say \u{201C}Hey \(assistant)\u{201D}.")
            case .unlock: return ("Unlock to finish", "Open the app to send what was said.")
            case .paused: return ("Hands-free is paused", "The microphone is off.")
            case .stopped: return ("Hands-free stopped", "Something else took the microphone.")
            }
        }
    }

    struct ContentState: Codable, Hashable {
        var phase: Phase
    }

    let assistant: String
    /// When it went up. iOS takes a card down after eight hours, and hands-free turns itself off before that (HandsFreeController.longest).
    var since = Date()

    static let sure: TimeInterval = 8 * 3600
}

/// Listen again, after a pause or a call. iOS lets an app that's put away open
/// the microphone only from a press like this one. On a locked phone it asks for
/// Face ID or the passcode first, since a conversation opens with it.
@available(iOS 18.0, *)
struct ResumeHandsFreeIntent: AudioRecordingIntent, LiveActivityIntent {
    static let title: LocalizedStringResource = "Listen again"
    static let isDiscoverable = false
    static let openAppWhenRun = false
    static let authenticationPolicy: IntentAuthenticationPolicy = .requiresLocalDeviceAuthentication

    func perform() async throws -> some IntentResult {
        #if !WIDGET_EXTENSION
        await Parts.shared.handsFree.resume(proved: true)
        #endif
        return .result()
    }
}

/// Only makes it stop, so it works on a locked phone too.
@available(iOS 18.0, *)
struct StopHandsFreeIntent: LiveActivityIntent {
    static let title: LocalizedStringResource = "Stop hands-free"
    static let isDiscoverable = false

    func perform() async throws -> some IntentResult {
        #if !WIDGET_EXTENSION
        await Parts.shared.handsFree.stopFromCard()
        #endif
        return .result()
    }
}

struct HandsFreeCard: View {
    let assistant: String
    let phase: HandsFreeActivity.Phase

    var body: some View {
        let words = phase.words(assistant)
        CardRow(mood: phase.mood, name: assistant, title: words.title, text: words.text) { HandsFreeButtons(phase: phase) }
    }
}

struct HandsFreeButtons: View {
    let phase: HandsFreeActivity.Phase

    var body: some View {
        if #available(iOS 18.0, *) {
            HStack {
                if !phase.isOpen { Button(intent: ResumeHandsFreeIntent()) { Label("Listen", systemImage: "ear") }.tint(SmallOrb.color("listening")) }
                if phase != .stopped { Button(intent: StopHandsFreeIntent()) { Image(systemName: "xmark") }.tint(.gray).accessibilityLabel("Stop hands-free") }
            }
        }
    }
}
