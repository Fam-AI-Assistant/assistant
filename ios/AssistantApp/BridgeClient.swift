// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import Foundation

/// Why something the Mac was asked for didn't come.
enum DoorError: Error, Equatable {
    /// Nothing answered: no signal, Tailscale off here or there, the Mac off or asleep.
    case noAnswer
    /// The door took this for somebody else: another Tailscale login.
    case anotherLogin
    /// The Mac doesn't know this phone: it was taken off, or its line has changed.
    case notPaired
    /// This phone's clock and the Mac's are too far apart for a signature to count.
    case clock
    /// It isn't there, or isn't on this phone's menu. The door says the same for both.
    case notHere
    case went(wrong: Int)
    /// The answer made no sense, or this phone couldn't use its key.
    case trouble

    var words: String {
        switch self {
        case .noAnswer:
            return "The Mac isn't answering. Check that Tailscale is on, on this phone and on the Mac, and that the Mac is on and awake."
        case .anotherLogin:
            return "The Mac turned this phone away. Tailscale here has to be signed in as the person whose phone this is: for the owner's, the same account as on the Mac. If you're adding this phone, start again at the Mac for a new code."
        case .notPaired:
            return "The Mac doesn't know this phone any more. Whoever looks after the assistant adds it again at the Mac: their own phone in setup, under Phone, and anybody else's in Terminal, with python -m assistant.phone_pair. Then scan the new code here."
        case .clock:
            return "This phone's clock and the Mac's don't agree. Turn on Set Automatically for the date and time on both."
        case .notHere:
            return "That isn't switched on for this phone. Its menu is in setup, at the Mac."
        case .went:
            return "Something went wrong at the Mac. Try again in a moment."
        case .trouble:
            return "That didn't work. The app here and the assistant on the Mac may be from different versions."
        }
    }
}

/// Asks the owner's own Mac, and nothing else. Every request is signed with this
/// phone's key; what each one asks for, and gives back, is in the Mac's
/// assistant/phone_door.py and the files it names.
struct BridgeClient {
    let host: String
    let port: Int
    let key: PhoneKey
    var session: URLSession = BridgeClient.own
    var now: () -> Date = { Date() }
    /// Whether "not paired" is asked once more, signed afresh.
    var again = true

    /// Nothing kept: no cookies, no saved answers.
    static let own: URLSession = {
        let c = URLSessionConfiguration.ephemeral
        c.httpCookieStorage = nil
        c.urlCache = nil
        c.requestCachePolicy = .reloadIgnoringLocalCacheData
        c.waitsForConnectivity = false
        return URLSession(configuration: c)
    }()

    /// How far apart the two clocks may be. The door's own limit is five minutes.
    static let clockMost: TimeInterval = 280

    // MARK: what this part of the app asks for

    /// GET /me
    struct Me: Codable, Equatable {
        let assistant: String
        let person: String
        /// What the Mac calls this phone.
        let name: String
        let menu: [String: Bool]
        /// The Mac can push, by its owner's paid Apple account. Not said by one that can't.
        var push: Bool?
        /// Only while hands-free is on this phone's menu.
        var hands_free: HandsFreeSettings?
    }

    /// The owner's answers about hands-free, set at the Mac (assistant/wake_word.py).
    struct HandsFreeSettings: Codable, Equatable {
        /// How long a conversation stays open for a locked phone once it's quiet.
        let minutes: Double
        /// How long the name can be left out after an answer.
        let follow_up_s: Double
        /// Outside a conversation: "nothing", "questions" or "everything".
        let locked: String
        let aloud: Bool
        /// Headphones in the ears count as unlocked.
        let ears: Bool
        /// Which listener the Mac has for the name now. Empty: none that fits.
        let listener: String
    }

    func me(again: Bool = true) async throws -> Me {
        try read(try await ask("GET", "/me", again: again))
    }

