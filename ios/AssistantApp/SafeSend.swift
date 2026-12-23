// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import Foundation

/// Gets one message to the Mac and its answer back, once, over a connection
/// that comes and goes.
///
/// The Mac never does the same id twice, and keeps each answer a day. So:
///
///   nothing came back      nobody knows whether it got there: ask for its answer
///   there isn't one        it didn't, or came to nothing: send it, the same id
///   it broke off           ask for the rest, from the piece this phone got to
///
/// It's sent by itself only for a while, and only while it's the newest: the
/// Mac takes the last one to arrive as what's wanted now, so an old one turning
/// up late would cut off the answer to the new one.
@MainActor
struct SafeSend {
    typealias Each = @MainActor (Frame) -> Void

    enum Over: Equatable {
        case ended(Ending)
        /// It isn't at the Mac, or nobody could find out.
        case notSent(DoorError?)
        /// The Mac has it, and hasn't been heard from for a while.
        case lostTouch
        case refused(DoorError)
    }

    static let patience: TimeInterval = 120

    var post: (@escaping Each) async throws -> Void
    var rest: (_ from: Int, @escaping Each) async throws -> Void
    var isNewest: () -> Bool = { true }
    var now: () -> Date = { Date() }
    var sleep: (Double) async -> Void = { try? await Task.sleep(nanoseconds: UInt64($0 * 1e9)) }

    /// `posted`: it was sent before this, so its answer is asked for first,
    /// from the piece after the `had` this phone has.
    func run(said: Date, posted: Bool, had: Int = 0, each: @escaping Each) async -> Over {
        var next = had, unsure = posted, reached = had > 0, failures = 0
        var good = posted ? now() : said
        while true {
            let asking = unsure
            var at = asking ? next : 0, over: Ending?
            let take: Each = { frame in
                (good, reached, failures) = (now(), true, 0)
                if frame == .still { return }
                at += 1
                guard at > next else { return }          // sent from the start again, and already had
                next = at
                if case .done(let how) = frame { over = how }
                each(frame)
            }
            var why = DoorError.noAnswer
            do {
                if asking { try await rest(next, take) } else { try await post(take) }
                if let over { return .ended(over) }
                unsure = true                 // it broke off
            } catch DoorError.notHere where asking {
                if reached { return .ended(.nothing) }
                guard isNewest(), now().timeIntervalSince(said) < SafeSend.patience else { return .notSent(nil) }
                unsure = false
                continue
            } catch let e as DoorError {
                switch e {
                case .noAnswer: unsure = true
                case .went(wrong: 503): break            // "not right now": it wasn't taken, so nothing has changed
                case .went(wrong: let status) where status >= 500: unsure = true
                default: return .refused(e)
                }
                why = e
            } catch {
                if Task.isCancelled { return reached ? .lostTouch : .notSent(nil) }
                unsure = true
            }
            if let over { return .ended(over) }
            failures += 1
            // Twice at least: after the app has slept, the first only finds the old connection gone.
            if failures > 1, now().timeIntervalSince(good) > SafeSend.patience {
                return reached || posted ? .lostTouch : .notSent(why)
            }
            await sleep(min(8, pow(2, Double(failures - 1))))
            if Task.isCancelled { return reached ? .lostTouch : .notSent(nil) }
            if !unsure, !isNewest() { return .notSent(nil) }
        }
    }
}
