// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import AppIntents
import SwiftUI
import WidgetKit

/// Where a tap on a card or the widget lands. iOS hands these to this app and to
/// no other, and nothing else can open them: the app claims no kind of address.
enum CardLink: String, CaseIterable {
    case conversation, jobs

    var url: URL { URL(string: "assistant-card:\(rawValue)")! }

    init?(_ url: URL) {
        guard url.scheme == "assistant-card" else { return nil }
        self.init(rawValue: String(url.absoluteString.dropFirst("assistant-card:".count)))
    }
}

/// The orb, small and still: iOS lets nothing move here.
struct SmallOrb: View {
    /// By the orb's own names for how it looks (OrbMood), and in its colors.
    static let colors: [String: [Double]] = [
        "idle": [0.16, 0.52, 1.0], "listening": [0.16, 0.60, 1.0], "thinking": [1.0, 0.60, 0.14],
        "speaking": [0.16, 0.53, 1.0], "alert": [1.0, 0.17, 0.20]]

    static func color(_ mood: String) -> Color {
        let c = colors[mood] ?? colors["idle"]!
        return Color(red: c[0], green: c[1], blue: c[2])
    }

    let mood: String
    let size: CGFloat

    var body: some View {
        let color = SmallOrb.color(mood)
        ZStack {
            Circle().fill(RadialGradient(colors: [.white, color, color.opacity(0.35)], center: .center, startRadius: 0, endRadius: size * 0.36))
                .padding(size * 0.16)
            Circle().stroke(color, lineWidth: max(1, size / 18))
        }
        .frame(width: size, height: size)
        .accessibilityHidden(true)
    }
}

/// Counts up by itself from when it began.
struct CardClock: View {
    let since: Date

    var body: some View {
        Text(timerInterval: since...since.addingTimeInterval(8 * 3600), countsDown: false)
            .monospacedDigit()
            .multilineTextAlignment(.trailing)
    }
}

/// The one thing there is to press on the talk card, if there is one.
struct TalkCardButton: View {
    let phase: TalkActivity.Phase

    var body: some View {
        if #available(iOS 18.0, *) {
            switch phase {
            case .listening:
                HStack {
                    Button(intent: NeverMindIntent()) { Image(systemName: "xmark") }.tint(.gray).accessibilityLabel("Never mind")
                    Button(intent: TalkToAssistantIntent()) { Label("Send", systemImage: "arrow.up") }.tint(SmallOrb.color("listening"))
                }
            case .speaking: Button(intent: StopAnswerIntent()) { Label("Stop", systemImage: "stop.fill") }.tint(.gray)
            default: EmptyView()
            }
        }
    }
}

/// On the lock screen.
struct TalkCard: View {
    let assistant: String
    let state: TalkActivity.ContentState
    let stale: Bool

    var body: some View {
        let words = state.words(stale: stale)
        CardRow(mood: stale ? "idle" : state.phase.mood, name: assistant, title: words.title, text: words.text) {
            VStack(alignment: .trailing, spacing: 6) {
                if state.phase.counts, !stale { CardClock(since: state.since).frame(maxWidth: 60, alignment: .trailing) }
                if !stale { TalkCardButton(phase: state.phase) }
            }
        }
    }
}

struct JobCard: View {
    let assistant: String
    let state: JobActivity.ContentState
    let stale: Bool

    var body: some View {
        CardRow(mood: stale ? "idle" : state.mood, name: assistant, title: state.name, text: state.words(stale: stale)) {
            if !state.isOver, !stale { CardClock(since: state.began).frame(maxWidth: 70, alignment: .trailing) }
        }
    }
}

struct CardRow<End: View>: View {
    let mood, name, title, text: String
    @ViewBuilder let end: () -> End

    var body: some View {
        HStack(spacing: 12) {
            SmallOrb(mood: mood, size: 40)
            VStack(alignment: .leading, spacing: 2) {
                Text(name).font(.caption).foregroundStyle(.secondary)
                Text(title).font(.headline).lineLimit(2)
                Text(text).font(.subheadline).foregroundStyle(.secondary).lineLimit(2)
            }
            .accessibilityElement(children: .combine)
            Spacer(minLength: 0)
            end()
        }
        .padding(14)
        .dynamicTypeSize(...DynamicTypeSize.xxLarge)       // iOS cuts off what's taller than 160 points
    }
}

/// The widget: the orb, and a tap opens the conversation. It shows nothing of
/// the owner's, since anybody can see a home screen.
struct OpenWidgetFace: View {
    let assistant: String
    @Environment(\.widgetFamily) private var family

    var body: some View {
        if family == .accessoryCircular {
            ZStack {
                AccessoryWidgetBackground()
                Image(systemName: "waveform").font(.title2)
            }
            .accessibilityElement()
            .accessibilityLabel(assistant)
        } else {
            VStack(spacing: 10) {
                SmallOrb(mood: "idle", size: 72)
                Text(assistant).font(.headline).lineLimit(1).minimumScaleFactor(0.6)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }
}
