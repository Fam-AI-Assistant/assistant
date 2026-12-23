// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import AVFoundation
import Combine
import Foundation

/// Keeps an answer coming into somebody's headphones after the app is put away
/// or the phone locks: iOS stops an app that isn't making a sound, so until the
/// answer starts it plays one nobody can hear. Only with headphones in, and only
/// while an answer that's to be heard is on its way.
@MainActor
final class EarSpeaker {
    static let most: TimeInterval = 600

    private var engine: AVAudioEngine?
    private var node: AVAudioPlayerNode?
    private var ending: DispatchWorkItem?
    private var listening: AnyCancellable?

    var isOn: Bool { engine != nil }

    static func wanted(onItsWay: Bool, inEars: Bool, playing: Bool) -> Bool { onItsWay && inEars && !playing }

    func begin() {
        guard engine == nil, (try? SoundSession.shared.take(.hold)) != nil, play() else { return }
        listening = SoundSession.shared.events.sink { [weak self] e in
            MainActor.assumeIsolated {
                switch e {
                case .headphonesGone, .taken: self?.end(letGo: true)
                case .reset: self?.again()
                case .givenBack: break
                }
            }
        }
        let stop = DispatchWorkItem { [weak self] in self?.end(letGo: true) }
        ending = stop
        DispatchQueue.main.asyncAfter(deadline: .now() + EarSpeaker.most, execute: stop)
    }

    /// `letGo`: nothing else is about to use the sound.
    func end(letGo: Bool = false) {
        guard engine != nil else { return }
        ending?.cancel()
        (ending, listening) = (nil, nil)
        shut()
        if letGo { SoundSession.shared.letGo() }
    }

    private func again() {
        shut()
        if (try? SoundSession.shared.take(.hold)) == nil || !play() { end() }
    }

    private func shut() {
        node?.stop()
        engine?.stop()
        (engine, node) = (nil, nil)
    }

    private func play() -> Bool {
        guard let format = AVAudioFormat(standardFormatWithSampleRate: 24_000, channels: 1),
              let silence = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: 24_000) else { return false }
        silence.frameLength = 24_000          // all zeros
        let e = AVAudioEngine(), n = AVAudioPlayerNode()
        e.attach(n)
        e.connect(n, to: e.mainMixerNode, format: format)
        guard (try? e.start()) != nil else { return false }
        n.scheduleBuffer(silence, at: nil, options: .loops)
        n.play()
        (engine, node) = (e, n)
        return true
    }
}
