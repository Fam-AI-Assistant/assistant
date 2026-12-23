// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import AVFoundation
import SwiftUI

/// The phone's own voice, for words the Mac has no sound for: a typed message's
/// answer, one from another phone, or one older than a day.
@MainActor
protocol PhoneVoice: AnyObject {
    var onEnd: (() -> Void)? { get set }
    func say(_ words: String)
    func stop()
}

@MainActor
final class OwnVoice: NSObject, PhoneVoice, AVSpeechSynthesizerDelegate {
    var onEnd: (() -> Void)?
    private lazy var voice: AVSpeechSynthesizer = {
        let v = AVSpeechSynthesizer()
        v.delegate = self
        return v
    }()

    func say(_ words: String) {
        try? SoundSession.shared.take(.play)
        voice.speak(AVSpeechUtterance(string: words))
    }

    func stop() {
        voice.stopSpeaking(at: .immediate)
        SoundSession.shared.letGo()
    }

    nonisolated func speechSynthesizer(_: AVSpeechSynthesizer, didFinish _: AVSpeechUtterance) {
        Task { @MainActor in
            SoundSession.shared.letGo()
            onEnd?()
        }
    }
}

/// The button on each thing the assistant has said.
struct ListenButton: View {
    enum Look { case idle, getting, playing }

    let look: Look
    let press: () -> Void

    var body: some View {
        Button(action: press) {
            switch look {
            case .idle: Image(systemName: "play.circle")
            case .getting: ProgressView().controlSize(.small)
            case .playing: Image(systemName: "stop.circle.fill")
            }
        }
        .font(.title3)
        .frame(minWidth: 44, minHeight: 44)
        .contentShape(Rectangle())
        .buttonStyle(.borderless)
        .accessibilityLabel(look == .idle ? "Listen" : "Stop listening")
    }
}
