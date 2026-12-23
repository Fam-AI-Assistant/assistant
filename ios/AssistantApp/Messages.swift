// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import Combine
import SwiftUI

/// Something the assistant sent this line: a reminder, an alert, a job that finished (GET /feed).
struct Message: Decodable, Equatable, Identifiable {
    let id: String
    let at: Double
    let title, body: String
    var read: Bool
    /// An alert to the owner: until it's opened, the orb says something needs them.
    var alert: Bool?
    /// It's about the phones, so no phone can clear it.
    var only_at_the_mac: Bool?
    /// This phone hasn't said that it showed it.
    var new: Bool?
    /// The key of the reminder it's about.
    var reminder: String?
}

/// A reminder that's still to come.
struct Coming: Decodable, Equatable, Identifiable {
    let key: String
    let at: Double
    let title, text: String

    var id: String { key }
}

/// What has come and what's coming, as the Mac last said. Opening one here is
/// the owner's word that they've seen it, which clears it everywhere, so only
/// their own tap does that.
@MainActor
final class Inbox: ObservableObject {
    @Published private(set) var messages: [Message] = []
    @Published private(set) var coming: [Coming] = []
    @Published private(set) var loaded = false
    /// The one they came for.
    @Published var at: String?

    /// Told when a list has come, or something in it was opened.
    var came: [() -> Void] = []
    /// Whether this phone rang that reminder by itself, so that its message isn't news.
    var rang: (String) -> Bool = { _ in false }
    /// The Mac has said what's coming, since the app started.
    private(set) var knowsComing = false

    private let settings: SettingsStore
    private let sleep: (Double) async -> Void
    /// Goes up with every list.
    private var lists = 0
    /// What the Mac hasn't heard yet.
    private var toldShown: Set<String> = [], owesShown: Set<String> = [], owesSeen: Set<String> = []
    /// Reminders they opened, which may have no message yet.
    private var owesRung: Set<String> = []
    private var telling = false
    private(set) var whose: Data?
    private var watch: AnyCancellable?

    init(settings: SettingsStore, sleep: @escaping (Double) async -> Void = { try? await Task.sleep(nanoseconds: UInt64($0 * 1e9)) }) {
        self.settings = settings
        self.sleep = sleep
        whose = settings.pairing?.key
        watch = settings.$held.sink { [weak self] held in MainActor.assumeIsolated { self?.pairedAs(held.pairing?.key) } }
    }

    /// Another Mac, or none any more: nothing of the last one's stays.
    private func pairedAs(_ key: Data?) {
        guard key != whose else { return }
        whose = key
        (messages, coming, loaded, at, knowsComing) = ([], [], false, nil, false)
        (toldShown, owesShown, owesSeen, owesRung) = ([], [], [], [])
        came.forEach { $0() }
    }

    var unread: [Message] { messages.filter { !$0.read } }
    var needsThem: Bool { unread.contains { $0.alert == true } }
    /// Those nobody has shown them yet.
    var news: [Message] { unread.filter { $0.new == true && !toldShown.contains($0.id) && !rangHere($0) } }
    var isTelling: Bool { telling }

    private func rangHere(_ m: Message) -> Bool { m.reminder.map(rang) ?? false }

    /// What this phone rang by itself has been shown, so the Mac needn't count it as new.
    func rangHere() {
        let ids = unread.filter { $0.new == true && !toldShown.contains($0.id) && rangHere($0) }.map(\.id)
        if !ids.isEmpty { shown(ids) }
    }

    func took(_ feed: BridgeClient.Feed) {
        lists += 1
        if let got = feed.messages {
            let now = got.map { m in
                var m = m
                if owesSeen.contains(m.id) { m.read = true }
                return m
            }
            if now != messages { messages = now }
            loaded = true
        }
        if let got = feed.reminders {         // not there: the Mac couldn't read them
            if got != coming { coming = got }
            knowsComing = true
        }
        came.forEach { $0() }
        tell()
    }

    func refresh(_ client: BridgeClient) async throws {
        let mine = whose, had = lists
        let got = try await client.feed(since: "", wait: false)
        // One that came meanwhile may be newer than this, and the next is asked for from there.
        if mine == whose, had == lists { took(got) }
    }

    /// They opened these.
    func opened(_ ids: [String]) {
        let new = Set(ids).intersection(unread.map(\.id))
        guard !new.isEmpty else { return }
        owesSeen.formUnion(new)
        for i in messages.indices where new.contains(messages[i].id) { messages[i].read = true }
        came.forEach { $0() }
        tell()
    }

    /// They opened one this phone rang.
    func openedReminder(_ key: String) {
        owesRung.insert(key)
        tell()
    }

    /// The message about a reminder, if it has come.
    func message(about key: String) -> String? { messages.first { $0.reminder == key }?.id }

    /// These came up on the screen.
    func shown(_ ids: [String]) {
        owesShown.formUnion(Set(ids).subtracting(toldShown))
        toldShown.formUnion(ids)
        tell()
    }

    private var owesAny: Bool { !(owesSeen.isEmpty && owesShown.isEmpty && owesRung.isEmpty) }

