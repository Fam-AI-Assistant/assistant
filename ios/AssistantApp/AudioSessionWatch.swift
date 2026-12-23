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
    /// Hands-free has the microphone open. Nothing else changes how the sound
    /// is set up meanwhile, or lets it go: that would shut the microphone, and
    /// iOS doesn't let a locked phone open it again.
    private(set) var isHeld = false
    /// Something has taken it and not let it go.
    private var inUse = false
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

    /// `headset`: the headphones' own microphone, which also makes what's heard in them plainer.
    func hold(headset: Bool) throws {
        turn += 1
        let s = AVAudioSession.sharedInstance()
        try s.setCategory(.playAndRecord, mode: .default, options: [.defaultToSpeaker, .mixWithOthers, headset ? .allowBluetoothHFP : .allowBluetoothA2DP])
        try s.setActive(true)
        isHeld = true
    }

    func release() {
        guard isHeld else { return }
        isHeld = false
        if !inUse { letGo() }                 // an answer may be playing, or the talk button's microphone be open
    }

    /// Whether what the microphone hears comes from AirPods in somebody's ears: iOS
    /// sends them sound only while they're worn, unless its owner switched that off.
    var inOwnEars: Bool {
        let way = AVAudioSession.sharedInstance().currentRoute
        return SoundSession.areEars(ins: way.inputs.map { ($0.portType, $0.portName) }, outs: way.outputs.map { ($0.portType, $0.portName) })
    }

    nonisolated static func areEars(ins: [(AVAudioSession.Port, String)], outs: [(AVAudioSession.Port, String)]) -> Bool {
        [ins, outs].allSatisfy { way in !way.isEmpty && way.allSatisfy { $0.0 == .bluetoothHFP && $0.1.localizedCaseInsensitiveContains("airpods") } }
    }

    func take(_ use: Use) throws {
        turn += 1
        let s = AVAudioSession.sharedInstance()
        guard !isHeld else {
            try s.setActive(true)
            inUse = true
            return
        }
        switch use {
        case .play: try s.setCategory(.playback, mode: .spokenAudio)
        case .playUnder: try s.setCategory(.playback, mode: .spokenAudio, options: [.duckOthers])
        case .hold: try s.setCategory(.playback, mode: .spokenAudio, options: [.mixWithOthers])
        // The phone's own microphone, with the sound left where it is: earbuds stay as they are.
        case .listen: try s.setCategory(.playAndRecord, mode: .default, options: [.defaultToSpeaker, .allowBluetoothA2DP])
        case .listenUnder: try s.setCategory(.playAndRecord, mode: .default, options: [.defaultToSpeaker, .allowBluetoothA2DP, .duckOthers])
        }
        try s.setActive(true)
        inUse = true
    }

    /// A moment later, so one answer right after another doesn't make the music jump.
    func letGo(after seconds: Double = 0.6) {
        turn += 1
        inUse = false
        let mine = turn
        DispatchQueue.main.asyncAfter(deadline: .now() + seconds) { [self] in
            guard mine == turn, !isHeld else { return }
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
