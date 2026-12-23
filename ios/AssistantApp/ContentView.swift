// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import SwiftUI

/// The first screen. Until this phone is paired it says how to add it; after
/// that, it's the conversation.
struct ContentView: View {
    @ObservedObject var settings: SettingsStore
    let conversation: Conversation
    let recorder: AudioRecorder
    @State private var scanning = false
    @State private var showSettings = false

    var body: some View {
        NavigationStack {
            Group {
                if settings.pairing != nil {
                    ConversationView(settings: settings, conversation: conversation, recorder: recorder)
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
        .task { await cameBack() }
        .onAppActive { active in if active { Task { await cameBack() } } }
        .onReceive(NotificationCenter.default.publisher(for: UIApplication.didEnterBackgroundNotification)) { _ in conversation.wentAway() }
        .onChangeValue(of: settings.pairing?.host) { host in
            if host != nil { Task { await settings.look() } }
        }
        .onChangeValue(of: settings.mayAsk) { may in if may, conversation.onScreen { conversation.cameBack() } }
    }

    static let locked = "Unlock this phone once, then open this again."

    private func cameBack() async {
        settings.load()                       // a start before the phone was unlocked couldn't read it
        conversation.cameBack()
        await settings.look()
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

/// The conversation: what was said, a question that waits, and the ways to say
/// something.
struct ConversationView: View {
    @ObservedObject var settings: SettingsStore
    @ObservedObject var conversation: Conversation
    let recorder: AudioRecorder
    @FocusState private var typing: Bool
    @Environment(\.dynamicTypeSize) private var textSize
    @State private var atEnd = true

    private static let end = "end"
    static let widest: CGFloat = 700

    var body: some View {
        VStack(spacing: 0) {
            said
            Divider()
            VStack(spacing: 12) {
                if let trouble = settings.trouble { line(trouble.words, "exclamationmark.triangle", .orange) }
                if let note = conversation.note { line(note, "info.circle", .secondary).accessibilityIdentifier("note") }
                if let asking = conversation.asking { QuestionCard(conversation: conversation, asking: asking).id(asking.question.id).layoutPriority(1) }
                // With large text, a question's words need the room more.
                if conversation.mic == .shut, conversation.asking == nil || !textSize.isAccessibilitySize { field }
                if !typing { talk }
            }
            .padding()
            .frame(maxWidth: ConversationView.widest)
            .layoutPriority(1)                // what was said makes room for a question, never the other way
        }
        .navigationTitle(settings.assistant)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .navigationBarLeading) {
                Button { conversation.toggleSound() } label: {
                    Image(systemName: conversation.wantsSound ? "speaker.wave.2" : "speaker.slash")
                }
                .accessibilityLabel("Answers out loud")
                .accessibilityValue(conversation.wantsSound ? "On" : "Off")
                .accessibilityIdentifier("sound")
            }
        }
        .onChangeValue(of: conversation.isBusy) { UIApplication.shared.isIdleTimerDisabled = $0 }
        .onDisappear { UIApplication.shared.isIdleTimerDisabled = false }
    }

    // MARK: what was said

    private var said: some View {
        let rows = conversation.rows
        return ScrollViewReader { scroll in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 10) {
                    if conversation.thread.more {
                        Button("Earlier") { Task { await conversation.older() } }.frame(maxWidth: .infinity, minHeight: 44)
                    }
                    ForEach(Array(rows.enumerated()), id: \.element.id) { i, row in
                        if i == 0 || row.entry.at - rows[i - 1].entry.at > 3600 { time(row.entry.at) }
                        entry(row)
                    }
                    ForEach(conversation.turns.filter(\.shows)) { turn in TurnView(conversation: conversation, turn: turn) }
                    if rows.isEmpty, conversation.turns.isEmpty, conversation.thread.loaded {
                        Text("Say something, or type it.").foregroundStyle(.secondary).frame(maxWidth: .infinity).padding(.top, 40)
                    }
                    Color.clear.frame(height: 1).id(ConversationView.end)
                        .onAppear { atEnd = true }
                        .onDisappear { atEnd = false }
                }
                .padding()
                .frame(maxWidth: ConversationView.widest)
                .frame(maxWidth: .infinity)
            }
            .scrollDismissesKeyboard(.interactively)
            .onTapGesture { typing = false }
            .onChangeValue(of: rows.last?.id) { _ in if atEnd { scroll.scrollTo(ConversationView.end, anchor: .bottom) } }
            .onChangeValue(of: conversation.turns) { _ in if atEnd { scroll.scrollTo(ConversationView.end, anchor: .bottom) } }
            .onChangeValue(of: conversation.newest) { _ in scroll.scrollTo(ConversationView.end, anchor: .bottom) }
            .onChangeValue(of: typing) { _ in scroll.scrollTo(ConversationView.end, anchor: .bottom) }
            .onChangeValue(of: conversation.asking) { _ in scroll.scrollTo(ConversationView.end, anchor: .bottom) }
            .onAppear { scroll.scrollTo(ConversationView.end, anchor: .bottom) }
        }
    }

    private func time(_ at: Double) -> some View {
        Text(Date(timeIntervalSince1970: at), format: .dateTime.weekday().month().day().hour().minute())
            .font(.caption).foregroundStyle(.secondary).frame(maxWidth: .infinity)
    }

    private func entry(_ row: ConversationThread.Row) -> some View {
        let e = row.entry, cut = e.from_assistant && e.text.hasSuffix(ConversationThread.cutOff)
        let words = cut ? String(e.text.dropLast(ConversationThread.cutOff.count)) : e.text
        return VStack(alignment: .leading, spacing: 2) {
            HStack(alignment: .top, spacing: 4) {
                Bubble(words: words, mine: !e.from_assistant)
                if e.from_assistant {
                    ListenButton(look: conversation.look(row.id, e.message)) {
                        conversation.listen(row.id, e.message, words, at: Date(timeIntervalSince1970: e.at))
                    }
                }
            }
            if cut { Text("Stopped").font(.caption).foregroundStyle(.secondary) }
        }
    }

    // MARK: saying something

    private func line(_ words: String, _ picture: String, _ color: Color) -> some View {
        Label { Text(words).fixedSize(horizontal: false, vertical: true) } icon: { Image(systemName: picture).foregroundStyle(color) }
            .font(.subheadline)
            .frame(maxWidth: .infinity, alignment: .leading)
    }

    private var field: some View {
        HStack(alignment: .bottom, spacing: 8) {
            TextField(conversation.asking == nil ? "Type a message" : "Type an answer", text: $conversation.draft, axis: .vertical)
                .lineLimit(1...5)
                .focused($typing)
                .padding(.horizontal, 14)
                .padding(.vertical, 10)
                .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 20))
                .accessibilityIdentifier("message")
            Button { conversation.send() } label: { Image(systemName: "arrow.up.circle.fill").font(.title) }
                .frame(minWidth: 44, minHeight: 44)
                .disabled(conversation.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                .accessibilityLabel("Send")
                .accessibilityIdentifier("send")
        }
    }

