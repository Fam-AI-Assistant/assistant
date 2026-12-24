// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import Combine
import SwiftUI
import UIKit

/// Everything that happens in the conversation on this phone: what's typed or
/// said goes to the Mac, the answer comes back as words and sound, and a
/// question waits for its yes or no. The screen (ContentView) only shows this.
@MainActor
final class Conversation: ObservableObject {
    enum Mic { case shut, opening, open }

    /// A question that's waiting.
    struct Asking: Equatable {
        let question: Question
        /// The message whose answer asked it.
        let message: String
        var sent = false
    }

    /// As much as the Mac takes in one message (assistant/phone_turns.py).
    static let textMost = 20_000
    /// Shorter than this is a slip of the thumb, there too.
    static let clipLeast = 0.25
    /// With this much talking in it, a recording nobody could make out is kept.
    static let worthKeeping = 1.5
    /// How long after they last talked finished jobs are still told out loud.
    static let talkedLately: TimeInterval = 600
    /// How long an answer nobody keeps stays on the screen. The Mac forgets it as soon.
    static let privateFor: Double = 120

    /// What came of something asked from outside the app (SiriAsk).
    enum Outside: Equatable {
        case answer(String)
        /// It wants a yes or no first.
        case question(String)
        /// Where somebody is: only the app itself shows that.
        case inside
        case later
        case no
    }

    /// How the microphone came to be shut, for whoever opened it from outside the app.
    enum MicEnd { case sent, answered, short, dropped, cutOff }

    @Published private(set) var thread = ConversationThread()
    @Published private(set) var turns: [Turn] = []
    @Published private(set) var asking: Asking?
    @Published private(set) var mic = Mic.shut
    @Published var draft = ""
    /// One line about what just went wrong, until the next thing they do.
    @Published private(set) var note: String?
    /// Whether answers to what's said are heard.
    @Published private(set) var wantsSound: Bool
    /// The row whose sound is being fetched, and the one the phone's own voice is reading.
    @Published private(set) var getting: String?
    @Published private(set) var reading: String?

    /// Told each time the Mac says what's new.
    var news: ((BridgeClient.Feed) -> Void)?
    /// For hands-free (HandsFreeController): "off" or "paused", as they said; that
    /// something waits for unlocking; and how each message ended. `words`: it was
    /// taken for theirs, and is in the conversation.
    var handsFree: ((String) -> Void)?
    var needsUnlock: (() -> Void)?
    /// Whether somebody is saying something hands-free now. An answer waits for them to finish.
    var isHearing: () -> Bool = { false }
    var ended: ((_ id: String, _ words: Bool, _ how: SafeSend.Over) -> Void)?
    /// An answer with where somebody is in it, or that changed who sees them, is over.
    var wasPrivate: (() -> Void)?

    let settings: SettingsStore
    let player: AudioPlayer
    private let microphone: Microphone
    private let voice: PhoneVoice
    private let ears: EarSpeaker?
    private let store: PendingStore
    private let kept: KeptSpeech
    private let saved: UserDefaults
    private let inEars: () -> Bool
    private let now: () -> Date
    private let sleep: (Double) async -> Void

    private(set) var onScreen = false
    private(set) var newest = ""
    /// An answer that wasn't said because nobody was there to hear it.
    private(set) var left: (id: String, at: Date, inEars: Bool)?
    /// Those being sent or answered right now, by a task each.
    @Published private var going: [String: Task<Void, Never>] = [:]
    /// How many pieces of each answer are here.
    private var had: [String: Int] = [:]
    /// Stopped here while the Mac couldn't be told.
    private var toStop: Set<String> = []
    /// What was heard hands-free, in memory only.
    private var overheard: [String: Data] = [:]
    /// Messages with something in them that's kept nowhere, not here either.
    private var alone: Set<String> = []
    private var newestBefore = ""
    private var offered: Set<String> = []
    private var micFor: Question?
    private var micRound = 0
    /// Opened with the app put away, or as good as: leaving the app doesn't end it.
    private var micByButton = false
    private(set) var opening: Task<Void, Never>?
    private(set) var micEnd = MicEnd.dropped
    /// Asked from outside, and what came of them, for whoever waits.
    private var outside: [String: Outside?] = [:]
    private var late: [String: (String, Outside) -> Void] = [:]
    private var shutSoon = false
    private var lastTalk = Date.distantPast
    private var finished: Set<String> = []
    private var toldAbout: Set<String> = []
    private var tellAgain = Date.distantPast
    private var feed: Task<Void, Never>?
    private var fetch: Task<Void, Never>?
    private var whose: Data?
    private var watching: Set<AnyCancellable> = []
    private var finishing = UIBackgroundTaskIdentifier.invalid