    /// Says what it owes the Mac, again and again until it gets there.
    private func tell() {
        guard !telling, owesAny, settings.mayAsk, let client = settings.makeClient() else { return }
        telling = true
        let mine = whose
        Task {
            defer { telling = false }
            var failures = 0
            while mine == whose, settings.mayAsk, owesAny {
                let rung = owesRung, seen = !owesSeen.isEmpty || !rung.isEmpty, ids = seen ? owesSeen : owesShown
                do {
                    if seen { try await client.seen(ids.sorted(), rung.sorted()) } else { try await client.shown(ids.sorted()) }
                } catch {
                    guard mine == whose else { return }
                    if error as? DoorError == .notPaired { return settings.saw(.notPaired) }
                    if error as? DoorError != .went(wrong: 400) {                       // that one never will be taken
                        failures += 1
                        await sleep(min(60, pow(2, Double(failures))))
                        continue
                    }
                }
                failures = 0
                guard mine == whose else { return }
                if seen { (owesSeen, owesRung) = (owesSeen.subtracting(ids), owesRung.subtracting(rung)) } else { owesShown.subtract(ids) }
            }
        }
    }
}

extension BridgeClient {
    /// POST /seen: the owner opened these messages, and these reminders the phone rang by itself.
    func seen(_ ids: [String], _ reminders: [String]) async throws {
        _ = try await ask("POST", "/seen", body: try JSONEncoder().encode(["messages": ids, "reminders": reminders]))
    }

    /// POST /shown: they came up here.
    func shown(_ ids: [String]) async throws {
        _ = try await ask("POST", "/shown", body: try JSONEncoder().encode(["messages": ids]))
    }
}

/// What's coming up, and everything that has come. A tap on one opens all of it.
struct MessagesView: View {
    @ObservedObject var inbox: Inbox
    /// Something of the phone's own is over it, so nobody sees it.
    var covered = false
    @State private var open: Set<String> = []

    var body: some View {
        ScrollViewReader { scroll in
            ScrollView {
                VStack(alignment: .leading, spacing: 20) {
                    let next = inbox.coming.filter { $0.at > Date().timeIntervalSince1970 }
                    if !next.isEmpty {
                        part("Coming up") { ForEach(next) { reminder($0) } }
                    }
                    part("Messages") {
                        if inbox.messages.isEmpty {
                            Text("Nothing yet. Reminders, alerts and what finished while you were away are kept here.")
                                .foregroundStyle(.secondary).padding(.vertical, 8)
                        }
                        ForEach(inbox.messages) { message($0).id($0.id) }
                    }
                    if inbox.unread.count > 1 {
                        Button("Mark all as read") { inbox.opened(inbox.unread.map(\.id)) }.frame(minHeight: 44)
                            .accessibilityIdentifier("readAll")
                    }
                }
                .frame(maxWidth: ConversationView.widest, alignment: .leading)
                .frame(maxWidth: .infinity)
                .padding()
            }
            .onAppear { land(scroll) }
            .onChangeValue(of: inbox.at) { _ in land(scroll) }
            .onChangeValue(of: covered) { _ in land(scroll) }
        }
        .accessibilityIdentifier("messages")
    }

    /// At the one they came for, open.
    private func land(_ scroll: ScrollViewProxy) {
        guard let at = inbox.at, inbox.loaded, !covered else { return }
        guard inbox.messages.contains(where: { $0.id == at }) else { return inbox.at = nil }      // it isn't kept any more
        open.insert(at)
        inbox.opened([at])
        inbox.at = nil
        DispatchQueue.main.async { scroll.scrollTo(at, anchor: .top) }
    }

    private func part<Rows: View>(_ title: String, @ViewBuilder rows: () -> Rows) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(title).font(.headline).accessibilityAddTraits(.isHeader).padding(.bottom, 4)
            rows()
        }
    }

    private func when(_ at: Double) -> Text {
        Text(Date(timeIntervalSince1970: at), format: .dateTime.weekday().month().day().hour().minute())
    }

    private func reminder(_ r: Coming) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(r.title.isEmpty ? "Reminder" : r.title).font(.body.weight(.medium))
            if !r.text.isEmpty { Text(r.text) }
            when(r.at).font(.footnote).foregroundStyle(.secondary)
        }
        .padding(.vertical, 10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .overlay(alignment: .bottom) { Divider() }
        .accessibilityElement(children: .combine)
    }

    private func message(_ m: Message) -> some View {
        Button {
            if open.remove(m.id) == nil { open.insert(m.id) }
            inbox.opened([m.id])
        } label: {
            HStack(alignment: .firstTextBaseline, spacing: 10) {
                Circle().fill(m.read ? Color.clear : m.alert == true ? .red : .accentColor).frame(width: 9, height: 9)
                VStack(alignment: .leading, spacing: 3) {
                    Text(m.title.isEmpty ? "Message" : m.title).font(.body.weight(m.read ? .regular : .semibold))
                    if !m.body.isEmpty { Text(m.body).foregroundStyle(.secondary).lineLimit(open.contains(m.id) ? nil : 2) }
                    if m.only_at_the_mac == true { Text("It's about your phones, so it's cleared at the Mac.").font(.footnote) }
                    when(m.at).font(.footnote).foregroundStyle(.secondary)
                }
                .multilineTextAlignment(.leading)
                Spacer(minLength: 0)
            }
            .padding(.vertical, 10)
            .frame(minHeight: 44)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .overlay(alignment: .bottom) { Divider() }
        .accessibilityValue(m.read ? "" : "Unread")
        .accessibilityIdentifier("message-\(m.id)")
    }
}
