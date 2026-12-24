// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import AVFoundation
import Foundation

// An answer as it comes from the Mac, and playing its sound while the rest is
// still being made. The Mac's side is assistant/phone_replies.py, and the two
// have to match.

/// Something the assistant wants a yes or no to, before it does it.
struct Question: Equatable {
    let id: String
    let text: String
    /// How long the Mac waits before no answer counts as no.
    let seconds: Double
}

/// How an answer ended.
enum Ending: String {
    case answered, stopped, nothing, busy, trouble, lost, gone
}

/// One piece of an answer.
enum Frame: Equatable {
    case heard(String)
    case said(String)
    /// The same, with where somebody is in it. Shown and heard once, and kept nowhere.
    case heardPrivately(String)
    case saidPrivately(String)
    /// The sound after this is made at this many samples a second.
    case sound(rate: Double)
    case pcm(Data)
    case silent
    case ask(Question)
    case settled(String)
    case muted(Bool)
    /// They said to stop listening for the name, or to pause it.
    case handsFree(String)
    /// What was said waits at the Mac for the phone to be unlocked.
    case unlock
    case done(Ending)
    /// From a newer Mac. It counts, and nothing is done with it.
    case unknown
    /// Only keeps the line open, and isn't counted.
    case still
}

/// Puts the frames back together from the bytes, however they arrive.
struct FrameReader {
    struct Broken: Error {}

    /// The Mac's own are a second of sound at most.
    static let most = 4_000_000

    private var head: [UInt8] = []
    private var body: [UInt8] = []
    private var left = 0

    mutating func take(_ byte: UInt8) throws -> Frame? {
        if head.count < 5 {
            head.append(byte)
            guard head.count == 5 else { return nil }
            left = head[1...].reduce(0) { $0 << 8 | Int($1) }
            guard left <= FrameReader.most, [0x4A, 0x53, 0x2E].contains(head[0]) else { throw Broken() }
            body.reserveCapacity(left)
        } else {
            body.append(byte)
            left -= 1
        }
        guard left == 0 else { return nil }
        defer { (head, body) = ([], []) }
        switch head[0] {
        case 0x4A: return try FrameReader.json(Data(body))
        case 0x53:
            guard body.count % 2 == 0 else { throw Broken() }
            return .pcm(Data(body))
        default: return .still
        }
    }

    private static func json(_ data: Data) throws -> Frame {
        guard let said = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else { throw Broken() }
        if let how = said["done"] as? String { return .done(Ending(rawValue: how) ?? .trouble) }
        let alone = said["private"] as? Bool == true
        if let words = said["heard"] as? String { return alone ? .heardPrivately(words) : .heard(words) }
        if let words = said["said"] as? String { return alone ? .saidPrivately(words) : .said(words) }
        if said["sound"] != nil, let rate = said["rate"] as? Double, (8000...96_000).contains(rate) { return .sound(rate: rate) }
        if said["silent"] != nil { return .silent }
        if let q = said["ask"] as? [String: Any], let id = q["id"] as? String, let text = q["text"] as? String {
            return .ask(Question(id: id, text: text, seconds: q["seconds"] as? Double ?? 300))
        }
        if let id = said["settled"] as? String { return .settled(id) }
        if let on = said["muted"] as? Bool { return .muted(on) }
        if let how = said["hands_free"] as? String { return .handsFree(how) }
        if said["unlock"] as? Bool == true { return .unlock }
        return .unknown
    }
}

/// Sound at one rate, made into another. The Mac may change voices halfway
/// through an answer, and they don't all have the same rate.
struct RateChange {
    let from: Double
    let to: Double
    private var at = 0.0
    private var last: Int16?

    init(from: Double, to: Double) { (self.from, self.to) = (from, to) }

    mutating func change(_ new: [Int16]) -> [Int16] {
        let all = (last.map { [$0] } ?? []) + new
        guard all.count > 1 else {
            last = all.last ?? last
            return []
        }
        var out: [Int16] = []
        while Int(at) + 1 < all.count {
            let i = Int(at), part = at - Double(i)
            out.append(Int16((Double(all[i]) * (1 - part) + Double(all[i + 1]) * part).rounded()))
            at += from / to
        }
        at -= Double(all.count - 1)
        last = all.last
        return out
    }
}

