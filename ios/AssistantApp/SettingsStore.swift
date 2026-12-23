// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import Foundation

/// Which Mac this phone is paired with, and as what. Kept whole in the
/// Keychain, key and address together, so there's never one without the other.
struct Pairing: Codable, Equatable {
    let host: String
    let port: Int
    /// PhoneKey.saved
    let key: Data
    /// The assistant's name, as the Mac last said it.
    var assistant: String
}

/// A phone that's being added: kept from before the Mac is asked until it's in.
/// However a try ends, the next one with that Mac has the same key, so the Mac is
/// never left with a phone whose key is lost, or with this one twice.
struct Asked: Codable, Equatable {
    let host: String
    let port: Int
    let code: String
    let key: Data
    let name: String
    /// The Mac has answered and this try isn't over, so its owner may be looking
    /// at this phone's digits.
    var heard = false
}

/// All that's kept, in one Keychain item.
struct Held: Codable, Equatable {
    var pairing: Pairing?
    var asked: Asked?
    /// When the Mac last said it doesn't know this phone.
    var refused: Date?
}

@MainActor
final class SettingsStore: ObservableObject {
    nonisolated static let item = "pairing"

    /// The Mac takes a phone it doesn't know for somebody trying the door, and
    /// tells its owner after five tries in a day. So once it has said so, the app
    /// asks by itself once a day at most.
    static let quiet: TimeInterval = 86_400

    /// Where it's kept. Tests hand in their own.
    struct Kept {
        /// Whether it may be read and saved yet (FreshInstall).
        var ready: () -> Bool
        var read: () -> KeychainHelper.Found
        var write: (Data) -> Bool
        var delete: () -> Bool

        static let live = Kept(ready: { FreshInstall.runOnce() },
                               read: { KeychainHelper.read(SettingsStore.item) },
                               write: { KeychainHelper.write($0, SettingsStore.item) },
                               delete: { KeychainHelper.delete(SettingsStore.item) })
    }

    @Published private(set) var held = Held()
    /// The Keychain can't be read yet, so nobody knows whether this phone is
    /// paired. It's never shown as "not paired".
    @Published private(set) var waiting = false
    /// What the Mac last said about this phone.
    @Published private(set) var me: BridgeClient.Me?
    @Published private(set) var trouble: DoorError?
    @Published private(set) var asking = false

    /// A page is open in the browser here. The Mac takes an app that says it has
    /// just been opened for one with no page, so it isn't told until this one's shut.
    var hasPage = false

    private let kept: Kept
    private let client: (Pairing) -> BridgeClient?
    private let now: () -> Date
    /// Goes up when what's kept changes hands, so an answer from before is dropped.
    private var round = 0

    init(kept: Kept = .live, client: @escaping (Pairing) -> BridgeClient? = SettingsStore.client,
         now: @escaping () -> Date = { Date() }) {
        self.kept = kept
        self.client = client
        self.now = now
        load()
    }

    var pairing: Pairing? { held.pairing }

    /// What to call the assistant.
    var assistant: String { pairing?.assistant ?? AppVersion.name }

    nonisolated static func client(_ p: Pairing) -> BridgeClient? {
        (try? PhoneKey(saved: p.key)).map { BridgeClient(host: p.host, port: p.port, key: $0) }
    }

    func makeClient() -> BridgeClient? {
        var there = pairing.flatMap(client)
        there?.again = held.refused == nil    // once it has said "not paired", each thing they do is one try, not two
        return there
    }

    /// Looks again at what's kept, for a start that was too early to read it.
    func load() {
        guard held == Held() else { return }
        guard kept.ready() else {
            waiting = true
            return
        }
        switch kept.read() {
        case .cantTell: waiting = true
        case .nothing: waiting = false
        case .item(let data):
            waiting = false
            held = (try? JSONDecoder().decode(Held.self, from: data)) ?? Held()
        }
    }

    /// Whether it was saved. Nothing changes if it wasn't.
    private func keep(_ what: Held) -> Bool {
        guard kept.ready() else { return false }
        if what == Held() {
            guard kept.delete() else { return false }
        } else {
            guard let data = try? JSONEncoder().encode(what), kept.write(data) else { return false }
        }
        held = what
        waiting = false
        return true
    }

    /// Paired. Whether it was saved.
    func save(_ now: Pairing) -> Bool {
        let was = pairing
        guard keep(Held(pairing: now)) else { return false }
        if now.host != was?.host { me = nil }
        startFresh()
        return true
    }

    /// The phone being added. Whether it was saved.
    @discardableResult
    func note(_ asked: Asked) -> Bool {
        var next = held
        next.asked = asked
        return next == held || keep(next)
    }

    /// This phone's key is gone from here. The Mac isn't told: see leave().
    @discardableResult
    func forget() -> Bool {
        guard keep(Held()) else { return false }
        me = nil
        startFresh()
        return true
    }

    private func startFresh() {
        round += 1
        asking = false
        trouble = nil
    }

    /// How things stand with the Mac: when the app opens, and `byHand` when
    /// somebody asks. Being told "not paired" takes nothing away here. Only the
    /// owner takes a phone off.
    func look(byHand: Bool = false) async {
        load()
        guard let was = pairing, !asking else { return }
        if !byHand, let refused = held.refused, abs(now().timeIntervalSince(refused)) < SettingsStore.quiet {
            trouble = .notPaired
            return
        }
        guard let client = client(was) else {
            trouble = .trouble
            return
        }
        round += 1
        let mine = round
        asking = true
        defer { if mine == round { asking = false } }
        do {
            let got = try await client.me(again: held.refused == nil)
            guard mine == round else { return }
            me = got
            saw(nil)
            var next = held
            if !got.assistant.isEmpty { next.pairing?.assistant = got.assistant }      // renamed at the Mac
            if next != held { _ = keep(next) }
            if !hasPage { _ = try? await client.opened(can: Surface.can) }
        } catch let e as DoorError {
            guard mine == round else { return }
            saw(e)
        } catch {}                            // stopped halfway
    }

    /// What another part of the app was told by the Mac, or nil when it answered
    /// as it should. "Not paired" quiets everything that asks by itself.
    func saw(_ e: DoorError?) {
        if trouble != e { trouble = e }
        var next = held
        if e == .notPaired { next.refused = now() } else if e == nil { next.refused = nil }
        if next != held { _ = keep(next) }
    }

    /// Whether anything may ask the Mac by itself.
    var mayAsk: Bool { pairing != nil && held.refused == nil }

    /// Takes this phone off, at the Mac and here. What went wrong, or nil. One
    /// the Mac doesn't know any more is just forgotten.
    func leave() async -> DoorError? {
        guard pairing != nil else { return nil }
        guard let client = makeClient() else { return .trouble }      // the Mac still has it, and can't be told from here
        do {
            try await client.leave()
        } catch DoorError.notPaired {
        } catch {
            return error as? DoorError ?? .noAnswer
        }
        return forget() ? nil : .trouble
    }
}
