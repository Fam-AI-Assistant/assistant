// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import AVFoundation
import Combine
import LocalAuthentication
import UIKit

/// The microphone hands-free holds open. Tests have one of their own.
@MainActor
protocol RoomMic: AnyObject {
    /// `headset`: the headphones' own one, if they have one. `changed`: iOS stopped it, because what it's plugged into changed.
    func open(into ear: WakeEar, headset: Bool, changed: @escaping () -> Void) throws
    func close()
}

@MainActor
final class OpenMic: RoomMic {
    private var engine: AVAudioEngine?
    private var observer: NSObjectProtocol?

    func open(into ear: WakeEar, headset: Bool, changed: @escaping () -> Void) throws {
        shut()
        try SoundSession.shared.hold(headset: headset)
        let e = AVAudioEngine(), format = e.inputNode.outputFormat(forBus: 0), change = ToClip()
        guard format.sampleRate > 0, format.channelCount > 0 else { throw MicTrouble.wontOpen }
        e.inputNode.installTap(onBus: 0, bufferSize: 2048, format: nil) { buffer, _ in ear.add(change.change(buffer)) }
        engine = e
        e.prepare()
        try e.start()
        observer = NotificationCenter.default.addObserver(forName: .AVAudioEngineConfigurationChange, object: e, queue: .main) { _ in changed() }
    }

    func close() {
        shut()
        SoundSession.shared.release()
    }

    private func shut() {
        if let observer { NotificationCenter.default.removeObserver(observer) }
        observer = nil
        engine?.inputNode.removeTap(onBus: 0)
        engine?.stop()
        engine = nil
    }
}

/// What hands-free asks of the phone itself.
@MainActor
struct PhoneState {
    /// This app is on the screen, and the phone's own data is open.
    var unlocked: () -> Bool
    var hasPasscode: () -> Bool
    /// Asks for the microphone and for speech recognition. The first has to be a yes.
    var allowed: () async -> (mic: Bool, speech: Bool)
    var inOwnEars: () -> Bool
    var tone: (TalkTone) -> Void
    /// A notification, for when nobody is looking at the app.
    var tell: (String) async -> Void

    static func live(_ notices: Notices) -> PhoneState {
        PhoneState(
            unlocked: { UIApplication.shared.applicationState == .active && UIApplication.shared.isProtectedDataAvailable },
            hasPasscode: { LAContext().canEvaluatePolicy(.deviceOwnerAuthentication, error: nil) },
            allowed: {
                let s = AVAudioSession.sharedInstance()
                if s.recordPermission == .undetermined {
                    _ = await withCheckedContinuation { c in s.requestRecordPermission { c.resume(returning: $0) } }
                }
                guard s.recordPermission == .granted else { return (false, false) }
                return (true, await AppleCheck.ask())
            },
            inOwnEars: { SoundSession.shared.inOwnEars },
            tone: { $0.play() },
            tell: { words in _ = await notices.put(.answer("hands-free"), AppVersion.name, words) })
    }
}

/// Talking to the assistant with nobody touching the phone: it waits for "Hey"
/// and the name, sends what's said after it, and for a while after each answer
/// listens for more without the name. The phone may lock meanwhile.
///
/// It's switched on only on the unlocked phone, with the app on the screen, and
/// stays on until it's switched off, two hours pass without a word to it, or
/// something else takes the microphone. What may come of a thing said to a
/// locked phone is for the Mac to say (assistant/handsfree.py): this only tells
/// it, truthfully, whether the phone was unlocked all the while.
@MainActor
final class HandsFreeController: ObservableObject {
    enum State: Equatable {
        case off
        /// For the name.
        case waiting
        /// Somebody is saying something to it.
        case hearing
        /// The answer is on its way, or being heard.
        case answering
        /// Just after one: the name can be left out.
        case following
        /// They said "pause listening". The microphone is shut.
        case paused
        /// Something took the microphone, and it couldn't be had back.
        case stopped

        var isOn: Bool { self != .off && self != .stopped }
        var isOpen: Bool { isOn && self != .paused }
    }

