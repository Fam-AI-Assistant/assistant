// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import AVFoundation
import Foundation
@preconcurrency import Speech
#if canImport(onnxruntime)
import onnxruntime
#endif

// Hearing "Hey" and the assistant's own name, on the phone itself. Two things
// decide together, by the same rules as at the Mac (assistant/wake_name.py):
// a small listener made for this one name, and Apple's own speech recognition,
// which is asked about two seconds of sound once the listener thinks it heard
// it. Nothing heard before that leaves the phone or is kept: it's a few
// seconds in memory, written over all the time.

/// Whether what was heard was the name. assistant/wake_name.py has the same in
/// Python, with why; both are held to wake-names.json.
enum WakeName {
    static let heys: Set<String> = ["hey", "hay", "a", "hi", "he"]
    /// How sure the listener has to be: when the second check heard the name,
    /// when it heard neither that nor one like it, and with nobody to ask.
    static let loose: Float = 0.3, sure: Float = 0.6, alone: Float = 0.8

    /// Its words, in plain small letters.
    static func words(_ text: String) -> [String] {
        let plain = text.lowercased().decomposedStringWithCompatibilityMapping.unicodeScalars.filter { $0.isASCII && $0 != "'" && $0 != "." }
        return String(String.UnicodeScalarView(plain)).split { !("a"..."z").contains($0) }.map(String.init)
    }

    /// Spellings that sound the same, one after the other. What's left stands for a sound, in capitals.
    private static let alike: [(NSRegularExpression, String)] = [
        ("^(?:kn|gn|pn)", "n"), ("^wr", "r"), ("^ps", "s"), ("^x", "s"), ("^wh", "w"), ("mb$", "m"),
        ("tch|sch|sh|ch|dg|j|g(?=[eiy])", "J"), ("ph", "F"), ("gh", ""), ("th", "0"), ("c(?=[eiy])", "S"), ("x", "KS"),
        ("[ckqg]", "K"), ("[sz]", "S"), ("[fv]", "F"), ("[bp]", "P"), ("[dt]", "T"), ("^h", "H"), ("h", ""),
        ("^y", "Y"), ("w(?![aeiouy])", ""), ("^[aeiouy]+", "A"), ("[aeiouy]", ""),
    ].map { (try! NSRegularExpression(pattern: $0.0), $0.1) }

    /// The word by its sounds: "myrtle" and "murdle" are both MRTL.
    static func sounds(_ word: String) -> String {
        var w = word
        for (looks, sound) in alike { w = looks.stringByReplacingMatches(in: w, range: NSRange(w.startIndex..., in: w), withTemplate: sound) }
        return w.uppercased().reduce(into: "") { if $0.last != $1 { $0.append($1) } }
    }

    private static func apart(_ a: String, _ b: String) -> Int {
        let b = Array(b)
        var row = Array(0...b.count)
        for (i, x) in a.enumerated() {
            var last = row[0]
            row[0] = i + 1
            for (j, y) in b.enumerated() { (last, row[j + 1]) = (row[j + 1], min(row[j + 1] + 1, row[j] + 1, last + (x == y ? 0 : 1))) }
        }
        return row[b.count]
    }

    /// Whether these two, each in plain letters, could be the same name written down twice.
    static func same(_ heard: String, _ name: String) -> Bool {
        if heard == name { return true }
        let key = sounds(name)
        guard sounds(heard) == key else { return false }
        let a = heard.replacingOccurrences(of: "x", with: "ks"), b = name.replacingOccurrences(of: "x", with: "ks")
        return apart(a, b) <= (key.count > 2 ? max(a.count, b.count) / 2 : 1)
    }

    /// Whether the name is anywhere in what was heard, by its sound.
    static func close(_ heard: String, _ name: String) -> Bool {
        let said = words(heard), wanted = words(name), one = wanted.joined()
        guard !wanted.isEmpty else { return false }
        return (1...wanted.count + 1).contains { n in
            said.count >= n && (0...said.count - n).contains { same(said[$0..<$0 + n].joined(), one) }
        }
    }

    /// Whether it was "hey" and another name that begins the same.
    static func another(_ heard: String, _ name: String) -> Bool {
        let said = words(heard), wanted = words(name)
        guard !wanted.isEmpty, !close(heard, name) else { return false }
        let begins = sounds(wanted.joined()).prefix(2)
        return zip(said, said.dropFirst()).contains { heys.contains($0) && sounds($1).prefix(2) == begins }
    }

