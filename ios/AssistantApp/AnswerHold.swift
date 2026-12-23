// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import Foundation

/// Whether an answer that's ready may be heard now. Its words are on the screen
/// either way, with a button to hear them.
enum AnswerHold {
    enum Step: Equatable { case play, wait, leave }

    /// How long one waits for headphones that dropped out for a moment.
    static let waits: TimeInterval = 3
    /// Coming back within this long, an answer that was left is played after all.
    static let stillWanted: TimeInterval = 300

    /// - onScreen: the app hasn't been put away
    /// - talking: the microphone is open
    /// - askedInEars: it was asked with headphones in, so it's not for the room
    static func step(onScreen: Bool, talking: Bool, askedInEars: Bool, inEars: Bool, waited: TimeInterval) -> Step {
        if talking { return .leave }
        if inEars { return .play }
        if askedInEars { return waited < waits ? .wait : .leave }
        return onScreen ? .play : .leave
    }
}