    static let tick: TimeInterval = 0.1
    /// What's said is over after this much quiet, or this much once they've talked a while: people telling a story stop to think.
    static let quiet: TimeInterval = 3, longQuiet: TimeInterval = 5, longTalk: TimeInterval = 10
    /// Nothing was said after the name.
    static let nothing: TimeInterval = 6
    static let most: TimeInterval = 280       // the Mac takes about five minutes
    /// Not listened to for this long after an answer in the room, or its end is taken for them.
    static let echo: TimeInterval = 1
    /// Somebody talking, not a cup put down.
    static let begins: TimeInterval = 0.3
    static let unused: TimeInterval = 2 * 3600
    /// It's never on for longer: iOS takes its card down after eight hours, and nobody would see that it listens.
    static let longest: TimeInterval = 7.5 * 3600
    /// After one of its own tones, off the walls.
    static let toneEcho: TimeInterval = 0.3
    /// No sound at all for this long, not even a quiet room's: the microphone is dead.
    static let dead: TimeInterval = 4
    static let looks: TimeInterval = 5
    /// The talk button pressed this soon after somebody spoke: they may have called it, and it missed.
    static let missed: TimeInterval = 10
    /// Talking is this much louder than the room, in decibels, and never outside these.
    static let above = 10.0, least = -55.0, loudest = -22.0

    @Published private(set) var state = State.off
    /// Why it isn't on, or what it can't do.
    @Published private(set) var note: String?
    /// What a locked phone couldn't do, for them to send or not.
    @Published private(set) var held: String?
    @Published private(set) var starting = false

    let log = WakeTestLog()
    private let settings: SettingsStore
    private let talk: Conversation
    private let mic: RoomMic
    private let file: WakeFile?
    private let makeListener: () -> WakeListening?
    private let check: SecondCheck
    private let phone: PhoneState
    private let cards: Cards<HandsFreeActivity>
    private let now: () -> Date
    private let sleep: (Double) async -> Void
    private let events: PassthroughSubject<SoundEvent, Never>

    private(set) var ear: WakeEar?
    private var watching: Set<AnyCancellable> = []
    private var running: Task<Void, Never>?
    private(set) var checking: Task<Void, Never>?
    private var round = 0                     // goes up with each switching on and off
    private var card: String?
    private var whose: Data?

    /// Until when the phone wasn't unlocked with the app on the screen: still, if that's to come.
    private var away = Date.distantPast
    private var used = Date.distantPast
    private var since = Date.distantPast
    /// The microphone is to be opened again as soon as the talk button's is shut.
    private var stale = false
    /// Goes up when what waited for unlocking is dealt with, so an older answer about it doesn't count.
    private var heldRound = 0
    private var openedAt = Date.distantPast, lookedAt = Date.distantPast, takenAt: Date?
    // How loud it has been, a tick at a time.
    private var levels: [(at: Date, level: Double, loud: Bool, deaf: Bool)] = []
    // What's being said.
    private var source = Overheard.Source.wake
    private var began = Date(), beganUnlocked = false, saidFrom = Date()
    private var surely = (sure: 0.0, check: "none")
    // The answer.
    private var message: String?
    private var over: (words: Bool, how: SafeSend.Over)?
    private var quietSince = Date.distantPast
    /// The question they've had their moment to answer without the name.
    private var askedOnce: String?
    private var followsUntil = Date.distantPast
    private var deafUntil = Date.distantPast