    /// Whether to wake. `heard` is what the second check wrote down, or nil when it couldn't be asked.
    static func wakes(_ how: Float, _ heard: String?, _ name: String) -> Bool {
        guard let heard else { return how >= alone }
        if close(heard, name) { return how >= loose }
        return how >= sure && !another(heard, name)
    }

    /// The same in the Mac's word for it (assistant/wake_word.py, CHECK).
    static func check(_ heard: String?, _ name: String) -> String {
        guard let heard else { return "none" }
        return close(heard, name) ? "name" : another(heard, name) ? "like it" : "other"
    }
}

// MARK: - the listener

/// Hears 80 thousandths of a second at a time and says how sure it is that the
/// name was just said. Used from one queue only.
protocol WakeListening: AnyObject {
    /// `chunk`: 1,280 samples, 16,000 a second.
    func hear(_ chunk: [Int16]) throws -> Float
    /// Forgets all it has heard.
    func reset()
}

/// The one made for this household, if there is one. tools/build_app.py puts it
/// in the app, with what runs it; an app without one has neither.
struct WakeFile: Decodable, Equatable {
    /// Whose name it listens for.
    let name: String
    /// The Mac says the same of the one it has now (/me, "listener").
    let id: String

    static let own: WakeFile? = {
        guard let at = Bundle.main.url(forResource: "WakeListener", withExtension: "json"), model != nil, let data = try? Data(contentsOf: at) else { return nil }
        return try? JSONDecoder().decode(WakeFile.self, from: data)
    }()

    static var model: URL? { Bundle.main.url(forResource: "WakeListener", withExtension: "onnx") }

    /// Nil when there's none, or it won't run.
    static func open() -> WakeListening? {
        #if canImport(onnxruntime)
        return model.flatMap { try? OnnxListener($0) }
        #else
        return nil
        #endif
    }
}

#if canImport(onnxruntime)
/// Runs a listener LiveKit WakeWord made (tools/wake_name). It takes a piece of
/// sound and what it remembers, and gives a score and what to remember next.
/// Only on the phone's ordinary processor: iOS keeps the others from an app
/// that isn't on the screen.
final class OnnxListener: WakeListening {
    struct Broken: Error { let why: String }

    private final class Value {
        let at: OpaquePointer
        init(_ at: OpaquePointer) { self.at = at }
        deinit { api.ReleaseValue(at) }
    }

    /// As its makers do: it settles on two seconds of silence first.
    static let settles = 25
    private static let api = OrtGetApiBase().pointee.GetApi(UInt32(ORT_API_VERSION))!.pointee
    private static let environment: OpaquePointer? = {
        var at: OpaquePointer?
        try? must(api.CreateEnv(ORT_LOGGING_LEVEL_ERROR, "wake", &at))
        return at
    }()

    private let session: OpaquePointer
    private let allocator: UnsafeMutablePointer<OrtAllocator>
    private let sound: Value
    /// What it remembers, by name, now and right after the silence.
    private var memory: [String: Value] = [:]
    private var fresh: [String: Value] = [:]
    private var names: (into: [UnsafeMutablePointer<CChar>], out: [UnsafeMutablePointer<CChar>]) = ([], [])