    /// The same, for somebody who's waiting to hear.
    func me(within seconds: TimeInterval) async throws -> Me {
        try read(try await ask("GET", "/me", timeout: seconds))
    }

    /// POST /leave: this phone takes itself off.
    func leave() async throws {
        _ = try await ask("POST", "/leave")
    }

    /// POST /app: what this app is and what it can draw. Gives the kinds of block a document may hold.
    @discardableResult
    func opened(can: [String]) async throws -> [String] {
        struct Said: Encodable { let version: String, build: Int, can: [String] }
        struct Got: Decodable { let blocks: [String] }
        let said = Said(version: AppVersion.version, build: AppVersion.build, can: can)
        let got: Got = try read(try await ask("POST", "/app", body: try JSONEncoder().encode(said)))
        return got.blocks
    }

    /// POST /pair: the one thing a phone that isn't in yet may ask.
    struct Pairing: Decodable, Equatable {
        enum State: String, Decodable { case waiting, inside = "in", no, closed, another = "another phone" }
        let state: State
        /// Only once it's in.
        let assistant: String?
    }

    func pair(code: String, name: String) async throws -> Pairing {
        let said = try JSONEncoder().encode(["key": key.sent, "code": code, "name": name])
        return try read(try await ask("POST", "/pair", body: said, again: false))
    }

    // MARK: talking and typing (assistant/phone_turns.py)

    /// POST /say. The answer's frames go to `each` as they come.
    func say(_ id: String, _ text: String, sound: Bool, each: @escaping SafeSend.Each) async throws {
        struct Said: Encodable { let id, text: String, sound: Bool }
        try await frames("POST", "/say", body: try JSONEncoder().encode(Said(id: id, text: text, sound: sound)), each: each)
    }

    /// POST /talk, with what was said as a Clip's sound. `how`: heard hands-free.
    func talk(_ id: String, _ pcm: Data, sound: Bool, how: Overheard? = nil, each: @escaping SafeSend.Each) async throws {
        try await frames("POST", "/talk", query: [("id", id), ("sound", sound ? "1" : "0")] + (how?.query(now()) ?? []), body: pcm,
                         kind: BridgeClient.bytes, each: each)
    }

    /// POST /photo: a photo, and what they ask about it.
    func photo(_ id: String, _ text: String, _ jpeg: Data, sound: Bool, each: @escaping SafeSend.Each) async throws {
        struct Said: Encodable { let id, text: String, sound: Bool, photo: Data }
        try await frames("POST", "/photo", body: try JSONEncoder().encode(Said(id: id, text: text, sound: sound, photo: jpeg)), each: each)
    }

    /// GET /reply: an answer from this frame on.
    func rest(_ id: String, from: Int, each: @escaping SafeSend.Each) async throws {
        try await frames("GET", "/reply", query: [("id", id), ("from", String(from))], each: each)
    }

    /// POST /finished: tell what background jobs have finished.
    func finished(_ id: String, sound: Bool, each: @escaping SafeSend.Each) async throws {
        struct Said: Encodable { let id: String, sound: Bool }
        try await frames("POST", "/finished", body: try JSONEncoder().encode(Said(id: id, sound: sound)), each: each)
    }

    /// POST /answer: the answer to a question that's waiting.
    func answer(_ question: String, _ words: String) async throws {
        _ = try await ask("POST", "/answer", body: try JSONEncoder().encode(["question": question, "words": words]))
    }

    struct Heard: Decodable, Equatable {
        let heard: String
        /// False: no words could be made out, and the question goes on waiting.
        let ok: Bool
        /// "off" or "paused": they also said to stop listening.
        var hands_free: String?
    }

    /// The same, said.
    func answer(_ question: String, _ pcm: Data, how: Overheard? = nil) async throws -> Heard {
        try read(try await ask("POST", "/talk", query: [("answers", question)] + (how?.query(now()) ?? []), body: pcm, kind: BridgeClient.bytes, timeout: 90))
    }

