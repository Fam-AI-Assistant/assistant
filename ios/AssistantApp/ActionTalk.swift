// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import AVFoundation
import AppIntents
import Foundation

/// Why a press of the button did nothing, as iOS shows it.
enum ActionTrouble: Error, Equatable, CustomLocalizedStringResourceConvertible {
    case locked, notAdded, asksFirst, notAskedYet, noCards
    case mic(String)

    var words: String {
        switch self {
        case .locked: return ContentView.locked
        case .notAdded: return "This phone isn't added to your Mac yet. Open the app first."
        case .asksFirst: return "It asked you something first. Open the app to answer."
        case .notAskedYet: return "Open the app and talk to it there once, so it can ask to use the microphone."
        case .noCards: return "Turn on Live Activities for this app in the phone's Settings. iOS wants its card up while the app listens."
        case .mic(let why): return why
        }
    }

    var localizedStringResource: LocalizedStringResource { "\(words)" }
}

/// Talking with the app put away: the Action Button, Control Center or the lock
/// screen (TalkToAssistantIntent). One press opens the microphone, the next sends
/// what was said, through the same conversation as the app's own button. A card
/// says how it's going, since there's nothing else to see.
@MainActor
final class ActionTalk {
    static let shared = ActionTalk(settings: Parts.shared.settings, talk: Parts.shared.conversation, microphone: Parts.shared.recorder)

    /// The same press twice (the button, and Send on the card).
    static let bounce: TimeInterval = 0.5
    /// Nobody has said anything.
    static let silent: TimeInterval = 12
    /// They've stopped talking, and the second press never came.
    static let quiet: TimeInterval = 8
    /// With music or a television on, it's never quiet. Past this what was said
    /// is kept in the app, to send or not: it may be only the room.
    static let most: TimeInterval = 120
    /// The card is told again this often that nothing has changed.
    static let again: TimeInterval = 45
    /// How long the card that says the answer's there stays up.
    static let stays: TimeInterval = 20 * 60

    private let settings: SettingsStore
    private let talk: Conversation
    private let microphone: Microphone
    private let cards: Cards<TalkActivity>
    private let tone: @MainActor (TalkTone) -> Void
    private let now: () -> Date
    private let sleep: (Double) async -> Void

    private var last = Date.distantPast
    private var starting = false
    /// They pressed again before it was open.
    private var unwanted = false
    private var told = Date()
    private var card: String?
    private(set) var phase = TalkActivity.Phase.listening
    private var began = Date()
    private var inEars = false
    /// The message it became, once it's sent.
    private var message: String?
    private var wasHeard = false
    private(set) var watching: Task<Void, Never>?

    init(settings: SettingsStore, talk: Conversation, microphone: Microphone, cards: Cards<TalkActivity>? = nil,
         tone: @escaping @MainActor (TalkTone) -> Void = { $0.play() }, now: @escaping () -> Date = { Date() },
         sleep: @escaping (Double) async -> Void = { try? await Task.sleep(nanoseconds: UInt64($0 * 1e9)) }) {
        self.settings = settings
        self.talk = talk
        self.microphone = microphone
        self.cards = cards ?? .live
        self.tone = tone
        self.now = now
        self.sleep = sleep
    }

    func press() async throws {
        guard now().timeIntervalSince(last) >= ActionTalk.bounce else { return }
        last = now()
        if starting {
            unwanted = true
            return talk.dropMic()
        }
        if talk.mic == .open { return send() }
        guard talk.mic == .shut else { return }
        (starting, unwanted) = (true, false)
        defer { starting = false }
        try await start()
    }

    private func start() async throws {
        settings.load()
        guard settings.pairing != nil else { throw settings.waiting ? ActionTrouble.locked : .notAdded }
        // What's said now would be taken for the answer, and from here nobody sees the question.
        guard talk.asking == nil || talk.onScreen else { throw ActionTrouble.asksFirst }
        guard microphone.isAllowed else { throw ActionTrouble.notAskedYet }
        await clear()
        guard cards.allowed() else { throw ActionTrouble.noCards }
        (phase, began, message, wasHeard, inEars) = (.listening, now(), nil, false, false)
        do { card = try cards.start(TalkActivity(assistant: settings.assistant), state, ActionTalk.most + 30, false) } catch { throw ActionTrouble.noCards }
        told = now()
        guard !unwanted else { return await over(.nothing, stays: 0) }
        talk.openMic(byButton: true)
        await talk.opening?.value
        guard !unwanted else {
            tone(.dropped)
            return await over(.nothing, stays: 0)
        }
        guard talk.mic == .open else {
            await over(.failed, stays: 0)
            throw ActionTrouble.mic(talk.note ?? MicTrouble.wontOpen.words)
        }
        tone(.listening)
        watch()
    }

    private var state: TalkActivity.ContentState { .init(phase: phase, since: began, inEars: inEars) }

    private func send() {
        talk.closeMic()
        guard card != nil, talk.micEnd == .sent || talk.micEnd == .answered else { return }       // the app's own button had opened it, or it was nothing
        if talk.micEnd == .sent { message = talk.newest }
        tone(.sent)
    }

    /// The X on the card.
    func neverMind() async {
        guard card != nil, message == nil else { return }
        talk.dropMic()
        await over(.nothing, stays: 0)
    }

    /// Stop, on the card.
    func enough() async {
        talk.stop()
        if phase == .speaking { await over(.ready, stays: 0) }
    }