    init(_ file: URL) throws {
        let api = OnnxListener.api
        func made(_ what: (inout OpaquePointer?) -> OpaquePointer?) throws -> OpaquePointer {
            var at: OpaquePointer?
            try OnnxListener.must(what(&at))
            guard let at else { throw Broken(why: "nothing was made") }
            return at
        }
        let how = try made { api.CreateSessionOptions(&$0) }
        defer { api.ReleaseSessionOptions(how) }
        try OnnxListener.must(api.SetIntraOpNumThreads(how, 1))
        try OnnxListener.must(api.SetInterOpNumThreads(how, 1))
        try OnnxListener.must(api.AddSessionConfigEntry(how, "session.intra_op.allow_spinning", "0"))
        try OnnxListener.must(api.AddSessionConfigEntry(how, "mlas.disable_kleidiai", "1"))      // its makers do too: some versions get sums wrong with it
        let running = try made { api.CreateSession(OnnxListener.environment, file.path, how, &$0) }
        var there: UnsafeMutablePointer<OrtAllocator>?
        try OnnxListener.must(api.GetAllocatorWithDefaultOptions(&there))
        guard let there else { throw Broken(why: "no memory") }
        allocator = there

        func empty(_ shape: [Int64], _ kind: ONNXTensorElementDataType) throws -> Value {
            let value = Value(try made { api.CreateTensorAsOrtValue(there, shape, shape.count, kind, &$0) })
            let size = shape.reduce(1, *) * (kind == ONNX_TENSOR_ELEMENT_DATA_TYPE_INT64 ? 8 : 4)
            memset(try OnnxListener.inside(value), 0, Int(size))
            return value
        }
        var inputs = 0, outputs = 0, chunk: Value?
        try OnnxListener.must(api.SessionGetInputCount(running, &inputs))
        try OnnxListener.must(api.SessionGetOutputCount(running, &outputs))
        for i in 0..<inputs {
            var name: UnsafeMutablePointer<CChar>?, tensor: OpaquePointer?, kind = ONNX_TENSOR_ELEMENT_DATA_TYPE_UNDEFINED, sides = 0
            try OnnxListener.must(api.SessionGetInputName(running, i, there, &name))
            guard let name else { throw Broken(why: "no name") }
            names.into.append(name)
            let about = try made { api.SessionGetInputTypeInfo(running, i, &$0) }
            defer { api.ReleaseTypeInfo(about) }
            try OnnxListener.must(api.CastTypeInfoToTensorInfo(about, &tensor))
            try OnnxListener.must(api.GetTensorElementType(tensor, &kind))
            try OnnxListener.must(api.GetDimensionsCount(tensor, &sides))
            var shape = [Int64](repeating: 0, count: sides)
            try OnnxListener.must(api.GetDimensions(tensor, &shape, sides))
            guard shape.allSatisfy({ (1...1_000_000).contains($0) }), [ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT, ONNX_TENSOR_ELEMENT_DATA_TYPE_INT64].contains(kind) else {
                throw Broken(why: "it isn't one that listens as it goes")
            }
            let value = try empty(shape, kind)
            if String(cString: name) == "chunk", shape == [1, Int64(WakeEar.chunk)] { chunk = value } else { memory[String(cString: name)] = value }
        }
        for i in 0..<outputs {
            var name: UnsafeMutablePointer<CChar>?
            try OnnxListener.must(api.SessionGetOutputName(running, i, there, &name))
            if let name { names.out.append(name) }
        }
        let gives = Set(names.out.map { String(cString: $0) })
        guard let chunk, gives == Set(memory.keys.map { $0 + "_out" } + ["score"]) else { throw Broken(why: "it isn't one that listens as it goes") }
        (session, sound) = (running, chunk)
        let silence = [Int16](repeating: 0, count: WakeEar.chunk)
        for _ in 0..<OnnxListener.settles { _ = try hear(silence) }
        fresh = memory
    }

    deinit {
        for name in names.into + names.out { _ = OnnxListener.api.AllocatorFree(allocator, name) }
        OnnxListener.api.ReleaseSession(session)
    }

    func reset() { memory = fresh }

    func hear(_ chunk: [Int16]) throws -> Float {
        guard chunk.count == WakeEar.chunk else { throw Broken(why: "that's no piece of sound") }
        let into = try OnnxListener.inside(sound).assumingMemoryBound(to: Float.self)
        for (i, s) in chunk.enumerated() { into[i] = Float(s) / 32768 }
        let given = names.into.map { (memory[String(cString: $0)] ?? sound).at as OpaquePointer? }
        var got = [OpaquePointer?](repeating: nil, count: names.out.count)
        let intoNames = names.into.map { UnsafePointer($0) as UnsafePointer<CChar>? }, outNames = names.out.map { UnsafePointer($0) as UnsafePointer<CChar>? }
        try OnnxListener.must(OnnxListener.api.Run(session, nil, intoNames, given, given.count, outNames, outNames.count, &got))
        let values = got.map { $0.map(Value.init) }
        var score: Float?
        for (name, value) in zip(names.out, values) {
            guard let value else { throw Broken(why: "it gave nothing") }
            let name = String(cString: name)
            if name == "score" { score = try OnnxListener.inside(value).assumingMemoryBound(to: Float.self).pointee } else { memory[String(name.dropLast(4))] = value }
        }
        guard let score, score.isFinite else { throw Broken(why: "it gave no score") }
        return score
    }

