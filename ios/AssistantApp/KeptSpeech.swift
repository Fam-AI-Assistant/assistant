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
/// Mac has the words, so nothing said is lost on the way. Named by its message.
struct KeptSpeech {
    let folder: URL?

    static let live = KeptSpeech(folder: OwnFolder.make("speech"))

    private func file(_ id: String) -> URL? { folder?.appendingPathComponent("\(id).pcm") }

    @discardableResult
    func save(_ pcm: Data, _ id: String) -> Bool { file(id).map { OwnFolder.write(pcm, to: $0) } ?? false }

    func read(_ id: String) -> Data? { file(id).flatMap { try? Data(contentsOf: $0) } }

    func drop(_ id: String) {
        if let f = file(id) { try? FileManager.default.removeItem(at: f) }
    }

    /// Only these are still wanted.
    func tidy(keeping ids: Set<String>) {
        guard let folder, let all = try? FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil) else { return }
        for f in all where f.pathExtension == "pcm" && !ids.contains(f.deletingPathExtension().lastPathComponent) { try? FileManager.default.removeItem(at: f) }
    }
}