    init(settings: SettingsStore, talk: Conversation, mic: RoomMic, phone: PhoneState, file: WakeFile? = .own,
         listener: @escaping () -> WakeListening? = WakeFile.open, check: SecondCheck? = nil, cards: Cards<HandsFreeActivity>? = nil,
         events: PassthroughSubject<SoundEvent, Never>? = nil, now: @escaping () -> Date = { Date() },
         sleep: @escaping (Double) async -> Void = { try? await Task.sleep(nanoseconds: UInt64($0 * 1e9)) }) {
        (self.settings, self.talk, self.mic, self.phone, self.file, makeListener) = (settings, talk, mic, phone, file, listener)
        (self.check, self.cards, self.now, self.sleep) = (check ?? AppleCheck(), cards ?? .live, now, sleep)
        self.events = events ?? SoundSession.shared.events
        whose = settings.pairing?.key
        talk.handsFree = { [weak self] how in self?.told(how) }
        talk.needsUnlock = { [weak self] in self?.waitsForUnlock() }
        talk.ended = { [weak self] id, words, how in
            guard let self, id == self.message else { return }
            self.over = (words, how)
        }
        talk.isHearing = { [weak self] in self.map { $0.state == .hearing || $0.checking != nil } ?? false }
        self.events.sink { [weak self] e in MainActor.assumeIsolated { self?.happened(e) } }.store(in: &watching)
        settings.$held.sink { [weak self] h in
            MainActor.assumeIsolated {
                guard let self else { return }
                if h.refused != nil { self.end(.off) }        // the Mac doesn't know this phone any more
                guard h.pairing?.key != self.whose else { return }
                self.whose = h.pairing?.key       // another Mac, or none
                self.heldRound += 1
                (self.held, self.note) = (nil, nil)
                self.end(.off)
            }
        }.store(in: &watching)
        settings.$me.sink { [weak self] me in
            MainActor.assumeIsolated { if let me, me.hands_free == nil { self?.end(.off) } }      // taken off the menu
        }.store(in: &watching)
        talk.$mic.sink { [weak self] m in
            MainActor.assumeIsolated {
                if m == .opening { self?.buttonPressed() }
                if m == .shut { self?.lookedAt = .distantPast }        // it may have taken the microphone from this one
            }
        }.store(in: &watching)
    }

    /// Whether there's anything to switch on: it's on this phone's menu.
    var isOffered: Bool { settings.me?.hands_free != nil }
    private var ours: BridgeClient.HandsFreeSettings? { settings.me?.hands_free }

    // MARK: on and off

    /// Why it can't be, before anything is asked of anybody.
    private var cant: String? {
        guard let ours else { return "Hands-free isn't on this phone's menu. That's in setup, at the Mac." }
        guard let file else {
            return "This app has nothing in it that listens for a name yet. Make it at the Mac, in setup's wake name step, then put the app on this phone again."
        }
        guard file.id == ours.listener else {
            return "What listens for the name has changed at the Mac. Put the app on this phone again: setup, then \u{201C}Put the app on a phone\u{201D}."
        }
        guard phone.hasPasscode() else { return "Set a passcode on this phone first. Without one, nothing tells the assistant who's talking to it." }
        return nil
    }

    func start() async {
        guard !state.isOpen, !starting, phone.unlocked() else { return }
        starting = true
        defer { starting = false }
        note = cant
        guard note == nil else { return }
        let may = await phone.allowed()
        guard may.mic else {
            note = MicTrouble.notAllowed.words
            return
        }
        // iOS's own questions cover the app, and it may have been put away meanwhile.
        for _ in 0..<20 where !phone.unlocked() { await sleep(0.1) }
        guard phone.unlocked(), cant == nil else { return }
        guard let listener = makeListener() else {
            note = "What listens for the name won't run on this phone. Put the app on it again, from the Mac."
            return
        }
        round += 1
        let mine = round
        ear = hearing(with: listener, mine)
        await clearCards()
        guard mine == round else { return }
        guard openMic() else {
            mic.close()
            end(.off)
            note = MicTrouble.wontOpen.words
            return
        }
        if !may.speech { note = "Without speech recognition it can't check what it heard, so it has to be much surer. You can allow it in the phone's Settings." }
        clear()
        (used, since, takenAt, away) = (now(), now(), nil, .distantPast)
        state = .waiting
        card = cards.allowed() ? try? cards.start(HandsFreeActivity(assistant: settings.assistant, since: since), .init(phase: .listening), HandsFreeActivity.sure, false) : nil
        opens()
        run()
    }

    private func hearing(with listener: WakeListening, _ mine: Int) -> WakeEar {
        WakeEar(listener, fired: { [weak self] it in MainActor.assumeIsolated { if self?.round == mine { self?.fired(it) } } },
                broke: { [weak self] in
                    MainActor.assumeIsolated {
                        guard let self, self.round == mine else { return }
                        self.end(.off)
                        self.note = "What listens for the name stopped working. Try again."
                    }
                }, now: now)
    }

    /// Tells the Mac it was switched on just now, by somebody who could unlock the phone.
    private func opens() {
        let id = Conversation.newId(), at = now(), mine = round
        Task {
            for n in 0..<5 {
                guard mine == round, let client = settings.makeClient() else { return }
                if (try? await client.handsFree(on: id, at: at)) != nil { return }
                await sleep(pow(2, Double(n)))
            }
        }
    }

