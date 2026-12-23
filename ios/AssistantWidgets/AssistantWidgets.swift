// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import ActivityKit
import AppIntents
import SwiftUI
import WidgetKit

/// Everything of the app's that iOS draws outside it. It only draws: what's
/// pressed here is done by the app, and nothing here can reach the Mac or the
/// phone's key.
@main
struct AssistantWidgets: WidgetBundle {
    var body: some Widget {
        OpenWidget()
        TalkCardWidget()
        JobCardWidget()
        HandsFreeCardWidget()
        if #available(iOS 18.0, *) { TalkControl() }
    }

    /// What this build was named.
    static var name: String { Bundle.main.object(forInfoDictionaryKey: "CFBundleDisplayName") as? String ?? "Assistant" }
}

/// For the Action Button (Settings, Action Button, Controls), Control Center and the lock screen.
@available(iOS 18.0, *)
struct TalkControl: ControlWidget {
    var body: some ControlWidgetConfiguration {
        StaticControlConfiguration(kind: "talk") {
            ControlWidgetButton(action: TalkToAssistantIntent()) { Label("Talk to \(AssistantWidgets.name)", systemImage: "waveform") }
        }
        .displayName("Talk")
        .description("Press once to talk, and again to send it.")
    }
}

private struct Once: TimelineEntry { let date: Date }

private struct OnlyOne: TimelineProvider {
    func placeholder(in context: Context) -> Once { Once(date: Date()) }
    func getSnapshot(in context: Context, completion: @escaping (Once) -> Void) { completion(Once(date: Date())) }
    func getTimeline(in context: Context, completion: @escaping (Timeline<Once>) -> Void) {
        completion(Timeline(entries: [Once(date: Date())], policy: .never))
    }
}

struct OpenWidget: Widget {
    var body: some WidgetConfiguration {
        StaticConfiguration(kind: "open", provider: OnlyOne()) { _ in
            OpenWidgetFace(assistant: AssistantWidgets.name).onItsOwn().widgetURL(CardLink.conversation.url)
        }
        .configurationDisplayName("Open the conversation")
        .description("One tap to where you talk and type.")
        .supportedFamilies([.systemSmall, .accessoryCircular])
    }
}

private extension View {
    /// iOS 17 wants to be told what's behind a widget.
    @ViewBuilder
    func onItsOwn() -> some View {
        if #available(iOS 17.0, *) { containerBackground(.background, for: .widget) } else { self }
    }
}

struct TalkCardWidget: Widget {
    var body: some WidgetConfiguration {
        ActivityConfiguration(for: TalkActivity.self) { context in
            TalkCard(assistant: context.attributes.assistant, state: context.state, stale: context.isStale)
                .widgetURL(CardLink.conversation.url)
        } dynamicIsland: { context in
            let state = context.state, words = state.words(stale: context.isStale), mood = context.isStale ? "idle" : state.phase.mood
            return DynamicIsland {
                DynamicIslandExpandedRegion(.leading) { SmallOrb(mood: mood, size: 36).padding(.leading, 4) }
                DynamicIslandExpandedRegion(.trailing) {
                    if state.phase.counts, !context.isStale { CardClock(since: state.since).font(.title3).frame(maxWidth: 64).padding(.trailing, 4) }
                }
                DynamicIslandExpandedRegion(.bottom) {
                    HStack {
                        VStack(alignment: .leading) {
                            Text(words.title).font(.headline)
                            Text(words.text).font(.subheadline).foregroundStyle(.secondary)
                        }
                        Spacer(minLength: 0)
                        if !context.isStale { TalkCardButton(phase: state.phase) }
                    }
                    .padding(.horizontal, 4)
                }
            } compactLeading: {
                SmallOrb(mood: mood, size: 20)
            } compactTrailing: {
                if state.phase.counts, !context.isStale { CardClock(since: state.since).font(.caption).frame(maxWidth: 40) }
            } minimal: {
                SmallOrb(mood: mood, size: 18)
            }
            .widgetURL(CardLink.conversation.url)
            .keylineTint(SmallOrb.color(mood))
        }
    }
}

struct HandsFreeCardWidget: Widget {
    var body: some WidgetConfiguration {
        ActivityConfiguration(for: HandsFreeActivity.self) { context in
            HandsFreeCard(assistant: context.attributes.assistant, phase: context.state.phase).widgetURL(CardLink.conversation.url)
        } dynamicIsland: { context in
            let phase = context.state.phase, words = phase.words(context.attributes.assistant)
            return DynamicIsland {
                DynamicIslandExpandedRegion(.leading) { SmallOrb(mood: phase.mood, size: 36).padding(.leading, 4) }
                DynamicIslandExpandedRegion(.bottom) {
                    HStack {
                        VStack(alignment: .leading) {
                            Text(words.title).font(.headline)
                            Text(words.text).font(.subheadline).foregroundStyle(.secondary)
                        }
                        Spacer(minLength: 0)
                        HandsFreeButtons(phase: phase)
                    }
                    .padding(.horizontal, 4)
                }
            } compactLeading: {
                SmallOrb(mood: phase.mood, size: 20)
            } compactTrailing: {
                Image(systemName: phase.isOpen ? "ear" : "ear.trianglebadge.exclamationmark").foregroundStyle(SmallOrb.color(phase.mood))
            } minimal: {
                SmallOrb(mood: phase.mood, size: 18)
            }
            .widgetURL(CardLink.conversation.url)
            .keylineTint(SmallOrb.color(phase.mood))
        }
    }
}

struct JobCardWidget: Widget {
    var body: some WidgetConfiguration {
        ActivityConfiguration(for: JobActivity.self) { context in
            JobCard(assistant: context.attributes.assistant, state: context.state, stale: context.isStale).widgetURL(CardLink.jobs.url)
        } dynamicIsland: { context in
            let state = context.state, mood = context.isStale ? "idle" : state.mood
            return DynamicIsland {
                DynamicIslandExpandedRegion(.leading) { SmallOrb(mood: mood, size: 36).padding(.leading, 4) }
                DynamicIslandExpandedRegion(.trailing) {
                    if !state.isOver, !context.isStale { CardClock(since: state.began).font(.title3).frame(maxWidth: 72).padding(.trailing, 4) }
                }
                DynamicIslandExpandedRegion(.bottom) {
                    VStack(alignment: .leading) {
                        Text(state.name).font(.headline).lineLimit(1)
                        Text(state.words(stale: context.isStale)).font(.subheadline).foregroundStyle(.secondary)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, 4)
                }
            } compactLeading: {
                SmallOrb(mood: mood, size: 20)
            } compactTrailing: {
                if state.isOver { Image(systemName: state.state == "done" ? "checkmark" : "exclamationmark") } else if !context.isStale {
                    CardClock(since: state.began).font(.caption).frame(maxWidth: 48)
                }
            } minimal: {
                SmallOrb(mood: mood, size: 18)
            }
            .widgetURL(CardLink.jobs.url)
            .keylineTint(SmallOrb.color(mood))
        }
    }
}
