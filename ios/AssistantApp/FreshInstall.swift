// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import Foundation

/// A new copy of the app starts with no key.
///
/// iOS keeps an app's Keychain when the app is deleted, so a phone that was
/// handed on, with the app put on it again, would come back holding the last
/// person's key. The first time a copy opens it decides, once, by a small file
/// that iOS deletes with the app:
///
///   the file is there        this copy has decided before: nothing to do
///   no file, no key          a new copy: write the file
///   no file, and a key       put on again: delete the key, then write the file
///   the Keychain can't be    the phone hasn't been unlocked since it started:
///   read                     do nothing, and look again next time
///
/// Every read of the key goes through `runOnce` first, and none is saved until
/// the file is there: otherwise the next start would take it for a leftover.
enum FreshInstall {
    enum Outcome: Equatable { case decidedBefore, later, blank, cleared }

    /// What it can see and do. Tests hand in their own.
    struct World {
        var fileThere: () -> Bool
        var key: () -> KeychainHelper.Found
        var deleteKey: () -> Bool
        var writeFile: () -> Bool
    }

    static func run(_ w: World) -> Outcome {
        if w.fileThere() { return .decidedBefore }
        switch w.key() {
        case .cantTell: return .later
        case .nothing: return w.writeFile() ? .blank : .later
        case .item: return w.deleteKey() && w.writeFile() ? .cleared : .later
        }
    }

    private static let lock = NSLock()
    private static var settled = false

    /// Whether it's decided, so the key may be read and saved. Any thread.
    @discardableResult
    static func runOnce() -> Bool {
        lock.lock()
        defer { lock.unlock() }
        if !settled { settled = run(live) != .later }
        return settled
    }

    static var live: World {
        World(fileThere: { FileManager.default.fileExists(atPath: file.path) },
              key: { KeychainHelper.read(SettingsStore.item) },
              deleteKey: { KeychainHelper.delete(SettingsStore.item) },
              writeFile: write)
    }

    /// Readable before the first unlock, or a phone that has just started would
    /// look like a new copy. It goes into backups on purpose: a phone put back
    /// from its own backup keeps its key, and on any other phone there's none.
    static var file: URL {
        FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("installed")
    }

    private static func write() -> Bool {
        do {
            try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
            try Data("1".utf8).write(to: file, options: [.atomic, .noFileProtection])
            return true
        } catch {
            return false
        }
    }
}