    /// The button here, or on the card. Anybody may.
    func stop() {
        guard state != .off else { return }
        end(.off)
        note = nil
    }

    /// iOS may have closed the app since the card went up, and then nothing here knows of it.
    func stopFromCard() async {
        if state == .off { tellOff() } else { stop() }
        await clearCards()
    }

    private func end(_ to: State) {
        round += 1
        let was = state
        (running, checking) = (running.flatMap { $0.cancel(); return nil }, checking.flatMap { $0.cancel(); return nil })
        ear = nil
        message = nil
        guard was != .off || to != .off else { return }
        state = to
        takenAt = nil
        mic.close()
        if to == .off {
            clear()
            tellOff()
        } else { show(.stopped) }
        flush()
    }

    private func tellOff() {
        let mine = round
        Task {
            await clearCards()
            for n in 0..<4 {
                guard mine == round, let client = settings.makeClient() else { return }
                if (try? await client.handsFreeOff()) != nil { return }
                await sleep(pow(2, Double(n)))
            }
        }
    }

    private func clear() {
        (levels, source, over, askedOnce, spokenFor, lastLoud) = ([], .wake, nil, nil, 0, nil)
        (followsUntil, deafUntil) = (.distantPast, .distantPast)
    }

    /// Listens again, after a pause or a call. `proved`: iOS has just asked for a face or a passcode.
    func resume(proved: Bool = false) async {
        guard proved || phone.unlocked() else { return }
        if state.isOpen, takenAt != nil { return again() }
        guard !state.isOpen, !starting else { return }
        if phone.unlocked() { return await start() }
        starting = true
        defer { starting = false }
        if state == .off {                    // iOS closed the app meanwhile, and the card is what's left
            guard let up = cards.all().first else { return }
            (card, since) = (up.id, up.about.since)
            if ours == nil { await settings.look() }
        }
        guard !state.isOpen, cant == nil, now().timeIntervalSince(since) < HandsFreeController.longest, let listener = makeListener() else {
            await clearCards()
            end(.off)
            return await phone.tell("Hands-free couldn't be turned on again. Open the app to turn it on.")
        }
        round += 1
        let mine = round
        ear = hearing(with: listener, mine)
        guard openMic() else {
            end(.stopped)
            return
        }
        clear()
        (used, takenAt, state) = (now(), nil, .waiting)
        show(.listening)
        opens()
        run()
    }

    /// "Stop listening" and "pause listening", as the Mac made them out.
    private func told(_ how: String) {
        guard state.isOpen else { return }
        if how == "off" {
            end(.off)
        } else {
            round += 1
            (running, checking) = (running.flatMap { $0.cancel(); return nil }, checking.flatMap { $0.cancel(); return nil })
            (ear, message, state) = (nil, nil, .paused)
            mic.close()
            show(.paused)
        }
    }

    // MARK: the microphone

    private func openMic() -> Bool {
        guard let ear else { return false }
        ear.reopened()
        stale = false
        (openedAt, lookedAt) = (now(), now())
        do {
            try mic.open(into: ear, headset: ours?.ears == true) { [weak self] in
                MainActor.assumeIsolated {
                    // Right after opening it's this that changed it, and what's left is for the next look.
                    guard let self, self.now().timeIntervalSince(self.openedAt) > 1 else { return }
                    self.again()
                }
            }
        } catch { return false }
        return true
    }

    private func happened(_ e: SoundEvent) {
        guard state.isOpen else { return }
        switch e {
        case .taken:
            takenAt = now()
            if state == .hearing { done { back() } }
            show(.paused)                     // until it's given back, and a press asks for it if iOS never says so
        case .givenBack, .reset: again()
        case .headphonesGone: again()         // the microphone may have gone with them
        }
    }

    /// A fresh microphone, or it's over: iOS doesn't let an app that's put away have it back later.
    private func again() {
        guard state.isOpen else { return }
        guard talk.mic == .shut else {
            stale = true                      // the button's own microphone isn't to be cut off for this
            return
        }
        if state == .hearing { done { back() } }       // half of what was said is missing
        if openMic() {
            if takenAt != nil { show(.listening) }
            takenAt = nil
            return
        }
        guard !phone.unlocked() else { return }          // it's tried again while they're looking
        lost()
    }

