// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import AppIntents

/// One press to talk without opening the app, the next to send: for the Action
/// Button, Control Center and the lock screen (iOS 18). iOS runs it inside the
/// app itself. The widgets' half has it too, only so its buttons can name it.
///
/// Only on an unlocked phone: whoever talks here is taken for the owner, so a
/// locked one asks for Face ID or the passcode first.
@available(iOS 18.0, *)
struct TalkToAssistantIntent: AudioRecordingIntent, LiveActivityIntent {
    static let title: LocalizedStringResource = "Talk"
    static let description = IntentDescription("Press once to talk, and again to send it.")
    static let openAppWhenRun = false
    static let authenticationPolicy: IntentAuthenticationPolicy = .requiresLocalDeviceAuthentication

    func perform() async throws -> some IntentResult {
        #if !WIDGET_EXTENSION
        try await ActionTalk.shared.press()
        #endif
        return .result()
    }
}
