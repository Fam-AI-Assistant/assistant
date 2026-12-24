// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import Foundation

/// What a notification is about, and so where a tap on it lands. The ones this
/// app puts up itself and the ones the Mac pushes say it the same way:
///
///   {"message": id}   one in Messages (assistant/messages.py)
///   {"answer": id}    the answer to a message, in the conversation
///   {"job": id}       a background job
///   {"reminder": key} one this phone rang by itself (FreeAlerts.swift)
///   {"map": "sharing"} the phone's own reminder to look at who can see it (LocationSync.swift)
enum TappedPush: Equatable {
    case message(String), answer(String), job(String), reminder(String), sharing

    init?(_ info: [AnyHashable: Any]) {
        func said(_ what: String) -> String? {
            guard let id = info[what] as? String, !id.isEmpty, id.count <= 64,
                  id.unicodeScalars.allSatisfy({ $0.isASCII && ($0.properties.isAlphabetic || ("0"..."9").contains($0) || $0 == "-") }) else { return nil }
            return id
        }
        if let id = said("message") { self = .message(id) } else if let id = said("answer") { self = .answer(id) } else if let id = said("job") {
            self = .job(id)
        } else if let key = said("reminder") { self = .reminder(key) } else if said("map") == "sharing" { self = .sharing } else { return nil }
    }

    var info: [String: String] {
        switch self {
        case .message(let id): return ["message": id]
        case .answer(let id): return ["answer": id]
        case .job(let id): return ["job": id]
        case .reminder(let key): return ["reminder": key]
        case .sharing: return ["map": "sharing"]
        }
    }

    /// The notification's own name, so the same thing is never up twice and can be taken down.
    var name: String { info.map { "\($0)-\($1)" }[0] }
}
