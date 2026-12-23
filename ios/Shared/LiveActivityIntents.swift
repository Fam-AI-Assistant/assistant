// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import AppIntents

/// The buttons on the talk card. Both only make it stop, so they work on a
/// locked phone too.
@available(iOS 18.0, *)
struct NeverMindIntent: LiveActivityIntent {
    static let title: LocalizedStringResource = "Never mind"
    static let isDiscoverable = false

    func perform() async throws -> some IntentResult {
        #if !WIDGET_EXTENSION
        await ActionTalk.shared.neverMind()
        #endif
        return .result()
    }
}

@available(iOS 18.0, *)
struct StopAnswerIntent: LiveActivityIntent {
    static let title: LocalizedStringResource = "Stop the answer"
    static let isDiscoverable = false

    func perform() async throws -> some IntentResult {
        #if !WIDGET_EXTENSION
        await ActionTalk.shared.enough()
        #endif
        return .result()
    }
}