/// One answer's sound: what has come so far, and whether there's more to come.
@MainActor
final class SoundClip {
    /// The rate of its first stretch. Whatever comes at another is changed to it.
    private(set) var rate = 0.0
    /// 16 bits, little end first, one channel.
    private(set) var pcm = Data()
    private(set) var ended = false
    /// Nothing of it was lost on the way.
    private(set) var whole = false
    /// Told when either has changed.
    var changed: (() -> Void)?
    private var change: RateChange?

    var seconds: Double { rate > 0 ? Double(pcm.count / 2) / rate : 0 }

    func rate(_ new: Double) {
        if rate == 0 { rate = new }
        change = new == rate ? nil : RateChange(from: new, to: rate)
    }

    func add(_ new: Data) {
        guard rate > 0, !ended, !new.isEmpty else { return }
        if change != nil {
            let samples = change!.change(new.withUnsafeBytes { $0.bindMemory(to: Int16.self).map { Int16(littleEndian: $0) } })
            samples.withUnsafeBytes { pcm.append(contentsOf: $0) }
        } else {
            pcm.append(new)
        }
        changed?()
    }

    func end(whole: Bool = true) {
        guard !ended else { return }
        (ended, self.whole) = (true, whole)
        changed?()
    }
}

/// What AudioPlayer needs of the thing that makes the sound. Tests have a silent one.
@MainActor
protocol Sounding: AnyObject {
    var onEnd: ((Bool) -> Void)? { get set }
    func start()
    func pause()
    func resume()
    func restart()
    func stop()
    /// What's being heard at this moment, as the orb draws it.
    var wave: [Float]? { get }
    /// Waiting for more to come, with nothing to be heard meanwhile.
    var isDry: Bool { get }
}

extension Sounding {
    var wave: [Float]? { nil }
    var isDry: Bool { false }
}

/// Plays a clip from its first bit on, while the rest is still arriving.
///
/// iOS stops the engine whenever the sound's way out changes under it (a car
/// taking over, earbuds changing modes) and never starts it again by itself, so
/// a stream starts its own again and goes on from the last bit that was heard.
/// If the sound is taken away for good, it says so instead of going quiet.
@MainActor
final class SoundStream: Sounding {
    /// Tests turn it down to nothing.
    static var volume: Float = 1

    /// Whether it was heard to the end. False: the sound was taken away.
    var onEnd: ((Bool) -> Void)?

    static let startsWith = 0.2               // seconds of sound, so it doesn't stutter at the start
    static let piece = 0.2
    static let ahead = 3.0                    // how much is handed to the engine at a time
    static let restartsMost = 3
    static let stuck = 3.0                    // sound waiting and none of it heard for this long

    private let clip: SoundClip
    private var engine: AVAudioEngine?
    private var node = AVAudioPlayerNode()
    private var given = 0                     // bytes handed to the engine
    private(set) var heard = 0                // bytes it has played
    private var round = 0                     // goes up with each engine, so what's left of the last one is ignored
    private var restarts = 0
    private var paused = false
    private var over = false
    private var progress = Date()
    private var quiet = 0
    private var watch: Timer?
    private var observer: NSObjectProtocol?

    init(_ clip: SoundClip) { self.clip = clip }

    func start() {
        clip.changed = { [weak self] in self?.pump() }
        pump()
    }

    private func bytes(_ seconds: Double) -> Int { Int(seconds * clip.rate) * 2 }

    private func pump() {
        guard !over, !paused else { return }
        if engine == nil {
            guard clip.ended || clip.rate > 0 && clip.pcm.count - heard >= bytes(SoundStream.startsWith) else { return }
            guard heard < clip.pcm.count else { return finish(true) }
            guard open() else { return finish(false) }
        }
        while given < clip.pcm.count, given - heard < bytes(SoundStream.ahead) { give() }
        if clip.ended, heard >= clip.pcm.count { finish(true) }
    }

