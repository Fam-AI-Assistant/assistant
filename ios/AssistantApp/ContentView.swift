// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import SwiftUI

/// The first screen. Until this phone is paired it says how to add it; after
/// that, it's the conversation.
struct ContentView: View {
    @ObservedObject var settings: SettingsStore
    let conversation: Conversation
    let surface: Surface
    let recorder: AudioRecorder
    let push: PushManager
    let free: FreeAlerts
    let handsFree: HandsFreeController
    @ObservedObject var location: LocationSync
    @State private var scanning = false
    @State private var showSettings = false

    var body: some View {
        NavigationStack {
            Group {
                if settings.pairing != nil {
                    ConversationView(settings: settings, conversation: conversation, surface: surface, handsFree: handsFree, location: location, recorder: recorder)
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
        .sheet(isPresented: $showSettings) { SettingsView(settings: settings, push: push, location: location).padPageSheet() }
        .sheet(item: $location.sheet) { which in
            switch which {
            case .card: SharingCard(location: location) { location.sheet = nil }.interactiveDismissDisabled()
            case .sharing:
                NavigationStack {
                    SharingPage(location: location).toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { location.sheet = nil } } }
                }
                .plainWhenAway()
            }
        }
        .task { await cameBack() }
        .onAppActive { active in if active { Task { await cameBack() } } }
        // It locks, or something of iOS's comes over it: from here on it may be anybody talking.
        .onReceive(NotificationCenter.default.publisher(for: UIApplication.willResignActiveNotification)) { _ in handsFree.wentAway() }
        .onReceive(NotificationCenter.default.publisher(for: UIApplication.didBecomeActiveNotification)) { _ in handsFree.isBack() }
        .onReceive(NotificationCenter.default.publisher(for: UIApplication.didEnterBackgroundNotification)) { _ in
            conversation.wentAway()
            surface.wentAway()
            location.wentAway()
        }
        .onChangeValue(of: scanning || location.sheet != nil ? "other" : showSettings ? "settings" : nil) { surface.cover = $0 }
        .onChangeValue(of: settings.pairing?.host) { host in
            if host != nil { Task { await settings.look() } }
        }
        .onChangeValue(of: settings.trouble) { if $0 == nil { location.answers() } }
        .onChangeValue(of: settings.mayAsk) { may in
            if may, conversation.onScreen { conversation.cameBack() }
        }
        // The screens ask once it's known how things stand: a Mac that doesn't know this phone counts every try.
        .onChangeValue(of: settings.asking) { asking in
            guard !asking, conversation.onScreen else { return }
            surface.cameBack()
            Task {
                await push.cameBack()
                free.woke()                   // after they've been asked whether anything may ring
                await location.cameBack()
            }
        }
        .onChangeValue(of: surface.cameFor) { _ in (scanning, showSettings) = (false, false) }
        .onOpenURL { url in
            if CardLink(url) != nil {
                surface.bringForward()
                (location.sheet, location.mapSheet) = (nil, nil)
            }
            switch CardLink(url) {
            case .conversation: surface.go(home: false)
            case .jobs: surface.open(.jobs)
            case nil: break
            }
        }
    }

    static let locked = "Unlock this phone once, then open this again."

    private func cameBack() async {
        // Siri and the Action Button start the app without anybody seeing it.
        guard UIApplication.shared.applicationState != .background else { return }
        settings.load()                       // a start before the phone was unlocked couldn't read it
        conversation.cameBack()
        await ActionTalk.shared.cameBack()
        await settings.look()
        handsFree.cameBack()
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

/// The first screen or the conversation, whatever's up over them, a question that
/// waits, and the ways to say something.
struct ConversationView: View {
    @ObservedObject var settings: SettingsStore
    @ObservedObject var conversation: Conversation
    @ObservedObject var surface: Surface
    @ObservedObject var handsFree: HandsFreeController
    let location: LocationSync
    let recorder: AudioRecorder
    @FocusState private var typing: Bool
    @Environment(\.dynamicTypeSize) private var textSize
    @Environment(\.accessibilityReduceMotion) private var still
    @State private var atEnd = true
    /// The message whose answer had been read when they opened something themselves.
    @State private var readUpTo: String?
    @State private var showMe: ShowMeWay?

    private static let end = "end"
    static let widest: CGFloat = 700

    var body: some View {
        GeometryReader { room in
            let beside = room.size.width >= FloatStack.wide
            FloatStack {
                if beside || surface.top == nil && !surface.atHome { said.floats(.said) }
                if let up = surface.top {
                    SurfaceStage(surface: surface, location: location, thing: up)
                        .frame(minHeight: 0, alignment: .top)
                        .clipped()                                         // a long question in large text may leave it little room
                        .overlay(alignment: .leading) { if beside { Rectangle().fill(Color(.separator)).frame(width: 0.5) } }
                        .transition(.opacity)
                        .floats(.up)
                } else if surface.atHome {
                    CoreHome(surface: surface, conversation: conversation, player: conversation.player, inbox: surface.inbox, recorder: recorder,
                             reachable: settings.trouble == nil && settings.mayAsk, talk: beside ? nil : { surface.go(home: false) })
                        .overlay(alignment: .leading) { if beside { Rectangle().fill(Color(.separator)).frame(width: 0.5) } }
                        .transition(.opacity)
                        .floats(.up)
                }
                bottom(beside: beside).floats(.bottom)
            }
            .animation(still ? nil : .easeInOut(duration: 0.2), value: surface.top?.what ?? (surface.atHome ? "home" : ""))
        }
        // A page makes room for its own keyboard.
        .ignoresSafeArea(surface.top?.what == "browser" && !typing ? .keyboard : [], edges: .bottom)
        .onChangeValue(of: conversation.isOn) { if !$0 { surface.lookAgain() } }
        .onChangeValue(of: surface.cameFor) { _ in showMe = nil }
        .modifier(ShowMeSheets(way: $showMe, asking: conversation.asking?.question.text) { conversation.show($0, $1) } cover: { surface.cover = $0 ? "other" : nil })
        .onChangeValue(of: surface.byHand) { _ in readUpTo = conversation.isOn ? nil : conversation.newest }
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
            ToolbarItem(placement: .navigationBarLeading) {
                let home = surface.atHome && surface.top == nil
                Button { surface.go(home: !home) } label: { Image(systemName: home ? "bubble.left.and.bubble.right" : "house") }
                    .accessibilityLabel(home ? "Conversation" : "Home")
                    .accessibilityIdentifier("goHome")
            }
            ToolbarItem(placement: .navigationBarTrailing) { SurfaceMenu(surface: surface) }
        }
        .onChangeValue(of: conversation.isBusy) { UIApplication.shared.isIdleTimerDisabled = $0 }
        .onDisappear { UIApplication.shared.isIdleTimerDisabled = false }
    }

    private func bottom(beside: Bool) -> some View {
        let covered = !beside && (surface.top != nil || surface.atHome)          // what was said isn't in sight
        return VStack(spacing: 0) {
            Divider()
            VStack(spacing: 12) {
                if covered, conversation.asking == nil, let stuck = conversation.stuck {
                    VStack(alignment: .leading, spacing: 4) {
                        if let words = stuck.pieces.first(where: \.mine)?.words { Text(words).font(.subheadline).lineLimit(1) }
                        StuckRow(conversation: conversation, turn: stuck)
                    }
                } else if covered, conversation.asking == nil, readUpTo != conversation.newest,
                   conversation.isOn || conversation.lastWords != nil {
                    LastWords(words: conversation.lastWords, isOn: conversation.isOn)
                }
                if let trouble = settings.trouble { line(trouble.words, "exclamationmark.triangle", .orange) }
                if let note = conversation.note { line(note, "info.circle", .secondary).accessibilityIdentifier("note") }
                if let note = surface.note { line(note, "info.circle", .secondary).accessibilityIdentifier("surfaceNote") }
                if let asking = conversation.asking { QuestionCard(conversation: conversation, asking: asking).id(asking.question.id).layoutPriority(1) }
                if handsFree.isOffered {
                    if let words = handsFree.held { HeldCard(words: words, busy: conversation.asking != nil, send: handsFree.sendHeld, drop: handsFree.dropHeld) }
                    if let note = handsFree.note { line(note, "info.circle", .secondary).accessibilityIdentifier("handsFreeNote") }
                    if let words = handsFree.state.words(settings.assistant), !typing {
                        line(words, handsFree.state.isOpen ? "ear" : "ear.trianglebadge.exclamationmark", .accentColor).accessibilityIdentifier("handsFreeState")
                    }
                }
                // With large text, a question's words need the room more.
                if conversation.mic == .shut, conversation.asking == nil || !textSize.isAccessibilitySize { field }
                if !typing { talk }
            }
            .padding()
            .frame(maxWidth: ConversationView.widest)
        }
        .frame(maxWidth: .infinity)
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
                    ForEach(conversation.turns.filter(\.shows)) { turn in TurnView(conversation: conversation, turn: turn, open: opens) }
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

    /// Where a tap on a web address goes, if there's a browser.
    private var opens: ((URL) -> Void)? { surface.hasBrowser ? { surface.openBrowser($0) } : nil }

    private func time(_ at: Double) -> some View {
        Text(Date(timeIntervalSince1970: at), format: .dateTime.weekday().month().day().hour().minute())
            .font(.caption).foregroundStyle(.secondary).frame(maxWidth: .infinity)
    }

    private func entry(_ row: ConversationThread.Row) -> some View {
        let e = row.entry, cut = e.from_assistant && e.text.hasSuffix(ConversationThread.cutOff)
        let words = cut ? String(e.text.dropLast(ConversationThread.cutOff.count)) : e.text
        return VStack(alignment: .leading, spacing: 2) {
            HStack(alignment: .top, spacing: 4) {
                Bubble(words: words, mine: !e.from_assistant, photo: e.kind == "photo", open: opens)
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
            if conversation.asking == nil { ShowMeButton(way: $showMe) }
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
                } else if handsFree.isOffered {
                    HandsFreeSwitch(handsFree: handsFree)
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

extension HandsFreeController.State {
    /// Under the conversation, so it's plain when the microphone is open.
    func words(_ assistant: String) -> String? {
        switch self {
        case .off: return nil
        case .waiting: return "Hands-free is on. Say \u{201C}Hey \(assistant)\u{201D}."
        case .hearing: return "Listening"
        case .answering: return "Hands-free is on."
        case .following: return "Go on, no need for the name."
        case .paused: return "Hands-free is paused. The microphone is off."
        case .stopped: return "Hands-free stopped."
        }
    }
}

private struct HandsFreeSwitch: View {
    @ObservedObject var handsFree: HandsFreeController

    var body: some View {
        let on = handsFree.state.isOn
        Button {
            if handsFree.state == .paused { Task { await handsFree.resume() } } else if on { handsFree.stop() } else { Task { await handsFree.start() } }
        } label: {
            Image(systemName: handsFree.state.isOpen ? "ear.fill" : "ear").frame(width: 56, height: 56)
                .foregroundStyle(handsFree.state.isOpen ? Color.accentColor : Color.secondary)
        }
        .disabled(handsFree.starting)
        .accessibilityLabel("Hands-free")
        .accessibilityValue(handsFree.state == .paused ? "Paused" : on ? "On" : "Off")
        .accessibilityIdentifier("handsFree")
    }
}

/// Something said while the phone was locked, that the Mac wouldn't do for just
/// anybody. Whoever unlocked it says whether it's to be done.
private struct HeldCard: View {
    let words: String
    /// A question comes first.
    let busy: Bool
    let send, drop: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Said while this phone was locked").font(.subheadline).foregroundStyle(.secondary)
            Text(words).font(.headline).lineLimit(6).accessibilityIdentifier("heldWords")
            HStack(spacing: 12) {
                Button(action: drop) { Text("Cancel").frame(maxWidth: .infinity) }.buttonStyle(.bordered).accessibilityIdentifier("dropHeld")
                Button(action: send) { Text("Send").frame(maxWidth: .infinity) }.buttonStyle(.borderedProminent).disabled(busy).accessibilityIdentifier("sendHeld")
            }
        }
        .padding()
        .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 18))
    }
}

private struct Bubble: View {
    let words: String
    let mine: Bool
    var photo = false
    var open: ((URL) -> Void)?

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if photo { Label("Photo", systemImage: "photo").font(.footnote).foregroundStyle(.secondary) }
            LinkedWords(words: words, open: open).textSelection(.enabled)
        }
            .padding(.horizontal, 14)
            .padding(.vertical, 10)
            .background(mine ? Color.accentColor.opacity(0.25) : Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 18))
            .frame(maxWidth: .infinity, alignment: mine ? .trailing : .leading)
            .padding(mine ? .leading : .trailing, mine ? 40 : 0)
            .accessibilityElement(children: .combine)
            .accessibilityLabel(mine ? "You\(photo ? ", with a photo" : ""): \(words)" : words)
    }
}

/// A message that isn't over, or stopped somewhere.
private struct TurnView: View {
    let conversation: Conversation
    let turn: Turn
    let open: ((URL) -> Void)?

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if turn.pieces.isEmpty, turn.spoken { Bubble(words: "What you just said", mine: true).foregroundStyle(.secondary) }
            ForEach(Array(turn.pieces.enumerated()), id: \.offset) { _, piece in Bubble(words: piece.words, mine: piece.mine, photo: turn.photo && piece.mine, open: open) }
            if turn.isOn, turn.pieces.last?.mine != false { ProgressView().accessibilityLabel(turn.state == .sending ? "Sending" : "Working on it") }
            StuckRow(conversation: conversation, turn: turn)
        }
    }
}

/// Why a message is stuck, and what they can do about it.
private struct StuckRow: View {
    let conversation: Conversation
    let turn: Turn

    var body: some View {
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
