// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import SwiftUI

@main
struct AssistantApp: App {
    @StateObject private var settings: SettingsStore
    @StateObject private var conversation: Conversation
    private let recorder = AudioRecorder()

    init() {
        FreshInstall.runOnce()                // before anything can read the key
        let settings = SettingsStore(), recorder = recorder
        _settings = StateObject(wrappedValue: settings)
        _conversation = StateObject(wrappedValue: Conversation(settings: settings, microphone: recorder, ears: EarSpeaker()))
    }

    var body: some Scene {
        WindowGroup { ContentView(settings: settings, conversation: conversation, recorder: recorder) }
    }
}
