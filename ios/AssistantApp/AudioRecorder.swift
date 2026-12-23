// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import AVFoundation
import Combine
import Foundation

/// Something said, as the Mac wants it: 16,000 samples a second, 16 bits, the
/// little end first, one channel (assistant/phone_turns.py).
struct Clip: Equatable {
    static let rate = 16_000.0
    var pcm = Data()
    /// Seconds of it with somebody talking, going by loudness.
    var spoken = 0.0

    var seconds: Double { Double(pcm.count / 2) / Clip.rate }
}

enum MicTrouble: Error, Equatable {
    /// Just asked for the first time, and allowed. Nothing was recorded.
    case onlyAsked
    case notAllowed
    case wontOpen

    var words: String {
        switch self {
        case .onlyAsked: return "Ready. Tap or hold the button to talk."
        case .notAllowed: return "This app can't use the microphone. Allow it in the phone's Settings, under this app's name."
        case .wontOpen: return "The microphone wouldn't open. Something else may be using it. Try again in a moment."
        }
    }
}

/// What the conversation needs of a microphone. Tests have one of their own.
@MainActor
protocol Microphone: AnyObject {
    /// Called if it ends by itself: something took it, or it's `full`.
    var onEnd: ((_ full: Bool) -> Void)? { get set }
    /// `under`: the app is put away, and iOS lets it listen only under other apps' sound.
    func open(under: Bool) async throws
    /// Whether they've said yes to it. Only an app on the screen can ask.
    var isAllowed: Bool { get }
    /// Seconds of talking so far.
    var spoken: Double { get }
    /// What was said, and the microphone is shut.
    func close() -> Clip
}

/// Collects what's said. The sound comes in on a thread of its own.
final class ClipBuffer {
    static let loud = 0.01                    // -40 dB: talking, not a quiet room
    private let lock = NSLock()
    private var clip = Clip()
    private var level = 0.0

    func add(_ samples: [Int16]) {
        var talking = 0.0, most = 0.0
        for start in stride(from: 0, to: samples.count, by: 320) {
            let part = samples[start..<min(start + 320, samples.count)]
            let rms = (part.reduce(0.0) { $0 + Double($1) * Double($1) } / Double(part.count)).squareRoot() / 32768
            if rms > ClipBuffer.loud { talking += Double(part.count) / Clip.rate }
            most = max(most, rms)
        }
        lock.lock()
        samples.withUnsafeBytes { clip.pcm.append(contentsOf: $0) }
        clip.spoken += talking
        level = most
        lock.unlock()
    }

    /// Everything so far, and how loud it is right now.
    var now: (clip: Clip, level: Double) {
        lock.lock()
        defer { lock.unlock() }
        return (clip, level)
    }
}

/// Whatever the microphone gives, made into what the Mac wants.
final class ToClip {
    private let to = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: Clip.rate, channels: 1, interleaved: true)!
    private var converter: AVAudioConverter?

    func change(_ buffer: AVAudioPCMBuffer) -> [Int16] {
        guard buffer.format.sampleRate > 0, buffer.frameLength > 0 else { return [] }
        if converter?.inputFormat != buffer.format { converter = AVAudioConverter(from: buffer.format, to: to) }
        let room = AVAudioFrameCount(Double(buffer.frameLength) * Clip.rate / buffer.format.sampleRate) + 64
        guard let converter, let out = AVAudioPCMBuffer(pcmFormat: to, frameCapacity: room) else { return [] }
        var given = false
        var error: NSError?
        converter.convert(to: out, error: &error) { _, status in
            status.pointee = given ? .noDataNow : .haveData
            defer { given = true }
            return given ? nil : buffer
        }
        guard error == nil, let samples = out.int16ChannelData?[0] else { return [] }
        return Array(UnsafeBufferPointer(start: samples, count: Int(out.frameLength)))
    }
}

/// The phone's microphone, open only while the talk button says so.
@MainActor
final class AudioRecorder: ObservableObject, Microphone {
    /// As long as holding the Mac's talk key. The Mac takes a little more.
    static let most: TimeInterval = 300

    /// 0 to 1, for the ring around the button.
    @Published private(set) var level = 0.0
    var onEnd: ((Bool) -> Void)?