    private func give() {
        let end = min(given + max(2, bytes(SoundStream.piece)), clip.pcm.count), size = end - given
        guard let format = AVAudioFormat(standardFormatWithSampleRate: clip.rate, channels: 1),
              let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: AVAudioFrameCount(size / 2)),
              let out = buffer.floatChannelData?[0] else { return finish(false) }
        buffer.frameLength = AVAudioFrameCount(size / 2)
        clip.pcm.subdata(in: given..<end).withUnsafeBytes { raw in
            for (i, s) in raw.bindMemory(to: Int16.self).enumerated() { out[i] = Float(Int16(littleEndian: s)) / 32768 }
        }
        if given == heard { progress = Date() }                  // the first after a gap: it's timed from now
        given = end
        let mine = round
        node.scheduleBuffer(buffer, completionCallbackType: .dataPlayedBack) { [weak self] _ in
            DispatchQueue.main.async { MainActor.assumeIsolated { self?.played(size, mine) } }
        }
    }

    private func played(_ size: Int, _ of: Int) {
        guard !over, of == round else { return }
        heard += size
        progress = Date()
        pump()
    }

    /// A new engine, going on from what was heard. Whether it runs.
    private func open() -> Bool {
        close()
        guard let format = AVAudioFormat(standardFormatWithSampleRate: clip.rate, channels: 1) else { return false }
        let e = AVAudioEngine()
        node = AVAudioPlayerNode()
        given = heard
        e.attach(node)
        e.connect(node, to: e.mainMixerNode, format: format)
        e.mainMixerNode.outputVolume = SoundStream.volume
        e.prepare()
        guard (try? e.start()) != nil, e.isRunning else { return false }
        engine = e
        observer = NotificationCenter.default.addObserver(forName: .AVAudioEngineConfigurationChange, object: e, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated { self?.wayOutChanged() }
        }
        node.play()
        progress = Date()
        quiet = 0
        let t = Timer(timeInterval: 0.5, repeats: true) { [weak self] _ in MainActor.assumeIsolated { self?.look() } }
        RunLoop.main.add(t, forMode: .common)
        watch = t
        return true
    }

    private func close() {
        round += 1                            // stopping it says everything it had left was played
        watch?.invalidate()
        watch = nil
        if let observer { NotificationCenter.default.removeObserver(observer) }
        observer = nil
        if let engine {
            node.stop()
            engine.stop()
        }
        engine = nil
    }

    private func wayOutChanged() {
        guard !over, !paused, let engine, !engine.isRunning else { return }
        guard restarts < SoundStream.restartsMost else { return finish(false) }
        restarts += 1
        restart()
    }

    /// Goes on from the last bit heard, with everything new underneath it.
    func restart() {
        guard !over else { return }
        close()
        if !paused { pump() }
    }

    /// Two looks in a row at a sound that isn't one, and it's over.
    private func look() {
        guard !over, !paused else { return }
        let fine = engine?.isRunning == true && (given <= heard || Date().timeIntervalSince(progress) < SoundStream.stuck)
        quiet = fine ? 0 : quiet + 1
        if quiet >= 2 { finish(false) }
    }

    func pause() {
        paused = true
        close()                               // an interruption stops the engine anyway, and playing on a stopped one is a crash
    }

    func resume() {
        paused = false
        pump()
    }

    /// The last fifteenth of a second heard, in as many points as the orb has.
    var wave: [Float]? {
        guard !over, !paused, engine != nil else { return nil }
        let at = heard + min(given - heard, max(0, bytes(Date().timeIntervalSince(progress))))
        return SoundStream.wave(clip.pcm, at: at, long: bytes(1 / 15.0))
    }

    var isDry: Bool { !over && !clip.ended && given <= heard && heard >= clip.pcm.count }

    nonisolated static func wave(_ pcm: Data, at: Int, long: Int) -> [Float]? {
        let n = OrbMotion.points, from = max(0, at - long) / 2, samples = min(at, pcm.count) / 2 - from
        guard samples >= n else { return nil }
        return pcm.withUnsafeBytes { raw in
            (0..<n).map { Float(Int16(littleEndian: raw.loadUnaligned(fromByteOffset: 2 * (from + $0 * samples / n), as: Int16.self))) / 32768 }
        }
    }

    private func finish(_ whole: Bool) {
        guard !over else { return }
        stop()
        onEnd?(whole)
    }

    /// Without a word to anybody.
    func stop() {
        over = true
        clip.changed = nil
        close()
    }
}
