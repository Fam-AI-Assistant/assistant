// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import ActivityKit
import Foundation

/// The card for a background job that's running. Only the Mac knows how that
/// goes while the app is closed, so there's one only when the Mac can push
/// (LiveActivities.swift). A job's name and how it stands, never what it found.
struct JobActivity: ActivityAttributes {
    /// What the Mac pushes, by these names. The times are seconds since 1970:
    /// a Date in a push would be read as seconds since 2001.
    struct ContentState: Codable, Hashable {
        var name: String
        /// running, waiting, paused, done, blocked, failed or cancelled.
        var state: String
        var since: Double
        /// How many others are running beside it.
        var more = 0
        var ended: Double?
    }

    let assistant: String
    /// The job's id at the Mac.
    let job: String
}

extension JobActivity.ContentState {
    private static let said = [
        "running": "Working on it", "waiting": "Waiting its turn", "paused": "Paused at the plan's limit",
        "done": "Finished. Tap to hear about it.", "blocked": "Stopped short. Tap to see why.",
        "failed": "Didn't finish. Tap to see why.", "cancelled": "Stopped, as you asked"]

    var isOver: Bool { ended != nil || ["done", "blocked", "failed", "cancelled"].contains(state) }

    func words(stale: Bool) -> String {
        if stale, !isOver { return "Open the app for how it's going" }
        let how = JobActivity.ContentState.said[state] ?? "Open the app for how it went"
        return more > 0 && !isOver ? "\(how), and \(more) more" : how
    }

    var mood: String {
        switch state {
        case "running": return "thinking"
        case "blocked", "failed": return "alert"
        default: return "idle"
        }
    }

    var began: Date { Date(timeIntervalSince1970: since) }
}
