// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import Foundation

/// What this app is. The Mac is told each time it opens (POST /app), and
/// Settings shows it. Both numbers come from project.yml.
enum AppVersion {
    static var version: String { said("CFBundleShortVersionString") ?? "0" }

    /// A whole number: the Mac takes nothing else.
    static var build: Int { said("CFBundleVersion").flatMap(Int.init) ?? 1 }

    /// "0.1.0 (1)"
    static var full: String { "\(version) (\(build))" }

    /// What this build was named. The Mac's own answer is used once there is one.
    static var name: String { said("CFBundleDisplayName") ?? "Assistant" }

    private static func said(_ key: String) -> String? {
        let got = Bundle.main.object(forInfoDictionaryKey: key) as? String
        return got?.isEmpty == false ? got : nil
    }
}
