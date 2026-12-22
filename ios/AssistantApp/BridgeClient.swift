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
            return "The Mac turned this phone away. Tailscale here has to be signed in with the same account as on the Mac."
        case .notPaired:
            return "The Mac doesn't know this phone any more. Add it again: open Phone in setup at the Mac, then scan the new code here."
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
    }

    func me(again: Bool = true) async throws -> Me {
        try read(try await ask("GET", "/me", again: again))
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

    // MARK: one request

    /// `again`: iOS may send a request twice by itself when a connection drops,
    /// and the door turns the second away as already used. So a "not paired" is
    /// asked once more, signed afresh, before it's believed.
    func ask(_ method: String, _ path: String, query: [(String, String)] = [], body: Data = Data(),
             timeout: TimeInterval = 30, again: Bool = true) async throws -> Data {
        do {
            return try await once(method, path, query, body, timeout)
        } catch DoorError.notPaired where again {
            return try await once(method, path, query, body, timeout)
        }
    }

    private func once(_ method: String, _ path: String, _ query: [(String, String)], _ body: Data,
                      _ timeout: TimeInterval) async throws -> Data {
        let request = try request(method, path, query: query, body: body, timeout: timeout)
        let data: Data, answer: URLResponse
        do {
            (data, answer) = try await session.data(for: request, delegate: NoRedirects.one)
        } catch {
            if Task.isCancelled { throw CancellationError() }
            throw DoorError.noAnswer
        }
        guard let http = answer as? HTTPURLResponse else { throw DoorError.trouble }
        switch http.statusCode {
        case 200: return data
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
                 timeout: TimeInterval = 30) throws -> URLRequest {
        let plain = CharacterSet(charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
        func safe(_ s: String) -> String { s.addingPercentEncoding(withAllowedCharacters: plain) ?? "" }
        let whole = path + (query.isEmpty ? "" : "?" + query.map { "\(safe($0))=\(safe($1))" }.joined(separator: "&"))
        guard let url = URL(string: "https://\(host)\(port == 443 ? "" : ":\(port)")\(whole)") else { throw DoorError.trouble }
        var out = URLRequest(url: url, timeoutInterval: timeout)
        out.httpMethod = method
        if !body.isEmpty {
            out.httpBody = body
            out.setValue("application/json", forHTTPHeaderField: "Content-Type")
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

    private func read<T: Decodable>(_ data: Data) throws -> T {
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
