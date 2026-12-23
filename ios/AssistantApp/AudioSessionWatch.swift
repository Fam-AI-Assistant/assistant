// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import AVFoundation
import Combine
import Foundation

/// What happened to the phone's sound, from outside the app.
enum SoundEvent: Equatable {
    /// A call, Siri, an alarm.
    case taken
    case givenBack(goOn: Bool)
    case headphonesGone
    /// iOS started its own sound system again: everything made before is dead.
    case reset
}

/// The app's one hold on the phone's sound. Everything that plays or listens
/// asks for it here, and other apps' sound comes back once nobody needs it.
@MainActor
final class SoundSession {
    static let shared = SoundSession()

    enum Use: Equatable {
        case play
        /// With the app put away. iOS only lets one start then that doesn't
        /// silence other apps, so theirs is turned down under it.
        case playUnder
        /// Nothing to hear yet, only not being stopped.
        case hold
        case listen
        /// The same with the app put away, which iOS allows only beside other apps' sound. Theirs is turned down.
        case listenUnder
    }

    let events = PassthroughSubject<SoundEvent, Never>()
    private var turn = 0
    private var watching: [NSObjectProtocol] = []

    private init() {
        func on(_ name: Notification.Name, _ what: @escaping @MainActor ([AnyHashable: Any]) -> SoundEvent?) {
            watching.append(NotificationCenter.default.addObserver(forName: name, object: nil, queue: .main) { [weak self] note in
                MainActor.assumeIsolated {
                    if let event = what(note.userInfo ?? [:]) { self?.events.send(event) }
                }
            })
        }
        on(AVAudioSession.interruptionNotification, SoundSession.interruption)
        on(AVAudioSession.routeChangeNotification, SoundSession.wayOut)
        on(AVAudioSession.mediaServicesWereResetNotification) { _ in .reset }
    }

    func take(_ use: Use) throws {
        turn += 1
        let s = AVAudioSession.sharedInstance()
        switch use {
        case .play: try s.setCategory(.playback, mode: .spokenAudio)
        case .playUnder: try s.setCategory(.playback, mode: .spokenAudio, options: [.duckOthers])
        case .hold: try s.setCategory(.playback, mode: .spokenAudio, options: [.mixWithOthers])
        // The phone's own microphone, with the sound left where it is: earbuds stay as they are.
        case .listen: try s.setCategory(.playAndRecord, mode: .default, options: [.defaultToSpeaker, .allowBluetoothA2DP])
        case .listenUnder: try s.setCategory(.playAndRecord, mode: .default, options: [.defaultToSpeaker, .allowBluetoothA2DP, .duckOthers])
        }
        try s.setActive(true)
    }

    /// A moment later, so one answer right after another doesn't make the music jump.
    func letGo(after seconds: Double = 0.6) {
        turn += 1
        let mine = turn
        DispatchQueue.main.asyncAfter(deadline: .now() + seconds) { [self] in
            guard mine == turn else { return }
            try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
        }
    }

    /// Whether what's played now goes to somebody's ears, or their car, rather than the room.
    var inEars: Bool { AVAudioSession.sharedInstance().currentRoute.outputs.contains { SoundSession.isEars($0.portType) } }

    nonisolated static func isEars(_ port: AVAudioSession.Port) -> Bool {
        [.headphones, .bluetoothA2DP, .bluetoothHFP, .bluetoothLE, .usbAudio, .carAudio].contains(port)
    }

    static func interruption(_ info: [AnyHashable: Any]) -> SoundEvent? {
        guard let raw = info[AVAudioSessionInterruptionTypeKey] as? UInt,
              let type = AVAudioSession.InterruptionType(rawValue: raw) else { return nil }
        if type == .began {
            // iOS catching the app up on one it slept through isn't a new one.
            let slept = (info[AVAudioSessionInterruptionReasonKey] as? UInt) == 1
            return slept ? nil : .taken
        }
        let options = AVAudioSession.InterruptionOptions(rawValue: info[AVAudioSessionInterruptionOptionKey] as? UInt ?? 0)
        return .givenBack(goOn: options.contains(.shouldResume))
    }

    static func wayOut(_ info: [AnyHashable: Any]) -> SoundEvent? {
        guard let raw = info[AVAudioSessionRouteChangeReasonKey] as? UInt,
              AVAudioSession.RouteChangeReason(rawValue: raw) == .oldDeviceUnavailable,
              let was = info[AVAudioSessionRouteChangePreviousRouteKey] as? AVAudioSessionRouteDescription,
              was.outputs.contains(where: { isEars($0.portType) }) else { return nil }
        return .headphonesGone
    }
}