    /// The app is on the screen, which says all of it better.
    func cameBack() async {
        if message == nil, talk.mic != .shut { return }                 // iOS wants the card while it listens
        await clear()
    }

    /// None left over, from before iOS closed the app either.
    private func clear() async {
        watching?.cancel()
        (watching, card) = (nil, nil)
        for up in cards.all() { await cards.end(up.id, nil, 0) }
    }

    private func over(_ how: TalkActivity.Phase, stays: TimeInterval) async {
        guard let id = card else { return }
        watching?.cancel()
        (watching, card, phase) = (nil, nil, how)
        await cards.end(id, state, stays)
    }

    // MARK: how it's going

    private func watch() {
        watching = Task {
            var heard = 0.0, at = now()
            while !Task.isCancelled, card != nil {
                await sleep(0.25)
                guard !Task.isCancelled, let id = card else { return }
                if let message {
                    let next = how(message)
                    if next == .speaking { wasHeard = true }
                    if next != phase { await turn(id, next) } else if now().timeIntervalSince(told) >= ActionTalk.again {
                        told = now()
                        await cards.change(id, state, TalkActivity.sure, nil)
                    }
                } else if talk.mic == .open {
                    let spoken = microphone.spoken
                    if spoken > heard { (heard, at) = (spoken, now()) }
                    if heard < Conversation.clipLeast {
                        guard now().timeIntervalSince(began) >= ActionTalk.silent else { continue }
                        tone(.dropped)
                        talk.dropMic()
                        await over(.nothing, stays: 5)
                    } else if now().timeIntervalSince(at) >= ActionTalk.quiet { send() } else if now().timeIntervalSince(began) >= ActionTalk.most {
                        talk.cutOff()
                    }
                } else {
                    switch talk.micEnd {      // some of these are the app's own buttons
                    case .sent: message = talk.newest
                    case .answered: await over(.ready, stays: 0)
                    case .short, .dropped: await over(.nothing, stays: 0)
                    case .cutOff:             // a call or Siri took it. What was said is in the app, to send or not
                        tone(.dropped)
                        await over(.failed, stays: ActionTalk.stays)
                    }
                }
            }
        }
    }

    /// How a message stands, from what the conversation says of it.
    private func how(_ id: String) -> TalkActivity.Phase {
        if let asking = talk.asking, asking.message == id { return asking.sent ? .working : .asks }
        if talk.player.state == .playing, talk.player.message == id { return .speaking }
        guard let turn = talk.turns.first(where: { $0.id == id }) else { return talk.thread.has(id) ? .ready : .nothing }
        switch turn.state {
        case .sending, .working: return .working
        case .over: return .ready
        case .waits: return .failed
        }
    }

    private func turn(_ id: String, _ next: TalkActivity.Phase) async {
        (phase, began, told) = (next, now(), now())
        if next.isOver {
            guard !talk.onScreen, !(next == .ready && wasHeard) else { return await over(next, stays: 0) }
            // It rings for these, then stays on the lock screen by itself.
            await cards.change(id, state, ActionTalk.stays, next == .nothing ? nil : (settings.assistant, next.title))
            await sleep(6)
            guard card == id, phase == next else { return }
            await over(next, stays: next == .nothing ? 5 : ActionTalk.stays)
        } else {
            inEars = talk.willBeHeard(message ?? "")
            await cards.change(id, state, TalkActivity.sure, next == .asks ? (settings.assistant, next.title) : nil)
        }
    }
}

/// Short tones, so that somebody who isn't looking knows the microphone is open,
/// or shut again. Made here: there are no sound files.
enum TalkTone {
    case listening, sent, dropped

    private static let rate = 24_000.0

    private var notes: [(hertz: Double, seconds: Double)] {
        switch self {
        case .listening: return [(660, 0.08), (990, 0.11)]
        case .sent: return [(990, 0.07), (1320, 0.09)]
        case .dropped: return [(520, 0.10), (390, 0.14)]
        }
    }

    var seconds: Double { notes.reduce(0) { $0 + $1.seconds } }

    /// Each note comes up and goes down softly, or it would click.
    var samples: [Float] {
        notes.flatMap { hertz, seconds -> [Float] in
            let count = Int(seconds * TalkTone.rate), soft = 240
            return (0..<count).map { i in
                Float(sin(2 * .pi * hertz * Double(i) / TalkTone.rate) * 0.3 * min(1, Double(min(i, count - 1 - i)) / Double(soft)))
            }
        }
    }

    @MainActor private static var engine: AVAudioEngine?

    @MainActor
    func play() {
        let samples = samples
        guard let format = AVAudioFormat(standardFormatWithSampleRate: TalkTone.rate, channels: 1),
              let sound = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: AVAudioFrameCount(samples.count)) else { return }
        sound.frameLength = sound.frameCapacity
        samples.withUnsafeBufferPointer { sound.floatChannelData![0].update(from: $0.baseAddress!, count: samples.count) }
        let e = AVAudioEngine(), n = AVAudioPlayerNode()
        e.attach(n)
        e.connect(n, to: e.mainMixerNode, format: format)
        guard (try? e.start()) != nil else { return }
        n.scheduleBuffer(sound, at: nil)
        n.play()
        TalkTone.engine = e
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.6) { if TalkTone.engine === e { (TalkTone.engine, _) = (nil, e.stop()) } }
    }
}
