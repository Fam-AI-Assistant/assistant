// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import SwiftUI

/// The first screen. Until this phone is paired it says how to add it; after
/// that, how it stands with the Mac.
struct ContentView: View {
    @ObservedObject var settings: SettingsStore
    @State private var scanning = false
    @State private var showSettings = false

    var body: some View {
        NavigationStack {
            Group {
                if settings.pairing != nil {
                    paired
                } else if settings.waiting {
                    Text(ContentView.locked).padding()
                } else {
                    unpaired
                }
            }
            .toolbar {
                ToolbarItem(placement: .primaryAction) {
                    Button { showSettings = true } label: { Image(systemName: "gearshape") }
                        .accessibilityLabel("Settings")
                        .accessibilityIdentifier("openSettings")
                }
            }
        }
        .sheet(isPresented: $scanning) { SetupScanSheet(settings: settings) }
        .sheet(isPresented: $showSettings) { SettingsView(settings: settings).padPageSheet() }
        .task { await settings.look() }
        .onAppActive { active in if active { Task { await settings.look() } } }
        .onChangeValue(of: settings.pairing?.host) { host in
            if host != nil { Task { await settings.look() } }
        }
    }

    static let locked = "Unlock this phone once, then open this again."

    private var paired: some View {
        VStack(spacing: 16) {
            Text(settings.assistant).font(.largeTitle.weight(.semibold)).accessibilityIdentifier("assistantName")
            StandingLine(settings: settings).multilineTextAlignment(.leading)
        }
        .frame(maxWidth: 480)
        .padding()
    }

    private var unpaired: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                Text("Add this phone").font(.largeTitle.weight(.semibold))
                Text("This app talks to the assistant on your own Mac, and to nothing else.")
                step(1, "Get Tailscale from the App Store and sign in with the account your Mac uses. It has to be on.")
                step(2, "At the Mac, right-click the orb, choose \u{201C}Change how it's set up\u{201D}, then Phone. It ends with a square code.")
                step(3, "Scan it here, check that both screens show the same four digits, and say yes at the Mac.")
                if halfway { Text("Your Mac has heard from this phone, and may be waiting for your yes.") }
                Button { scanning = true } label: { Text(halfway ? "Go on adding it" : "Scan the code").frame(maxWidth: .infinity) }
                    .buttonStyle(.borderedProminent)
                    .controlSize(.large)
                    .accessibilityIdentifier("scanCode")
            }
            .frame(maxWidth: 480)
            .frame(maxWidth: .infinity)
            .padding()
        }
    }

    private var halfway: Bool { settings.held.asked?.heard == true }

    private func step(_ n: Int, _ words: String) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            Text("\(n)").font(.headline).foregroundStyle(.tint)
            Text(words)
        }
        .accessibilityElement(children: .combine)
    }
}
