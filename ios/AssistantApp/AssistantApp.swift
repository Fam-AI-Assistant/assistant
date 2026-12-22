// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import SwiftUI

@main
struct AssistantApp: App {
    @StateObject private var settings: SettingsStore

    init() {
        FreshInstall.runOnce()                // before anything can read the key
        _settings = StateObject(wrappedValue: SettingsStore())
    }

    var body: some Scene {
        WindowGroup { ContentView(settings: settings) }
    }
}
