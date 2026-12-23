// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import Foundation

/// The app's own folder for what's on its way: readable once the phone has been
/// unlocked since it started, and in no backup.
enum OwnFolder {
    static let protection = FileProtectionType.completeUntilFirstUserAuthentication

    static func make(_ name: String) -> URL? {
        var f = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent(name)
        // Before the phone's first unlock nothing can be changed here, but it's there.
        if FileManager.default.fileExists(atPath: f.path) { return f }
        do {
            try FileManager.default.createDirectory(at: f, withIntermediateDirectories: true, attributes: [.protectionKey: protection])
            var values = URLResourceValues()
            values.isExcludedFromBackup = true
            try f.setResourceValues(values)
            return f
        } catch {
            try? FileManager.default.removeItem(at: f)           // never one that a backup would take
            return nil
        }
    }

    static func write(_ data: Data, to f: URL) -> Bool {
        (try? data.write(to: f, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])) != nil
    }
}

/// What was said, kept on this phone from the moment the talking stops until the
/// Mac has the words, so nothing said is lost on the way; and a photo, until its
/// answer is here. Named by its message.
struct KeptSpeech {
    let folder: URL?

    static let live = KeptSpeech(folder: OwnFolder.make("speech"))

    enum Kind: String, CaseIterable { case speech = "pcm", photo = "jpg" }

    private func file(_ id: String, _ kind: Kind) -> URL? { folder?.appendingPathComponent("\(id).\(kind.rawValue)") }

    @discardableResult
    func save(_ data: Data, _ id: String, _ kind: Kind = .speech) -> Bool { file(id, kind).map { OwnFolder.write(data, to: $0) } ?? false }

    func read(_ id: String, _ kind: Kind = .speech) -> Data? { file(id, kind).flatMap { try? Data(contentsOf: $0) } }

    func drop(_ id: String) {
        for kind in Kind.allCases { file(id, kind).map { try? FileManager.default.removeItem(at: $0) } }
    }

    /// Only these are still wanted.
    func tidy(keeping ids: Set<String>) {
        guard let folder, let all = try? FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil) else { return }
        for f in all where Kind(rawValue: f.pathExtension) != nil && !ids.contains(f.deletingPathExtension().lastPathComponent) { try? FileManager.default.removeItem(at: f) }
    }
}