    private var engine: AVAudioEngine?
    private var heard = ClipBuffer()
    private var began = Date()
    private var tries = 0
    private var under = false
    private var round = 0                     // goes up each time it's opened or closed
    private var ticking: Timer?
    private var observer: NSObjectProtocol?
    private var listening: AnyCancellable?

    var isAllowed: Bool { AVAudioSession.sharedInstance().recordPermission == .granted }
    var spoken: Double { heard.now.clip.spoken }

    func open(under: Bool) async throws {
        switch AVAudioSession.sharedInstance().recordPermission {
        case .granted: break
        case .denied: throw MicTrouble.notAllowed
        default:
            // The question covers the button, so nobody is holding it any more.
            let yes = await withCheckedContinuation { c in AVAudioSession.sharedInstance().requestRecordPermission { c.resume(returning: $0) } }
            throw yes ? MicTrouble.onlyAsked : MicTrouble.notAllowed
        }
        heard = ClipBuffer()
        tries = 0
        round += 1
        self.under = under
        let mine = round
        // Whatever had the sound a moment ago (an answer just stopped, Siri) is letting go of it.
        // With the app put away the microphone itself can take a second and a half to be there.
        for left in (0...(under ? 3 : 1)).reversed() {
            do {
                try start()
                break
            } catch {
                shut()
                guard left > 0 else {
                    SoundSession.shared.letGo()
                    throw MicTrouble.wontOpen
                }
                try? await Task.sleep(nanoseconds: 500_000_000)
                guard mine == round else { throw MicTrouble.wontOpen }   // closed meanwhile, or opened again
            }
        }
        began = Date()
        listening = SoundSession.shared.events.sink { [weak self] e in
            MainActor.assumeIsolated {
                switch e {
                case .taken: self?.ended(full: false)
                case .reset: self?.again()
                default: break
                }
            }
        }
        let t = Timer(timeInterval: 0.05, repeats: true) { [weak self] _ in MainActor.assumeIsolated { self?.tick() } }
        RunLoop.main.add(t, forMode: .common)
        ticking = t
    }

    func close() -> Clip {
        round += 1
        shut()
        ticking?.invalidate()
        ticking = nil
        listening = nil
        level = 0
        SoundSession.shared.letGo()
        return heard.now.clip
    }

    private func start() throws {
        shut()                                // never two at once
        try SoundSession.shared.take(under ? .listenUnder : .listen)
        let e = AVAudioEngine(), format = e.inputNode.outputFormat(forBus: 0)
        guard format.sampleRate > 0, format.channelCount > 0 else { throw MicTrouble.wontOpen }
        let into = heard, change = ToClip()
        // No format of its own: one that doesn't fit is a crash, not an error.
        e.inputNode.installTap(onBus: 0, bufferSize: 2048, format: nil) { buffer, _ in into.add(change.change(buffer)) }
        engine = e
        e.prepare()
        try e.start()
        observer = NotificationCenter.default.addObserver(forName: .AVAudioEngineConfigurationChange, object: e, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated { self?.again() }
        }
    }

    private func shut() {
        if let observer { NotificationCenter.default.removeObserver(observer) }
        observer = nil
        engine?.inputNode.removeTap(onBus: 0)
        engine?.stop()
        engine = nil
    }

    /// The microphone changed under it. What was said so far stays.
    private func again() {
        guard engine != nil else { return }
        shut()
        tries += 1
        if tries > 3 || (try? start()) == nil { ended(full: false) }
    }

    private func tick() {
        level = min(1, heard.now.level * 8)
        if Date().timeIntervalSince(began) >= AudioRecorder.most { ended(full: true) }
    }

    /// Whoever opened it closes it, and gets what was said.
    private func ended(full: Bool) {
        ticking?.invalidate()
        ticking = nil
        onEnd?(full)
    }
}

/// The talk button: hold it while talking, or tap it once to start and once to
/// send. Only a finger really lifted sends anything. iOS can take a press away
/// without saying it ended, and then it goes on listening until the next tap.
struct TalkPress {
    enum Step: Equatable { case open, send, nothing }

    static let held: TimeInterval = 0.5
    private var began: Date?

    mutating func down(listening: Bool, now: Date = Date()) -> Step {
        began = listening ? nil : now
        return listening ? .nothing : .open
    }

    mutating func up(now: Date = Date()) -> Step {
        defer { began = nil }
        guard let began else { return .send }
        return now.timeIntervalSince(began) < TalkPress.held ? .nothing : .send
    }
}