    private func lost() {
        end(.stopped)
        note = "Hands-free stopped, because something else took the microphone."
        Task { await phone.tell("Hands-free stopped, because something else took the microphone. Open the app to turn it on again.") }
    }

    private func checkMic() {
        lookedAt = now()
        guard talk.mic == .shut else { return }        // the button has one of its own open
        let last = max(ear?.heardLast ?? .distantPast, openedAt)
        guard now().timeIntervalSince(last) > HandsFreeController.dead else { return }
        if takenAt != nil, !phone.unlocked() { return }                    // a call: iOS says when it's over
        again()
    }

    // MARK: on the screen, and off it

    func cameBack() {
        flush()
        if state.isOpen { checkMic() } else if state == .off, !starting { Task { await clearCards() } }
        askHeld()
    }

    /// The phone was locked, or the app put away: whatever is being said now may be anybody's.
    func wentAway() { away = .distantFuture }

    /// It's on the screen again, unlocked. What they had begun to say before that doesn't count as said to an unlocked phone.
    func isBack() { away = now() }

    private var isUnlocked: Bool { phone.unlocked() }
    private func unlocked(since: Date) -> Bool { isUnlocked && away < since }

    private func waitsForUnlock() {
        askedOnce = talk.asking?.question.id  // a locked phone's yes or no doesn't count for now
        if state.isOpen { show(.unlock) }
        if isUnlocked { askHeld() }
    }

    private func askHeld() {
        guard isOffered, settings.mayAsk, let client = settings.makeClient() else { return }
        let mine = heldRound
        Task {
            guard let words = try? await client.held(), mine == heldRound else { return }
            held = words.isEmpty ? nil : words
            if state.isOpen, isUnlocked { show(.listening) }
        }
    }

    /// Theirs to say, once it's unlocked.
    func sendHeld() {
        guard let words = held, isUnlocked, talk.asking == nil else { return }
        dropHeld()
        talk.say(words)
    }

    func dropHeld() {
        heldRound += 1
        held = nil
        guard let client = settings.makeClient() else { return }
        Task { _ = try? await client.held(forget: true) }
    }

    // MARK: the name

    private func fired(_ it: WakeEar.Fired) {
        guard listensForTheName, checking == nil, let file, let ear else { return }
        let mine = round, at = now(), unlockedThen = isUnlocked
        let from = at.addingTimeInterval(-Double(ear.end - it.from) / Clip.rate)
        // Whatever comes of it, what they go on to say isn't missed. What's being said already is kept from its own beginning.
        if state != .hearing { ear.keep(from: it.from) }
        checking = Task {
            let heard = await check.words(in: it.sound, hint: file.name)
            guard mine == round, !Task.isCancelled else { return }
            checking = nil
            let how = WakeName.check(heard, file.name), wakes = WakeName.wakes(it.sure, heard, file.name)
            jot(.init(at: at.timeIntervalSince1970, what: wakes ? .woke : .nearly, sure: Double(it.sure), check: how, locked: !unlockedThen))
            guard wakes, state.isOpen, talk.mic == .shut, state != .hearing || source == .follow else { return forget() }
            surely = (Double(it.sure), how)
            ear.keep(from: it.from)
            hear(.wake, from: from, unlocked: unlockedThen && from > away)
            talk.hush()                       // they may be talking over an answer in their ears
            let since = talked(since: at)     // the check took a moment
            (spokenFor, lastLoud) = (since.seconds, since.last)
            // Only if they stopped after the name: it would be in the way of what they're saying.
            if since.last == nil { tone(.listening) }
        }
    }

    /// Lets go of what was held, unless somebody is being heard.
    private func forget() { if state != .hearing { ear?.letGo() } }

    private var listensForTheName: Bool {
        guard state.isOpen, talk.mic == .shut, talk.asking?.sent != true, now() >= deafUntil else { return false }
        return state != .hearing || source == .follow
    }

    /// Its own tones aren't somebody talking.
    private func tone(_ what: TalkTone) {
        if !phone.inOwnEars() { deafUntil = max(deafUntil, now().addingTimeInterval(what.seconds + HandsFreeController.toneEcho)) }
        phone.tone(what)
    }

