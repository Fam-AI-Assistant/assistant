// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import Foundation

/// Something the Mac wants done with this phone's screen (assistant/screen_queue.py).
struct ScreenCommand: Decodable, Equatable {
    let id: String
    /// "show", "close" or "browser".
    let act: String
    /// Which screen, by the Mac's own names (assistant/ui_control.py).
    let what: String?
    /// The document's id.
    let document: String?
    /// The pictures' key.
    var key: String?
    /// The rest is for the browser: what to do there, and with what (assistant/phone_browser.py).
    var step: String?
    var url: String?
    var way: String?
    var mark: String?
    var n: Int?
    var text: String?

    private enum CodingKeys: String, CodingKey { case id, act = "do", what, document, key, step = "act", url, way, mark, n, text }
}

/// What came of one.
struct ScreenAnswer: Equatable {
    var why: String?
    var ok: Bool { why == nil }

    static let done = ScreenAnswer()
    /// This app has no such screen.
    static let notHere = ScreenAnswer(why: "not_here")
    /// It isn't what's up any more.
    static let gone = ScreenAnswer(why: "gone")
    /// Part of it can't be drawn by this app.
    static let part = ScreenAnswer(why: "part")
    static let trouble = ScreenAnswer(why: "trouble")
}

/// The commands this phone has done, by id, and what it said of each. The Mac
/// hands one over again until it hears; this phone does each once, and says the
/// same again.
struct DoneCommands {
    static let most = 64

    private var all: [(id: String, answer: ScreenAnswer)] = []

    subscript(id: String) -> ScreenAnswer? { all.first { $0.id == id }?.answer }

    mutating func add(_ id: String, _ answer: ScreenAnswer) { all = all.suffix(DoneCommands.most - 1) + [(id, answer)] }
}

extension BridgeClient {
    /// GET /screen: what to do now. Answers when there's something, or after 25 seconds.
    func commands() async throws -> [ScreenCommand] {
        struct Got: Decodable { let all: [ScreenCommand]; private enum CodingKeys: String, CodingKey { case all = "do" } }
        let got: Got = try read(try await ask("GET", "/screen", query: [("wait", "1")], timeout: 45))
        return got.all
    }

    /// POST /screen
    func did(_ id: String, _ answer: ScreenAnswer) async throws {
        struct Said: Encodable { let id: String, ok: Bool, why: String }
        _ = try await ask("POST", "/screen", body: try JSONEncoder().encode(Said(id: id, ok: answer.ok, why: answer.why ?? "")))
    }

    /// POST /showing: which screen is open.
    func showing(_ what: String) async throws {
        _ = try await ask("POST", "/showing", body: try JSONEncoder().encode(["what": what]))
    }
}
