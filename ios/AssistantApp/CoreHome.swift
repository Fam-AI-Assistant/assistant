// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import SwiftUI

/// The first screen: the orb, and what's worth a look. A tap on the orb is the
/// conversation.
struct CoreHome: View {
    @ObservedObject var surface: Surface
    @ObservedObject var conversation: Conversation
    @ObservedObject var player: AudioPlayer
    @ObservedObject var inbox: Inbox
    let recorder: AudioRecorder
    let reachable: Bool
    /// Not when the conversation is right beside it.
    let talk: (() -> Void)?

    var body: some View {
        GeometryReader { room in
            ScrollView {
                VStack(spacing: 16) {
                    orb.frame(height: CoreHome.orb(in: room.size))
                    LazyVGrid(columns: [GridItem(.adaptive(minimum: 280), spacing: 12, alignment: .top)], spacing: 12) {
                        ForEach(Array((surface.glance?.tiles ?? []).enumerated()), id: \.offset) { _, tile in
                            GlanceTile(tile: tile, open: surface.opens(tile) ? { surface.open(tile) } : nil)
                        }
                    }
                    .frame(maxWidth: ConversationView.widest)
                }
                .frame(maxWidth: .infinity)
                .padding(.horizontal)
                .padding(.bottom)
            }
        }
        .accessibilityIdentifier("home")
    }

    /// As large as leaves the first tiles in sight.
    static func orb(in room: CGSize) -> CGFloat { max(90, min(room.width * 0.9, room.height * 0.55, 380)) }

    private var mood: OrbMood {
        .now(listening: conversation.mic == .open, speaking: player.state == .playing,
             thinking: conversation.isOn || conversation.asking?.sent == true, reachable: reachable, alert: inbox.needsThem)
    }

    @ViewBuilder
    private var orb: some View {
        let mood = mood, wave = wave(mood)
        if let talk {
            Button(action: talk) { OrbView(mood: mood, wave: wave).contentShape(Circle()) }.buttonStyle(.plain)
                .accessibilityLabel("Conversation").accessibilityValue(mood.words).accessibilityIdentifier("orb")
        } else {
            OrbView(mood: mood, wave: wave).accessibilityElement().accessibilityLabel(mood.words).accessibilityIdentifier("orb")
        }
    }

    /// Asked for as each picture is drawn, which is on the main thread.
    private func wave(_ mood: OrbMood) -> () -> [Float]? {
        { [player, recorder] in
            MainActor.assumeIsolated { mood == .listening ? OrbMotion.hum(Float(recorder.level), at: CACurrentMediaTime()) : player.wave }
        }
    }
}