    private var talk: some View {
        HStack {
            ZStack {
                Color.clear.frame(height: 1)
                if conversation.mic != .shut {
                    Button { conversation.dropMic() } label: { Image(systemName: "xmark").frame(width: 56, height: 56) }
                        .accessibilityLabel("Never mind")
                }
            }
            .frame(maxWidth: .infinity)
            TalkButton(conversation: conversation, recorder: recorder)
            ZStack {
                Color.clear.frame(height: 1)
                if conversation.isOn || conversation.player.state != .idle || conversation.reading != nil {
                    Button { conversation.stop() } label: { Image(systemName: "stop.fill").frame(width: 56, height: 56) }
                        .accessibilityLabel("Stop the answer")
                        .accessibilityIdentifier("stop")
                }
            }
            .frame(maxWidth: .infinity)
        }
        .font(.title2)
    }
}

private struct Bubble: View {
    let words: String
    let mine: Bool

    var body: some View {
        Text(words)
            .textSelection(.enabled)
            .padding(.horizontal, 14)
            .padding(.vertical, 10)
            .background(mine ? Color.accentColor.opacity(0.25) : Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 18))
            .frame(maxWidth: .infinity, alignment: mine ? .trailing : .leading)
            .padding(mine ? .leading : .trailing, mine ? 40 : 0)
            .accessibilityLabel(mine ? "You: \(words)" : words)
    }
}

