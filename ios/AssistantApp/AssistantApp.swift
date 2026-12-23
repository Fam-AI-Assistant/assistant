// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import SwiftUI

@main
struct AssistantApp: App {
    @StateObject private var settings: SettingsStore
    @StateObject private var conversation: Conversation
    @StateObject private var surface: Surface
    private let recorder = AudioRecorder()

    init() {
        FreshInstall.runOnce()                // before anything can read the key
        let settings = SettingsStore(), recorder = recorder
        _settings = StateObject(wrappedValue: settings)
        _conversation = StateObject(wrappedValue: Conversation(settings: settings, microphone: recorder, ears: EarSpeaker()))
        _surface = StateObject(wrappedValue: Surface(settings: settings))
    }

    var body: some Scene {
        WindowGroup { ContentView(settings: settings, conversation: conversation, surface: surface, recorder: recorder) }
    }
}