    private static func inside(_ value: Value) throws -> UnsafeMutableRawPointer {
        var at: UnsafeMutableRawPointer?
        try must(api.GetTensorMutableData(value.at, &at))
        guard let at else { throw Broken(why: "nothing in it") }
        return at
    }

    private static func must(_ status: OpaquePointer?) throws {
        guard let status else { return }
        defer { api.ReleaseStatus(status) }
        throw Broken(why: api.GetErrorMessage(status).map { String(cString: $0) } ?? "it didn't say")
    }
}
#endif

// MARK: - the second check

/// Writes down what was said in a moment of sound, on the phone.
protocol SecondCheck: AnyObject {
    /// 16,000 samples a second. Nil when it couldn't be asked, "" when nothing was said.
    func words(in sound: [Int16], hint: String) async -> String?
}

/// Apple's recognition, and only the kind that stays on the phone.
final class AppleCheck: SecondCheck {
    static let waits: TimeInterval = 2

    private let recognizer = SFSpeechRecognizer(locale: Locale(identifier: "en-US"))

    static var isAllowed: Bool { SFSpeechRecognizer.authorizationStatus() == .authorized }

    /// Asks once. Whether they've said yes.
    static func ask() async -> Bool {
        guard SFSpeechRecognizer.authorizationStatus() == .notDetermined else { return isAllowed }
        return await withCheckedContinuation { c in SFSpeechRecognizer.requestAuthorization { c.resume(returning: $0 == .authorized) } }
    }

    func words(in sound: [Int16], hint: String) async -> String? {
        guard AppleCheck.isAllowed, let recognizer, recognizer.supportsOnDeviceRecognition, recognizer.isAvailable, !sound.isEmpty,
              let format = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: Clip.rate, channels: 1, interleaved: false),
              let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: AVAudioFrameCount(sound.count)), let out = buffer.floatChannelData?[0] else { return nil }
        buffer.frameLength = buffer.frameCapacity
        for (i, s) in sound.enumerated() { out[i] = Float(s) / 32768 }
        let request = SFSpeechAudioBufferRecognitionRequest()
        request.requiresOnDeviceRecognition = true
        request.shouldReportPartialResults = false
        request.contextualStrings = [hint, "Hey \(hint)"]
        request.append(buffer)
        request.endAudio()
        let once = Once()
        return await withCheckedContinuation { c in
            let task = recognizer.recognitionTask(with: request) { result, error in
                if let result, result.isFinal {
                    once.run { c.resume(returning: result.bestTranscription.formattedString) }
                } else if let error {
                    let nothing = (error as NSError).code == 1110      // "no speech detected"
                    once.run { c.resume(returning: nothing ? "" : nil) }
                }
            }
            DispatchQueue.global().asyncAfter(deadline: .now() + AppleCheck.waits) {
                once.run {
                    task.cancel()
                    c.resume(returning: nil)
                }
            }
        }
    }

    private final class Once: @unchecked Sendable {
        private let lock = NSLock()
        private var done = false

        func run(_ what: () -> Void) {
            lock.lock()
            let first = !done
            done = true
            lock.unlock()
            if first { what() }
        }
    }
}

// MARK: - what the open microphone hears

/// Everything the open microphone gives goes through here: the last few seconds
/// are held, the listener hears all of it, and what's said after the name is cut
/// out. The sound comes in on a thread of its own and is worked through on a queue.
final class WakeEar {
    static let chunk = 1280
    static let holds = 6 * 16_000             // six seconds, written over all the time
    /// What the second check hears, up to a moment after the listener fired, and that moment.
    static let checks = 2 * 16_000, after = 3
    /// About how long "hey" and a name take to say, with some to spare.
    static let phrase = 24_000
    /// Asked again in the same breath only when it has got this much surer.
    static let surer: Float = 0.1

    struct Fired {
        /// The surest it was, by the end of that moment.
        let sure: Float
        /// For the second check.
        let sound: [Int16]
        /// About where "hey" began, counted from when the microphone opened.
        let from: Int
    }