    // MARK: what's said

    /// `began`: about when they began.
    private func hear(_ source: Overheard.Source, from: Date, unlocked: Bool) {
        (self.source, saidFrom, beganUnlocked, began) = (source, from, unlocked, now())
        state = .hearing
    }

    /// Nothing came of it.
    private func back() {
        ear?.letGo()
        state = message != nil ? .answering : now() < followsUntil ? .following : .waiting
    }

    private func sendIt(spoken: Double) {
        guard let ear else { return }
        let pcm = ear.kept().withUnsafeBytes { Data($0) }
        ear.letGo()
        let how = Overheard(source: source, locked: !(beganUnlocked && unlocked(since: saidFrom)), at: saidFrom, ears: ours?.ears == true && phone.inOwnEars())
        guard let id = talk.say(Clip(pcm: pcm, spoken: spoken), how) else { return back() }
        if source == .wake { tone(.sent) }
        // Another answer may be waiting for this one's yes or no, and goes on after it.
        (message, over, quietSince, askedOnce, state) = (id, nil, now(), nil, .answering)
    }

    // MARK: a tick at a time

    private func run() {
        let mine = round
        running = Task { [weak self] in
            while !Task.isCancelled {
                guard let self, self.round == mine else { return }
                self.look(at: self.now())
                await self.sleep(HandsFreeController.tick)
            }
        }
    }

    /// Everything that happens by itself. Tests call it with a clock of their own.
    func look(at t: Date) {
        guard state.isOpen, let ear else { return }
        if stale { again() } else if t.timeIntervalSince(lookedAt) >= HandsFreeController.looks { checkMic() }
        guard state.isOpen, self.ear === ear else { return }
        if t.timeIntervalSince(used) >= HandsFreeController.unused, state == .waiting {
            end(.off)
            note = "Hands-free turned itself off, after two hours with nothing said to it."
            return
        }
        if t.timeIntervalSince(since) >= HandsFreeController.longest, state == .waiting {
            end(.off)
            note = "Hands-free turned itself off, after most of a day. Turn it on again if you still want it."
            Task { await phone.tell("Hands-free turned itself off, after most of a day. Open the app to turn it on again.") }
            return
        }
        let playing = talk.player.isSounding || talk.reading != nil
        if playing, !phone.inOwnEars() { deafUntil = t.addingTimeInterval(HandsFreeController.echo) }
        // What's said with the talk button goes its own way.
        if talk.mic != .shut { deafUntil = max(deafUntil, t.addingTimeInterval(HandsFreeController.toneEcho)) }
        measure(ear.loudness(), t)
        ear.listen(listensForTheName)
        switch state {
        case .hearing: hearing(t)
        case .answering: answering(t, playing)
        case .following: following(t)
        default: break
        }
    }

    private func measure(_ level: Double, _ t: Date) {
        let db = 20 * log10(max(level, 1e-7))
        // The assistant's own voice isn't how loud the room is.
        let deaf = t < deafUntil, sorted = levels.filter { !$0.deaf }.map(\.level).sorted()
        let room = sorted.isEmpty ? HandsFreeController.least : sorted[(sorted.count - 1) / 5]
        let line = min(HandsFreeController.loudest, max(HandsFreeController.least, room + HandsFreeController.above))
        levels.append((t, db, db >= line && !deaf, deaf))
        levels.removeAll { t.timeIntervalSince($0.at) > 10 }
    }

    /// Seconds of talking since then, and when the last of it was.
    private func talked(since: Date) -> (seconds: Double, last: Date?) {
        let loud = levels.filter { $0.loud && $0.at > since }
        return (Double(loud.count) * HandsFreeController.tick, loud.last?.at)
    }

    private var spokenFor = 0.0
    private var lastLoud: Date?

    private func hearing(_ t: Date) {
        guard talk.mic == .shut else { return back() }
        if levels.last?.loud == true { (spokenFor, lastLoud) = (spokenFor + HandsFreeController.tick, t) }
        let so = t.timeIntervalSince(began)
        guard spokenFor >= HandsFreeController.begins else {
            guard so >= HandsFreeController.nothing else { return }
            if source == .wake {
                wrong()
                tone(.dropped)
            }
            return done { back() }
        }
        let quiet = t.timeIntervalSince(lastLoud ?? began)
        if quiet >= (spokenFor >= HandsFreeController.longTalk ? HandsFreeController.longQuiet : HandsFreeController.quiet) || so >= HandsFreeController.most {
            let spoken = spokenFor
            done { sendIt(spoken: spoken) }
        }
    }