    init(settings: SettingsStore, player: AudioPlayer? = nil, microphone: Microphone, voice: PhoneVoice? = nil,
         ears: EarSpeaker? = nil, store: PendingStore? = nil, kept: KeptSpeech = .live, saved: UserDefaults = .standard,
         inEars: @escaping () -> Bool = { MainActor.assumeIsolated { SoundSession.shared.inEars } },
         now: @escaping () -> Date = { Date() },
         sleep: @escaping (Double) async -> Void = { try? await Task.sleep(nanoseconds: UInt64($0 * 1e9)) }) {
        self.settings = settings
        self.player = player ?? AudioPlayer()
        self.microphone = microphone
        self.voice = voice ?? OwnVoice()
        self.ears = ears
        self.store = store ?? .live
        self.kept = kept
        self.saved = saved
        self.inEars = inEars
        self.now = now
        self.sleep = sleep
        wantsSound = saved.object(forKey: "sound") as? Bool ?? true
        whose = settings.pairing?.key
        restore()
        microphone.onEnd = { [weak self] full in full ? self?.closeMic() : self?.cutOff() }
        self.voice.onEnd = { [weak self] in self?.reading = nil }
        self.player.objectWillChange.sink { [weak self] in self?.objectWillChange.send() }.store(in: &watching)
        if player == nil {
            self.player.take = { [weak self] in try SoundSession.shared.take(self?.onScreen == false ? .playUnder : .play) }
        }
        self.player.events.sink { [weak self] e in
            MainActor.assumeIsolated {
                // The phone's own voice, like the Mac's, is never carried on in the room.
                if case .givenBack = e { return }
                if self?.reading != nil { self?.hush() }
            }
        }.store(in: &watching)
        settings.$held.sink { [weak self] held in MainActor.assumeIsolated { self?.pairedAs(held.pairing?.key) } }.store(in: &watching)
    }

    var isOn: Bool { turns.contains(where: \.isOn) }
    /// The last thing they said, if it got stuck and is theirs to send again.
    var stuck: Turn? { turns.last.flatMap { if case .waits = $0.state { return $0 } else { return nil } } }
    var rows: [ConversationThread.Row] { thread.rows(besides: turns) }
    /// The phone shouldn't go dark on this.
    var isBusy: Bool { mic != .shut || !going.isEmpty || player.state != .idle }

    // MARK: whose it is

    /// Another Mac, or none any more: nothing of the last one's stays.
    private func pairedAs(_ key: Data?) {
        guard key != whose else { return }
        let was = whose
        whose = key
        guard was != nil else { return }
        feed?.cancel()
        fetch?.cancel()
        going.values.forEach { $0.cancel() }
        (feed, fetch, going, offered, finished, toldAbout) = (nil, nil, [:], [], [], [])
        (had, toStop, tellAgain, overheard, alone) = ([:], [], .distantPast, [:], [])
        for id in outside.keys { outside[id] = .some(.no) }
        late = [:]
        dropMic()
        hush()
        ears?.end(letGo: true)
        for t in turns { player.forget(t.id) }
        for r in thread.entries { r.message.map(player.forget) }
        (thread, turns, asking, note, draft, left, newest, lastTalk) = (ConversationThread(), [], nil, nil, "", nil, "", .distantPast)
        store.empty()
        kept.tidy(keeping: [])
        mutedAtMac = false
    }

    /// What was on its way when the app was closed.
    private func restore() {
        guard !store.waiting else { return }
        for p in store.all where p.tells { store.drop(p.id) }
        kept.tidy(keeping: Set(store.all.map(\.id)))
        let here = Set(turns.map(\.id))
        turns = store.all.filter { !here.contains($0.id) }.sorted { $0.at < $1.at }.map { p in
            Turn(id: p.id, at: p.at, pieces: p.words.map { [.init(mine: true, words: $0)] } ?? [], spoken: p.seconds > 0,
                 photo: p.photo == true, state: p.why.map { .waits($0) } ?? .sending)
        } + turns
        newest = turns.last?.id ?? ""
    }

    // MARK: on the screen, and off it

    func cameBack() {
        onScreen = true
        for t in turns where t.isPrivate && !t.isOn { clearSoon(t.id) }
        ears?.end(letGo: player.state == .idle)
        if store.waiting {
            store.load(now: now())
            restore()
        }
        guard settings.mayAsk else { return }
        pickUp()
        Task { await refresh() }
        follow()
        if let left, now().timeIntervalSince(left.at) < AnswerHold.stillWanted, left.id == newest, wantsSound, player.state == .idle,
           AnswerHold.step(onScreen: true, talking: mic != .shut, askedInEars: left.inEars, inEars: inEars(), waited: AnswerHold.waits) == .play {
            play(left.id)
        }
        left = nil
    }