    /// POST /stop: enough of that one.
    func stop(_ id: String) async throws {
        _ = try await ask("POST", "/stop", body: try JSONEncoder().encode(["id": id]))
    }

    // MARK: hands-free (assistant/handsfree.py)

    struct Open: Decodable, Equatable {
        let ok: Bool
        /// Seconds until a locked phone needs unlocking.
        let left_s: Double
    }

    /// POST /handsfree: it was switched on at this moment, with the phone unlocked.
    func handsFree(on id: String, at: Date) async throws -> Open {
        struct Said: Encodable { let id: String, ago: Double }
        return try read(try await ask("POST", "/handsfree", body: try JSONEncoder().encode(Said(id: id, ago: max(0, now().timeIntervalSince(at))))))
    }

    func handsFreeOff() async throws {
        _ = try await ask("POST", "/handsfree", body: try JSONEncoder().encode(["off": true]))
    }

    /// POST /held: what this phone couldn't do while it was locked, or "". `forget`: it's sent, or not wanted.
    func held(forget: Bool = false) async throws -> String {
        struct Got: Decodable { let words: String }
        let got: Got = try read(try await ask("POST", "/held", body: try JSONEncoder().encode(["forget": forget])))
        return got.words
    }

    /// POST /wake: how the listening has been going, in numbers.
    func woke(_ events: [WakeTestLog.Event]) async throws {
        _ = try await ask("POST", "/wake", body: try JSONEncoder().encode(["events": events]))
    }

    /// GET /thread: the page before this time, or the newest.
    func thread(before: Double? = nil) async throws -> ThreadPage {
        // Down to the thousandth, as the Mac takes it. Rounded up, so that nothing falls between two pages.
        let query = before.map { [("before", String(format: "%.3f", ($0 * 1000).rounded(.up) / 1000))] } ?? []
        return try read(try await ask("GET", "/thread", query: query))
    }

    /// GET /feed (assistant/phone_feed.py)
    struct Feed: Decodable, Equatable {
        struct Job: Decodable, Equatable { let id: String }
        /// The background job that's running. Only from a Mac that can push (LiveActivities.swift).
        struct Working: Decodable, Equatable {
            let id, name: String
            let since: Double
            let more: Int?
        }
        let mark: String
        let same: Bool?
        /// Not there when background jobs aren't on this phone's menu.
        let finished: [Job]?
        var messages: [Message]?
        /// Not there when the Mac couldn't read them.
        var reminders: [Coming]?
        var working: Working?
    }

    /// Answers when something is new, or after 25 seconds. Without `wait`, at once.
    func feed(since: String, wait: Bool = true) async throws -> Feed {
        try read(try await ask("GET", "/feed", query: [("since", since), ("wait", wait ? "1" : "0")], timeout: wait ? 45 : 30))
    }

    // MARK: one request

    static let bytes = "application/octet-stream"
    /// The Mac says something at least every quarter minute once an answer has
    /// begun, and before that it may be making out five minutes of talking.
    static let quietMost: TimeInterval = 90

    /// One whose answer comes in frames.
    private func frames(_ method: String, _ path: String, query: [(String, String)] = [], body: Data = Data(),
                        kind: String = "application/json", each: @escaping SafeSend.Each) async throws {
        func once() async throws {
            let request = try request(method, path, query: query, body: body, kind: kind, timeout: BridgeClient.quietMost)
            var reader = FrameReader()
            do {
                let (bytes, answer) = try await session.bytes(for: request, delegate: NoRedirects.one)
                try check(answer)
                for try await byte in bytes {
                    if let frame = try reader.take(byte) { await each(frame) }
                }
            } catch let e as DoorError {
                throw e
            } catch is FrameReader.Broken {
                throw DoorError.trouble
            } catch {
                if Task.isCancelled { throw CancellationError() }
                throw DoorError.noAnswer
            }
        }
        do { try await once() } catch DoorError.notPaired where again { try await once() }
    }

