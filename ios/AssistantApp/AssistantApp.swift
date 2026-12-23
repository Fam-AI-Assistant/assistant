// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import SwiftUI

/// The app's parts, one of each. Siri and the Action Button use them with no
/// screen up, so they don't belong to it.
@MainActor
final class Parts {
    static let shared = Parts()

    let settings: SettingsStore
    let recorder = AudioRecorder()
    let conversation: Conversation
    let inbox: Inbox
    let surface: Surface
    let push: PushManager
    let free: FreeAlerts
    let jobs: JobCards
    let handsFree: HandsFreeController
    var siri: SiriAsk { SiriAsk(settings: settings, talk: conversation, push: push) }

    private init() {
        FreshInstall.runOnce()                // before anything can read the key
        #if DEBUG && targetEnvironment(simulator)
        let madeUp = MadeUpMac.asked          // the screen tests
        settings = madeUp ?? SettingsStore()
        let (notices, ringer) = madeUp == nil ? (Notices.live, Ringer.live) : (MadeUpMac.notices, MadeUpMac.ringer)
        let store = madeUp == nil ? nil : PendingStore(file: nil)
        #else
        settings = SettingsStore()
        let notices = Notices.live, ringer = Ringer.live, store: PendingStore? = nil
        #endif
        conversation = Conversation(settings: settings, microphone: recorder, ears: EarSpeaker(), store: store)
        inbox = Inbox(settings: settings)
        surface = Surface(settings: settings, inbox: inbox)
        push = PushManager(settings: settings, inbox: inbox, notices: notices)
        free = FreeAlerts(settings: settings, inbox: inbox, ringer: ringer)
        jobs = JobCards(settings: settings)
        handsFree = HandsFreeController(settings: settings, talk: conversation, mic: OpenMic(), phone: .live(notices))
        conversation.news = { [inbox, jobs] feed in
            inbox.took(feed)
            Task { await jobs.took(feed.working) }
        }
        free.isShowing = { [push] in push.isShowing }
        push.isUp = { [surface] in surface.top?.what == "messages" && surface.cover == nil }
        push.hush = { [conversation] in conversation.mic != .shut }
        push.open = { [surface, inbox] about in
            surface.bringForward()
            switch about {
            case .message(let id): surface.openMessages(at: id)
            case .answer: surface.go(home: false)
            case .job: surface.open(.jobs)
            case .reminder(let key):
                inbox.openedReminder(key)
                surface.openMessages(reminder: key)
            }
        }
    }
}

@main
struct AssistantApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    private let parts = Parts.shared

    var body: some Scene {
        WindowGroup {
            ContentView(settings: parts.settings, conversation: parts.conversation, surface: parts.surface, recorder: parts.recorder, push: parts.push, free: parts.free,
                        handsFree: parts.handsFree)
        }
    }
}
