// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import Combine
import Foundation

/// The answers' sound: the one being heard, and the last few, to hear again.
@MainActor
final class AudioPlayer: ObservableObject {
    enum State: Equatable { case idle, playing, paused }

    @Published private(set) var state = State.idle
    /// Whose answer it is, by its message's id. Nil when nothing is on.
    @Published private(set) var message: String?

    /// How many answers' sound is kept, in memory only.
    static let kept = 8
    /// The longest an interruption is waited out.
    static let waits: TimeInterval = 60

    /// Tests hand in their own.
    var make: (SoundClip) -> Sounding = { SoundStream($0) }
    var take: () throws -> Void = { try SoundSession.shared.take(.play) }
    var letGo: () -> Void = { SoundSession.shared.letGo() }

    private var clips: [(id: String, clip: SoundClip)] = []
    /// Heard once at most, then gone.
    private var once: Set<String> = []
    private var stream: Sounding?
    private var interrupted = false
    private var round = 0
    private var listening: AnyCancellable?
    let events: PassthroughSubject<SoundEvent, Never>

    init(events: PassthroughSubject<SoundEvent, Never>? = nil) {
        self.events = events ?? SoundSession.shared.events
        listening = self.events.sink { [weak self] e in MainActor.assumeIsolated { self?.happened(e) } }
    }

    /// This message's sound, as far as it has come.
    func clip(_ id: String) -> SoundClip {
        if let there = clips.first(where: { $0.id == id }) { return there.clip }
        let new = SoundClip()
        clips.append((id, new))
        if clips.count > AudioPlayer.kept, let old = clips.firstIndex(where: { $0.id != message }) { clips.remove(at: old) }
        return new
    }

    /// Whether all of it is here to be heard again.
    func has(_ id: String) -> Bool {
        !once.contains(id) && clips.contains { $0.id == id && $0.clip.whole && !$0.clip.pcm.isEmpty }
    }

    /// Whether any of it is.
    func knows(_ id: String) -> Bool { clips.contains { $0.id == id } }

    /// Whether something is really to be heard: an answer that waits for a yes or no has gone quiet.
    var isSounding: Bool { state == .playing && stream?.isDry == false }

    /// What's being heard at this moment.
    var wave: [Float]? { state == .playing ? stream?.wave : nil }

    /// This one isn't to be heard again.
    func hearOnce(_ id: String) { once.insert(id) }

    func forget(_ id: String) { clips.removeAll { $0.id == id && id != message } }

    /// From its start, in place of whatever was on. Whether the phone let it.
    @discardableResult
    func play(_ id: String) -> Bool {
        halt()
        do { try take() } catch { return false }
        let new = make(clip(id))
        (stream, message, state) = (new, id, .playing)
        new.onEnd = { [weak self, weak new] _ in
            guard let self, let new, self.stream === new else { return }
            self.stop()
        }
        new.start()
        return stream === new
    }

    func stop() {
        guard stream != nil else { return }
        halt()
        letGo()
    }

    private func halt() {
        round += 1
        stream?.onEnd = nil
        stream?.stop()
        let was = message
        (stream, message, state, interrupted) = (nil, nil, .idle, false)
        if let was, once.contains(was) { forget(was) }
    }

    func pause() {
        guard state == .playing else { return }
        state = .paused
        stream?.pause()
    }

    func resume() {
        guard state == .paused else { return }
        guard (try? take()) != nil else { return stop() }
        (state, interrupted) = (.playing, false)
        stream?.resume()
    }

    private func happened(_ event: SoundEvent) {
        switch event {
        case .taken:
            guard state == .playing else { return }
            pause()
            interrupted = true
            let mine = round
            DispatchQueue.main.asyncAfter(deadline: .now() + AudioPlayer.waits) { [weak self] in
                guard let self, self.round == mine, self.interrupted else { return }
                self.stop()
            }
        case .givenBack(let goOn):
            guard interrupted else { return }
            if goOn { resume() } else { stop() }
        case .headphonesGone:
            stop()                            // never carried on out loud in the room
        case .reset:
            guard let stream else { return }
            if state == .playing, (try? take()) == nil { return stop() }
            stream.restart()
        }
    }
}