    /// `again`: iOS may send a request twice by itself when a connection drops,
    /// and the door turns the second away as already used. So a "not paired" is
    /// asked once more, signed afresh, before it's believed.
    func ask(_ method: String, _ path: String, query: [(String, String)] = [], body: Data = Data(),
             kind: String = "application/json", timeout: TimeInterval = 30, again: Bool = true) async throws -> Data {
        do {
            return try await once(method, path, query, body, kind, timeout)
        } catch DoorError.notPaired where again && self.again {
            return try await once(method, path, query, body, kind, timeout)
        }
    }

    private func once(_ method: String, _ path: String, _ query: [(String, String)], _ body: Data, _ kind: String,
                      _ timeout: TimeInterval) async throws -> Data {
        let request = try request(method, path, query: query, body: body, kind: kind, timeout: timeout)
        let data: Data, answer: URLResponse
        do {
            (data, answer) = try await session.data(for: request, delegate: NoRedirects.one)
        } catch {
            if Task.isCancelled { throw CancellationError() }
            throw DoorError.noAnswer
        }
        try check(answer)
        return data
    }

    /// Throws what a refusal means.
    private func check(_ answer: URLResponse) throws {
        guard let http = answer as? HTTPURLResponse else { throw DoorError.trouble }
        switch http.statusCode {
        case 200: return
        case 401: throw clockIsOff(http) ? DoorError.clock : DoorError.notPaired
        case 403: throw DoorError.anotherLogin
        case 404: throw DoorError.notHere
        case 502, 504: throw DoorError.noAnswer       // Tailscale is there and the assistant isn't
        default: throw DoorError.went(wrong: http.statusCode)
        }
    }

    /// The request, signed. What's signed has to be exactly what goes out, so
    /// the address is put together here, in characters nothing on the way rewrites.
    func request(_ method: String, _ path: String, query: [(String, String)] = [], body: Data = Data(),
                 kind: String = "application/json", timeout: TimeInterval = 30) throws -> URLRequest {
        let plain = CharacterSet(charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
        func safe(_ s: String) -> String { s.addingPercentEncoding(withAllowedCharacters: plain) ?? "" }
        let whole = path + (query.isEmpty ? "" : "?" + query.map { "\(safe($0))=\(safe($1))" }.joined(separator: "&"))
        guard let url = URL(string: "https://\(host)\(port == 443 ? "" : ":\(port)")\(whole)") else { throw DoorError.trouble }
        var out = URLRequest(url: url, timeoutInterval: timeout)
        out.httpMethod = method
        if !body.isEmpty {
            out.httpBody = body
            out.setValue(kind, forHTTPHeaderField: "Content-Type")
        }
        do {
            for (k, v) in try key.headers(method: method, path: whole, body: body, now: now()) {
                out.setValue(v, forHTTPHeaderField: k)
            }
        } catch {
            throw DoorError.trouble
        }
        return out
    }

    private func clockIsOff(_ http: HTTPURLResponse) -> Bool {
        guard let said = http.value(forHTTPHeaderField: "Date"), let there = BridgeClient.dates.date(from: said) else { return false }
        return abs(there.timeIntervalSince(now())) > BridgeClient.clockMost
    }

    private static let dates: DateFormatter = {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.timeZone = TimeZone(secondsFromGMT: 0)
        f.dateFormat = "EEE, dd MMM yyyy HH:mm:ss zzz"
        return f
    }()

    func read<T: Decodable>(_ data: Data) throws -> T {
        do { return try JSONDecoder().decode(T.self, from: data) } catch { throw DoorError.trouble }
    }
}

/// The door never sends anybody elsewhere, so nothing signed follows if something else does.
private final class NoRedirects: NSObject, URLSessionTaskDelegate {
    static let one = NoRedirects()

    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}