    private func done(_ what: () -> Void) {
        (spokenFor, lastLoud) = (0, nil)
        what()
    }

    private func wrong() {
        jot(.init(at: now().timeIntervalSince1970, what: .wrong, sure: surely.sure, check: surely.check, locked: !isUnlocked))
    }

    private func answering(_ t: Date, _ playing: Bool) {
        guard let message else { return back() }
        if playing || talk.player.state != .idle && talk.asking == nil { quietSince = t }
        // A question: they can say yes or no to it once it has been said.
        if let asking = talk.asking, asking.message == message, !asking.sent {
            if askedOnce != asking.question.id, t.timeIntervalSince(quietSince) >= HandsFreeController.echo {
                askedOnce = asking.question.id
                follow(until: t.addingTimeInterval(max(15, ours?.follow_up_s ?? 0)))
            }
            return
        }
        guard t.timeIntervalSince(quietSince) >= 0.5 else { return }
        guard let over else {
            // It was thrown away some other way: nobody will say it's over.
            if !talk.isOn, talk.asking == nil, t.timeIntervalSince(quietSince) >= HandsFreeController.looks {
                self.message = nil
                back()
            }
            return
        }
        // Its sound may be a moment behind its words.
        self.message = nil
        let answered = over.how == .ended(.answered)
        if !over.words {
            talk.player.forget(message)       // a locked phone's: not to be heard again here
            if source == .wake, over.how == .ended(.nothing) { wrong() }
        }
        if answered { used = t }
        guard answered, over.words else { return back() }
        // Past the Mac's own quiet minutes a locked phone would only be told to unlock.
        let most = isUnlocked || ours?.locked == "everything" ? .infinity : (ours?.minutes ?? 0) * 60
        let window = min(ours?.follow_up_s ?? 0, most)
        if window >= 5 { follow(until: t.addingTimeInterval(window)) } else {
            followsUntil = .distantPast
            back()
        }
    }

    private func follow(until: Date) {
        (followsUntil, state) = (until, .following)
    }

    private func following(_ t: Date) {
        guard talk.mic == .shut else { return }
        let lately = talked(since: t.addingTimeInterval(-0.6))
        if lately.seconds >= HandsFreeController.begins, let ear {
            let from = t.addingTimeInterval(-1)
            ear.keep(from: ear.end - Int(Clip.rate))
            hear(.follow, from: from, unlocked: isUnlocked && from > away)
            (spokenFor, lastLoud) = (lately.seconds, t)
            return
        }
        if message != nil, talk.asking == nil || talk.asking?.sent == true || over != nil { state = .answering } else if t >= followsUntil { back() }
    }

    /// The talk button, or the phone's own: what they say with it is sent the usual way.
    private func buttonPressed() {
        guard state.isOpen else { return }
        used = now()
        if state == .waiting, let last = levels.last(where: \.loud)?.at, now().timeIntervalSince(last) < HandsFreeController.missed {
            jot(.init(at: now().timeIntervalSince1970, what: .missed, sure: 0, check: "none", locked: !isUnlocked))
        }
        ear?.listen(false)
        followsUntil = .distantPast
        if state == .hearing || state == .following { done { back() } }
    }

    // MARK: the card, and how it went

    private func show(_ phase: HandsFreeActivity.Phase) {
        guard let card else { return }
        Task { await cards.change(card, .init(phase: phase), HandsFreeActivity.sure, phase == .unlock || phase == .stopped ? (settings.assistant, phase.words(settings.assistant).title) : nil) }
    }

    /// None left over, from before iOS closed the app either.
    func clearCards() async {
        card = nil
        for up in cards.all() { await cards.end(up.id, nil, 0) }
    }

    private func jot(_ e: WakeTestLog.Event) {
        log.add(e)
        if log.events.count >= WakeTestLog.enough { flush() }
    }

    private func flush() {
        guard settings.mayAsk, isOffered else { return }
        let client = settings.makeClient()
        Task { await log.send(client) }
    }
}