    func wentAway() {
        onScreen = false
        clearPrivate()
        for i in turns.indices where turns[i].isPrivate { turns[i].pieces = [] }        // one that isn't over: not in iOS's picture of the app
        feed?.cancel()
        feed = nil
        if mic != .shut, !micByButton { cutOff() }
        stayAwake()
    }

    /// Long enough for the answer to come, as far as iOS lets an app that's put away.
    private func stayAwake() {
        guard !onScreen, !going.isEmpty else { return }
        if EarSpeaker.wanted(onItsWay: soundComing, inEars: inEars(), playing: player.state == .playing) { ears?.begin() }
        guard finishing == .invalid else { return }
        // A little longer, so that something just said is on its way before iOS stops the app.
        finishing = UIApplication.shared.beginBackgroundTask { [weak self] in MainActor.assumeIsolated { self?.outOfTime() } }
    }

    /// iOS stops the app now. Whoever was promised word of an answer is told to come and look.
    func outOfTime() {
        guard !late.isEmpty else { return finished(all: true) }
        for (id, tell) in late { tell(id, .later) }
        late = [:]
        Task {
            await sleep(0.5)                  // for the notification to be on its way
            finished(all: true)
        }
    }

    private var soundComing: Bool { wantsSound && going.keys.contains { store[$0]?.sound == true } }

    private func finished(all: Bool = false) {
        guard finishing != .invalid, all || going.isEmpty else { return }
        UIApplication.shared.endBackgroundTask(finishing)
        finishing = .invalid
    }

    // MARK: the conversation so far

    func refresh() async {
        guard let client = settings.makeClient() else { return }
        let mine = whose
        do {
            let page = try await client.thread()
            guard mine == whose else { return }
            thread.newest(page)
            turns.removeAll { t in
                guard case .over = t.state, !t.isPrivate else { return false }
                return thread.has(t.id)
            }
            settings.saw(nil)
        } catch let e as DoorError {
            if mine == whose { settings.saw(e) }
        } catch {}
    }

    func older() async {
        guard thread.more, let first = thread.entries.first?.at, let client = settings.makeClient() else { return }
        let mine = whose
        guard let page = try? await client.thread(before: first), mine == whose, thread.entries.first?.at == first else { return }
        thread.older(page)
    }

    // MARK: saying something