/// A message that isn't over, or stopped somewhere.
private struct TurnView: View {
    let conversation: Conversation
    let turn: Turn

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if turn.pieces.isEmpty, turn.spoken { Bubble(words: "What you just said", mine: true).foregroundStyle(.secondary) }
            ForEach(Array(turn.pieces.enumerated()), id: \.offset) { _, piece in Bubble(words: piece.words, mine: piece.mine) }
            if turn.isOn, turn.pieces.last?.mine != false { ProgressView().accessibilityLabel(turn.state == .sending ? "Sending" : "Working on it") }
            if case .waits(let why) = turn.state {
                VStack(alignment: .trailing, spacing: 4) {
                    Text(why.words).font(.subheadline).foregroundStyle(.secondary)
                    HStack(spacing: 20) {
                        Button("Discard", role: .destructive) { conversation.throwAway(turn.id) }.frame(minHeight: 44)
                        if why != .tooLong {
                            Button(why == .cutOff ? "Send it" : "Send again") { conversation.sendAgain(turn.id) }.frame(minHeight: 44)
                        }
                    }
                    .buttonStyle(.borderless)
                }
                .multilineTextAlignment(.trailing)
                .frame(maxWidth: .infinity, alignment: .trailing)
            }
        }
    }
}

/// What the assistant wants to do, and a yes or no.
private struct QuestionCard: View {
    @ObservedObject var conversation: Conversation
    let asking: Conversation.Asking
    /// It may come up right under a finger that was on its way to something else.
    @State private var ready = false
    @State private var tall: CGFloat = 120

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            // All of it, so nobody says yes to half a question. Longer than the screen, it scrolls.
            ScrollView {
                words.background(GeometryReader { there in
                    Color.clear.onAppear { tall = there.size.height }.onChangeValue(of: there.size.height) { tall = $0 }
                })
            }
            .frame(minHeight: min(tall, 120), maxHeight: tall)
            HStack(spacing: 12) {
                button("No").buttonStyle(.bordered)
                button("Yes").buttonStyle(.borderedProminent)
            }
            .controlSize(.large)
            .disabled(!ready || asking.sent)
        }
        .padding()
        .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 18))
        .task {
            try? await Task.sleep(nanoseconds: 700_000_000)
            ready = true
        }
    }

    private var words: some View {
        Text(asking.question.text).font(.headline).fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)
            .accessibilityIdentifier("question")
    }

    private func button(_ words: String) -> some View {
        Button { Task { await conversation.answer(words) } } label: { Text(words).frame(maxWidth: .infinity) }
            .accessibilityIdentifier("answer\(words)")
    }
}

/// Hold it and talk, or tap it to start and again to send.
private struct TalkButton: View {
    @ObservedObject var conversation: Conversation
    @ObservedObject var recorder: AudioRecorder
    @State private var press = TalkPress()
    @State private var down = false
    /// iOS can take a press away without a word, and this goes back by itself when it does.
    @GestureState private var touched = false

    private var listening: Bool { conversation.mic != .shut }

    var body: some View {
        Image(systemName: listening ? "arrow.up" : "mic.fill")
            .font(.system(size: 34, weight: .semibold))
            .foregroundStyle(.white)
            .frame(width: 84, height: 84)
            .background(listening ? Color.red : Color.accentColor, in: Circle())
            .overlay {
                Circle().stroke(Color.red.opacity(0.35), lineWidth: 10).scaleEffect(1.1 + recorder.level * 0.25)
                    .opacity(listening ? 1 : 0)
            }
            .scaleEffect(touched ? 0.95 : 1)
            .contentShape(Circle())
            .gesture(DragGesture(minimumDistance: 0)
                .updating($touched) { _, on, _ in on = true }
                .onChanged { _ in
                    guard !down else { return }
                    down = true
                    if press.down(listening: listening) == .open { conversation.openMic() }
                }
                .onEnded { _ in
                    down = false
                    if press.up() == .send { conversation.closeMic() }
                })
            .onChangeValue(of: touched) { if !$0 { down = false } }
            .onChangeValue(of: conversation.mic) { if $0 == .open { UIImpactFeedbackGenerator(style: .medium).impactOccurred() } }
            .padding(12)
            .accessibilityElement()
            .accessibilityAddTraits(.isButton)
            .accessibilityLabel(listening ? "Send what you said" : "Talk")
            .accessibilityIdentifier("talk")
            .accessibilityAction { listening ? conversation.closeMic() : conversation.openMic() }
    }
}