    private let queue = DispatchQueue(label: "wake", qos: .userInitiated)
    private let listener: WakeListening?
    private let fired: (Fired) -> Void
    private let broke: () -> Void
    private let now: () -> Date
    private let lock = NSLock()
    // Under the lock.
    private var held: [Int16] = []
    private var first = 0                     // where `held` begins
    private var keepFrom: Int?
    private var wants = false
    private var heardAt: Date?
    private var level = 0.0
    // On the queue.
    private var pending: [Int16] = []
    private var at = 0
    private var peak: Float = 0, asked: Float = 0, waits = 0, failed = false

    /// `fired` and `broke` are called on the main queue.
    init(_ listener: WakeListening?, fired: @escaping (Fired) -> Void, broke: @escaping () -> Void = {}, now: @escaping () -> Date = { Date() }) {
        (self.listener, self.fired, self.broke, self.now) = (listener, fired, broke, now)
    }

    /// Whether the name counts now. The listener goes on hearing either way, so it's never cold.
    func listen(_ on: Bool) {
        lock.lock()
        wants = on
        lock.unlock()
    }

    /// The microphone was opened afresh: what came before has nothing to do with what comes now.
    func reopened() {
        lock.lock()
        if keepFrom == nil {
            first += held.count
            held = []
        }
        let end = first + held.count
        lock.unlock()
        queue.async { [self] in
            listener?.reset()
            (pending, peak, asked, waits, at) = ([], 0, 0, 0, end)
        }
    }

    /// When any sound last came.
    var heardLast: Date? {
        lock.lock()
        defer { lock.unlock() }
        return heardAt
    }

    /// The loudest it has been since this was last asked, 0 to 1.
    func loudness() -> Double {
        lock.lock()
        defer { (level, _) = (0, lock.unlock()) }
        return level
    }

    /// How much has been heard since it began, in samples.
    var end: Int {
        lock.lock()
        defer { lock.unlock() }
        return first + held.count
    }

    /// Holds everything from there on, until it's taken or let go. It may begin before now.
    func keep(from: Int) {
        lock.lock()
        keepFrom = max(first, from)
        lock.unlock()
    }

    func letGo() {
        lock.lock()
        keepFrom = nil
        lock.unlock()
    }

    /// What has been kept so far.
    func kept() -> [Int16] {
        lock.lock()
        defer { lock.unlock() }
        return keepFrom.map { Array(held.dropFirst(max(0, $0 - first))) } ?? []
    }

    /// From the microphone's own thread.
    func add(_ samples: [Int16]) {
        guard !samples.isEmpty else { return }
        let rms = (samples.reduce(0.0) { $0 + Double($1) * Double($1) } / Double(samples.count)).squareRoot() / 32768
        lock.lock()
        held.append(contentsOf: samples)
        (heardAt, level) = (now(), max(level, rms))
        let room = min(keepFrom ?? .max, first + held.count - WakeEar.holds) - first
        if room > WakeEar.chunk * 4 {
            held.removeFirst(room)
            first += room
        }
        lock.unlock()
        queue.async { [self] in work(samples) }
    }

    /// Waits until all that came so far has been worked through. For tests.
    func settle() { queue.sync {} }

    private func work(_ samples: [Int16]) {
        guard let listener, !failed else { return }
        pending.append(contentsOf: samples)
        while pending.count >= WakeEar.chunk {
            let piece = Array(pending.prefix(WakeEar.chunk))
            pending.removeFirst(WakeEar.chunk)
            at += WakeEar.chunk
            guard let how = try? listener.hear(piece) else {
                failed = true
                return DispatchQueue.main.async(execute: broke)
            }
            took(how)
        }
    }

    private func took(_ how: Float) {
        lock.lock()
        let wanted = wants
        lock.unlock()
        guard wanted else {
            (peak, asked, waits) = (0, 0, 0)
            return
        }
        if waits > 0 {
            peak = max(peak, how)
            waits -= 1
            if waits == 0 { fire() }
        } else if how < WakeName.loose {
            asked = 0
        } else if how >= asked + (asked > 0 ? WakeEar.surer : 0) {
            (peak, waits) = (how, WakeEar.after)
        }
    }

    private func fire() {
        asked = peak
        lock.lock()
        let end = min(at, first + held.count) - first, from = max(0, end - WakeEar.checks)
        let sound = end > from ? Array(held[from..<end]) : []
        lock.unlock()
        let it = Fired(sure: min(1, max(0, peak)), sound: sound, from: max(0, at - WakeEar.after * WakeEar.chunk - WakeEar.phrase))
        DispatchQueue.main.async { [fired] in fired(it) }
    }
}
