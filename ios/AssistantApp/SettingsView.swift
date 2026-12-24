// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import SwiftUI

/// How this phone stands with the Mac, what it may ask for, and taking it off.
/// Nothing about the assistant is changed from here: its settings, and this
/// phone's menu, are the owner's at the Mac.
struct SettingsView: View {
    @ObservedObject var settings: SettingsStore
    @ObservedObject var push: PushManager
    @ObservedObject var location: LocationSync
    @Environment(\.dismiss) private var dismiss
    @State private var scanning = false
    @State private var askedToLeave = false
    @State private var leaving = false
    @State private var cantLeave: DoorError?

    /// The items on the phone's menu, in the Mac's order (household.PHONE_ITEMS).
    static let menu: [(item: String, name: String)] = [
        ("mail", "Mail"),
        ("calendar", "Calendar"),
        ("notes", "Notes"),
        ("jobs", "Background jobs"),
        ("documents", "Documents"),
        ("briefing", "Morning briefing"),
        ("web_search", "Web search and pictures"),
        ("browser", "Browser"),
        ("usage", "Plan usage"),
        ("other_services", "Other services"),
        ("paid", "Spending"),
        ("hands_free", "Hands-free"),
    ]

    static func menu(_ on: [String: Bool]) -> [(name: String, on: Bool)] {
        menu.compactMap { m in on[m.item].map { (m.name, $0) } }
    }

    var body: some View {
        NavigationStack {
            Form {
                if settings.pairing != nil {
                    mac
                    if let me = settings.me { may(me) }
                    if settings.me?.hands_free != nil { handsFree }
                    if location.how != nil || location.kept.on { sharing }        // stopping doesn't wait for the Mac
                    if push.allowed == false { alerts }
                    off
                } else if settings.waiting {
                    Section { Text(ContentView.locked) }
                } else {
                    Section { Button("Add this phone") { scanning = true } }
                }
                if let end = AppPapers.end { runsOut(end) }
                about
            }
            .navigationTitle("Settings")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } } }
            .sheet(isPresented: $scanning) { SetupScanSheet(settings: settings) }
            .task { await settings.look() }
        }
        .plainWhenAway()                      // who can see them is in here too
    }

    private var mac: some View {
        Section {
            LabeledContent("Assistant", value: settings.assistant)
            if let me = settings.me {
                LabeledContent("You", value: me.person)
                LabeledContent("This phone", value: me.name)
            }
            StandingLine(settings: settings)
            Button("Check again") { Task { await settings.look(byHand: true) } }.disabled(settings.asking)
            Button("Scan a new code") { scanning = true }
        } header: {
            Text("Your Mac")
        } footer: {
            Text("Scan a new code if the Mac doesn't know this phone any more. Setup shows one, under Phone.")
        }
    }

    private func may(_ me: BridgeClient.Me) -> some View {
        Section {
            ForEach(SettingsView.menu(me.menu), id: \.name) { row in
                LabeledContent(row.name, value: row.on ? "On" : "Off")
            }
        } header: {
            Text("What you can ask for from here")
        } footer: {
            Text("Changed at the Mac only: setup, then \u{201C}what the phone may do\u{201D}.")
        }
    }

    private var handsFree: some View {
        Section {
            LabeledContent("Listens for", value: WakeFile.own.map { "Hey \($0.name)" } ?? "Nothing yet")
        } header: {
            Text("Hands-free")
        } footer: {
            Text(WakeFile.own == nil
                 ? "This app was made before there was anything to listen for the name. Make it at the Mac, in setup's wake name step, then put the app on this phone again."
                 : "Turn it on with the ear beside the talk button. The microphone then stays open, also with the phone locked, until you turn it off "
                 + "or two hours pass without a word to it. What's heard stays on this phone unless it follows the name or an answer. "
                 + "It uses more battery. How long a conversation stays open, and what a locked phone may do, are set at the Mac.")
        }
    }

    /// With the family map off, there's nothing here about it.
    private var sharing: some View {
        Section {
            NavigationLink { SharingPage(location: location) } label: {
                LabeledContent("Share where you are", value: location.how?.shares ?? location.kept.on ? "On" : "Off")
            }
            .accessibilityIdentifier("openSharing")
            if location.driving { LabeledContent("GPS", value: "On, for this drive") }
        } footer: { Text("Who can see where this phone is, and stopping it.") }
    }

    private var alerts: some View {
        Section {
            Link("Allow notifications", destination: URL(string: UIApplication.openSettingsURLString)!)
        } header: {
            Text("Notifications are off")
        } footer: {
            Text("Reminders don't ring on this phone. What's new still shows on the first screen and in Messages.")
        }
    }

    private var off: some View {
        Section {
            Button("Take this phone off", role: .destructive) { askedToLeave = true }
                .disabled(leaving)
                .accessibilityIdentifier("takeOff")
                .confirmationDialog("Take this phone off?", isPresented: $askedToLeave, titleVisibility: .visible) {
                    Button("Take it off", role: .destructive) { leave() }
                } message: {
                    Text("It can't reach \(settings.assistant) again until you add it at the Mac.")
                }
                .alert("The Mac hasn't heard", isPresented: Binding(get: { cantLeave != nil }, set: { if !$0 { cantLeave = nil } }),
                       presenting: cantLeave) { _ in
                    Button("Forget it here anyway", role: .destructive) { settings.forget() }
                    Button("Cancel", role: .cancel) {}
                } message: { why in
                    Text("\(why.words)\n\nYou can forget it on this phone anyway. Then take it off at the Mac too, in setup.")
                }
        } footer: {
            Text("If the phone is going to somebody else, also remove it on Tailscale's admin page, under Machines.")
        }
    }

    private func runsOut(_ end: AppPapers.End) -> some View {
        Section {
            LabeledContent("This app runs until") { Text(end.at, format: .dateTime.weekday().month().day().hour().minute()) }
        } footer: {
            Text((end.week ? "It was made with a free Apple account, so it lasts a week. While it's closed, reminders ring here, and anything "
                  + "else the Mac wants to tell you comes by email. " : "")
                 + "Before then, put it on again: at the Mac, right-click the orb, choose \u{201C}Change how it's set up\u{201D}, then "
                 + "\u{201C}Put the app on a phone\u{201D}. Nothing here is lost.")
        }
    }

    private var about: some View {
        Section {
            LabeledContent("Version", value: AppVersion.full)
        } header: {
            Text("About")
        } footer: {
            Text("Free software under the GNU Affero General Public License, version 3 or later. It comes with no warranty. "
                 + "The source is in the assistant's folder on your Mac.")
        }
    }

    private func leave() {
        leaving = true
        Task {
            cantLeave = await settings.leave()
            leaving = false
        }
    }
}

/// One line on whether the Mac answers.
struct StandingLine: View {
    @ObservedObject var settings: SettingsStore

    var body: some View {
        if let trouble = settings.trouble {
            line(trouble.words, "exclamationmark.triangle", .orange)
        } else if settings.me != nil {
            line("Your Mac is answering", "checkmark.circle", .green)
        } else {
            line("Asking your Mac", "ellipsis.circle", .secondary)
        }
    }

    /// Only the picture is colored: orange or green words are hard to read on white.
    private func line(_ words: String, _ picture: String, _ color: Color) -> some View {
        Label { Text(words) } icon: { Image(systemName: picture).foregroundStyle(color) }
    }
}