    func send() {
        let text = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return }
        note = nil
        guard text.unicodeScalars.count <= Conversation.textMost else {
            note = Pending.Why.tooLong.words
            return
        }
        draft = ""
        if asking != nil {
            Task { if await !answer(text), draft.isEmpty { draft = text } }
        } else {
            begin(Pending(id: Conversation.newId(), at: now(), words: text))
        }
    }

    /// Shows it a photo, with what they ask about it.
    func show(_ jpeg: Data, _ words: String) {
        note = nil
        let words = words.trimmingCharacters(in: .whitespacesAndNewlines)
        var p = Pending(id: Conversation.newId(), at: now(), words: words.isEmpty ? "What's this?" : words)
        p.photo = true
        guard words.unicodeScalars.count <= Conversation.textMost, kept.save(jpeg, p.id, .photo) else {
            note = "This phone couldn't keep the photo, so it wasn't sent. Its storage may be full."
            return
        }
        begin(p)
    }

    static func newId() -> String { UUID().uuidString.lowercased() }

    private func begin(_ p: Pending, posted: Bool = false, said: Date? = nil) {
        hush()
        clearPrivate()
        left = nil
        newest = p.id
        had[p.id] = nil
        toStop.remove(p.id)
        store.put(p)
        turns.removeAll { $0.id == p.id }
        turns.append(Turn(id: p.id, at: p.at, pieces: p.words.map { [.init(mine: true, words: $0)] } ?? [], spoken: p.seconds > 0,
                          tells: p.tells, photo: p.photo == true))
        run(p, posted: posted, said: said ?? p.at)
        stayAwake()
    }

    /// Something asked with the app closed. What came of it within `most`
    /// seconds, and if that's too soon, `after` is told later.
    func ask(_ words: String, within most: Double, after: @escaping (String, Outside) -> Void) async -> Outside {
        note = nil
        guard words.unicodeScalars.count <= Conversation.textMost else { return .no }
        let p = Pending(id: Conversation.newId(), at: now(), words: words)
        outside[p.id] = .some(nil)
        begin(p)
        for _ in 0..<Int(most / 0.2) {
            if let how = outside[p.id] ?? nil {
                outside[p.id] = nil
                return how
            }
            if let asking, asking.message == p.id {
                outside[p.id] = nil
                return .question(asking.question.text)
            }
            await sleep(0.2)
        }
        if let how = outside.removeValue(forKey: p.id) ?? nil { return how }
        late[p.id] = after
        return .later
    }

    private func tellOutside(_ id: String, _ how: SafeSend.Over) {
        guard outside[id] != nil || late[id] != nil else { return }
        let words = turns.first { $0.id == id }?.pieces.filter { !$0.mine }.map(\.words).joined(separator: " ") ?? ""
        let said: Outside
        switch how {
        case .lostTouch: said = .later                                  // it's asked for again when the app is opened
        case .ended(.answered), .ended(.stopped): said = alone.contains(id) ? .inside : words.isEmpty ? .no : .answer(words)
        default: said = .no
        }
        if outside[id] != nil { outside[id] = .some(said) }
        late.removeValue(forKey: id)?(id, said)
    }

    /// Whether this one's answer is on its way into their ears.
    func willBeHeard(_ id: String) -> Bool { store[id]?.sound == true && wantsSound && inEars() }

    private func run(_ p: Pending, posted: Bool, said: Date) {
        guard going[p.id] == nil else { return }
        guard let client = settings.makeClient() else { return over(p.id, .notSent(nil)) }
        let id = p.id, late = posted && now().timeIntervalSince(p.at) > AnswerHold.stillWanted
        if late { offered.insert(id) }
        let safe = SafeSend(
            post: { [weak self, kept] each in
                if p.tells { return try await client.finished(id, sound: p.sound, each: each) }
                if p.photo == true {
                    guard let jpeg = kept.read(id, .photo) else { throw DoorError.trouble }
                    return try await client.photo(id, p.words ?? "", jpeg, sound: p.sound, each: each)
                }
                if let words = p.words { return try await client.say(id, words, sound: p.sound, each: each) }
                guard let pcm = self?.overheard[id] ?? kept.read(id) else { throw DoorError.trouble }
                try await client.talk(id, pcm, sound: p.sound, how: p.how, each: each)
            },
            rest: { from, each in try await client.rest(id, from: from, each: each) },
            isNewest: { [weak self] in self?.newest == id }, now: now, sleep: sleep)
        going[id] = Task { [weak self] in
            let how = await safe.run(said: said, posted: posted, had: posted ? self?.had[id] ?? 0 : 0) { self?.took($0, id) }
            guard let self, !Task.isCancelled else { return }
            self.going[id] = nil
            self.over(id, how)
        }
    }

    /// Goes on with whatever this phone lost touch with.
    private func pickUp() {
        for id in toStop {
            guard let client = settings.makeClient() else { break }
            toStop.remove(id)
            Task { try? await client.stop(id) }
        }
        for p in store.all where p.why == nil && going[p.id] == nil { run(p, posted: true, said: p.at) }
    }

    private func change(_ id: String, _ what: (inout Turn) -> Void) {
        if let i = turns.firstIndex(where: { $0.id == id }) { what(&turns[i]) }
    }

    private func took(_ frame: Frame, _ id: String) {
        guard var p = store[id] else { return }
        had[id, default: 0] += 1
        change(id) { $0.state = .working }
        switch frame {
        case .heard(let words):
            guard !words.isEmpty else { break }
            p.words = words
            store.put(p)
            if p.photo != true { kept.drop(id) }        // the Mac keeps no photo, so sending it again takes this one
            overheard[id] = nil
            change(id) { t in
                if t.pieces.first?.mine == true { t.pieces[0] = .init(mine: true, words: words) } else {
                    t.pieces.insert(.init(mine: true, words: words), at: 0)
                }
            }
        case .said(let words): change(id) { $0.pieces.append(.init(mine: false, words: words)) }
        case .heardPrivately(let words):      // not in the store: what's sent again, if it comes to that, is what they said
            isAlone(id)
            guard !words.isEmpty else { break }
            change(id) { t in
                if t.pieces.first?.mine == true { t.pieces[0] = .init(mine: true, words: words) } else { t.pieces.insert(.init(mine: true, words: words), at: 0) }
            }
        case .saidPrivately(let words):
            isAlone(id)
            change(id) { $0.pieces.append(.init(mine: false, words: words)) }
        case .sound(let rate): player.clip(id).rate(rate)
        case .pcm(let sound):
            player.clip(id).add(sound)
            offer(p)
        case .ask(let q):
            change(id) { $0.pieces.append(.init(mine: false, words: q.text)) }
            asking = Asking(question: q, message: id)
            late.removeValue(forKey: id)?(id, .question(q.text))
        case .settled(let q): if asking?.question.id == q { asking = nil }
        case .muted(let on):
            mutedAtMac = on
            hears(!on)
        case .handsFree(let how): handsFree?(how)
        case .unlock: needsUnlock?()
        case .done: if player.knows(id) { player.clip(id).end() }
        case .silent, .unknown, .still: break
        }
    }

    // MARK: what's kept nowhere

    private func isAlone(_ id: String) {
        alone.insert(id)
        player.hearOnce(id)
        change(id) { $0.isPrivate = true }
    }

    /// Off the screen, those that are over: the conversation has what the Mac keeps in their place.
    private func clearPrivate(_ which: String? = nil) {
        for t in turns where t.isPrivate && (which == nil ? !t.isOn : which == t.id) {
            var broke = t.isOn
            if case .waits = t.state { broke = true }
            if broke {                        // it may be sent or asked for again: what they said stays for that, and what was answered goes
                change(t.id) { $0.pieces.removeAll { !$0.mine } }
                continue
            }
            turns.removeAll { $0.id == t.id }
            if player.message != t.id { player.forget(t.id) }
            if left?.id == t.id { left = nil }
        }
    }

    private func clearSoon(_ id: String) {
        guard onScreen else { return }        // it's still to be seen
        Task {
            await sleep(Conversation.privateFor)
            clearPrivate(id)
        }
    }

    private func over(_ id: String, _ how: SafeSend.Over) {
        defer {
            if alone.contains(id) {
                clearSoon(id)
                if how != .lostTouch { wasPrivate?() }
            }
            finished()
            if going.isEmpty, player.state == .idle { ears?.end(letGo: true) }
        }
        guard let p = store[id] else { return }
        tellOutside(id, how)
        let taken = p.words != nil || alone.contains(id)
        defer { if !p.tells { ended?(id, taken, how) } }
        if asking?.message == id, how != .lostTouch { asking = nil }
        if player.knows(id), how != .lostTouch { player.clip(id).end(whole: false) }
        if p.tells {
            store.drop(id)
            if how != .ended(.answered), how != .ended(.nothing) {
                toldAbout = []                // the Mac still has it to tell
                if how != .ended(.busy) { tellAgain = now() + 60 }
            }
            if how == .ended(.answered) || how == .ended(.stopped) {
                change(id) { $0.state = .over(.answered) }
                Task { await refresh() }
            } else {
                turns.removeAll { $0.id == id }
            }
            if case .refused(let e) = how { settings.saw(e) }
            return
        }
        if let heard = p.how, how != .lostTouch, !taken || heard.source == .follow && how == .ended(.nothing),
           heard.locked || heard.source == .follow || [.ended(.answered), .ended(.stopped), .ended(.nothing)].contains(how) {
            return neverMind(p, heard, how)
        }
        switch how {
        case .ended(.answered), .ended(.stopped), .ended(.gone):
            store.drop(id)
            kept.drop(id)
            change(id) { $0.state = .over(.answered) }
            if turns.first(where: { $0.id == id })?.pieces.isEmpty == true { turns.removeAll { $0.id == id } }
            Task {
                await refresh()
                tellWhatFinished()
            }
        case .ended(.nothing):
            if !taken, p.spoken >= Conversation.worthKeeping { return wait(p, .noWords) }
            forget(id)
            note = "I didn't catch that."
        case .ended(.lost), .ended(.trouble): wait(p, .lost)
        case .ended(.busy): wait(p, .notSent)
        case .notSent(let why):
            wait(p, now().timeIntervalSince(p.at) > PendingStore.sameId ? .lost : .notSent)
            if let why { settings.saw(why) }
        case .refused(let why):
            wait(p, why == .went(wrong: 413) || why == .went(wrong: 400) && p.words != nil ? .tooLong : .notSent)
            settings.saw(why)
        case .lostTouch:
            settings.saw(.noAnswer)           // it's asked for again as soon as the Mac answers anything
        }
    }

    /// Heard hands-free, and never taken for something the owner said to it: a
    /// television, or anybody at a locked phone. Nothing of it stays here.
    private func neverMind(_ p: Pending, _ heard: Overheard, _ how: SafeSend.Over) {
        forget(p.id)
        if newest == p.id { newest = newestBefore }
        switch how {
        case .ended(.answered), .ended(.stopped), .ended(.nothing), .ended(.busy), .ended(.gone): break
        case .refused(let e): settings.saw(e)
        default: if heard.source == .wake { note = "Something said hands-free didn't get to your Mac. Say it again." }
        }
    }

    private func wait(_ p: Pending, _ why: Pending.Why) {
        var p = store[p.id] ?? p
        if p.how != nil {                     // theirs, on their unlocked phone: from here it's like anything else they said
            if let pcm = overheard[p.id], kept.save(pcm, p.id) { overheard[p.id] = nil }      // with no room for it, it stays in memory
            p.how = nil
        }
        p.why = why
        store.put(p)
        change(p.id) { $0.state = .waits(why) }
    }

    private func forget(_ id: String) {
        store.drop(id)
        kept.drop(id)
        overheard[id] = nil
        turns.removeAll { $0.id == id }
    }

    /// Theirs to say, for one that's waiting.
    func sendAgain(_ id: String) {
        guard var p = store[id], let why = p.why, going[id] == nil else { return }
        note = nil
        p.why = nil
        guard why.isNew || now().timeIntervalSince(p.at) > PendingStore.sameId else { return begin(p, said: now()) }
        let pcm = p.words == nil ? kept.read(id) : nil, photo = p.photo == true ? kept.read(id, .photo) : nil
        forget(id)
        p = Pending(id: Conversation.newId(), at: now(), words: p.words, seconds: p.seconds, spoken: p.spoken, sound: p.sound, inEars: p.inEars,
                    photo: p.photo)
        if let pcm { kept.save(pcm, p.id) }
        if let photo { kept.save(photo, p.id, .photo) }
        begin(p)
    }

    func throwAway(_ id: String) {
        guard store[id]?.why != nil else { return }
        note = nil
        forget(id)
    }

    /// Enough of the answer that's coming or being heard.
    func stop() {
        hush()
        for id in turns.filter(\.isOn).map(\.id) {
            offered.insert(id)                // whatever comes of it isn't said
            guard let client = settings.makeClient() else { continue }
            Task {
                do { try await client.stop(id) } catch {
                    guard let t = turns.first(where: { $0.id == id }), t.isOn else { return }
                    // The Mac doesn't have it, or can't be told yet: it's over here at least.
                    going.removeValue(forKey: id)?.cancel()
                    if error as? DoorError != .notHere { toStop.insert(id) }
                    over(id, t.state == .working ? .ended(.stopped) : .notSent(nil))
                }
            }
        }
    }

    // MARK: talking

    /// `byButton`: the phone's own button (ActionTalk), maybe with the app put away.
    func openMic(byButton: Bool = false) {
        guard mic == .shut else { return }
        note = nil
        micByButton = byButton
        hush()
        micRound += 1
        let mine = micRound
        (mic, micFor, shutSoon) = (.opening, asking?.question, false)
        opening = Task {
            do {
                try await microphone.open(under: byButton && !onScreen)
                guard mine == micRound, mic == .opening else {
                    if mic == .shut { _ = microphone.close() }
                    return
                }
                mic = .open
                if shutSoon { closeMic() }
            } catch {
                guard mine == micRound else { return }
                mic = .shut
                note = (error as? MicTrouble ?? .wontOpen).words
            }
        }
    }

    /// They're done talking: it goes to the Mac.
    func closeMic() {
        if mic == .opening { shutSoon = true }
        guard mic == .open else { return }
        let clip = microphone.close()
        mic = .shut
        micEnd = .short
        guard clip.seconds >= Conversation.clipLeast else {
            note = "Hold the button while you talk, or tap it once to start and once to send."
            return
        }
        lastTalk = now()
        if let q = micFor {
            micEnd = .answered
            Task { await answer(q, clip.pcm) }
        } else {
            let p = pending(clip)
            guard kept.save(clip.pcm, p.id) else {
                note = "This phone couldn't keep what you said, so it wasn't sent. Its storage may be full."
                micEnd = .cutOff
                return
            }
            micEnd = .sent
            begin(p)
        }
    }

    private func pending(_ clip: Clip) -> Pending {
        Pending(id: Conversation.newId(), at: now(), seconds: clip.seconds, spoken: clip.spoken, sound: wantsSound, inEars: inEars())
    }

    /// Words the Mac kept while the phone was locked, and that they now want done.
    func say(_ words: String) {
        note = nil
        begin(Pending(id: Conversation.newId(), at: now(), words: words))
    }

    /// Something heard hands-free. The message it is, or belongs to; nil when it can't be sent now.
    func say(_ clip: Clip, _ how: Overheard) -> String? {
        guard mic == .shut else { return nil }
        lastTalk = now()
        if let asking {
            guard !asking.sent else { return nil }
            Task { await answer(asking.question, clip.pcm, how) }
            return asking.message
        }
        var p = pending(clip)
        p.how = how
        overheard[p.id] = clip.pcm
        let before = newest
        begin(p)
        newestBefore = before
        return p.id
    }

    /// Never mind.
    func dropMic() {
        micRound += 1
        if mic != .shut { (_, micEnd) = (microphone.close(), .dropped) }
        mic = .shut
    }

    /// Something took the microphone. What was said waits for them, and is never sent by itself.
    func cutOff() {
        micRound += 1
        guard mic != .shut else { return }
        micEnd = .cutOff
        let clip = microphone.close(), was = mic
        mic = .shut
        guard was == .open else { return }
        guard micFor == nil else {
            note = "You were cut off, so your answer wasn't sent."
            return
        }
        guard clip.spoken >= Conversation.clipLeast else { return }
        var p = pending(clip)
        p.why = .cutOff
        guard kept.save(clip.pcm, p.id) else { return }
        store.put(p)
        turns.append(Turn(id: p.id, at: p.at, pieces: [], spoken: true, state: .waits(.cutOff)))
    }

    /// What the newest message has been told so far.
    var lastWords: String? {
        if let on = turns.last(where: { $0.id == newest }) { return on.pieces.last { !$0.mine }?.words }
        return newest.isEmpty ? nil : thread.entries.last { $0.message == newest && $0.from_assistant }?.text
    }

    // MARK: a question

    /// Whether it got there.
    @discardableResult
    func answer(_ words: String) async -> Bool {
        guard let a = asking, !a.sent else { return false }
        return await answer(a.question) { client in
            try await client.answer(a.question.id, words)
            return words
        }
    }

    private func answer(_ q: Question, _ pcm: Data, _ how: Overheard? = nil) async {
        await answer(q, locked: how?.locked == true) { client in
            let got = try await client.answer(q.id, pcm, how: how)
            if let stops = got.hands_free { handsFree?(stops) }
            return got.ok ? got.heard : nil
        }
    }

    /// `ask` gives back the words, or nil when none could be made out. Sent
    /// again it does no harm: the Mac knows it had the first.
    @discardableResult
    private func answer(_ q: Question, locked: Bool = false, _ ask: (BridgeClient) async throws -> String?) async -> Bool {
        let message = asking?.question == q ? asking?.message : nil
        func here(_ what: (inout Asking) -> Void) { if asking?.question == q { what(&asking!) } }
        note = nil
        here { $0.sent = true }
        for n in 0..<4 {
            guard let client = settings.makeClient() else { break }
            do {
                guard let words = try await ask(client) else {
                    here { $0.sent = false }
                    note = "I didn't catch that. The question is still waiting."
                    return false
                }
                if asking?.question == q { asking = nil }
                if let message, !words.isEmpty {
                    change(message) { t in
                        let i = t.pieces.lastIndex { !$0.mine && $0.words == q.text }
                        t.pieces.insert(.init(mine: true, words: words), at: i.map { $0 + 1 } ?? t.pieces.count)
                    }
                }
                return true
            } catch DoorError.went(wrong: 409) where locked {
                // No conversation is open to a locked phone, so the Mac took no answer from it. The question may well be waiting yet.
                here { $0.sent = false }
                needsUnlock?()
                return false
            } catch DoorError.went(wrong: 409) {
                if asking?.question == q { asking = nil }
                note = "That question isn't waiting any more, so nothing was done with your answer."
                return false
            } catch let e as DoorError {
                guard e == .noAnswer || e == .went(wrong: 503) else {
                    settings.saw(e)
                    break
                }
            } catch { break }
            await sleep(Double(n + 1))
        }
        here { $0.sent = false }
        note = "Your answer didn't get to your Mac."
        return false
    }

    // MARK: hearing the answer

    /// Told by the Mac ("mute yourself"), and so its to undo. Lasts as long there as it runs.
    private var mutedAtMac: Bool {
        get { saved.bool(forKey: "mutedAtMac") }
        set { saved.set(newValue, forKey: "mutedAtMac") }
    }

    private func hears(_ on: Bool) {
        wantsSound = on
        saved.set(on, forKey: "sound")
        if !on { player.stop() }
    }

    /// The button at the top.
    func toggleSound() {
        hears(!wantsSound)
        guard wantsSound, mutedAtMac, asking == nil else { return }
        begin(Pending(id: Conversation.newId(), at: now(), words: "Unmute yourself."))
    }

    private func offer(_ p: Pending) {
        guard p.sound, wantsSound, p.id == newest, offered.insert(p.id).inserted else { return }
        let since = now()
        func settled() -> Bool {
            if isHearing() { return false }
            // Whoever asked hands-free is in the room. The Mac sends no sound where a locked phone is to stay quiet.
            switch AnswerHold.step(onScreen: onScreen || p.how != nil, talking: mic != .shut, askedInEars: p.inEars, inEars: inEars(),
                                   waited: now().timeIntervalSince(since)) {
            case .play: play(p.id)
            case .leave: left = (p.id, now(), p.inEars)
            case .wait: return false
            }
            return true
        }
        guard !settled() else { return }
        Task {
            repeat {
                await sleep(0.5)
                guard p.id == newest, wantsSound else { return }
            } while !settled()
        }
    }

    private func play(_ id: String) {
        hush()
        if player.play(id) { ears?.end() } else { left = (id, now(), store[id]?.inEars ?? false) }
    }

    /// Quiet, whatever was being heard.
    /// Nothing more of an answer is heard. Its words still come.
    func hush() {
        fetch?.cancel()
        (fetch, getting) = (nil, nil)
        player.stop()
        if reading != nil {
            reading = nil
            voice.stop()
        }
    }

    func look(_ row: String, _ message: String?) -> ListenButton.Look {
        if getting == row { return .getting }
        return reading == row || message != nil && player.message == message ? .playing : .idle
    }

    /// Hears a row: from this phone, from the Mac, or in the phone's own voice.
    func listen(_ row: String, _ message: String?, _ words: String, at: Date) {
        let was = look(row, message)
        hush()
        guard was == .idle, mic == .shut else { return }
        note = nil
        if let message, player.has(message) || going[message] != nil && player.knows(message) {
            player.play(message)
            return
        }
        guard let message, !alone.contains(message), now().timeIntervalSince(at) < PendingStore.sameId, let client = settings.makeClient() else { return read(row, words) }
        getting = row
        fetch = Task {
            player.forget(message)
            try? await client.rest(message, from: 0) { frame in
                guard self.getting == row || self.player.message == message else { return }
                switch frame {
                case .sound(let rate): self.player.clip(message).rate(rate)
                case .pcm(let sound):
                    self.player.clip(message).add(sound)
                    if self.getting == row {
                        self.getting = nil
                        self.player.play(message)
                    }
                case .done: if self.player.knows(message) { self.player.clip(message).end() }
                default: break
                }
            }
            guard !Task.isCancelled else { return }
            if player.knows(message) { player.clip(message).end(whole: false) }
            if getting == row {
                getting = nil
                read(row, words)
            }
        }
    }

    private func read(_ row: String, _ words: String) {
        reading = row
        voice.say(words)
    }

    // MARK: what finished meanwhile

    /// Hears from the Mac for as long as the app is on the screen.
    private func follow() {
        guard feed == nil, let client = settings.makeClient() else { return }
        feed = Task { [weak self] in
            var mark = "", failures = 0
            while !Task.isCancelled, self?.settings.mayAsk == true {
                do {
                    let got = try await client.feed(since: mark)
                    guard let self, !Task.isCancelled else { return }
                    if got.same != true {
                        (mark, self.finished) = (got.mark, Set((got.finished ?? []).map(\.id)))
                        self.news?(got)
                    }
                    failures = 0
                    self.settings.saw(nil)
                    self.pickUp()
                    self.tellWhatFinished()
                    await self.sleep(1)       // a Mac with a lot of news isn't asked without a breath
                } catch {
                    guard let self, !Task.isCancelled else { return }
                    failures += 1
                    // The first only finds that the last connection is gone.
                    if failures > 1 || error as? DoorError != .noAnswer { self.settings.saw(error as? DoorError ?? .trouble) }
                    await self.sleep(min(30, pow(2, Double(failures))))
                }
            }
            if !Task.isCancelled { self?.feed = nil }
        }
    }

    /// Only in a quiet moment: it's told once, and shouldn't be talked over.
    private func tellWhatFinished() {
        guard onScreen, !finished.isEmpty, finished != toldAbout, now() >= tellAgain, !isOn, asking == nil, mic == .shut, player.state == .idle,
              reading == nil, getting == nil, draft.isEmpty, settings.mayAsk else { return }
        toldAbout = finished
        begin(Pending(id: Conversation.newId(), at: now(), sound: wantsSound && now().timeIntervalSince(lastTalk) < Conversation.talkedLately,
                      inEars: inEars(), tells: true))
    }
}
